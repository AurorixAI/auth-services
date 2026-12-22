"""TEACHER-PAYROLL В: «Моя зарплата» - the PROFILE of a month of a teacher: the sum, the groups, every lesson with its sum and the number of students in the calculation, the lessons that did not get into the
pay (with the reason), the payouts.  ``GET /auth/org/me/payroll/profile?month=YYYY-MM``.

The numbers are the owner's (LESSONS 104): the lines are the fresh calculation of the owner's «Рассчитать» (``PayrollService.fresh_month``, ONE ``_collect``) or the frozen lines of a saved sheet; the sum of
a lesson is ``payroll_engine.lesson_numbers`` (the lessons of a block add up to the block, all to the total).  The state of the month, the sum and the lessons of the list are ``my_payroll``'s - the same
functions, nothing is computed twice.

The answer is built by hand from a WHITE LIST of fields (LESSONS 95) and checked once more by the models below: no names or ids of students, no prices, no debts, no percents or sums of other teachers,
no administrator's words.  Knowingly allowed (decision 01.12): the unit of the calculation (``unit``), the number of students who did not pay (``unpaid`` in ``extra``, no names), the name of the group as it is,
the surname and initial of the teacher who replaced / was replaced.

«Не вошли в зарплату» is glued from FIVE sources, each an existing function (no second copy of a rule): the held lessons of the seed (``unpaid_all`` / ``no_students`` / ``pay_undecided`` / ``no_pay``), the cancelled rows
(``KIND_WORDS``, ``unconfirmed_cancellations``), the open lessons (``get_open_attendance_actions`` of the groups of the teacher: without a mark / started and not closed), the requests with ``moved_to_*`` (a moved lesson), the teacher
resolver (``annotated_occurrences``: the lessons of mine somebody else led).  Every lesson that is mine by the schedule or held by me and is over stands in exactly ONE place (a test of completeness)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from pydantic import BaseModel, model_serializer
from sqlalchemy import or_
from sqlalchemy.orm import Session

from src.models.auth import Group, GroupAttendance, LessonSubstitutionRequest

from . import billing_ledger as bl
from . import business_clock as bc
from . import payments_texts as tx
from . import lesson_remarks
from . import payroll_engine as engine
from . import lesson_state
from .cancellation_kind import CANCELLED_BY_DAY_OFF_TEXT, KIND_WORDS, UNCONFIRMED
from .centre_policy import BASIS_PAID
from .closed_period import month_last, month_title, unconfirmed_cancellations
from .lesson_teachers import LessonTeachers
from .lesson_types import load_book as load_type_book
from .my_payroll import ENDED_UNSAVED, NO_RATE_TEXT, PRELIMINARY_LINE, PRELIMINARY_TEXT, SAVED, MonthState, MyPayroll, previous_month
from .ops_rules import hhmm_to_minutes, is_too_old_for_teacher
from .payroll_service import HeldLesson, PayrollBasisRequired, TeacherSeed

logger = logging.getLogger(__name__)

RULE_TEXT = "В расчёт идут все ученики группы на дату урока, кроме пропусков по уважительной причине, подтверждённых центром."
RULE_TEXT_PAID = "В расчёт идут все ученики группы на дату урока, кроме пропусков по уважительной причине, подтверждённых центром, и кроме уроков, которые ученик ещё не оплатил."          # a whole sentence: its Uzbek is one entry (UZ-С2), not a cut of the other
UNIT_LABEL_STUDENT, UNIT_LABEL_LESSON = "За ученика на уроке", "За урок"
UNIT_HINTS = {"group": "Цена группы за месяц ÷ {divisor} × ваш процент", "student": "Цена ученика за месяц ÷ {divisor} × ваш процент"}      # ALGO-64 С7, review П7: the «?» of the unit - the rule of the month as a formula (no price, no name of a student); the divisor is the real one
UNIT_HINT_GROUP_MIXED = "число уроков в периоде оплаты"
UNIT_HINTS_PACKAGE = {"group": "Цена пакета ÷ {divisor} × ваш процент", "student": "Цена пакета ученика ÷ {divisor} × ваш процент"}      # T5 (09.12): the «?» of the unit of a centre that counts by PACKAGES (N = the size of the package)
UNIT_HINT_PACKAGE_MIXED = "число уроков в пакете"
NOTE_HEAD = "Сумма может измениться: "
NOTE_PAID_TAIL = "зависит от оплат учеников"                     # the basis «по оплаченным»: the sum moves with the payments of the students
NOT_COUNTED_MONTHS_BACK = 1                      # the block «Не вошли» is built for the current and the previous month (С4)

# reason codes of «Не вошли» (С4)
UNMARKED, IN_PROGRESS, CANCEL_PENDING, CANCELLED_CENTRE, CANCELLED_HOLIDAY, DAY_OFF = "unmarked", "in_progress", "cancel_pending", "cancelled_centre", "cancelled_holiday", "day_off"
MOVED, REPLACED, PAY_UNDECIDED, NO_PAY, NO_STUDENTS, UNPAID_ALL = "moved", "replaced", "pay_undecided", "no_pay", "no_students", "unpaid_all"
NO_RATE_REASON = "no_rate"          # only for the list of the lessons of a month that has no calculation (a rate is missing): ``month_lessons``; the profile itself builds no blocks then


def unit_hint_text(price_base: str, package: bool, divisors: List[int]) -> Optional[str]:
    """The text of the «?» of the unit from plain values (a twin of ``phrases_work`` writes its Uzbek): ``divisors`` = the sorted sizes of the periods of pay of the block."""
    template = (UNIT_HINTS_PACKAGE if package else UNIT_HINTS).get(price_base)          # T5: a centre that counts by packages - «Цена пакета ÷ N уроков × ваш процент»
    if template is None:
        return None
    if len(divisors) == 1:
        n = divisors[0]
        return template.format(divisor=f"{n}{tx.NBSP}{tx.plural(n, 'урок', 'урока', 'уроков')}")
    return template.format(divisor=UNIT_HINT_PACKAGE_MIXED if package else UNIT_HINT_GROUP_MIXED)


def waiting_item_text(day: date, group_name: str, students: int) -> str:
    return f"{tx.WEEKDAYS[day.weekday()]} {tx.ddmm(day)} · {group_name} · {students}{tx.NBSP}{tx.plural(students, 'ученик', 'ученика', 'учеников')}"


def waiting_head_text(count: int) -> str:
    return f"Ждут решения владельца · {count}"


def moved_text(day: date) -> str:
    return f"Перенесён на {day.strftime('%d.%m')}"


def day_off_text() -> str:
    return CANCELLED_BY_DAY_OFF_TEXT.split(":")[0]            # the tail of the sentence («отмените сам выходной») is the owner's way out, not the teacher's


def cancel_pending_text(own: str) -> str:
    return f"{TEXT_CANCELLED}: {own}" if own else TEXT_CANCELLED


def cancel_kind_text(kind: str) -> str:
    return f"{TEXT_CANCELLED}: {KIND_WORDS[kind]}"


def note_text(state_text: Optional[str], unmarked: int, open_: int, cancels: int, excuses: int, undecided: int, unpaid: int, paid_tail: bool) -> Optional[str]:
    """The ready sentence of what can still change the sum (``state_text`` = the words of an unsaved finished month, or empty)."""
    parts = []
    if unmarked:
        parts.append(f"{unmarked} {tx.plural(unmarked, 'урок', 'урока', 'уроков')} без отметки")
    if open_:
        parts.append(f"{open_} {tx.plural(open_, 'урок не закрыт', 'урока не закрыты', 'уроков не закрыты')}")
    if cancels:
        parts.append(f"{cancels} {tx.plural(cancels, 'отменённый урок ждёт', 'отменённых урока ждут', 'отменённых уроков ждут')} подтверждения центра")
    if excuses:
        parts.append(f"{excuses} {tx.plural(excuses, 'пропуск ждёт', 'пропуска ждут', 'пропусков ждут')} решения")
    if undecided:
        parts.append(f"{undecided} {tx.plural(undecided, 'урок ждёт', 'урока ждут', 'уроков ждут')} решения об оплате")
    if unpaid:
        parts.append(f"{unpaid} {tx.plural(unpaid, 'урок ждёт', 'урока ждут', 'уроков ждут')} оплаты учеников")
    if paid_tail and not unpaid:                           # with «ждут оплаты учеников» in the list the tail would repeat the same words
        parts.append(NOTE_PAID_TAIL)
    if not parts:
        return None
    return (f"{state_text}. " if state_text else "") + NOTE_HEAD + ", ".join(parts) + "."
TEXT_UNMARKED, TEXT_IN_PROGRESS = "Без отметки", "Урок начат и не закрыт"
NEXT_ADMIN_MARKS, NEXT_CLOSE_IN_JOURNAL = "отметку ставит администратор", "закройте урок в журнале"
NEXT_PENDING, NEXT_REPLACED = "ждёт подтверждения центра", "урок в его зарплате"
TEXT_CANCELLED, TEXT_PAY_UNDECIDED, TEXT_NO_PAY, TEXT_NO_STUDENTS = "Отменён", "Оплата урока ждёт решения центра", "Без оплаты — решение центра", "Учеников в расчёте нет"
TEXT_UNPAID_ALL, NEXT_AFTER_PAYMENT = "Урок ещё не оплачен учениками", "войдёт в зарплату после оплаты"
HELD_MARKS = ("present", "late")                # the marks of a student who WAS at the lesson


# ------------------------------------------------------------------------------------------------------ the answer (white list)
class UnitOut(BaseModel):
    label: str
    min: int
    max: int
    hint: Optional[str] = None       # ALGO-64 С7: the text of the «?» of the unit in a month paid from the price of the GROUP (the server's words); absent from the answer when there is none (the old ``rule_text`` stays)

    @model_serializer(mode="wrap")
    def _no_empty_hint(self, handler):
        out = handler(self)
        if out.get("hint") is None:
            out.pop("hint", None)
        return out


class ExtraOut(BaseModel):
    kind: str                        # unexcused | excuse_pending | unpaid | not_in_calc
    count: int


class LessonOut(BaseModel):
    date: str
    start: Optional[str] = None
    end: Optional[str] = None
    lesson_id: str
    one_off: bool
    present: int
    roster: int
    counted: int
    extra: List[ExtraOut]
    amount: Optional[int] = None
    can_remark: bool
    remark_blocked_text: Optional[str] = None


class GroupOut(BaseModel):
    group_id: str
    name: str
    kind: str
    kind_label: str
    substitution: bool
    lessons_count: int
    attended: int
    roster: int
    total: int
    unit: Optional[UnitOut] = None
    lessons: List[LessonOut]


class NotCountedOut(BaseModel):
    date: str
    start: Optional[str] = None
    end: Optional[str] = None
    lesson_id: str
    group_id: str
    group_name: str
    kind: str
    kind_label: str
    reason_code: str
    reason_text: str
    next_text: Optional[str] = None
    can_mark: bool
    can_remark: bool
    remark_blocked_text: Optional[str] = None


class ProfilePayoutOut(BaseModel):
    date: str
    amount: int
    method: str


class WaitingItemOut(BaseModel):
    date: str
    group: str
    students: int
    text: str                         # «ср 18.11 · 5А · 2 ученика»


class WaitingOwnerOut(BaseModel):
    lessons: int                      # the unit is the LESSON (as ``count`` of the refusal of the sheet)
    pairs: int
    items: List[WaitingItemOut]
    text: str                         # «Ждут решения владельца · 1»


class ProfileOut(BaseModel):
    month: str
    title: str
    state: str
    preliminary: bool
    text: Optional[str] = None
    summary_line: Optional[str] = None          # UZ-С4: the line under the numbers of a month that is not saved (``text`` without the lead «Предварительно:»)
    pay_basis: str
    rule_text: str
    total: Optional[int] = None
    no_total_reason: Optional[str] = None
    lessons_held: int
    lessons_in_pay: Optional[int] = None
    not_counted_count: int
    paid: Optional[int] = None
    balance: Optional[int] = None
    advance_taken: Optional[int] = None
    note: Optional[str] = None
    groups: List[GroupOut]
    not_counted: Optional[List[NotCountedOut]] = None
    payouts: List[ProfilePayoutOut]
    waitingOwner: Optional["WaitingOwnerOut"] = None          # Д6: the lessons of a NEW series whose pay waits for the owner («Ждут решения владельца · 1»)
    remarks: List[lesson_remarks.LessonRemarkTeacherOut]          # TEACHER-PAYROLL step 2: the own remarks of the month (always, with or without a sum)
    remarks_left_today: int


# ------------------------------------------------------------------------------------------------------ the numbers of one lesson
Places = Dict[Tuple[str, str], Dict[str, Tuple[engine.Mark, bool]]]


def places_of_block(block_lines: List[Dict[str, Any]]) -> Places:
    """``{(date, lesson_id): {student id: (the mark, is it in the sum)}}`` of the lines of ONE block - the lesson-places of the calculation (ids stay inside: they never leave this module)."""
    out: Places = {}
    for line in block_lines:
        marks = engine.marks_of(line)
        in_sum = {(m.day.isoformat(), m.lesson_id) for m in engine.split_marks(marks, bool(line.get("include_unpaid")))[2]}
        for mark in marks:
            key = (mark.day.isoformat(), mark.lesson_id)
            out.setdefault(key, {})[str(line["student_id"])] = (mark, key in in_sum)
    return out


def lesson_facts(held: HeldLesson, places: Dict[str, Tuple[engine.Mark, bool]], counted: int) -> Tuple[int, int, List[Dict[str, Any]]]:
    """``(present, roster, extra)`` of a held lesson.  ``present`` / ``roster`` are from the journal row ``_collect`` read (the students of the snapshot who were there / the snapshot); ``extra`` says
    WHY the number in the calculation differs from ``present`` (С5): ``present + sum(+) - sum(-) = counted``.  ``extra`` is empty when the live facts and the lines do not agree (a closed month whose
    students moved afterwards): a lesson without a line of reasons, not with a false one."""
    roster_ids = held.roster if held.roster is not None else set(held.records)
    present_ids = {sid for sid in roster_ids if held.records.get(sid) in HELD_MARKS}
    unexcused = pending = unpaid = in_sum_present = 0
    for sid, (mark, in_sum) in places.items():
        if in_sum:
            if sid in present_ids:
                in_sum_present += 1
            elif mark.state == engine.EXCUSED_PENDING:
                pending += 1
            else:
                unexcused += 1
        elif sid in present_ids and mark.state == engine.UNPAID:
            unpaid += 1
    not_in_calc = len(present_ids) - in_sum_present - unpaid
    extra = [{"kind": kind, "count": n} for kind, n in (("unexcused", unexcused), ("excuse_pending", pending), ("unpaid", unpaid), ("not_in_calc", not_in_calc)) if n > 0]
    if len(present_ids) + unexcused + pending - unpaid - not_in_calc != counted:
        extra = []
    return len(present_ids), len(roster_ids), extra


def split_time(text: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    if not text or "–" not in text:
        return None, None
    start, end = text.split("–", 1)
    return start.strip() or None, end.strip() or None


def _key(group_id: Any, day: Any, lesson_id: Any) -> Tuple[str, str, str]:
    return str(group_id), day.isoformat() if isinstance(day, date) else str(day), str(lesson_id)


class Universe:
    """The lessons of the month that are MINE by the schedule (the teacher resolver of the day: led by me, or mine and led by a substitute): ``{(group, date, lesson id): occurrence}``."""

    def __init__(self, groups: Dict[str, Group], occurrences: Dict[Tuple[str, str, str], Dict[str, Any]], rows: Dict[Tuple[str, str, str], Any]) -> None:
        self.groups = groups
        self.occurrences = occurrences
        self.rows = rows                          # the journal rows of the month in these groups and the rows of the teacher himself (columns only)


@dataclass(frozen=True)
class MonthLesson:
    """A lesson of the month of a teacher and the place it stands in NOW: in the pay (``in_pay``, the sum of the lesson) or in «Не вошли» (``reason_code`` / ``reason_text``)."""

    group_id: str
    date: str
    lesson_id: str
    group_name: str
    start: Optional[str]
    end: Optional[str]
    in_pay: bool
    amount: Optional[int] = None
    reason_code: Optional[str] = None
    reason_text: Optional[str] = None


@dataclass
class MonthLessons:
    """``lessons``: every lesson of the month that stands in exactly ONE place, by ``(group id, date, lesson id)`` - the one rule the profile, the remark of a teacher and the owner's «сейчас в зарплате» share.
    ``available`` is False when nothing can be said about the lessons of the month: the centre has not chosen the basis (``basis_required`` is True too - the owner is told so) or an old finished
    month nobody saved."""

    lessons: Dict[Tuple[str, str, str], MonthLesson] = field(default_factory=dict)
    available: bool = True
    basis_required: bool = False


@dataclass
class Facts:
    """What the profile and the list of the lessons are both built from (ONE pass): the blocks of the groups, the lessons in the pay (with their facts), «Не вошли» (None: the month is older than the previous)."""

    groups: List[Dict[str, Any]]
    in_pay: Dict[Tuple[str, str, str], Dict[str, Any]]
    items: Optional[List[Dict[str, Any]]]
    waiting: Optional[Dict[str, Any]] = None      # Д6: ``waitingOwner`` - the lessons of a NEW series whose pay waits for the owner (None: nothing waits)


# ------------------------------------------------------------------------------------------------------ the profile
class MyPayrollProfile:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.my = MyPayroll(db)

    def build(self, org_id: str, teacher_id: UUID, month: str) -> Dict[str, Any]:
        out, ctx = self._build(org_id, teacher_id, month)
        lesson_remarks.decorate_profile(self.db, out, org_id=org_id, author_id=teacher_id, first=ctx.first, today=ctx.today)           # step 2: his own remarks and the right to write one - with a sum or without
        return out

    def month_lessons(self, org_id: str, teacher_id: UUID, month: str, now: Optional[datetime] = None) -> MonthLessons:
        """THE lessons of the month of a teacher with the place each stands in: the groups of the profile (in the pay) and its «Не вошли» (the reason).  The same pass as the profile - no second rule.  It needs no
        rate (a lesson of a month without a rate stands in «Не вошли» with the reason ``no_rate``) and no sum; a centre that has not chosen what it pays for, and a finished month older than the previous that nobody
        saved, have no list (``available`` False)."""
        now = now or bc.business_now()
        try:
            ctx = self.my.context(org_id, teacher_id, month, now)
        except PayrollBasisRequired:
            return MonthLessons(available=False, basis_required=True)
        _base, calc = self.my.build(ctx)
        if calc.lines is None and calc.seed is None:
            return MonthLessons(available=False)
        facts = self._facts(ctx, calc, now, no_rate=calc.lines is None)
        lessons: Dict[Tuple[str, str, str], MonthLesson] = {}
        for key, f in facts.in_pay.items():
            lessons[key] = MonthLesson(key[0], key[1], key[2], f["group_name"], f["start"], f["end"], True, amount=f["amount"])
        for item in facts.items or []:
            key = (item["group_id"], item["date"], item["lesson_id"])
            lessons[key] = MonthLesson(key[0], key[1], key[2], item["group_name"], item["start"], item["end"], False, reason_code=item["reason_code"], reason_text=item["reason_text"])
        return MonthLessons(lessons)

    def _facts(self, ctx: Any, calc: Any, now: datetime, *, no_rate: bool = False) -> Facts:
        """The blocks of the groups and «Не вошли» of the month of the teacher: ONE collecting (the seed of the calculation, or - for a saved sheet - a collecting of its own)."""
        org_id, teacher_id, first = ctx.org_id, ctx.teacher_id, ctx.first
        lines = calc.lines if calc.lines is not None else []
        seed = calc.seed
        if seed is None:                                                 # a saved sheet: the facts of its lessons are read live, in one collecting
            seed = self.my.seed_of(org_id, first, teacher_id)
        teacher = seed.teachers.get(teacher_id) or TeacherSeed(teacher_id)
        universe = self._universe(org_id, teacher_id, first, teacher)
        price_base = (ctx.sheet.price_base if ctx.sheet is not None else seed.price_base) or "student"        # ALGO-64: a saved sheet by its own base, the others by the rule of the month
        groups, in_pay = self._groups(lines, teacher, universe, seed.divisor, price_base, self._regimes(ctx.org_id))
        items = self._not_counted(ctx, teacher, universe, in_pay, lines, now, no_rate) if first >= previous_month(ctx.today) else None
        return Facts(groups, in_pay, items, self._waiting_owner(teacher))

    @staticmethod
    def _waiting_owner(teacher: TeacherSeed) -> Optional[Dict[str, Any]]:
        """Д6: the lessons of a NEW series whose pay waits for the decision of the owner, built from the MARKS of the students (the pair «student - lesson» in the state «ждёт» by its series), not from the list of the lessons that are
        out of the sum: a lesson that waits for only some of its students is IN the sum and would not be seen otherwise.  The unit is the LESSON (as in the refusal of the sheet): ``text`` «Ждут решения владельца · 1», a row per lesson
        «ср 18.11 · 5А · 2 ученика».  ``None`` when nothing waits."""
        if not teacher.series_pairs:
            return None
        names = {h.group_id: h.group_name for h in teacher.held}
        items = [{"date": day.isoformat(), "group": names.get(gid) or "", "students": n, "text": waiting_item_text(day, names.get(gid) or "", n)}
                 for (gid, day, _lesson), n in sorted(teacher.series_pairs.items(), key=lambda kv: (kv[0][1], str(kv[0][0]), kv[0][2]))]
        return {"lessons": len(items), "pairs": sum(i["students"] for i in items), "items": items, "text": waiting_head_text(len(items))}

    def _build(self, org_id: str, teacher_id: UUID, month: str) -> Tuple[Dict[str, Any], Any]:
        now = bc.business_now()                                          # ONE moment for the whole request (month-edge Р7)
        ctx = self.my.context(org_id, teacher_id, month, now)
        base, calc = self.my.build(ctx)
        ms, first = calc.state, ctx.first
        out: Dict[str, Any] = {
            "month": base["month"], "title": month_title(first).capitalize(), "state": ms.state, "preliminary": ms.preliminary, "text": base["text"], "summary_line": PRELIMINARY_LINE if base["text"] == PRELIMINARY_TEXT else base["text"], "pay_basis": base["pay_basis"],
            "rule_text": RULE_TEXT_PAID if base["pay_basis"] == BASIS_PAID else RULE_TEXT, "total": base["total"], "no_total_reason": base["no_total_reason"], "lessons_held": base["lessons_held"],
            "lessons_in_pay": base["lessons_in_pay"], "not_counted_count": 0, "paid": None, "balance": None, "advance_taken": None, "note": None, "groups": [], "not_counted": None,
            "payouts": [{"date": p.paid_on.isoformat(), "amount": int(p.amount), "method": str(getattr(p.method, "value", p.method))} for p in ctx.items if p.voided_at is None],
        }
        if ctx.sheet is not None:                                        # Р4: the payout numbers exist when there is a sheet
            out.update(paid=base["paid"], balance=base["balance"], advance_taken=base["carry_in"])
        if calc.lines is None:                                           # nothing is calculated: no groups, no lessons (a rate is missing / the centre did not account yet / an old finished month / old lines of a sheet)
            return out, ctx
        facts = self._facts(ctx, calc, now)
        out["groups"] = facts.groups
        out["waitingOwner"] = facts.waiting
        if facts.items is not None:                                      # the block «Не вошли» is for the current and the previous month (С4)
            shown = [{k: v for k, v in i.items() if k != "_series"} for i in facts.items if not i.get("_series")]      # Д6: a lesson of a series that waits is in ``waitingOwner`` only - it is not repeated here
            out["not_counted"], out["not_counted_count"] = shown, len(shown)
            if ms.state != SAVED:
                out["note"] = self._note(shown, facts.groups, ms, base["pay_basis"])
        return out, ctx

    # ---------------------------------------------------------------------------------------------- the lessons of the month that are mine by the schedule
    def _universe(self, org_id: str, teacher_id: UUID, first: date, teacher: TeacherSeed) -> Universe:
        """The groups of the teacher in the month (visible to him, held by him, with a journal row of his) and the journal rows of the month in them: ONE query for the rows, a second only when a row of his
        stands in a group that is not visible to him (a substitute whose group is gone)."""
        from .service import AuthService  # lazy: service is heavy

        last = month_last(first)
        teachers = LessonTeachers(AuthService(self.db))
        ids = {UUID(str(gid)) for gid in teachers.groups_visible_to_teacher(org_id, teacher_id, window_from=first, window_to=last)}
        ids |= {UUID(str(held.group_id)) for held in teacher.held}
        rows = self._journal_rows(org_id, teacher_id, first, last, or_(GroupAttendance.group_id.in_(ids), GroupAttendance.teacher_id == teacher_id) if ids else GroupAttendance.teacher_id == teacher_id)
        extra = {UUID(str(r.group_id)) for r in rows.values() if r.teacher_id == teacher_id} - ids
        if extra:
            rows.update(self._journal_rows(org_id, teacher_id, first, last, GroupAttendance.group_id.in_(extra)))
            ids |= extra
        groups = self.db.query(Group).filter(Group.org_id == org_id, Group.id.in_(ids)).all() if ids else []
        occurrences = teachers.annotated_occurrences(groups, first, last, only_teacher=teacher_id, include_replaced=True) if groups else []
        return Universe({str(g.id): g for g in groups}, {_key(o["groupId"], o["occurrenceDate"], o["id"]): o for o in occurrences}, rows)

    def _journal_rows(self, org_id: str, teacher_id: UUID, first: date, last: date, which: Any) -> Dict[Tuple[str, str, str], Any]:
        return {_key(r.group_id, r.lesson_date, r.lesson_id): r for r in self.db.query(
            GroupAttendance.group_id, GroupAttendance.lesson_date, GroupAttendance.lesson_id, GroupAttendance.status, GroupAttendance.cancellation_kind, GroupAttendance.day_off_id,
            GroupAttendance.cancellation_reason, GroupAttendance.marked_by, GroupAttendance.teacher_id).filter(
            GroupAttendance.org_id == org_id, GroupAttendance.lesson_date >= first.isoformat(), GroupAttendance.lesson_date <= last.isoformat(), which).all()}

    # ---------------------------------------------------------------------------------------------- «По группам»
    def _regimes(self, org_id: Any) -> List[Any]:
        """The regimes of the centre (the way it counts a month: by the calendar or by packages of lessons) - for the words of the «?» of the unit."""
        from . import ledger_service as ls  # lazy: the ledger pulls in the payments modules

        return list(ls.load_settings(self.db, str(org_id)).regimes)

    def _groups(self, lines: List[Dict[str, Any]], teacher: TeacherSeed, universe: Universe, divisor: int, price_base: str = "student", regimes: Optional[List[Any]] = None) -> Tuple[List[Dict[str, Any]], Dict[Tuple[str, str, str], Dict[str, Any]]]:
        numbers = engine.lesson_numbers(lines, divisor)                  # ONE pass: the sum and the number of marks of every lesson
        amounts = {key: amount for key, (amount, _n) in numbers.items()}
        counted = {key: n for key, (_amount, n) in numbers.items()}
        held = {_key(h.group_id, h.day, h.lesson_id): h for h in teacher.held}
        blocks: Dict[Tuple[Any, Any], List[Dict[str, Any]]] = {}
        for line in lines:
            blocks.setdefault((line["group_id"], line["lesson_type"]), []).append(line)
        kinds_of_group: Dict[Any, int] = {}
        for gid, _ltype in blocks:
            kinds_of_group[gid] = kinds_of_group.get(gid, 0) + 1
        by_block: Dict[Tuple[Any, Any], List[Tuple[Any, Any, str, str]]] = {}
        for lesson_key in amounts:
            by_block.setdefault((lesson_key[0], lesson_key[1]), []).append(lesson_key)
        out: List[Dict[str, Any]] = []
        in_pay: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        for block, block_lines in blocks.items():
            gid, ltype = block
            places = places_of_block(block_lines)
            lessons: List[Dict[str, Any]] = []
            substitution = False
            for lesson_key in sorted(by_block.get(block, ()), key=lambda k: (k[2], k[3])):
                _g, _t, day, lesson_id = lesson_key
                key = _key(gid, day, lesson_id)
                fact = held.get(key)
                occ = universe.occurrences.get(key) or {}
                substitution = substitution or bool(occ.get("isSubstitution"))
                present, roster, extra = lesson_facts(fact, places.get((day, lesson_id), {}), counted[lesson_key]) if fact is not None else (0, 0, [])
                start, end = split_time(fact.time) if fact is not None and fact.time else (occ.get("startTime"), occ.get("endTime"))
                lessons.append({"date": day, "start": start, "end": end, "lesson_id": lesson_id, "one_off": str(lesson_id).startswith("one-off-"), "present": present, "roster": roster,
                                "counted": counted[lesson_key], "extra": extra, "amount": amounts[lesson_key]})
                in_pay[key] = {"group_name": block_lines[0]["group_name"], "amount": amounts[lesson_key], "start": start, "end": end}
            if not lessons:
                continue
            unit = engine.unit_range(block_lines, divisor)
            if unit is not None:
                package = bool(regimes) and any(bl.regime_at(regimes, date.fromisoformat(str(x["date"])[:10])).mode == bl.LESSONS for x in lessons)
                unit["hint"] = self._unit_hint(block_lines, divisor, price_base, package)
            name = block_lines[0]["group_name"] + (f" · {engine.LESSON_TYPE_LABELS.get(ltype, ltype).lower()}" if kinds_of_group[gid] > 1 else "")
            out.append({"group_id": str(gid), "name": name, "kind": ltype, "kind_label": engine.LESSON_TYPE_LABELS.get(ltype, ltype), "substitution": substitution, "lessons_count": len(lessons),
                        "attended": sum(x["present"] for x in lessons), "roster": sum(x["roster"] for x in lessons), "total": sum(int(l["amount"]) for l in block_lines),
                        "unit": {"label": UNIT_LABEL_LESSON if ltype == "individual" else UNIT_LABEL_STUDENT, **unit} if unit is not None else None, "lessons": lessons})
        out.sort(key=lambda g: (-g["total"], -g["lessons_count"], g["name"].casefold()))
        return out, in_pay

    @staticmethod
    def _unit_hint(block_lines: List[Dict[str, Any]], divisor: int, price_base: str, package: bool = False) -> Optional[str]:
        """ALGO-64 С7, review П7: the text of the «?» of the unit - the server's, for both rules of the month: «Цена группы за месяц ÷ 12 уроков × ваш процент» (the price of the group) /
        «Цена ученика за месяц ÷ 12 уроков × ваш процент» (the price of the student); the divisor is the real one (the lessons of the period of pay), «число уроков в периоде оплаты» when the periods differ."""
        sizes = {m.get("divisor") or divisor for line in block_lines for m in line.get("marks") or [] if m.get("state") in (engine.COUNTED, engine.EXCUSED_PENDING)}
        return unit_hint_text(price_base, package, sorted(sizes))

    # ---------------------------------------------------------------------------------------------- «Не вошли в зарплату»
    def _not_counted(self, ctx: Any, teacher: TeacherSeed, universe: Universe, in_pay: Dict[Tuple[str, str, str], Dict[str, Any]], lines: List[Dict[str, Any]], now: datetime, no_rate: bool = False) -> List[Dict[str, Any]]:
        from .service import AuthService  # lazy: service is heavy

        org_id, me, first, today = ctx.org_id, ctx.teacher_id, ctx.first, ctx.today
        last = month_last(first)
        held = {_key(h.group_id, h.day, h.lesson_id): h for h in teacher.held}
        group_ids = {UUID(g) for g in universe.groups}
        rows = universe.rows
        moved = {_key(r.group_id, r.lesson_date, r.lesson_id): r.moved_to_date for r in self.db.query(
            LessonSubstitutionRequest.group_id, LessonSubstitutionRequest.lesson_date, LessonSubstitutionRequest.lesson_id, LessonSubstitutionRequest.moved_to_date).filter(
            LessonSubstitutionRequest.org_id == ctx.org_id, LessonSubstitutionRequest.status == "rescheduled", LessonSubstitutionRequest.lesson_date >= first.isoformat(),
            LessonSubstitutionRequest.lesson_date <= last.isoformat(), LessonSubstitutionRequest.group_id.in_(group_ids)).all()} if group_ids else {}
        pending = {_key(i["groupId"], i["lessonDate"], i["lessonId"]) for i in unconfirmed_cancellations(self.db, org_id, first, last, teacher_id=me).get(str(me), [])}
        open_actions = {_key(a.groupId, a.lessonDate, a.lessonId): a for a in AuthService(self.db).get_open_attendance_actions(          # only the groups of the teacher are unfolded
            org_id, actor_id=None, is_org_admin=True, now=now, since=first, until=last, include_closed=True, only_group_ids=group_ids) if a.teacherId == str(me)} if group_ids else {}
        periods = ctx.periods
        unpaid_keys = {_key(*place) for place in engine.unpaid_lesson_places(lines)}
        window = ctx.policy.lesson_window_days
        names = {g: grp.name for g, grp in universe.groups.items()}
        outside = {UUID(k[0]) for k in held} - {UUID(g) for g in universe.groups}                  # the groups of the lessons a substitute held: not in the universe
        types = load_type_book(self.db, [*universe.groups.values(), *(self.db.query(Group).filter(Group.id.in_(outside)).all() if outside else [])])

        def kind_of(gid: str, day: str) -> Dict[str, str]:
            """The kind of the group on the day of the lesson and its word - the same as in the block of the groups (``engine.LESSON_TYPE_LABELS``)."""
            kind = types.type_at(UUID(gid), date.fromisoformat(day))
            return {"kind": kind, "kind_label": engine.LESSON_TYPE_LABELS.get(kind, kind)}

        def can_mark(day: str) -> bool:
            """The checks the server makes when the teacher marks: the lesson is his (it is - he is its teacher here), not older than the window of the centre, its month is open."""
            return not is_too_old_for_teacher(date.fromisoformat(day), today, window) and periods.closed_for([me], date.fromisoformat(day)) is None

        placed: Dict[Tuple[str, str, str], Dict[str, Any]] = {}

        def put(key, start, end, code, text, next_text=None, mark=False):
            if key in placed or key in held or key in in_pay:
                return
            gid, day, lesson_id = key
            placed[key] = {"date": day, "start": start, "end": end, "lesson_id": lesson_id, "group_id": gid, "group_name": names.get(gid) or (getattr(open_actions.get(key), "groupName", None) or ""),
                           **kind_of(gid, day), "reason_code": code, "reason_text": text, "next_text": next_text, "can_mark": mark}

        for key, h in held.items():                                      # source 1: the held lessons that have no place in the sum
            if key in in_pay:
                continue
            code, text = ((PAY_UNDECIDED, TEXT_PAY_UNDECIDED) if h.pay_state == engine.UNDECIDED else (NO_PAY, TEXT_NO_PAY) if h.pay_state == engine.NO_PAY else (NO_RATE_REASON, NO_RATE_TEXT) if no_rate else
                         (UNPAID_ALL, TEXT_UNPAID_ALL) if key in unpaid_keys else (NO_PAY, TEXT_NO_PAY) if h.series_none else (NO_STUDENTS, TEXT_NO_STUDENTS))      # Д6: every pair of the lesson is of a series decided «не включать» - «Без оплаты — решение центра»
            start, end = split_time(h.time)
            placed[key] = {"date": key[1], "start": start, "end": end, "lesson_id": key[2], "group_id": key[0], "group_name": h.group_name, **kind_of(key[0], key[1]), "reason_code": code, "reason_text": text,
                           "next_text": NEXT_AFTER_PAYMENT if code == UNPAID_ALL else None, "can_mark": False, "_series": bool(h.pay_series)}
        candidates = set(universe.occurrences) | {k for k, r in rows.items() if r.teacher_id == me} | set(open_actions) | pending
        for key in sorted(candidates):
            if key in held or key in placed:
                continue
            occ, row, action = universe.occurrences.get(key), rows.get(key), open_actions.get(key)
            gid, day, lesson_id = key
            start = (occ or {}).get("startTime") or getattr(action, "startTime", None)
            end = (occ or {}).get("endTime") or getattr(action, "endTime", None)
            start, end = (start if start and start != "—" else None), (end if end and end != "—" else None)
            end_minutes = hhmm_to_minutes(end) if end else None
            if not (bc.lesson_has_ended(date.fromisoformat(day), end_minutes, now)):          # a lesson that is going now or has not begun is nowhere (С4)
                continue
            replaced_by = (occ or {}).get("replacedBy")
            state = lesson_state.of_row(row)                              # the ONE classifier of the state of a lesson (the window of the change of the way of paying reads it too)
            if state == lesson_state.CANCELLED:
                put(key, start, end, *self._cancelled(row, key, me, moved, pending))
            elif state == lesson_state.COMPLETED:
                if replaced_by:                                          # somebody else held my lesson
                    put(key, start, end, REPLACED, f"Провёл {replaced_by['name']}", NEXT_REPLACED)
            elif action is not None:                                     # without a mark / started and not closed: mine (the list is of my lessons)
                mark = can_mark(day)
                if action.actionType == "in_progress":
                    put(key, start, end, IN_PROGRESS, TEXT_IN_PROGRESS, NEXT_CLOSE_IN_JOURNAL if mark else NEXT_ADMIN_MARKS, mark)
                else:
                    put(key, start, end, UNMARKED, TEXT_UNMARKED, None if mark else NEXT_ADMIN_MARKS, mark)
            elif replaced_by:                                            # mine by the schedule, a substitute leads it
                put(key, start, end, REPLACED, f"Урок ведёт {replaced_by['name']}", NEXT_REPLACED)
        return sorted(placed.values(), key=lambda i: (i["date"], i["start"] or "", i["group_name"].casefold(), i["lesson_id"]))

    @staticmethod
    def _cancelled(row: Any, key: Tuple[str, str, str], me: UUID, moved: Dict[Tuple[str, str, str], Any], pending: set) -> Tuple[str, str, Optional[str]]:
        """``(code, text, next_text)`` of a cancelled lesson of mine: the words of the server (``KIND_WORDS``, ``CANCELLED_BY_DAY_OFF_TEXT``); the reason of a waiting cancellation only when the TEACHER wrote it."""
        if moved.get(key):
            return MOVED, moved_text(date.fromisoformat(moved[key])), None
        if row.day_off_id is not None:
            return DAY_OFF, day_off_text(), None
        if key in pending or row.cancellation_kind == UNCONFIRMED:
            own = row.marked_by == me and (row.cancellation_reason or "").strip()
            return CANCEL_PENDING, cancel_pending_text(own), NEXT_PENDING
        if row.cancellation_kind == "holiday":
            return CANCELLED_HOLIDAY, cancel_kind_text("holiday"), None
        if row.cancellation_kind == "centre":
            return CANCELLED_CENTRE, cancel_kind_text("centre"), None
        return CANCELLED_CENTRE, TEXT_CANCELLED, None                                   # an old cancellation: no kind, neutral for the money

    @staticmethod
    def _note(items: List[Dict[str, Any]], groups: List[Dict[str, Any]], ms: MonthState, basis: str) -> Optional[str]:
        """The ready sentence of what can still change the sum, with numbers (a going / finished unsaved month): lessons without a mark, lessons not closed, cancellations that wait, excuses that wait, lessons
        whose payment the centre has not decided, lessons that wait for the payments of the students; the basis «по оплаченным» ends with its own words.  A finished month starts with the words of its state."""
        def count(*codes: str) -> int:
            return sum(1 for i in items if i["reason_code"] in codes)

        unmarked, open_, cancels, undecided, unpaid = count(UNMARKED), count(IN_PROGRESS), count(CANCEL_PENDING), count(PAY_UNDECIDED), count(UNPAID_ALL)
        excuses = sum(e["count"] for g in groups for l in g["lessons"] for e in l["extra"] if e["kind"] == "excuse_pending")
        return note_text(ms.text if ms.state == ENDED_UNSAVED and ms.text else None, unmarked, open_, cancels, excuses, undecided, unpaid, basis == BASIS_PAID)
