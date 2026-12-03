"""TRANSFER-PRORATION Х5: for a MONTH (common or personal) the windows of a leaving say nothing about a second group of the student any more (the old group keeps the lessons that began before the moment, no day is handed over:
``others == []`` in every test below; the sentences «сумма месяца станет меньше» / «период начнётся с» are removed with their code).  Only a package keeps a sentence of this kind.

PAY-TAILS Б5.2 (step 4), the OLD rule (kept for the numbers below): «a day is not paid twice» seen by the windows.  The closing of A keeps today for A, so a group B of the same student that BEGAN today starts a day later - and the probe says it with the
money, in the words of the mode.  The probe and the write agree (they did not for the archive of a student).  Friday 20.11.2026.

ОМ: A = Tue / Thu / Fri, 600 000 (Nov lessons 3, 5, 6, 10, 12, 13, 17, 19, 20, 24, 26, 27 = 12); the student is in A since 02.11 and leaves it today after nine lessons (3 ... 20) = 450 000.
B = Mon / Wed / Fri, 1 300 000 (13 lessons = 100 000 each: 2, 4, 6, 9, 11, 13, 16, 18, 20, 23, 25, 27, 30); added to B today: lessons 20, 23, 25, 27, 30 = 500 000; after the leaving of A the lesson of today is A's: 23, 25, 27, 30 = 400 000."""
from datetime import date

from src.auth import payments_texts as tx

from tests.money1b_helpers import account, add, fresh_student, set_schedule, slot
from tests.pg_world import ensure_billing, give_group_price, make_group, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, settings_block  # noqa: F401  (fixtures)
from tests.test_pay_tails_money_pg import TTF

pytestmark = needs_pg
D = date
M, N = tx.money, tx.num
MWF = [slot("m1", 1, "2026-01-01"), slot("m3", 3, "2026-01-01"), slot("m5", 5, "2026-01-01")]


def om_pair(w, fixed_today):
    fixed_today(D(2026, 11, 2))
    settings_block(w, accounting_start_date="2026-10-01", billing_anchor="fixed_day", billing_day=1)
    a, b = make_group(w.db, w.org, w.teacher, "Математика 7"), make_group(w.db, w.org, w.teacher, "Английский 7")
    give_group_price(w.db, a, 600_000)
    give_group_price(w.db, b, 1_300_000)
    set_schedule(w, TTF, a)
    set_schedule(w, MWF, b)
    for g in (a, b):
        ensure_billing(w, g, price=None)
    s = fresh_student(w, "Двое")
    add(w, s, group=a, mode="add")
    fixed_today(D(2026, 11, 20))
    add(w, s, group=b, mode="add")                                              # begins today
    return a, b, s


def probe(w, g, s):
    r = owner(w).get(f"{API}/org/groups/{g.id}/students/{s.id}/leave-preview")
    assert r.status_code == 200, r.text
    (m,) = r.json()["memberships"]
    return m


def test_om_the_probe_and_the_write_agree_and_no_lesson_is_handed_to_the_group_that_leaves(world, fixed_today):
    # TRANSFER-PRORATION А3 (was: «сегодняшний урок оплачен в группе А», 500 000 -> 400 000): B was written down at 09:00 (before the lesson of 10:00 of Fri 20.11), A is left at 12:00 (the lesson of 10:00 began before): each group is charged for the lessons of
    # ITS OWN stay, no day is handed over, so the second group has nothing to say and its month stays 500 000 (13 lessons 100 000 each, from Fri 20.11: 20 23 25 27 30 = 5 of 13 of 1 300 000 = 500 000).
    a, b, s = om_pair(world, fixed_today)
    assert account(world, membership(world, s, b).id, D(2026, 11, 30)).charged == 500_000
    m = probe(world, a, s)
    assert m["others"] == []
    assert [x["text"] for x in m["recalc"]["lines"]] == [f"Ноябрь: {N(600_000)} → {M(450_000)}"] and m["recalc"]["lines"][0]["basis_text"] == "пересчёт по день ухода · 9 уроков из 12"
    done = owner(world).post(f"{API}/org/groups/{a.id}/students/{s.id}/leave", json={}).json()
    assert done["others"] == m["others"]
    assert account(world, membership(world, s, b).id, D(2026, 11, 30)).charged == 500_000            # the probe was the write


def test_om_a_return_to_a_the_same_day_leaves_b_as_it_was(world, fixed_today):
    a, b, s = om_pair(world, fixed_today)
    assert owner(world).post(f"{API}/org/groups/{a.id}/students/{s.id}/leave", json={}).status_code == 200
    add(world, s, group=a, mode="add")                                          # back the same day: the leaving is cancelled
    assert account(world, membership(world, s, b).id, D(2026, 11, 30)).charged == 500_000
    assert probe(world, a, s)["others"] == []


def test_a_group_that_began_earlier_is_not_moved(world, fixed_today):
    a, b, s = om_pair(world, fixed_today)
    fixed_today(D(2026, 11, 21))
    assert probe(world, a, s)["others"] == []


def test_lp_the_period_of_the_second_group_begins_today_the_old_group_keeps_the_lessons_up_to_the_moment(world, fixed_today):
    # TRANSFER-PRORATION А3: no DAY is handed over any more - the old group keeps the lessons that began before the moment of the leaving, the second group (written down today) charges its whole period from today: nothing moves, no sentence
    fixed_today(D(2026, 11, 1))
    settings_block(world, accounting_start_date="2026-10-01", billing_anchor="payment_date")
    a, b = make_group(world.db, world.org, world.teacher, "Личная А"), make_group(world.db, world.org, world.teacher, "Личная Б")
    for g in (a, b):
        give_group_price(world.db, g, 420_000)
        ensure_billing(world, g, price=None)
    s = fresh_student(world, "Двое ЛП")
    add(world, s, group=a, mode="add")
    fixed_today(D(2026, 11, 20))
    add(world, s, group=b, mode="add")
    assert account(world, membership(world, s, b).id, D(2026, 11, 20)).first_billable == D(2026, 11, 20)
    m = probe(world, a, s)
    assert m["others"] == []


def test_the_archive_probe_and_the_write_agree_for_a_group_added_today(world, fixed_today):
    a, b, s = om_pair(world, fixed_today)
    r = owner(world).get(f"{API}/org/students/{s.id}/archive-preview")
    assert r.status_code == 200, r.text
    shown = {m["group_name"]: m["money"]["charged_after_leave"] for m in r.json()["memberships"]}
    assert owner(world).post(f"{API}/org/students/{s.id}/archive", json={}).status_code == 200
    got = {g.name: account(world, membership(world, s, g).id, D(2026, 11, 20)).charged for g in (a, b)}
    assert shown == got                                                         # before the fix the probe charged B 500 000 and the write 0 or 400 000
    assert got["Математика 7"] == 450_000


def test_a_transfer_says_when_the_new_group_begins_to_charge(world, fixed_today):
    # a student only in A (since 02.11) moves to B on Friday 20.11 12:00: A keeps its lesson of 10:00, B begins to charge from its first lesson from the moment of the transfer - Monday 23.11 (TRANSFER-PRORATION А3: the sentence names that lesson; it said «с 21.11», the Saturday, the day after).  FIX1 Ф10: the sentence is ONE line of the window (``transfer_balance_after``): the lessons of B from 23.11 (23 25 27 30 = 4 of 13 x 100 000 = 400 000), nothing came with the student (A is unpaid): 400 000 to pay
    a, b, s = om_pair(world, fixed_today)
    t = fresh_student(world, "Один")
    fixed_today(D(2026, 11, 2))
    add(world, t, group=a, mode="add")
    fixed_today(D(2026, 11, 20))
    r = owner(world).post(f"{API}/org/groups/{b.id}/students/{t.id}", params={"mode": "transfer", "dry_run": "true"}, json={"from_group_id": str(a.id)})
    assert r.status_code == 200, r.text
    assert r.json()["others"] == [] and [x["message"] for x in r.json()["warnings"] if x["code"] == "transfer_balance_after"] == [f"В «Английский 7» с 23.11: {N(400_000)}, к оплате {N(400_000)}"] and r.json()["recalc"]["lines"][0]["text"] == f"Ноябрь: {N(600_000)} → {M(450_000)}"


def test_the_second_group_written_down_today_begins_today_and_has_no_forecast_after_the_leaving_of_the_first(world, fixed_today):
    # ЛП: B was written down today, the student left A today.  TRANSFER-PRORATION А3: no day is handed over - A keeps the lessons that began before the leaving, B charges its whole period from today: it has begun (no «Начнётся», no forecast, no reason line)
    fixed_today(D(2026, 11, 1))
    settings_block(world, accounting_start_date="2026-10-01", billing_anchor="payment_date")
    a, b = make_group(world.db, world.org, world.teacher, "Личная А"), make_group(world.db, world.org, world.teacher, "Личная Б")
    for g in (a, b):
        give_group_price(world.db, g, 420_000)
        ensure_billing(world, g, price=None)
    s = fresh_student(world, "Двое ЛП")
    add(world, s, group=a, mode="add")
    fixed_today(D(2026, 11, 20))
    add(world, s, group=b, mode="add")
    assert owner(world).post(f"{API}/org/groups/{a.id}/students/{s.id}/leave", json={}).status_code == 200
    page = owner(world).get(f"{API}/org/payments/status", params={"bucket": "all", "scope": "all", "limit": 50}).json()
    (row,) = [x for x in page["items"] if x["group_id"] == str(b.id)]
    assert row["state"] != "starts" and row["upcoming"] is None
    assert account(world, membership(world, s, b).id, D(2026, 11, 20)).first_billable == D(2026, 11, 20)


def test_b6_7_a_caller_without_the_right_to_money_gets_the_words_about_the_second_group_without_a_sum(world, fixed_today):
    # the same world as above, read by an administrator without the right to money: no sentence about the second group (nothing is handed over); the block of the sums (``recalc``, ``money``) stays null
    from tests.pg_world import make_client

    admin = make_client(world, user=world.admin)
    a, b, s = om_pair(world, fixed_today)
    r = admin.get(f"{API}/org/groups/{a.id}/students/{s.id}/leave-preview")
    assert r.status_code == 200, r.text
    (m,) = r.json()["memberships"]
    assert m["others"] == [] and m["recalc"] is None and m["money"] is None          # no lesson is handed to the group that leaves (А3): no sentence about the second group, for anybody
    assert probe(world, a, s)["others"] == []


def test_b6_7_the_personal_period_sentence_is_the_same_for_a_caller_without_the_right(world, fixed_today):
    from tests.pg_world import make_client

    fixed_today(D(2026, 11, 1))
    settings_block(world, accounting_start_date="2026-10-01", billing_anchor="payment_date")
    a, b = make_group(world.db, world.org, world.teacher, "Личная А"), make_group(world.db, world.org, world.teacher, "Личная Б")
    for g in (a, b):
        give_group_price(world.db, g, 420_000)
        ensure_billing(world, g, price=None)
    s = fresh_student(world, "Двое ЛП")
    add(world, s, group=a, mode="add")
    fixed_today(D(2026, 11, 20))
    add(world, s, group=b, mode="add")
    r = make_client(world, user=world.admin).get(f"{API}/org/groups/{a.id}/students/{s.id}/leave-preview")
    assert r.json()["memberships"][0]["others"] == []          # TRANSFER-PRORATION А3: nothing moves in a personal period (see ``test_lp_the_period_of_the_second_group_begins_today...``)
