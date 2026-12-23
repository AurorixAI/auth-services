"""The calls the processed modules make instead of an f-string, a ``.format`` and so on, and the list of a request.

Every call returns the SAME Russian string the source would have built (computed first, with the same exceptions).  In an Uzbek request (``REG`` is a
dict) it also writes into the list «Russian string -> Uzbek string» or «Russian string -> NO» (built by the server, no translation).  The Uzbek part is
all in ``try/except Exception``: whatever happens there never reaches the caller.
"""
from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import datetime
import decimal
import functools
import inspect
import logging
import operator
import os
import re
import time
from collections import Counter
from typing import Dict, Optional

from src.core.text import cap_first, low_first
from src.core.uz import registry
from src.core.uz.registry import CONSTS, CYR, MISSING, NO, SITES, TWIN_REFUSED, TWINS, const_uz

REG: "contextvars.ContextVar[Optional[dict]]" = contextvars.ContextVar("uz_reg", default=None)       # None = a Russian request: the calls return at once
STORED: "contextvars.ContextVar[Optional[dict]]" = contextvars.ContextVar("uz_stored", default=None)      # UZ-С3 А2: the frozen pairs read from the database in an Uzbek request (a layer BELOW the list and the constants); None = a Russian request: nothing is read
PATH: "contextvars.ContextVar" = contextvars.ContextVar("uz_path", default=None)      # the scope of the request: the journal writes the ROUTE (a template), never the address (codes of invitations live in it)
PERMANENT: Dict[str, Optional[str]] = {}          # phrases built while a module loads (they live as long as the process)
_BAD = object()                                    # a part marked «no translation» (it makes the whole phrase ``NO``)
PLAIN = object()                                  # a part of a glue that has no Cyrillic: it goes in as it is
DATA = object()                                   # a part with Cyrillic that nobody recorded: a text of a person, taken as it is
NO_WHY: Optional[dict] = None                     # the shadow run sets a dict: the reason of every «no translation» by the Russian string (never on a server)
STATS = {"on": False}                                 # the counters and lists below are kept only where somebody reads them (the shadow run, the tests); on a server this is False and the hot path only writes the journal of skips
COUNTS: Counter = Counter()                       # translated | no_entry | several_places | needs_sample | glue | infected | two_translations | numbers | failure | twin_refused ...
LOGGER = logging.getLogger("algo.uz")
_NOTED: Dict[tuple, float] = {}
NOTE_EVERY_SECONDS = 3600.0

_MONTH_WORDS = (      # (pattern, month): a name of a month, never the beginning of an ordinary word («markaz», «yangi», «yana», «3 marta», «Марина», «декларация»)
    r"(?:yanvar|fevral|aprel|iyun|iyul|avgust|sentabr|oktabr|noyabr|dekabr|январ|феврал|апрел|июн|июл|август|сентябр|октябр|ноябр|декабр)\w*"
    r"|(?:mart|may)(?:da(?:n|gi(?:da|dan|ga|ni|ning|lar\w*)?)?|ga(?:cha)?|ning|ni|gi)?|март\w*"
    r"|yan|fev|mar|apr|iyn|iyl|avg|sen|sent(?=\.)|okt|noy|dek|янв|февр?|мар|апр|авг|сент?|окт|нояб?|дек"
    r"|май|мая|мае|маю|маем"
)
_MONTHS = re.compile(r"(?i)(?<!\w)(" + _MONTH_WORDS + r")(?!\w)")
_MONTH_STARTS = (("yan", 1), ("янв", 1), ("fev", 2), ("фев", 2), ("mar", 3), ("мар", 3), ("apr", 4), ("апр", 4), ("may", 5), ("ма", 5), ("iyun", 6), ("iyn", 6), ("июн", 6),
                 ("iyul", 7), ("iyl", 7), ("июл", 7), ("avg", 8), ("авг", 8), ("sen", 9), ("сен", 9), ("okt", 10), ("окт", 10), ("noy", 11), ("ноя", 11), ("dek", 12), ("дек", 12))


def _month_no(word: str) -> int:
    w = word.lower()
    return next(n for start, n in _MONTH_STARTS if w.startswith(start))


_DIGITS = re.compile(r"(?:(?<![\w.])[-\u2212](?=\d))?\d+(?:[ \u00a0]?%)?")      # a number with its sign (a dash between words or in a date is no sign) and its percent: «-5 000», «5 %»


_SIGNED = re.compile(r"[ \u00a0]")


def numbers_of(text: str) -> list:
    """The numbers and the months of a phrase, with repeats: ``100 000`` is two groups, ``18 ноября`` and ``18-noyabr`` are the same day."""
    found = [d if d.isdigit() else _SIGNED.sub("", d).replace("\u2212", "-") for d in _DIGITS.findall(text)]          # a plain number is the common case: no second pass
    return sorted(found + ["m%d" % _month_no(m.group(1)) for m in _MONTHS.finditer(text)])


def stage_texts() -> bool:
    """The text of a phrase (names and sums in it) goes into the journal only on stage / test / development, never on prod."""
    return os.environ.get("ALGO_UZ_LOG_TEXT") == "1" or (os.environ.get("APP_ENV") or "").lower() in {"testing", "development"}      # stage and prod are both APP_ENV=staging: stage sets the variable in its compose


def route_of(scope) -> str:
    """The template of the route (``/org/memberships/{membership_id}/payments``) of a request, ``-`` when it is not known."""
    route = scope.get("route") if isinstance(scope, dict) else None
    return getattr(route, "path", None) or "-"


def note(site, why: str, text: Optional[str] = None, field: str = "") -> None:
    """One line of the journal of skips: place, address, field; the same place and reason not more often than once an hour per process."""
    place = site if isinstance(site, str) else (f"{site.place}:{site.line}" if site is not None else "?")
    key = (place, why, field)
    now = time.monotonic()
    last = _NOTED.get(key)
    if last is not None and now - last < NOTE_EVERY_SECONDS:
        return
    _NOTED[key] = now
    LOGGER.info("uz_skip place=%s why=%s route=%s field=%s%s", place, why, route_of(PATH.get()), field, f" text={text!r}" if text and stage_texts() else "")


def lookup(v: str, reg: dict):
    """What the server knows about a string a part carries: its Uzbek text, ``NO``, or ``DATA`` (nobody recorded it and it is no constant of ours)."""
    r = reg.get(v, MISSING)
    if r is MISSING:
        r = PERMANENT.get(v, MISSING)
        if r is MISSING:
            c = CONSTS.get(id(v))
            if c is not None and c.obj is v:
                return const_uz(c)[0]
            frozen = STORED.get()
            if frozen is not None and v in frozen:
                return frozen[v]
            return DATA
    return r


def put(reg: dict, ru: str, uz: Optional[str], site=None, why: str = "") -> None:
    """The first translation of a Russian string wins; the same one again is nothing; another translation makes it ``NO``; ``NO`` always wins, whatever was written before."""
    if uz is not NO and uz == ru:
        if not CYR.search(ru):
            return
        uz, why = NO, "no_entry"             # a phrase of the server that came out unchanged was not translated
    if uz is NO:
        if STATS["on"]:
            COUNTS[why or "no_entry"] += 1
        note(site, why or "no_entry", ru)
        if NO_WHY is not None:
            NO_WHY.setdefault(ru, why or "no_entry")
        reg[ru] = NO                         # «no translation» wins over a translation written before, in any order of the places
        return
    old = reg.get(ru, MISSING)
    if old is MISSING:
        reg[ru] = uz
        if STATS["on"]:
            COUNTS["translated"] += 1
    elif old is not NO and old != uz:
        reg[ru] = NO
        if STATS["on"]:
            COUNTS["two_translations"] += 1
        note(site, "two_translations", ru)


@functools.lru_cache(maxsize=8192)
def same_numbers(ru: str, uz: str) -> bool:
    """The check of ``finish``; a list of a centre repeats the same phrase for hundreds of students, it is checked once."""
    return numbers_of(ru) == numbers_of(uz)


def finish(reg: dict, ru: str, uz: str, site, words: bool = False) -> None:
    if not words and not same_numbers(ru, uz):
        put(reg, ru, NO, site, "numbers")
    else:
        put(reg, ru, uz, site)


def failed(reg: dict, ru: str, site, exc: BaseException) -> None:
    """The Uzbek part broke: no pair, the string is marked ``NO`` so that a phrase built from it is Russian too."""
    if STATS["on"]:
        COUNTS["failure"] += 1
    try:
        reg[ru] = NO
        note(site, "failure:" + type(exc).__name__)
    except Exception:                        # noqa: BLE001 - the journal must not break a request either
        pass


# ----------------------------------------------------------------------------------------------------------------------------------- the calls


def _uz_t_(sid: int, /, *vals: str) -> str:
    """An f-string with its own Cyrillic: the Russian string, and the pair from the dictionary by the place."""
    site = SITES[sid]
    ru = site.rufmt.format(*vals)
    reg = REG.get()
    if reg is not None and CYR.search(ru):
        try:
            _template(reg, site, ru, vals)
        except Exception as exc:             # noqa: BLE001
            failed(reg, ru, site, exc)
    return ru


def _template(reg: dict, site, ru: str, vals) -> None:
    entry = site.entry
    if entry is None:
        return put(reg, ru, NO, site, site.why)
    uv = []
    for v in vals:
        if CYR.search(v):
            u = lookup(v, reg)
            if u is NO:
                return put(reg, ru, NO, site, "infected")
            if u is DATA:
                data_seen(site)
            uv.append(v if u is DATA else u)
        else:
            uv.append(v)
    finish(reg, ru, entry["uz"].format(*uv), site, words=bool(entry.get("numbers_ok")))


def _uz_fmt_(sid: int, tmpl, /, *a, **k):
    """``tmpl.format(*a, **k)``: the template is the key of the dictionary (a literal: by the place; a constant of another file: by the object)."""
    r = tmpl.format(*a, **k)
    if type(tmpl) is not str or type(r) is not str:
        return r
    reg = REG.get()
    if reg is not None and CYR.search(r):
        site = SITES[sid]
        try:
            _format(reg, site, tmpl, r, a, k)
        except Exception as exc:             # noqa: BLE001
            failed(reg, r, site, exc)
    return r


def _format(reg: dict, site, tmpl: str, r: str, a, k) -> None:
    if site.literal:
        entry = site.entry
        uz_tmpl = entry["uz"] if entry is not None else NO
        why = site.why
        words = bool(entry is not None and entry.get("numbers_ok"))
    else:
        words = False
        u = lookup(tmpl, reg)                    # a constant of the code, or a template that was BUILT (at load: ``PERMANENT``; in the request: its list)
        uz_tmpl, why = (NO, "no_entry") if u is DATA else (u, "no_entry")
    if uz_tmpl is NO:
        return put(reg, r, NO, site, why)
    ua = [_part(reg, v, site.sid) for v in a]
    uk = {n: _part(reg, v, site.sid) for n, v in k.items()}
    if any(x is _BAD for x in ua) or any(x is _BAD for x in uk.values()):
        return put(reg, r, NO, site, "infected")
    finish(reg, r, uz_tmpl.format(*ua, **uk), site, words=words)


def _part(reg: dict, v, sid: int):
    if type(v) is str and CYR.search(v):
        u = lookup(v, reg)
        if u is DATA:
            data_seen(SITES[sid])
        return _BAD if u is NO else (v if u is DATA else u)
    return v




# ------------------------------------------------------------------------------------------------------------------------------ glue and methods

SAFE_SEPARATORS = (" · ", "; ", ", ", ": ", " — ", "\n")
_TAIL = re.compile(r"[\W_]*\Z")
_HEAD = re.compile(r"\A[\W_]*")
_SENTENCE_END = re.compile(r"[.!?…][\"»”)]?\s*\Z")
_PAIRS = {"(": ")", "«": "»", "“": "”", '"': '"', "[": "]"}
GLUE: Dict[tuple, Counter] = {}                    # (place, line, kind) -> outcomes: the list of every glue of the code with what came of it (the shadow run prints it)


class _NoCount:
    """Stands where a counter would be when nobody reads the counters."""

    def __getitem__(self, key):
        return 0

    def __setitem__(self, key, value) -> None:
        pass


_NOCOUNT = _NoCount()


def _enclosed(text: str) -> bool:
    """The whole text sits in one pair of brackets or quotes: ``(из них 5)``, ``«Лицей-А»``."""
    t = text.strip()
    if len(t) < 2 or t[0] not in _PAIRS:
        return False
    close, depth = _PAIRS[t[0]], 0
    for i, ch in enumerate(t):
        if ch == t[0] and close != t[0]:
            depth += 1
        elif ch == close and (close != t[0] or i > 0):
            depth -= 1
            if depth == 0:
                return i == len(t) - 1
    return False


def _part_enclosed(parts, seps, i: int) -> bool:
    """Part ``i`` stands between an opening and its closing bracket or quote written next to it (``«{x}»``, ``({x})``)."""
    before = (_TAIL.search(parts[i - 1]).group() if i > 0 else "") + seps[i]
    after = seps[i + 1] + (_HEAD.match(parts[i + 1]).group() if i + 1 < len(parts) else "")
    before, after = before.rstrip(), after.lstrip()
    return bool(before) and before[-1] in _PAIRS and after[:1] == _PAIRS[before[-1]]


_NEVER_SAFE_WORDS = re.compile(r"(?i)(чем|сколько)(?!\w)")
_SENTENCE_BORDER = re.compile(r"[.!?\u2026][\"\u00bb\u201d)]*\s")


def compact(parts, seps):
    """Without the empty parts: their separators are added to the neighbours (``("5", "", "дней")`` with ``("", " ", "", "")`` is ``5`` ``" "`` ``дней``)."""
    out_parts, out_seps, pending = [], [], seps[0]
    for i, p in enumerate(parts):
        if p == "":
            pending += seps[i + 1]
            continue
        out_parts.append(p)
        out_seps.append(pending)
        pending = seps[i + 1]
    out_seps.append(pending)
    return out_parts, out_seps


def joint_is_safe(parts, seps, i: int) -> bool:
    """May the Uzbek phrases of parts ``i - 1`` and ``i`` be put together in the same order?  Only where the joint is a separator, a sentence border or a bracket
    that holds a part whole; everything else («Оплачено до» + a date, a number + a word) is a thing for a twin.  ``parts`` has no empty part (``compact``)."""
    a, mid, b = parts[i - 1], seps[i], parts[i]
    if _NEVER_SAFE_WORDS.match(re.sub(r"^[\W_]+", "", mid + b)):
        return False                                       # «…, чем за 18 ноября»: the second half of a comparison, the Uzbek word order differs
    seam = _TAIL.search(a).group() + mid + _HEAD.match(b).group()
    if any(sep in seam for sep in SAFE_SEPARATORS) or _SENTENCE_BORDER.search(seam):
        return True
    if b.startswith("."):
        return True
    return _enclosed(a) or _enclosed(b) or _part_enclosed(parts, seps, i) or _part_enclosed(parts, seps, i - 1)


DATA_PLACES: Dict[tuple, Counter] = {}             # (place, line, kind) -> how often a part with Cyrillic that nobody recorded and that is no constant of ours (a name of a person? or a cut of our phrase?) went in as it is


def data_seen(site) -> None:
    if not STATS["on"]:
        return
    DATA_PLACES.setdefault((site.place, site.line, site.kind), Counter())["data"] += 1


def glue(reg: dict, ru: str, parts, seps, site) -> None:
    """The phrase put together from parts (``+``, ``+=``, ``join``, an f-string without words of its own): a pair only when every joint is safe."""
    parts, seps = compact(parts, seps)
    known = [lookup(p, reg) if CYR.search(p) else PLAIN for p in parts]          # a part without letters of ours (a brand, a number) is PLAIN: ``None`` is the mark «no translation»
    server = [k for k, p in zip(known, parts) if CYR.search(p) and k is not DATA]
    if any(k is DATA for k in known):
        data_seen(site)
    if not server:
        return                                              # all of it is a person's text, or no text at all
    stats = GLUE.setdefault((site.place, site.line, site.kind), Counter()) if STATS["on"] else _NOCOUNT
    if any(CYR.search(sep) for sep in seps) or not all((known[i - 1] is PLAIN and known[i] is PLAIN) or joint_is_safe(parts, seps, i) for i in range(1, len(parts))):          # two parts without letters of ours (18:00–19:30, 2 × 100 000) read the same in both languages
        stats["russian: joint"] += 1
        return put(reg, ru, NO, site, "glue")
    out = [seps[0]]
    for i, p in enumerate(parts):
        u = known[i]
        if u is NO:
            stats["russian: infected"] += 1
            return put(reg, ru, NO, site, "infected")
        out.append(p if u is PLAIN or u is DATA else u)
        out.append(seps[i + 1])
    stats["pair"] += 1
    finish(reg, ru, "".join(out), site)


def _uz_add_(sid: int, a, b, /):
    r = a + b
    if type(r) is str and type(a) is str and type(b) is str:
        reg = REG.get()
        if reg is not None and CYR.search(r):
            site = SITES[sid]
            try:
                glue(reg, r, (a, b), ("", "", ""), site)
            except Exception as exc:             # noqa: BLE001
                failed(reg, r, site, exc)
    return r


def _uz_iadd_(sid: int, a, b, /):
    r = operator.iadd(a, b)
    if type(r) is str and type(a) is str and type(b) is str:
        reg = REG.get()
        if reg is not None and CYR.search(r):
            site = SITES[sid]
            try:
                glue(reg, r, (a, b), ("", "", ""), site)
            except Exception as exc:             # noqa: BLE001
                failed(reg, r, site, exc)
    return r


def _uz_join_(sid: int, sep, it, /):
    if type(sep) is not str or not hasattr(it, "__iter__"):
        return sep.join(it)
    parts = it if type(it) is list else list(it)          # an iterator is turned into a list ONCE, before both halves
    r = sep.join(parts)
    reg = REG.get()
    if reg is not None and CYR.search(r) and len(parts) > 0:
        site = SITES[sid]
        try:
            glue(reg, r, parts, ("",) + (sep,) * (len(parts) - 1) + ("",), site)
        except Exception as exc:                 # noqa: BLE001
            failed(reg, r, site, exc)
    return r


def _uz_fg_(sid: int, /, *vals: str) -> str:
    """An f-string without Cyrillic of its own: only a glue of what the values carry."""
    site = SITES[sid]
    ru = site.rufmt.format(*vals)
    reg = REG.get()
    if reg is not None and CYR.search(ru):
        try:
            glue(reg, ru, vals, site.pieces, site)
        except Exception as exc:                 # noqa: BLE001
            failed(reg, ru, site, exc)
    return ru


def _uz_m_(sid: int, name: str, s, /, *a, **k):
    """``strip / lstrip / rstrip / capitalize / lower / upper / removeprefix / removesuffix / replace``: the same operation on the Uzbek text."""
    r = getattr(s, name)(*a, **k)
    if type(s) is not str or type(r) is not str or r == s:
        return r
    reg = REG.get()
    if reg is not None and CYR.search(r):
        site = SITES[sid]
        try:
            u = lookup(s, reg)
            if u is DATA:
                return r                          # a person's text stays a person's text
            if u is NO or any(type(x) is str and CYR.search(x) for x in a) or any(type(x) is str and CYR.search(x) for x in k.values()):
                put(reg, r, NO, site, "infected" if u is NO else "glue")
            else:
                finish(reg, r, getattr(u, name)(*a, **k), site)
        except Exception as exc:                 # noqa: BLE001
            failed(reg, r, site, exc)
    return r


def _uz_spaces_(sid: int, s, /):
    """``" ".join(s.split())``: the same text with its spaces in order.  The name of a group («Группа А») is not a glue of the words «Группа» and «А»."""
    r = " ".join(s.split())
    if type(s) is not str or r == s:
        return r
    reg = REG.get()
    if reg is not None and CYR.search(r):
        site = SITES[sid]
        try:
            u = lookup(s, reg)
            if u is not DATA:
                put(reg, r, NO, site, "infected") if u is NO else finish(reg, r, " ".join(u.split()), site)
        except Exception as exc:                 # noqa: BLE001
            failed(reg, r, site, exc)
    return r


def _uz_cap_(sid: int, name: str, s, /):
    """``cap_first`` / ``low_first``: the first letter of a phrase changes, in Uzbek too."""
    fn = cap_first if name == "cap_first" else low_first
    r = fn(s)
    if type(s) is not str or type(r) is not str or r == s:
        return r
    reg = REG.get()
    if reg is not None and CYR.search(r):
        site = SITES[sid]
        try:
            u = lookup(s, reg)
            if u is DATA:
                return r
            put(reg, r, NO, site, "infected") if u is NO else finish(reg, r, fn(u), site)
        except Exception as exc:                 # noqa: BLE001
            failed(reg, r, site, exc)
    return r


# ------------------------------------------------------------------------------------------------------------------------------ twins


class Refuse(Exception):
    """A twin refuses: an argument it cannot read (a text with no pair that is not data, a thing that is not a plain value)."""


_PLAIN = (type(None), bool, int, float, str, datetime.date, datetime.datetime, datetime.time, datetime.timedelta, decimal.Decimal)


def is_plain(x, depth: int = 0) -> bool:
    """The values a twin may be given: a number, a string, a date, ``None``, a list / tuple / set / dict of those, a FROZEN dataclass of those.
    A session, an ORM object, an iterator, a generator, a function: no."""
    if depth > 6:
        return False
    if isinstance(x, _PLAIN):
        return True
    if isinstance(x, (list, tuple, set, frozenset)):
        return all(is_plain(v, depth + 1) for v in x)
    if isinstance(x, dict):
        return all(is_plain(k, depth + 1) and is_plain(v, depth + 1) for k, v in x.items())
    if dataclasses.is_dataclass(x) and not isinstance(x, type) and getattr(type(x), "__dataclass_params__", None) is not None and type(x).__dataclass_params__.frozen:
        return all(is_plain(getattr(x, f.name), depth + 1) for f in dataclasses.fields(x))
    return False


def u(text, *, data: bool = False):
    """The Uzbek text of a text ARGUMENT of a twin: its pair of this request, or a constant of the code.  ``NO`` or an unknown Cyrillic text that is not data -> ``Refuse``;
    ``data=True`` names an argument that is a person's text (a name of a group): it goes in as it is."""
    if text is None or not isinstance(text, str) or not CYR.search(text):
        return text
    reg = REG.get()
    found = lookup(text, reg if reg is not None else {})
    if found is DATA:
        if data:
            return text
        raise Refuse("a Cyrillic text nobody recorded")
    if found is NO:
        raise Refuse("a text with no translation")
    return found


def _uz_twin_(name: str, /):
    """The decorator the processing puts over a function that has a twin: the Russian function runs first, with the list of the request OFF, then the twin writes the pair."""
    def decorate(f):
        tw = TWINS.get(name)
        if tw is None:
            return f
        if inspect.iscoroutinefunction(f) or inspect.isasyncgenfunction(f) or inspect.isgeneratorfunction(f):
            TWIN_REFUSED[name] = "async or generator function"
            COUNTS["twin_refused"] += 1
            return f

        @functools.wraps(f)
        def wrapper(*a, **k):
            reg = REG.get()
            if reg is None:
                return f(*a, **k)
            token = REG.set(None)                   # nothing inside writes a pair: the twin is the only one who does
            try:
                r = f(*a, **k)                      # an exception goes up and the twin is not called
            finally:
                REG.reset(token)
            if type(r) is str and CYR.search(r):
                _twin_pair(reg, tw, r, a, k)
            return r

        wrapper.__uz_twin__ = name
        return wrapper

    return decorate


_MEMO: Dict[tuple, str] = {}                     # (function of the twin, the Russian string, arguments) -> the checked Uzbek string
_MEMO_SIZE = 8192
_MEMO_TYPES = (int, datetime.date, type(None), bool)      # exact types: a text argument may depend on the list of the request, such a call is never remembered


def _memo_key(tw, ru: str, a, k) -> Optional[tuple]:
    values = (*a, *k.values()) if k else a
    return (tw.fn, ru, a, tuple(k.items())) if all(type(v) in _MEMO_TYPES for v in values) else None


def _twin_pair(reg: dict, tw, ru: str, a, k) -> None:
    try:
        key = _memo_key(tw, ru, a, k)
        known = _MEMO.get(key) if key is not None else None
        if known is not None:
            return put(reg, ru, known, tw.name)
        if not (is_plain(a) and is_plain(k)):
            return put(reg, ru, NO, tw.name, "twin_refused")
        token = REG.set(reg)
        try:
            uz = tw.fn(*a, **k)
        finally:
            REG.reset(token)
        if uz is None:
            return put(reg, ru, NO, tw.name, "twin_refused")
        finish(reg, ru, uz, tw.name, words=tw.numbers == "words")
        if key is not None and reg.get(ru) == uz:             # only a pair that passed the check
            if len(_MEMO) >= _MEMO_SIZE:
                _MEMO.clear()
            _MEMO[key] = uz
    except Refuse:
        put(reg, ru, NO, tw.name, "twin_refused")
    except Exception as exc:                        # noqa: BLE001
        failed(reg, ru, tw.name, exc)


HELPERS = {"_uz_t_": _uz_t_, "_uz_fmt_": _uz_fmt_, "_uz_add_": _uz_add_, "_uz_iadd_": _uz_iadd_, "_uz_join_": _uz_join_, "_uz_spaces_": _uz_spaces_, "_uz_fg_": _uz_fg_, "_uz_m_": _uz_m_, "_uz_cap_": _uz_cap_, "_uz_twin_": _uz_twin_}


# ------------------------------------------------------------------------------------------------------------------------------ the shared calculations

PAIR_OVERHEAD_BYTES = 250            # a dict slot and the two string objects of a pair; the key (Cyrillic) counts 2 bytes a letter, the value 1: an estimate that is never below the measure


@contextlib.contextmanager
def collecting():
    """The pairs of a calculation that others will SHARE (the index of «Оплаты», the cached summaries): collected whatever the language of the one who counts,
    into a list of their own that goes into the result.  ``adopt`` hands them to a reader."""
    own: dict = {}
    token = REG.set(own)
    try:
        yield own
    finally:
        REG.reset(token)


def adopt(pairs) -> None:
    """The reader of a shared result takes its pairs into the list of HIS request (an Uzbek one; a Russian request has no list and needs none)."""
    reg = REG.get()
    if not pairs or reg is None or reg is PERMANENT or reg is pairs:
        return
    for ru, uz in pairs.items():
        if uz is NO:
            reg[ru] = NO
        else:
            put(reg, ru, uz)


def pairs_size(pairs) -> int:
    return sum(2 * len(ru) + (len(uz) if uz else 0) + PAIR_OVERHEAD_BYTES for ru, uz in pairs.items()) if pairs else 0
