"""Money-1 V8: «Моя зарплата» - a teacher reads HIS month: lessons counted, the sum, paid, the rest (owner's decision 05.11).

No second formula (LESSONS 104; R3 Д1, Д2): the numbers are the owner's.  The sum of an open month is the FRESH calculation of the payroll itself with the ticks of the saved sheet
(``PayrollService.fresh_lines``), the sum of a closed month is the saved sheet, and «выплачено / остаток» of every month is ``PayrollPayoutService.state_in_month`` - the function of the list of the
owner, which knows an open month (a sheet saved inside it, a reopened one) from a closed one and takes the advance of the earlier months off.  Nothing about prices, students or debts leaves
this module (LESSONS 95): the answer is built from numbers and words only.  A finished month the owner has not saved at all is «не сохранена»."""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from src.models.auth import GroupAttendance, PayrollSheet

from . import payment_status as ps
from . import payments_texts as tx
from . import payroll_engine as engine
from .centre_policy import CentrePolicy
from .closed_period import ClosedPeriods, accounting_start, month_first
from .payroll_payouts import PayrollPayoutService
from .payroll_service import BASIS_REQUIRED_TEACHER_TEXT, MonthInvalid, MonthSeed, PayrollService, basis_words, month_label, parse_month

PRELIMINARY_TEXT = "Предварительно: сумма может измениться до сохранения зарплаты"
NOT_SAVED_TEXT = "Зарплата за месяц ещё не сохранена"
NO_RATE_TEXT = "Сумма появится, когда владелец задаст ставку"
NOT_STARTED_TEXT = "Учёт в центре ещё не вёлся"
MONTHS_BACK = 12

# TEACHER-PAYROLL С2: the state of a month - ONE vocabulary and ONE function for the list and the profile
GOING, ENDED_UNSAVED, SAVED, BEFORE_ACCOUNTING = "going", "ended_unsaved", "saved", "before_accounting"
NO_RATE, NOT_SAVED_OLD = "no_rate", "not_saved"           # ``no_total_reason``: a rate is missing / a finished month older than the last one has no saved sheet (nothing is recalculated for it)


@dataclass(frozen=True)
class MonthState:
    state: str
    preliminary: bool
    text: Optional[str]                  # None for ``saved``: its words are the balance of the payouts


def month_state(first: date, today: date, *, closed: bool, accounting_first: date) -> MonthState:
    """THE state of a month of a teacher: ``before_accounting`` (the centre did not account yet), ``saved`` (a CLOSED sheet: the truth is the saved sheet), ``going`` (the month of today - a live
    calculation), ``ended_unsaved`` (a finished month without a closed sheet: nothing saved, a sheet saved inside the month, a reopened one - a live calculation, «предварительно»)."""
    if first < month_first(accounting_first):
        return MonthState(BEFORE_ACCOUNTING, False, NOT_STARTED_TEXT)
    if closed:
        return MonthState(SAVED, False, None)
    if first >= month_first(today):
        return MonthState(GOING, True, PRELIMINARY_TEXT)
    return MonthState(ENDED_UNSAVED, True, NOT_SAVED_TEXT)


def previous_month(today: date) -> date:
    first = month_first(today)
    return date(first.year - 1, 12, 1) if first.month == 1 else date(first.year, first.month - 1, 1)


def has_sum(state: MonthState, first: date, today: date) -> bool:
    """Is a SUM shown for the month by a live calculation?  A going month - yes; a finished unsaved month - only the PREVIOUS calendar one (an older one has nothing to say: it was never saved)."""
    return state.state == GOING or (state.state == ENDED_UNSAVED and first == previous_month(today))


def lessons_in_pay(lines: List[Dict[str, Any]]) -> int:
    """How many LESSONS have at least one lesson-place in the sum of the lines (the same keys as ``engine.lesson_counted``: the list and the profile show this number)."""
    return len({(key[0], key[2], key[3]) for key in engine.lesson_counted(lines)})


def lessons_held(db: Session, org_id: str, teacher_id: UUID, first: date, last: date) -> Dict[date, int]:
    """Д6: the LESSONS the teacher held (completed), by month - the number of the owner's list (``MonthTeacher.lessons_count`` counts the same rows).  The attendances
    (lesson x student, «засчитано посещений» of the sheet) are another metric and are not shown here."""
    out: Dict[date, int] = {}
    for (day,) in db.query(GroupAttendance.lesson_date).filter(
            GroupAttendance.org_id == org_id, GroupAttendance.teacher_id == teacher_id, GroupAttendance.status == "completed",
            GroupAttendance.lesson_date >= first.isoformat(), GroupAttendance.lesson_date <= last.isoformat()):
        try:
            key = date(int(day[:4]), int(day[5:7]), 1)
        except (TypeError, ValueError):
            continue
        out[key] = out.get(key, 0) + 1
    return out


def _balance_text(balance: int) -> str:
    if balance > 0:
        return f"К выплате {tx.money(balance)}"
    if balance < 0:
        return f"Выплачено вперёд {tx.money(-balance)}"
    return "Выплачено полностью"


@dataclass
class Ctx:
    """What one month of one teacher is built from (read once per request: the day, the start of the accounting, the policy)."""

    org_id: str
    teacher_id: UUID
    first: date
    sheet: Optional[PayrollSheet]
    items: List[Any]
    carry: int
    held: int
    policy: CentrePolicy
    today: date
    accounting_first: date


@dataclass
class Calc:
    """What the build of a month computed and the profile needs besides the answer: the seed (the held lessons), the lines the numbers are from, whether they are the FROZEN lines of a saved sheet."""

    seed: Optional[MonthSeed] = None
    lines: Optional[List[Dict[str, Any]]] = None
    frozen: bool = False
    state: Optional[MonthState] = None
    sheet: Optional[PayrollSheet] = None
    rate_missing: bool = False
    wanted: bool = False                 # a live calculation was asked for (the month is going or the previous one), whatever its result


class MyPayroll:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.payroll = PayrollService(db)
        self.payouts = PayrollPayoutService(db)

    def context(self, org_id: str, teacher_id: UUID, month: str, now: Optional[datetime] = None) -> Ctx:
        first, _last = parse_month(month)
        today = now.date() if now is not None else ps.business_today()      # ONE day for the whole request (month-edge Р7)
        if first > month_first(today):
            raise MonthInvalid("Этот месяц ещё не наступил")
        self.payroll.require_basis(org_id, first, BASIS_REQUIRED_TEACHER_TEXT)         # PAYROLL-MONTH B1: the centre has not chosen what it pays for - the teacher is told so (409), no sum
        sheet = self.db.query(PayrollSheet).filter(PayrollSheet.org_id == org_id, PayrollSheet.teacher_id == teacher_id, PayrollSheet.period_month == first).first()
        items = self.payouts.payouts_of(org_id, month=first, teacher_ids=[teacher_id]).get((teacher_id, first), [])
        carry = self.payouts.carry_ins(org_id, [teacher_id], first).get(teacher_id, 0)
        last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
        return Ctx(org_id, teacher_id, first, sheet, items, carry, lessons_held(self.db, org_id, teacher_id, first, last).get(first, 0), CentrePolicy.of(self.db, org_id), today,
                   accounting_start(self.db, org_id))

    def month(self, org_id: str, teacher_id: UUID, month: str) -> Dict[str, Any]:
        return self._build(self.context(org_id, teacher_id, month))

    def _build(self, ctx: Ctx, calc: Optional[Calc] = None) -> Dict[str, Any]:
        """The answer of a month; ``calc`` (when given) receives what it was built from, so the profile does not collect the month a second time."""
        calc = calc if calc is not None else Calc()
        org_id, teacher_id, first, sheet, items, carry = ctx.org_id, ctx.teacher_id, ctx.first, ctx.sheet, ctx.items, ctx.carry
        closed = sheet is not None and ClosedPeriods.of(self.db, org_id).closed_for([teacher_id], first) is not None
        ms = month_state(first, ctx.today, closed=closed, accounting_first=ctx.accounting_first)
        calc.state, calc.sheet = ms, sheet
        basis = sheet.basis if sheet is not None else self.payroll.basis_at(org_id, first, ctx.policy)          # B1: what THIS month is paid for - a saved sheet by its own basis
        out = {"month": first.strftime("%Y-%m"), "month_label": month_label(first), "pay_basis": basis, "pay_basis_words": basis_words(basis), "state": ms.state, "preliminary": ms.preliminary,
               "lessons_held": ctx.held, "lessons_in_pay": None, "lessons_counted": None, "total": None, "no_total_reason": None, "paid": 0, "balance": 0, "carry_in": 0,
               "text": ms.text, "updated_at": None}
        if ms.state == BEFORE_ACCOUNTING:
            return out
        if ms.state == SAVED:                                             # the saved sheet is the truth
            state = self.payouts.state_in_month(org_id, teacher_id, first, saved_total=int(sheet.total_amount), fresh_total=None, items=items, carry_in=carry)
            calc.lines, calc.frozen = list(sheet.lines or []), True
            in_pay = lessons_in_pay(calc.lines)
            return {**out, "total": int(sheet.total_amount), "lessons_in_pay": in_pay, "lessons_counted": in_pay, "paid": state.paid, "balance": state.balance, "carry_in": state.carry_in,
                    "text": _balance_text(state.balance), "updated_at": sheet.updated_at.isoformat() if sheet.updated_at else None}
        out.update(carry_in=carry, updated_at=sheet.updated_at.isoformat() if sheet is not None and sheet.updated_at else None)
        if not has_sum(ms, first, ctx.today):                             # a finished month older than the last one: it was never saved, nothing is recalculated for it
            out.update(no_total_reason=NOT_SAVED_OLD)
            if sheet is not None:
                state = self.payouts.state_in_month(org_id, teacher_id, first, saved_total=int(sheet.total_amount), fresh_total=None, items=items, carry_in=carry)
                out.update(paid=state.paid, balance=state.balance, carry_in=state.carry_in)
            return out
        # a month with a live calculation (going, or the previous one): the owner's fresh calculation with the ticks of the saved sheet
        calc.wanted = True
        seed, lines = self.payroll.fresh_month(org_id, first, teacher_id, sheet)
        calc.seed = seed
        if lines is None:                                                 # a rate is missing / a manual price: the owner's list falls back on the saved sheet - so do we
            calc.rate_missing = seed is not None
            if sheet is None:
                out.update(no_total_reason=NO_RATE, **({"text": NO_RATE_TEXT} if ms.state == GOING else {}))
                return out
            lines, total = sheet.lines or [], int(sheet.total_amount)
            calc.frozen = True
            fresh = None
        else:
            total = engine.sheet_total(lines)
            fresh = total
        calc.lines = lines
        state = self.payouts.state_in_month(org_id, teacher_id, first, saved_total=int(sheet.total_amount) if sheet is not None else 0, fresh_total=fresh, items=items, carry_in=carry)
        in_pay = lessons_in_pay(lines)
        out.update(total=total, lessons_in_pay=in_pay, lessons_counted=in_pay, paid=state.paid, balance=state.balance, carry_in=state.carry_in)
        return out

    def months(self, org_id: str, teacher_id: UUID) -> List[Dict[str, Any]]:
        """The current month and the last 12 in which the teacher has a sheet or held a lesson, newest first - one pass: the sheets and the payouts of the range in two queries, the advance
        chain once (R3 К11), the fresh calculation only for the months that are going or the last finished one."""
        today = ps.business_today()
        current = month_first(today)
        self.payroll.require_basis(org_id, current, BASIS_REQUIRED_TEACHER_TEXT)
        since = date(current.year - 1, current.month, 1)
        sheets = {s.period_month: s for s in self.db.query(PayrollSheet).filter(PayrollSheet.org_id == org_id, PayrollSheet.teacher_id == teacher_id, PayrollSheet.period_month >= since)}
        held = lessons_held(self.db, org_id, teacher_id, since, date(current.year + 1, 12, 31))
        keys = sorted({current} | set(sheets) | set(held), reverse=True)
        payouts = self.payouts.payouts_of(org_id, teacher_ids=[teacher_id])
        carries = self.payouts.carry_chain(org_id, teacher_id, keys)
        policy = CentrePolicy.of(self.db, org_id)
        accounting_first = accounting_start(self.db, org_id)
        return [self._build(Ctx(org_id, teacher_id, first, sheets.get(first), payouts.get((teacher_id, first), []), carries.get(first, 0), held.get(first, 0), policy, today, accounting_first))
                for first in keys]
