"""REGIME-PREVIEW А0 (02.12.2026): what the owner reads BEFORE he changes the way the centre counts the payments - who is touched, from which day, and for how much.

LESSONS 104 / 221: the window does not compare two accounts on a service day.  For every membership of the centre it runs the account TWICE - as it is now (``without``) and as it will be after the saving
(``history after``, the SAME function the saving uses: ``ledger_service.regime_history_after``) - on ONE day ``probe`` (the day of the switch + two periods, the same for both), and tells the PERIODS of
the new book: the first one that differs (its dates, its sum, «9 уроков из 13»), the next one, and what the old book would have charged from that day.  Every date is a border of a period of the book.
Students with the same outcome in one group are one row; the groups are made BEFORE any cut (the count of students never depends on the size of the list).
The days a new way begins for a piece of the stay are asked of ``billing_ledger.regime_starts`` - the one function of the book (no copy of its core lives here).

The module reads the facts through the loader (the memberships closed today too); it writes nothing.  ``build_preview`` returns a dict that ``payments_schemas.RegimeImpact`` validates; ``journal_details`` is
the same answer for the journal of the settings (names cut to 50 per row)."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from src.models.auth import Group, GroupAttendance, Student, StudentGroup

from . import billing_ledger as bl
from . import business_clock as bc
from . import ledger_service as ls
from . import lesson_state
from . import money_whatif as mw
from . import payment_status as ps
from . import payments_views as pv
from . import payments_texts as tx
from . import pricing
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
CANCEL_CHANGES_TEXT = "Смена, сохранённая сегодня, отменяется."
CANCEL_JOURNAL_TEXT = "Смена способа оплаты, сохранённая сегодня, отменена"       # the record of the journal of a cancel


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


def _unit_words(regime: bl.Regime, lessons: int) -> str:
    """The unit of a price for the columns «Было / Станет»: «месяц, 13 уроков» / «пакет, 12 уроков» (the lessons of the month are those the price of a lesson is counted by)."""
    return _unit_words_of(regime.mode == bl.LESSONS, lessons)


def _unit_words_of(package: bool, lessons: int) -> str:
    return f"{'пакет' if package else 'месяц'}, {lessons} {tx.lessons_word(lessons)}"


def _part_text(seg: bl.Segment) -> str:
    """The words of the book for an incomplete period; empty for a full one."""
    return _part_words_of(seg.basis, seg.lessons_in_part, seg.lessons_in_period, len(seg.days), seg.nominal_days)


def _part_words_of(basis: str, lessons_in_part: Optional[int], lessons_in_period: Optional[int], days: int, nominal_days: int) -> str:
    if basis == "lessons" and lessons_in_part is not None and lessons_in_period is not None:
        return f"{lessons_in_part} {tx.lessons_word(lessons_in_part)} из {lessons_in_period}"
    if basis == "days":
        return f"{days} {tx.days_word(days)} из {nominal_days}"
    return ""


def _ddmm_range(first: Optional[date], last: Optional[date]) -> str:
    if first is None:
        return ""
    return tx.ddmm(first) if last is None or first == last else f"{tx.ddmm(first)}–{tx.ddmm(last)}"


# ---------------------------------------------------------------------------------------------------------------- the facts of one membership


def _paused(pauses: Sequence[Tuple[date, date]], day: date) -> bool:
    return any(a <= day <= b for a, b in pauses)


def _edges(seg: bl.Segment, pauses: Sequence[Tuple[date, date]], not_before: Optional[date] = None) -> Tuple[date, date]:
    """The BORDERS of the period of the student (FIX1 п. 10): a cell of the shared month is entered on the first day of HIS part, a personal period begins on its own border; the paused days at the edge of the part are
    inside it (a pause does not move a border: it is told by the reason «pause»).  ``not_before``: the day the new way begins for him - the days before it belong to the old book."""
    first = seg.days[0] if seg.by_cell and seg.days else seg.period_start
    floor = max(seg.period_start, not_before or seg.period_start)
    while seg.by_cell and seg.days and first > floor and _paused(pauses, first - timedelta(days=1)):
        first -= timedelta(days=1)
    last = seg.days[-1] if seg.days else seg.period_end
    while seg.days and last < seg.period_end and _paused(pauses, last + timedelta(days=1)):
        last += timedelta(days=1)
    return first, last


def _key(seg: bl.Segment, pauses: Sequence[Tuple[date, date]], not_before: Optional[date] = None) -> Tuple[date, date, int]:
    first, last = _edges(seg, pauses, not_before)
    return first, last, seg.amount


def name_key(name: str) -> str:
    """The order of the Russian alphabet: «ё» stands with «е» (by the code point it would be the first letter of the alphabet and «ё» the one after «я»); the rest of the letters (including «й») are in order already."""
    return name.casefold().replace("ё", "е")


def _half_up(price: int, size: int) -> Optional[int]:
    return (2 * price + size) // (2 * size) if size else None


def _percent(before: Optional[int], after: Optional[int]) -> Optional[int]:
    """The change of the price of a lesson in whole percent, the half goes UP (4 487 / 53 846 = 8.3 -> 8; 33 654 / 53 846 = 62.5005 -> 63; -2.5 -> -2)."""
    if not before or after is None:
        return None
    return (200 * (after - before) + before) // (2 * before)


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
    paid_before: Optional[date] = None             # «оплачено до» of the old book, when it lies after the day of the switch (a student paid ahead)
    paid_after: Optional[date] = None
    lessons_paid_after: Optional[int] = None       # a package: the lessons covered by the money
    advance_after: Optional[int] = None
    price_amount: Optional[int] = None             # a package takes part: the price (the number) and the words of its unit before / after for the columns «Было / Станет»
    unit_before: Optional[str] = None
    unit_after: Optional[str] = None
    pause_until: Optional[date] = None             # reason «pause»: the last day of the pause that moved the switch
    basis: Optional[str] = None
    full_first: bool = False
    depends_on_marks: bool = False                 # А5: a lesson before the moment of the saving waits for its mark - the day of the switch can still move
    unmarked: Tuple[date, ...] = ()                # А5: the days of those lessons (the condition of the sentence of an advance)
    lessons_paid_before: Optional[int] = None      # А6: a package payer paid ahead: the lessons and the money of the old way that stay unused, the debt of the new way and the words
    advance_before: Optional[int] = None
    debt_after: Optional[int] = None
    advance_text: Optional[str] = None

    @property
    def prepaid(self) -> bool:
        return self.paid_before is not None or self.lessons_paid_before is not None

    @property
    def per_delta(self) -> Optional[int]:
        return None if self.per_before is None or self.per_after is None else self.per_after - self.per_before

    @property
    def per_percent(self) -> Optional[int]:
        return _percent(self.per_before, self.per_after)


@dataclass
class _Outcome:
    fact: Optional[_Fact] = None
    status: str = "none"                 # none (nothing happens to him) | unchanged (he switches, his periods and sums are the same) | changed
    already_on_new: bool = False
    running: bool = False                # a package is in progress: the new way begins when it is finished


@dataclass
class _Switch:
    """Which pieces of the stay of ONE membership change the way, and on which day (the selection; ``_switch_of``)."""

    on: Optional[date] = None                      # the last of the first days of the new way over the pieces that switch
    starts_old: Optional[Sequence[date]] = None    # the starts of the old history for that piece (or for the piece with a package in progress)
    piece_first: Optional[date] = None             # the first day of that piece of the stay (a return after a leaving is a piece of its own)
    running: bool = False                          # no piece switches, a package is in progress: the new way begins when it is finished
    already: bool = False                          # the new way already acts for somebody today
    forecast_on: Optional[date] = None             # the end of the package in progress by the schedule (the lessons not held yet count as held)
    pauses: Sequence[Tuple[date, date]] = ()       # with the gaps of a bridged return: they prolong the probe
    real_pauses: Sequence[Tuple[date, date]] = ()  # the ones the student asked for

    @property
    def day(self) -> Optional[date]:
        return self.on or self.forecast_on


def _switch_of(inp: bl.LedgerInput, new_regimes: Sequence[bl.Regime], today: date, today_entry: bool) -> _Switch:
    """The selection and the day of the switch.  Without today's entry (a cancel) nobody switches.  A piece of the stay switches on the day ``regime_starts`` gives it for the NEW history; ``date.max`` is
    «when the package in progress is finished» - then the schedule gives the forecast (``mw.forecast_input``)."""
    windows_old = bl.regime_windows(inp.regimes)
    old = bl.regime_starts(inp, inp.regimes)
    sw = _Switch(pauses=old.pauses, real_pauses=old.real_pauses)
    if not today_entry:
        return sw
    new_key = ls.regime_key(bl.regime_windows(new_regimes)[-1][0])
    ons: List[Tuple[date, Sequence[date], date]] = []
    running_old: Optional[Tuple[Sequence[date], date]] = None
    for (first, last, starts_old), (_f, _l, starts_new) in zip(old.pieces, bl.regime_starts(inp, new_regimes).pieces):
        if ls.regime_key(windows_old[max(i for i, d in enumerate(starts_old) if d <= today)][0]) == new_key:
            sw.already = True
        day = starts_new[-1]
        if day == date.max:
            running_old = (starts_old, first)
        elif last is None or day <= last:
            ons.append((day, starts_old, first))
    sw.on = max((d for d, _, _ in ons), default=None)
    sw.running = sw.on is None and running_old is not None
    sw.starts_old, sw.piece_first = next(((s, f) for d, s, f in ons if d == sw.on), (None, None)) if sw.on else (running_old or (None, None))
    if sw.running:
        big, _planned = mw.forecast_input(inp, today, today + timedelta(days=FORECAST_DAYS))
        days = [starts[-1] for _first, last, starts in bl.regime_starts(big, new_regimes).pieces if last is None]
        sw.forecast_on = max((d for d in days if d != date.max), default=None)
    return sw


def _read_from(inp: bl.LedgerInput) -> Optional[date]:
    """The first day whose lessons may be asked for ``inp``: from the first version «пакет», the accounting start and the start of his stay (only the range of the reading of the attendance; the day a package of HIS begins is ``_old_begin``).
    ``None``: the history has no package."""
    floor = min((r.effective_from for r in inp.regimes if r.mode == bl.LESSONS), default=None)
    return None if floor is None or not inp.stays else max(floor, inp.accounting_start, min(s.first for s in inp.stays))


def _old_begin(sw: _Switch, windows_old: Sequence, before: date) -> Optional[date]:
    """The day his package of today began: the first day of the window of the OLD history that acted for the piece on the day ``before`` (``regime_starts``: a window acts from the start the history gives HIM), and not before the piece
    itself - the lessons of an earlier version, of a month between two packages and of an earlier stay are not its lessons.  ``None``: the piece has no start (nothing to ask)."""
    if not sw.starts_old or sw.piece_first is None:
        return None
    return max(sw.starts_old[max(i for i, d in enumerate(sw.starts_old) if d <= before)], sw.piece_first)


class _Waiting:
    """А5: the lessons of the schedule that WAIT FOR A MARK - by the schedule, with a price, inside the stay of the student, not on a pause, not cancelled (any kind: ``lesson_state``), begun before the moment of the calculation, with no
    closed attendance - and that would be counted for him if he is marked «был».  ONE query of the attendance of all the groups (the schedule is the loader's, read once).  Asked only for a student on PACKAGES: a mark that comes
    late moves the day his package began, so it moves the day of the switch."""

    def __init__(self, loader: ls.LedgerLoader, inputs: Dict[Any, bl.LedgerInput], now: datetime) -> None:
        self.now = now
        self.by_group: Dict[str, List[Tuple[date, str, datetime]]] = {}
        groups: Dict[Any, Group] = {}
        low: Dict[Any, date] = {}
        for mid, inp in inputs.items():
            begin = _read_from(inp)
            if begin is not None:
                group = loader.members[mid][2]
                groups[group.id] = group
                low[group.id] = min(low.get(group.id, begin), begin)
        if not groups:
            return
        today = loader.today
        rows = loader.db.query(GroupAttendance.group_id, GroupAttendance.lesson_date, GroupAttendance.lesson_id, GroupAttendance.status).filter(
            GroupAttendance.org_id == loader.org_id, GroupAttendance.group_id.in_(list(groups)), GroupAttendance.lesson_date >= min(low.values()).isoformat(),
            GroupAttendance.lesson_date <= today.isoformat()).all()
        states = {(r.group_id, r.lesson_date, r.lesson_id or ""): lesson_state.of_row(r) for r in rows}
        from .payments_service import PaymentService  # lazy: the service imports this module

        origins = PaymentService(loader.db)._makeup_origin_days(loader.org_id, list(groups), min(low.values()), today)
        regimes = loader.settings.regimes
        for gid, group in groups.items():
            for occurrence in loader._occurrences(group, low[gid], today):
                day, lesson_id = date.fromisoformat(occurrence["occurrenceDate"]), str(occurrence["id"])
                if occurrence.get("purpose") == "extra" or states.get((gid, day.isoformat(), lesson_id), lesson_state.OPEN) != lesson_state.OPEN:
                    continue
                if ls.neutral_makeup(regimes, day, origins.get((gid, lesson_id))):      # a make-up that spends no package is no lesson of the package (the rule of the counted lessons)
                    continue
                start = ls.occurrence_start(day, occurrence)
                if start is not None and start < now:      # a lesson that WAITS for a mark has a known start (one that cannot be read is not shown to have begun)
                    self.by_group.setdefault(str(gid), []).append((day, lesson_id, start))

    def waiting_days(self, group_id: str, inp: bl.LedgerInput, begin: Optional[date], c: date, at: datetime, pauses: Sequence[Tuple[date, date]]) -> Tuple[date, ...]:
        """The days of the lessons that count for him and wait for their marks before the moment ``at`` of the saving of day ``c`` (the days before ``c``, and the lessons of ``c`` that began before ``at``); ``()`` = nothing waits.  ``begin``: the day his package of today
        began (``_old_begin``)."""
        from .service import membership_covers_instant  # lazy: service is heavy

        if begin is None:
            return ()
        found: Set[date] = set()
        for day, _lesson_id, start in self.by_group.get(group_id, ()):
            if day < begin or day > c or (day == c and start >= at) or _paused(pauses, day) or bl.lesson_price(inp, day).amount is None:
                continue
            if any(s.first <= day and (s.last is None or day <= s.last) and membership_covers_instant(s.present_from or s.joined_at, s.left_at, start) for s in inp.stays):
                found.add(day)
        return tuple(sorted(found))


@dataclass
class _Books:
    """The OLD and the NEW account of the membership on the ONE day-probe, and their periods (the new ones only for a calendar way: a package has no periods)."""

    base: bl.LedgerInput
    old: bl.Ledger
    new: bl.Ledger
    periods_old: List[bl.Segment]
    periods_new: List[bl.Segment]


def _books_of(inp: bl.LedgerInput, new_regimes: Sequence[bl.Regime], sw: _Switch, today: date, new_pkg: bool) -> _Books:
    probe = (sw.day or today) + timedelta(days=PROBE_DAYS + sum((b - a).days + 1 for a, b in sw.pauses))
    uses_packages = any(r.mode == bl.LESSONS for r in (*inp.regimes, *new_regimes))
    base = replace(mw.forecast_input(inp, today, probe)[0] if uses_packages else inp, today=probe)
    old, new = bl.run_ledger(base), bl.run_ledger(replace(base, regimes=tuple(new_regimes)))
    real = sw.real_pauses
    periods_old = sorted((s for s in old.segments if s.kind == "period"), key=lambda s: (_edges(s, real)[0], s.period_start))
    periods_new = [] if new_pkg else sorted((s for s in new.segments if s.kind == "period"), key=lambda s: (_edges(s, real, sw.day)[0], s.period_start))
    return _Books(base, old, new, periods_old, periods_new)


def _forecast_first(inp: bl.LedgerInput, new_regimes: Sequence[bl.Regime], books: _Books, sw: _Switch, fact: _Fact, differing: int) -> bool:
    """Does the date of the first period depend on lessons that are NOT held yet?  The books of a membership that touches a package count the planned lessons as held (``mw.forecast_input``); the same
    new book on the REAL lessons only must have the same first period - if it has not, the date is a forecast by the schedule (a package paid and not begun, or in progress, whose end moves the first day)."""
    if tuple(books.base.counted_lessons) == tuple(inp.counted_lessons):                 # nothing was planned: the books are the real ones
        return False
    real = [s for s in bl.run_ledger(replace(inp, regimes=tuple(new_regimes), today=books.base.today)).segments if s.kind == "period"]
    return _key(books.periods_new[differing], sw.real_pauses, sw.day) not in {_key(s, sw.real_pauses, sw.day) for s in real}


def _old_regime(windows_old: Sequence, starts_old: Optional[Sequence[date]], before: date) -> bl.Regime:
    """The regime of the OLD history that acted for the piece on the day ``before`` (a window acts from the start the history gives HIM, not from its date)."""
    return windows_old[max(i for i, d in enumerate(starts_old) if d <= before)][0] if starts_old else windows_old[-1][0]


def _lessons_of(inp: bl.LedgerInput, seg: Optional[bl.Segment]) -> Optional[int]:
    """The lessons of a FULL period by the schedule (the denominator of the price of a lesson)."""
    if seg is None:
        return None
    return len(bl.period_lessons(inp, seg)[1]) or None      # LEDGER-FREEZE А1.8: the denominator is the composition of the period (the one formula), not a pattern of the preview


def _advance(ledger: bl.Ledger) -> int:
    """The money of the student that lies beyond the last day the new book has paid in full (the money paid minus the periods through that day inclusive): the part paid ahead of the next period (``cover_ahead``).  It is kept, it is not lost."""
    return ledger.cover_ahead[1] if ledger.cover_ahead is not None else 0


def _pauses_touching(sw: _Switch, fact: _Fact, periods_old: Sequence[bl.Segment]) -> List[Tuple[date, date]]:
    """The pauses that lie inside the period that ends before the switch, or inside the first period of the new way: they moved a border of the book."""
    if not sw.real_pauses or not fact.first:
        return []
    before = [s for s in periods_old if _edges(s, sw.real_pauses)[1] < fact.switch_on]
    lo = _edges(before[-1], sw.real_pauses)[0] if before else fact.switch_on - timedelta(days=31)
    hi = fact.first["to"]
    return [(a, b) for a, b in sw.real_pauses if a <= hi and b >= lo]


def _first_period(fact: _Fact, books: _Books, sw: _Switch, new_reg: bl.Regime, old_reg: bl.Regime, today: date, today_entry: bool, has_switch: bool) -> Optional[int]:
    """The first period of the new book that differs from the old one (its borders, its sum, «9 уроков из 13»), the next one and what the old book charges from that day.  Returns its index, ``None`` = no difference."""
    real = sw.real_pauses
    periods_new = books.periods_new
    if not periods_new or not ((has_switch or not today_entry) and (sw.day is not None or not today_entry)):
        return None
    keys_old = {_key(s, real) for s in books.periods_old}
    # a cancel of today's saving: the version never began for anybody, so what it would have given later is not «changed»; only a period already begun (a student who came after it) is recalculated
    differing = next((i for i, s in enumerate(periods_new) if _key(s, real, sw.day) not in keys_old and (today_entry or _edges(s, real, sw.day)[0] <= today)), None)
    if differing is None:
        return None
    seg = periods_new[differing]
    first, last = _edges(seg, real, sw.day)
    fact.switch_on = first
    fact.first = {"from": first, "to": last, "amount": seg.amount, "part_text": _part_text(seg)}
    fact.basis, fact.full_first = seg.basis, seg.basis == "full"
    after = periods_new[differing + 1] if differing + 1 < len(periods_new) else None
    fact.nxt = {"from": _edges(after, real, sw.day)[0], "amount": after.amount, "unit_text": unit_text(new_reg)} if after else None
    old_seg = next((s for s in books.periods_old if _edges(s, real)[0] <= first <= _edges(s, real)[1]), None) or next((s for s in books.periods_old if _edges(s, real)[0] >= first), None)
    if old_seg is not None and old_reg.mode != bl.LESSONS:
        o_first, o_last = _edges(old_seg, real)
        later = next((s for s in books.periods_old if _edges(s, real)[0] > o_last), None)
        fact.without = {"from": o_first, "to": o_last, "amount": old_seg.amount, "next_charge_on": _edges(later, real)[0] if later else o_last + timedelta(days=1)}
    return differing


def _price_of_a_lesson(fact: _Fact, books: _Books, real: Sequence[Tuple[date, date]], new_reg: bl.Regime, old_reg: bl.Regime, amount: int, switch_on: date, differing: Optional[int]) -> None:
    """The price of a lesson: only when the KIND of the way changes or the size of a package (the same rule as before); the periods give the lessons of a month."""
    new_pkg = new_reg.mode == bl.LESSONS
    size_before = old_reg.package_size if old_reg.mode == bl.LESSONS else _lessons_of(books.base, next((s for s in books.periods_old if _edges(s, real)[0] <= switch_on <= _edges(s, real)[1]), None))
    size_after = new_reg.package_size if new_pkg else _lessons_of(books.base, next((s for s in books.periods_new[differing or 0:] if s.basis == "full"), None))
    fact.per_before, fact.per_after = _half_up(amount, size_before or 0), _half_up(amount, size_after or 0)
    if size_before and size_after:
        fact.price_amount = amount
        fact.unit_before, fact.unit_after = _unit_words(old_reg, size_before), _unit_words(new_reg, size_after)


def _package_without(regime: bl.Regime, amount: int) -> Dict[str, Any]:
    """А6: what the old way «пакет» has for a student whose package has not begun: the price and the words of the server."""
    size = regime.package_size
    return {"kind": "package", "package_size": size, "amount": amount, "text": f"пакет из {size} {tx.lessons_word(size)} — {tx.money(amount)}, начнётся с первого урока"}


def _joined_today(inp: bl.LedgerInput, replaced: Optional[Any], today: date) -> bool:
    """А4: «пришёл сегодня» is told by the predicate of the BOOK (``joined_after_moment``) with the moment of the FIRST saving of the day: the student joined today after it.  A student whose period began today because of the first
    saving is an ordinary row.  An entry without a moment (an old one) tells nobody."""
    return isinstance(replaced, datetime) and bl.joined_after_moment(inp.stays, today, replaced)


def _advance_words(fact: _Fact) -> str:
    """А6: «оплата пакета 500 000 сум — в счёт нового способа, остаток 100 000 сум / долг 50 000 сум».  A line that depends on a mark (А5) is told WITH its condition - «если урок 04.12 не отметят: …» (the numbers are those of the case
    «not marked»; a mark that comes begins the package and the book is another) - the window does not promise what an ordinary mark changes."""
    return _advance_text(fact.advance_before or 0, fact.debt_after, fact.advance_after, fact.unmarked if fact.depends_on_marks else None)


def _advance_text(advance_before: int, debt_after: int, advance_after: int, unmarked: Optional[Sequence[date]]) -> str:
    """``_advance_words`` on plain values (``unmarked``: the days of the lessons that wait for a mark when the line depends on it, else ``None``)."""
    tail = f"долг {tx.money(debt_after)}" if debt_after else f"остаток {tx.money(advance_after)}" if advance_after else "остатка нет"
    text = f"оплата пакета {tx.money(advance_before)} — в счёт нового способа, {tail}"
    if not unmarked:
        return text
    lessons = f"урок {tx.ddmm(unmarked[0])}" if len(unmarked) == 1 else f"уроки {tx.period_text(unmarked[0], unmarked[-1])}"
    return f"если {lessons} не отметят: {text}"


def _paid_ahead(fact: _Fact, books: _Books, inp: bl.LedgerInput, new_regimes: Sequence[bl.Regime], sw: _Switch) -> None:
    """A student PAID AHEAD («оплачено до» of the old book lies after the day of the switch; a package payer: lessons paid and not used): the dates of the old and of the new book and the rest of the money (a package: the lessons paid and the rest).
    Whatever the reason of the line is."""
    if fact.switch_on is None:
        return
    if books.old.mode == bl.LESSONS:
        if sw.on is None:
            return                                       # the package is running: the money is in it, nothing is paid ahead of the switch that has no day
        real = bl.run_ledger(replace(inp, today=books.base.today))        # the REAL lessons: the planned ones would eat the paid package
        if real.lessons is None or real.lessons.left <= 0 or real.advance <= 0:
            return
        fact.lessons_paid_before, fact.advance_before = real.lessons.left, real.advance
        if books.new.mode == bl.LESSONS:
            fact.lessons_paid_after = books.new.lessons.covered if books.new.lessons is not None else None
            fact.advance_after = books.new.partial_credit
        else:
            after = bl.run_ledger(replace(inp, regimes=tuple(new_regimes), today=fact.first["to"] if fact.first else books.base.today))      # the account at the end of the first period of the new way
            fact.advance_after, fact.debt_after = after.advance, after.debt
        fact.advance_text = _advance_words(fact)
        return
    before = pv.cover_day(books.old)
    if before is None or before <= fact.switch_on:
        return
    fact.paid_before = before
    if books.new.mode == bl.LESSONS:
        fact.lessons_paid_after = books.new.lessons.covered if books.new.lessons is not None else None
        fact.advance_after = books.new.partial_credit
    else:
        fact.paid_after, fact.advance_after = pv.cover_day(books.new), _advance(books.new)


def _reason_of(fact: _Fact, sw: _Switch, books: _Books, price: pricing.Price, *, joined: bool, meaning: bool, today: date) -> Optional[str]:
    """Why the student is told apart: the FIRST of ``REASONS`` that applies (one list is the order of the chips and the precedence)."""
    holds = {
        "no_price": price.amount is None,
        "joined_today": joined,
        "package_running": sw.running or fact.forecast,
        "pause": bool(_pauses_touching(sw, fact, books.periods_old)),
        "prepaid": fact.prepaid,
        "override_price": price.source == pricing.SOURCE_OVERRIDE,
    }
    return next((r for r in REASONS if holds[r]), None)


def _analyse(inp: bl.LedgerInput, new_regimes: Sequence[bl.Regime], today: date, today_entry: bool, replaced: Optional[Any], fact: _Fact, waiting: Optional[_Waiting] = None) -> _Outcome:
    """One membership: who he is for the window and the facts of his line (``fact`` comes with the person and is filled).  ``replaced``: the moment ``at`` of the entry of today that this saving replaces (``datetime``) or ``True`` without a
    moment (an old entry), ``None`` = nothing is replaced; ``waiting``: the lessons that wait for a mark (А5)."""
    sw = _switch_of(inp, new_regimes, today, today_entry)
    out = _Outcome(already_on_new=sw.already, running=sw.running)
    windows_old = bl.regime_windows(inp.regimes)
    new_reg = bl.regime_windows(new_regimes)[-1][0]
    has_switch = today_entry and (sw.on is not None or sw.running)
    new_pkg = new_reg.mode == bl.LESSONS
    old_reg = _old_regime(windows_old, sw.starts_old, (sw.day or today) - timedelta(days=1))
    if replaced is not None and inp.regimes[-1].effective_from == today and inp.regimes[-1].defer:
        old_reg = inp.regimes[-1]          # ALGO-47: a SECOND saving of the day replaces today's version: the left column («Сейчас») is the book WITH today's saving - what stays when the owner presses «Отмена» - not the state before the first change of the day
    books = _books_of(inp, new_regimes, sw, today, new_pkg)

    price_ref = sw.day or today
    price = inp.price_at(price_ref)
    if price.amount is None and inp.first_priced_day(price_ref) is not None:
        price = inp.price_at(inp.first_priced_day(price_ref))
    amount = price.amount
    meaning = bool(amount) and (old_reg.mode != new_reg.mode or (old_reg.mode == bl.LESSONS and ls.regime_key(old_reg) != ls.regime_key(new_reg)))
    fact.switch_on, fact.forecast = sw.day, sw.running and sw.forecast_on is not None

    differing = _first_period(fact, books, sw, new_reg, old_reg, today, today_entry, has_switch)
    if differing is not None and not new_pkg and not fact.forecast:
        fact.forecast = _forecast_first(inp, new_regimes, books, sw, fact, differing)       # whatever the way he comes from: a date that the schedule gives is never an exact one
    if has_switch and amount and (old_reg.mode != new_reg.mode or (old_reg.mode == bl.LESSONS and new_pkg and old_reg.package_size != new_reg.package_size)):
        _price_of_a_lesson(fact, books, sw.real_pauses, new_reg, old_reg, amount, sw.day or today, differing)
    if differing is not None and has_switch and amount and old_reg.mode == bl.LESSONS and sw.on == today and fact.without is None:
        fact.without = _package_without(old_reg, amount)                 # А6: a package that has not begun is what the old way would charge: the word, not «—»
    if has_switch and waiting is not None and old_reg.mode == bl.LESSONS:
        fact.unmarked = waiting.waiting_days(fact.group_id, inp, _old_begin(sw, windows_old, (sw.day or today) - timedelta(days=1)), today, new_regimes[-1].at or waiting.now, sw.real_pauses)
        fact.depends_on_marks = bool(fact.unmarked)
    if new_pkg and sw.day is not None and not sw.running:
        fact.package_from = f"с первого урока после {tx.ddmm(sw.day - timedelta(days=1))}"

    if not has_switch and differing is None:
        return out
    if differing is None and not (meaning or amount is None):
        out.status = "unchanged"
        return out
    out.status, out.fact = "changed", fact
    _paid_ahead(fact, books, inp, new_regimes, sw)
    fact.reason = _reason_of(fact, sw, books, price, joined=_joined_today(inp, replaced, today) and differing is not None, meaning=meaning, today=today)
    if fact.reason == "pause":
        fact.pause_until = max(b for _a, b in _pauses_touching(sw, fact, books.periods_old))
    if fact.reason == "no_price":
        fact.without = fact.first = fact.nxt = None
    if fact.reason == "no_price" and not sw.running:
        fact.forecast = False
    return out


# ---------------------------------------------------------------------------------------------------------------- the answer


def _row_key(f: _Fact) -> Tuple:
    return (f.switch_on, f.group_id, tuple(sorted((f.without or {}).items(), key=str)), tuple(sorted((f.first or {}).items(), key=str)), tuple(sorted((f.nxt or {}).items(), key=str)),
            f.per_before, f.per_after, f.price_amount, f.unit_before, f.unit_after, f.package_from, f.depends_on_marks)


def _closed_today(loader: ls.LedgerLoader, today: date) -> List[Any]:
    """The closed memberships that were closed TODAY or later (a stay that ends after the day the version of today began): their book is recounted by a replacement or a cancel of today's saving (А1, А2)."""
    since = bc.business_wall_to_utc(datetime.combine(today, datetime.min.time()))
    rows = (loader.db.query(StudentGroup.id).join(Student, Student.id == StudentGroup.student_id).join(Group, Group.id == StudentGroup.group_id)
            .filter(Student.org_id == loader.org_id, Group.org_id == loader.org_id, StudentGroup.is_active.is_(False), StudentGroup.left_at >= since))
    return [r[0] for r in rows.all()]


def _sections(general: Sequence[_Fact]) -> List[Dict[str, Any]]:
    """The students by the general rule: sections by the day of the switch, rows = a group with ONE outcome.  A student is counted ONCE in a row and in a section (the names are his, not the facts')."""
    by_day: Dict[Optional[date], Dict[Tuple, List[_Fact]]] = {}
    for f in general:
        by_day.setdefault(f.switch_on, {}).setdefault(_row_key(f), []).append(f)
    sections = []
    for day in sorted(by_day, key=lambda d: (d is None, d)):
        rows = []
        for members in by_day[day].values():
            head = members[0]
            names = {m.student_id: m.student_name for m in members}
            rows.append({"group_id": head.group_id, "group_name": head.group_name, "students": len(names), "student_names": sorted(names.values(), key=name_key),
                         "without": head.without, "after_first": head.first, "after_next": head.nxt, "per_lesson_before": head.per_before, "per_lesson_after": head.per_after,
                         "per_lesson_delta": head.per_delta, "per_lesson_percent": head.per_percent, "price_amount": head.price_amount, "unit_before": head.unit_before, "unit_after": head.unit_after,
                         "package_from": head.package_from, "depends_on_marks": head.depends_on_marks})
        rows.sort(key=lambda r: (name_key(r["group_name"]), -r["students"]))
        sections.append({"switch_on": day, "students": len({m.student_id for ms in by_day[day].values() for m in ms}), "rows": rows})
    return sections


# ---------------------------------------------------------------------------------------------------------------- the cancel of today's saving (А3)


def _charge_key(seg: bl.Segment) -> Tuple:
    return (seg.kind, seg.days[0] if seg.days else seg.period_start, seg.days[-1] if seg.days else seg.period_end, seg.amount)


def _begun_charges(ledger: bl.Ledger) -> List[bl.Segment]:
    """What the book has CHARGED by its day: the periods and the packages that have begun (a package is charged at its first lesson; a period of a future day is not begun)."""
    return sorted((s for s in ledger.segments if s.kind in ("period", "package") and s.begun and not s.unpriced), key=_charge_key)


def _cancel_side(seg: Optional[bl.Segment], regime: bl.Regime, price: Optional[int]) -> Dict[str, Any]:
    """The side of a line of the cancel: the first charge that differs, or - when the way is a package and none has begun - the package that begins with the first lesson, else «nothing is charged».  ``amount`` = what is charged,
    ``price`` = the price of a package (the lines of one group are the same line when the CHARGES are the same: ``_charge_key``)."""
    if seg is not None and seg.kind == "period":
        first, last = _charge_key(seg)[1:3]
        part = _part_text(seg)
        return {"kind": "period", "from": first, "to": last, "amount": seg.amount, "price": None, "part_text": part, "package_size": None, "state": None,
                "text": _period_side_text(first, last, seg.amount, seg.basis, seg.lessons_in_part, seg.lessons_in_period, len(seg.days), seg.nominal_days)}
    if seg is not None:                                                   # a package that has begun
        size = regime.package_size
        full = bool(seg.complete_package)
        state = "full" if full else "running"
        return {"kind": "package", "from": None, "to": None, "amount": seg.amount, "price": seg.price.amount, "part_text": "", "package_size": size, "state": state,
                "text": _package_side_text(size, seg.price.amount or 0, state, len(seg.days))}
    if regime.mode == bl.LESSONS and price:
        size = regime.package_size
        return {"kind": "package", "from": None, "to": None, "amount": None, "price": price, "part_text": "", "package_size": size, "state": "not_begun",
                "text": _package_side_text(size, price, "not_begun", 0)}
    return {"kind": "nothing", "from": None, "to": None, "amount": None, "price": None, "part_text": "", "package_size": None, "state": None, "text": _nothing_side_text()}


def _period_side_text(first: date, last: date, amount: int, basis: str, lessons_in_part: Optional[int], lessons_in_period: Optional[int], days: int, nominal_days: int) -> str:
    part = _part_words_of(basis, lessons_in_part, lessons_in_period, days, nominal_days)
    return f"{tx.period_text(first, last)}: {tx.money(amount)}" + (f" ({part})" if part else "")


def _package_side_text(size: int, price: int, state: str, days: int) -> str:
    """``state``: ``full`` (the package ended) | ``running`` (``days`` of ``size`` held) | ``not_begun``."""
    if state == "not_begun":
        return f"пакет из {size} {tx.lessons_word(size)} — {tx.money(price)}, начнётся с первого урока"
    tail = "закончился" if state == "full" else f"идёт, {days} из {size}"
    return f"пакет из {size} {tx.lessons_word(size)} — {tx.money(price)}, {tail}"


def _nothing_side_text() -> str:
    return "ничего не начислено"


def _cancel_answer(loader: ls.LedgerLoader, ids: List[Any], new_regimes: Sequence[bl.Regime], today: date, summary: Dict[str, Any]) -> Dict[str, Any]:
    """А3: the window of the cancel of today's saving.  For every student the book is read TWICE on the REAL lessons (no planned ones) as of today: «now» = with today's saving, «after the cancel» = without it; whoever has a charge begun by
    today that differs is a line («Сейчас → После отмены»); the lines of one group with the same two sides are one line.  Nothing differs - one sentence."""
    lines: Dict[Tuple, Dict[str, Any]] = {}
    students: Set[Any] = set()
    for mid in ids:
        if mid not in loader.members:
            continue
        membership, student, group, _teacher = loader.members[mid]
        inp = loader.build_input(mid)
        now_charges, after_charges = _begun_charges(bl.run_ledger(replace(inp, today=today))), _begun_charges(bl.run_ledger(replace(inp, regimes=tuple(new_regimes), today=today)))
        keys_now, keys_after = {_charge_key(s) for s in now_charges}, {_charge_key(s) for s in after_charges}
        only_now, only_after = [s for s in now_charges if _charge_key(s) not in keys_after], [s for s in after_charges if _charge_key(s) not in keys_now]
        if not only_now and not only_after:
            continue
        price = inp.price_at(today).amount
        now_side = _cancel_side(only_now[0] if only_now else None, inp.regimes[-1], price)
        after_side = _cancel_side(only_after[0] if only_after else None, new_regimes[-1], price)
        key = (str(group.id), tuple(sorted(now_side.items(), key=str)), tuple(sorted(after_side.items(), key=str)))
        line = lines.setdefault(key, {"group_id": str(group.id), "group_name": group.name or "—", "now": now_side, "after_cancel": after_side, "names": {}})
        line["names"][student.id] = person_name(student.last_name, student.first_name) or "—"
        students.add(student.id)
    rows = [{"group_id": ln["group_id"], "group_name": ln["group_name"], "students": len(ln["names"]), "student_names": sorted(ln["names"].values(), key=name_key), "now": ln["now"], "after_cancel": ln["after_cancel"]}
            for ln in lines.values()]
    rows.sort(key=lambda r: (name_key(r["group_name"]), name_key(r["student_names"][0]), -r["students"]))
    summary.update(cancel_rows=rows, students_affected=len(students), empty_reason=None if students else "nobody_changes")
    summary["text"] = _header(summary, True)
    return summary


def _students_after_touch(n: int) -> str:
    """«Смена коснётся N …» governs the genitive: 1 ученика, 2–4 учеников, 5 учеников, 21 ученика."""
    return tx.plural(n, "ученика", "учеников", "учеников")


def build_preview(loader: ls.LedgerLoader, *, today: date, history: List[Dict[str, Any]], replaced: Optional[Dict[str, Any]], cancelled: bool, centre_is_empty: Callable[[], bool]) -> Dict[str, Any]:
    """The answer of the window «Изменить способ оплаты?» (a dict for ``payments_schemas.RegimeImpact``).

    ``history`` is the billing history AFTER the saving (``ledger_service.regime_history_after``), ``replaced`` / ``cancelled`` say what happens to a version saved today (А1).  The loader is the one of the
    business day; its facts are read once; the account of a membership is run twice (``_analyse``)."""
    new_regimes = ls.parse_regimes({"billing_history": history})
    new_reg = new_regimes[-1]
    summary: Dict[str, Any] = {
        "students_affected": 0, "unchanged_students": 0, "already_on_new_students": 0, "first_switch": None, "latest_switch": None, "all_pay_from": None, "all_pay_day": None, "partial_basis": "none",
        "per_lesson_changes": False, "computed_on": today, "pending_package_students": 0, "no_forecast_students": 0, "replaces_today": mode_words(replaced) if replaced and not cancelled else None,
        "cancel_today": cancelled, "empty_reason": None, "text": "", "sections": [], "special": [], "special_total": 0, "special_truncated": False, "special_by_reason": {},
        "unmarked_before_students": 0, "cancel_rows": [],
    }
    ids = loader.select(scope="tracked")
    if replaced is not None:
        ids += _closed_today(loader, today)             # a student who came after the first saving and left the same day: his closed stay is recounted too
    ids = list(dict.fromkeys(ids))                      # one membership is one fact, whichever list named it
    if not ids and centre_is_empty():                  # asked only when nobody is tracked: a live membership means the centre is not empty
        summary.update(empty_reason="empty_centre", text=EMPTY_CENTRE_TEXT)
        return summary
    has_today_entry = not cancelled and new_regimes[-1].effective_from == today and new_regimes[-1].defer and len(new_regimes) > 1
    loader.load_facts(ids)
    if cancelled:
        return _cancel_answer(loader, ids, new_regimes, today, summary)
    now = bc.utc_now()
    inputs = {mid: loader.build_input(mid) for mid in ids if mid in loader.members}
    waiting = _Waiting(loader, inputs, now) if has_today_entry and any(r.mode == bl.LESSONS for r in loader.settings.regimes) else None        # А5: only for a centre that has packages in its history
    replaced_at = ls._moment(replaced.get("at")) if replaced is not None else None
    facts: List[_Fact] = []
    unchanged: Set[Any] = set()
    already: Set[Any] = set()
    pending: Set[Any] = set()
    for mid in ids:
        if mid not in loader.members:
            continue
        membership, student, group, _teacher = loader.members[mid]
        person = _Fact(str(mid), student.id, person_name(student.last_name, student.first_name) or "—", str(group.id), group.name or "—")
        outcome = _analyse(inputs[mid], new_regimes, today, has_today_entry, (replaced_at or True) if replaced is not None else None, person, waiting)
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
    special = sorted((f for f in facts if f.reason is not None), key=lambda f: (REASONS.index(f.reason), name_key(f.student_name), name_key(f.group_name)))
    summary["sections"] = _sections(general)
    summary["special_total"] = len(special)
    summary["special_truncated"] = len(special) > LIST_CAP
    counts = Counter(f.reason for f in special)                                  # by ALL the special, before the cut of the list
    summary["special_by_reason"] = {reason: counts[reason] for reason in REASONS if counts[reason]}
    summary["special"] = [{"membership_id": f.membership_id, "student_name": f.student_name, "group_name": f.group_name, "reason": f.reason, "switch_on": f.switch_on, "switch_is_forecast": f.forecast,
                           "without": f.without, "after_first": f.first, "after_next": f.nxt, "per_lesson_before": f.per_before, "per_lesson_after": f.per_after, "per_lesson_delta": f.per_delta,
                           "per_lesson_percent": f.per_percent, "price_amount": f.price_amount, "unit_before": f.unit_before, "unit_after": f.unit_after, "pause_until": f.pause_until,
                           "package_from": f.package_from, "paid_until_before": f.paid_before, "paid_until_after": f.paid_after,
                           "lessons_paid_after": f.lessons_paid_after, "advance_after": f.advance_after, "depends_on_marks": f.depends_on_marks, "lessons_paid_before": f.lessons_paid_before,
                           "advance_before": f.advance_before, "debt_after": f.debt_after, "advance_text": f.advance_text} for f in special[:LIST_CAP]]
    summary["unmarked_before_students"] = len({f.student_id for f in facts if f.depends_on_marks})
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
    return _header_text(s["students_affected"], cancelled, s["empty_reason"], s["first_switch"], s["latest_switch"], s["all_pay_from"], s["all_pay_day"])


def _header_text(n: int, cancelled: bool, empty_reason: Optional[str], first: Optional[date], last: Optional[date], all_pay_from: Optional[date], all_pay_day: Any) -> str:
    """``_header`` on plain values (the Uzbek twin takes the same)."""
    if cancelled:
        return CANCEL_TEXT if not n else f"{CANCEL_CHANGES_TEXT} У {n} {_students_after_touch(n)} изменятся начисления после смены"
    if empty_reason == "all_packages_running":
        return ALL_PACKAGES_TEXT
    if not n:
        return NOBODY_TEXT
    span = "" if first is None else f", с {tx.ddmm(first)}" if first == last else f", {tx.ddmm(first)}–{tx.ddmm(last)}"
    text = f"Смена коснётся {n} {_students_after_touch(n)}{span}."
    if all_pay_from is not None:
        text += f" С {all_pay_from.strftime('%d.%m.%Y')} все платят {all_pay_day}-го числа."
    return text


def journal_details(preview: Dict[str, Any]) -> Dict[str, Any]:
    """The journal keeps the same summary, the sections (names: up to ``JOURNAL_NAMES`` per row and the number of the rest) and the first ``JOURNAL_NAMES`` special rows with ``special_total``.
    ``preview`` is the answer already turned into plain JSON (``RegimeImpact.model_dump(mode="json", by_alias=True)``)."""
    out = {k: v for k, v in preview.items() if k not in ("sections", "special")}
    out["sections"] = [{**sec, "rows": [{**row, "student_names": row["student_names"][:JOURNAL_NAMES], "names_more": max(0, len(row["student_names"]) - JOURNAL_NAMES)} for row in sec["rows"]]} for sec in preview["sections"]]
    out["special"] = preview["special"][:JOURNAL_NAMES]
    out["cancel_rows"] = [{**row, "student_names": row["student_names"][:JOURNAL_NAMES], "names_more": max(0, len(row["student_names"]) - JOURNAL_NAMES)} for row in preview.get("cancel_rows", [])]
    return out
