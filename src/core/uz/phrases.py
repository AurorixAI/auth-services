"""Twins: the Uzbek phrase of a Russian function that BUILDS a phrase from parts, where the Uzbek word order differs (UZ-С1 п. 7).

``@uz_twin("payments_texts.money", fp="…")`` over a function with the SAME arguments as the Russian one.  The processing hands the Russian function to the twin when it is
DEFINED (``runtime._uz_twin_``): the Russian result is computed first (the list of the request is off meanwhile), then the twin writes the pair.  A twin gets plain values only
(a text argument goes through ``u()``: the pair of the request or a constant; a person's text through ``u(x, data=True)``); it never touches a calculation, a session or the database.
``fp`` is the fingerprint of the Russian function (``fingerprint_of``): the guard is red when the Russian function changed.  Words: ``artifacts/uz-translate/server/edit/twins_*.md``.
"""
from __future__ import annotations

import ast
import hashlib
import pathlib
from typing import Callable, List, Optional, Tuple

from src.core.text import cap_first, low_first
from src.core.uz.registry import TWINS, Twin
from src.core.uz.runtime import Refuse, u  # noqa: F401  (u is for the twins below)

NBSP = "\u00a0"
SRC = pathlib.Path(__file__).resolve().parent.parent.parent


def uz_twin(name: str, fp: Optional[str] = None, numbers: str = "digits") -> Callable:
    """Register a twin.  ``numbers="words"`` says that a number stands as a WORD in the Uzbek text: the check of the numbers is skipped for it."""
    def register(fn):
        TWINS[name] = Twin(name, fn, fp, numbers)
        return fn

    return register


# ------------------------------------------------------------------------------------------------------------------------------ fingerprints


def _function_node(path: pathlib.Path, name: str):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    return None


def fingerprint_of(name: str) -> Optional[str]:
    """The fingerprint of the Russian function ``module.function``: the parse of it without comments and without its docstring (a change of words in the description does not count)."""
    module, func = name.rsplit(".", 1)
    paths = [p for p in SRC.rglob(module + ".py") if "/core/uz/" not in str(p)]
    if len(paths) != 1:
        return None
    node = _function_node(paths[0], func)
    if node is None:
        return None
    if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str):
        node.body = node.body[1:] or [ast.Pass()]
    node.decorator_list = []
    dump = ast.dump(node, include_attributes=False).replace(", type_params=[]", "")      # 3.12 prints the empty type parameters, 3.11 has none: the same fingerprint on both
    return hashlib.sha1(dump.encode("utf-8")).hexdigest()[:12]


def verify_fingerprints() -> List[Tuple[str, str]]:
    errors = []
    for name, tw in sorted(TWINS.items()):
        now = fingerprint_of(name)
        if now is None:
            errors.append((name, "the Russian function of this twin is not found (renamed, moved, or two files of the name): fix the name of the twin"))
        elif tw.fp != now:
            errors.append((name, f"the Russian function changed (or the twin has no fingerprint): look at the twin, then set fp=\"{now}\""))
    return errors


# ------------------------------------------------------------------------------------------------------------------------------ the words

MONTHS = ("yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr")
MONTHS_SHORT = ("yan.", "fev.", "mar.", "apr.", "may", "iyun", "iyul", "avg.", "sent.", "okt.", "noy.", "dek.")
COVER_WORDS = {"forgiven": "qarz kechirilgan", "recalc": "toʻlov kerak emas"}          # the default: «toʻlangan»


def num(amount: int) -> str:
    return f"{amount:,}".replace(",", NBSP)


def money(amount: int) -> str:
    return num(amount) + NBSP + "soʻm"


def ddmm(day) -> str:
    return day.strftime("%d.%m")


def day_(d) -> str:
    return f"{d.day}-{MONTHS[d.month - 1]}"


def span(first, last) -> str:
    if first == last:
        return day_(first)
    if (first.year, first.month) == (last.year, last.month):
        return f"{first.day}–{last.day}-{MONTHS[last.month - 1]}"
    return f"{day_(first)} – {day_(last)}"


def short_span(first, last) -> str:
    mon = lambda d: MONTHS_SHORT[d.month - 1]          # noqa: E731
    if first == last:
        return f"{first.day}-{mon(first)}"
    if (first.year, first.month) == (last.year, last.month):
        return f"{first.day}–{last.day}-{mon(last)}"
    return f"{first.day}-{mon(first)} – {last.day}-{mon(last)}"


def cover(day, kind: Optional[str]) -> str:
    """«15.11 gacha toʻlangan» / «… qarz kechirilgan» / «… toʻlov kerak emas»: the date goes in front of the word."""
    return f"{ddmm(day)} gacha {COVER_WORDS.get(kind or '', 'toʻlangan')}"


def ta_dars(n: int) -> str:
    return f"{n} ta dars"


def year_month(day) -> str:
    """«2026-yil noyabr»: the month with its year, no ending (the dictionary and the twins put «-dan boshlab», « uchun» after it)."""
    return f"{day.year}-yil {MONTHS[day.month - 1]}"


# ------------------------------------------------------------------------------------------------------------------------------ payments_texts: the helpers (twins_s1b «Помощники»)


@uz_twin("payments_texts.money", fp="347c1af63d5e")
def _money(amount):
    return money(amount)


@uz_twin("payments_texts.day_genitive", fp="1ce9ad7868b8")
def _day_genitive(day):
    return day_(day)


@uz_twin("payments_texts.span_text", fp="f58cbea8ce00")
def _span_text(first, last):
    return span(first, last)


@uz_twin("payments_texts.short_span_text", fp="5701c8ae4b98")
def _short_span_text(first, last):
    return short_span(first, last)


# ------------------------------------------------------------------------------------------------------------------------------ coverage and purpose (rows 7-15, 39, 64-65)


@uz_twin("payments_texts.cover_text", fp="d00dd8fc883a")
def _cover_text(kind, day):
    return cover(day, kind) if day else None


@uz_twin("payments_texts.paid_until_text", fp="e2e08302aef9")
def _paid_until_text(day):
    return cover(day, None) if day else None


@uz_twin("payments_texts.left_text", fp="f85d474445de")
def _left_text(day):
    return f"ketgan: {ddmm(day)}"


@uz_twin("payments_texts.debt_sub", fp="f9bbe9706093")
def _debt_sub(overdue_days, paid_until, kind=None, left_on=None):
    parts = []
    if left_on:
        parts.append(f"ketgan: {ddmm(left_on)}")
    if overdue_days:
        parts.append(f"{overdue_days} kun kechikkan")
    if paid_until:
        parts.append(cover(paid_until, kind))
    return " · ".join(parts) or None


@uz_twin("payments_texts.debt_text", fp="f4bada359e5b")
def _debt_text(amount, lessons=None):
    return f"Qarz {money(amount)}" + (f" · {ta_dars(lessons)}" if lessons else "")


@uz_twin("payments_texts.due_text", fp="3a075d823fd8")
def _due_text(amount, lessons=None):
    return f"Toʻlanishi kerak: {money(amount)}" + (f" · {ta_dars(lessons)}" if lessons else "")


@uz_twin("payments_texts.advance_text", fp="ce5629f9dd25")
def _advance_text(amount):
    return f"Oldindan toʻlov {money(amount)}"


@uz_twin("payments_texts.paid_forward_text", fp="0faa2d283a13")
def _paid_forward_text(amount):
    return f"oldindan toʻlangan: {money(amount)}"


@uz_twin("payments_texts.lessons_left_text", fp="3041e8f5763d")
def _lessons_left_text(left):
    return f"{left} ta dars qoldi"


@uz_twin("payments_texts.due_until_words", fp="4088c0b1ed5a")
def _due_until_words(day, today):
    if day == today:
        return "bugun oxirgi kun"
    if (day - today).days == 1:
        return f"ertagacha, {ddmm(day)}"
    return f"{ddmm(day)} gacha"


@uz_twin("payments_texts.due_until_phrase", fp="df3698055f4c")
def _due_until_phrase(day, today):
    if day == today:
        return "bugun"
    if (day - today).days == 1:
        return f"ertaga, {ddmm(day)}"
    return ddmm(day)


# ------------------------------------------------------------------------------------------------------------------------------ the window of a payment: partial, after, summary (rows 16-47)


@uz_twin("payments_texts.partial_cover_text", fp="fa43d3629f9b")
def _partial_cover_text(paid, forgiven, charge, debt, due, due_until):
    parts = []
    if paid > 0:
        parts.append(f"toʻlangan: {num(paid)} / {money(charge)}")
    if forgiven > 0:
        parts.append(f"qarz kechirilgan: {money(forgiven)}" if paid > 0 else f"qarz kechirilgan: {num(forgiven)} / {money(charge)}")
    if debt > 0:
        parts.append(f"qarz {money(debt)}")
    if due > 0:
        parts.append(f"toʻlanishi kerak: {money(due)}" + (f" ({ddmm(due_until)} gacha)" if due_until else ""))
    return " · ".join(parts)


@uz_twin("payments_texts.after_text", fp="3e31b36caa65")
def _after_text(debt, due, paid_until, lessons_left=None, advance=0, kind=None):
    parts = [f"qarz — {money(debt)}" if debt > 0 else None, f"toʻlanishi kerak — {money(due)}" if due > 0 else None]
    if any(parts):
        return "Toʻlovdan keyin qoladi: " + " · ".join(p for p in parts if p)
    if lessons_left:
        return f"{lessons_left} ta dars qoldi"
    if paid_until:
        return cover(paid_until, kind)
    return f"Oldindan toʻlov {money(advance)}" if advance > 0 else "Hammasi toʻlangan"


@uz_twin("payments_texts.summary_text", fp="0d00ffcc67b0")
def _summary_text(*, debt_paid, debt_before, due_paid, due_before, advance, debt_after, paid_until_after, advance_periods=(), lessons=None, kind=None, partial=None):
    parts = []
    if debt_paid:
        parts.append(f"Qarz toʻliq yopiladi: {money(debt_paid)}" if debt_paid >= debt_before else f"Qarz qisman yopiladi: {money(debt_before)} ichidan {money(debt_paid)}")
    if due_paid:
        parts.append(f"«Toʻlanishi kerak» toʻliq yopiladi: {money(due_paid)}" if due_paid >= due_before else f"«Toʻlanishi kerak» qisman yopiladi: {money(due_before)} ichidan {money(due_paid)}")
    if lessons is None and advance:
        where = "keyingi davr" if len(advance_periods) <= 1 else "keyingi davrlar"
        if advance_periods:
            first, last = advance_periods[0][0], advance_periods[-1][1]
            where += f" ({ddmm(first)}–{ddmm(last)})" if first != last else f" ({ddmm(first)})"
        parts.append(f"Ortiqcha toʻlov {money(advance)} → {where} uchun oldindan toʻlov")
    head = cap_first(" · ".join(parts)) if parts else ""
    if lessons is not None:
        covered, left = lessons
        tail = f"toʻlangan darslar: {covered}, shundan qolgani: {left}"
        text = f"{head} → {tail}" if head else cap_first(tail)
        if debt_after:
            text += f" · toʻlanmay qoladi: {money(debt_after)}"
        if advance:
            text += f" · oldindan toʻlov {money(advance)}"
        return text
    if partial:
        partial_uz = u(partial)
        return f"{head} → {partial_uz}" if head else cap_first(partial_uz)
    if advance and paid_until_after is not None:
        return f"{head}, {cover(paid_until_after, kind)}"
    if paid_until_after is not None:
        text = f"{head} → {cover(paid_until_after, kind)}" if head else cover(paid_until_after, kind)
    else:
        text = head
    if debt_after:
        text += f" · toʻlanmay qoladi: {money(debt_after)}"
    return text


# ------------------------------------------------------------------------------------------------------------------------------ the receipt (rows 56-63)


@uz_twin("payments_texts.receipt_state_text", fp="4f31fb065671")
def _receipt_state_text(debt, advance, cover=None, partial=False, closed=False, forward=None):
    if closed:
        return "hisob-kitob yopilgan"
    cover_uz = u(cover) if cover else None            # the pair of the phrase of the coverage (cover_text / partial_cover_text twins): none -> the whole phrase stays Russian
    if partial and cover:
        return cover_uz
    parts = [f"toʻlanmagan: {money(debt)}" if debt else (f"oldindan toʻlov {money(advance)}" if advance else "hammasi toʻlangan")]
    if forward and (debt or not advance):
        forward_uz = u(forward)
        cover_uz = f"{cover_uz} · {forward_uz}" if cover_uz else forward_uz
    if cover_uz:
        parts.append(cover_uz)
    return ", ".join(parts)


@uz_twin("payments_texts.delta_text", fp="bf6d5cec9c5b")
def _delta_text(pct, previous_ref):
    return f"{u(previous_ref)} {abs(pct)}%"


# ------------------------------------------------------------------------------------------------------------------------------ the rows of a list, the purpose of a payment (rows 64-73, 142-151)

WEEKDAYS = ("du", "se", "cho", "pa", "ju", "sha", "ya")


@uz_twin("payments_texts.open_both_text", fp="4397974a1c47")
def _open_both_text(debt, due):
    return f"{u(debt)} · {low_first(u(due))}"


@uz_twin("payments_texts.debt_also_text", fp="876f65f6a2bd")
def _debt_also_text(debt, lessons, overdue_days):
    head = "va yana qarz " + money(debt) + (f" · {ta_dars(lessons)}" if lessons else "")
    return head + (f" · {overdue_days} kun kechikkan" if overdue_days else "")


@uz_twin("payments_texts.due_also_text", fp="7158357e633d")
def _due_also_text(amount, lessons, until, words=None):
    head = "va yana toʻlanishi kerak: " + money(amount) + (f" · {ta_dars(lessons)}" if lessons else "")
    if words:
        return head + f" · {u(words)}"
    if until is None:
        return head
    return head + f" · {ddmm(until)} gacha"


@uz_twin("payments_texts.allocation_label", fp="f37f48492982")
def _allocation_label(*, bucket, closes, start, end, package_no=None):
    span_ = ddmm(start) if start == end else f"{ddmm(start)}–{ddmm(end)}"
    closed = "yopildi" if closes else "qisman yopildi"
    if package_no is not None:
        what = f"№{package_no} ({span_})"
        if bucket == "past_debt":
            return f"Paket {what} uchun qarz {closed}"
        if bucket == "current":
            return f"Joriy paket uchun — {what}"
        return f"Oldindan toʻlov — paket {what}"
    if bucket == "past_debt":
        return f"{span_} uchun qarz {closed}"
    if bucket == "current":
        return f"Joriy davr uchun ({span_})"
    return f"{span_} uchun oldindan toʻlov"


@uz_twin("payments_texts.series_dates_text", fp="25c90ac54c4d")
def _series_dates_text(dates):
    names = [f"{WEEKDAYS[d.weekday()]} {ddmm(d)}" for d in dates]
    return ", ".join(names) if len(names) <= 3 else f"{names[0]} va yana {len(names) - 1} ta"


@uz_twin("payments_texts.series_label", fp="3812ddaaa93d")
def _series_label(dates, closes):
    return f"Yangi darslar uchun qarz {'yopildi' if closes else 'qisman yopildi'} ({_series_dates_text(dates)})"


@uz_twin("payments_texts.opening_label", fp="1328780fc01a")
def _opening_label(day, closes):
    return f"Boshlangʻich qarz ({day.strftime('%d.%m.%Y')}) {'yopildi' if closes else 'qisman yopildi'}"


# ------------------------------------------------------------------------------------------------------------------------------ the window of a payment that went stale, the price of another period (rows 48-55)


@uz_twin("payments_texts.stale_text", fp="6cb409cb1b1c")
def _stale_text(kind, was, now):
    if kind == "pay_unpaid" and now == 0:
        return f"Oyna ochiq turgan vaqtda toʻlov allaqachon kiritildi: {money(was)} toʻlanishi kerak edi, hozir toʻlanadigan summa yoʻq."
    if kind in ("pay_unpaid", "pay_advance"):
        what = "toʻlanishi kerak boʻlgan summa oʻzgardi" if kind == "pay_unpaid" else "oʻquvchining oldindan toʻlovi oʻzgardi"
        return f"Oyna ochiq turgan vaqtda {what}: avval {money(was)} edi, hozir {money(now)}. Tekshiring va «Kiritish» tugmasini yana bosing."
    lead = {"debt": "Summa oʻzgardi — yangilang", "refundable": "Qaytariladigan summa oʻzgardi", "advance": "Oldindan toʻlov oʻzgardi"}[kind]
    return f"{lead}: avval {money(was)} edi, hozir {money(now)}"


@uz_twin("payments_texts.price_change_warning", fp="29de2eece073")
def _price_change_warning(start, end, amount, current):
    more = "koʻproq" if amount < current else "kamroq"
    span_ = ddmm(start) if start == end else f"{ddmm(start)}–{ddmm(end)}"
    return f"{span_} davrining narxi — {money(amount)} (hozir {money(current)}): oldindan toʻlov bu davrda {more} kunga yetadi"


@uz_twin("payments_texts.pay_due_changed_text", fp="dacb380bafae")
def _pay_due_changed_text(before, after, to_due, to_debt):
    what = []
    if before["days"] != after["days"]:
        what.append(f"{before['days']} → {after['days']} kun")
    if before["lessons"] != after["lessons"]:
        what.append(f"ruxsat etilgan toʻlanmagan darslar {before['lessons']} → {after['lessons']}")
    counts = f". «Toʻlanishi kerak» holatiga oʻtadi: {to_due}; qarzdor boʻladi: {to_debt}" if to_due is not None and to_debt is not None else ""
    return "Toʻlov muddati oʻzgartirildi: " + "; ".join(what) + counts + ". Summalar oʻzgarmaydi"


# ------------------------------------------------------------------------------------------------------------------------------ the months and the day of a change (UZ-С2: used by the money and by the payroll alike)


@uz_twin("centre_policy.month_words", fp="8ced46498e71")
def _month_words(first):
    """«декабря 2026» -> «2026-yil dekabr oyi»: «с {0}» of the dictionary is «{0}dan boshlab» («2026-yil dekabr oyidan boshlab»), the bare field is «2026-yil dekabr oyi»."""
    return f"{year_month(first)} oyi"


@uz_twin("closed_period.month_title", fp="db3ddfdcb431")
def _closed_period_month_title(first):
    return year_month(first)


@uz_twin("xlsx_style.month_title", fp="d77c7dc77e72")
def _xlsx_month_title(key):
    return f"{key[:4]}-yil {MONTHS[int(key[5:7]) - 1]}"


@uz_twin("payroll_price_base._day_words", fp="4ca81f95642a")
def _day_words(first):
    """«1 января» -> «1-yanvar»: the day a change acts from (always the 1st); the dictionary puts the rest («Oʻzgartirish — {0}»)."""
    return day_(first)
