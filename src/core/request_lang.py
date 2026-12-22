"""The language of the request that is being served (UZ-C3, part B; LESSONS 341, 347): ONE function, ``request_language()``, says whether the person who sent it works in Uzbek.

The header ``X-Lang`` is read by a pure ASGI layer that every request passes (the file upload too); the function answers ``uz`` only when the header says ``uz`` AND the
Uzbek texts are switched on (``ALGO_UZ_TEXTS=1``, read at the call: switching them off on a server makes every new person and every letter Russian at once). Anything else is ``ru``.
It is used to give a NEW person his language when he is created and to choose the language of a letter that goes to somebody the system does not know yet; a person who
exists is spoken to in ``users.language``.
"""
from __future__ import annotations

import contextvars
import os

RU = "ru"
UZ = "uz"
_LANG: "contextvars.ContextVar[str]" = contextvars.ContextVar("request_lang", default=RU)


def _from_headers(headers) -> str:
    for name, value in headers:
        if name == b"x-lang":
            return UZ if value.strip().lower() == b"uz" else RU
    return RU


class RequestLanguage:
    """``app.add_middleware(RequestLanguage)``: remembers ``X-Lang`` of the request for the time of its work (the tasks that run after the answer are inside it too)."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        token = _LANG.set(_from_headers(scope.get("headers", ())))
        try:
            await self.app(scope, receive, send)
        finally:
            _LANG.reset(token)


def request_language() -> str:
    """``uz`` or ``ru``: the language of the request being served; ``ru`` when there is no header, the header is anything but «uz», or the Uzbek texts are off."""
    if os.environ.get("ALGO_UZ_TEXTS") != "1":
        return RU
    return _LANG.get()


def centre_language(settings) -> "str | None":
    """The language of a CENTRE (``organizations.settings.default_language``, ``ru`` | ``uz``) - the language it speaks to a person the system does not know yet; ``None`` when the centre has not chosen
    (then the language of the request counts, as before). Anything but those two words (a damaged value) is «not chosen»."""
    value = settings.get("default_language") if isinstance(settings, dict) else None
    return value if value in (RU, UZ) else None
