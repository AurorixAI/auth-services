"""Twins: the Uzbek phrase of a Russian function that BUILDS a phrase from parts, where the Uzbek word order differs (UZ-С1 п. 7).

``@uz_twin("payments_texts.money", fp="…")`` over a function with the SAME arguments as the Russian one.  The processing hands the Russian function to the twin when it is
DEFINED (``runtime._uz_twin_``): the Russian result is computed first (the list of the request is off meanwhile), then the twin writes the pair.  A twin gets plain values only
(a text argument goes through ``u()``: the pair of the request or a constant; a person's text through ``u(x, data=True)``); it never touches a calculation, a session or the database.
``fp`` is the fingerprint of the Russian function (``fingerprint_of``): the guard is red when the Russian function changed.  Words: ``artifacts/uz-translate/server/edit/twins_*.md``.
"""
from __future__ import annotations

import ast
import copy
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


def _read(path: pathlib.Path) -> str:
    """The source of a module (a test puts another text here to see what the fingerprint notices)."""
    return path.read_text(encoding="utf-8")


def _module_file(dotted: str) -> Optional[pathlib.Path]:
    """``src.auth.payments_texts`` -> the file of the module (or the ``__init__`` of the package); only ``src``, never the layer itself, the standard library or an installed package."""
    if not dotted.startswith("src.") or dotted.startswith("src.core.uz"):
        return None
    base = SRC.parent / pathlib.Path(*dotted.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


_LITERAL = (ast.Constant, ast.Dict, ast.List, ast.Tuple, ast.Set, ast.JoinedStr, ast.FormattedValue, ast.Name, ast.UnaryOp, ast.BinOp, ast.operator, ast.unaryop, ast.expr_context)


def _is_table(value: ast.AST) -> bool:
    """A value made of literals and names only: a word, a sentence, a table of words (``{UNCONFIRMED: "ждёт подтверждения"}`` too); never a call."""
    return not isinstance(value, ast.Name) and all(isinstance(n, _LITERAL) for n in ast.walk(value))


def _imports(node: ast.ImportFrom, package: str) -> dict:
    """``{local name: (dotted module, name or None)}`` of one ``from … import …``."""
    base, found = node.module or "", {}
    if node.level:
        parts = package.split(".")
        parts = parts[: len(parts) - (node.level - 1)] if node.level > 1 else parts
        base = ".".join(parts + ([node.module] if node.module else []))
    for a in node.names:
        found[a.asname or a.name] = (f"{base}.{a.name}", None) if _module_file(f"{base}.{a.name}") else (base, a.name)
    return found


class _Module:
    """What the fingerprint needs of one module of ``src``: its functions, its tables of words, and the names it imports from other modules of ``src``."""

    def __init__(self, path: pathlib.Path) -> None:
        self.path = path
        self.functions: dict = {}
        self.constants: dict = {}
        self.package = ""
        self.names: dict = {}                # local name -> (dotted module, name or None): ``from src.auth import payments_texts as tx`` is (src.auth.payments_texts, None)
        package = ".".join(path.relative_to(SRC.parent).with_suffix("").parts)
        if path.name == "__init__.py":
            package = package[: -len(".__init__")]
        else:
            package = package.rsplit(".", 1)[0]
        self.package = package
        for node in ast.parse(_read(path)).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.functions[node.name] = node
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and getattr(node, "value", None) is not None:
                for t in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    pairs = zip(t.elts, node.value.elts) if isinstance(t, ast.Tuple) and isinstance(node.value, ast.Tuple) and len(t.elts) == len(node.value.elts) else [(t, node.value)]
                    self.constants.update({name.id: value for name, value in pairs if isinstance(name, ast.Name) and _is_table(value)})
            elif isinstance(node, ast.ImportFrom):
                self.names.update(_imports(node, package))
            elif isinstance(node, ast.Import):
                for a in node.names:
                    if a.asname:
                        self.names[a.asname] = (a.name, None)


_MODULES: dict = {}


def _module(path: pathlib.Path) -> _Module:
    key = (str(path), _read(path))
    m = _MODULES.get(key[0])
    if m is None or m[0] != key[1]:
        m = _MODULES[key[0]] = (key[1], _Module(path))
    return m[1]


def _dump(node: ast.AST) -> str:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        node = copy.deepcopy(node)                               # a copy: the original is shared between the calls (no ``unparse``: 3.11 and 3.12 write f-strings differently)
        if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str):
            node.body = node.body[1:] or [ast.Pass()]
        node.decorator_list = []
    return ast.dump(node, include_attributes=False).replace(", type_params=[]", "")      # 3.12 prints the empty type parameters, 3.11 has none: the same fingerprint on both


def _collect(path: pathlib.Path, func: str, seen: dict) -> None:
    """The source of the function and, transitively, of every function of ``src`` it calls and the value of every literal constant it reads (the library and the ORM are not followed)."""
    mod = _module(path)
    key = f"{path.relative_to(SRC.parent)}:{func}"
    if key in seen or func not in mod.functions:
        return
    node = mod.functions[func]
    seen[key] = _dump(node)
    _names_of(mod, path, node, seen)


def _names_of(mod: _Module, path: pathlib.Path, node: ast.AST, seen: dict) -> None:
    """Follow every name a function (or a table of words) reads; an import INSIDE the function counts as the imports of its module do."""
    names = dict(mod.names)
    for n in ast.walk(node):
        if isinstance(n, ast.ImportFrom):
            names.update(_imports(n, mod.package))
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            _follow(mod, names, path, n.id, None, seen)
        elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and isinstance(n.ctx, ast.Load):
            _follow(mod, names, path, n.value.id, n.attr, seen)


def _table(mod: _Module, path: pathlib.Path, name: str, seen: dict) -> None:
    key = f"{path.relative_to(SRC.parent)}={name}"
    if key not in seen:
        seen[key] = _dump(mod.constants[name])
        _names_of(mod, path, mod.constants[name], seen)


def _follow(mod: _Module, names: dict, path: pathlib.Path, name: str, attr: Optional[str], seen: dict) -> None:
    if attr is None:
        if name in mod.functions:
            return _collect(path, name, seen)
        if name in mod.constants:
            return _table(mod, path, name, seen)
    imported = names.get(name)
    if imported is None:
        return
    dotted, member = imported
    if attr is not None and member is None:                 # ``tx.cover_words``: a module alias and a name in it
        target, member = _module_file(dotted), attr
    elif attr is None and member is not None:                # ``from x import cover_words``
        target = _module_file(dotted)
    else:
        return
    if target is None:
        return
    other = _module(target)
    if member in other.functions:
        _collect(target, member, seen)
    elif member in other.constants:
        _table(other, target, member, seen)


def fingerprint_of(name: str) -> Optional[str]:
    """The fingerprint of the Russian function ``module.function``: its parse without comments and docstrings, PLUS the parse of every function of ``src`` it calls (by the name in its module, or
    through an alias of a module: ``tx.cover_words``), transitively, PLUS the value of every literal constant it reads.  A change of a helper or of a word table changes the fingerprint of the twin."""
    module, func = name.rsplit(".", 1)
    paths = [p for p in SRC.rglob(module + ".py") if "/core/uz/" not in str(p)]
    if len(paths) != 1 or func not in _module(paths[0]).functions:
        return None
    seen: dict = {}
    _collect(paths[0], func, seen)
    blob = "\n".join(f"{k}\t{v}" for k, v in sorted(seen.items()))
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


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


@uz_twin("payments_texts.money", fp="a561f2ce2865")
def _money(amount):
    return money(amount)


@uz_twin("payments_texts.day_genitive", fp="2050376a8de3")
def _day_genitive(day):
    return day_(day)


@uz_twin("payments_texts.span_text", fp="c3605bb5f4ce")
def _span_text(first, last):
    return span(first, last)


@uz_twin("payments_texts.short_span_text", fp="fcb02adef43f")
def _short_span_text(first, last):
    return short_span(first, last)


# ------------------------------------------------------------------------------------------------------------------------------ coverage and purpose (rows 7-15, 39, 64-65)


@uz_twin("payments_texts.cover_text", fp="f5cd3b0523bc")
def _cover_text(kind, day):
    return cover(day, kind) if day else None


@uz_twin("payments_texts.paid_until_text", fp="01da61f0b74b")
def _paid_until_text(day):
    return cover(day, None) if day else None


@uz_twin("payments_texts.left_text", fp="010ca97a7b71")
def _left_text(day):
    return f"ketgan: {ddmm(day)}"


@uz_twin("payments_texts.debt_sub", fp="83dc19ae31e6")
def _debt_sub(overdue_days, paid_until, kind=None, left_on=None):
    parts = []
    if left_on:
        parts.append(f"ketgan: {ddmm(left_on)}")
    if overdue_days:
        parts.append(f"{overdue_days} kun kechikkan")
    if paid_until:
        parts.append(cover(paid_until, kind))
    return " · ".join(parts) or None


@uz_twin("payments_texts.debt_text", fp="9a88c019b28f")
def _debt_text(amount, lessons=None):
    return f"Qarz {money(amount)}" + (f" · {ta_dars(lessons)}" if lessons else "")


@uz_twin("payments_texts.due_text", fp="d4790df36aa7")
def _due_text(amount, lessons=None):
    return f"Toʻlanishi kerak: {money(amount)}" + (f" · {ta_dars(lessons)}" if lessons else "")


@uz_twin("payments_texts.advance_text", fp="5e1e634df536")
def _advance_text(amount):
    return f"Oldindan toʻlov {money(amount)}"


@uz_twin("payments_texts.paid_forward_text", fp="0b21f7ff8778")
def _paid_forward_text(amount):
    return f"oldindan toʻlangan: {money(amount)}"


@uz_twin("payments_texts.lessons_left_text", fp="0d0df182ed0c")
def _lessons_left_text(left):
    return f"{left} ta dars qoldi"


@uz_twin("payments_texts.due_until_words", fp="33d39bbbcb8d")
def _due_until_words(day, today):
    if day == today:
        return "bugun oxirgi kun"
    if (day - today).days == 1:
        return f"ertagacha, {ddmm(day)}"
    return f"{ddmm(day)} gacha"


@uz_twin("payments_texts.due_until_phrase", fp="28df4c53199f")
def _due_until_phrase(day, today):
    if day == today:
        return "bugun"
    if (day - today).days == 1:
        return f"ertaga, {ddmm(day)}"
    return ddmm(day)


# ------------------------------------------------------------------------------------------------------------------------------ the window of a payment: partial, after, summary (rows 16-47)


@uz_twin("payments_texts.partial_cover_text", fp="9b72d0700867")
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


@uz_twin("payments_texts.after_text", fp="d1e4663732c0")
def _after_text(debt, due, paid_until, lessons_left=None, advance=0, kind=None):
    parts = [f"qarz — {money(debt)}" if debt > 0 else None, f"toʻlanishi kerak — {money(due)}" if due > 0 else None]
    if any(parts):
        return "Toʻlovdan keyin qoladi: " + " · ".join(p for p in parts if p)
    if lessons_left:
        return f"{lessons_left} ta dars qoldi"
    if paid_until:
        return cover(paid_until, kind)
    return f"Oldindan toʻlov {money(advance)}" if advance > 0 else "Hammasi toʻlangan"


@uz_twin("payments_texts.summary_text", fp="989aa1aa6828")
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


@uz_twin("payments_texts.receipt_state_text", fp="24c0f666d074")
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


@uz_twin("payments_texts.delta_text", fp="b53077abd29b")
def _delta_text(pct, previous_ref):
    return f"{u(previous_ref)} {abs(pct)}%"


# ------------------------------------------------------------------------------------------------------------------------------ the rows of a list, the purpose of a payment (rows 64-73, 142-151)

WEEKDAYS = ("du", "se", "cho", "pa", "ju", "sha", "ya")


@uz_twin("payments_texts.open_both_text", fp="137048fc1140")
def _open_both_text(debt, due):
    return f"{u(debt)} · {low_first(u(due))}"


@uz_twin("payments_texts.debt_also_text", fp="1009ee27296b")
def _debt_also_text(debt, lessons, overdue_days):
    head = "va yana qarz " + money(debt) + (f" · {ta_dars(lessons)}" if lessons else "")
    return head + (f" · {overdue_days} kun kechikkan" if overdue_days else "")


@uz_twin("payments_texts.due_also_text", fp="6dbb9982b771")
def _due_also_text(amount, lessons, until, words=None):
    head = "va yana toʻlanishi kerak: " + money(amount) + (f" · {ta_dars(lessons)}" if lessons else "")
    if words:
        return head + f" · {u(words)}"
    if until is None:
        return head
    return head + f" · {ddmm(until)} gacha"


@uz_twin("payments_texts.allocation_label", fp="a20dad0e1743")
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


@uz_twin("payments_texts.series_dates_text", fp="15e7dad79b21")
def _series_dates_text(dates):
    names = [f"{WEEKDAYS[d.weekday()]} {ddmm(d)}" for d in dates]
    return ", ".join(names) if len(names) <= 3 else f"{names[0]} va yana {len(names) - 1} ta"


@uz_twin("payments_texts.series_label", fp="fc5f5a05f418")
def _series_label(dates, closes):
    return f"Yangi darslar uchun qarz {'yopildi' if closes else 'qisman yopildi'} ({_series_dates_text(dates)})"


@uz_twin("payments_texts.opening_label", fp="2247f5c963ae")
def _opening_label(day, closes):
    return f"Boshlangʻich qarz ({day.strftime('%d.%m.%Y')}) {'yopildi' if closes else 'qisman yopildi'}"


# ------------------------------------------------------------------------------------------------------------------------------ the window of a payment that went stale, the price of another period (rows 48-55)


@uz_twin("payments_texts.stale_text", fp="277a5e5d3b13")
def _stale_text(kind, was, now):
    if kind == "pay_unpaid" and now == 0:
        return f"Oyna ochiq turgan vaqtda toʻlov allaqachon kiritildi: {money(was)} toʻlanishi kerak edi, hozir toʻlanadigan summa yoʻq."
    if kind in ("pay_unpaid", "pay_advance"):
        what = "toʻlanishi kerak boʻlgan summa oʻzgardi" if kind == "pay_unpaid" else "oʻquvchining oldindan toʻlovi oʻzgardi"
        return f"Oyna ochiq turgan vaqtda {what}: avval {money(was)} edi, hozir {money(now)}. Tekshiring va «Kiritish» tugmasini yana bosing."
    lead = {"debt": "Summa oʻzgardi — yangilang", "refundable": "Qaytariladigan summa oʻzgardi", "advance": "Oldindan toʻlov oʻzgardi"}[kind]
    return f"{lead}: avval {money(was)} edi, hozir {money(now)}"


@uz_twin("payments_texts.price_change_warning", fp="170d790aa28f")
def _price_change_warning(start, end, amount, current):
    more = "koʻproq" if amount < current else "kamroq"
    span_ = ddmm(start) if start == end else f"{ddmm(start)}–{ddmm(end)}"
    return f"{span_} davrining narxi — {money(amount)} (hozir {money(current)}): oldindan toʻlov bu davrda {more} kunga yetadi"


@uz_twin("payments_texts.pay_due_changed_text", fp="87760ca890cf")
def _pay_due_changed_text(before, after, to_due, to_debt):
    what = []
    if before["days"] != after["days"]:
        what.append(f"{before['days']} → {after['days']} kun")
    if before["lessons"] != after["lessons"]:
        what.append(f"ruxsat etilgan toʻlanmagan darslar {before['lessons']} → {after['lessons']}")
    counts = f". «Toʻlanishi kerak» holatiga oʻtadi: {to_due}; qarzdor boʻladi: {to_debt}" if to_due is not None and to_debt is not None else ""
    return "Toʻlov muddati oʻzgartirildi: " + "; ".join(what) + counts + ". Summalar oʻzgarmaydi"


# ------------------------------------------------------------------------------------------------------------------------------ the months and the day of a change (UZ-С2: used by the money and by the payroll alike)


@uz_twin("centre_policy.month_words", fp="a404b653dfd9")
def _month_words(first):
    """«декабря 2026» -> «2026-yil dekabr oyi»: «с {0}» of the dictionary is «{0}dan boshlab» («2026-yil dekabr oyidan boshlab»), the bare field is «2026-yil dekabr oyi»."""
    return f"{year_month(first)} oyi"


@uz_twin("closed_period.month_title", fp="39fec9c96e1a")
def _closed_period_month_title(first):
    return year_month(first)


@uz_twin("xlsx_style.month_title", fp="8ca34b28dc07")
def _xlsx_month_title(key):
    return f"{key[:4]}-yil {MONTHS[int(key[5:7]) - 1]}"


@uz_twin("payroll_price_base._day_words", fp="3d9861987622")
def _day_words(first):
    """«1 января» -> «1-yanvar»: the day a change acts from (always the 1st); the dictionary puts the rest («{0}dan boshlab oʻzgartirish»)."""
    return day_(first)
