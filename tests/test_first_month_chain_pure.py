"""ALGO-94, round three (FIRST_MONTH_THEORY section 14): a day added later is read by its REAL schedule (14.1), an agreement is not earlier than the first paid day of the student (14.2), a participation closed by a TRANSFER
reads the schedule as it stood when the last stay of the chain of transfers closed (14.3).

Pure: no database.  The worlds run the real ``facts_of`` -> ``composition_of`` -> ``run_ledger``; January 2027 (1.01 is a Friday), price 800 000, the common month.  The expected sums are counted by hand:
``(amount, lessons of the student, lessons of the month)``.  The oracles of the properties are written from the raw facts of a world (the weekday of a day on a date, the stop), not from the rule under test.
"""
import random
from datetime import date as D, datetime, timedelta

import pytest

from src.auth import billing_ledger as bl
from tests.test_first_month_visible_pure import ONE, V, WORLDS, at, biz, composition, first_on, run, stopped, vfacts, vreal  # noqa: F401

pytestmark = pytest.mark.time_limit(280)


def J(day: int) -> D:
    return D(2027, 1, day)


DEC = at(D(2026, 12, 20), 12)
FRI_STOPPED = at(J(5), 12)          # the day the Friday was taken off / corrected


# ---------------------------------------------------------------------------------------------------------------- 14.1: the view «as at the first lesson» belongs to an ORIGINAL day only


OLD_MONDAY = V("mon", 1, D(2026, 12, 7), at(D(2026, 12, 7), 9))


def k1_world():
    """An old group on Mondays; 11.01 a Friday was added (the date by default: today), 13.01 it was moved to Tuesday «from 14.01» (tomorrow)."""
    return [OLD_MONDAY, V("x", 5, J(11), at(J(11), 9), revs=[(J(14), 2, at(J(13), 9))])]


def test_k1_a_day_added_later_and_moved_is_a_tuesday_only_from_the_date_of_the_move():
    """The Friday of 11.01 (not original: the group is old) is a Friday until 14.01 (no Friday of it came before: the first one is 15.01) and a Tuesday from 14.01: Tue 19, 26.  The month: Mon 4 + Tue 2 = 6; a student from 14.01
    (10:00): Mon 18, 25 + Tue 19, 26 = 4 of 6 = 533 000.  Head 29ae834e: 4 of 7 = 457 000 (the Tuesday 12.01, that never was, was counted)."""
    assert run(k1_world(), bl.Stay(J(14), None, joined_at=at(J(14), 10))) == (533_000, 4, 6)
    f = vfacts(k1_world())
    pattern = composition(f, vreal(k1_world()), at(J(14), 10), None).pattern(J(1), J(31))
    assert [d.day for d, _ in pattern] == [4, 11, 18, 19, 25, 26]


def test_k1_an_original_day_corrected_before_its_first_lesson_is_still_read_as_at_that_lesson():
    """What 14.1 does NOT touch: an original Friday moved to Thursday «from 12.01» before its first lesson (15.01) is a Thursday from the beginning (t07 of the round two): Mon 4 + Wed 4 + Thu 7, 14, 21, 28 = 12."""
    slots = [V("mon", 1, J(11), at(J(11), 9)), V("wed", 3, J(11), at(J(11), 9)), V("x", 5, J(11), at(J(11), 9), revs=[(J(12), 4, at(J(11), 9, 10))])]
    pattern = composition(vfacts(slots), vreal(slots), at(J(13), 10), None).pattern(J(1), J(31))
    assert [d.day for d, _ in pattern if d.isoweekday() == 4] == [7, 14, 21, 28] and len(pattern) == 12


def _own_days(x: V, known_until: datetime):
    """The days of ONE added day by its own raw facts: from its ``validFrom``, the weekday the last revision written not after the moment gives on the date, before the stop written not after the moment."""
    stop = [e for w, e in sorted(x.stops) if w <= known_until]
    end = stop[-1] if stop else None
    out = []
    d = x.vf
    while d <= J(31):
        wd = x.wd
        for e, new, w in sorted(x.revs):
            if e <= d and w <= known_until:
                wd = new
        if (end is None or d < end) and wd == d.isoweekday():
            out.append(d)
        d += ONE
    return out


def test_property_the_template_of_a_day_that_is_not_original_is_its_real_schedule():
    """3 000 worlds: an old Monday + 1-3 days added in January (never original: the group is old) with corrections and a stop; an open agreement of the end of the month: the denominator is the Mondays of January and, for every added day,
    the days it really gives by its ``validFrom``, its corrections and its stop (counted here from the raw facts, day by day)."""
    rnd = random.Random(9411)
    moment = at(J(28), 12)
    for _ in range(WORLDS):
        slots = [OLD_MONDAY]
        for k in range(rnd.randint(1, 3)):
            vf = J(rnd.randint(6, 20))
            written = at(vf, rnd.randint(8, 18)) - timedelta(days=rnd.choice((0, 0, 1, 2)))
            revs = [(vf + timedelta(days=rnd.randint(0, 9)), rnd.randint(1, 7), written + timedelta(hours=rnd.randint(1, 80))) for _ in range(rnd.choice((0, 1, 1, 2)))]
            if len({e for e, _, _ in revs}) < len(revs):
                continue
            stops = [(written + timedelta(hours=rnd.randint(1, 120)), vf + timedelta(days=rnd.randint(3, 25)))] if rnd.random() < 0.3 else []
            slots.append(V(f"x{k}", rnd.randint(1, 7), vf, written, stops=stops, revs=revs))
        rnd.shuffle(slots)
        got = sorted(d for d, _ in composition(vfacts(slots), vreal(slots), moment, None).pattern(J(1), J(31)))
        want = sorted([d for d in (J(n) for n in range(1, 32)) if d.isoweekday() == 1] + [d for x in slots if x.i != "mon" for d in _own_days(x, moment)])
        assert got == want, [(x.i, x.wd, str(x.vf), str(x.rec), x.stops, x.revs) for x in slots]


# ---------------------------------------------------------------------------------------------------------------- 14.2: the agreement is not earlier than the first PAID day of the student

A = [V("mon", 1, J(11), DEC), V("wed", 3, J(11), DEC), V("fri", 5, J(11), DEC)]
B = [V("mon", 1, J(11), DEC), V("wed", 3, J(11), DEC), V("fri", 5, J(11), DEC, stops=[(FRI_STOPPED, J(11))]), V("thu", 4, J(11), FRI_STOPPED + timedelta(minutes=5))]      # the Friday taken off, a Thursday written 05.01
C = [V("mon", 1, J(11), DEC), V("wed", 3, J(11), DEC), V("fri", 5, J(11), DEC, revs=[(J(11), 4, FRI_STOPPED)])]                                                      # the same by the button «изменить»


def written(day: D) -> bl.Stay:
    """A student paying from 11.01 written down on ``day`` at 12:00."""
    return bl.Stay(J(11), None, joined_at=at(day, 12))


@pytest.mark.parametrize("world, name", [(B, "taken off and written"), (C, "corrected")])
@pytest.mark.parametrize("day", [D(2026, 12, 25), J(8)])
def test_14_2_the_four_cells_one_group_one_lessons_one_sum(world, name, day):
    """The Friday of 05.01 is replaced by a Thursday (by two actions or by one), the student pays from 11.01 and was written down 25.12 or 08.01.  The month has Mon 4 + Wed 4 + Thu 4 = 12 and the student Mon 11, 18, 25 + Wed 13, 20, 27 +
    Thu 14, 21, 28 = 9: 9 of 12 = 600 000 in every cell.  Head 29ae834e: 9 of 17 = 424 000 (taken off and written, written 25.12) and 9 of 13 = 554 000 (corrected, written 25.12)."""
    assert run(world, written(day)) == (600_000, 9, 12), (name, day)


def test_14_2_a_group_with_no_correction_is_the_same_for_every_day_of_writing():
    """Mon, Wed, Fri written 20.12: nothing was corrected; 9 of 13 = 554 000 for a student written 25.12 and 08.01 alike."""
    assert run(A, written(D(2026, 12, 25))) == run(A, written(J(8))) == (554_000, 9, 13)


def test_14_2_the_agreement_is_the_first_paid_day_and_not_before_the_first_lesson_of_the_group():
    """Paying from 04.01, written 25.12: the first paid day is 04.01, but the group gives its first lesson on 11.01 and before it the schedule is a draft: the agreement is made at 11.01 00:00 and sees the correction of 05.01 (the Friday is
    gone, the Thursday is in): Mon 11, 18, 25 + Wed 13, 20, 27 + Thu 14, 21, 28 = 9 of 12 = 600 000 (head 29ae834e: 9 of 17 = 424 000).  ``bl.agreement`` itself is the later of the start of the period, the first paid day and the writing."""
    stay = bl.Stay(J(4), None, joined_at=at(D(2026, 12, 25), 12))
    assert run(B, stay) == (600_000, 9, 12)
    assert bl.agreement([stay], J(1), J(31))[0] == at(J(4), 0)
    assert bl.agreement([bl.Stay(J(1), None, joined_at=at(D(2026, 12, 25), 12))], J(1), J(31))[0] == at(J(1), 0)      # from the very start of the period: the start of the period


def test_14_2_a_stay_opened_by_a_transfer_gives_no_first_paid_day():
    """The month was already going on when the transfer opened the stay (15.01 20:00, first day 16.01): the agreement is the moment he was written down, not 00:00 of 16.01 (world H of the review)."""
    moved = bl.Stay(J(16), None, joined_at=at(J(15), 20), opened_by_transfer=True)
    assert bl.agreement([moved], J(1), J(31))[0] == at(J(15), 20)
    assert bl.agreement([bl.Stay(J(16), None, joined_at=at(J(15), 20))], J(1), J(31))[0] == at(J(16), 0)


def test_14_2_world_h_a_day_written_after_a_transfer_is_not_in_the_agreement_of_the_new_stay():
    """Mon, Wed, Fri written 20.12 «from 11.01» (the month: 4 + 4 + 5 = 13) and a Saturday written 15.01 22:00 «from 23.01» (after the transfer of 20:00); the student is moved in 15.01 20:00 (first day 16.01).  The agreement is the moment of the
    transfer: the Saturday is not in it: Fri 22, 29 + Mon 18, 25 + Wed 20, 27 = 6 of 13 = 369 000 (the question of the new lessons stays).  Without 14.2 for transfers the agreement of 16.01 00:00 would see the Saturday silently: Sat 23, 30 more,
    8 of 15 = 427 000."""
    slots = A + [V("sat", 6, J(23), at(J(15), 22))]
    moved = bl.Stay(J(16), None, joined_at=at(J(15), 20), opened_by_transfer=True)
    assert run(slots, moved) == (369_000, 6, 13)
    assert run(slots, replace_flag(moved, False)) == (427_000, 8, 15)


def replace_flag(stay: bl.Stay, flag: bool) -> bl.Stay:
    from dataclasses import replace
    return replace(stay, opened_by_transfer=flag)


def test_14_2_the_agreement_is_not_before_the_first_lesson_of_the_group():
    """Mon, Wed, Fri written 20.12 «from 11.01», Friday taken off 05.01; the student pays from 01.01 and leaves 27.01: the group began on 11.01, the Friday is no day of the agreement: Mon 11, 18, 25 + Wed 13, 20, 27 + Thu 14, 21, 28 = 9 of 12;
    the student left 27.01 20:00 (Mon 11, 18, 25 + Wed 13, 20, 27 + Thu 14, 21 = 8 of 12 = 533 000, theory 14)."""
    stay = bl.Stay(J(1), J(27), joined_at=at(D(2026, 12, 20), 12), left_at=at(J(27), 20))
    assert run(B, stay, today=J(28), credits=[]) == (533_000, 8, 12)


def test_14_2_the_first_paid_day_is_the_first_of_all_the_stays_of_the_period_and_a_later_return_does_not_move_it():
    """Two stays: 11.01-12.01 (written 25.12, left 12.01 20:00) and from 20.01 (written 19.01): the agreement is the first paid day, 11.01 00:00, for the cell.  The month (Thu in, Fri out): 12; the student: Mon 11 + Wed 20, Thu 21, Mon 25,
    Wed 27, Thu 28 = 6: 6 of 12 = 400 000."""
    stays = [bl.Stay(J(11), J(12), joined_at=at(D(2026, 12, 25), 12), left_at=at(J(12), 20)), bl.Stay(J(20), None, joined_at=at(J(19), 12))]
    assert bl.agreement(stays, J(1), J(31)) == (at(J(11), 0), None)
    assert run(B, stays) == (400_000, 6, 12)


def test_14_2_a_stay_with_no_stamp_is_known_always_and_the_first_paid_day_still_counts():
    assert bl.agreement([bl.Stay(J(11), None, None)], J(1), J(31))[0] == at(J(11), 0)


def _edit_world(rnd: random.Random):
    """Mon, Wed, Fri written 20.12 + ONE edit written on ``edit_at`` (before 00:00 of the first paid day): a day taken off from a date, a day moved to another weekday, a new day added."""
    slots = [V("mon", 1, J(11), DEC), V("wed", 3, J(11), DEC), V("fri", 5, J(11), DEC)]
    first = J(rnd.randint(11, 16))
    written_at = at(first, 0) - timedelta(minutes=rnd.randint(30, 9 * 24 * 60))
    kind = rnd.choice(("stop", "move", "add", "stop+add"))
    day = biz(written_at)
    if kind in ("stop", "stop+add"):
        slots[2] = V("fri", 5, J(11), DEC, stops=[(written_at, max(J(11), day + timedelta(days=rnd.randint(0, 12))))])
    if kind == "move":
        slots[2] = V("fri", 5, J(11), DEC, revs=[(max(J(11), day + timedelta(days=rnd.randint(0, 10))), rnd.choice((2, 4, 6)), written_at)])
    if kind in ("add", "stop+add"):
        slots.append(V("new", rnd.choice((2, 4, 6, 7)), max(J(11), day + timedelta(days=rnd.randint(0, 3))), written_at + timedelta(minutes=5)))
    return slots, first, written_at


def test_property_the_order_of_entering_does_not_change_the_sum_for_an_edit_before_the_first_paid_day():
    """3 000 worlds: an edit of the schedule written before the first paid day of the student; the student written BEFORE the edit gets the same sum as the student written AFTER it (both before the first paid day)."""
    rnd = random.Random(9412)
    differs = 0
    for _ in range(WORLDS):
        slots, first, written_at = _edit_world(rnd)
        before = bl.Stay(first, None, joined_at=written_at - timedelta(minutes=rnd.randint(1, 20_000)))
        after = bl.Stay(first, None, joined_at=min(written_at + timedelta(minutes=rnd.randint(10, 20_000)), at(first, 0)))
        a, b = run(slots, before), run(slots, after)
        assert a == b, ([(x.i, x.wd, str(x.vf), x.stops, x.revs) for x in slots], first, written_at)
        differs += run(slots, before)[2] != 13
    assert differs > WORLDS // 4          # the worlds really change the month (a world that changes nothing proves nothing)


@pytest.mark.parametrize("written_at", [at(J(11), 9), at(J(12), 9)])
def test_14_2_an_edit_after_the_first_lesson_of_the_group_does_not_move_a_student_who_pays_from_the_eleventh(written_at):
    """Mon, Wed, Fri written 20.12 «from 11.01»; the Friday moved to Thursday «from 12.01», written 11.01 09:00 or 12.01 09:00 (after 00:00 of the first lesson, so after the agreement of a student who pays from 11.01 and was written
    25.12): the agreement does not know it: 9 of 13 = 554 000 before and after the writing."""
    slots = [V("mon", 1, J(11), DEC), V("wed", 3, J(11), DEC), V("fri", 5, J(11), DEC, revs=[(J(12), 4, written_at)])]
    assert run(slots, written(D(2026, 12, 25)), today=J(10))[1:] == (9, 13)          # before the writing
    assert run(slots, written(D(2026, 12, 25)), today=J(31)) == (554_000, 9, 13)      # after it


def test_property_the_order_of_entering_does_not_change_the_sum_for_an_edit_before_the_first_lesson_of_the_group():
    """3 000 worlds: the group gives its first lesson on 11.01; an edit written before 00:00 of that day; a student of ANY first paid day (01.01 .. 20.01) written before the edit or after it (before 11.01 00:00): the same sum."""
    rnd = random.Random(9414)
    for _ in range(WORLDS):
        slots, _, written_at = _edit_world(rnd)
        written_at = at(J(11), 0) - timedelta(minutes=rnd.randint(30, 9 * 24 * 60))
        slots = [replace_written(x, written_at) for x in slots]
        first = J(rnd.randint(1, 20))
        before = bl.Stay(first, None, joined_at=written_at - timedelta(minutes=rnd.randint(1, 20_000)))
        after = bl.Stay(first, None, joined_at=written_at + timedelta(minutes=rnd.randint(1, int((at(J(11), 0) - written_at).total_seconds() // 60))))
        assert run(slots, before) == run(slots, after), ([(x.i, x.wd, str(x.vf), x.stops, x.revs) for x in slots], first, written_at)


def replace_written(x: V, written_at: datetime) -> V:
    """The edit of a world of ``_edit_world`` (a stop, a correction, an added day) moved to ``written_at``; the days written 20.12 stay."""
    if x.rec != DEC or x.stops or x.revs:
        x.stops = [(written_at, e) for _, e in x.stops]
        x.revs = [(e, wd, written_at) for e, wd, _ in x.revs]
        x.rec = written_at + timedelta(minutes=5) if x.i == "new" else x.rec
    return x


# ---------------------------------------------------------------------------------------------------------------- 14.3: a participation closed by a TRANSFER reads the chain

LATE = [V("mon", 1, J(11), at(J(11), 9)), V("wed", 3, J(13), at(J(12), 9)), V("fri", 5, J(15), at(J(12), 9))]              # Monday written 11.01 09:00, Wed / Fri the next morning
OUT = bl.Stay(J(11), J(11), joined_at=at(J(11), 10), left_at=at(J(11), 20))                                                    # closed by a transfer 11.01 20:00


def test_14_3_an_open_descendant_reads_the_schedule_now_all_closed_the_schedule_of_the_last_closing():
    """The old group: Mon 11.01 09:00, Wed / Fri written 12.01 09:00.  The stay of 11.01 is closed by a transfer at 20:00.  A descendant is OPEN: the schedule NOW, 1 of 13 = 62 000.  The chain ended by a leaving 11.01 21:00 (before the
    writing): the schedule of that moment, Monday only: 1 of 4 = 200 000.  The chain ended 12.01 12:00 (after it): 1 of 13 = 62 000."""
    assert run(LATE, OUT, transfer=True, today=J(12)) == (62_000, 1, 13)
    assert run(LATE, OUT, transfer=True, today=J(12), chain=at(J(11), 21)) == (200_000, 1, 4)
    assert run(LATE, OUT, transfer=True, today=J(12), chain=at(J(12), 12)) == (62_000, 1, 13)


def test_14_3_a_chain_that_ends_in_a_leaving_is_the_same_as_the_leaving_itself():
    """Closed by a transfer 11.01 20:00 and the chain ended 11.01 21:00 = the stay left at 21:00: the same pattern and the same numerator."""
    f, real = vfacts(LATE), vreal(LATE)
    chain = composition(f, real, at(J(11), 10), at(J(11), 20), None, True, at(J(11), 21))
    left = composition(f, real, at(J(11), 10), at(J(11), 21), None, False)
    assert chain.pattern(J(1), J(31)) == left.pattern(J(1), J(31)) and chain.starts(J(1), J(31)) == left.starts(J(1), J(31)) and chain.agreed(J(1), J(31)) == left.agreed(J(1), J(31))


def test_14_3_two_contracts_of_one_loader_with_different_chains_do_not_share_a_template():
    f, real = vfacts(LATE), vreal(LATE)
    memory = {}
    short = composition(f, real, at(J(11), 10), at(J(11), 20), memory, True, at(J(11), 21)).pattern(J(1), J(31))
    open_ = composition(f, real, at(J(11), 10), at(J(11), 20), memory, True, None).pattern(J(1), J(31))
    assert len(short) == 4 and len(open_) == 13


def test_property_a_chain_is_a_leaving_at_its_last_closing_and_open_is_open():
    """3 000 worlds of days written at random moments: closed by a transfer + the chain closed at X = closed by a leaving at X (pattern, numerator, the agreed lessons); closed by a transfer + an open descendant = an open stay."""
    rnd = random.Random(9413)
    for _ in range(WORLDS):
        slots = [V(f"s{k}", rnd.randint(1, 7), J(rnd.randint(11, 18)), at(J(rnd.randint(10, 14)), rnd.randint(8, 20))) for k in range(rnd.randint(2, 4))]
        f, real = vfacts(slots), vreal(slots)
        moment = at(J(rnd.randint(10, 13)), rnd.randint(8, 20))
        closed = moment + timedelta(minutes=rnd.randint(1, 3000))
        last = closed + timedelta(minutes=rnd.randint(0, 6000))
        if closed < min(x.rec for x in slots):
            continue          # A1.3 judges the closing of the STAY itself (an empty composition), the chain moves only what is seen
        chain = composition(f, real, moment, closed, None, True, last)
        left = composition(f, real, moment, last, None, False)
        open_ = composition(f, real, moment, None, None, False)
        for call in (lambda c: c.pattern(J(1), J(31)), lambda c: c.agreed(J(1), J(31)), lambda c: c.starts(J(1), J(31))):
            assert call(chain) == call(left), (moment, closed, last)
            assert call(composition(f, real, moment, closed, None, True, None)) == call(open_), (moment, closed)
