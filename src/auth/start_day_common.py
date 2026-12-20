"""The parts that «Начало занятий группы» (ALGO-95) and «Исправить „Оплату с“» (ALGO-101) say in ONE way: the refusal form, the short dates, the refusal of a closed sheet, and the block «было → станет» by month.

Both windows answer ``{dryRun, date, datesText, money: [{title, rows, notes}], issued, savedText}``; the rows of ``money`` are built here and nowhere else (LESSONS 104, 143)."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from uuid import UUID

from src.models.auth import Student

from . import payments_texts as tx
from . import recalc_issued as ri
from .closed_period import ClosedMonth
from .ops_rules import OpsError, conflict

SHEET_LINK_TEXT = "Открыть ведомость"


def dm(day: date) -> str:
    return tx.ddmm(day)


def dmy(day: date) -> str:
    return f"{day.day:02d}.{day.month:02d}.{day.year}"


def wd(day: date) -> str:
    return f"{tx.WEEKDAYS[day.weekday()]} {dm(day)}"


def refuse(code: str, message: str, link: Optional[Dict[str, str]] = None) -> OpsError:
    """409 ``{code, message, link}``: the screen shows any 409 with a ``code`` and a ``message`` as a refusal (contract 3v.4)."""
    return conflict(code, message, link=link)


def sheet_refusal(code: str, closed: ClosedMonth) -> OpsError:
    """The saved sheet of a CLOSED month would change: the one refusal of both windows (the link opens the sheet of the month)."""
    return refuse(code, f"Нельзя: ведомость зарплаты за {tx.MONTHS_NOMINATIVE[closed.month.month - 1]} уже закрыта и изменилась бы. Откройте месяц заново",
                  {"text": SHEET_LINK_TEXT, "href": f"/owner/payroll?month={closed.label}"})


def month_sums(world: Optional[ri.MoneyWorld], kinds: Tuple[str, ...] = ("period",), begun_only: bool = False) -> Dict[date, int]:
    """What the account of a participation charges by month: the sum of the pieces (``kinds``) whose period begins in the month (``begun_only``: a period that has not begun - the next month a spare money is laid on - is not a charge)."""
    out: Dict[date, int] = {}
    if world is not None and world.ledger is not None:
        for seg in world.ledger.segments:
            if seg.kind in kinds and (seg.begun or not begun_only):
                month = seg.period_start.replace(day=1)
                out[month] = out.get(month, 0) + int(seg.amount)
    return out


def month_deltas(was: Mapping[str, ri.MoneyWorld], now: Mapping[str, ri.MoneyWorld], kinds: Tuple[str, ...] = ("period",), begun_only: bool = False) -> Dict[date, Dict[str, Tuple[int, int]]]:
    """``{month: {membership id: (was, will)}}`` for every participation whose month sum moved."""
    deltas: Dict[date, Dict[str, Tuple[int, int]]] = {}
    for mid, before in was.items():
        a, b = month_sums(before, kinds, begun_only), month_sums(now.get(mid), kinds, begun_only)
        for month in sorted(set(a) | set(b)):
            if a.get(month, 0) != b.get(month, 0):
                deltas.setdefault(month, {})[mid] = (a.get(month, 0), b.get(month, 0))
    return deltas


def names_of(db: Any, was: Mapping[str, ri.MoneyWorld]) -> Dict[str, str]:
    """``{student id: «Фамилия Имя»}`` of the participations."""
    if not was:
        return {}
    return {str(s.id): " ".join(p for p in (s.last_name, s.first_name) if p) for s in db.query(Student).filter(Student.id.in_([UUID(w.student_id) for w in was.values()])).all()}


def month_blocks(db: Any, was: Mapping[str, ri.MoneyWorld], deltas: Dict[date, Dict[str, Tuple[int, int]]], quiet: Optional[Dict[date, Dict[date, int]]] = None) -> List[Dict[str, Any]]:
    """«было → станет» per month (one block per month): equal pairs are one row «у 11 учеников»; ``quiet`` (``{month: {first day: students}}``) - who is not touched but pays later is a note."""
    quiet = quiet or {}
    names = names_of(db, was)
    blocks = []
    for month in sorted(set(deltas) | set(quiet)):
        groups: Dict[Tuple[int, int], List[str]] = {}
        for mid, pair in deltas.get(month, {}).items():
            groups.setdefault(pair, []).append(names.get(was[mid].student_id, "—"))
        rows = []
        for (a, b), who in groups.items():
            label = who[0] if len(who) == 1 else f"у {len(who)} {tx.plural(len(who), 'ученика', 'учеников', 'учеников')}"
            rows.append({"label": label, "was": a, "will": b, "_n": len(who)})
        rows.sort(key=lambda r: (-r["_n"] if r["_n"] > 1 else 1, r["label"]))
        for r in rows:
            del r["_n"]
        notes = [f"У {n} {tx.plural(n, 'ученика', 'учеников', 'учеников')}" + " сумма не изменится: они платят с " + dm(day) for day, n in sorted(quiet.get(month, {}).items())]
        blocks.append({"title": f"Сумма за {tx.MONTHS_NOMINATIVE[month.month - 1]}:", "rows": rows, "notes": notes})
    return blocks
