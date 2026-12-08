"""W1 (owner's decision 2): what a lesson would pay the teacher who takes it over - an ESTIMATE («≈») shown to the OWNER in the window where a substitute is chosen.

Pay data is the owner's like the payroll sheet: an administrator gets ``None`` with the reason ``HIDDEN`` (``rateMissing`` - a yes / no - stays for both).

No second formula (LESSONS 38): the sum is ``payroll_engine.lessons_amount`` over the students of the roster whose lesson is COVERED when the month is paid «за оплаченные уроки» (``paid``: an unpaid
lesson is "не оплачено" and out of the sum), over EVERY student of the roster when it is paid «за все проведённые уроки» (``held``: the price of the period / package that carries the lesson, no payment asked;
a package that is not there: the size of the mode and the price of the day); a centre without a basis has no estimate (``BASIS_MISSING``): per student ``the price that covers his lesson`` (the price of the period / package that carries it, ``Ledger.lesson_cover``, as
``payroll_service`` takes it; a day before his first charged day: the price of the day) x percent of the candidate for the type of the group ON THE DAY (``payroll_rates.RateBook``,
``lesson_types``) / ``D_lesson`` (the size of the package that covers him, else the divisor of the month, ``PayrollService.divisor_at``).  What is only guessed: a future lesson of a student
in the lessons mode counts as covered when his package still has lessons left.  The roster is the one of the lesson time (``_attendance_roster_at``).
A lesson without students has no estimate: ``None`` with ``NO_STUDENTS``; a candidate without a rate for the type: ``None`` with ``RATE_MISSING``; students all unpaid: 0."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterable, Optional, Tuple
from uuid import UUID

from src.models.auth import PayrollRate, StudentGroup

from . import business_clock as bc
from . import centre_policy, lesson_types, payroll_engine as engine, pricing
from .payments_service import PaymentService
from .payroll_rates import RateBook
from .payroll_service import PayrollService

NO_STUDENTS = "NO_STUDENTS"
RATE_MISSING = "RATE_MISSING"
HIDDEN = "HIDDEN"
BASIS_MISSING = "BASIS_MISSING"            # PAYROLL-MONTH B1: the centre has not chosen what it pays for - there is no estimate of a pay


def _span(seg: Any, day: date) -> Tuple[date, Optional[date]]:
    """The days of a period / package of the ledger: ``(its first billable day, its last day)`` - as ``LessonCover.span`` of the payroll sheet; a segment that has no days (a test double) - the day of the lesson."""
    days = getattr(seg, "days", None)
    first = days[0] if days else getattr(seg, "period_start", None)
    return (first, getattr(seg, "period_end", None)) if first is not None else (day, None)


def _pay_amount(books: "pricing.PriceBooks", group_id: Any, price: Any, base: str, span: Tuple[date, Optional[date]]) -> Optional[int]:
    """The price the percent is taken from (``engine.pay_price``), the price of the GROUP for ``span`` read only when the price object has none: the same rule as ``PayrollService._pay_price`` (one function, one answer)."""
    return PayrollService._pay_price(books, group_id, price, base, span)[0]


def substitute_pay_estimates(svc, org_id: Any, group, lesson_id: str, lesson_date: str, start_minutes: int, teacher_ids: Iterable[UUID],
                             *, is_owner: bool) -> Dict[UUID, Dict[str, Any]]:
    """``{teacher_id: {"amount": int | None, "reason": None | "RATE_MISSING" | "NO_STUDENTS" | "HIDDEN"}}`` for the lesson of ``group`` on ``lesson_date``."""
    db = svc.db
    ids = list(teacher_ids)
    if not is_owner:
        return {t: {"amount": None, "reason": HIDDEN} for t in ids}
    day = date.fromisoformat(lesson_date)
    month = day.replace(day=1)
    basis = PayrollService(db).basis_at(str(org_id), month)
    if basis is None:
        return {t: {"amount": None, "reason": BASIS_MISSING} for t in ids}
    base = PayrollService(db).price_base_at(str(org_id), month)       # ALGO-64: the price the percent is taken from - the one function of the sheet (``payroll_engine.pay_price``), the same rule of the free student (С3)
    by_group = base == centre_policy.PRICE_BASE_GROUP
    held = basis == centre_policy.BASIS_HELD          # B4: «за все проведённые уроки» - the lesson of a student who has not paid is paid too, and no «a package is left» is asked
    roster = {r["student_id"] for r in svc._attendance_roster_at(group.id, bc.lesson_instant_utc(day, start_minutes))}
    memberships = [m for m in db.query(StudentGroup).filter(StudentGroup.group_id == group.id, StudentGroup.is_active.is_(True)).all() if str(m.student_id) in roster]
    if not memberships:
        return {t: {"amount": None, "reason": NO_STUDENTS} for t in ids}
    mids = [m.id for m in memberships]
    books = pricing.load_books(db, [group.id], mids)
    divisor = PayrollService(db).divisor_at(str(org_id), month)
    loader = PaymentService(db)._loader(str(org_id), recalc=False, terms=False)
    entries = {e.membership.id: e for e in loader.run(mids)}
    lesson_type = lesson_types.load_book(db, [group]).type_at(group.id, day)
    book = RateBook(db.query(PayrollRate).filter(PayrollRate.org_id == org_id, PayrollRate.teacher_id.in_(ids)).all()) if ids else RateBook([])
    lessons = []
    for m in memberships:
        entry = entries.get(m.id)
        if entry is None:
            continue
        ledger = entry.ledger
        if any(lo <= day and (hi is None or day <= hi) for lo, hi in ledger.lessons_windows) and ledger.lessons is not None:     # lessons mode: a package carries it
            packages = [sg for sg in ledger.segments if sg.kind == "package"]
            if held:                                                              # the size and the price of the latest package; no package at all: the size of the mode and the price of the day
                chosen, size = (packages[-1].price, packages[-1].nominal_days) if packages else (books.price(m.id, group.id, day), ledger.lessons.package_size)
            else:
                if not packages or (ledger.lessons.left <= 0 and not (by_group and packages[-1].price.amount == 0)):
                    continue                                                      # no package left: the lesson would be unpaid (a free package of a student is covered: ALGO-64 С3)
                chosen, size = packages[-1].price, packages[-1].nominal_days
            price = _pay_amount(books, group.id, chosen, base, _span(packages[-1], day) if packages else (day, None))
        else:
            info = ledger.lesson_cover(day, lesson_id)
            if not centre_policy.lesson_counts(basis, info.paid or (by_group and info.price is not None and info.price.amount == 0)):
                continue                                                          # UNPAID: out of the sum, as in the payroll sheet (a free student's lesson is covered in the month paid from the price of the group)
            chosen = info.price if info.price is not None else books.price(m.id, group.id, day)      # a day before the first charged day: the price of the day
            seg = next((sg for sg in ledger.segments if sg.id == info.segment_id), None) if info.price is not None else None
            price = _pay_amount(books, group.id, chosen, base, _span(seg, day) if seg is not None else (day, None))
            size = None
        lessons.append((price, size if size else divisor))
    out: Dict[UUID, Dict[str, Any]] = {}
    for teacher in ids:
        row = book.at(teacher, lesson_type, month)
        out[teacher] = ({"amount": None, "reason": RATE_MISSING} if row is None
                        else {"amount": engine.lessons_amount(engine.parse_percent(row.percent), lessons), "reason": None})
    return out
