"""UZ-С3 А2: the Uzbek pair of a Russian phrase frozen next to it in the same JSON (``uz_pairs``), and read back.

The Russian text in the database never changes: ``attach`` adds ONE key to the JSON that is about to be written, ``strip`` takes it out of every answer that hands such a JSON over, ``remember`` puts the frozen
pairs into the lowest layer of an Uzbek request.  Every function is whole in ``try/except``: the Uzbek side is a decoration, a failure gives the payload as it was (a payment is never lost over a translation).
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from src.core.uz import registry, runtime
from src.core.uz.registry import CYR

KEY = "uz_pairs"
LIMIT_BYTES = 32 * 1024            # the pairs of one record; the pair of the main ``text`` goes first
MAX_STRINGS = 20000                # the walk over one JSON never goes beyond this
MAX_DEPTH = 12
MAX_STORED = 5000                  # the frozen pairs one request keeps


def _strings(node: Any, out: list, depth: int = 0) -> None:
    if depth > MAX_DEPTH or len(out) >= MAX_STRINGS:
        return
    t = type(node)
    if t is str:
        if CYR.search(node):
            out.append(node)
    elif t is dict:
        for k, v in node.items():
            if k != KEY:
                _strings(v, out, depth + 1)
    elif t is list:
        for v in node:
            _strings(v, out, depth + 1)


def _size(ru: str, uz: str) -> int:
    return len(json.dumps(ru, ensure_ascii=False).encode("utf-8")) + len(json.dumps(uz, ensure_ascii=False).encode("utf-8")) + 2


def attach(payload: Any) -> Any:
    """The same JSON plus ``uz_pairs = {Russian: Uzbek}`` for the strings that really lie in it and have an Uzbek pair in the list of this request.  «No translation» is never written.
    The pairs already there stay (a merge); nothing to add -> the very same object; any error -> the same object."""
    try:
        reg = runtime.REG.get()
        if reg is None or type(payload) is not dict:
            return payload
        found: list = []
        _strings(payload, found)
        if not found:
            return payload
        old = payload.get(KEY)
        merged: Dict[str, str] = dict(old) if type(old) is dict else {}
        used = sum(_size(ru, uz) for ru, uz in merged.items() if type(ru) is str and type(uz) is str)
        server_words = {v for v in (payload.get("what"), payload.get("text")) if type(v) is str}
        main = payload.get("text")
        order = ([main] if type(main) is str and main in found else []) + [s for s in dict.fromkeys(found) if s != main]
        skipped = 0
        for ru in order:
            if ru in merged:
                continue
            uz = reg.get(ru)
            if uz is None and ru in server_words:          # the sentence of the server that stands alone in ``what`` / ``text`` (a constant of the code): known by its text
                uz = registry.text_uz(ru)[0]
            if type(uz) is not str or not uz or uz == ru:
                continue
            need = _size(ru, uz)
            if used + need > LIMIT_BYTES:
                skipped += 1
                continue
            merged[ru] = uz
            used += need
        if skipped:
            runtime.note("uz_pairs", f"over_limit:{skipped}")
        if not merged or len(merged) == (len(old) if type(old) is dict else 0):
            return payload
        return {**payload, KEY: merged}
    except Exception as exc:                  # noqa: BLE001 - the write goes on with the Russian JSON
        try:
            runtime.note("uz_pairs", "attach_failed:" + type(exc).__name__)
        except Exception:                     # noqa: BLE001
            pass
        return payload


def strip(payload: Any) -> Any:
    """The same JSON without the key (the ONE function every answer that hands a stored JSON over calls); a payload with no key is returned as it is."""
    if type(payload) is dict and KEY in payload:
        return {k: v for k, v in payload.items() if k != KEY}
    return payload


def remember(payload: Any) -> None:
    """The frozen pairs of a stored JSON go into the lowest layer of an Uzbek request (after the list of the request, the permanent pairs and the constants; the first one wins; «no translation» is never made)."""
    try:
        layer = runtime.STORED.get()
        pairs = payload.get(KEY) if type(payload) is dict else None
        if layer is None or type(pairs) is not dict:
            return
        for ru, uz in pairs.items():
            if len(layer) >= MAX_STORED:
                runtime.note("uz_pairs", "stored_full")
                return
            if type(ru) is str and type(uz) is str and uz and uz != ru:
                layer.setdefault(ru, uz)
    except Exception as exc:                  # noqa: BLE001
        try:
            runtime.note("uz_pairs", "remember_failed:" + type(exc).__name__)
        except Exception:                     # noqa: BLE001
            pass
