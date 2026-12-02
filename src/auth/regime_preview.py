"""REGIME-PREVIEW А0 (02.12.2026): what the owner reads BEFORE he changes the way the centre counts the payments - who is touched, from which day, and for how much.

LESSONS 104 / 221: the window does not compare two accounts on a service day.  For every membership of the centre it runs the account TWICE - as it is now (``without``) and as it will be after the saving
(``history after``, the SAME function the saving uses: ``ledger_service.regime_history_after``) - on ONE day ``probe`` (the day of the switch + two periods, the same for both), and tells the PERIODS of
the new book: the first one that differs (its dates, its sum, «9 уроков из 13»), the next one, and what the old book would have charged from that day.  Every date is a border of a period of the book.
Students with the same outcome in one group are one row; the groups are made BEFORE any cut (the count of students never depends on the size of the list).

Pure of the schema: ``build_preview`` returns a dict that ``payments_schemas.RegimeImpact`` validates; ``journal_details`` is the same answer for the journal of the settings (names cut to 50 per row)."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from src.models.auth import Group, Student, StudentGroup

from . import billing_ledger as bl
from . import business_clock as bc
from . import ledger_service as ls
from . import money_whatif as mw
from . import payment_status as ps
from . import payments_views as pv
from . import payments_texts as tx
from .payments_files import person_name

PROBE_DAYS = 62                  # «the day of the switch + two periods» (a period is at most 31 days; a pause is added on top)
FORECAST_DAYS = 400              # how far the schedule is read to find the end of a package in progress
LIST_CAP = 200                   # the list of the students «not by the general rule» (the count is in ``special_total``)
JOURNAL_NAMES = 50               # names per row (and special rows) the journal keeps; the rest is a number
REASONS = ("no_price", "joined_today", "package_running", "pause", "prepaid", "override_price")      # the order of the chips and the precedence of the reasons

EMPTY_CENTRE_TEXT = "В центре ещё нет учеников и оплат — способ оплаты действует с начала учёта"
NOBODY_TEXT = "Способ оплаты не изменит деньги ни у одного ученика"
ALL_PACKAGES_TEXT = "У всех учеников идёт пакет — новый способ начнётся, когда он закончится"
CANCEL_TEXT = "Смена, сохранённая сегодня, отменяется — ни у кого ничего не изменится"


# ---------------------------------------------------------------------------------------------------------------- words


def mode_words(fields: Dict[str, Any]) -> str:
    """The way of counting in the words of the window («общий месяц с 15-го числа»)."""
    r = ls.regime_from_block(fields, date.min)
    if r.mode == bl.LESSONS:
        return f"пакет из {r.package_size} {tx.lessons_word(r.package_size)}"
    if r.anchor == ps.FIXED_DAY:
        return "общий месяц" if r.billing_day == 1 else f"общий месяц с {r.billing_day}-го числа"
    return "свой месяц у каждого ученика"


def unit_text(regime: bl.Regime) -> str:
    """What the number of a price means in a billing mode (the words of the settings)."""
    if regime.mode == bl.LESSONS:
        return f"за пакет из {regime.package_size} {tx.lessons_word(regime.package_size)}"
    if regime.anchor == ps.FIXED_DAY:
        return "за общий месяц" if regime.billing_day == 1 else f"за общий месяц с {regime.billing_day}-го числа"
    return "за месяц"


def _part_text(seg: bl.Segment) -> str:
    """The words of the book for an incomplete period; empty for a full one."""
    if seg.basis == "lessons" and seg.lessons_in_part is not None and seg.lessons_in_period is not None:
        return f"{seg.lessons_in_part} {tx.lessons_word(seg.lessons_in_part)} из {seg.lessons_in_period}"
    if seg.basis == "days":
        return f"{len(seg.days)} {tx.days_word(len(seg.days))} из {seg.nominal_days}"
    return ""


def _ddmm_range(first: Optional[date], last: Optional[date]) -> str:
    if first is None:
        return ""
    return tx.ddmm(first) if last is None or first == last else f"{tx.ddmm(first)}–{tx.ddmm(last)}"


# ---------------------------------------------------------------------------------------------------------------- the facts of one membership


def _first(seg: bl.Segment) -> date:
    """The first day of the period of the student: a cell of the shared month is entered on the first day of HIS part; a personal period begins on its own border."""
    return seg.days[0] if seg.by_cell and seg.days else seg.period_start


def _last(seg: bl.Segment) -> date:
    return seg.days[-1] if seg.days else seg.period_end


def _key(seg: bl.Segment) -> Tuple[date, date, int]:
    return _first(seg), _last(seg), seg.amount


def _half_up(price: int, size: int) -> Optional[int]:
    return (2 * price + size) // (2 * size) if size else None


@dataclass
class _Fact:
    membership_id: str
    student_id: Any
    student_name: str
    group_id: str
    group_name: str
    switch_on: Optional[date] = None
    forecast: bool = False
    reason: Optional[str] = None
    without: Optional[Dict[str, Any]] = None
    first: Optional[Dict[str, Any]] = None
    nxt: Optional[Dict[str, Any]] = None
    per_before: Optional[int] = None
    per_after: Optional[int] = None
    package_from: Optional[str] = None
    paid_before: Optional[date] = None
    paid_after: Optional[date] = None
    advance_after: Optional[int] = None
    basis: Optional[str] = None
    full_first: bool = False


@dataclass
class _Outcome:
    fact: Optional[_Fact] = None
    status: str = "none"                 # none (nothing happens to him) | unchanged (he switches, his periods and sums are the same) | changed
    already_on_new: bool = False
    running: bool = False                # a package is in progress: the new way begins when it is finished


def _pieces(inp: bl.LedgerInput, windows_new: Sequence, windows_old: Sequence, today: date, today_entry: bool):
    """For every open or later-closing piece of the stay: the first day of the new way (``date.max`` = never until the package is finished), and the day it acts for HIM in the old history.
    ``(ons, running, already, old_regime_before)``: the days, a package in progress, the new way already acts for somebody today, the regime that acted for him before the switch."""
    _, _, _, pauses, spans, _ = bl._pieces_of(inp)
    priced = sorted(c.day for c in bl.held_lessons(inp) if bl.lesson_price(inp, c.day).amount is not None)
    ons: List[Tuple[date, Sequence[date]]] = []
    running_old: Optional[Sequence[date]] = None
    already = False
    new_key = ls.regime_key(windows_new[-1][0])
    for first, last in spans:
        check = bl._fresh_stay_check(inp.stays, first)
        if not today_entry:
            continue
        starts_old = bl._window_starts(windows_old, first, priced, pauses, check)
        if ls.regime_key(windows_old[max(i for i, d in enumerate(starts_old) if d <= today)][0]) == new_key:
            already = True
        day = bl._window_starts(windows_new, first, priced, pauses, check)[-1]
        if day == date.max:
            running_old = starts_old
        elif last is None or day <= last:
            ons.append((day, starts_old))
    return ons, running_old, already, spans, pauses


def _old_regime(windows_old: Sequence, starts_old: Sequence[date], before: date) -> bl.Regime:
    """The regime of the OLD history that acted for the piece on the day ``before`` (a window acts from the start the history gives HIM, not from its date)."""
    return windows_old[max(i for i, d in enumerate(starts_old) if d <= before)][0]


def _analyse(inp: bl.LedgerInput, new_regimes: Sequence[bl.Regime], today: date, has_today_entry: bool, replaced: bool, student_name: str, group_id: str, group_name: str,
             membership_id: str, student_id: Any) -> _Outcome:
    windows_new, windows_old = bl.regime_windows(new_regimes), bl.regime_windows(inp.regimes)
    new_reg = windows_new[-1][0]
    ons, running_old, already, spans, pauses = _pieces(inp, windows_new, windows_old, today, has_today_entry)
    out = _Outcome(already_on_new=already)
    on = max((d for d, _ in ons), default=None)
    starts_old = next((s for d, s in ons if d == on), None) if on else running_old
    running = on is None and running_old is not None
    out.running = running
    # a package in progress: the end of it by the schedule is the forecast of the switch (the lessons not held yet count as held)
    fc_on: Optional[date] = None
    if running:
        big, _planned = mw.forecast_input(inp, today, today + timedelta(days=FORECAST_DAYS))
        priced = sorted(c.day for c in bl.held_lessons(big) if bl.lesson_price(big, c.day).amount is not None)
        days = [bl._window_starts(windows_new, first, priced, pauses, bl._fresh_stay_check(inp.stays, first))[-1] for first, last in spans if last is None]
        days = [d for d in days if d != date.max]
        fc_on = max(days, default=None)
    switch_on = on or fc_on
    has_switch = has_today_entry and (on is not None or running)
    probe = (switch_on or today) + timedelta(days=PROBE_DAYS + sum((b - a).days + 1 for a, b in pauses))
    old_reg = _old_regime(windows_old, starts_old, (switch_on or today) - timedelta(days=1)) if starts_old else windows_old[-1][0]
    uses_packages = any(r.mode == bl.LESSONS for r in (*inp.regimes, *new_regimes))
    base = replace(mw.forecast_input(inp, today, probe)[0] if uses_packages else inp, today=probe)
    new_pkg = new_reg.mode == bl.LESSONS
    ledger_old = bl.run_ledger(base)
    ledger_new = None if new_pkg else bl.run_ledger(replace(base, regimes=tuple(new_regimes)))
    periods_old = sorted((s for s in ledger_old.segments if s.kind == "period"), key=lambda s: (_first(s), s.period_start))
    periods_new = sorted((s for s in ledger_new.segments if s.kind == "period"), key=lambda s: (_first(s), s.period_start)) if ledger_new else []

    price_ref = switch_on or today
    price = inp.price_at(price_ref)
    if price.amount is None and inp.first_priced_day(price_ref) is not None:
        price = inp.price_at(inp.first_priced_day(price_ref))
    amount = price.amount
    meaning = bool(amount) and (old_reg.mode != new_reg.mode or (old_reg.mode == bl.LESSONS and ls.regime_key(old_reg) != ls.regime_key(new_reg)))
    fact = _Fact(str(membership_id), student_id, student_name, str(group_id), group_name, switch_on=switch_on, forecast=running and fc_on is not None)

    differing: Optional[int] = None
    if periods_new and (has_switch or not has_today_entry) and (switch_on is not None or not has_today_entry):
        keys_old = {_key(s) for s in periods_old}
        # a cancel of today's saving: the version never began for anybody, so what it would have given later is not «changed»; only a period already begun (a student who came after it) is recalculated
        differing = next((i for i, s in enumerate(periods_new) if _key(s) not in keys_old and (has_today_entry or _first(s) <= today)), None)
    if differing is not None:
        seg = periods_new[differing]
        fact.switch_on = _first(seg)
        fact.first = {"from": _first(seg), "to": _last(seg), "amount": seg.amount, "part_text": _part_text(seg)}
        fact.basis, fact.full_first = seg.basis, seg.basis == "full"
        after = periods_new[differing + 1] if differing + 1 < len(periods_new) else None
        fact.nxt = {"from": _first(after), "amount": after.amount, "unit_text": unit_text(new_reg)} if after else None
        old_seg = next((s for s in periods_old if _first(s) <= fact.switch_on <= _last(s)), None) or next((s for s in periods_old if _first(s) >= fact.switch_on), None)
        if old_seg is not None and old_reg.mode != bl.LESSONS:
            later = next((s for s in periods_old if _first(s) > _last(old_seg)), None)
            fact.without = {"from": _first(old_seg), "to": _last(old_seg), "amount": old_seg.amount,
                            "next_charge_on": _first(later) if later else _last(old_seg) + timedelta(days=1)}
    # the price of a lesson: only when the KIND of the way changes or the size of a package (the same rule as before)
    if has_switch and amount and (old_reg.mode != new_reg.mode or (old_reg.mode == bl.LESSONS and new_pkg and old_reg.package_size != new_reg.package_size)):
        size_before = old_reg.package_size if old_reg.mode == bl.LESSONS else _lessons_of(base, next((s for s in periods_old if _first(s) <= (switch_on or today) <= _last(s)), None))
        size_after = new_reg.package_size if new_pkg else _lessons_of(base, next((s for s in periods_new[differing or 0:] if s.basis == "full"), None))
        fact.per_before, fact.per_after = _half_up(amount, size_before or 0), _half_up(amount, size_after or 0)
    if new_pkg and switch_on is not None and not running:
        fact.package_from = f"с первого урока после {tx.ddmm(switch_on - timedelta(days=1))}"

    if not has_switch and differing is None:
        return out
    if differing is None and not (meaning or amount is None):
        out.status = "unchanged"
        return out
    out.status, out.fact = "changed", fact
    if ledger_new is not None and ledger_old.mode != bl.LESSONS and ledger_new.mode != bl.LESSONS and fact.first:
        fact.paid_before, fact.paid_after = pv.cover_day(ledger_old), pv.cover_day(ledger_new)
    if replaced and differing is not None and fact.first["from"] <= today:
        fact.reason = "joined_today"
    elif amount is None:
        fact.reason = "no_price"
    elif running and (meaning or differing is not None):
        fact.reason = "package_running"
    elif fact.first and _pause_touches(inp, fact, periods_old):
        fact.reason = "pause"
    elif fact.paid_before and fact.switch_on and fact.paid_before > fact.switch_on:
        fact.reason = "prepaid"
        fact.advance_after = _advance(ledger_new)
    elif price.source == "override":
        fact.reason = "override_price"
    if fact.reason == "no_price":
        fact.without = fact.first = fact.nxt = None
    if running and fact.reason is None:
        out.status, out.fact = "unchanged", None                    # a package in progress and the meaning of the price is the same: only counted (``pending_package_students``)
    return out


def _lessons_of(inp: bl.LedgerInput, seg: Optional[bl.Segment]) -> Optional[int]:
    """The lessons of a FULL period by the schedule (the denominator of the price of a lesson)."""
    if seg is None:
        return None
    pattern = inp.pattern_days or inp.lesson_days
    return len(pattern(seg.period_start, seg.period_end)) or None


def _advance(ledger: bl.Ledger) -> int:
    """The money of the student that lies beyond the last day the new book has paid in full (the money paid minus the periods through that day inclusive): the part paid ahead of the next period (``cover_ahead``).  It is kept, it is not lost."""
    return ledger.cover_ahead[1] if ledger.cover_ahead is not None else 0


def _pause_touches(inp: bl.LedgerInput, fact: _Fact, periods_old: Sequence[bl.Segment]) -> bool:
    """A pause lies inside the period that ends before the switch, or inside the first period of the new way: it moved a border of the book."""
    real = bl._merge_pauses(inp.pauses)
    if not real or not fact.first:
        return False
    before = [s for s in periods_old if _last(s) < fact.switch_on]
    lo = _first(before[-1]) if before else fact.switch_on - timedelta(days=31)
    hi = fact.first["to"]
    return any(a <= hi and b >= lo for a, b in real)


# ---------------------------------------------------------------------------------------------------------------- the answer


def _row_key(f: _Fact) -> Tuple:
    return (f.switch_on, f.group_id, tuple(sorted((f.without or {}).items(), key=str)), tuple(sorted((f.first or {}).items(), key=str)), tuple(sorted((f.nxt or {}).items(), key=str)),
            f.per_before, f.per_after, f.package_from)


def _closed_today(loader: ls.LedgerLoader, today: date) -> List[Any]:
    """The closed memberships that were closed TODAY or later (a stay that ends after the day the version of today began): their book is recounted by a replacement or a cancel of today's saving (А1, А2)."""
    since = bc.business_wall_to_utc(datetime.combine(today, datetime.min.time()))
    rows = (loader.db.query(StudentGroup.id).join(Student, Student.id == StudentGroup.student_id).join(Group, Group.id == StudentGroup.group_id)
            .filter(Student.org_id == loader.org_id, Group.org_id == loader.org_id, StudentGroup.is_active.is_(False), StudentGroup.left_at >= since))
    return [r[0] for r in rows.all()]


def _plural_students(n: int) -> str:
    return tx.plural(n, "ученик", "ученика", "учеников")


def build_preview(loader: ls.LedgerLoader, *, today: date, history: List[Dict[str, Any]], replaced: Optional[Dict[str, Any]], cancelled: bool, centre_is_empty: Callable[[], bool]) -> Dict[str, Any]:
    """The answer of the window «Изменить способ оплаты?» (a dict for ``payments_schemas.RegimeImpact``).

    ``history`` is the billing history AFTER the saving (``ledger_service.regime_history_after``), ``replaced`` / ``cancelled`` say what happens to a version saved today (А1).  The loader is the one of the
    business day; its facts are read once; the account of a membership is run twice (``_analyse``)."""
    new_regimes = ls.parse_regimes({"billing_history": history})
    new_reg = new_regimes[-1]
    summary: Dict[str, Any] = {
        "students_affected": 0, "unchanged_students": 0, "already_on_new_students": 0, "first_switch": None, "latest_switch": None, "all_pay_from": None, "all_pay_day": None, "partial_basis": "none",
        "per_lesson_changes": False, "computed_on": today, "pending_package_students": 0, "no_forecast_students": 0, "replaces_today": mode_words(replaced) if replaced else None,
        "cancel_today": cancelled, "empty_reason": None, "text": "", "sections": [], "special": [], "special_total": 0, "special_truncated": False,
    }
    ids = loader.select(scope="tracked")
    if replaced is not None:
        ids += _closed_today(loader, today)             # a student who came after the first saving and left the same day: his closed stay is recounted too
    if not ids and centre_is_empty():                  # asked only when nobody is tracked: a live membership means the centre is not empty
        summary.update(empty_reason="empty_centre", text=EMPTY_CENTRE_TEXT)
        return summary
    has_today_entry = not cancelled and new_regimes[-1].effective_from == today and new_regimes[-1].defer and len(new_regimes) > 1
    loader.load_facts(ids)
    facts: List[_Fact] = []
    unchanged: Set[Any] = set()
    already: Set[Any] = set()
    pending: Set[Any] = set()
    for mid in ids:
        if mid not in loader.members:
            continue
        membership, student, group, _teacher = loader.members[mid]
        outcome = _analyse(loader.build_input(mid), new_regimes, today, has_today_entry, replaced is not None, person_name(student.last_name, student.first_name) or "—", group.id, group.name or "—", mid, student.id)
        if outcome.already_on_new:
            already.add(student.id)
        if outcome.running:
            pending.add(student.id)
        if outcome.status == "unchanged":
            unchanged.add(student.id)
        elif outcome.fact is not None:
            facts.append(outcome.fact)
    affected = {f.student_id for f in facts}
    summary["students_affected"] = len(affected)
    summary["unchanged_students"] = len(unchanged - affected)
    summary["already_on_new_students"] = 0 if cancelled else len(already)
    summary["pending_package_students"] = len(pending)
    summary["no_forecast_students"] = len({f.student_id for f in facts if f.reason == "package_running" and f.switch_on is None})

    general = [f for f in facts if f.reason is None]
    special = sorted((f for f in facts if f.reason is not None), key=lambda f: (REASONS.index(f.reason), f.student_name.casefold(), f.group_name))
    by_day: Dict[Optional[date], Dict[Tuple, List[_Fact]]] = {}
    for f in general:
        by_day.setdefault(f.switch_on, {}).setdefault(_row_key(f), []).append(f)
    sections = []
    for day in sorted(by_day, key=lambda d: (d is None, d)):
        rows = []
        for members in by_day[day].values():
            head = members[0]
            rows.append({"group_id": head.group_id, "group_name": head.group_name, "students": len({m.student_id for m in members}), "student_names": sorted((m.student_name for m in members), key=str.casefold),
                         "without": head.without, "after_first": head.first, "after_next": head.nxt, "per_lesson_before": head.per_before, "per_lesson_after": head.per_after, "package_from": head.package_from})
        rows.sort(key=lambda r: (r["group_name"].casefold(), -r["students"]))
        sections.append({"switch_on": day, "students": len({m.student_id for ms in by_day[day].values() for m in ms}), "rows": rows})
    summary["sections"] = sections
    summary["special_total"] = len(special)
    summary["special_truncated"] = len(special) > LIST_CAP
    summary["special"] = [{"membership_id": f.membership_id, "student_name": f.student_name, "group_name": f.group_name, "reason": f.reason, "switch_on": f.switch_on, "switch_is_forecast": f.forecast,
                           "without": f.without, "after_first": f.first, "after_next": f.nxt, "per_lesson_before": f.per_before, "per_lesson_after": f.per_after, "package_from": f.package_from,
                           "paid_until_before": f.paid_before if f.reason == "prepaid" else None, "paid_until_after": f.paid_after if f.reason == "prepaid" else None,
                           "advance_after": f.advance_after} for f in special[:LIST_CAP]]
    days = [f.switch_on for f in facts if f.switch_on is not None]
    summary["first_switch"], summary["latest_switch"] = (min(days), max(days)) if days else (None, None)
    summary["per_lesson_changes"] = any(f.per_before is not None and f.per_after is not None and f.per_before != f.per_after for f in facts)
    bases = {f.basis for f in facts if f.basis in ("lessons", "days")}
    summary["partial_basis"] = "mixed" if len(bases) == 2 else (bases.pop() if bases else "none")
    if new_reg.mode == bl.CALENDAR and new_reg.anchor == ps.FIXED_DAY and not pending:
        pays = [(f.first["from"] if f.full_first else (f.nxt or {}).get("from")) for f in facts if f.first]
        pays = [d for d in pays if d is not None]
        if pays:
            summary["all_pay_from"], summary["all_pay_day"] = max(pays), new_reg.billing_day
    packages_only = (bool(facts) and all(f.reason == "package_running" for f in facts)) or (not facts and bool(pending))
    summary["empty_reason"] = "all_packages_running" if packages_only else (None if facts else "nobody_changes")
    summary["text"] = _header(summary, cancelled)
    return summary


def _header(s: Dict[str, Any], cancelled: bool) -> str:
    """The sentence over the window: who, when, and from which day everybody pays on the same day (no sums, no «полная цена»)."""
    n = s["students_affected"]
    if s["empty_reason"] == "all_packages_running":
        return ALL_PACKAGES_TEXT
    if not n:
        return CANCEL_TEXT if cancelled else NOBODY_TEXT
    first, last = s["first_switch"], s["latest_switch"]
    span = "" if first is None else f", {tx.ddmm(first)}" if first == last else f", {tx.ddmm(first)}–{tx.ddmm(last)}"
    text = f"Смена коснётся {n} {_plural_students(n)}{span}."
    if s["all_pay_from"] is not None:
        text += f" С {s['all_pay_from'].strftime('%d.%m.%Y')} все платят {s['all_pay_day']}-го числа."
    return text


def journal_details(preview: Dict[str, Any]) -> Dict[str, Any]:
    """The journal keeps the same summary, the sections (names: up to ``JOURNAL_NAMES`` per row and the number of the rest) and the first ``JOURNAL_NAMES`` special rows with ``special_total``.
    ``preview`` is the answer already turned into plain JSON (``RegimeImpact.model_dump(mode="json", by_alias=True)``)."""
    out = {k: v for k, v in preview.items() if k not in ("sections", "special")}
    out["sections"] = [{**sec, "rows": [{**row, "student_names": row["student_names"][:JOURNAL_NAMES], "names_more": max(0, len(row["student_names"]) - JOURNAL_NAMES)} for row in sec["rows"]]} for sec in preview["sections"]]
    out["special"] = preview["special"][:JOURNAL_NAMES]
    return out
