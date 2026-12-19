"""ALGO-94, round three (FIRST_MONTH_THEORY section 14) by the way of a person (PostgreSQL): the routes of the product, the nightly reconciliation between the steps.  January 2027, price 800 000, the common month from the 1st.  The sums are counted by hand.

14.1  a day added later and moved is read by its real schedule;
14.2  the agreement is not before the first paid day of the student and not before the first lesson of the group;
14.3  a participation closed by a transfer reads the schedule now while the chain is open, and as it stood when the chain ended otherwise; the nightly reconciliation explains the move of the chain that is open and only of it.
"""
from datetime import date

import pytest

from src.auth import money_reconcile as mr
from tests.money1b_helpers import add, clock_at, fresh_student
from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import led, leave, no_exams, paid, part, stand, stopped, written_down  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date
JAN = D(2027, 1, 1)


def J(day: int) -> date:
    return D(2027, 1, day)


def night(w):
    """The nightly reconciliation of the centre: ``(invariant, expected, actual)`` of what it found."""
    with clock_at("23:30"):
        return [(i["invariant"], i["expected"], i["actual"]) for i in mr.run(w.db, apply=True, only=[w.org.id])["items"]]


def slot(w, fixed_today, g, day, weekday, valid_from, hour):
    """A slot added through the route on ``day`` (``valid_from`` ``None`` = the date by default: today)."""
    fixed_today(day)
    body = {"groupId": str(g.id), "dayOfWeek": weekday, "startTime": f"{hour:02d}:00", "endTime": f"{hour + 1:02d}:00", "format": "offline"}
    if valid_from:
        body["validFrom"] = valid_from
    r = owner(w).post(f"{API}/org/schedule/lessons", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def correct(w, fixed_today, day, lesson_id, effective, weekday):
    fixed_today(day)
    r = owner(w).put(f"{API}/org/schedule/lessons/{lesson_id}/recurrence", json={"effectiveFrom": effective, "dayOfWeek": weekday, "reason": "Исправление дня"})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------------------------------------------- 14.1


def test_k1_a_day_added_later_and_moved_before_its_first_lesson_by_the_real_routes(world, fixed_today):
    """An old group on Mondays; 11.01 a Friday is added (the date by default: today), 13.01 it is moved to Tuesday «from 14.01».  A student from 14.01: Mon 18, 25 + Tue 19, 26 = 4 of 6 (Mon 4 + Tue 2) = 533 000.  Head 29ae834e: 4 of 7 = 457 000."""
    g = stand(world, fixed_today, price=800_000, slots=[], start="2026-12-01", day=D(2026, 11, 30))
    with clock_at("09:00"):
        slot(world, fixed_today, g, D(2026, 12, 1), 1, "2026-12-01", 15)
        x = slot(world, fixed_today, g, J(11), 5, None, 17)
    with clock_at("09:00"):
        correct(world, fixed_today, J(13), x, "2027-01-14", 2)
    fixed_today(J(14))
    s = fresh_student(world, "Новый")
    with clock_at("10:00"):
        add(world, s, group=g, mode="add", pay_from="2027-01-14")
    assert part(led(world, s, g, J(20)), JAN) == (533_000, "lessons", 4, 6)
    assert night(world) == []


# ---------------------------------------------------------------------------------------------------------------- 14.2


@pytest.mark.parametrize("by_button", [False, True])
@pytest.mark.parametrize("written_on", [D(2026, 12, 25), J(8)])
def test_14_2_the_four_cells_through_the_routes(world, fixed_today, by_button, written_on):
    """Mon, Wed, Fri written 20.12 «from 11.01»; 05.01 the Friday is replaced by a Thursday (taken off + a new day, or the button «изменить»).  A student who pays from 11.01 written 25.12 or 08.01: Mon 11, 18, 25 + Wed 13, 20, 27 +
    Thu 14, 21, 28 = 9 of 12 = 600 000 in all four cells (head 29ae834e: 424 000 / 554 000 for 25.12)."""
    g = stand(world, fixed_today, price=800_000, slots=[], start="2026-12-01", day=D(2026, 12, 20))
    with clock_at("12:00"):
        ids = {wd: written_down(world, fixed_today, g, D(2026, 12, 20), "2027-01-11", wd) for wd in (1, 3, 5)}
    with clock_at("12:00"):
        if by_button:
            correct(world, fixed_today, J(5), ids[5], "2027-01-11", 4)
        else:
            stopped(world, fixed_today, g, J(5), "2027-01-11", ids[5])
            with clock_at("12:05"):
                slot(world, fixed_today, g, J(5), 4, "2027-01-11", 16)
    fixed_today(written_on)
    s = fresh_student(world, "Ученик")
    with clock_at("12:00"):
        add(world, s, group=g, mode="add", pay_from="2027-01-11")
    assert part(led(world, s, g, J(20)), JAN) == (600_000, "lessons", 9, 12)
    assert night(world) == []


def test_14_2_the_first_lesson_of_the_group_is_the_agreement_for_a_student_who_pays_from_the_start_and_leaves_the_27th(world, fixed_today):
    """He pays from 01.01 (written 20.12), the group gives its first lesson 11.01, 05.01 a Friday is replaced by a Thursday, he leaves 27.01 20:00: Mon 11, 18, 25 + Wed 13, 20, 27 + Thu 14, 21 = 8 of 12 = 533 000
    (head: 8 of 17 = 376 000)."""
    g = stand(world, fixed_today, price=800_000, slots=[], start="2027-01-01", day=D(2026, 12, 20))
    with clock_at("12:00"):
        ids = {wd: written_down(world, fixed_today, g, D(2026, 12, 20), "2027-01-11", wd) for wd in (1, 3, 5)}
    fixed_today(D(2026, 12, 20))
    s = fresh_student(world, "С первого")
    with clock_at("13:00"):
        add(world, s, group=g, mode="add", pay_from="2027-01-01")
    with clock_at("12:00"):
        stopped(world, fixed_today, g, J(5), "2027-01-11", ids[5])
        with clock_at("12:05"):
            slot(world, fixed_today, g, J(5), 4, "2027-01-11", 16)
    leave(world, fixed_today, g, s, J(27), hhmm="20:00")
    assert part(led(world, s, g, J(28)), JAN) == (533_000, "lessons", 8, 12)
    assert night(world) == []


# ---------------------------------------------------------------------------------------------------------------- 14.3 (and the nightly reconciliation)


def two_groups(w, fixed_today, a_days=(1,)):
    """A: the days ``a_days`` written 11.01 09:00 «from 11.01», 15:00; B: Mon, Wed, Fri, 17:00.  A student written into A 11.01 10:00, paid 800 000 at 10:30 and moved into B 11.01 20:00."""
    a = stand(w, fixed_today, name="А", price=800_000, slots=[], start="2027-01-01", day=J(5))
    b = stand(w, fixed_today, name="Б", price=800_000, slots=[], start="2027-01-01", day=J(5))
    with clock_at("09:00"):
        for wd in a_days:
            slot(w, fixed_today, a, J(11), wd, "2027-01-11", 15)
        for wd in (1, 3, 5):
            slot(w, fixed_today, b, J(11), wd, "2027-01-11", 17)
    fixed_today(J(11))
    s = fresh_student(w, "Перевод")
    with clock_at("10:00"):
        add(w, s, group=a, mode="add", pay_from="2027-01-11")
    with clock_at("10:30"):
        paid(w, fixed_today, s, a, 800_000, J(11))
    fixed_today(J(11))
    add(w, s, group=b, mode="transfer", at="20:00", from_group_id=str(a.id))
    return a, b, s


def write_wed_fri(w, fixed_today, g, day):
    with clock_at("12:00"):
        for wd, vf in ((3, "2027-01-13"), (5, "2027-01-15")):
            slot(w, fixed_today, g, day, wd, vf, 15)


def test_14_3_the_chain_is_open_the_old_group_reads_the_schedule_now_and_the_night_explains_it(world, fixed_today):
    """A: Monday written 09:00 (1 of 4 = 200 000 at the transfer).  B: Mon / Wed / Fri, the student from 11.01 20:00: 8 of 13 = 492 000.  12.01 Wed / Fri are written into A: A is 1 of 13 = 62 000 (the chain is open: the schedule now),
    the two together 554 000.  The night after the transfer and the night after the writing are clean: the writing explains the move of the closed participation (I-7) and the stay that is open (I-2)."""
    a, b, s = two_groups(world, fixed_today)
    assert (part(led(world, s, a, J(11)), JAN), part(led(world, s, b, J(11)), JAN)) == ((200_000, "lessons", 1, 4), (492_000, "lessons", 8, 13))
    assert night(world) == []
    write_wed_fri(world, fixed_today, a, J(12))
    old, new = led(world, s, a, J(12)), led(world, s, b, J(12))
    assert (part(old, JAN), part(new, JAN)) == ((62_000, "lessons", 1, 13), (492_000, "lessons", 8, 13))
    assert part(old, JAN)[0] + part(new, JAN)[0] == 554_000
    assert night(world) == []
    fixed_today(J(13))
    assert night(world) == []


def test_14_3_the_chain_ended_in_a_leaving_the_old_group_does_not_move_and_the_leaving_has_nothing_to_explain(world, fixed_today):
    """The student leaves B 11.01 20:30 and 600 000 is paid back (800 000 - 200 000 kept in A).  12.01 Wed / Fri are written into A: A stays 1 of 4 = 200 000 (the chain ended at 20:30, the days came later), nothing is owed or in advance
    in either group, the night is clean."""
    a, b, s = two_groups(world, fixed_today)
    leave(world, fixed_today, b, s, J(11), hhmm="20:30", refund=600_000)
    assert part(led(world, s, a, J(11)), JAN) == (200_000, "lessons", 1, 4)
    assert night(world) == []
    write_wed_fri(world, fixed_today, a, J(12))
    after = led(world, s, a, J(12))
    assert part(after, JAN) == (200_000, "lessons", 1, 4) and (after.debt, after.advance) == (0, 0)
    assert (led(world, s, b, J(12)).debt, led(world, s, b, J(12)).advance) == (0, 0)
    assert night(world) == []


def test_14_3_a_return_by_an_ordinary_adding_does_not_open_the_closed_chain(world, fixed_today):
    """The same, and 13.01 the student is written into B again as an ordinary adding (a NEW stay, not the one the transfer opened): the chain ended with the leaving of 11.01, so the writing into A afterwards does not move A: 200 000."""
    a, b, s = two_groups(world, fixed_today)
    leave(world, fixed_today, b, s, J(11), hhmm="20:30", refund=600_000)
    fixed_today(J(13))
    with clock_at("10:00"):
        add(world, s, group=b, mode="add", pay_from="2027-01-13")
    write_wed_fri(world, fixed_today, a, J(13))
    assert part(led(world, s, a, J(13)), JAN) == (200_000, "lessons", 1, 4)


def test_14_3_a_to_b_to_a_the_chain_is_open_in_the_group_he_came_back_to(world, fixed_today):
    """A -> B 11.01 20:00 and B -> A 12.01 09:00 (the same account again): the chain is open, the first stay in A reads the schedule now; the night is clean after the writing into A."""
    a, b, s = two_groups(world, fixed_today)
    fixed_today(J(12))
    with clock_at("09:00"):
        add(world, s, group=a, mode="transfer", at="09:00", from_group_id=str(b.id))
    assert night(world) == []
    write_wed_fri(world, fixed_today, a, J(13))
    assert night(world) == []


def test_14_3_a_leaving_taken_back_the_same_day_is_no_end_of_the_chain(world, fixed_today):
    """The student leaves B 11.01 20:30 and is written into B again at 21:00 the same day (the cancel of the leaving: one participation goes on, the stay the transfer opened is open): the chain is OPEN, so Wed / Fri written into A 12.01 move A:
    1 of 13 = 62 000, and the night is clean."""
    a, b, s = two_groups(world, fixed_today)
    leave(world, fixed_today, b, s, J(11), hhmm="20:30")
    with clock_at("21:00"):
        add(world, s, group=b, mode="add")
    assert night(world) == []
    write_wed_fri(world, fixed_today, a, J(12))
    assert part(led(world, s, a, J(12)), JAN) == (62_000, "lessons", 1, 13)
    assert night(world) == []


def test_14_3_the_night_does_not_explain_a_move_of_a_participation_whose_chain_ended_in_a_leaving(world, fixed_today, monkeypatch):
    """The guard of the explanation: if the chain that ended in a leaving were read by the schedule NOW (the defect of the head 29ae834e is put back by hand), the account of A moves (200 000 -> 62 000) with a writing into the schedule only - and
    the night must NOT call it explained: it reports I-7 for A."""
    from src.auth import ledger_service as ls

    a, b, s = two_groups(world, fixed_today)
    leave(world, fixed_today, b, s, J(11), hhmm="20:30", refund=600_000)
    assert night(world) == []
    monkeypatch.setattr(ls.LedgerLoader, "_chain_end", lambda self, group, closed_at: (closed_at is not None and (group.id, closed_at) in self.out_at, None))
    write_wed_fri(world, fixed_today, a, J(12))
    assert [i[0] for i in night(world)].count("I-7") >= 1
