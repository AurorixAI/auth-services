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
    assert d["message"] == "Пока окно было открыто, сумма к оплате изменилась: было 769\xa0000\xa0сум, сейчас 469\xa0000\xa0сум. Проверьте и нажмите «Внести» ещё раз.", d["message"]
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
    assert d["message"] == "Пока окно было открыто, аванс ученика изменился: было 0\xa0сум, сейчас 500\xa0000\xa0сум. Проверьте и нажмите «Внести» ещё раз.", d["message"]
    assert live(world, m) == [231_000, 500_000, 769_000]
    pay(world, m, 500_000, window(world, m))                                 # a fresh window of the second one goes through
    assert live(world, m)[-2:] == [500_000, 769_000] and len(live(world, m)) == 4


def test_the_unpaid_is_checked_before_the_advance(world, fixed_today):
    m = e1_world(world)
    pay(world, m, 769_000)
    pay(world, m, 500_000)                                                   # advance 500 000, unpaid 0
    d = stale_post(world, m, 1_000, {"expected_unpaid": 123, "expected_advance": 7})
    assert d["message"] == "Пока окно было открыто, оплата уже внесена: было 123\xa0сум, сейчас платить нечего.", d["message"]       # «к оплате» first (now 0: the phrase of «already paid»)
    d = stale_post(world, m, 1_000, {"expected_unpaid": 0, "expected_advance": 7})
    assert d["message"] == "Пока окно было открыто, аванс ученика изменился: было 7\xa0сум, сейчас 500\xa0000\xa0сум. Проверьте и нажмите «Внести» ещё раз.", d["message"]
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


def lessons_world_with_6_held(world):
    """«Пакеты уроков» (12 lessons a package), the price 600 000 -> 50 000 a lesson; the student is in the group from 25.09 and 6 lessons are HELD: 25.09, 28.09, 30.09, 02.10 (he was there) and 05.10, 07.10 (he was absent: a pause may cover a lesson he did not attend, never one he did); nothing paid."""
    from src.models.auth import GroupAttendance

    settings_block(world, period_mode="lessons", lessons_per_payment=12, accounting_start_date="2026-09-01", billing_history=[{"from": "min", "period_mode": "lessons", "lessons_per_payment": 12}])
    give_group_price(world.db, world.group, 600_000, valid_from=D(2026, 1, 1))
    world.db.commit()
    m = membership(world)
    stay(world, m, D(2026, 9, 25))
    s1 = world.students[0]
    for d in (D(2026, 9, 25), D(2026, 9, 28), D(2026, 9, 30), D(2026, 10, 2), D(2026, 10, 5), D(2026, 10, 7)):
        world.db.add(GroupAttendance(org_id=world.org.id, group_id=world.group.id, lesson_date=d.isoformat(), lesson_id=f"s{d.isoweekday()}", status="completed",
                                     records={str(s1.id): "present" if d < D(2026, 10, 5) else "absent"}, roster_snapshot=[{"student_id": str(s1.id)}]))
    world.db.commit()
    return m


def pause(world, m, first, last):
    r = owner(world).post(f"{API}/org/memberships/{m.id}/pauses", json={"first_day": first.isoformat(), "last_day": last.isoformat()})
    assert r.status_code == 201, r.text


def test_a_pause_over_held_lessons_between_the_window_and_the_write_is_refused_with_the_new_number(world, fixed_today):
    """HAND CALCULATION (``_counted_without_pauses``: a lesson held on a day of a pause is not charged): 6 held lessons x 50 000 = 300 000 before; the pause 05.10 - 07.10 holds 2 of them (Mon 05.10 and Wed 07.10)
    -> 4 held x 50 000 = 200 000 «к оплате», the advance 0.  The window saw 300 000; the write is refused by the rule «the sum changed» with 200 000 and nothing is written."""
    m = lessons_world_with_6_held(world)
    seen = window(world, m)
    assert seen == {"expected_unpaid": 300_000, "expected_advance": 0}
    pause(world, m, D(2026, 10, 5), D(2026, 10, 7))
    d = stale_post(world, m, 100_000, seen)
    refused(d, debt=200_000, advance=0)
    assert d["message"] == "Пока окно было открыто, сумма к оплате изменилась: было 300\xa0000\xa0сум, сейчас 200\xa0000\xa0сум. Проверьте и нажмите «Внести» ещё раз.", d["message"]
    assert live(world, m) == []


def test_a_pause_over_days_without_held_lessons_moves_no_numbers_and_the_window_goes_through(world, fixed_today):
    """HAND CALCULATION: the pause 13.10 - 15.10 holds no held lesson (the held ones are 25.09 - 07.10) -> still 6 x 50 000 = 300 000, the advance 0: the pair of the window is the pair of the books, the payment is taken."""
    m = lessons_world_with_6_held(world)
    seen = window(world, m)
    assert seen == {"expected_unpaid": 300_000, "expected_advance": 0}
    pause(world, m, D(2026, 10, 13), D(2026, 10, 15))
    assert window(world, m) == seen                                          # asserted, not branched on: the pause moved nothing
    pay(world, m, 100_000, seen)
    assert live(world, m) == [100_000]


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


def wait_until_blocked_or_done(engine, thread, seconds=30):
    """Until a request waits for a lock (``pg_stat_activity``) or ``thread`` has finished; bounded."""
    import time

    from sqlalchemy import text

    deadline = time.time() + seconds
    while time.time() < deadline and thread.is_alive():
        with engine.connect() as conn:
            if conn.execute(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")).scalar_one():
                return
        thread.join(timeout=0.05)


def m_of(world):
    return membership(world)


@pytest.mark.parametrize("a_first", [True, False])
def test_two_windows_with_the_same_numbers_race_the_holder_of_the_lock_wins_whatever_the_amounts(world, fixed_today, engine, monkeypatch, a_first):
    """The order of ARRIVAL is one here (the first caller holds the lock, the second waits for it); the parameter swaps the AMOUNTS only.  The other order of arrival is the next test."""
    m = e1_world(world)
    seen = window(world, m)
    first, second = (300_000, 200_000) if a_first else (200_000, 300_000)
    o1, o2 = race(world, engine, monkeypatch, first, second, seen)
    assert "value" in o1 and "error" not in o1, o1                           # the holder of the lock wins
    assert isinstance(o2.get("error"), PaymentError) and o2["error"].code == "BALANCE_CHANGED", o2
    assert o2["error"].extra["debt"] == 769_000 - first and o2["error"].extra["advance"] == 0
    assert live(world, m) == sorted([231_000, first])                        # exactly one of the two is written, and it is the first


def test_two_windows_with_the_same_numbers_race_the_second_writes_whole_before_the_first_takes_the_lock_and_the_first_is_refused(world, fixed_today, engine, monkeypatch):
    """The OTHER order of the race: the first caller is held BEFORE the lock of the membership (at ``_method_of``, which ``create_payment`` calls right before ``_membership(lock=True)``); the second caller goes
    through whole and is written; the first is released and takes the lock only now - its window is stale and it is refused with the books of now.  Hand calculation: the debt 769 000, the second pays 200 000 ->
    569 000 now; the first window saw 769 000 -> ``BALANCE_CHANGED``, debt 569 000; only 231 000 and 200 000 are written."""
    import src.auth.payments_service as svc

    m = e1_world(world)
    seen = window(world, m)
    org, actor = str(world.org.id), str(world.owner.id)
    holding, release, taken = threading.Event(), threading.Event(), []
    guard = threading.Lock()
    original = svc.PaymentService._method_of

    def hooked(self, *a, **k):
        with guard:
            me = not taken
            taken.append(1)
        if me:
            holding.set()
            assert release.wait(30), "the race was never released"
        return original(*a, **k)

    monkeypatch.setattr(svc.PaymentService, "_method_of", hooked)
    body = lambda amount: PaymentCreate(amount=amount, paid_on=TODAY, method="cash", **seen)  # noqa: E731
    t1, o1 = run_in_thread(engine, lambda s: PaymentService(s).create_payment(org, m.id, actor, body(300_000), uuid4(), actor_role="owner"))
    assert holding.wait(30)
    t2, o2 = run_in_thread(engine, lambda s: PaymentService(s).create_payment(org, m.id, actor, body(200_000), uuid4(), actor_role="owner"))
    t2.join(timeout=60)
    assert not t2.is_alive() and "value" in o2 and "error" not in o2, o2      # the second went through whole while the first was held before the lock
    release.set()
    t1.join(timeout=60)
    assert not t1.is_alive()
    assert isinstance(o1.get("error"), PaymentError) and o1["error"].code == "BALANCE_CHANGED", o1
    assert o1["error"].extra["debt"] == 569_000 and o1["error"].extra["advance"] == 0
    assert live(world, m) == [200_000, 231_000]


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


# ---- 15.6: a write in ANOTHER membership of the same student between ``before`` and the payment: a CHARACTERIZING probe (the code is not fixed) ----------------------------------------------------------


def test_probe_a_transfer_of_the_student_while_a_payment_of_the_old_group_holds_the_lock_after_its_calculation(world, fixed_today, engine, monkeypatch):
    """15.6.  The payment of membership A (the service called straight: one pass) is held right after ``before`` was calculated, at the comparison of the pair (``_check_seen`` for «к оплате»).  The transfer of the same student A -> B (a write in ANOTHER membership that changes the numbers of A: the money of A moves) is started in another transaction; then the payment is released.
    The probe pins what the database does: does the transfer wait for the lock of A (the two are ORDERED: the transfer comes after the payment) or does it go through while the payment holds the lock (the payment is written
    on the books that no longer exist)."""
    import src.auth.payments_service as svc
    from src.auth.service import AuthService

    m = e1_world(world)
    group_b = make_group(world.db, world.org, world.teacher, "Группа B")
    group_b.schedule = []
    give_group_price(world.db, group_b, 400_000, valid_from=D(2026, 1, 1))
    world.db.commit()
    seen = window(world, m)
    org, actor = str(world.org.id), str(world.owner.id)
    holding, release, calls = threading.Event(), threading.Event(), []
    original = svc.PaymentService._check_seen

    def hooked(kind, expected, now, **fresh):
        if kind == "pay_unpaid":
            calls.append(1)
            if len(calls) == 1:                                              # the service is called straight (one pass, no trial pass of the endpoint)
                holding.set()
                assert release.wait(30), "the probe was never released"
        return original(kind, expected, now, **fresh)

    monkeypatch.setattr(svc.PaymentService, "_check_seen", staticmethod(hooked))
    t1, o1 = run_in_thread(engine, lambda s: PaymentService(s).create_payment(org, m.id, actor, PaymentCreate(amount=100_000, paid_on=TODAY, method="cash", **seen), uuid4(), actor_role="owner"))
    assert holding.wait(30)
    t2, o2 = run_in_thread(engine, lambda s: AuthService(s).add_student_to_group(org, str(group_b.id), str(world.students[0].id), mode="transfer", actor_id=actor, payments_detail=True, money_right=True, from_group_id=str(world.group.id)))
    wait_until_blocked_or_done(engine, t2)
    transfer_went_through_while_held = not t2.is_alive()
    release.set()
    for t in (t1, t2):
        t.join(timeout=60)
        assert not t.is_alive()
    world.db.expire_all()
    outcome = ("value" in o1, "value" in o2, tuple(live(world, m)), membership(world).is_active)
    # What the probe saw on 13.12 (PostgreSQL 15): the transfer WAITED for the lock of A (it did not go through while the payment held it), then the two met in a DEADLOCK: the payment (membership -> student, FOR KEY SHARE on
    # the student row) against the transfer (student -> membership): PostgreSQL aborted the transfer (``DeadlockDetected``, a raw ``OperationalError`` at the service), the payment was written on the books it had computed.
    # Every outcome of the three is CONSISTENT (no payment on books the transfer has already changed, no half transfer); which one is the victim is up to PostgreSQL, so the table lists them all and nothing else passes.
    consistent = {(True, False, (100_000, 231_000), True),        # the payment wins, the transfer is the deadlock victim (what was seen)
                  (False, True, (231_000,), False),                # the transfer wins, the payment is the victim (``ConcurrentEdit``) and nothing of it is written
                  (True, True, (100_000, 231_000), False)}        # both go through ORDERED: the payment first, the transfer after
    assert not transfer_went_through_while_held
    assert outcome in consistent, (outcome, repr(o1.get("error"))[:200], repr(o2.get("error"))[:200])


def test_probe_a_payment_in_another_membership_of_the_student_moves_no_number_of_this_one(world, fixed_today):
    """15.6, the second half: besides a transfer, no other write of ANOTHER membership of the student reaches the numbers of this one: a payment, a forgiveness in B leave the pair of A as it was (the books are per membership;
    the only thing that links two memberships is a transfer).  Pinned here, not fixed."""
    m = e1_world(world)
    group_b = make_group(world.db, world.org, world.teacher, "Группа B")
    group_b.schedule = []
    give_group_price(world.db, group_b, 400_000, valid_from=D(2026, 1, 1))
    world.db.commit()
    world.svc.add_student_to_group(str(world.org.id), str(group_b.id), str(world.students[0].id), mode="add", actor_id=str(world.owner.id), payments_detail=True, money_right=True)
    mb = membership(world, world.students[0], group_b)
    seen = window(world, m)
    pay(world, mb, 100_000, window(world, mb))
    assert window(world, m) == seen
    assert owner(world).post(f"{API}/org/memberships/{mb.id}/writeoffs", json={"amount": 10_000, "reason": "договорённость"}).status_code == 201      # a forgiveness in B
    assert window(world, m) == seen
    pay(world, m, 100_000, seen)                                             # the window of A is still the truth


def test_refund_window_sends_the_advance_of_the_list_row_probe(world, fixed_today):
    """15.5 (characterizing, like the forgiveness probe above): ``refund-dialog.tsx:~42`` takes the sum of the window from ``row.advance`` of the LIST (``/org/students/{id}/memberships``), not from a calculation of the window, and sends it
    as ``expected_refundable``.  The student left with an advance 367 000 (the case of ``test_e7``).  Pinned: (1) the row and the books say the same number today and the refund with the row's number passes; (2) a row that is
    behind the books (ALGO-77: a list that counts another number) is a FALSE refusal - ``BALANCE_CHANGED`` with the numbers of the books and nothing written.  Not fixed (the answer of the server is right; the fault is the row)."""
    from src.models.auth import StudentRefund

    fixed_today(D(2026, 10, 25))
    m = e1_world(world)
    seed_payment(world, m, 790_000, TODAY, receipt_no=18)
    stay(world, m, D(2026, 9, 15), D(2026, 10, 25))
    row = owner(world).get(f"{API}/org/students/{world.students[0].id}/memberships").json()[0]
    assert row["advance"] == preview(world, m)["due"]["advance"] == 367_000      # the list row and the books agree today
    behind = row["advance"] - 100_000                                        # a row that is behind
    r = owner(world).post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": 100_000, "method": "cash", "reason": "ученик ушёл", "expected_refundable": behind})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "BALANCE_CHANGED" and r.json()["detail"]["refundable"] == 367_000, r.text      # a FALSE refusal if the row is wrong
    world.db.expire_all()
    assert world.db.query(StudentRefund).filter_by(org_id=world.org.id).count() == 0
    r = owner(world).post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": 100_000, "method": "cash", "reason": "ученик ушёл", "expected_refundable": row["advance"]})
    assert r.status_code == 201, r.text


def test_the_payment_that_was_made_while_the_window_was_open_says_so_in_the_words_of_nothing_to_pay(world, fixed_today):
    """15.1, the third phrase through the endpoint: the window saw 769 000, another administrator paid all of it; «сейчас» is 0 -> «оплата уже внесена ... платить нечего» (no «нажмите «Внести»»), the numbers of the books in the body."""
    m = e1_world(world)
    seen = window(world, m)
    pay(world, m, 769_000)
    d = stale_post(world, m, 100_000, seen)
    refused(d, debt=0, advance=0)
    assert d["message"] == "Пока окно было открыто, оплата уже внесена: было 769\xa0000\xa0сум, сейчас платить нечего.", d["message"]
    assert set(d) >= {"code", "message", "debt", "advance"}
    assert live(world, m) == [231_000, 769_000]
