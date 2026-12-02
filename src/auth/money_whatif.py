"""Money-1 B3: «было → станет» of ONE student in sums and lessons - the same words for the window of a price, of the billing mode and of the day of the shared month.

A window does not decide anything: it takes two ledgers of the SAME student on the SAME day (what the account says now and what it would say after the change) - from the one function of the account
(``billing_ledger.run_ledger``, LESSONS 104) - and says what differs: the debt, the advance, «оплачено до» (calendar modes), the paid lessons of a package.  The sentence is written here, once, so
that the screen shows it verbatim (LESSONS 109: the dictionary of the money words)."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from . import billing_ledger as bl
from . import payments_texts as tx
from .pay_upcoming import PROBE_DAYS


def _ddmm(day: Optional[date]) -> str:
    return tx.ddmm(day) if day else "—"             # R3 money R-5: a student who never paid has no «оплачено до»: «— → 24.10», not «нет → 24.10»


def lessons_of(ledger: bl.Ledger) -> Optional[Dict[str, int]]:
    """The package view of an account: how many lessons are paid, how many are used, how many are left (``None`` for the calendar modes)."""
    view = ledger.lessons
    if view is None:
        return None
    return {"covered": view.covered, "used": view.used, "left": view.left, "package_size": view.package_size}


def snapshot(ledger: bl.Ledger) -> Dict[str, Any]:
    package = ledger.mode == bl.LESSONS
    return {"charged": ledger.charged, "debt": ledger.debt, "advance": ledger.advance, "paid_until": None if package else ledger.covered_through,      # a package has no date (Д2 of the walk of 06.11)
            "covered_by": ledger.covered_by, "lessons": lessons_of(ledger), "package": package}


def changed(before: Dict[str, Any], after: Dict[str, Any]) -> bool:
    return any(before[key] != after[key] for key in ("debt", "advance", "paid_until", "lessons"))


def parts_of(before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    """The pieces of the sentence: only what differs, in the order the owner reads money (debt, advance, paid until, lessons)."""
    parts: List[str] = []
    if before["debt"] != after["debt"]:
        parts.append(f"неоплаченная сумма {tx.money(before['debt'])} → {tx.money(after['debt'])}")
    if before["advance"] != after["advance"]:
        parts.append(f"аванс {tx.money(before['advance'])} → {tx.money(after['advance'])}")
    if before["paid_until"] != after["paid_until"] and not after.get("package"):
        word = tx.cover_words(after.get("covered_by") or before.get("covered_by")).lower()      # PAY-TAILS Б5.4: the word of what covers the day («оплачено до» / «прощено до» / «оплата не нужна до»)
        parts.append(f"{word} {_ddmm(before['paid_until'])} → {_ddmm(after['paid_until'])}")
    lb, la = before["lessons"], after["lessons"]
    if after.get("package") and not before.get("package") and la is not None:
        parts.append(f"осталось уроков: {la['left']}")                           # a calendar account becomes a package: no date, the lessons that are left
    elif lb is not None and la is not None:
        if lb["covered"] != la["covered"]:
            parts.append(f"оплачено уроков {lb['covered']} → {la['covered']}")
        if lb["left"] != la["left"]:
            parts.append(f"осталось уроков {lb['left']} → {la['left']}")
    return parts


def forecast_input(inp: bl.LedgerInput, today: date, horizon: date) -> Tuple[bl.LedgerInput, int]:
    """Walk Д2 (06.11): the lessons the group has NOT held yet are planned: for a window that looks ahead the scheduled lessons of the stay count as held (a package is charged at the first of them).
    The same input is used for «было» and «станет».  Returns the input and the number of forecast lessons added."""
    have = {c.day for c in inp.counted_lessons}
    days = [d for d in inp.lesson_days(today, horizon) if d not in have and any(st.first <= d and (st.last is None or d <= st.last) for st in inp.stays)]
    extra = tuple(bl.CountedLesson(d, f"forecast:{d.isoformat()}", bl.PLANNED) for d in days)      # a planned lesson is after every moment of a saving: it never says «the package has begun» (правка 3, А1)
    return replace(inp, counted_lessons=tuple(sorted(tuple(inp.counted_lessons) + extra, key=lambda c: c.day))), len(days)


def next_period(inp_old: bl.LedgerInput, inp_new: bl.LedgerInput, reach: date, today: Optional[date] = None) -> Optional[Dict[str, Any]]:
    """Money-1 R3 №4: the FIRST period (cell) of the student that begins on or after ``reach`` and is priced differently, when it begins AFTER ``reach`` (one that begins on it is already in the account of that day) - the first one the change prices differently - as ``{period_from, period_to, amount_before,
    amount_after, difference}``, or ``None`` (no such period, the same sum).  A student on PACKAGES gets the same answer from ``_next_package`` (A5, with ``package: True``).  The ledgers are read at a later day so that the period has BEGUN and is generated even for a student
    who has paid exactly up to ``reach`` (a period that is not yet begun and not paid for is not built).  ``today``: the REAL today (the inputs are read at ``reach``): the lessons of a package are forecast from it (A5)."""
    probe = reach + timedelta(days=PROBE_DAYS)
    if bl.regime_at(inp_new.regimes, probe).mode == bl.LESSONS:
        return _next_package(inp_old, inp_new, reach, probe, today or inp_old.today)
    led_old, led_new = bl.run_ledger(replace(inp_old, today=probe)), bl.run_ledger(replace(inp_new, today=probe))
    if led_new.mode == bl.LESSONS:
        return None

    def starts(led: bl.Ledger) -> Dict[date, bl.Segment]:
        return {s.period_start: s for s in led.segments if s.kind == "period" and (s.days[0] if s.days else s.period_start) >= reach}

    new_by, old_by = starts(led_new), starts(led_old)
    for start in sorted(new_by):
        seg_new, seg_old = new_by[start], old_by.get(start)
        if seg_old is None or seg_old.unpriced or seg_new.unpriced:
            continue
        if seg_old.amount == seg_new.amount:
            return None                   # the FIRST period he will be charged for costs the same: nothing to say
        if (seg_new.days[0] if seg_new.days else seg_new.period_start) == reach:
            return None                   # it begins ON ``reach``: it is already in the debt / the advance of that day (the next ones are the same story, not a second «first affected period»)
        return {"period_from": seg_new.period_start, "period_to": seg_new.period_end, "amount_before": seg_old.amount, "amount_after": seg_new.amount,
                "difference": seg_new.amount - seg_old.amount}
    return None


def _next_package(inp_old: bl.LedgerInput, inp_new: bl.LedgerInput, reach: date, probe: date, today: date) -> Optional[Dict[str, Any]]:
    """REGIME-PREVIEW А5 (П-8): the same question for a student on PACKAGES - the first package whose first lesson is on or after ``reach`` and whose price differs.  A package that has begun before ``reach`` keeps the price of its first
    lesson (Q2), the next one is priced by the new price: the lessons the group has not held yet count as held (``forecast_input``) FROM THE REAL TODAY (not from ``reach``: the lessons between today and the day of the price belong to the packages before it), the same for both
    books.  The dates are a FORECAST by the schedule (the sentence says «≈»)."""
    led_old = bl.run_ledger(replace(forecast_input(inp_old, today, probe)[0], today=probe))
    led_new = bl.run_ledger(replace(forecast_input(inp_new, today, probe)[0], today=probe))
    old_by = {s.package_no: s for s in led_old.segments if s.kind == "package"}
    for seg in sorted((s for s in led_new.segments if s.kind == "package"), key=lambda s: s.package_no or 0):
        if seg.period_start < reach:
            continue                       # begun before ``reach``: it keeps the price of its first lesson (Q2)
        before = old_by.get(seg.package_no)
        if before is None or before.price.amount is None or seg.price.amount is None or before.price.amount == seg.price.amount:
            return None                    # the FIRST package of the new price costs the same: nothing to say
        return {"period_from": seg.period_start, "period_to": seg.period_end, "amount_before": before.price.amount, "amount_after": seg.price.amount,
                "difference": seg.price.amount - before.price.amount, "package": True}
    return None


def next_period_part(next_period: Optional[Dict[str, Any]]) -> Optional[str]:
    """Money-1 R3 №4: the first period of the student that BEGINS after the day the change reaches him - «следующий период с 05.12: 300 000 → 400 000 сум (+100 000)».  A student who pays
    in time shows no difference in his account on the day of the price, but the next period costs another sum: the window must say it."""
    if not next_period:
        return None
    if next_period.get("package"):
        return f"следующий пакет: {tx.num(next_period['amount_before'])} → {tx.money(next_period['amount_after'])} (≈ с {tx.ddmm(next_period['period_from'])})"
    sign = "+" if next_period["difference"] > 0 else "−"
    return (f"следующий период с {tx.ddmm(next_period['period_from'])}: {tx.num(next_period['amount_before'])} → {tx.money(next_period['amount_after'])} "
            f"({sign}{tx.num(abs(next_period['difference']))})")


def sentence(name: str, before: Dict[str, Any], after: Dict[str, Any], *, on: Optional[date] = None, next_period: Optional[Dict[str, Any]] = None) -> str:
    """``Имя (на 01.12): неоплаченная сумма … → …``: the day the accounts are read on is told (R3 money R-5: «неоплаченная сумма 400 000 → 500 000» without a day reads as today's sum)."""
    parts = parts_of(before, after)
    extra = next_period_part(next_period)
    if extra:
        parts.append(extra)
    head = f"{name} (на {tx.ddmm(on)})" if on else name
    return f"{head}: " + "; ".join(parts) if parts else f"{head}: деньги не изменятся"


def item(membership_id: Any, name: str, before: Dict[str, Any], after: Dict[str, Any], *, has_money: bool, on: Optional[date] = None,
         next_period: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One student of a window: the numbers before / after and the sentence."""
    return {
        "membership_id": str(membership_id), "student_name": name,
        "debt_before": before["debt"], "debt_after": after["debt"], "advance_before": before["advance"], "advance_after": after["advance"],
        "paid_until_before": before["paid_until"], "paid_until_after": after["paid_until"], "has_money": has_money,
        "charged_before": before["charged"], "charged_after": after["charged"],
        "lessons_before": before["lessons"], "lessons_after": after["lessons"],
        "next_period": next_period,
        "text": sentence(name, before, after, on=on, next_period=next_period),
    }


def summary_text(count: int, debt_delta: int, advance_delta: int, days_lost: int, lessons_lost: int = 0, next_count: int = 0, next_delta: int = 0) -> str:
    """The line over the list of a window: how many students move and by how much (the worst figures, not a sum of different things)."""
    if not count:
        return "Деньги учеников не изменятся"
    word = tx.plural(count, "ученика", "учеников", "учеников")
    bits = []
    if debt_delta:
        bits.append(f"неоплаченная сумма вырастет на {tx.money(debt_delta)}")
    if advance_delta:
        bits.append(f"аванс уменьшится на {tx.money(-advance_delta)}")
    if days_lost:
        bits.append(f"оплаченных дней станет меньше на {days_lost}")
    if lessons_lost:
        bits.append(f"оплаченных уроков станет меньше на {lessons_lost}")
    if next_count:
        who = tx.plural(next_count, "ученика", "учеников", "учеников")
        bits.append(f"следующий период или пакет {'дороже' if next_delta > 0 else 'дешевле'} на {tx.money(abs(next_delta))} у {next_count} {who}")
    tail = ": " + ", ".join(bits) if bits else ""
    return f"Изменится у {count} {word}{tail}"
