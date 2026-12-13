"""ALGO-82: the window of a payment opened BEFORE another entry is refused by the existing rule «the sum changed» (409 ``BALANCE_CHANGED``, the words ``tx.stale_text``).
The window sends the PAIR the calculation of the window showed (``due.unpaid``, ``due.advance``) as ``expected_unpaid`` / ``expected_advance``; the server compares it with the books of NOW under the lock of the
membership, in the REAL pass of ``run_with_effects`` (after ``_guard_duplicate``, before the ceiling of a student who left).  Every test goes the way of a person: the window's calculation (GET preview), then a
write by the endpoint of another administrator, then the stale window's «Внести»."""
import threading
from datetime import timedelta
from uuid import uuid4

import pytest

from src.auth import money_effects
from src.auth.payments_schemas import PaymentCreate
from src.auth.payments_service import PaymentError, PaymentService
from src.models.auth import StudentPayment

from tests.money1b_helpers import add
from tests.test_payment_carry_over_pg import engine, run_in_thread, wait_until_blocked  # noqa: F401  (engine = fixture)
from tests.pg_world import give_group_price, make_group, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, D, TODAY, e1_world, fixed_today, membership, owner, post_payment, preview, seed_payment, settings_block, stay  # noqa: F401

pytestmark = [needs_pg, pytest.mark.time_limit(120)]


def window(w, m, **params):
    """What the window shows when it is opened: the pair of its ``due`` block."""
    due = preview(w, m, **params)["due"]
    return {"expected_unpaid": due["unpaid"], "expected_advance": due["advance"]}


def pay(w, m, amount, seen=None, key=None, expect=201, **extra):
    body = {"amount": amount, "paid_on": TODAY.isoformat(), "method": "cash", **(seen or {}), **extra}
    r = owner(w).post(f"{API}/org/memberships/{m.id}/payments", json=body, headers={"Idempotency-Key": key or str(uuid4())})
    assert r.status_code == expect, r.text
    return r.json()


def live(w, m):
    w.db.expire_all()
    return sorted(int(p.amount) for p in w.db.query(StudentPayment).filter_by(membership_id=m.id, voided_at=None))


def refused(r, debt=None, advance=None):
    assert r["code"] == "BALANCE_CHANGED", r
    assert debt is None or r["debt"] == debt, r
    assert advance is None or r["advance"] == advance, r


def test_a_window_opened_before_another_payment_is_refused_and_nothing_is_written(world, fixed_today):
    m = e1_world(world)                                                    # the debt 769 000, paid 231 000
    seen = window(world, m)
    assert seen == {"expected_unpaid": 769_000, "expected_advance": 0}
    pay(world, m, 300_000)                                                 # ANOTHER administrator pays while this window is open
    before = live(world, m)
    r = owner(world).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 300_000, "paid_on": TODAY.isoformat(), "method": "cash", **seen}, headers={"Idempotency-Key": str(uuid4())})
    assert r.status_code == 409, r.text
    d = r.json()["detail"]
    refused(d, debt=469_000, advance=0)
    assert d["message"] == "Сумма изменилась — обновите: было 769\xa0000\xa0сум, сейчас 469\xa0000\xa0сум", d["message"]
    assert live(world, m) == before == [231_000, 300_000]                  # not written
    fresh = window(world, m)                                               # the window asks again and the same «Внести» goes through
    assert fresh == {"expected_unpaid": 469_000, "expected_advance": 0}
    pay(world, m, 300_000, fresh)
    assert live(world, m) == [231_000, 300_000, 300_000]


def test_the_same_key_with_stale_numbers_is_a_duplicate_not_a_stale_window(world, fixed_today):
    m = e1_world(world)
    seen = window(world, m)
    key = str(uuid4())
    first = pay(world, m, 300_000, seen, key=key)
    r = owner(world).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 300_000, "paid_on": TODAY.isoformat(), "method": "cash", **seen}, headers={"Idempotency-Key": key})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "DUPLICATE_PAYMENT" and r.json()["detail"]["payment_id"] == first["payment"]["id"], r.text
    assert live(world, m) == [231_000, 300_000]


def test_an_old_client_without_the_pair_is_taken_as_before(world, fixed_today):
    m = e1_world(world)
    pay(world, m, 100_000)
    pay(world, m, 100_000, key=str(uuid4()))                                # no numbers: no check (scripts, old screens)
    r = owner(world).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 50_000, "paid_on": TODAY.isoformat(), "method": "cash", "expected_unpaid": None, "expected_advance": None})
    assert r.status_code == 201, r.text
    assert live(world, m) == [50_000, 100_000, 100_000, 231_000]


def test_a_wrong_type_of_the_pair_is_422(world, fixed_today):
    m = e1_world(world)
    for bad in ("769000", 1.5, True):
        r = owner(world).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 1_000, "paid_on": TODAY.isoformat(), "method": "cash", "expected_unpaid": bad})
        assert r.status_code == 422, (bad, r.text)
    assert live(world, m) == [231_000]


def test_a_fresh_window_passes_in_every_mode_of_the_centre_pair_checked(world, fixed_today):
    m = e1_world(world)
    seen = window(world, m, amount=100_000)
    pay(world, m, 100_000, seen)
    assert live(world, m) == [100_000, 231_000]


def stale_post(w, m, amount, seen, expect=409):
    r = owner(w).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": amount, "paid_on": TODAY.isoformat(), "method": "cash", **seen}, headers={"Idempotency-Key": str(uuid4())})
    assert r.status_code == expect, r.text
    return r.json()["detail"] if expect == 409 else r.json()


# ---- between the passes of ``run_with_effects`` -------------------------------------------------------------------------------------------------------------


def test_another_payment_between_the_trial_pass_and_the_real_pass_is_refused_in_the_real_one(world, fixed_today, monkeypatch):
    """``run_with_effects`` runs the action twice: the trial pass (rolled back) and the real one.  The numbers match in the trial; ANOTHER administrator pays between the passes: the REAL pass refuses and only his payment stands."""
    m = e1_world(world)
    seen = window(world, m)
    state = {"trial_passed": False, "inner": False}
    original = money_effects.MembershipProbe.block

    def between_the_passes(self, *a, **k):      # ``block`` is read right after the trial pass and its rollback, before the real pass
        result = original(self, *a, **k)
        if not state["inner"] and not state["trial_passed"]:                  # the trial pass of the stale request is over and it PASSED (a refusal would have left before this point)
            state["trial_passed"] = True
            state["inner"] = True
            try:
                pay(world, m, 300_000)                                       # the other administrator, by the endpoint (his own two passes run with ``inner``)
            finally:
                state["inner"] = False
        return result

    monkeypatch.setattr(money_effects.MembershipProbe, "block", between_the_passes)
    d = stale_post(world, m, 300_000, seen)
    refused(d, debt=469_000, advance=0)
    assert state["trial_passed"]                                             # the trial pass took the numbers; the REAL pass, under the lock of the membership, refused
    assert live(world, m) == [231_000, 300_000]


# ---- the advance: a payment ahead at «к оплате 0» changes only the advance -----------------------------------------------------------------------------------


def test_a_payment_ahead_at_nothing_to_pay_changes_only_the_advance_and_the_second_administrator_is_refused(world, fixed_today):
    m = e1_world(world)
    pay(world, m, 769_000)
    a, b = window(world, m), window(world, m)                                # two administrators open the window: «к оплате 0», advance 0
    assert a == b == {"expected_unpaid": 0, "expected_advance": 0}
    pay(world, m, 500_000, a)                                                # the first pays a period ahead: «к оплате» stays 0, the advance grows
    d = stale_post(world, m, 500_000, b)
    refused(d, debt=0, advance=500_000)
    assert d["message"] == "Аванс изменился: было 0\xa0сум, сейчас 500\xa0000\xa0сум", d["message"]
    assert live(world, m) == [231_000, 500_000, 769_000]
    pay(world, m, 500_000, window(world, m))                                 # a fresh window of the second one goes through
    assert live(world, m)[-2:] == [500_000, 769_000] and len(live(world, m)) == 4


def test_the_unpaid_is_checked_before_the_advance(world, fixed_today):
    m = e1_world(world)
    pay(world, m, 769_000)
    pay(world, m, 500_000)                                                   # advance 500 000, unpaid 0
    d = stale_post(world, m, 1_000, {"expected_unpaid": 123, "expected_advance": 7})
    assert d["message"].startswith("Сумма изменилась — обновите: было 123"), d["message"]       # «к оплате» first
    d = stale_post(world, m, 1_000, {"expected_unpaid": 0, "expected_advance": 7})
    assert d["message"].startswith("Аванс изменился: было 7"), d["message"]
    assert len(live(world, m)) == 3


# ---- what another administrator does between the window and the write -------------------------------------------------------------------------------------------


def test_a_void_by_another_administrator_between_the_window_and_the_write_is_refused(world, fixed_today):
    m = e1_world(world)
    first = pay(world, m, 300_000)
    seen = window(world, m)                                                  # 469 000
    assert owner(world).post(f"{API}/org/payments/{first['payment']['id']}/void", json={"reason": "ошибка"}).status_code == 200
    refused(stale_post(world, m, 100_000, seen), debt=769_000, advance=0)
    assert live(world, m) == [231_000]


def test_a_write_off_by_another_administrator_between_the_window_and_the_write_is_refused(world, fixed_today):
    m = e1_world(world)
    seen = window(world, m)                                                  # 769 000
    r = owner(world).post(f"{API}/org/memberships/{m.id}/writeoffs", json={"amount": 100_000, "reason": "договорённость"})
    assert r.status_code == 201, r.text
    refused(stale_post(world, m, 100_000, seen), debt=669_000, advance=0)
    assert live(world, m) == [231_000]


def test_a_refund_by_another_administrator_and_the_order_of_the_refusals_for_a_student_who_left(world, fixed_today):
    """The student left with an advance 367 000 (the case of ``test_e7``); the window of a payment shows (0, 367 000); another administrator refunds it all.  The stale «Внести» is refused by the NUMBERS first
    (the books of now: advance 0); with the fresh pair it is the rule of a student who left that speaks (``NOTHING_TO_PAY``: debt 0, nothing to take) - a payment of a student who left is the debt only."""
    fixed_today(D(2026, 10, 25))
    m = e1_world(world)
    seed_payment(world, m, 790_000, TODAY, receipt_no=18)
    stay(world, m, D(2026, 9, 15), D(2026, 10, 25))
    seen = window(world, m)
    assert seen == {"expected_unpaid": 0, "expected_advance": 367_000}
    assert owner(world).post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": 367_000, "method": "cash", "reason": "ученик ушёл"}).status_code == 201
    refused(stale_post(world, m, 1_000, seen), debt=0, advance=0)
    r = owner(world).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 1_000, "paid_on": TODAY.isoformat(), "method": "cash", **window(world, m)})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "NOTHING_TO_PAY", r.text
    assert live(world, m) == [231_000, 790_000]


def test_a_cancelled_refund_by_another_administrator_is_refused(world, fixed_today):
    fixed_today(D(2026, 10, 25))
    m = e1_world(world)
    seed_payment(world, m, 790_000, TODAY, receipt_no=18)
    stay(world, m, D(2026, 9, 15), D(2026, 10, 25))
    refund = owner(world).post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": 367_000, "method": "cash", "reason": "ученик ушёл"}).json()
    seen = window(world, m)                                                  # (0, 0)
    assert owner(world).post(f"{API}/org/refunds/{refund['refund']['id']}/void", json={"reason": "ошибка"}).status_code == 200
    refused(stale_post(world, m, 1_000, seen), debt=0, advance=367_000)


# ---- the clock: midnight ------------------------------------------------------------------------------------------------------------------------------------


def test_midnight_into_a_new_period_refuses_with_the_numbers_of_the_new_day_and_the_same_numbers_pass(world, fixed_today):
    m = e1_world(world)
    fixed_today(D(2026, 11, 14))
    seen = window(world, m)                                                  # the last day of the period 15.10 - 14.11
    fixed_today(D(2026, 11, 15))                                             # midnight: the new period begins, the number grows
    today = window(world, m)
    assert today["expected_unpaid"] > seen["expected_unpaid"]
    d = stale_post(world, m, 100_000, seen)
    refused(d, debt=today["expected_unpaid"], advance=0)
    assert live(world, m) == [231_000]
    fixed_today(D(2026, 10, 21))
    seen = window(world, m)
    fixed_today(D(2026, 10, 22))                                             # an ordinary midnight inside the period: the numbers are the same
    assert window(world, m) == seen
    r = owner(world).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 100_000, "paid_on": "2026-10-22", "method": "cash", **seen}, headers={"Idempotency-Key": str(uuid4())})
    assert r.status_code == 201, r.text


# ---- the intersections (LESSONS 156): a payment against a transfer, a pause, a change of the price -------------------------------------------------------


def test_a_transfer_of_the_student_between_the_window_and_the_write_is_refused(world, fixed_today):
    m = e1_world(world)
    group_b = make_group(world.db, world.org, world.teacher, "Группа B")
    group_b.schedule = []
    give_group_price(world.db, group_b, 400_000, valid_from=D(2026, 1, 1))
    world.db.commit()
    seen = window(world, m)
    world.svc.add_student_to_group(str(world.org.id), str(group_b.id), str(world.students[0].id), mode="transfer", actor_id=str(world.owner.id), payments_detail=True, money_right=True, from_group_id=str(world.group.id))
    now = window(world, m)
    assert now != seen, (now, seen)                                         # the transfer moved the money of the old group
    d = stale_post(world, m, 100_000, seen)
    refused(d, debt=now["expected_unpaid"], advance=now["expected_advance"])
    assert live(world, m) == [231_000]


def test_a_pause_between_the_window_and_the_write_is_refused_when_it_moves_the_numbers_and_taken_when_it_does_not(world, fixed_today):
    m = e1_world(world)
    seen = window(world, m)
    r = owner(world).post(f"{API}/org/memberships/{m.id}/pauses", json={"first_day": (TODAY - timedelta(days=5)).isoformat(), "last_day": (TODAY - timedelta(days=2)).isoformat()})
    assert r.status_code == 201, r.text
    now = window(world, m)
    if now != seen:
        refused(stale_post(world, m, 100_000, seen), debt=now["expected_unpaid"], advance=now["expected_advance"])
        assert live(world, m) == [231_000]
    else:
        pay(world, m, 100_000, seen)                                         # the numbers did not move: nothing to be stale about
        assert live(world, m) == [100_000, 231_000]


def test_a_change_of_the_price_between_the_window_and_the_write_is_refused_when_it_moves_the_numbers(world, fixed_today):
    e1_world(world)
    third = make_group(world.db, world.org, world.teacher, "Третья")        # a group where nobody has paid yet: the price of its period may be moved back to its start
    third.schedule = world.group.schedule
    give_group_price(world.db, third, 500_000, valid_from=D(2026, 1, 1))
    world.db.commit()
    add(world, world.students[2], group=third)
    m = membership(world, world.students[2], third)
    stay(world, m, D(2026, 10, 15))
    seen = window(world, m)
    assert seen == {"expected_unpaid": 500_000, "expected_advance": 0}
    r = owner(world).put(f"{API}/org/groups/{third.id}/price", json={"amount": 600_000, "valid_from": "2026-10-15", "confirm_unusual": True})
    assert r.status_code == 200, r.text
    now = window(world, m)
    assert now["expected_unpaid"] == 600_000, now
    refused(stale_post(world, m, 100_000, seen), debt=600_000, advance=0)
    assert live(world, m) == []


def test_a_price_that_begins_later_moves_no_numbers_and_the_window_goes_through(world, fixed_today):
    m = e1_world(world)
    seen = window(world, m)
    r = owner(world).put(f"{API}/org/groups/{world.group.id}/price", json={"amount": 600_000, "valid_from": "2026-12-01", "confirm_unusual": True})
    assert r.status_code == 200, r.text
    assert window(world, m) == seen
    pay(world, m, 100_000, seen)
    assert live(world, m) == [100_000, 231_000]


# ---- «Пакеты уроков»: a pause of ANOTHER membership of the student ---------------------------------------------------------------------------------------


def test_lessons_packages_a_pause_of_another_membership_gives_no_false_refusal(world, fixed_today):
    from src.models.auth import GroupAttendance

    settings_block(world, period_mode="lessons", lessons_per_payment=12, accounting_start_date="2026-09-01", billing_history=[{"from": "min", "period_mode": "lessons", "lessons_per_payment": 12}])
    give_group_price(world.db, world.group, 600_000, valid_from=D(2026, 1, 1))
    other = make_group(world.db, world.org, world.teacher, "Вторая")
    give_group_price(world.db, other, 300_000, valid_from=D(2026, 1, 1))
    world.db.commit()
    m = membership(world)
    stay(world, m, D(2026, 9, 25))
    s1 = world.students[0]
    add(world, s1, group=other)
    m2 = membership(world, s1, other)
    stay(world, m2, D(2026, 9, 25))
    for d in (D(2026, 9, 25), D(2026, 9, 28), D(2026, 9, 30), D(2026, 10, 2), D(2026, 10, 5), D(2026, 10, 7)):
        world.db.add(GroupAttendance(org_id=world.org.id, group_id=world.group.id, lesson_date=d.isoformat(), lesson_id=f"s{d.isoweekday()}", status="completed",
                                     records={str(s1.id): "present"}, roster_snapshot=[{"student_id": str(s1.id)}]))
    world.db.commit()
    seen = window(world, m)
    assert seen["expected_unpaid"] == 300_000                                # 6 held lessons of 50 000
    r = owner(world).post(f"{API}/org/memberships/{m2.id}/pauses", json={"first_day": (TODAY - timedelta(days=5)).isoformat(), "last_day": (TODAY - timedelta(days=2)).isoformat()})
    assert r.status_code == 201, r.text
    assert window(world, m) == seen                                          # the window and the write count the same books
    pay(world, m, 300_000, seen)
    assert live(world, m) == [300_000]


# ---- the race of two payments at the point where one holds the lock of the membership --------------------------------------------------------------------------


def race(world, engine, monkeypatch, first_amount, second_amount, seen):
    """The FIRST caller of ``create_payment`` is held at ``_guard_duplicate`` (it has the lock of the membership); the second starts and waits for the lock; then the first goes on.  No ``sleep``: the second is
    waiting when ``pg_stat_activity`` says so.  Returns the outcomes (first, second)."""
    import src.auth.payments_service as svc

    org, actor = str(world.org.id), str(world.owner.id)
    holding, release, taken = threading.Event(), threading.Event(), []
    guard = threading.Lock()
    original = svc.PaymentService._guard_duplicate

    def hooked(self, *a, **k):
        with guard:
            me = not taken
            taken.append(1)
        if me:
            holding.set()
            assert release.wait(30), "the race was never released"
        return original(self, *a, **k)

    monkeypatch.setattr(svc.PaymentService, "_guard_duplicate", hooked)
    body = lambda amount: PaymentCreate(amount=amount, paid_on=TODAY, method="cash", **seen)  # noqa: E731
    t1, o1 = run_in_thread(engine, lambda s: PaymentService(s).create_payment(org, m_of(world).id, actor, body(first_amount), uuid4(), actor_role="owner"))
    assert holding.wait(30)
    t2, o2 = run_in_thread(engine, lambda s: PaymentService(s).create_payment(org, m_of(world).id, actor, body(second_amount), uuid4(), actor_role="owner"))
    wait_until_blocked(engine)
    release.set()
    for t in (t1, t2):
        t.join(timeout=60)
        assert not t.is_alive()
    return o1, o2


def m_of(world):
    return membership(world)


@pytest.mark.parametrize("a_first", [True, False])
def test_two_windows_with_the_same_numbers_race_exactly_one_wins_in_both_orders(world, fixed_today, engine, monkeypatch, a_first):
    m = e1_world(world)
    seen = window(world, m)
    first, second = (300_000, 200_000) if a_first else (200_000, 300_000)
    o1, o2 = race(world, engine, monkeypatch, first, second, seen)
    assert "value" in o1 and "error" not in o1, o1                           # the holder of the lock wins
    assert isinstance(o2.get("error"), PaymentError) and o2["error"].code == "BALANCE_CHANGED", o2
    assert o2["error"].extra["debt"] == 769_000 - first and o2["error"].extra["advance"] == 0
    assert live(world, m) == sorted([231_000, first])                        # exactly one of the two is written, and it is the first


def test_a_window_without_numbers_wins_the_race_a_window_with_stale_numbers_loses(world, fixed_today, engine, monkeypatch):
    m = e1_world(world)
    seen = window(world, m)
    import src.auth.payments_service as svc

    org, actor = str(world.org.id), str(world.owner.id)
    holding, release = threading.Event(), threading.Event()
    state = {"n": 0}
    original = svc.PaymentService._guard_duplicate

    def hooked(self, *a, **k):
        state["n"] += 1
        if state["n"] == 1:
            holding.set()
            assert release.wait(30)
        return original(self, *a, **k)

    monkeypatch.setattr(svc.PaymentService, "_guard_duplicate", hooked)
    t1, o1 = run_in_thread(engine, lambda s: PaymentService(s).create_payment(org, m.id, actor, PaymentCreate(amount=100_000, paid_on=TODAY, method="cash"), uuid4(), actor_role="owner"))
    assert holding.wait(30)
    t2, o2 = run_in_thread(engine, lambda s: PaymentService(s).create_payment(org, m.id, actor, PaymentCreate(amount=100_000, paid_on=TODAY, method="cash", **seen), uuid4(), actor_role="owner"))
    wait_until_blocked(engine)
    release.set()
    for t in (t1, t2):
        t.join(timeout=60)
    assert "value" in o1 and isinstance(o2.get("error"), PaymentError) and o2["error"].code == "BALANCE_CHANGED", (o1, o2)
    assert live(world, m) == [100_000, 231_000]


# ---- the screens that send a number taken from a LIST ROW (ALGO-82 14.6): a CHARACTERIZING probe, not fixed ------------------------------------------------------


def test_writeoff_and_refund_windows_send_the_number_of_the_list_row_probe(world, fixed_today):
    """14.6 (characterizing): ``writeoff-dialog.tsx`` / ``refund-dialog.tsx`` send ``expected_debt`` / ``expected_refundable`` taken from the ROW of the list, not from a calculation of the window.  The server compares them with the
    books of now (``_check_seen``): when the row of the list and the books say the SAME number, the write passes; when a row of a list is behind the books (ALGO-77: a list that counts another number than the card), it is a FALSE refusal.
    The probe pins what the list row and the books say today for one student, and what the server does with a row that is behind."""
    m = e1_world(world)
    row = owner(world).get(f"{API}/org/students/{world.students[0].id}/memberships").json()[0]
    books = preview(world, m)["due"]["unpaid"]
    assert row["unpaid"] == books == 769_000                                 # today the list row and the books agree
    behind = row["unpaid"] - 100_000                                         # a row that is behind (the list is older / counts otherwise)
    r = owner(world).post(f"{API}/org/memberships/{m.id}/writeoffs", json={"amount": 10_000, "reason": "льгота", "expected_debt": behind})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "BALANCE_CHANGED" and r.json()["detail"]["debt"] == books, r.text      # a FALSE refusal if the row is wrong
    r = owner(world).post(f"{API}/org/memberships/{m.id}/writeoffs", json={"amount": 10_000, "reason": "льгота", "expected_debt": row["unpaid"]})
    assert r.status_code == 201, r.text
    assert row["unpaid"] == 769_000 and live(world, m) == [231_000]
