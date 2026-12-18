"""ALGO-72 А16 + В10: two REAL two-connection tests (threads with a session of their own, the point of intervention is a step of the road, the deadlock timer decides the victim; no ``sleep``): the mark of a lesson against the
leaving of a student, the cancellation of a lesson against a payment of the same group.  The pattern is ``test_transfer_vs_payment_deadlock_pg``.

В10: the facts of the lock map (``ALGO72_TAILS_FACTS_B`` п.2) show NO cycle in these two pairs (the mark takes the group and its memberships, not the student; the leaving takes the student and then the group; the cancellation takes the group,
the payment the membership and a KEY SHARE of the group).  So the expectation is NOT «the loser gets 409»: it is the ACTUAL outcome of each order - the second request WAITS for the lock (``pg_stat_activity``), after the first one
commits it goes on, both succeed (or the second one gets its own plain refusal by the state the first one left), and the result of the base equals the sequential application of the two.  Every ``409 «повторите»`` is a failure here.

World (``test_ledger_freeze_a_pg``): November 2026 (1.11 is a Sunday), the group «5А» Tue + Thu 15:00, 800 000 a month, the common month; the lessons Tue 3, 10, 17, 24 · Thu 5, 12, 19, 26 = 8, 100 000 each.  Today Thu 12.11.
"""
import threading
from datetime import date
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from src.auth import issued_check
from src.auth import leave_service as ls_mod
from src.models.auth import GroupAttendance, StudentGroup, StudentPayment
from tests.money1b_helpers import account, clock_at
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.single_read_world import mark_many  # noqa: F401
from tests.test_ledger_freeze_a_pg import D, THU, no_exams, paid, stand, student  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)
from tests.test_payment_carry_over_pg import engine  # noqa: F401  (engine = fixture)
from tests.test_pay_stale_window_pg import wait_until_blocked_or_done

pytestmark = [needs_pg, pytest.mark.time_limit(180)]
DAY = D(2026, 11, 12)


def _thread(engine, ids, fn):
    out = {}

    def target():
        with Session(engine) as session:
            try:
                stand_in = SimpleNamespace(db=session, org=SimpleNamespace(id=ids["org"]), owner=SimpleNamespace(id=ids["owner"], role="owner"))
                out["response"] = fn(make_client(stand_in, user=stand_in.owner), session)
            except BaseException as exc:  # noqa: BLE001  (reported to the test)
                out["error"] = exc
            finally:
                try:
                    session.rollback()
                except Exception:  # noqa: BLE001
                    pass

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, out


def _finish(*threads):
    for t in threads:
        t.join(timeout=90)
        assert not t.is_alive(), "a request hangs"


def _row(world, g):
    world.db.expire_all()
    return world.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=DAY.isoformat(), lesson_id=THU).first()


def _mark_world(world, fixed_today, monkeypatch, *, open_lesson):
    """Two students of «5А» (28.10); ``leaver`` paid 800 000 on 03.11.  ``open_lesson``: the lesson of Thu 12.11 15:00 is OPEN for a mark (``reconcile``) - then the product does not let anybody leave the group (a lesson is going on)."""
    g = stand(world, fixed_today)
    stay, leaver = student(world, fixed_today, g, "Остаётся", D(2026, 10, 28)), student(world, fixed_today, g, "Уходит", D(2026, 10, 28))
    paid(world, fixed_today, leaver, g, 800_000, D(2026, 11, 3))
    fixed_today(DAY)
    if open_lesson:
        with clock_at("17:00"):
            r = owner(world).post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": DAY.isoformat(), "lessonId": THU})
            assert r.status_code == 200, r.text
    from tests.test_pay2_api_pg import CLOCK_AT

    monkeypatch.setitem(CLOCK_AT, "hhmm", "17:30")          # the wall time of the whole race (the lesson of 15:00 has been held, the leaving is after it); ``fixed_today`` of the next test starts from its own default
    return g, stay, leaver, {"org": str(world.org.id), "owner": str(world.owner.id)}


def _mark_in_thread(client, session, g, stay, leaver, open_first):
    """The way the screen does it: open the lesson (``reconcile``), then save the marks with the version it got.  The clock of the test (``CLOCK_AT``) is ONE for the whole body (set by the test around the threads: two threads must
    not set and restore it against each other)."""
    if open_first:
        r = client.post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": DAY.isoformat(), "lessonId": THU})
        assert r.status_code == 200, r.text
    session.expire_all()
    row = session.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=DAY.isoformat(), lesson_id=THU).first()
    return client.post(f"{API}/org/groups/{g.id}/attendance", json={"lessonDate": DAY.isoformat(), "lessonId": THU, "status": "completed",
                                                                      "records": {str(stay.id): "present", str(leaver.id): "present"}, "expectedVersion": int(row.version or 1)})


def test_a_mark_held_after_its_check_and_the_leaving_of_a_student_of_the_group_the_leaving_waits_and_both_succeed(world, fixed_today, engine, monkeypatch):
    """ORDER 1 (the mark is first, held after ``IssuedWatch.start``: the group and its memberships are locked): the leaving takes the student and asks for the group (FOR UPDATE) - it WAITS (``pg_stat_activity``); after the mark
    commits the leaving goes on.  Hand: the leaver was in the group on 12.11 (the lesson 100 000 of the month 800 000 is his: the mark «был» counts it), he left after it; paid 800 000: charged 800 000 is the whole common month
    (the cell has begun), debt 0, advance 0.  Both 200; the lesson is «completed» with both marks; he is out of the group - the sequential application of the two."""
    g, stay, leaver, ids = _mark_world(world, fixed_today, monkeypatch, open_lesson=True)
    holding, release = threading.Event(), threading.Event()
    real = issued_check.IssuedWatch.measure          # the point: the mark has locked the group and its memberships (``start``) and has not written yet

    def hooked(self):
        holding.set()
        assert release.wait(60), "the holder was never released"
        return real(self)

    monkeypatch.setattr(issued_check.IssuedWatch, "measure", hooked)
    t1, o1 = _thread(engine, ids, lambda client, session: _mark_in_thread(client, session, g, stay, leaver, open_first=False))
    assert holding.wait(60)

    def do_leave(client, session):
        return client.post(f"{API}/org/groups/{g.id}/students/{leaver.id}/leave", json={"settle": [{"membership_id": str(membership(world, leaver, g).id), "action": "keep"}]})

    t2, o2 = _thread(engine, ids, do_leave)
    wait_until_blocked_or_done(engine, t2)
    assert t2.is_alive(), "the leaving did not wait for the lock"
    release.set()
    _finish(t1, t2)
    assert "error" not in o1 and "error" not in o2, (o1.get("error"), o2.get("error"))
    mark, leave = o1["response"], o2["response"]
    assert (mark.status_code, leave.status_code) == (200, 200), (mark.text[:300], leave.text[:300])
    world.db.expire_all()
    row = _row(world, g)
    assert row.status == "completed" and set(row.records.values()) == {"present"} and len(row.records) == 2
    assert membership(world, leaver, g).is_active is False and membership(world, stay, g).is_active is True
    ledger = account(world, membership(world, leaver, g).id, DAY)
    assert (ledger.charged, ledger.debt, ledger.advance) == (400_000, 0, 400_000)          # the stay 28.10 - 12.11 is 4 lessons of 8 (3, 5, 10, 12) = 400 000; 800 000 paid: advance 400 000 stays (``keep``)


def test_the_leaving_held_after_its_locks_and_a_mark_of_the_lesson_the_mark_waits_and_both_succeed(world, fixed_today, engine, monkeypatch):
    """ORDER 2 (the leaving is first, held after it took the student, the group (FOR UPDATE) and the membership; nobody has opened the lesson, so the product lets him leave): the mark asks for the group (``IssuedWatch.start``)
    and WAITS; after the leaving commits the mark goes on - the student is out of the roster by then: the mark of the lesson is still saved with the marks of both (the mark is the teacher's record of the lesson; no 409, no 500).
    Hand: the leaving is the same as in order 1 (4 lessons of 8 counted until 12.11 15:00: the lesson of 12.11 is counted by the clock after it was held).  The result of the base is what the sequential application gives."""
    from src.auth import lesson_not_marked

    g, stay, leaver, ids = _mark_world(world, fixed_today, monkeypatch, open_lesson=False)
    holding, release = threading.Event(), threading.Event()
    real = lesson_not_marked.assert_marked

    def hooked(*a, **k):
        holding.set()
        assert release.wait(60), "the holder was never released"
        return real(*a, **k)

    monkeypatch.setattr(lesson_not_marked, "assert_marked", hooked)

    def do_leave(client, session):
        return client.post(f"{API}/org/groups/{g.id}/students/{leaver.id}/leave", json={"settle": [{"membership_id": str(membership(world, leaver, g).id), "action": "keep"}]})

    t1, o1 = _thread(engine, ids, do_leave)
    assert holding.wait(60)
    t2, o2 = _thread(engine, ids, lambda client, session: _mark_in_thread(client, session, g, stay, leaver, open_first=True))
    wait_until_blocked_or_done(engine, t2)
    assert t2.is_alive(), "the mark did not wait for the lock"
    release.set()
    _finish(t1, t2)
    assert "error" not in o1 and "error" not in o2, (o1.get("error"), o2.get("error"))
    leave, mark = o1["response"], o2["response"]
    assert (leave.status_code, mark.status_code) == (200, 200), (leave.text[:300], mark.text[:300])          # measured: the mark of a lesson of a student who has just left is saved (200)
    world.db.expire_all()
    row = _row(world, g)
    assert row.status == "completed" and len(row.records) == 2 and membership(world, leaver, g).is_active is False
    ledger = account(world, membership(world, leaver, g).id, DAY)
    assert (ledger.charged, ledger.debt, ledger.advance) == (400_000, 0, 400_000)          # the same books as in order 1: 4 lessons of 8 = 400 000, 800 000 paid, advance 400 000 stays (``keep``)


# ---------------------------------------------------------------------------------------------------------------------------- the cancellation of a lesson against a payment of the same group
HOLD_AT = 2          # the call of ``_check_seen`` the payment is held at (the pass of the endpoint that writes)


def _cancel_world(world, fixed_today, recalc=False):
    g = stand(world, fixed_today, **({"recalc_history": [{"from": "min", "on": True}]} if recalc else {}))
    s = student(world, fixed_today, g, "Платит", D(2026, 10, 28))
    fixed_today(DAY)
    return g, membership(world, s, g), {"org": str(world.org.id), "owner": str(world.owner.id)}


def _cancel_body():
    return {"lessonDate": "2026-11-19", "lessonId": THU, "status": "cancelled", "records": {}, "cancellationReason": "Преподаватель заболел", "cancellationKind": "centre"}


def _pay_body():
    return {"amount": 100_000, "paid_on": DAY.isoformat(), "method": "cash"}


def _check(world, g, m, cancel, pay, recalc=False):
    assert (cancel.status_code, pay.status_code) == (200, 201), (cancel.text[:300], pay.text[:300])
    world.db.expire_all()
    row = world.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date="2026-11-19", lesson_id=THU).one()
    assert row.status == "cancelled" and row.cancellation_kind == "centre"
    live = [p.amount for p in world.db.query(StudentPayment).filter_by(membership_id=m.id).all() if p.voided_at is None]
    assert live == [100_000]
    ledger = account(world, m.id, DAY)
    # hand (ALGO-72 Б3-3 д): the common month 800 000 has begun, 100 000 paid.  The centre does NOT recalculate: the cancelled lesson of 19.11 takes nothing off: debt 800 000 - 100 000 = 700 000.
    # The centre recalculates: the lesson costs 800 000 / 8 = 100 000, it is deducted: debt 800 000 - 100 000 (deduction) - 100 000 (paid) = 600 000 - the same in both orders
    want = (800_000, 600_000, 0, 100_000) if recalc else (800_000, 700_000, 0, 0)
    assert (ledger.charged, ledger.debt, ledger.advance, ledger.recalculated) == want
    return ledger


@pytest.mark.parametrize("recalc", [False, True], ids=["no-recalc", "recalc"])
def test_a_payment_held_before_its_write_and_the_cancellation_of_a_lesson_the_cancellation_waits_both_succeed(world, fixed_today, engine, monkeypatch, recalc):
    """ORDER 1: the payment is held after its calculation; the cancellation takes the group (FOR UPDATE) and WAITS for the payment (measured), after the payment commits it goes on; no cycle (the cancellation takes no membership).  Hand: 800 000 a month (the common month, begun), 100 000 paid: debt 700 000 - the lesson of 19.11 cancelled by the centre does not change the
    charge here: without the recalculation of the centre debt 700 000, with it 600 000 (the deduction 100 000) - see ``_check``."""
    import src.auth.payments_service as svc

    g, m, ids = _cancel_world(world, fixed_today, recalc)
    holding, release, calls = threading.Event(), threading.Event(), []
    original = svc.PaymentService._check_seen

    def hooked(kind, expected, now, **fresh):
        if kind == "pay_unpaid":
            calls.append(1)
            if len(calls) == HOLD_AT:
                holding.set()
                assert release.wait(60), "the payment was never released"
        return original(kind, expected, now, **fresh)

    monkeypatch.setattr(svc.PaymentService, "_check_seen", staticmethod(hooked))
    t1, o1 = _thread(engine, ids, lambda client, session: client.post(f"{API}/org/memberships/{m.id}/payments", json=_pay_body()))
    assert holding.wait(60)
    t2, o2 = _thread(engine, ids, lambda client, session: client.post(f"{API}/org/groups/{g.id}/attendance", json=_cancel_body()))
    wait_until_blocked_or_done(engine, t2)
    assert t2.is_alive(), "the cancellation did not wait for the payment"          # it WAITS (measured: the payment holds a lock the group's FOR UPDATE meets); no cycle: nobody is aborted
    release.set()
    _finish(t1, t2)
    assert "error" not in o1 and "error" not in o2, (o1.get("error"), o2.get("error"))
    _check(world, g, m, o2["response"], o1["response"], recalc)


@pytest.mark.parametrize("recalc", [False, True], ids=["no-recalc", "recalc"])
def test_a_cancellation_held_after_its_lock_and_a_payment_of_the_group_the_payment_does_not_wait_both_succeed(world, fixed_today, engine, monkeypatch, recalc):
    """ORDER 2: the cancellation holds the group (FOR UPDATE) and the row of the lesson; the payment goes through while it is held (measured) and both end with the same books as in order 1: 800 000 charged, 100 000 paid, debt 700 000."""
    from src.auth.service import AuthService

    g, m, ids = _cancel_world(world, fixed_today, recalc)
    holding, release = threading.Event(), threading.Event()
    armed = {"on": False}          # a plain flag: the endpoint runs in a worker thread of the application, not in the thread of the test
    real = AuthService._resolved_occurrences_for_group

    def hooked(self, *a, **k):
        if armed["on"]:
            armed["on"] = False
            holding.set()
            assert release.wait(60), "the cancellation was never released"
        return real(self, *a, **k)

    monkeypatch.setattr(AuthService, "_resolved_occurrences_for_group", hooked)

    def do_cancel(client, session):
        armed["on"] = True
        return client.post(f"{API}/org/groups/{g.id}/attendance", json=_cancel_body())

    t1, o1 = _thread(engine, ids, do_cancel)
    assert holding.wait(60)
    t2, o2 = _thread(engine, ids, lambda client, session: client.post(f"{API}/org/memberships/{m.id}/payments", json=_pay_body()))
    t2.join(timeout=60)
    assert not t2.is_alive(), "the payment waited for the cancellation"          # measured: it does NOT wait (the INSERT of its row asks no lock the cancellation's FOR UPDATE of the group meets); it is done while the cancellation is still held
    release.set()
    _finish(t1, t2)
    assert "error" not in o1 and "error" not in o2, (o1.get("error"), o2.get("error"))
    _check(world, g, m, o1["response"], o2["response"], recalc)
