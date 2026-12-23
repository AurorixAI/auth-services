"""The dictionary ``uz.json``: Russian phrase -> Uzbek phrase, with the places of the code the phrase is built in.

Entry: ``{ru, uz, places: ["auth/file.py:function", ...], ctx?, same?, sample?, read_by?}``.  ``ru`` is a template with ``{0}``, ``{1}`` for a phrase
with substitutions.  A phrase built in two or more functions acts only where the entry says so: ``ctx`` = the place (one entry per place) or ``same: true``
(«the meaning is one», the lead's decision).  A template with two or more substitutions (any kind: two sums, a date and a sum, «was / became» can all be swapped) acts only with ``sample``
(an example with DIFFERENT numbers, ``args`` / ``ru`` / ``uz``) and ``read_by`` (the signatures of the TWO readers of the sample: two or more different names).
"""
from __future__ import annotations

import json
import os
import string
from typing import Dict, List, Optional, Tuple

DICTIONARY_PATH = os.path.join(os.path.dirname(__file__), "uz.json")
FIELDS_PATH = os.path.join(os.path.dirname(__file__), "fields.json")


def data_path(name: str) -> str:
    """A file of the package; ``ALGO_UZ_DIR`` names another folder with the same files (the tests of a broken file start a real process this way)."""
    return os.path.join(os.environ.get("ALGO_UZ_DIR") or os.path.dirname(__file__), name)

ENTRIES: List[dict] = []
INDEX: Dict[str, List[dict]] = {}
PROBLEMS: List[str] = []


def _valid(entry) -> Optional[str]:
    if not isinstance(entry, dict):
        return "not an object"
    if not isinstance(entry.get("ru"), str) or not isinstance(entry.get("uz"), str):
        return "ru and uz must be strings"
    places = entry.get("places")
    if not isinstance(places, list) or not places or not all(isinstance(p, str) for p in places):
        return "places must be a list of «file:function»"
    if entry.get("ctx") is not None and entry["ctx"] not in places:
        return "ctx is not in places"
    return None


def field_count(template: str) -> int:
    """The number of substitutions of a template (``{0}``, ``{}``, ``{name}``); a literal brace is not one."""
    try:
        return sum(1 for _lit, name, _spec, _conv in string.Formatter().parse(template) if name is not None)
    except ValueError:
        return 0


def sample_ok(entry: dict) -> bool:
    """A template with two or more substitutions is valid only with ``sample`` {args, ru, uz} (DIFFERENT args) and ``read_by`` (two or more different names)."""
    if field_count(entry["ru"]) < 2:
        return True
    sample, read_by = entry.get("sample"), entry.get("read_by")
    if not (isinstance(sample, dict) and isinstance(sample.get("ru"), str) and isinstance(sample.get("uz"), str) and sample["ru"] and sample["uz"]):
        return False
    args = sample.get("args")
    return (isinstance(args, list) and len(args) >= 2 and len(set(map(str, args))) == len(args)
            and isinstance(read_by, list) and len(read_by) >= 2 and len(set(map(str, read_by))) == len(read_by))


def set_entries(entries: List[dict]) -> None:
    """Replace the dictionary (the file at start, a test with its own entries).  Sites already bound are re-bound by ``registry.rebind_all``."""
    global ENTRIES, INDEX
    ENTRIES, INDEX = [], {}
    del PROBLEMS[:]
    for entry in entries:
        why = _valid(entry)
        if why:
            PROBLEMS.append(f"{str(entry.get('ru') if isinstance(entry, dict) else entry)[:60]!r}: {why}")
            continue
        ENTRIES.append(entry)
        INDEX.setdefault(entry["ru"], []).append(entry)


def load(path: Optional[str] = None) -> None:
    path = path or os.environ.get("ALGO_UZ_DICTIONARY") or data_path("uz.json")
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    entries = data.get("entries") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise ValueError("uz.json: «entries» must be a list")
    bad = next((i for i, e in enumerate(entries) if not isinstance(e, dict)), None)
    if bad is not None:
        raise ValueError(f"uz.json: entry {bad} is not an object")
    set_entries(entries)


def resolve(ru: str, place: str) -> Tuple[Optional[dict], str]:
    """The entry that acts for the phrase ``ru`` built at ``place``; ``(None, why)`` when none does: ``no_entry`` | ``several_places``."""
    candidates = [e for e in INDEX.get(ru, ()) if place in e["places"]]
    if not candidates:
        return None, "no_entry"
    for e in candidates:
        if e.get("ctx") == place:
            return e, ""
    for e in candidates:
        if not e.get("ctx") and (len(e["places"]) == 1 or e.get("same") is True):
            return e, ""
    return None, "several_places"


def _read_json(path: str, what: str):
    with open(path, encoding="utf-8") as fh:
        try:
            return json.load(fh)
        except ValueError as exc:
            raise ValueError(f"{what}: not a JSON ({exc})") from None


def load_fields(path: Optional[str] = None) -> dict:
    """``{"text": [names], "data": [names], "pair": [names]?, "routes": {"METHOD /path|name": kind}}``; any other shape raises (the service then stays Russian, the guard is red)."""
    raw = _read_json(path or data_path("fields.json"), "fields.json")
    if not isinstance(raw, dict):
        raise ValueError("fields.json: not an object")
    for kind in ("text", "data", "pair"):
        names = raw.get(kind, [])
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise ValueError(f"fields.json: «{kind}» must be a list of names")
    routes = raw.get("routes", {})
    if not isinstance(routes, dict) or not all(isinstance(k, str) and v in ("text", "data", "pair") for k, v in routes.items()):
        raise ValueError("fields.json: «routes» must map «METHOD /path|name» to text, data or pair")
    return raw



def load_russian_only(path: Optional[str] = None) -> Dict[str, str]:
    """``{"auth/file.py" or "auth/file.py:function": why}``: the places whose Russian text is never translated (the console of the team, the requests from the Russian site)."""
    raw = _read_json(path or data_path("russian_only.json"), "russian_only.json")
    if not isinstance(raw, dict):
        raise ValueError("russian_only.json: not an object")
    return {k: v for k, v in raw.items() if not k.startswith("_")}


def is_russian_only(place: str, table: Dict[str, str]) -> bool:
    """A place ``auth/file.py:function`` is named by the table as a whole file, or as the file and the function (``Class.method`` counts as the function of that name)."""
    file, _, func = place.partition(":")
    if file in table:
        return True
    return any(key == place or (key.startswith(file + ":") and func.split(".")[-1] == key.split(":", 1)[1]) for key in table)



KEEP: Dict[str, frozenset] = {}              # what ``load_keep`` read: the word «да» of the table of the words a FILE may hold is no text of the server


def load_keep(path: Optional[str] = None) -> Dict[str, List[str]]:
    """``{"Russian text": ["file:function", ...]}``: words that stay Russian ON PURPOSE at these places (letters of the tables of names, headers of the import template, letters to the team)."""
    raw = _read_json(path or data_path("keep.json"), "keep.json")
    if not isinstance(raw, dict) or not all(isinstance(v, list) and all(isinstance(p, str) for p in v) for v in raw.values()):
        raise ValueError("keep.json: must be {text: [places]}")
    KEEP.clear()
    KEEP.update({text: frozenset(places) for text, places in raw.items()})
    return raw
