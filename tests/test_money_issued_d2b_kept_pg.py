"""MONEY-ISSUED Д-2б 2.12: the window «Вернуть деньги» on a pause says three lines of the SERVER (PostgreSQL, through the routes): ``account`` (= the advance), ``kept`` (= account - refundable: the money that stays under the
period a pause holds back), ``refundable``, and the lessons the kept money is for (``kept_lessons``, ``kept_from``, ``kept_to``; no schedule: ``kept_lessons`` null and ``kept_from`` = the day the period begins).

World (hand-counted, LESSONS 137, 144): «Общий месяц» from the 1st, 800 000 a month, Mon + Wed, November 2026 = 9 lessons (2 4 9 11 16 18 23 25 30); entering Thu 12.11: 5 lessons = 444 000; after the pause 12-20.11
the period has 3 lessons (23, 25, 30) = 267 000 (800 000 x 3 / 9 = 266 667 -> 267 000); one lesson = 89 000.  Thousands in the comments."""
import pytest

from tests.money1b_helpers import set_schedule
from tests.pay_due_helpers import status_page
from tests.pg_world import make_client, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, D, enrol, needs_pg, no_exams, pay, put_pause, refund  # noqa: F401
from tests.test_algo72_b6_issued_rule_pg import cancel_future, centre_recalc
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]


def lines(w, m):
    page = status_page(w, "all")
    (row,) = [x for x in page["items"] if x["membership_id"] == str(m.id)]
    assert "refundable_text" not in row          # the words of the old window are gone
    return (row["account"], row["kept"], row["refundable"]), (row["kept_lessons"], row["kept_from"], row["kept_to"]), row


def three_lines_add_up(first):
    account, kept, refundable = first
    assert account == kept + refundable          # the three lines meet always


def test_the_ordinary_pause_three_lessons_after_it(world, fixed_today):
    """Pause 12-20, 444 paid: free 444 - 267 = 177; kept 444 - 177 = 267 for the lessons 23, 25, 30."""
    g = centre(world, fixed_today)
    m = membership(world, enrol(world, fixed_today, g), g)
    pay(world, m, 444_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-20")
    first, rest, _ = lines(world, m)
    assert (first, rest) == ((444_000, 267_000, 177_000), (3, "2026-11-23", "2026-11-30"))
    three_lines_add_up(first)


def test_a_lesson_cancelled_by_the_centre_with_a_deduction_is_not_counted(world, fixed_today):
    """The lesson 23.11 is cancelled by the centre (deduction 89): the period after the pause has 2 lessons (25, 30) = 178; free 444 + 89 - 267 = 266; kept 444 - 266 = 178."""
    g = centre(world, fixed_today)
    centre_recalc(world)
    m = membership(world, enrol(world, fixed_today, g), g)
    pay(world, m, 444_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-20")
    cancel_future(world, g, "2026-11-23")
    first, rest, _ = lines(world, m)
    assert (first, rest) == ((444_000, 178_000, 266_000), (2, "2026-11-25", "2026-11-30"))
    three_lines_add_up(first)


def test_the_advance_smaller_than_the_period_all_of_it_is_kept(world, fixed_today):
    """100 paid, the period after the pause costs 267: free 100 - 267 = -167 -> nothing can go back; kept = 100 - 0 = 100 for the 3 lessons after the pause."""
    g = centre(world, fixed_today)
    m = membership(world, enrol(world, fixed_today, g), g)
    pay(world, m, 100_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-20")
    first, rest, _ = lines(world, m)
    assert (first, rest) == ((100_000, 100_000, 0), (3, "2026-11-23", "2026-11-30"))
    three_lines_add_up(first)


def test_the_advance_for_the_next_month_is_not_kept(world, fixed_today):
    """444 + 800 (December) paid: free 1 244 - 267 = 977; kept 267 (only the period the pause holds), the rest of December goes back."""
    g = centre(world, fixed_today)
    m = membership(world, enrol(world, fixed_today, g), g)
    pay(world, m, 444_000, D(2026, 11, 12))
    pay(world, m, 800_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-20")
    first, rest, _ = lines(world, m)
    assert (first, rest) == ((1_244_000, 267_000, 977_000), (3, "2026-11-23", "2026-11-30"))
    three_lines_add_up(first)


def test_no_schedule_the_words_name_the_day_the_period_begins(world, fixed_today):
    """The group has no lessons in the schedule: the period after the pause (21-30.11) is counted by days, 800 x 10 / 30 = 266.7 -> 267; kept 444 - 177 = 267, no lessons to count: kept_lessons null, kept_from 21.11."""
    g = centre(world, fixed_today)
    m = membership(world, enrol(world, fixed_today, g), g)
    pay(world, m, 444_000, D(2026, 11, 12))
    set_schedule(world, [], g)
    put_pause(world, m, "2026-11-12", "2026-11-20")
    first, rest, _ = lines(world, m)
    assert rest == (None, "2026-11-21", None) and first[1] + first[2] == 444_000, (first, rest)
    three_lines_add_up(first)
    assert first == (444_000, 267_000, 177_000), first


def test_the_personal_period_with_a_schedule_names_its_lessons(world, fixed_today):
    """Д-4 п.6.  Personal period 800 + 800 paid, the pause 12-20 from the first day: the period after it is whole, 21.11 - 20.12 (30 days), 800; free 1 600 - 800 = 800; kept 800 (the sums as in Д-2б: 1 600 / 800 / 800).  The group
    HAS a schedule (Mon + Wed): the lessons of the period are Mon 23, 30.11, 7, 14.12 and Wed 25.11, 2, 9, 16.12 = 8 (Mon 21.12 and Wed 23.12 lie after the period): kept_lessons 8, from 23.11 to 16.12."""
    g = centre(world, fixed_today, personal=True)
    m = membership(world, enrol(world, fixed_today, g), g)
    pay(world, m, 800_000, D(2026, 11, 12))
    pay(world, m, 800_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-20")
    first, rest, _ = lines(world, m)
    assert (first, rest) == ((1_600_000, 800_000, 800_000), (8, "2026-11-23", "2026-12-16"))
    three_lines_add_up(first)


def test_the_personal_period_without_a_schedule_has_no_lessons_to_count(world, fixed_today):
    """The same personal world, but the group has NO lessons in the schedule: the sums are the same (1 600 / 800 / 800), kept_lessons null, kept_from = 21.11 (the day after the pause), kept_to null."""
    g = centre(world, fixed_today, personal=True)
    m = membership(world, enrol(world, fixed_today, g), g)
    pay(world, m, 800_000, D(2026, 11, 12))
    pay(world, m, 800_000, D(2026, 11, 12))
    set_schedule(world, [], g)
    put_pause(world, m, "2026-11-12", "2026-11-20")
    first, rest, _ = lines(world, m)
    assert (first, rest) == ((1_600_000, 800_000, 800_000), (None, "2026-11-21", None))
    three_lines_add_up(first)


def test_outside_a_pause_and_after_it_nothing_is_kept(world, fixed_today):
    """744 paid, no pause: advance 300 = refundable 300, kept 0, no lessons; after the pause is over (21.11) the period has begun and costs 3 lessons = 267: advance 444 - 267 = 177 = refundable, kept 0 again."""
    g = centre(world, fixed_today)
    m = membership(world, enrol(world, fixed_today, g), g)
    pay(world, m, 744_000, D(2026, 11, 12))
    first, rest, _ = lines(world, m)
    assert (first, rest) == ((300_000, 0, 300_000), (None, None, None))
    m2 = membership(world, enrol(world, fixed_today, g, name="Борис"), g)
    pay(world, m2, 444_000, D(2026, 11, 12))
    put_pause(world, m2, "2026-11-12", "2026-11-20")
    fixed_today(D(2026, 11, 21))
    first2, rest2, _ = lines(world, m2)
    assert (first2, rest2) == ((177_000, 0, 177_000), (None, None, None))


def test_a_used_forgiveness_leaves_nothing_kept(world, fixed_today):
    """Opening debt 500 against 444 paid: the debt 56 is forgiven; advance 0, so kept 0 although a pause holds a period (the waiting account has no free money: the lines are 0, 0, 0)."""
    from tests.test_money_theory_facts_pg import _w5_forgiven

    g, s, m = _w5_forgiven(world, fixed_today)
    first, rest, _ = lines(world, m)
    assert (first, rest) == ((0, 0, 0), (None, None, None))
