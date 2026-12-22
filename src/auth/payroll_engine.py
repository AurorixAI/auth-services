"""
ALGO - Payroll engine (N13 P3).  Pure functions, no database, no clock.

A payroll LINE is one membership (student x group) of one teacher in one calendar month:

    amount = round_half_up( sum over the paid lessons of price_lesson * p / 100 / D_lesson )

* ``price_lesson`` - the effective price of the student (group price or his individual one, ``pricing.py``) on the
  business day of THAT lesson (ROADMAP #105): a price raised from the 15th splits the month correctly.  Every mark of
  a line carries it (``Mark.price``); a line saved before #105 has marks without a price and uses ``source_fee`` for
  all of them.  The owner may overwrite the price on the sheet: one sum for every lesson of the line;
* ``p`` - the teacher's percent for the kind of lessons of the group, 0..100, at most 2 decimals;
* ``D_lesson`` - the divisor of ONE lesson: the centre's divisor (12 by default) for a lesson paid by
  a calendar payment, the size of the covering package for a lesson taken from a lessons package.  A
  line may mix both (a student who switched from months to packages), so the value of each lesson is
  ``fee * p / 100 / D_lesson`` and the line adds them up and rounds ONCE, to a whole sum, half up;
* the lessons: the ones the payments module counts (completed, the student is in the roster snapshot,
  present / late / absent, or an excused mark without a confirmed excuse) taught by this teacher, and
  covered by a payment.  A counted lesson that no payment covers is "не оплачено": it is shown but is
  not in the sum unless the owner ticks ``include_unpaid`` on the line.

Arithmetic.  Exact: percent is a ``Decimal``, money an ``int``, and the line is evaluated as ONE
rational number (``Fraction``) - every multiplication first, the divisions last, so 1/12 is never
truncated and a result that is exactly "xxx.5" is never turned into "xxx.4999...".  This is the
Decimal formula of the plan without its rounding noise.  The total of a sheet is the sum of the lines
(each already a whole sum).

The functions work on plain dicts (the JSON of a saved sheet): a saved line carries its marks, so a
change of fee / percent / "include unpaid" on a saved sheet is computed from the saved line alone
(``recompute_line``) and never reads attendance or payments again.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

logger = logging.getLogger(__name__)

LESSON_TYPES = ("group", "mini_group", "pair", "individual")
LESSON_TYPE_LABELS = {
    "group": "Группа",
    "mini_group": "Мини-группа",
    "pair": "Парный",
    "individual": "Индивидуально",
}

DEFAULT_DIVISOR = 12
MIN_DIVISOR = 1
MAX_DIVISOR = 31
MAX_FEE = 10_000_000_000  # the same bound as a payment amount

# State of one lesson column of a line.
COUNTED = "counted"
EXCUSED_CONFIRMED = "excused_confirmed"
EXCUSED_PENDING = "excused_pending"
NOT_IN_GROUP = "not_in_group"
UNPAID = "unpaid"
# #154: the teacher's money of an additional lesson: ``undecided`` - «не решено» (the owner / admin decides after the lesson; not in the sum), ``no_pay`` - «без оплаты».
# Neither carries money and neither is «not in the group» - the student WAS there, the lesson is simply not paid.
UNDECIDED = "undecided"
NO_PAY = "no_pay"
STATES = (COUNTED, EXCUSED_CONFIRMED, EXCUSED_PENDING, NOT_IN_GROUP, UNPAID, UNDECIDED, NO_PAY)

# Warnings of a line.
NO_FEE = "NO_FEE"
EXCUSE_PENDING = "EXCUSE_PENDING"
UNPAID_LESSONS = "UNPAID_LESSONS"
PERCENT_REQUIRED = "PERCENT_REQUIRED"


class PercentError(ValueError):
    """The percent is not a number between 0 and 100 with at most two decimals."""


# ---------------------------------------------------------------- numbers ----


def parse_percent(value: Any) -> Decimal:
    """``"62.5"`` / ``62.5`` / ``50`` -> ``Decimal``; 0..100, at most 2 decimals, finite."""
    if isinstance(value, bool) or value is None:
        raise PercentError("Процент должен быть числом от 0 до 100")
    if isinstance(value, Decimal):
        number = value
    else:
        text = str(value).strip().replace(",", ".")
        if not text:
            raise PercentError("Укажите процент")
        try:
            number = Decimal(text)
        except InvalidOperation as exc:
            raise PercentError("Процент должен быть числом от 0 до 100") from exc
    if not number.is_finite():
        raise PercentError("Процент должен быть числом от 0 до 100")
    if number < 0 or number > 100:
        raise PercentError("Процент должен быть от 0 до 100")
    if number != number.quantize(Decimal("0.01")):
        raise PercentError("Процент — не более двух знаков после запятой")
    return number


def format_percent(percent: Decimal) -> str:
    """``Decimal('50.00')`` -> ``'50'``, ``Decimal('62.50')`` -> ``'62.5'`` (never an exponent)."""
    text = f"{percent.normalize():f}"
    return text if text not in ("", "-0") else "0"


def round_half_up(value: Fraction) -> int:
    """Whole sum nearest to ``value``, a half goes up (``floor(value + 1/2)``, exact)."""
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def lessons_amount(percent: Decimal, lessons: Iterable[Tuple[Optional[int], int]]) -> int:
    """Amount of a line whose lessons may have DIFFERENT prices: ``sum(price * p / 100 / D)`` over ``(price, D)``,
    rounded once.  A lesson without a price (None) or with price 0 adds nothing."""
    share = Fraction(percent) / 100
    total = Fraction(0)
    for fee, divisor in lessons:
        if not fee:
            continue
        if divisor < 1:
            raise ValueError("divisor must be positive")
        total += Fraction(fee) * share / divisor
    return round_half_up(total)


# ---------------------------------------------------------------- lessons ----


@dataclass(frozen=True)
class Mark:
    """One lesson column of a line."""

    day: date
    lesson_id: str
    state: str
    divisor: Optional[int] = None  # D of the lesson when it can be in the sum (counted / pending / unpaid)
    # The price of the student on the day of THIS lesson (ROADMAP #105).  ``priced`` says the mark carries one
    # (``price`` None = not set that day); a mark of a sheet saved before #105 is not priced and the line's
    # ``source_fee`` stands for it.  ``price_source``: group | override | none.
    price: Optional[int] = None
    priced: bool = False
    price_source: Optional[str] = None  # group | override | none | day ("day": a lesson before the first charged day, the price of that day)
    # LOGIC-A: how the lesson is covered (``Ledger.lesson_cover``): money | writeoff | before_start | unpaid
    cover: Optional[str] = None
    # ALGO-64: a month paid «от цены группы» - ``price`` is the price of the GROUP; ``student_price`` is what the student pays when that is another number (``None``: the same, or the month is paid from the price of the student);
    # ``group_missing``: the group has no price at all in the period of the lesson, the price of the student is the base (nothing is hidden: the sheet says so)
    student_price: Optional[int] = None
    group_missing: bool = False

    @property
    def mark(self) -> Optional[int]:
        """The cell of the partner's table: 1 counted, 0 not counted (confirmed excuse; #154: «не решено» and «без оплаты» - contract v2 §8), empty - not in the group."""
        if self.state == NOT_IN_GROUP:
            return None
        return 0 if self.state in (EXCUSED_CONFIRMED, UNDECIDED, NO_PAY) else 1

    def as_dict(self) -> Dict[str, Any]:
        out = {
            "date": self.day.isoformat(),
            "lesson_id": self.lesson_id,
            "mark": self.mark,
            "state": self.state,
            "divisor": self.divisor,
        }
        if self.priced:
            out["price"] = self.price
            out["price_source"] = self.price_source
        if self.cover is not None:
            out["cover"] = self.cover
        if self.student_price is not None:
            out["student_price"] = self.student_price
        if self.group_missing:
            out["group_missing"] = True
        return out

    @staticmethod
    def from_dict(item: Mapping[str, Any]) -> "Mark":
        return Mark(
            day=date.fromisoformat(item["date"]),
            lesson_id=str(item.get("lesson_id") or ""),
            state=item["state"],
            divisor=item.get("divisor"),
            price=item.get("price"),
            priced="price" in item,
            price_source=item.get("price_source"),
            cover=item.get("cover"),
            student_price=item.get("student_price"),
            group_missing=bool(item.get("group_missing")),
        )

    @property
    def carries_money(self) -> bool:
        """The lesson can be in the sum (counted / pending excuse) or is waiting for a payment (unpaid)."""
        return self.state in (COUNTED, EXCUSED_PENDING, UNPAID)


def price_steps(marks: Iterable[Mark]) -> List[List[Any]]:
    """``[[first day, price], ...]`` - where the price of the money lessons CHANGES along the month.

    Only priced marks that carry money take part; one entry per change (the first lesson at a new price).  A
    single entry (or none) means the price was the same for the whole line.
    """
    steps: List[List[Any]] = []
    last: Any = object()
    for mark in sorted((m for m in marks if m.priced and m.carries_money), key=lambda m: (m.day, m.lesson_id)):
        if not steps or mark.price != last:
            steps.append([mark.day.isoformat(), mark.price])
            last = mark.price
    return steps


def split_marks(marks: Iterable[Mark], include_unpaid: bool) -> Tuple[List[Mark], List[Mark], List[Mark]]:
    """``(paid, unpaid, in_sum)`` of the marks of a line: the ONE rule of «which lessons are in the sum» (``include_unpaid`` is the owner's tick)."""
    marks = list(marks)
    paid = [m for m in marks if m.state in (COUNTED, EXCUSED_PENDING)]
    unpaid = [m for m in marks if m.state == UNPAID]
    return paid, unpaid, paid + (unpaid if include_unpaid else [])


def pay_price(price: Any, base: str, group_price: Optional[int] = None) -> Tuple[Optional[int], Optional[int], bool]:
    """ALGO-64 (С2): THE ONE choice of the price the teacher's percent is taken from - ``(amount, student_amount, group_price_missing)``.  ``price`` is the price object the money code already chose for the lesson (``billing_ledger.PriceInfo``
    or ``pricing.Price``: both carry ``amount`` and ``group_amount``); ``None`` (a lesson with no price at all) gives ``(None, None, False)``.  ``base`` ``student``: the price of the student, as it always was.  ``group``: the price of the GROUP
    of the same object (the same period, package or day); when that object has none (the first price of the group was typed in the middle of the period while the individual price acts from the 1st) ``group_price`` - the price of the
    group for the period by the rule «the first price acts from the beginning» - stands in; the group has no price in the whole period: the price of the student and ``group_price_missing`` (never a silent zero)."""
    if price is None:
        return None, None, False
    student = price.amount
    if base != "group":
        return student, student, False
    group = price.group_amount if price.group_amount is not None else group_price
    if group is None:
        return student, student, student is not None
    return group, student, False


def mark_fee(mark: Mark, *, source_fee: Optional[int], fee_override: Optional[int]) -> Optional[int]:
    """The price a lesson is paid by: the owner's overwrite of the line, else the price of the day of the lesson, else (a sheet saved before #105) the price of the line."""
    if fee_override is not None:
        return fee_override
    return mark.price if mark.priced else source_fee


def sum_items(
    in_sum: Iterable[Mark], source_fee: Optional[int], fee_override: Optional[int], default_divisor: int = DEFAULT_DIVISOR
) -> List[Tuple[Optional[int], int]]:
    """``(price, D)`` of every lesson in the sum - the input of ``lessons_amount``."""
    return [(mark_fee(m, source_fee=source_fee, fee_override=fee_override), m.divisor or default_divisor) for m in in_sum]


def _warning(code: str, message: str) -> Dict[str, str]:
    return {"code": code, "message": message}


def warning_message(code: str, pending_excused: int = 0, unpaid_due: int = 0, include_unpaid: bool = False) -> Optional[str]:
    """The words of one warning of a line (plain values: a twin writes the Uzbek); ``None`` for a code that has no words here."""
    if code == PERCENT_REQUIRED:
        return "Не указан процент преподавателя"
    if code == NO_FEE:
        return "Не задана цена в месяц"
    if code == EXCUSE_PENDING:
        return f"Уважительных пропусков ожидает подтверждения: {pending_excused}"
    if code == UNPAID_LESSONS:
        tail = " (включены в расчёт)" if include_unpaid else ""
        return f"Не оплачено уроков: {unpaid_due}{tail}"
    return None


def line_warnings(line: Mapping[str, Any]) -> List[Dict[str, str]]:
    """The warnings of a SAVED line as they stand in the sheet, unchanged.  Each is also built again from the numbers the line keeps, so that the words of a saved sheet are made the way the words of a
    calculation are (a twin answers an Uzbek request for both); a saved text that differs from the rebuilt one (a sheet of an older wording) stays as it was saved."""
    out = []
    for item in line.get("warnings") or []:
        warning_message(item.get("code"), int(line.get("pending_excused") or 0), int(line.get("unpaid_due") or 0), bool(line.get("include_unpaid")))
        out.append(item)
    return out


def compute_line(
    identity: Mapping[str, Any],
    marks: Sequence[Mark],
    *,
    source_fee: Optional[int],
    fee_override: Optional[int] = None,
    include_unpaid: bool = False,
    percent: Optional[Decimal] = None,
    pending_excused: int = 0,
    default_divisor: int = DEFAULT_DIVISOR,
    price_source: Optional[str] = None,
) -> Dict[str, Any]:
    """The JSON line of a sheet.

    ``identity``: membership_id, student_id, student_name, display_id, group_id, group_name,
    lesson_type, lesson_time.  ``source_fee`` is the price of the line on its reference day (the last lesson
    that carries money, else the last lesson) and ``price_source`` where it came from; the prices of the lessons
    themselves are on the marks.  ``fee_override`` replaces the price of EVERY lesson of the line on this sheet.
    ``percent`` None = not given: the amount is 0 and the line says why.
    """
    paid, unpaid, in_sum = split_marks(marks, include_unpaid)
    money = sorted(paid + unpaid, key=lambda m: (m.day, m.lesson_id))

    def lesson_fee(mark: Mark) -> Optional[int]:
        return mark_fee(mark, source_fee=source_fee, fee_override=fee_override)

    last = money[-1] if money else None
    if fee_override is not None:
        fee = fee_override
    elif last is not None and last.priced:
        fee = last.price
        if last.price_source != "day":     # "day" (a lesson before the accounting): the line keeps the source the caller found
            price_source = last.price_source
    else:
        fee = source_fee
    steps = [] if fee_override is not None else price_steps(marks)
    no_price = sum(1 for m in money if lesson_fee(m) is None)
    unpaid_due = sum(1 for m in unpaid if lesson_fee(m) != 0)  # a free lesson (price 0) is paid by nobody
    written_off = sum(1 for m in paid if m.cover == "writeoff")
    amount = lessons_amount(percent, sum_items(in_sum, source_fee, fee_override, default_divisor)) if percent is not None else 0

    warnings: List[Dict[str, str]] = []
    if percent is None:
        warnings.append(_warning(PERCENT_REQUIRED, warning_message(PERCENT_REQUIRED)))
    if fee is None or no_price:
        warnings.append(_warning(NO_FEE, warning_message(NO_FEE)))
    if pending_excused:
        warnings.append(_warning(EXCUSE_PENDING, warning_message(EXCUSE_PENDING, pending_excused=pending_excused)))
    if unpaid_due:  # a free student (price 0) pays nothing, so "not paid" is no news
        warnings.append(_warning(UNPAID_LESSONS, warning_message(UNPAID_LESSONS, unpaid_due=unpaid_due, include_unpaid=include_unpaid)))

    used = {m.divisor or default_divisor for m in in_sum}
    line = dict(identity)
    line.update(
        {
            "monthly_fee": fee,
            "source_fee": source_fee,
            "fee_overridden": fee_override is not None,
            # where the price of the line comes from (group | override | none) and whether it changed inside the
            # month (then ``price_steps`` lists the first lesson ``date`` of every new price)
            "price_source": price_source,
            "price_changed": len(steps) > 1,
            "price_steps": [{"date": day, "amount": amount_} for day, amount_ in steps] if len(steps) > 1 else [],
            "no_price_lessons": no_price,
            "unpaid_due": unpaid_due,
            "percent": format_percent(percent) if percent is not None else None,
            # one D for the whole line, or None when lessons of both kinds are in it (each mark has its own)
            "divisor": next(iter(used)) if len(used) == 1 else (default_divisor if not used else None),
            "marks": [m.as_dict() for m in marks],
            "counted": len(paid),
            "unpaid": len(unpaid),
            "undecided": sum(1 for m in marks if m.state == UNDECIDED),      # #154: lessons whose payment is not decided yet (not in the sum)
            "no_pay": sum(1 for m in marks if m.state == NO_PAY),            # #154: lessons the owner / the teacher left without pay
            "pending_excused": pending_excused,
            "include_unpaid": bool(include_unpaid),
            "written_off": written_off,  # LOGIC-A (decision 5): counted lessons that a write-off of the centre covers
            "amount": amount,
            "warnings": warnings,
        }
    )
    return line


def marks_of(line: Mapping[str, Any]) -> List[Mark]:
    return [Mark.from_dict(item) for item in line.get("marks", ())]


def recompute_line(
    line: Mapping[str, Any],
    *,
    percent: Optional[Decimal],
    fee_override: Optional[int],
    reset_fee: bool = False,
    include_unpaid: Optional[bool] = None,
    default_divisor: int = DEFAULT_DIVISOR,
) -> Dict[str, Any]:
    """The same line after the owner changed its fee / percent / "include unpaid" - from the saved marks only.

    ``fee_override`` None keeps the saved fee (overwritten or not); ``reset_fee`` drops an overwrite and
    goes back to the fee of the membership as it was when the line was calculated (``source_fee``).
    """
    if reset_fee:
        override = None
    elif fee_override is not None:
        override = fee_override
    else:
        override = line.get("monthly_fee") if line.get("fee_overridden") else None
    identity = {
        key: line.get(key)
        for key in (
            "line_key", "membership_id", "student_id", "student_name", "display_id",
            "group_id", "group_name", "lesson_type", "lesson_time",
        )
    }
    return compute_line(
        identity,
        marks_of(line),
        source_fee=line.get("source_fee"),
        fee_override=override,
        include_unpaid=bool(line.get("include_unpaid")) if include_unpaid is None else include_unpaid,
        percent=percent,
        pending_excused=int(line.get("pending_excused") or 0),
        default_divisor=default_divisor,
        price_source=line.get("price_source"),
    )


# --------------------------------------------------------------- lessons of a line ----

BlockKey = Tuple[Any, Any]                       # (group_id, lesson_type) - the block of the sheet
LessonKey = Tuple[Any, Any, str, str]            # (group_id, lesson_type, date, lesson_id)


def _line_shares(line: Mapping[str, Any], default_divisor: int) -> List[Tuple[Mark, Fraction]]:
    """``(mark, exact share)`` of every lesson in the sum of a computed / saved line; the share is ``price * p / 100 / D`` (0 without a price).
    The marks, the price and the ticks are read by the same helpers as ``compute_line`` (``split_marks`` / ``sum_items``)."""
    fee_override = line.get("monthly_fee") if line.get("fee_overridden") else None
    _, _, in_sum = split_marks(marks_of(line), bool(line.get("include_unpaid")))
    items = sum_items(in_sum, line.get("source_fee"), fee_override, default_divisor)
    percent = line.get("percent")
    share = Fraction(Decimal(percent)) / 100 if percent is not None else Fraction(0)
    out: List[Tuple[Mark, Fraction]] = []
    for mark, (fee, divisor) in zip(in_sum, items):
        if divisor < 1:
            raise ValueError("divisor must be positive")
        out.append((mark, Fraction(fee) * share / divisor if fee else Fraction(0)))
    return out


def line_lesson_amounts(line: Mapping[str, Any], default_divisor: int = DEFAULT_DIVISOR) -> Dict[Tuple[str, str], Optional[int]]:
    """``{(date, lesson_id): whole sum}`` of the lessons in the sum of ONE line; the sums add up to ``line["amount"]``.

    The line is rounded ONCE (``lessons_amount``); that whole sum is shared among its lessons in proportion to their exact shares by the
    method of the largest remainders, equal remainders by ``(date, lesson_id)`` ascending.  A frozen line whose lessons do not add up to its
    saved amount (a sheet saved without the price of a mark) gives ``None`` for each lesson: no sum is guessed."""
    shares = _line_shares(line, default_divisor)
    total = round_half_up(sum((share for _, share in shares), Fraction(0)))
    keys = [(m.day.isoformat(), m.lesson_id) for m, _ in shares]
    if total != int(line["amount"]):
        logger.warning("payroll line %s: the lessons add up to %s, the line says %s - lessons go without a sum", line.get("line_key") or line.get("membership_id"), total, line["amount"])
        return {key: None for key in keys}
    floors = [share.numerator // share.denominator for _, share in shares]
    left = total - sum(floors)
    order = sorted(range(len(shares)), key=lambda i: (-(shares[i][1] - floors[i]), keys[i]))
    result = dict(zip(keys, floors))
    for i in order[:left]:
        result[keys[i]] += 1
    return result


def _per_block(lines: Iterable[Mapping[str, Any]], default_divisor: int) -> Dict[LessonKey, List[Optional[int]]]:
    cells: Dict[LessonKey, List[Optional[int]]] = {}
    for line in lines:
        for (day, lesson_id), amount in line_lesson_amounts(line, default_divisor).items():
            cells.setdefault((line["group_id"], line["lesson_type"], day, lesson_id), []).append(amount)
    return cells


def lesson_numbers(lines: Iterable[Mapping[str, Any]], default_divisor: int = DEFAULT_DIVISOR) -> Dict[LessonKey, Tuple[Optional[int], int]]:
    """``{(group_id, lesson_type, date, lesson_id): (sum, marks in the sum)}`` of every lesson of every block in ONE pass over the lines (the warning of a frozen line is written once).  The sum is the
    sum of the sums of the lines on the lesson (``None``: a frozen line without the price of a mark is in it, see ``line_lesson_amounts``); the number is how many marks (students) of the lesson are
    in the sum - counted, pending excuse, and the unpaid ones with the owner's tick.  Invariants: the lessons of a line add up to the line, of a block to the block (``group_blocks``), all to ``sheet_total``."""
    return {key: (None if None in parts else sum(parts), len(parts)) for key, parts in _per_block(lines, default_divisor).items()}


def lesson_amounts(lines: Iterable[Mapping[str, Any]], default_divisor: int = DEFAULT_DIVISOR) -> Dict[LessonKey, Optional[int]]:
    """The sum of every lesson of every block (``lesson_numbers`` without the number of marks)."""
    return {key: amount for key, (amount, _count) in lesson_numbers(lines, default_divisor).items()}


def lesson_counted(lines: Iterable[Mapping[str, Any]], default_divisor: int = DEFAULT_DIVISOR) -> Dict[LessonKey, int]:
    """How many marks (students) of a lesson of a block are in the sum (``lesson_numbers`` without the sums)."""
    return {key: count for key, (_amount, count) in lesson_numbers(lines, default_divisor).items()}


def lesson_places(lines: Iterable[Mapping[str, Any]]) -> Set[Tuple[Any, str, str]]:
    """``{(group_id, date, lesson_id)}`` of the lessons that have at least one mark in the sum of the lines - from the marks only: no price, no rounding, no warning (the list of months counts with it)."""
    out: Set[Tuple[Any, str, str]] = set()
    for line in lines:
        for mark in split_marks(marks_of(line), bool(line.get("include_unpaid")))[2]:
            out.add((line["group_id"], mark.day.isoformat(), mark.lesson_id))
    return out


def unpaid_lesson_places(lines: Iterable[Mapping[str, Any]]) -> Set[Tuple[Any, str, str]]:
    """``{(group_id, date, lesson_id)}`` of the lessons with a mark that is out of the sum ONLY because the student has not paid (the owner's tick «начислить» is not set)."""
    out: Set[Tuple[Any, str, str]] = set()
    for line in lines:
        if line.get("include_unpaid"):
            continue
        for mark in split_marks(marks_of(line), False)[1]:
            out.add((line["group_id"], mark.day.isoformat(), mark.lesson_id))
    return out


def unit_range(lines: Iterable[Mapping[str, Any]], default_divisor: int = DEFAULT_DIVISOR) -> Optional[Dict[str, int]]:
    """The unit of the calculation of a block: ``{"min", "max"}`` of the DIFFERENT exact shares of its lessons (``price * p / 100 / D``), rounded only
    here for the display.  A zero share (a free student, no price) is not in it; no share at all - ``None``."""
    shares = {share for line in lines for _, share in _line_shares(line, default_divisor) if share}
    if not shares:
        return None
    return {"min": round_half_up(min(shares)), "max": round_half_up(max(shares))}


# ----------------------------------------------------------------- sheets ----


def sheet_total(lines: Iterable[Mapping[str, Any]]) -> int:
    return sum(int(line["amount"]) for line in lines)


def sheet_counters(lines: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    """Totals and the counters behind the warnings of a sheet, from its lines."""
    return {
        "total_amount": sheet_total(lines),
        "counted": sum(int(line["counted"]) for line in lines),
        "undecided": sum(int(line.get("undecided") or 0) for line in lines),
        "written_off": sum(int(line.get("written_off") or 0) for line in lines),
        # lessons nobody paid for - not counting the free lessons (price 0): they owe nothing
        "unpaid": sum(_unpaid_due(line) for line in lines),
        # how many different students have such lessons ("9 учеников не оплатили часть уроков (140 посещений)")
        "unpaid_students": len({line["student_id"] for line in lines if _unpaid_due(line) > 0}),
        "pending_excused": sum(int(line["pending_excused"]) for line in lines),
        # lines that have lessons to pay for but no price (a line without lessons costs nothing either way)
        "no_fee": sum(1 for line in lines if _lacks_price(line)),
    }


def _unpaid_due(line: Mapping[str, Any]) -> int:
    if line.get("unpaid_due") is not None:
        return int(line["unpaid_due"])
    return int(line["unpaid"]) if line.get("monthly_fee") != 0 else 0  # a line saved before #105


def _lacks_price(line: Mapping[str, Any]) -> bool:
    if line.get("no_price_lessons") is not None:
        return int(line["no_price_lessons"]) > 0
    return line.get("monthly_fee") is None and bool(line["counted"] or line["unpaid"])  # saved before #105


def group_blocks(lines: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Blocks of the sheet - one per group, in the order of the lines: the date columns and the subtotals."""
    blocks: Dict[Any, Dict[str, Any]] = {}
    for line in lines:
        key_of_block = (line["group_id"], line["lesson_type"])  # a group that changed its type inside the month has two blocks
        block = blocks.get(key_of_block)
        if block is None:
            block = blocks[key_of_block] = {
                "group_id": line["group_id"],
                "group_name": line["group_name"],
                "lesson_type": line["lesson_type"],
                "lesson_time": line.get("lesson_time"),
                "percent": line.get("percent"),
                "dates": [],
                "line_count": 0,
                "counted": 0,
                "unpaid": 0,
                "total_amount": 0,
            }
            block["_seen"] = set()
        for mark in line.get("marks", ()):
            key = (mark["date"], mark["lesson_id"])
            if key not in block["_seen"]:
                block["_seen"].add(key)
                block["dates"].append({"date": mark["date"], "lesson_id": mark["lesson_id"]})
        block["line_count"] += 1
        block["counted"] += int(line["counted"])
        block["unpaid"] += int(line["unpaid"])
        block["total_amount"] += int(line["amount"])
    result = []
    groups_kinds: Dict[str, int] = {}
    for gid, _kind in blocks:
        groups_kinds[gid] = groups_kinds.get(gid, 0) + 1
    for (gid, kind), block in blocks.items():
        block["block_key"] = f"{gid}:{kind}" if groups_kinds[gid] > 1 else gid
    for block in blocks.values():
        block.pop("_seen")
        block["dates"].sort(key=lambda item: (item["date"], item["lesson_id"]))
        result.append(block)
    return result


# ------------------------------------------------------------------- diff ----

_COMPARED = ("monthly_fee", "percent", "counted", "unpaid", "pending_excused", "amount", "price_steps")
_LABELS = {
    "monthly_fee": "цена в месяц",
    "percent": "процент",
    "counted": "засчитано",
    "unpaid": "не оплачено",
    "pending_excused": "уважительные ожидают",
    "amount": "заработано",
    "price_steps": "цена по дням изменилась",  # only the per-day prices differ (same last price, same total)
}


def _value(line: Mapping[str, Any], key: str) -> Any:
    """A compared field; a sheet saved before #105 has no ``price_steps``: that is the same as no change of the price."""
    value = line.get(key)
    return (value or []) if key == "price_steps" else value


def _marks_key(line: Mapping[str, Any]) -> list:
    """The lessons that mean something for the student; a blank column (not in the group) is not a change."""
    return sorted(
        (m["date"], m["lesson_id"], m["state"], m.get("divisor") or 0)
        for m in line.get("marks", ())
        if m["state"] != NOT_IN_GROUP
    )


def diff_lines(
    saved: Sequence[Mapping[str, Any]], fresh: Sequence[Mapping[str, Any]]
) -> List[Dict[str, Any]]:
    """Lines that differ between a saved sheet and a fresh calculation, by membership.

    ``status``: ``changed`` / ``added`` (only in the fresh calculation) / ``removed`` (only in the sheet).
    Unchanged lines are not listed.
    """
    old = {_key(line): line for line in saved}
    new = {_key(line): line for line in fresh}
    out: List[Dict[str, Any]] = []

    def brief(line: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
        return None if line is None else {key: _value(line, key) for key in _COMPARED}

    for line_key in sorted(set(old) | set(new), key=lambda k: (_sort_name(old.get(k) or new.get(k)), k)):
        a, b = old.get(line_key), new.get(line_key)
        if a is not None and b is not None:
            changes = [key for key in _COMPARED if _value(a, key) != _value(b, key)]
            if not changes and _marks_key(a) != _marks_key(b):
                changes = ["marks"]
            if not changes:
                continue
            status = "changed"
        else:
            status = "added" if a is None else "removed"
            changes = []
        ref = b if b is not None else a
        out.append(
            {
                "line_key": line_key,
                "membership_id": ref["membership_id"],
                "student_name": ref.get("student_name"),
                "group_name": ref.get("group_name"),
                "status": status,
                "changes": [_LABELS.get(key, "отметки") for key in changes],
                "saved": brief(a),
                "fresh": brief(b),
                "delta_amount": int((b or {}).get("amount", 0)) - int((a or {}).get("amount", 0)),
            }
        )
    return out


def fee_changed(row: Mapping[str, Any]) -> bool:
    """A row of ``diff_lines`` that is ``changed`` and whose price of the month differs (UZ-P0 С2): read from the two ``brief`` of the row, not from the words of ``changes``."""
    saved, fresh = row.get("saved"), row.get("fresh")
    return row.get("status") == "changed" and saved is not None and fresh is not None and saved.get("monthly_fee") != fresh.get("monthly_fee")


def _key(line: Mapping[str, Any]) -> str:
    """The identity of a line: ``<membership>`` or ``<membership>:<type>`` (a sheet saved before LOGIC-A has the membership only)."""
    return line.get("line_key") or line["membership_id"]


def _sort_name(line: Optional[Mapping[str, Any]]) -> str:
    return f"{(line or {}).get('group_name') or ''}\u0000{(line or {}).get('student_name') or ''}"
