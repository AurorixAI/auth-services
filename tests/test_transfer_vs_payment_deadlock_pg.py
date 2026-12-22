"""ALGO-83: a transfer of a student (``POST /org/groups/{id}/students/{id}?mode=transfer``) and a payment of the membership he leaves (``POST /org/memberships/{id}/payments``) at the same time.

The payment takes the lock of the membership, then the row of the student (FOR KEY SHARE of the foreign key); the transfer takes the student, then the membership: PostgreSQL finds a DEADLOCK and aborts one of the two.
A person must get a clear refusal «повторите» (409, the words ``CONCURRENT_EDIT_MESSAGE``) from the road that lost, never a 500.  Both victims are tested.  Both requests go through the roads of the product (two clients,
each with a session of its own, as the real application has one per request); the point of intervention is the one of the existing probe (the payment is held right after its calculation, at ``_check_seen``), no ``sleep``.

Which request is the victim is made certain through ``deadlock_timeout`` of the two sessions (the process whose timer fires first with the cycle already there aborts itself): the shorter one is the victim.

The numbers (the world of the owner's example ``e1_world``: price 500 000 from 01.01, joined 15.09, paid 231 000 on 20.09, today 21.10; the debt 769 000):
  * the payment of 100 000 on the books it saw: the live payments are 100 000 + 231 000 = 331 000 (two lines [100 000, 231 000]);
  * the transfer A -> B that wins closes the stay of A: the membership of A is not active, the payment is not written: the live payments stay [231 000] (231 000 = 231 000).
"""
import threading
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from src.auth.payments_service import CONCURRENT_EDIT_MESSAGE

from tests.pg_world import give_group_price, make_client, make_group, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, TODAY, e1_world, fixed_today, membership, preview  # noqa: F401
from tests.test_payment_carry_over_pg import engine, wait_until_blocked  # noqa: F401  (engine = fixture)
from tests.test_pay_stale_window_pg import live, wait_until_blocked_or_done

HOLD_AT = 2      # the call of ``_check_seen`` the payment is held at (the pass of the endpoint that writes)

pytestmark = [needs_pg, pytest.mark.time_limit(180)]


def _client_thread(engine, w_ids, fn):
    """A request in a thread of its own: its own session, its own client (``run_in_thread`` of the other tests gives a session; the client is the product's)."""
    out = {}

    def target():
        # One connection for the whole request: ``SET deadlock_timeout`` lives on a CONNECTION, and a session of the pool gives it back at every commit - the probe of the
        # main thread could take it, and the request went on with the usual 1 s of another connection (the victim was then a matter of chance).
        with engine.connect() as connection, Session(connection) as session:
            try:
                stand_in = SimpleNamespace(db=session, org=SimpleNamespace(id=w_ids["org"]), owner=SimpleNamespace(id=w_ids["owner"], role="owner"))
                out["response"] = fn(make_client(stand_in, user=stand_in.owner), session)
            except BaseException as exc:  # noqa: BLE001  (reported to the test)
                out["error"] = exc
            finally:
                try:
                    session.rollback()
                    session.execute(text("RESET deadlock_timeout"))      # the connection goes back to the pool
                    session.commit()
                except Exception:  # noqa: BLE001
                    pass

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, out


def _set_deadlock_timeout(session, value):
    session.execute(text(f"SET deadlock_timeout = '{value}'"))
    session.commit()


@pytest.mark.parametrize("victim", ["transfer", "payment"])
def test_a_transfer_and_a_payment_of_the_old_group_at_once_one_goes_the_other_is_told_to_repeat(world, fixed_today, engine, monkeypatch, victim):
    import src.auth.payments_service as svc

    m = e1_world(world)
    group_b = make_group(world.db, world.org, world.teacher, "Группа B")
    group_b.schedule = []
    give_group_price(world.db, group_b, 400_000, valid_from=__import__("datetime").date(2026, 1, 1))
    world.db.commit()
    due = preview(world, m)["due"]
    assert (due["unpaid"], due["advance"]) == (769_000, 0)
    ids = {"org": str(world.org.id), "owner": str(world.owner.id)}
    student_id, group_a_id, group_b_id, membership_id = str(world.students[0].id), str(world.group.id), str(group_b.id), str(m.id)
    holding, release, calls = threading.Event(), threading.Event(), []
    original = svc.PaymentService._check_seen

    def hooked(kind, expected, now, **fresh):
        if kind == "pay_unpaid":
            calls.append(1)
            if len(calls) == HOLD_AT:
                holding.set()
                assert release.wait(60), "the probe was never released"
        return original(kind, expected, now, **fresh)

    monkeypatch.setattr(svc.PaymentService, "_check_seen", staticmethod(hooked))
    pay_timeout, transfer_timeout = ("1s", "20s") if victim == "payment" else ("20s", "1s")      # the SHORTER timer is the victim
    body = {"amount": 100_000, "paid_on": TODAY.isoformat(), "method": "cash", "expected_unpaid": due["unpaid"], "expected_advance": due["advance"]}

    def do_payment(client, session):
        _set_deadlock_timeout(session, pay_timeout)
        return client.post(f"{API}/org/memberships/{membership_id}/payments", json=body, headers={"Idempotency-Key": str(uuid4())})

    def do_transfer(client, session):
        _set_deadlock_timeout(session, transfer_timeout)
        return client.post(f"{API}/org/groups/{group_b_id}/students/{student_id}", params={"mode": "transfer"}, json={"from_group_id": group_a_id})

    t1, o1 = _client_thread(engine, ids, do_payment)
    assert holding.wait(60)
    t2, o2 = _client_thread(engine, ids, do_transfer)
    wait_until_blocked_or_done(engine, t2)
    release.set()
    for t in (t1, t2):
        t.join(timeout=90)
        assert not t.is_alive(), "a request hangs"
    assert "error" not in o1 and "error" not in o2, (o1.get("error"), o2.get("error"))
    r_pay, r_transfer = o1["response"], o2["response"]
    codes = (r_pay.status_code, r_transfer.status_code)
    assert 500 not in codes, (codes, r_pay.text[:200], r_transfer.text[:200])
    world.db.expire_all()
    a_active = membership(world).is_active
    paid = live(world, m)
    if victim == "transfer":
        loser, loser_resp = "transfer", r_transfer
        assert r_pay.status_code == 201, r_pay.text
        assert (paid, a_active) == ([100_000, 231_000], True)               # 100 000 + 231 000 = 331 000: the payment on its own books, no transfer
    else:
        loser, loser_resp = "payment", r_pay
        assert r_transfer.status_code == 200, r_transfer.text
        assert (paid, a_active) == ([231_000], False)                       # 231 000 = 231 000: the transfer closed the stay, nothing of the payment is written
    assert loser_resp.status_code == 409, (codes, loser_resp.text[:300])
    detail = loser_resp.json()["detail"]
    # What the roads answer today (measured 14.12): the PAYMENT road is coded {"code": "CONCURRENT_EDIT", "message": ...}; the TRANSFER road is the plain text (``_concurrent_edit_or_raise``, pinned by
    # ``test_payment_carry_over_pg``): both are 409 with the same words, neither is a 500.
    message = detail["message"] if isinstance(detail, dict) else detail
    assert message == CONCURRENT_EDIT_MESSAGE, detail
