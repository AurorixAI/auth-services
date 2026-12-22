"""Money-1 V8: «Моя зарплата» - a teacher reads HIS month: lessons counted, the sum, paid, the rest (owner's decision 05.11).

No second formula (LESSONS 104; R3 Д1, Д2): the numbers are the owner's.  The sum of an open month is the FRESH calculation of the payroll itself with the ticks of the saved sheet
(``PayrollService.fresh_lines``), the sum of a closed month is the saved sheet, and «выплачено / остаток» of every month is ``PayrollPayoutService.state_in_month`` - the function of the list of the
owner, which knows an open month (a sheet saved inside it, a reopened one) from a closed one and takes the advance of the earlier months off.  Nothing about prices, students or debts leaves
this module (LESSONS 95): the answer is built from numbers and words only.  A finished month the owner has not saved at all is «не сохранена»."""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple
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
PRELIMINARY_LINE = "Сумма может измениться до сохранения зарплаты"          # UZ-С4: the same words without the lead «Предварительно:» (the chip says it) - the screen shows the line, it never cuts the text
NOT_SAVED_TEXT = "Зарплата за месяц ещё не сохранена"
NOT_SAVED_FINAL_TEXT = "Зарплата за месяц ещё не сохранена окончательно"          # a sheet is there (an advance saved inside the month, a reopened one), but the month is not closed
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


def month_state(first: date, today: date, *, closed: bool, accounting_first: date, has_sheet: bool = False, has_payouts: bool = False) -> MonthState:
    """THE state of a month of a teacher: ``before_accounting`` (the centre did not account yet - and the month has no sheet and no payout: money that exists is never hidden), ``saved`` (a CLOSED sheet:
    the truth is the saved sheet), ``going`` (the month of today - a live calculation), ``ended_unsaved`` (a finished month without a closed sheet: nothing saved, a sheet saved inside the month, a reopened
    one - «предварительно»; with a sheet the words say «не сохранена окончательно»: its payouts stand next to them)."""
    if first < month_first(accounting_first) and not has_sheet and not has_payouts:
        return MonthState(BEFORE_ACCOUNTING, False, NOT_STARTED_TEXT)
    if closed:
        return MonthState(SAVED, False, None)
    if first >= month_first(today):
        return MonthState(GOING, True, PRELIMINARY_TEXT)
    return MonthState(ENDED_UNSAVED, True, NOT_SAVED_FINAL_TEXT if has_sheet else NOT_SAVED_TEXT)


def previous_month(today: date) -> date:
    first = month_first(today)
    return date(first.year - 1, 12, 1) if first.month == 1 else date(first.year, first.month - 1, 1)


def has_sum(state: MonthState, first: date, today: date) -> bool:
    """Is a SUM shown for the month by a live calculation?  A going month - yes; a finished unsaved month - only the PREVIOUS calendar one (an older one has nothing to say: it was never saved)."""
    return state.state == GOING or (state.state == ENDED_UNSAVED and first == previous_month(today))


def lessons_in_pay(lines: List[Dict[str, Any]]) -> int:
    """How many LESSONS have at least one lesson-place in the sum of the lines (counted from the marks, without the sums: no price is rounded and no warning of a frozen line is written)."""
    return len(engine.lesson_places(lines))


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
    periods: ClosedPeriods


@dataclass
class Calc:
    """What the build of a month computed and the profile needs besides the answer: the seed (the held lessons; None when nothing was collected), the lines the numbers are from (the FROZEN lines of a saved
    sheet or the fresh ones), the state of the month."""

    seed: Optional[MonthSeed] = None
    lines: Optional[List[Dict[str, Any]]] = None
    state: Optional[MonthState] = None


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
                   accounting_start(self.db, org_id), ClosedPeriods.of(self.db, org_id))

    def seed_of(self, org_id: str, first: date, teacher_id: UUID) -> MonthSeed:
        """The facts of the lessons of the teacher in the month (ONE collecting) - for a month whose numbers are the frozen lines of a saved sheet."""
        return self.payroll._collect(org_id, first, date(first.year, first.month, calendar.monthrange(first.year, first.month)[1]), teacher_ids={teacher_id})

    def month(self, org_id: str, teacher_id: UUID, month: str) -> Dict[str, Any]:
        return self.build(self.context(org_id, teacher_id, month))[0]

    def build(self, ctx: Ctx) -> Tuple[Dict[str, Any], Calc]:
        """``(answer, calc)`` of a month: the answer is what the teacher reads; ``calc`` is what it was built from, so the profile does not collect the month a second time."""
        calc = Calc()
        org_id, teacher_id, first, sheet, items, carry = ctx.org_id, ctx.teacher_id, ctx.first, ctx.sheet, ctx.items, ctx.carry
        closed = sheet is not None and ctx.periods.closed_for([teacher_id], first) is not None
        ms = month_state(first, ctx.today, closed=closed, accounting_first=ctx.accounting_first, has_sheet=sheet is not None, has_payouts=bool(items))
        calc.state = ms
        basis = sheet.basis if sheet is not None else self.payroll.basis_at(org_id, first, ctx.policy)          # B1: what THIS month is paid for - a saved sheet by its own basis
        price_base = (sheet.price_base if sheet is not None else self.payroll.price_base_at(org_id, first, ctx.policy)) or "student"       # ALGO-64: what price the percent of THIS month is taken from - a saved sheet by its own base
        out = {"month": first.strftime("%Y-%m"), "month_label": month_label(first), "pay_basis": basis, "pay_basis_words": basis_words(basis), "price_base": price_base, "state": ms.state, "preliminary": ms.preliminary,
               "lessons_held": ctx.held, "lessons_in_pay": None, "total": None, "no_total_reason": None, "paid": 0, "balance": None, "carry_in": 0,          # a balance without a total is never given
               "text": ms.text, "updated_at": None}
        if ms.state == BEFORE_ACCOUNTING:
            return out, calc
        if ms.state == SAVED:                                             # the saved sheet is the truth
            state = self.payouts.state_in_month(org_id, teacher_id, first, saved_total=int(sheet.total_amount), fresh_total=None, items=items, carry_in=carry)
            calc.lines = list(sheet.lines or [])
            in_pay = lessons_in_pay(calc.lines)
            return {**out, "total": int(sheet.total_amount), "lessons_in_pay": in_pay, "paid": state.paid, "balance": state.balance, "carry_in": state.carry_in,
                    "text": _balance_text(state.balance), "updated_at": sheet.updated_at.isoformat() if sheet.updated_at else None}, calc
        out.update(carry_in=carry, updated_at=sheet.updated_at.isoformat() if sheet is not None and sheet.updated_at else None)
        if not has_sum(ms, first, ctx.today):                             # a finished month older than the last one: nothing is recalculated for it (the rule of the price); a sheet saved in it is its total
            if sheet is None:
                out.update(no_total_reason=NOT_SAVED_OLD)
                return out, calc
            total = int(sheet.total_amount)
            state = self.payouts.state_in_month(org_id, teacher_id, first, saved_total=total, fresh_total=None, items=items, carry_in=carry)
            calc.lines = list(sheet.lines or [])                          # FIX3 п.1: the blocks of the sum of the sheet are built from ITS frozen lines (as for a closed month), never a sum without blocks
            out.update(total=total, lessons_in_pay=lessons_in_pay(calc.lines), paid=state.paid, balance=state.balance, carry_in=state.carry_in)
            return out, calc
        # a month with a live calculation (going, or the previous one): the owner's fresh calculation with the ticks of the saved sheet
        seed, lines = self.payroll.fresh_month(org_id, first, teacher_id, sheet)
        calc.seed = seed
        if lines is None:                                                 # a rate is missing / a manual price of an old sheet: nothing is calculated, and the old lines of the sheet build no blocks
            out.update(no_total_reason=NO_RATE, **({"text": NO_RATE_TEXT} if ms.state == GOING else {}))
            if sheet is not None:                                         # the payouts stand as they are; there is no total, so there is no balance
                state = self.payouts.state_in_month(org_id, teacher_id, first, saved_total=int(sheet.total_amount), fresh_total=None, items=items, carry_in=carry)
                out.update(paid=state.paid, carry_in=state.carry_in)
            return out, calc
        calc.lines = lines
        total = engine.sheet_total(lines)
        state = self.payouts.state_in_month(org_id, teacher_id, first, saved_total=int(sheet.total_amount) if sheet is not None else 0, fresh_total=total, items=items, carry_in=carry)
        in_pay = lessons_in_pay(lines)
        out.update(total=total, lessons_in_pay=in_pay, paid=state.paid, balance=state.balance, carry_in=state.carry_in)
        return out, calc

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
        periods = ClosedPeriods.of(self.db, org_id)
        return [self.build(Ctx(org_id, teacher_id, first, sheets.get(first), payouts.get((teacher_id, first), []), carries.get(first, 0), held.get(first, 0), policy, today, accounting_first, periods))[0]
                for first in keys]
