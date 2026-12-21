"""Process-wide tables of the Uzbek texts: constants by identity, the places of the code that build a phrase, the twins."""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from src.core.uz import catalog

CYR = re.compile("[\u0400-\u04ff]")
MISSING = object()
NO = None                      # the mark «built by the server, no translation»: a value of a list of a request
GENERATION = [0]               # grows when a module is loaded or the dictionary is replaced (the memo of the constants is dropped)


class Const:
    """A Russian constant of the code, known by the OBJECT (a name of a group from the database is another object with the same letters)."""
    __slots__ = ("obj", "text", "places", "memo")

    def __init__(self, obj: str, places) -> None:
        self.obj, self.text, self.places, self.memo = obj, str(obj), set(places), None


CONSTS: Dict[int, Const] = {}              # id(object) -> Const; the table holds the object, so the id is never given to another string
BY_TEXT: Dict[str, List[Const]] = {}


def add_const(obj: str, places) -> None:
    c = CONSTS.get(id(obj))
    if c is None or c.obj is not obj:
        c = CONSTS[id(obj)] = Const(obj, places)
        BY_TEXT.setdefault(c.text, []).append(c)
    else:
        c.places |= set(places)
    GENERATION[0] += 1


def _translations(text: str, places) -> Tuple[set, str]:
    out, why = set(), ""
    for place in sorted(places):
        entry, w = catalog.resolve(text, place)
        if entry is None:
            why = why or w
        else:
            out.add(entry["uz"])
    return out, why


def const_uz(c: Const):
    """The Uzbek text of a constant given by the object: one translation for every place of the object, else the mark ``NO`` (and the reason)."""
    if c.memo is not None and c.memo[0] == GENERATION[0]:
        return c.memo[1], c.memo[2]
    out, why = _translations(c.text, c.places)
    if why:
        res = (NO, why)
    elif len(out) != 1:
        res = (NO, "two_translations")
    else:
        res = (next(iter(out)), "")
    c.memo = (GENERATION[0], res[0], res[1])
    return res


_TEXT_MEMO: Dict[str, tuple] = {}
_TEXT_GEN = [-1]


def text_uz(text: str):
    """A constant handed out by a field as it is: found by the TEXT among the constants; more than one translation -> ``(NO, why)``; not a constant -> ``(MISSING, '')``."""
    if _TEXT_GEN[0] != GENERATION[0]:
        _TEXT_MEMO.clear()
        _TEXT_GEN[0] = GENERATION[0]
    r = _TEXT_MEMO.get(text)
    if r is None:
        consts = BY_TEXT.get(text)
        if not consts:
            r = (MISSING, "")
        else:
            places = set().union(*(c.places for c in consts))
            out, why = _translations(text, places)
            r = (NO, why) if why else ((NO, "two_translations") if len(out) != 1 else (next(iter(out)), ""))
        _TEXT_MEMO[text] = r
    return r


class Site:
    """One place of the code that builds a phrase: the f-string, the ``.format``, a glue.  Numbered, the number is in the code."""
    __slots__ = ("sid", "place", "line", "kind", "key", "rufmt", "nsub", "subkinds", "repeat", "entry", "why", "literal")

    def __init__(self, place: str, line: int, kind: str, key: Optional[str] = None, rufmt: Optional[str] = None, subkinds=(), literal: bool = True) -> None:
        self.place, self.line, self.kind, self.key, self.rufmt = place, line, kind, key, rufmt
        self.subkinds = tuple(subkinds)
        self.nsub = len(self.subkinds)
        self.repeat = sum(self.subkinds.count(k) for k in set(self.subkinds) if k != "other" and self.subkinds.count(k) > 1)      # substitutions of one kind (sum and sum, date and date)
        self.literal = literal
        self.entry, self.why, self.sid = None, "no_entry", -1


SITES: List[Site] = []


def add_site(site: Site) -> int:
    site.sid = len(SITES)
    SITES.append(site)
    bind(site)
    return site.sid


def bind(site: Site) -> None:
    """Look the phrase up in the dictionary (once, when the module is loaded)."""
    site.entry, site.why = None, "no_entry"
    if site.key is None:
        return
    entry, why = catalog.resolve(site.key, site.place)
    if entry is not None and site.repeat:
        sample, read_by = entry.get("sample"), entry.get("read_by")
        args = sample.get("args") if isinstance(sample, dict) else None
        if not (isinstance(sample, dict) and sample.get("ru") and sample.get("uz") and isinstance(args, list) and len(set(map(str, args))) == len(args) >= 2
                and isinstance(read_by, list) and len(read_by) == site.repeat):
            entry, why = None, "needs_sample"
    site.entry, site.why = entry, why


def rebind_all() -> None:
    for site in SITES:
        bind(site)
    GENERATION[0] += 1
