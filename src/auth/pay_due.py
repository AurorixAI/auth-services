"""
ALGO - PAY-DUE «Срок оплаты»: the ONE rule that names an unpaid sum - «К оплате» (still within its term) or «Долг» (the term has passed).

A pure function over a READY ``bl.Ledger``: it is outside ``run_ledger`` and ``_status`` on purpose.  Nothing here changes a charge, a payment, «оплачено до», the payroll or the reconciliation - the
setting of the term never reaches the ledger; it only decides the NAME of what the ledger already says is unpaid (the invariant of the package, tested as a snapshot of the money records).

* periods (``Segment.kind == "period"``): the term ``D`` of an unpaid begun period is its ``pay_due_days``-th day without a pause, the first charged day being the first (``0`` = a debt from the first day);
  ``today <= D`` -> «к оплате до D», later -> «долг».  Only the pauses the student asked for move it (``Ledger.real_pauses``; the gap of a bridged return does not).
* the opening balance (``kind == "opening"``): always a debt.
* packages (``kind == "package"``): by lesson - of the held unpaid lessons (the payment settles the oldest first) at most ``pay_due_lessons`` of the NEWEST are «к оплате», and only while
  ``today <= lesson date + PACKAGE_DUE_MAX_DAYS``; the rest are a debt.  A closed participation (a leaving, a transfer) or a package window that a change of the mode has ended owes at once.
* ``in_centre = False`` (the student left the centre: archived or no active group): every unpaid sum of every part is a debt at once.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import billing_ledger as bl

DEFAULT_DUE_DAYS = 5            # ``pay_due_days`` of a centre that has not set it (periods): the one value of the code
DEFAULT_DUE_LESSONS = 2         # ``pay_due_lessons`` (M) of a centre that has not set it (packages)
MAX_DUE_DAYS = 14
MAX_DUE_LESSONS = 4
PACKAGE_DUE_MAX_DAYS = 14       # an unpaid lesson stops being «к оплате» this many days after its date whatever M is (a holiday, a student who stopped coming)

DEBT, DUE, NONE = "debt", "due", "none"


@dataclass(frozen=True)
class DuePart:
    """One unpaid part of an account (a period, the opening balance, or the lessons of a package), already named."""

    segment_id: str
    kind: str                           # period | package | opening
    unpaid: int
    name: str                           # debt | due
    due_until: Optional[date] = None    # the last day of «к оплате» (the oldest lesson + 14 for a package); ``None`` for a debt
    overdue_days: int = 0               # K: the days the debt is overdue (0 for «к оплате»)
    lessons: Optional[int] = None       # package: how many lessons the part holds
    term: Optional[date] = None         # period: the day ``D`` the term ended / ends (``None`` when the term is 0 days: a debt from the first day; the opening balance and packages have none)
    lapsed: Optional[date] = None       # a package DEBT: the last day of the term of its oldest lesson (words only: «срок был ...» of a statement row)
    confirmed_on: Optional[date] = None  # LEDGER-FREEZE Б2: the day the debt of this part was CONFIRMED (a correction of the past left it): its term runs from that day, not from the period
    # MONEY-ISSUED Д-1.5 (П6): TWO different days.  ``opens`` = the first day of the period BEFORE a pause (``Segment.nominal_first``; a package: its start) - ONLY for choosing the parts a record may lie on (``opens`` <= the day of the record);
    # ``first`` = the first charged day (``_first_day``: the first lesson after a pause) - ONLY for the term (the term of a piece of a record is ``max(first, the day of the record)``).  One day for both would bring the term nearer
    opens: Optional[date] = None
    first: Optional[date] = None


@dataclass(frozen=True)
class DueResult:
    debt_amount: int = 0
    due_amount: int = 0
    due_until: Optional[date] = None             # the nearest last day of «к оплате» among the parts that are «к оплате»
    due_lessons: Optional[Dict[str, int]] = None  # package accounts: {"used": lessons «к оплате», "limit": M}
    debt_lessons: int = 0
    overdue_days: int = 0                        # K of the oldest debt part (0 when the debt is not overdue yet or there is none)
    name: str = NONE
    parts: Tuple[DuePart, ...] = field(default_factory=tuple)

    def lessons_said(self, name: str) -> Optional[int]:
        """The number of lessons to say with the sum of ``name`` («debt» / «due»): only when EVERY part of that name is made of package lessons - a sum of a package and a period is not «N уроков» (17.2); else ``None``."""
        parts = [p for p in self.parts if p.name == name]
        if not parts or any(p.kind != "package" for p in parts):
            return None
        return sum(p.lessons or 0 for p in parts)

    @property
    def unpaid(self) -> int:
        return self.debt_amount + self.due_amount

    def parts_of(self, segment_id: str) -> List[DuePart]:
        return [p for p in self.parts if p.segment_id == segment_id]


NOTHING = DueResult()


def clamp_days(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_DUE_DAYS else DEFAULT_DUE_DAYS


def clamp_lessons(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_DUE_LESSONS else DEFAULT_DUE_LESSONS


def _paused(pauses: Sequence[Tuple[date, date]], day: date) -> bool:
    return any(first <= day <= last for first, last in pauses)


def term_day(first: date, days: int, pauses: Sequence[Tuple[date, date]]) -> date:
    """``D``: the ``days``-th day without a pause counting ``first`` as the first; ``days`` of 0 gives the day before ``first`` (a debt from the first day)."""
    if days <= 0:
        return first - timedelta(days=1)
    day, counted = first, 0
    while True:
        if not _paused(pauses, day):
            counted += 1
            if counted == days:
                return day
        day += timedelta(days=1)


def _first_day(seg: bl.Segment) -> date:
    """The first charged day: the first lesson of a part-period of the common month for a student who CAME INSIDE the period (the first billable day is later than the start of the period: a newcomer, a pause at the
    start), else the first billable day.  ALGO-72 Б4: a period shortened from the END (a leaving, a transfer) starts on its own first day, like the full one - its first lesson is not the start of the term."""
    first = seg.days[0] if seg.days else seg.period_start
    return seg.first_lesson if seg.first_lesson and first > seg.period_start else first


def _package_closed(ledger: bl.Ledger, seg: bl.Segment, today: date, closed: bool) -> bool:
    """The package window of ``seg`` has ended (a change of the mode) or the participation is closed (a leaving, a transfer): its unpaid lessons are a debt now."""
    if closed or not ledger.open_now:
        return True
    for lo, hi in ledger.lessons_windows:
        if lo <= seg.period_start and (hi is None or seg.period_start <= hi):
            return hi is not None and hi < today
    return False


def classify(ledger: bl.Ledger, today: date, pay_due_days: int, pay_due_lessons: int, in_centre: bool, closed: bool = False, confirmed: Sequence[Tuple[date, int]] = ()) -> DueResult:
    """Names the unpaid sum of ``ledger`` (see the module docstring).  Pure: reads the ledger, never changes it.  ``closed``: the stay is being closed by the action the window describes.  ``confirmed``: LEDGER-FREEZE Б2 -
    ``(day, sum)`` of the debts the centre CONFIRMED (a correction of the past that left a family with a debt over money already handed out): such a sum is a NEW charge of its day - its term is ``term_day(the day)``, whatever
    the age of the period it fell on (``_renew``)."""
    if ledger.debt <= 0:
        return NOTHING
    pauses = ledger.real_pauses
    parts: List[DuePart] = []
    started: Dict[str, date] = {}                       # a package: its start (``opens`` of its parts)
    lessons: List[Tuple[date, int, str]] = []          # the unpaid lessons of the packages, oldest first: (day, unpaid cost, segment id)
    closed_pkg: Dict[str, bool] = {}
    for seg in ledger.segments:
        if not seg.begun or seg.unpriced:
            continue
        if seg.kind == "package":
            costs = ledger.package_costs.get(seg.id, ())
            closed_pkg[seg.id] = _package_closed(ledger, seg, today, closed)
            started[seg.id] = seg.period_start
            for i in range(seg.covered_days, len(seg.days)):
                cost = costs[i] if i < len(costs) else 0
                if i == seg.covered_days:
                    cost -= seg.partial_credit
                if cost > 0:
                    lessons.append((seg.days[i], cost, seg.id))
            continue
        if seg.unpaid <= 0:
            continue
        if seg.kind == "opening":
            since = seg.period_start
            parts.append(DuePart(seg.id, "opening", seg.unpaid, DEBT, None, max(0, (today - since).days)))
            continue
        if seg.kind == "series":       # LEDGER-FREEZE В2.2: «Новые уроки» is a charge of the DAY OF THE DECISION - the term runs from it (the same device as a confirmed debt, Б2); it is no part of the debt that a confirmation takes over
            parts.append(replace(_period_part(seg.id, seg.unpaid, seg.decided_on or _first_day(seg), today, pay_due_days, pauses, in_centre), confirmed_on=seg.decided_on))
            continue
        parts.append(replace(_period_part(seg.id, seg.unpaid, _first_day(seg), today, pay_due_days, pauses, in_centre), opens=seg.nominal_first or _first_day(seg)))
    parts.extend(replace(p, opens=started.get(p.segment_id)) for p in _package_parts(lessons, closed_pkg, today, pay_due_lessons, in_centre))
    parts = _fit(parts, ledger.debt)
    if confirmed:
        parts = _renew(parts, confirmed, today, pay_due_days, pauses)
    if not parts:
        return NOTHING
    debt = sum(p.unpaid for p in parts if p.name == DEBT)
    due = sum(p.unpaid for p in parts if p.name == DUE)
    until = min((p.due_until for p in parts if p.name == DUE and p.due_until), default=None)
    debt_parts = [p for p in parts if p.name == DEBT]
    has_packages = any(p.kind == "package" for p in parts)          # the lessons are said of package PARTS only: a centre that once had packages is not a «package» centre (17.2)
    return DueResult(
        debt_amount=debt, due_amount=due, due_until=until,
        due_lessons={"used": sum(p.lessons or 0 for p in parts if p.name == DUE and p.kind == "package"), "limit": pay_due_lessons} if has_packages else None,
        debt_lessons=sum(p.lessons or 0 for p in debt_parts if p.kind == "package"),
        overdue_days=max((p.overdue_days for p in debt_parts), default=0),
        name=DEBT if debt > 0 else DUE if due > 0 else NONE, parts=tuple(parts),
    )


def _period_part(segment_id: str, unpaid: int, first: date, today: date, pay_due_days: int, pauses: Sequence[Tuple[date, date]], in_centre: bool) -> DuePart:
    """The part of a period that is unpaid, named by the term that runs from ``first`` (the first charged day of the period - or the day a debt was confirmed): «к оплате до D» while the term lasts (a student who is in the centre),
    else a debt with the days it is overdue (counted from the term, ``0`` when the term is 0 days: from the first day)."""
    term = term_day(first, pay_due_days, pauses)
    if in_centre and today <= term:
        return DuePart(segment_id, "period", unpaid, DUE, term, term=term, first=first)
    through = term if pay_due_days > 0 else first      # term 0: the first charged day is a debt without «просрочено» (K = 0), from the next day K = 1 (17.5)
    return DuePart(segment_id, "period", unpaid, DEBT, None, bl.overdue_days(through, today, pauses) if today > through else 0, term=term if pay_due_days > 0 else None, first=first)


def _renew(parts: List[DuePart], confirmed: Sequence[Tuple[date, int]], today: date, pay_due_days: int, pauses: Sequence[Tuple[date, date]]) -> List[DuePart]:
    """LEDGER-FREEZE Б2: the confirmed sums are the NEWEST part of the debt (a debt is paid from the oldest: what is left unpaid is what came last).  Newest confirmation first, each takes ``min(its sum, what is left of the
    debt of the periods)`` from the newest period parts back; the piece it takes is a new charge of the day of the confirmation: the same term and the same words as any period part (``_period_part``), for a student
    in the centre and for one who left alike (the confirmation was about a debt that stands).  The parts of an opening balance and of a package that is still going keep their own terms; the DEBT part of a package (a closed stay) takes the confirmed sum as a debt from the day of the line; the rest of the debt is as it was."""
    out = list(parts)
    for day, amount in sorted(confirmed, key=lambda c: c[0], reverse=True):
        left = amount
        for i in range(len(out) - 1, -1, -1):
            p = out[i]
            if left <= 0:
                break
            if p.unpaid <= 0 or p.confirmed_on is not None or not (p.kind == "period" or (p.kind == "package" and p.name == DEBT)):
                continue
            if p.opens is not None and p.opens > day:          # Д-1.5: a record lies on the periods that were there by its day (their first day BEFORE a pause is not after it)
                continue
            take = min(left, p.unpaid)
            left -= take
            if p.kind == "package":
                # Б2 for a package part (decision Р4, acceptance Б п. 3): the confirmed sum of a stay that is closed is a debt FROM THE DAY OF THE LINE - «просрочено» counts from that day (0 on the day), not from the lesson + 15 days
                lessons_taken = None if p.lessons is None else (p.lessons if take == p.unpaid else min(p.lessons, max(0, round(p.lessons * take / p.unpaid))))
                piece = replace(DuePart(p.segment_id, "package", take, DEBT, None, bl.overdue_days(day, today, pauses) if today > day else 0, lessons_taken, None, None, day), opens=p.opens)
                rest = replace(p, unpaid=p.unpaid - take, lessons=None if p.lessons is None else p.lessons - (lessons_taken or 0))
                out[i:i + 1] = ([rest] if rest.unpaid > 0 else []) + [piece]
                continue
            piece = replace(_period_part(p.segment_id, take, max(p.first or day, day), today, pay_due_days, pauses, True), confirmed_on=day, opens=p.opens)          # П6: the later of the two days: a record can only move the term away
            out[i:i + 1] = ([replace(p, unpaid=p.unpaid - take)] if p.unpaid - take > 0 else []) + [piece]
    return out


def merged_part(parts: Sequence[DuePart]) -> DuePart:
    """ONE part out of the parts of a period (``DueResult.parts_of``): the sum, the name «debt» when any of them is a debt (else «к оплате» with the nearest last day), the longest overdue."""
    (first, *rest) = parts
    if not rest:
        return first
    debts = [p for p in parts if p.name == DEBT]
    dues = [p for p in parts if p.name == DUE and p.due_until]
    return replace(first, unpaid=sum(p.unpaid for p in parts), name=DEBT if debts else DUE, due_until=None if debts else min((p.due_until for p in dues), default=None),
                   overdue_days=max((p.overdue_days for p in debts), default=0), term=min((p.term for p in parts if p.term), default=None), confirmed_on=None)


def _package_parts(lessons: List[Tuple[date, int, str]], closed: Dict[str, bool], today: date, limit: int, in_centre: bool) -> List[DuePart]:
    """The unpaid lessons of the packages by the sliding rule; the lessons of one package with one name make one part."""
    n = len(lessons)
    grouped: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for j, (day, cost, seg_id) in enumerate(lessons):
        window_end = day + timedelta(days=PACKAGE_DUE_MAX_DAYS)
        newer = n - 1 - j
        is_due = in_centre and not closed.get(seg_id, False) and newer < limit and today <= window_end
        name = DUE if is_due else DEBT
        slot = grouped.setdefault((seg_id, name), {"unpaid": 0, "n": 0, "oldest": day, "age": 0, "term": None})
        slot["unpaid"] += cost
        slot["n"] += 1
        if name == DEBT:
            # the day the lesson became a debt: 15 days after it, or the day of the lesson that pushed it out of the ``limit`` newest - the earlier one; K counts from there
            pushed_by = lessons[j + limit][0] - timedelta(days=1) if j + limit < n else None
            term = window_end if pushed_by is None else min(window_end, pushed_by)
            slot["age"] = max(slot["age"], max(0, (today - term).days))
            slot["term"] = term if slot["term"] is None else min(slot["term"], term)          # the last day of the term of the OLDEST lesson of the part: «срок был ...» of the statement row
    out: List[DuePart] = []
    for (seg_id, name), slot in grouped.items():
        out.append(DuePart(seg_id, "package", slot["unpaid"], name,
                           slot["oldest"] + timedelta(days=PACKAGE_DUE_MAX_DAYS) if name == DUE else None,
                           slot["age"] if name == DEBT else 0, slot["n"], None, slot["term"] if name == DEBT else None))
    return out


def _fit(parts: List[DuePart], debt: int) -> List[DuePart]:
    """The parts never add up to more than the account owes (``Ledger.debt`` is ``max(0, charged - credits)``): an excess comes off the newest «к оплате» parts first."""
    excess = sum(p.unpaid for p in parts) - debt
    if excess <= 0:
        return [p for p in parts if p.unpaid > 0]
    out = list(parts)
    for name in (DUE, DEBT):
        for i in range(len(out) - 1, -1, -1):
            if excess <= 0:
                break
            p = out[i]
            if p.name != name:
                continue
            cut = min(excess, p.unpaid)
            out[i] = replace(p, unpaid=p.unpaid - cut)
            excess -= cut
    return [p for p in out if p.unpaid > 0]
