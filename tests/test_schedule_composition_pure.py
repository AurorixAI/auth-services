"""LEDGER-FREEZE А1 (the composition of a period): the pure rules of ``schedule_composition`` and the seam ``bl.outside_composition`` - no database.

World of the examples (the ТЗ): November 2026, 1.11 is a Sunday: Tue 3, 10, 17, 24 · Wed 4, 11, 18, 25 · Thu 5, 12, 19, 26.  Group «5А»: Tue + Thu 15:00-16:00 are the ORIGINAL schedule (written 01.10); a Wednesday slot is added 14.11 «с 18.11»."""
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from src.auth import billing_ledger as bl
from src.auth import payment_status as ps
from src.auth import schedule_composition as sc
from src.auth.ledger_service import occurrence_start
from tests.pay2_ledger_helpers import make

D = date
TUE, WED, THU = "s2", "s3", "s4"


def slot(slot_id, weekday, valid_from, start="15:00", end="16:00"):
    return {"id": slot_id, "dayOfWeek": weekday, "startTime": start, "endTime": end, "format": "offline", "validFrom": valid_from}


def at(day, hhmm="12:00"):
    """A Tashkent wall time as the naive UTC moment of the clock of the stays."""
    h, m = (int(x) for x in hhmm.split(":"))
    return sc.day_start(day) + timedelta(hours=h, minutes=m)


ORIGINAL = [slot(TUE, 2, "2026-10-01"), slot(THU, 4, "2026-10-01")]
GROUP = SimpleNamespace(id="g", created_at=None, schedule=[*ORIGINAL, slot(WED, 3, "2026-11-18")])
TT = SimpleNamespace(id="g", created_at=None, schedule=ORIGINAL)                    # the group before the Wednesday
ADDED = {WED: at(D(2026, 11, 14))}


def facts(stops=None, overrides=(), added=None, group=GROUP):
    return sc.facts_of(group, ADDED if added is None else added, stops or {}, overrides)


def days_of(group, a, b, regular=False, pattern=False):
    """The resolved lessons of the group (the real ones, every slot from its validFrom) as the loader's ``_lesson_items`` gives them."""
    out = []
    day = a
    while day <= b:
        for s in group.schedule:
            if s["dayOfWeek"] == day.isoweekday() and day.isoformat() >= s["validFrom"]:
                out.append({"id": s["id"], "occurrenceDate": day.isoformat(), "startTime": s["startTime"], "endTime": s["endTime"], "isOneOff": False})
        day += timedelta(days=1)
    return out


def composition(moment, closed_at=None, stops=None, overrides=(), added=None, group=GROUP, extra=()):
    f = facts(stops, overrides, added, group)
    return sc.composition_of(f, moment, closed_at, lambda a, b, regular, pattern: [*days_of(group, a, b), *extra], lambda item: occurrence_start(date.fromisoformat(item["occurrenceDate"]), item), occurrence_start)


def nov(comp, kind="pattern"):
    pick = comp.pattern if kind == "pattern" else comp.starts
    return sorted(d.day for d, _ in pick(D(2026, 11, 1), D(2026, 11, 30), True))


# ---------------------------------------------------------------------------------------------------------------- А1.3: who is in the composition
def test_a_slot_written_after_the_agreement_is_outside_the_composition_one_written_before_is_in():
    assert nov(composition(at(D(2026, 11, 11), "09:00"))) == [3, 5, 10, 12, 17, 19, 24, 26]                        # А-1: the agreement of Alia (11.11), the Wednesday written 14.11: not in the price
    assert nov(composition(at(D(2026, 11, 14), "12:00"))) == [3, 5, 10, 12, 17, 18, 19, 24, 25, 26]               # the same moment as the record: in (R <= T)
    assert nov(composition(at(D(2026, 11, 20), "09:00"))) == [3, 5, 10, 12, 17, 18, 19, 24, 25, 26]               # А-11 / А-12: a student written down after it: M = 10 (the Wednesday from ITS date: 18, 25 - not 4, 11)
    assert composition(at(D(2026, 11, 11))).holds(WED) is False and composition(at(D(2026, 11, 20))).holds(WED) is True


def test_the_original_schedule_is_always_in_and_a_slot_without_a_journal_line_is_recorded_at_the_start_of_its_valid_from():
    only = SimpleNamespace(id="g", created_at=None, schedule=[slot(TUE, 2, "2026-10-01"), slot(THU, 4, "2026-10-02")])             # written within a day of each other: both original
    assert nov(composition(at(D(2026, 10, 1), "00:30"), group=only, added={})) == [3, 5, 10, 12, 17, 19, 24, 26]               # А-9 / the month of the connection: the original schedule holds for a student of 01.10
    late = SimpleNamespace(id="g", created_at=None, schedule=[slot(TUE, 2, "2026-10-01"), slot(WED, 3, "2026-11-18")])
    assert composition(at(D(2026, 11, 17), "23:59"), group=late, added={}).holds(WED) is False                                  # no line: R = 00:00 of its validFrom (old slots, before the journal)
    assert composition(at(D(2026, 11, 18), "00:00"), group=late, added={}).holds(WED) is True


def test_the_moments_are_compared_by_tashkent_time_23_30_and_00_30():
    """А1.1: ``T`` = the later of the start of the period (00:00 Tashkent) and the moment of the record; the slot is written down 14.11 at 23:30 or 15.11 at 00:30 Tashkent."""
    for written, period_start, inside in ((at(D(2026, 11, 14), "23:30"), D(2026, 11, 15), True), (at(D(2026, 11, 15), "00:30"), D(2026, 11, 15), False), (at(D(2026, 11, 15), "00:30"), D(2026, 11, 16), True)):
        stay = bl.Stay(D(2026, 10, 1), None, at(D(2026, 10, 1)))
        moment, _ = bl.agreement([stay], period_start, period_start + timedelta(days=29))
        assert composition(moment, added={WED: written}).holds(WED) is inside, (written, period_start)
    assert at(D(2026, 11, 14), "23:30") < at(D(2026, 11, 15), "00:00") < at(D(2026, 11, 15), "00:30")                          # the clock of the stays is UTC: Tashkent is +5


def test_the_agreement_is_the_later_of_the_start_of_the_period_and_the_moment_the_student_was_written_down():
    joined = at(D(2026, 11, 20), "09:00")
    assert bl.agreement([bl.Stay(D(2026, 11, 11), None, joined)], D(2026, 11, 1), D(2026, 11, 30))[0] == joined                  # А-12: «Оплата с» 11.11, written down 20.11: the day of the record
    assert bl.agreement([bl.Stay(D(2026, 10, 1), None, at(D(2026, 10, 1)))], D(2026, 11, 1), D(2026, 11, 30))[0] == at(D(2026, 11, 1), "00:00")   # long in the group: the start of the period
    assert bl.agreement([bl.Stay(D(2026, 10, 1), None, None)], D(2026, 11, 1), D(2026, 11, 30))[0] == at(D(2026, 11, 1), "00:00")                  # a stay with no stamp is known always
    two = [bl.Stay(D(2026, 11, 3), D(2026, 11, 4), at(D(2026, 11, 3)), at(D(2026, 11, 4))), bl.Stay(D(2026, 11, 20), None, at(D(2026, 11, 20)))]
    assert bl.agreement(two, D(2026, 11, 1), D(2026, 11, 30)) == (at(D(2026, 11, 3)), None)                                  # the first stay of the cell; one of them is open: no «closed at»


def test_every_stay_closed_before_the_first_slot_was_written_gives_an_empty_composition():
    nobody = SimpleNamespace(id="g", created_at=None, schedule=[slot(TUE, 2, "2026-11-13"), slot(THU, 4, "2026-11-13")])
    first = {TUE: at(D(2026, 11, 13)), THU: at(D(2026, 11, 13))}
    shut = composition(at(D(2026, 11, 3)), closed_at=at(D(2026, 11, 12)), group=nobody, added=first)                          # А-8: У1 was taken out 12.11, the schedule written 13.11
    assert nov(shut) == [] and nov(shut, "starts") == [] and shut.holds(TUE) is False
    assert nov(composition(at(D(2026, 11, 3)), closed_at=at(D(2026, 11, 14)), group=nobody, added=first)) == [3, 5, 10, 12, 17, 19, 24, 26]     # taken out after it: the original schedule
    assert nov(composition(at(D(2026, 11, 3)), closed_at=None, group=nobody, added=first)) == [3, 5, 10, 12, 17, 19, 24, 26]                      # А-8 У2: still in the group


# ---------------------------------------------------------------------------------------------------------------- А1.4: the denominator
def test_the_stop_is_the_one_that_was_written_at_the_agreement_a_later_stop_or_a_move_of_it_changes_nothing():
    stop_nov20 = [(at(D(2026, 11, 2)), "2026-11-20")]
    assert nov(composition(at(D(2026, 11, 1)), stops={THU: stop_nov20}, group=TT)) == [3, 5, 10, 12, 17, 19, 24, 26]                    # А-5: written after the agreement of 01.11: M = 8
    assert nov(composition(at(D(2026, 11, 23), "09:00"), stops={THU: stop_nov20}, group=TT)) == [3, 5, 10, 12, 17, 19, 24]               # А-6: written before: Tue 4 + Thu 5, 12, 19 = 7 (not 4)
    moved = [(at(D(2026, 11, 2)), "2026-11-20"), (at(D(2026, 11, 25)), "2026-11-27")]                                          # the stop is moved 25.11 (the row is edited in place, the journal keeps both)
    assert nov(composition(at(D(2026, 11, 23), "09:00"), stops={THU: moved}, group=TT)) == [3, 5, 10, 12, 17, 19, 24]                   # a student of 23.11: the first line
    assert nov(composition(at(D(2026, 11, 26), "09:00"), stops={THU: moved}, group=TT)) == [3, 5, 10, 12, 17, 19, 24, 26]               # of 26.11: the moved one (26 < 27)


def test_the_day_and_the_time_of_a_slot_are_those_it_had_when_the_period_was_agreed():
    class Rev:
        def __init__(self, effective, created, day):
            self.scope, self.lesson_id, self.effective_date, self.created_at = "recurring", TUE, effective, created
            self.payload = {"dayOfWeek": day, "startTime": "15:00", "endTime": "16:00"}

    move = [Rev("2026-11-16", at(D(2026, 11, 14)), 3)]                                                                          # А-7: Tuesday becomes Wednesday from 16.11, written 14.11
    assert nov(composition(at(D(2026, 11, 11)), overrides=move, group=TT)) == [3, 5, 10, 12, 17, 19, 24, 26]                            # Alia (T 11.11): the move was not there - Tue + Thu = 8
    assert nov(composition(at(D(2026, 11, 20)), overrides=move, group=TT)) == [3, 5, 10, 12, 18, 19, 25, 26]                            # a student of 20.11: it was: Tue 3, 10 (before 16.11), Wed 18, 25


def test_the_numerator_is_the_real_lessons_of_the_composition_and_a_one_off_lesson_is_no_slot():
    one_off = {"id": "one", "occurrenceDate": "2026-11-21", "startTime": "10:00", "endTime": "11:00", "isOneOff": True}
    comp = composition(at(D(2026, 11, 11)), extra=(one_off,))
    assert nov(comp, "starts") == [3, 5, 10, 12, 17, 19, 21, 24, 26] and comp.holds("one") is True                            # the Wednesdays 18, 25 are not in his lessons; a one-off is left to the old rules
    assert comp.holds("s2") and comp.holds("unknown-id")


# ---------------------------------------------------------------------------------------------------------------- the core: the seam and the numbers
def core_input(stays, credits=(), today=D(2026, 11, 30), price=800_000, group=GROUP, stops=None):
    """The core fed with the composition of the world above (the numbers of the lessons are those of the schedule, nothing else)."""
    def lessons(a, b, regular, pattern):
        return days_of(group, a, b)

    f = facts(stops, group=group)
    inp = make(today=today, stays=stays, price_at=lambda day: bl.PriceInfo(price, "group", D(2026, 1, 1)), regimes=[bl.Regime(anchor=ps.FIXED_DAY, billing_day=1)], start=D(2026, 10, 1), credits=list(credits))
    return replace(inp, regular_only_from=D(2026, 11, 1), lesson_days=lambda a, b: [date.fromisoformat(i["occurrenceDate"]) for i in lessons(a, b, False, False)],
                   composition=lambda t, c: sc.composition_of(f, t, c, lessons, lambda item: occurrence_start(date.fromisoformat(item["occurrenceDate"]), item), occurrence_start))


def november(ledger):
    (seg,) = [s for s in ledger.segments if s.kind == "period" and s.period_start == D(2026, 11, 1)]
    return seg


def test_the_seam_a_lesson_outside_the_composition_is_free_and_waits_in_the_payroll():
    """А-1: Alia is written down 11.11 (T), pays 500 000; the Wednesday written 14.11 is not in her price: 5 of 8, and the Wednesday lesson is OUTSIDE (the seam ``bl.outside_composition``)."""
    stay = bl.Stay(D(2026, 11, 11), None, at(D(2026, 11, 11), "09:00"))
    ledger = bl.run_ledger(core_input([stay], [bl.Credit("p", bl.PAYMENT, D(2026, 11, 11), at(D(2026, 11, 11)), 500_000)]))
    seg = november(ledger)
    assert (seg.amount, seg.basis, seg.lessons_in_part, seg.lessons_in_period) == (500_000, "lessons", 5, 8) and (ledger.debt, ledger.advance) == (0, 0)
    assert bl.outside_composition(seg, WED) is True and bl.outside_composition(seg, TUE) is False and bl.outside_composition(None, WED) is False and bl.outside_composition(seg, None) is False
    assert ledger.lesson_cover(D(2026, 11, 18), WED).outside is True
    assert ledger.lesson_cover(D(2026, 11, 19), THU).outside is False and ledger.lesson_cover(D(2026, 11, 17), TUE).outside is False


def test_a_student_of_the_whole_month_pays_the_price_of_the_month_whatever_the_added_slot_and_leaves_by_the_original_eight():
    """А-2 / А-3: the full November 800 000 (the Wednesday is outside his price); he leaves 12.11 after the lesson: 3, 5, 10, 12 = 4 of 8 = 400 000 - before and after the Wednesday and a stop of Thursday."""
    stay = bl.Stay(D(2026, 11, 1), None, at(D(2026, 10, 28)))
    pay = bl.Credit("p", bl.PAYMENT, D(2026, 11, 3), at(D(2026, 11, 3)), 800_000)
    whole = november(bl.run_ledger(core_input([stay], [pay])))
    assert (whole.amount, whole.basis) == (800_000, "full")
    gone = bl.Stay(D(2026, 11, 1), D(2026, 11, 12), at(D(2026, 10, 28)), at(D(2026, 11, 12), "16:30"))
    for stops in (None, {THU: [(at(D(2026, 11, 14), "13:00"), "2026-11-20")]}):                                         # a Thursday stopped from 20.11, written AFTER the agreement
        ledger = bl.run_ledger(core_input([gone], [pay], stops=stops))
        seg = november(ledger)
        assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (400_000, 4, 8) and (ledger.debt, ledger.advance) == (0, 400_000)


def test_the_payroll_seam_waits_only_for_the_lessons_that_have_a_counted_student_outside_the_price():
    """А1.7: ``PayrollService._series_waiting`` - the held lessons whose teacher's money waits for a decision: a student was counted at it (present / late / absent without a confirmed excuse) and the lesson is OUTSIDE his price."""
    from src.auth.payroll_service import PayrollService

    L = SimpleNamespace
    members = {("g", "a"): (L(id="ma"), None), ("g", "b"): (L(id="mb"), None)}
    lessons = [
        L(attendance_id=1, day=D(2026, 11, 18), lesson_id=WED, records={"a": "present", "b": "present"}, roster={"a", "b"}),      # Alia: outside her price -> waits (Boris is not asked)
        L(attendance_id=2, day=D(2026, 11, 12), lesson_id=THU, records={"a": "present"}, roster={"a"}),                           # inside: the ordinary rule
        L(attendance_id=3, day=D(2026, 11, 25), lesson_id=WED, records={"b": "excused"}, roster={"b"}),                           # outside, but his excuse is confirmed: not counted
        L(attendance_id=4, day=D(2026, 11, 25), lesson_id=WED, records={}, roster={"a"}),                                         # no mark: not counted
    ]
    # LEDGER-FREEZE В3: the lesson waits only while the SERIES it belongs to waits (the decision of the payroll: ``wait``); «включить» / «не включать» end the wait (was: every lesson outside the price waited, no decision existed)
    cover = {("ma", D(2026, 11, 18), WED): L(outside=True, series=WED), ("ma", D(2026, 11, 12), THU): L(outside=False, series=None), ("mb", D(2026, 11, 25), WED): L(outside=True, series=WED), ("ma", D(2026, 11, 25), WED): L(outside=True, series=WED)}
    excuses = {(3, "b"): "confirmed"}
    assert PayrollService._series_waiting(lessons, "g", members, cover, excuses, {}) == {1}                        # no record = nobody has decided
    assert PayrollService._series_waiting(lessons, "g", members, cover, excuses, {("g", WED): "wait"}) == {1}
    assert PayrollService._series_waiting(lessons, "g", members, cover, excuses, {("g", WED): "include"}) == set()
    assert PayrollService._series_waiting(lessons, "g", members, cover, excuses, {("g", WED): "none"}) == set()


def test_the_windows_of_a_preview_read_the_lessons_of_a_period_from_its_composition():
    """А1.8: ``bl.period_lessons`` (the window of a change of the way, the window of an adding) gives the lessons of the period by the composition of ITS agreement - one formula, not a pattern of its own."""
    stay = bl.Stay(D(2026, 11, 11), None, at(D(2026, 11, 11), "09:00"))
    inp = core_input([stay], [bl.Credit("p", bl.PAYMENT, D(2026, 11, 11), at(D(2026, 11, 11)), 500_000)])
    seg = november(bl.run_ledger(inp))
    real, template = bl.period_lessons(inp, seg)
    assert [d.day for d in real] == [3, 5, 10, 12, 17, 19, 24, 26] and len(template) == 8                       # the lessons of the group that are in her composition (the Wednesdays are not)
    wide = core_input([bl.Stay(D(2026, 11, 20), None, at(D(2026, 11, 20), "09:00"))])
    assert len(bl.period_lessons(wide, november(bl.run_ledger(wide)))[1]) == 10                                  # a student of 20.11: the Wednesdays 18, 25 are in
    plain = make(today=D(2026, 11, 30), stays=[stay], price_at=lambda day: bl.PriceInfo(800_000, "group", D(2026, 1, 1)), regimes=[bl.Regime(anchor=ps.FIXED_DAY, billing_day=1)], lesson_days=lambda a, b: [D(2026, 11, 3)], start=D(2026, 10, 1))
    assert bl.period_lessons(plain, november(bl.run_ledger(plain))) == ((D(2026, 11, 3),), (D(2026, 11, 3),))   # an input with no composition: the lessons of the group as they are
