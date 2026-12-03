"""TEACHER-PAYROLL В: the pure functions of the profile (no database): the state of a month and its edges, the reasons of the difference of a lesson (``present + sum(+) - sum(-) = counted``), the words."""
import random
from decimal import Decimal
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from src.auth import payroll_engine as engine
from src.auth import my_payroll_profile as prof
from src.auth.cancellation_kind import KIND_WORDS, UNCONFIRMED
from src.auth.my_payroll import (BEFORE_ACCOUNTING, ENDED_UNSAVED, GOING, NOT_SAVED_TEXT, NOT_STARTED_TEXT, PRELIMINARY_TEXT, SAVED, has_sum, month_state, previous_month)
from src.auth.my_payroll_profile import MyPayrollProfile, RULE_TEXT, RULE_TEXT_PAID, lesson_facts, places_of_block, split_time
from src.auth.payroll_service import HeldLesson

D = date
START = D(2026, 11, 1)


def test_the_state_of_a_month_and_its_edges():
    """By hand.  The accounting starts 01.11.2026.  October: before the accounting.  A closed sheet: saved, whatever the day.  Today's month: going.  A finished month without a closed sheet: ended_unsaved."""
    cases = [
        (D(2026, 10, 1), D(2026, 11, 3), False, BEFORE_ACCOUNTING, False, NOT_STARTED_TEXT),
        (D(2026, 11, 1), D(2026, 11, 30), False, GOING, True, PRELIMINARY_TEXT),                  # 30.11 (the last day): going
        (D(2026, 11, 1), D(2026, 12, 1), False, ENDED_UNSAVED, True, NOT_SAVED_TEXT),             # 01.12: finished
        (D(2026, 11, 1), D(2026, 12, 1), True, SAVED, False, None),
        (D(2026, 12, 1), D(2026, 12, 31), False, GOING, True, PRELIMINARY_TEXT),                  # 31.12
        (D(2026, 12, 1), D(2027, 1, 1), False, ENDED_UNSAVED, True, NOT_SAVED_TEXT),              # 01.01: December finished
        (D(2028, 2, 1), D(2028, 2, 29), False, GOING, True, PRELIMINARY_TEXT),                    # the leap day
        (D(2028, 2, 1), D(2028, 3, 1), False, ENDED_UNSAVED, True, NOT_SAVED_TEXT),
    ]
    for first, today, closed, state, preliminary, text in cases:
        got = month_state(first, today, closed=closed, accounting_first=START)
        assert (got.state, got.preliminary, got.text) == (state, preliminary, text), (first, today, closed)


def test_the_previous_month_and_where_a_sum_is_shown():
    assert previous_month(D(2026, 12, 15)) == D(2026, 11, 1) and previous_month(D(2027, 1, 1)) == D(2026, 12, 1)
    assert previous_month(D(2028, 3, 1)) == D(2028, 2, 1) and previous_month(D(2028, 2, 29)) == D(2028, 1, 1)
    today = D(2027, 1, 15)
    going = month_state(D(2027, 1, 1), today, closed=False, accounting_first=START)
    previous = month_state(D(2026, 12, 1), today, closed=False, accounting_first=START)
    older = month_state(D(2026, 11, 1), today, closed=False, accounting_first=START)
    saved = month_state(D(2026, 11, 1), today, closed=True, accounting_first=START)
    assert has_sum(going, D(2027, 1, 1), today) and has_sum(previous, D(2026, 12, 1), today)
    assert not has_sum(older, D(2026, 11, 1), today) and not has_sum(saved, D(2026, 11, 1), today)        # a saved month has its own numbers, not a live sum


def test_the_words_of_the_rule():
    assert RULE_TEXT == "В расчёт идут все ученики группы на дату урока, кроме пропусков по уважительной причине, подтверждённых центром."
    assert RULE_TEXT_PAID == "В расчёт идут все ученики группы на дату урока, кроме пропусков по уважительной причине, подтверждённых центром, и кроме уроков, которые ученик ещё не оплатил."
    assert split_time("10:00–11:30") == ("10:00", "11:30") and split_time(None) == (None, None) and split_time("10:00") == (None, None)


def mark(state, day=D(2026, 11, 2), lesson_id="l1", priced=True):
    return engine.Mark(day, lesson_id, state, 12, 450_000, priced, "group", None)


def held(records, roster=None):
    return HeldLesson(None, "Г", D(2026, 11, 2), "l1", "group", records, roster, "10:00–11:00", None)


def places(spec):
    """``{student: (the mark, in the sum)}`` from ``{student: state}``: counted and a pending excuse are in the sum."""
    return {sid: (mark(state), state in (engine.COUNTED, engine.EXCUSED_PENDING)) for sid, state in spec.items()}


def test_the_reasons_of_the_difference_of_one_lesson_by_hand():
    """Nine students: a, b, c, d present and in the calculation (4); e absent without a reason (counted, +1); f excused, the centre has not decided (counted, +1); g excused, confirmed (out of both);
    h present but not paid (out, -1); i present but on a pause (out, -1).  present = 4 + 1 + 1 = 6 (a b c d h i); counted = 4 + 1 + 1 = 6 (a b c d e f).  6 + 2 - 2 = 6."""
    records = {"a": "present", "b": "present", "c": "late", "d": "present", "e": "absent", "f": "excused", "g": "excused", "h": "present", "i": "present"}
    spec = {"a": engine.COUNTED, "b": engine.COUNTED, "c": engine.COUNTED, "d": engine.COUNTED, "e": engine.COUNTED, "f": engine.EXCUSED_PENDING, "g": engine.EXCUSED_CONFIRMED,
            "h": engine.UNPAID, "i": engine.NOT_IN_GROUP}
    present, roster, extra = lesson_facts(held(records, set(records)), places(spec), counted=6)
    assert (present, roster) == (6, 9)
    assert extra == [{"kind": "unexcused", "count": 1}, {"kind": "excuse_pending", "count": 1}, {"kind": "unpaid", "count": 1}, {"kind": "not_in_calc", "count": 1}]


def test_the_invariant_present_plus_up_minus_down_is_counted_on_random_lessons():
    """200 random lessons (seed 11): every student has a mark of the journal and a state of the calculation that the engine can give for that mark; the reasons always add up to the number counted."""
    rng = random.Random(11)
    for _ in range(200):
        n = rng.randint(1, 12)
        records, spec = {}, {}
        for i in range(n):
            sid = f"s{i}"
            records[sid] = rng.choice(["present", "present", "late", "absent", "excused"])
            options = [engine.COUNTED, engine.UNPAID, engine.NOT_IN_GROUP] if records[sid] != "excused" else [engine.EXCUSED_PENDING, engine.EXCUSED_CONFIRMED, engine.COUNTED, engine.UNPAID, engine.NOT_IN_GROUP]
            spec[sid] = rng.choice(options)
        counted = sum(1 for s in spec.values() if s in (engine.COUNTED, engine.EXCUSED_PENDING))
        present, roster, extra = lesson_facts(held(records, set(records)), places(spec), counted=counted)
        plus = sum(e["count"] for e in extra if e["kind"] in ("unexcused", "excuse_pending"))
        minus = sum(e["count"] for e in extra if e["kind"] in ("unpaid", "not_in_calc"))
        assert present + plus - minus == counted and roster == n and all(e["count"] > 0 for e in extra), (records, spec)


def test_a_lesson_whose_numbers_do_not_add_up_has_no_reasons_not_false_ones():
    """The safety net (a closed month: the lines are frozen, the journal live).  If the places of the lines and the number counted do not agree (here 3 places but 5 counted - a frozen sheet read against moved
    data), the lesson gets NO line of reasons, never a false one: present 3 + 0 - 0 != 5.  And when they agree, a student added to the roster afterwards is «вне расчёта»: 4 + 0 - 1 = 3."""
    records = {"a": "present", "b": "present", "c": "present", "z": "present"}
    spec = {"a": engine.COUNTED, "b": engine.COUNTED, "c": engine.COUNTED}
    assert lesson_facts(held(records, set(records)), places(spec), counted=5) == (4, 4, [])
    assert lesson_facts(held(records, set(records)), places(spec), counted=3) == (4, 4, [{"kind": "not_in_calc", "count": 1}])


def test_a_legacy_lesson_without_a_roster_snapshot_takes_the_marked_students():
    present, roster, extra = lesson_facts(held({"a": "present", "b": "absent"}, None), places({"a": engine.COUNTED, "b": engine.COUNTED}), counted=2)
    assert (present, roster, extra) == (1, 2, [{"kind": "unexcused", "count": 1}])


def test_places_of_a_block_keep_the_ticks_of_the_owner():
    """An unpaid lesson is in the sum only when the owner ticked the line (``include_unpaid``)."""
    line = {"student_id": "s1", "include_unpaid": True, "marks": [mark(engine.UNPAID).as_dict(), mark(engine.COUNTED, lesson_id="l2").as_dict()]}
    other = {"student_id": "s2", "include_unpaid": False, "marks": [mark(engine.UNPAID).as_dict()]}
    got = places_of_block([line, other])
    assert got[("2026-11-02", "l1")]["s1"][1] is True and got[("2026-11-02", "l1")]["s2"][1] is False and got[("2026-11-02", "l2")]["s1"][1] is True


def test_the_note_says_what_can_still_change_with_numbers_and_the_right_words():
    """By hand: 1 / 2 / 5 -> урок / урока / уроков; «1 урок не закрыт», «2 урока не закрыты», «5 уроков не закрыты»; «1 отменённый урок ждёт», «2 отменённых урока ждут», «5 отменённых уроков ждут»; «1 пропуск
    ждёт», «2 пропуска ждут»; «3 урока ждут оплаты учеников»; the basis «по оплаченным» ends with «зависит от оплат учеников»; a finished month starts with the words of its state."""
    def item(code):
        return {"reason_code": code}

    going = month_state(D(2026, 11, 1), D(2026, 11, 26), closed=False, accounting_first=START)
    ended = month_state(D(2026, 11, 1), D(2026, 12, 2), closed=False, accounting_first=START)
    ended_sheet = month_state(D(2026, 11, 1), D(2026, 12, 2), closed=False, accounting_first=START, has_sheet=True)
    groups = [{"lessons": [{"extra": [{"kind": "excuse_pending", "count": 2}, {"kind": "unexcused", "count": 7}]}]}]
    items = [item("unmarked")] + [item("in_progress")] * 2 + [item("cancel_pending")] * 5 + [item("pay_undecided")] + [item("unpaid_all")] * 3
    assert MyPayrollProfile._note(items, groups, going, "held") == (
        "Сумма может измениться: 1 урок без отметки, 2 урока не закрыты, 5 отменённых уроков ждут подтверждения центра, 2 пропуска ждут решения, 1 урок ждёт решения об оплате, 3 урока ждут оплаты учеников.")
    assert MyPayrollProfile._note([item("unmarked")] * 5 + [item("in_progress")] * 5 + [item("cancel_pending")], [{"lessons": []}], going, "held") == (
        "Сумма может измениться: 5 уроков без отметки, 5 уроков не закрыты, 1 отменённый урок ждёт подтверждения центра.")
    assert MyPayrollProfile._note([item("in_progress")], [{"lessons": []}], going, "held") == "Сумма может измениться: 1 урок не закрыт."
    assert MyPayrollProfile._note([item("unpaid_all")], [{"lessons": []}], going, "paid") == "Сумма может измениться: 1 урок ждёт оплаты учеников."          # C-2: the tail would repeat the words
    assert MyPayrollProfile._note([item("unmarked"), item("unpaid_all")], [{"lessons": []}], going, "paid") == "Сумма может измениться: 1 урок без отметки, 1 урок ждёт оплаты учеников."
    assert MyPayrollProfile._note([], [{"lessons": []}], going, "paid") == "Сумма может измениться: зависит от оплат учеников."
    assert MyPayrollProfile._note([item("moved"), item("replaced")], [{"lessons": []}], going, "held") is None                  # a moved or replaced lesson changes nothing of the sum
    assert MyPayrollProfile._note([item("cancel_pending")], [{"lessons": []}], ended, "held") == "Зарплата за месяц ещё не сохранена. Сумма может измениться: 1 отменённый урок ждёт подтверждения центра."
    assert MyPayrollProfile._note([item("unmarked")], [{"lessons": []}], ended_sheet, "held") == "Зарплата за месяц ещё не сохранена окончательно. Сумма может измениться: 1 урок без отметки."
    assert MyPayrollProfile._note([], [{"lessons": []}], ended, "held") is None


def test_the_state_of_a_month_with_a_sheet_or_a_payout_before_the_accounting_and_the_words_of_an_advance():
    """FIX1 п.4 / п.5.  The accounting starts 01.11.2026; October: nothing - «before_accounting»; a sheet or a payout of the month - the state of the sheet (a closed one is ``saved``, an open one
    ``ended_unsaved``).  A finished unsaved month with a sheet says «не сохранена окончательно», without a sheet «не сохранена»."""
    october, today = D(2026, 10, 1), D(2026, 11, 3)
    assert month_state(october, today, closed=False, accounting_first=START).state == BEFORE_ACCOUNTING
    for kwargs in ({"has_sheet": True}, {"has_payouts": True}, {"has_sheet": True, "has_payouts": True}):
        assert month_state(october, today, closed=False, accounting_first=START, **kwargs).state == ENDED_UNSAVED, kwargs
        assert month_state(october, today, closed=True, accounting_first=START, **kwargs).state == SAVED, kwargs
    assert month_state(october, today, closed=False, accounting_first=START, has_sheet=True).text == "Зарплата за месяц ещё не сохранена окончательно"
    assert month_state(october, today, closed=False, accounting_first=START, has_payouts=True).text == NOT_SAVED_TEXT


def test_the_lessons_of_the_sum_are_counted_from_the_marks_without_a_warning_and_the_numbers_come_in_one_pass(caplog):
    """FIX1 п.1 / п.7.  A line of three marks: counted 02.11, unpaid 04.11, pending excuse 06.11 (the group G).  ``lesson_places`` = 02 and 06 (the unpaid one is out), ``unpaid_lesson_places`` = 04; with the
    owner's tick ``include_unpaid`` 04 is in the sum and not «only unpaid».  ``lesson_numbers`` gives the sum and the number of marks of every lesson in one pass and writes the warning of a frozen line
    ONCE (a line whose lessons do not add up to its amount); ``lesson_places`` writes none."""
    import logging

    def line(include_unpaid=False, amount=None):
        marks = [(engine.COUNTED, D(2026, 11, 2)), (engine.UNPAID, D(2026, 11, 4)), (engine.EXCUSED_PENDING, D(2026, 11, 6))]
        got = engine.compute_line({"line_key": "k", "group_id": "G", "lesson_type": "group"}, [engine.Mark(day, "L" + str(day.day), state, 12, 450_000, True, "group", None) for state, day in marks],
                                  source_fee=450_000, fee_override=None, include_unpaid=include_unpaid, percent=Decimal("50"))
        if amount is not None:
            got = {**got, "amount": amount}
        return got

    plain = line()
    assert engine.lesson_places([plain]) == {("G", "2026-11-02", "L2"), ("G", "2026-11-06", "L6")}
    assert engine.unpaid_lesson_places([plain]) == {("G", "2026-11-04", "L4")}
    ticked = line(include_unpaid=True)
    assert engine.lesson_places([ticked]) == {("G", "2026-11-02", "L2"), ("G", "2026-11-04", "L4"), ("G", "2026-11-06", "L6")} and engine.unpaid_lesson_places([ticked]) == set()
    numbers = engine.lesson_numbers([plain])
    assert {key[2:]: n for key, (_amount, n) in numbers.items()} == {("2026-11-02", "L2"): 1, ("2026-11-06", "L6"): 1}
    assert sum(amount for amount, _n in numbers.values()) == plain["amount"] == 37_500                                   # 2 places x 450 000 x 50 % / 12 = 2 x 18 750
    bent = line(amount=40_000)
    with caplog.at_level(logging.WARNING, logger=engine.logger.name):
        assert engine.lesson_places([bent]) and not caplog.records
        assert all(amount is None for amount, _n in engine.lesson_numbers([bent]).values())
    assert len(caplog.records) == 1


def _row(status, **kw):
    return SimpleNamespace(status=status, day_off_id=kw.get("day_off_id"), cancellation_kind=kw.get("kind"), marked_by=kw.get("marked_by"), cancellation_reason=kw.get("reason"))


def test_the_words_of_a_cancelled_lesson_and_of_a_lesson_that_waits_for_a_mark():
    me, key = uuid4(), ("g", "2026-12-04", "fri")
    cancelled = MyPayrollProfile._cancelled
    assert cancelled(_row("cancelled", kind="centre"), key, me, {}, set()) == (prof.CANCELLED_CENTRE, f"Отменён: {KIND_WORDS['centre']}", None)
    assert cancelled(_row("cancelled", kind="holiday"), key, me, {}, set()) == (prof.CANCELLED_HOLIDAY, f"Отменён: {KIND_WORDS['holiday']}", None)
    assert cancelled(_row("cancelled"), key, me, {}, set()) == (prof.CANCELLED_CENTRE, "Отменён", None)
    assert cancelled(_row("cancelled"), key, me, {key: "2026-12-09"}, set()) == (prof.MOVED, "Перенесён на 09.12", None)
    code, text, nxt = cancelled(_row("cancelled", kind=UNCONFIRMED, marked_by=me, reason="болею"), key, me, {}, set())
    assert (code, text, nxt) == (prof.CANCEL_PENDING, "Отменён: болею", prof.NEXT_PENDING)
    assert cancelled(_row("cancelled", marked_by=uuid4(), reason="чужое"), key, me, {}, {key})[1] == "Отменён"          # the reason is told only when the TEACHER wrote it
    assert (prof.UNMARKED, prof.TEXT_UNMARKED, prof.IN_PROGRESS, prof.TEXT_IN_PROGRESS) == ("unmarked", "Без отметки", "in_progress", "Урок начат и не закрыт")

