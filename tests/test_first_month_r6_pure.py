"""ALGO-94 / ALGO-103, round six (spec ALGO103_R6_SPEC.md): the worlds of the rules 1, 3, 6, 8, 9, run through the real ``facts_of`` -> ``composition_of`` -> ``run_ledger`` (no database, nothing patched).
January / February 2027 (1.01 is a Friday, 1.02 a Monday), price 800 000, Mon / Wed / Fri; the sums are counted by hand in the docstrings."""
from dataclasses import replace
from datetime import date as D, timedelta

import pytest

from src.auth import billing_ledger as bl
from src.auth import payment_status as ps
from tests.pay2_ledger_helpers import credit, flat, make, pause
from tests.test_first_month_visible_pure import V, at, run, J

pytestmark = pytest.mark.time_limit(120)


def F(day: int) -> D:
    return D(2027, 2, day)


def test_rule1_a_participation_closed_by_a_leaving_does_not_move_with_the_days_written_after_it():
    """Written 11.01 09:00: Wed 13, Fri 15, Mon 18.  The student pays from 01.01, came 11.01 10:00, LEFT 12.01 10:00 (before the first lesson).  At 11:00 the days were removed (never held: stopped from their own date) and Tue 19 / Thu 14 written.
    The group of the contract of the leaving has no lesson up to 12.01: charged 0 (before: the moment of the contract was raised to the NEW first lesson, 14.01, past the leaving - 310 000)."""
    slots = [V("wed", 3, J(13), at(J(11), 9), stops=[(at(J(12), 11), J(13))]), V("fri", 5, J(15), at(J(11), 9), stops=[(at(J(12), 11), J(15))]), V("mon", 1, J(18), at(J(11), 9), stops=[(at(J(12), 11), J(18))]),
             V("tue", 2, J(19), at(J(12), 11)), V("thu", 4, J(14), at(J(12), 11))]
    stay = bl.Stay(J(1), J(12), joined_at=at(J(11), 10), left_at=at(J(12), 10))
    ledger = run(slots, stay, today=J(31), full=True)
    assert (ledger.charged, ledger.debt) == (0, 0)


from tests.test_first_month_opening_pure import MWF, amount, periods, sched, stay, world  # noqa: E402


def test_rule6_an_open_stay_is_an_agreement_to_infinity_not_for_one_day():
    """No schedule from 01.02.  The student of 01.02 was taken out by mistake 10.02 12:00 and brought back 13:00 (one run, open).  12.02 Mon / Wed / Fri «from 15.02» was written: 15, 17, 19, 22, 24, 26 = 6 of 12 = 400 000, as for the classmate who was never
    taken out (before: 800 000 - the agreement was read for the first day only, the stay closed at 12:00 of the 10th)."""
    slots = sched(MWF, F(15), at(F(12), 10))
    out_and_back = [bl.Stay(F(1), F(10), joined_at=at(J(25), 9), left_at=at(F(10), 12)), bl.Stay(F(10), None, joined_at=at(F(10), 13))]
    mate = [bl.Stay(F(1), None, joined_at=at(J(25), 9))]
    assert amount(world(slots, mate, today=F(28)), F(1)) == 400_000
    assert amount(world(slots, out_and_back, today=F(28)), F(1)) == 400_000


def old_group_world(slots, stays, today, credits=(), start=D(2026, 10, 1), **kw):
    return world(slots, stays, today=today, credits=credits, start=start, **kw)


def test_rule2_the_first_schedule_does_not_wipe_the_periods_that_are_over():
    """No schedule since 01.10 (accounting from 01.10, 800 000 a month from the 1st); 10.02 Wed 10 / Fri 12 / Mon 15 written.  The student A (since 01.10, nothing paid) owes Oct + Nov + Dec + Jan + Feb = 5 x 800 000 = 4 000 000; B paid 4 x 800 000 =
    3 200 000 and owes February: 800 000.  The group has been working for them since October (four periods are over): nothing is moved to the 10th.  A world with the schedule «from 01.12» written the same day: the same two sums.
    Before: A owed 0 (Oct - Jan wiped), B had an advance of 2 666 666 (the month was counted by lessons from the 10th)."""
    joined = at(D(2026, 10, 1), 9)
    paid = [credit(f"p{k}", day, 800_000) for k, day in enumerate((D(2026, 10, 5), D(2026, 11, 5), D(2026, 12, 5), D(2027, 1, 5)))]
    for slots in ([V("wed", 3, F(10), at(F(10), 10)), V("fri", 5, F(12), at(F(10), 10)), V("mon", 1, F(15), at(F(10), 10))],
                  [V("wed", 3, D(2026, 12, 2), at(F(10), 10)), V("fri", 5, D(2026, 12, 4), at(F(10), 10)), V("mon", 1, D(2026, 12, 7), at(F(10), 10))]):
        a = bl.run_ledger(old_group_world(slots, [bl.Stay(D(2026, 10, 1), None, joined_at=joined)], F(10)))
        b = bl.run_ledger(old_group_world(slots, [bl.Stay(D(2026, 10, 1), None, joined_at=joined)], F(10), credits=paid))
        assert (a.debt, a.advance, b.debt, b.advance, a.own_first, b.own_first) == (4_000_000, 0, 800_000, 0, D(2026, 10, 1), D(2026, 10, 1))      # the question «did the group work before the first lesson?» stands (theory 15.3): own_first of both


def test_rule3_a_return_inside_the_paid_personal_period_is_judged_by_the_moved_start():
    """Personal month, group of 15.02 (Mon / Wed / Fri), paid 800 000 for 15.02 - 14.03 (it is the same for «Оплата с» 15.02 and 01.02).  He left 26.02 evening and came back 03.03 - INSIDE the paid period: the days between are a pause, nothing new is
    charged: debt 0 (before, for the student of 01.02: the period was judged by his own first day 01.02 and 03.03 fell in a «new» one: 400 000 owed).  The reverse: left 10.03, back 20.03 (after the end of the chain, 14.03): 11 of 12 lessons
    (Feb 15, 17, 19, 22, 24, 26 + Mar 1, 3, 5, 8, 10 = 11 of the 12 up to the 12th) = 733 000, then a new period from 20.03 = 800 000."""
    for paid_from in (F(15), F(1)):
        inp = world(
                    sched(MWF, F(15), at(D(2027, 1, 18), 10)), [bl.Stay(paid_from, F(26), joined_at=at(D(2027, 1, 20), 10), left_at=at(F(26), 20)), bl.Stay(D(2027, 3, 3), None, joined_at=at(D(2027, 3, 3), 10))],
                    today=D(2027, 3, 5), anchor=ps.PAYMENT_DATE, credits=[credit("p1", F(15), 800_000)])
        ledger = bl.run_ledger(inp)
        assert (ledger.debt, ledger.charged) == (0, 800_000), paid_from
    reverse = world(sched(MWF, F(15), at(D(2027, 1, 18), 10)), [bl.Stay(F(1), D(2027, 3, 10), joined_at=at(D(2027, 1, 20), 10), left_at=at(D(2027, 3, 10), 20)), bl.Stay(D(2027, 3, 20), None, joined_at=at(D(2027, 3, 20), 10))],
                    today=D(2027, 3, 22), anchor=ps.PAYMENT_DATE, credits=[credit("p1", F(15), 800_000)])
    assert [s.amount for s in bl.run_ledger(reverse).segments if s.kind == "period" and s.amount] == [733_000, 800_000]


def test_rule8_a_forgiveness_survives_a_pause_that_begins_on_the_opening_day_in_both_modes():
    """Group of 15.02 (written 10.02), the student of 01.02, the debt of February forgiven in full (800 000) on 05.02, a pause 15 - 18.02 (entered 12.02): the charged day is the first one after the pause (19.02), the own day 01.02 is before the
    forgiveness - it is not burnt, the debt is 0 in the common month and in the personal one (before: the shift was looked for on 15.02, the day of the pause, and not found - the forgiveness burnt, 267 000 owed)."""
    for anchor in (ps.FIXED_DAY, ps.PAYMENT_DATE):
        inp = world(sched(MWF, F(15), at(F(10), 10)), [bl.Stay(F(1), None, joined_at=at(J(20), 10))], today=F(28), anchor=anchor, pauses=[pause(F(15), F(18), F(12))], credits=[credit("w1", F(5), 800_000, kind=bl.WRITEOFF)])
        ledger = bl.run_ledger(inp)
        assert ledger.debt == 0, (anchor, ledger.debt)


def test_rule9_the_mode_is_read_on_the_opening_day_too_packages_on_the_first_day_calendar_on_the_opening():
    """The student of 20.01 is in «Пакеты», the centre goes to «Общий месяц» from 01.02, the group opens on 15.02 (6 of the 12 lessons of February): 400 000 (before: his first day was a package, the opening was never looked at: 800 000).  Packages on both days:
    nothing is moved."""
    regimes = [bl.Regime(mode=bl.LESSONS, package_size=12), bl.Regime(effective_from=F(1), mode=bl.CALENDAR, anchor=ps.FIXED_DAY, billing_day=1)]
    assert amount(world(sched(MWF, F(15), at(D(2027, 1, 18), 10)), [stay(J(20))], today=F(28), regimes=regimes), F(1)) == 400_000
    packages = [bl.Regime(mode=bl.LESSONS, package_size=12)]
    assert bl._pieces_of(world(sched(MWF, F(15), at(D(2027, 1, 18), 10)), [stay(J(20))], today=F(28), regimes=packages))[4] == [(J(20), None)]


def test_the_opening_day_reads_the_corrections_of_the_days_not_only_their_valid_from():
    """The Monday «from 15.02» was moved to Tuesday from 15.02 (written 19.01, before the student): the first lesson of the group is Tuesday 16.02, not Monday 15.02 that never took place.  Tue 2, 9, 16, 23 + Fri 5, 12, 19, 26 = 8 lessons;
    the student of 01.02 is charged from 16.02 (own day 01.02): 16, 19, 23, 26 = 4 of 8 = 400 000."""
    slots = [V("mon", 1, F(15), at(J(18), 10), revs=[(F(15), 2, at(J(19), 10))]), V("fri", 5, F(15), at(J(18), 10))]
    inp = world(slots, [stay(F(1))], today=F(28))
    assert bl._pieces_of(inp)[4] == [(F(16), None)] and bl._pieces_of(inp)[6] == {F(16): F(1)}
    assert amount(inp, F(1)) == 400_000


import random  # noqa: E402

from tests.test_first_month_opening_pure import mdays  # noqa: E402
from tests.test_first_month_visible_pure import first_on  # noqa: E402


def test_property_one_sum_for_any_pay_from_before_the_opening_with_one_leaving_and_one_return_in_both_modes():
    """3000 worlds: 1-3 weekdays, the group opens F0 (04 - 20.02), the student pays from ANY day p of February before the first lesson F, leaves on a day L of the group (after F, a lesson of the day counts: he leaves in the evening) and comes back on R
    (the morning).  Common month: the sum of February = price x (lessons of the student: d >= F and (d <= L or d >= R)) / (lessons of the month by the weekdays).  Personal month (the chain from F, the return is inside the first period: a pause between):
    the period F .. F + 1 month - 1 is extended by the days between the leaving and the return (a pause) and costs the whole price.  The oracle is written from the weekdays and the dates, the ledger is not asked (LESSONS 313)."""
    rnd, bad = random.Random(20271), []
    for k in range(3000):
        wds = tuple(sorted(rnd.sample(range(1, 7), rnd.choice((1, 2, 2, 3)))))
        f0 = F(rnd.randint(4, 20))
        slots = [V(f"d{w}", w, first_on(w, f0), at(J(18), 10)) for w in wds]
        opening = min(first_on(w, f0) for w in wds)
        if opening <= F(1) + timedelta(days=1):
            continue
        p = F(rnd.randint(1, (opening - F(1)).days))
        L = opening + timedelta(days=rnd.randint(0, 12))
        R = L + timedelta(days=rnd.randint(1, 10))
        stays = [bl.Stay(p, L, joined_at=at(J(20), 10), left_at=at(L, 20)), bl.Stay(R, None, joined_at=at(R, 10))]
        common = world(slots, stays, today=F(28))
        month = mdays(F(1), F(28), wds)
        want = ps.prorated(800_000, sum(1 for d in month if d >= opening and (d <= L or d >= R)), len(month))
        got = amount(common, F(1))
        begin = opening if mdays(p, opening - timedelta(days=1), wds) else p      # a lesson of the weekdays between his day and the opening moves the start; none - it stays his own
        end = D(2027, 3, begin.day) - timedelta(days=1) + timedelta(days=(R - L).days - 1)      # the return inside the paid period: the days between are a pause, the period is extended by them and costs the whole price
        personal = [(s.period_end, s.amount) for s in bl.run_ledger(world(slots, stays, today=D(2027, 3, 5), anchor=ps.PAYMENT_DATE)).segments if s.kind == "period" and s.period_start == begin and s.amount]
        want_personal = (end, 800_000)
        if got != want or personal != [want_personal]:
            bad.append((wds, str(p), str(opening), str(L), str(R), got, want, personal, want_personal))
    assert not bad, (len(bad), bad[:3], sum(1 for b in bad if b[5] != b[6]), sum(1 for b in bad if b[7] != [b[8]]))


# ---------------------------------------------------------------------------------------------------------------- theory 15.3: the draft counts all the days, a former stay is not a stay in the group, the answer «Нет»

from tests.test_first_month_visible_pure import composition as visible_composition, stopped, vfacts, vreal  # noqa: E402


def with_answer(inp, slots, confirmed):
    """The same world whose group carries the answer «the group did not work before this first lesson» (the line ``lessons_start_confirmed``)."""
    facts, real, shared = replace(vfacts(slots), confirmed_start=confirmed), vreal(slots), {}
    return replace(inp, composition=lambda m, c: visible_composition(facts, real, m, c, shared))


def test_theory_15_3_item1_the_first_record_of_the_group_counts_the_removed_days_too():
    """10.01 Mon / Wed / Fri «from 15.02» are written; the student is added 12.01 with «Оплата с» 01.01; 02.02 all three are removed (from their own date) and Tue / Thu / Sat «from 15.02» are written.  The first record of the schedule is 10.01 (the removed days
    count): December is over by then, but the student was added 12.01, after it - nobody was in the group while it ran.  The first lesson is Tue 16.02: January 0, February Tue 16, 23 + Thu 18, 25 + Sat 20, 27 = 6 of 12 = 400 000 (before: the draft of 02.02
    was taken for the first record, 'January was over': 1 600 000); the personal month: 800 000."""
    old = [V(f"o{w}", w, F(15), at(J(10), 10), stops=stopped((at(F(2), 9), F(15)))) for w in (1, 3, 5)]
    new = [V(f"n{w}", w, F(15), at(F(2), 11)) for w in (2, 4, 6)]
    stays = [bl.Stay(J(1), None, joined_at=at(J(12), 10))]
    assert bl.run_ledger(world(old + new, stays, today=F(28))).debt == 400_000
    assert bl.run_ledger(world(old + new, stays, today=F(28), anchor=ps.PAYMENT_DATE)).debt == 800_000


def test_theory_15_3_item2_a_former_stay_of_the_student_is_not_a_stay_in_the_group_that_was_working():
    """He studied in October and left; 10.02, after the schedule was written (Mon / Wed / Fri «from 15.02», 05.02), he is brought back with «Оплата с» 20.01.  The old stay is over before 20.01: it says nothing about the group 'working' for the new one -
    February is 6 of 12 = 400 000, the same as for a newcomer (before: 800 000)."""
    slots = sched(MWF, F(15), at(F(5), 10))
    back = [bl.Stay(D(2026, 10, 5), D(2026, 10, 20), joined_at=at(D(2026, 10, 5), 10), left_at=at(D(2026, 10, 20), 20)), bl.Stay(J(20), None, joined_at=at(F(10), 10))]
    new = [bl.Stay(J(20), None, joined_at=at(F(10), 10))]
    assert amount(world(slots, back, today=F(28), start=D(2026, 10, 1)), F(1)) == amount(world(slots, new, today=F(28), start=D(2026, 10, 1)), F(1)) == 400_000


def recruiting(first_lesson, confirmed=None, answer_first=None):
    """No schedule yet; A pays from 01.12 (800 000 + 800 000), B the same but paid 800 000, C from 03.01; 05.01 Mon / Wed / Fri are written «from ``first_lesson``»."""
    slots = sched(MWF, first_lesson, at(J(5), 10))
    stays = {"A": bl.Stay(D(2026, 12, 1), None, joined_at=at(D(2026, 11, 28), 10)), "B": bl.Stay(D(2026, 12, 1), None, joined_at=at(D(2026, 12, 10), 10)), "C": bl.Stay(J(3), None, joined_at=at(J(3), 10))}
    out = {}
    for who, st in stays.items():
        inp = world(slots, [st], today=J(31), start=D(2026, 10, 1), credits=[credit("p", D(2026, 12, 10), 800_000)] if who == "B" else ())
        out[who] = bl.run_ledger(with_answer(inp, slots, confirmed) if confirmed is not None else inp)
    return out


def test_theory_15_3_item3_before_the_answer_the_old_sums_stand_and_the_question_is_asked():
    """Added 28.11 (pays from 01.12), 10.12 (pays from 01.12, paid 800 000), 03.01 (pays from 03.01); 05.01 Mon / Wed / Fri «from 11.01».  No answer: A charged Dec 800 000 + Jan 800 000 = 1 600 000 and owes it all, B owes 800 000, C is
    9 of 13 = 554 000 (January is running on 05.01: nothing is over for him); ``own_first`` of ALL THREE is their own first day: the question «did the group work before 11.01?» stands."""
    got = recruiting(J(11))
    assert [(x.charged, x.debt) for x in got.values()] == [(1_600_000, 1_600_000), (1_600_000, 800_000), (554_000, 554_000)]
    assert [x.own_first for x in got.values()] == [D(2026, 12, 1), D(2026, 12, 1), J(3)]


def test_theory_15_3_item3_the_answer_no_moves_the_start_for_all_and_holds_only_for_that_first_lesson():
    """The answer «No» for 11.01: the group did not work, the start is shifted for everybody: 9 of 13 = 554 000 charged to each (A and B: December costs nothing).  The start moved to 18.01 afterwards: the answer was about 11.01 and does not hold -
    the old sums (1 600 000; C: 6 of 13 = 369 000) and the question again."""
    got = recruiting(J(11), confirmed=J(11))
    assert [x.charged for x in got.values()] == [554_000, 554_000, 554_000] and [x.own_first for x in got.values()] == [D(2026, 12, 1), D(2026, 12, 1), J(3)]
    moved = recruiting(J(18), confirmed=J(11))
    assert [x.charged for x in moved.values()] == [1_600_000, 1_600_000, 369_000] and moved["A"].own_first == D(2026, 12, 1)
