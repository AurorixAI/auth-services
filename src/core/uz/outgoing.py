"""The layer at the exit: an Uzbek request gets the phrases of its answer in Uzbek.

A pure ASGI layer OUTSIDE all the layers of ours (the 503 of a full server, the 413 and the 403 pass through it).  A 500 is made by the handler of
``Exception``, which stands outside every layer: it calls ``translate_response`` itself.  Only ``application/json``; the status and the other headers stay,
``Content-Length`` is recomputed; a streamed or a big answer that is not JSON is never collected.  Any error of the layer gives the original body.
The kind of a field comes from its NAME (``fields.json``): ``text`` is looked up, ``data`` never.
"""
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from typing import Callable, Optional

from src.core.uz import catalog, registry, runtime
from src.core.uz.registry import CYR, MISSING, NO

LOGGER = logging.getLogger("algo.uz")
MAX_COLLECTED_BYTES = 16 * 1024 * 1024
OUT_COUNTS: Counter = Counter()           # found | constant | no | missing | unknown_field | failure | layer_error
UNKNOWN_FIELDS: Counter = Counter()
MAX_UNKNOWN_FIELDS = 2000
OBSERVER: Optional[Callable[..., None]] = None      # the shadow run: (route, key, kind, ru, outcome, uz)
_FIELDS = {"text": frozenset(), "data": frozenset(), "pair": frozenset(), "routes": {}}
_ESCAPED_CYR = b"\\u04"
WRITING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CONSOLE_PREFIX = "/api/v1/platform"                 # the console of the team is Russian only, whatever ``X-Lang`` says (UZ-С2 п. 5)
_DATE_KEY = re.compile(r"^\d{4}-\d{2}-\d{2}_")      # a key made of a date and a lesson («2026-11-23_lesson-mon»): a code of ours, never a phrase


def load_fields(path: Optional[str] = None) -> None:
    raw = catalog.load_fields(path)
    _FIELDS["text"], _FIELDS["data"], _FIELDS["pair"], _FIELDS["routes"] = frozenset(raw.get("text", ())), frozenset(raw.get("data", ())), frozenset(raw.get("pair", ())), dict(raw.get("routes", {}))


def kind_of(key: str, route_key: str, parent: str = "") -> Optional[str]:
    """The kind of a field by its NAME: a rule of the route by ``parent.key`` first (``remarks.text``: the text of a person inside a list of the answer), then by ``key``, then the common table."""
    routes = _FIELDS["routes"]
    kind = (parent and routes.get(f"{route_key}|{parent}.{key}")) or routes.get(route_key + "|" + key)
    if kind:
        return kind
    if _DATE_KEY.match(key):
        return "data"
    if key in _FIELDS["text"] or f"{parent}.{key}" in _FIELDS["text"]:
        return "text"
    if key in _FIELDS["pair"]:
        return "pair"
    return "data" if key in _FIELDS["data"] else None


def is_console(path) -> bool:
    return isinstance(path, str) and (path == CONSOLE_PREFIX or path.startswith(CONSOLE_PREFIX + "/"))


def is_uz(headers) -> bool:
    for name, value in headers:
        if name == b"x-lang":
            return value.strip().lower() == b"uz"
    return False


_VALUE_ERROR = "Value error, "          # pydantic puts it in front of the text that a validator of ours raised (the standard 422); the screens take it off


def translate_string(s: str, reg: dict) -> tuple:
    """``(text, outcome)``: the list of the request, then the constants by the text; whatever is not known stays as it is."""
    if s.startswith(_VALUE_ERROR):
        text, outcome = translate_string(s[len(_VALUE_ERROR):], reg)
        return _VALUE_ERROR + text, outcome
    r = reg.get(s, MISSING)
    if r is MISSING:
        r = runtime.PERMANENT.get(s, MISSING)
    outcome = "found"
    if r is MISSING:
        r, _why = registry.text_uz(s)
        outcome = "constant"
    if r is MISSING:
        frozen = runtime.STORED.get()
        r = frozen.get(s, MISSING) if frozen else MISSING            # UZ-С3 А2: the pairs frozen in the database, the lowest layer; never ``NO``
        outcome = "stored"
    if r is MISSING:
        return s, "missing"
    if r is NO:
        return s, "no"
    return r, outcome


def translate_pair(s: str, reg: dict) -> tuple:
    """UZ-С3 А3: a field that holds a phrase the server WROTE into the database or a person's text (a reason, a comment): only a pair of this request, a frozen pair or a stored sentence the reader
    recognises (``stored.read``); never a constant by its text, so a person's words that happen to be a phrase of the dictionary stay his."""
    r = reg.get(s, MISSING)
    if r is MISSING:
        frozen = runtime.STORED.get()
        r = frozen.get(s, MISSING) if frozen else MISSING
    if r is MISSING:
        from src.core.uz import stored

        stored.read("", s)
        r = reg.get(s, MISSING)
    if r is MISSING:
        return s, "missing"
    if r is NO:
        return s, "no"
    return r, "stored"


def translate_json(raw: bytes, reg: dict, route_key: str = "") -> Optional[bytes]:
    """The body with the phrases in Uzbek; ``None`` when nothing changes (the original bytes go out untouched)."""
    if b"\xd0" not in raw and b"\xd1" not in raw and _ESCAPED_CYR not in raw:
        return None
    data = json.loads(raw)
    changed = [False]

    def one(s: str, key: str, kind: Optional[str]):
        if not CYR.search(s):
            return s
        if kind in ("text", "pair"):
            out, outcome = (translate_string if kind == "text" else translate_pair)(s, reg)
            if runtime.STATS["on"]:
                OUT_COUNTS[outcome] += 1
        else:
            out, outcome = s, ("data" if kind == "data" else "unknown_field")
            if kind == "data" and reg.get(s, NO) is not NO:          # UZ-С6: a sentence THIS request built and translated goes out in a field of the data: it stays Russian, but the journal names the field (``details`` of the window of leaving was silent)
                runtime.note(route_key, "data_field", s, key)
            if kind is None and runtime.STATS["on"]:
                OUT_COUNTS["unknown_field"] += 1
                if len(UNKNOWN_FIELDS) < MAX_UNKNOWN_FIELDS or (route_key, key) in UNKNOWN_FIELDS:      # a dict whose keys are ids of people would grow it for ever
                    UNKNOWN_FIELDS[(route_key, key)] += 1
        if OBSERVER is not None:
            OBSERVER(route_key, key, kind, s, outcome, out)
        if out != s:
            changed[0] = True
        return out

    def walk(x, key: str, kind: Optional[str]):
        t = type(x)
        if t is str:
            return one(x, key, kind)
        if t is dict:
            if key == "fields":                 # ``{"fields": {field: sentence}}`` of the 422 of the new routes: the names are ours, the values are phrases of the server
                return {k: walk(v, k, "text" if type(v) is str else kind_of(k, route_key)) for k, v in x.items()}
            if kind == "pair":                 # ``cancellationReasons``: the keys are ids of lessons («2026-10-28_lesson-l2»), not names of fields: a key that looks like a date is the reason of a lesson too
                return {k: walk(v, k, "pair" if type(v) is str else kind_of(k, route_key, key)) for k, v in x.items()}
            return {k: walk(v, k, kind_of(k, route_key, key) or kind) for k, v in x.items()}          # a key with no kind of its own (a number of a lesson, an id) takes the kind of the dictionary it stands in, when that has one
        if t is list:
            return [walk(v, key, kind) for v in x]
        return x

    out = walk(data, "", None)
    if not changed[0]:
        return None
    return json.dumps(out, ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":")).encode("utf-8")


def _route_key(scope) -> str:
    """``METHOD /path`` of the route template without ``/api/v1`` and ``/auth`` in front (the same key in the application and in a test that mounts a router alone)."""
    route = scope.get("route")
    path = getattr(route, "path", None)
    if not path:
        return ""
    for prefix in ("/api/v1", "/auth"):
        if path.startswith(prefix + "/"):
            path = path[len(prefix):]
    return f"{scope.get('method', '')} {path}"


class UzOutgoing:
    """``app.add_middleware(UzOutgoing)`` AFTER every other layer (the last added is the outermost)."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or is_console(scope.get("path")):
            await self.app(scope, receive, send)
            return
        if not is_uz(scope.get("headers", ())):
            if scope.get("method") in WRITING_METHODS:          # UZ-С3 А1: a request that writes keeps the list of pairs whatever its language (the phrases it stores need their Uzbek side); the answer goes out untouched
                token, ptoken = runtime.REG.set({}), runtime.PATH.set(scope)
                try:
                    await self.app(scope, receive, send)
                finally:
                    runtime.REG.reset(token)
                    runtime.PATH.reset(ptoken)
            else:
                await self.app(scope, receive, send)
            return
        reg: dict = {}
        token, ptoken, stoken = runtime.REG.set(reg), runtime.PATH.set(scope), runtime.STORED.set({})
        state = {"start": None, "chunks": [], "size": 0, "mode": "wait"}

        async def flush_original() -> None:
            await send(state["start"])
            for chunk in state["chunks"]:
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            state["chunks"], state["mode"] = [], "pass"

        async def out(message) -> None:
            if state["mode"] == "pass":
                await send(message)
            elif message["type"] == "http.response.start":
                headers = {k.lower(): v for k, v in message.get("headers", ())}
                if message.get("status") in (204, 304) or b"application/json" not in headers.get(b"content-type", b"").lower() or b"content-encoding" in headers:
                    state["mode"] = "pass"
                    await send(message)
                else:
                    state["start"], state["mode"] = message, "collect"
            elif message["type"] == "http.response.body" and state["mode"] == "collect":
                body = message.get("body", b"")
                state["chunks"].append(body)
                state["size"] += len(body)
                if state["size"] > MAX_COLLECTED_BYTES:          # too big to parse, in one piece or in many: the original goes out untouched
                    if message.get("more_body"):
                        await flush_original()
                    else:
                        state["chunks"].pop()
                        await flush_original()
                        await send(message)
                    return
                if message.get("more_body"):
                    return
                raw = b"".join(state["chunks"])
                start = state["start"]
                try:
                    new = translate_json(raw, reg, _route_key(scope))
                except Exception as exc:                # noqa: BLE001 - the layer never breaks an answer
                    if runtime.STATS["on"]:
                        OUT_COUNTS["layer_error"] += 1
                    runtime.note("outgoing", "layer_error:" + type(exc).__name__)
                    new = None
                if new is not None:
                    headers_out = [(k, v) for k, v in start.get("headers", ()) if k.lower() != b"content-length"]
                    headers_out.append((b"content-length", str(len(new)).encode("ascii")))
                    start = {**start, "headers": headers_out}
                    raw = new
                state["mode"] = "pass"
                await send(start)
                await send({"type": "http.response.body", "body": raw, "more_body": False})
            else:
                await send(message)

        try:
            await self.app(scope, receive, out)
        finally:
            runtime.REG.reset(token)
            runtime.PATH.reset(ptoken)
            runtime.STORED.reset(stoken)


def translate_response(request, response):
    """For the handler of a 500 (it stands outside this layer): the same answer with the Uzbek text when the request is Uzbek; else the response itself."""
    try:
        if not is_uz(request.scope.get("headers", ())) or is_console(request.scope.get("path")) or b"application/json" not in (response.headers.get("content-type") or "").encode().lower():
            return response
        new = translate_json(bytes(response.body), {}, "")
        if new is None:
            return response
        response.body = new
        response.headers["content-length"] = str(len(new))
    except Exception:                                   # noqa: BLE001
        if runtime.STATS["on"]:
            OUT_COUNTS["layer_error"] += 1
    return response
