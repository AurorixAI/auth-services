"""Errors of the platform API and the public demo request: ``{"detail": "<русский текст>", "code": "<machine_code>"}``.

``PlatformError`` is raised anywhere in the new modules; ``register(app)`` installs its handler and a Russian 422 for the
body-validation errors of the new routes (the other routes keep FastAPI's default).
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from src.core import algo_message

logger = logging.getLogger(__name__)

NEW_PREFIXES = ("/api/v1/platform", "/api/v1/public/demo-requests", "/api/v1/auth/password-links", "/api/v1/auth/password/forgot", "/api/v1/auth/email-change", "/api/v1/auth/support")

VALIDATION_TEXT = "Проверьте заполнение формы"


class PlatformError(Exception):
    def __init__(
        self,
        status_code: int,
        message: str,
        code: str,
        *,
        fields: Optional[Dict[str, str]] = None,
        retry_after: Optional[int] = None,
        extra: Optional[dict] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code
        self.fields = fields
        self.retry_after = retry_after
        self.extra = extra or {}


def validation_error(fields: Dict[str, str], message: str = VALIDATION_TEXT) -> PlatformError:
    return PlatformError(422, message, "validation_error", fields=fields)


def _cors(request: Request) -> dict:
    from src.core.config import get_settings

    origin = request.headers.get("origin", "")
    allowed = get_settings().cors_origins
    if origin and (origin in allowed or "*" in allowed):
        return {"Access-Control-Allow-Origin": origin, "Access-Control-Allow-Credentials": "true"}
    return {}


def error_body(exc: PlatformError) -> dict:
    body: dict = {"detail": exc.message, "code": exc.code}
    if exc.fields is not None:
        body["fields"] = exc.fields
    if exc.retry_after is not None:
        body["retry_after"] = exc.retry_after
    body.update(exc.extra)
    return body


async def platform_error_handler(request: Request, exc: PlatformError):
    headers = _cors(request)
    if exc.retry_after is not None:
        headers["Retry-After"] = str(exc.retry_after)
    return JSONResponse(status_code=exc.status_code, content=error_body(exc), headers=algo_message.with_mark(headers, exc.message))


_RU = {
    "missing": "Обязательное поле",
    "string_too_short": "Слишком короткое значение",
    "string_too_long": "Слишком длинное значение",
    "string_type": "Нужен текст",
    "int_type": "Нужно целое число",
    "int_parsing": "Нужно целое число",
    "bool_type": "Нужно значение да/нет",
    "uuid_parsing": "Некорректный идентификатор",
    "enum": "Недопустимое значение",
    "literal_error": "Недопустимое значение",
    "greater_than_equal": "Слишком маленькое значение",
    "less_than_equal": "Слишком большое значение",
    "value_error": "Некорректное значение",
}


_OURS_TYPES = frozenset({"value_error", "password_rule", "password_nul"})   # the checks WE wrote (a validator raising ValueError / the password rule); the framework's own types (missing, int_parsing, ...) are not ours


def _mark_ours(body: Dict[str, Any]) -> Dict[str, Any]:
    """The standard 422 of FastAPI, its form unchanged; a row whose text WE wrote for a person (our check, text with Cyrillic letters) gets ``ours: true`` - the screen shows such a row, not a phrase of the framework."""
    for row in body.get("detail") or ():
        if isinstance(row, dict) and row.get("type") in _OURS_TYPES and algo_message.is_ours(row.get("msg")):
            row["ours"] = True
    return body


def _without_length(response) -> Dict[str, str]:
    return {k: v for k, v in response.headers.items() if k.lower() not in ("content-length", "content-type")}


async def validation_handler(request: Request, exc: RequestValidationError):
    """Russian 422 for the new routes; everything else is handled exactly as FastAPI does by default."""
    if not request.url.path.startswith(NEW_PREFIXES):
        from fastapi.exception_handlers import request_validation_exception_handler

        response = await request_validation_exception_handler(request, exc)
        return JSONResponse(status_code=response.status_code, content=_mark_ours(json.loads(response.body)), headers=_without_length(response))
    fields: Dict[str, str] = {}
    for err in exc.errors():
        loc = [str(p) for p in err.get("loc", ()) if p not in ("body", "query", "path")]
        key = ".".join(loc) or "_"
        fields.setdefault(key, _RU.get(err.get("type", ""), "Некорректное значение"))
    err = PlatformError(422, VALIDATION_TEXT, "validation_error", fields=fields)
    return JSONResponse(status_code=422, content=error_body(err), headers=algo_message.with_mark(_cors(request), VALIDATION_TEXT))


async def payment_error_handler(request: Request, exc):
    """R3d Д1: the ONE place that turns a money refusal nobody caught on its road (``BackdateOwnerOnly``, ``OpeningOwnerOnly``, ``RestoreOwnerOnly`` and the rest of ``PaymentError``) into its own status and ``{code, message}``, never a 500."""
    logger.warning("money refusal reached the common handler (its router did not catch it): %s code=%s %s %s", type(exc).__name__, getattr(exc, "code", None), request.method, request.url.path)
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=algo_message.with_mark(_cors(request), exc.detail))


BAD_CODE_TEXT = "Не найдено"


async def bad_code_handler(request: Request, exc):
    """ALGO-58: a code in an address (a student, a group, a membership, a payment, ...) that is not a code at all (``/owner/students/undefined``) reached the database as ``invalid input syntax for type uuid`` and was a 500 with a
    trace in the log.  It is a thing that is not there: 404, in ONE place for every address with a code.  Any other ``DataError`` is what it was - a 500 of the common handler."""
    if "invalid input syntax for type uuid" not in str(getattr(exc, "orig", None) or exc):
        raise exc
    return JSONResponse(status_code=404, content={"detail": {"code": "NOT_FOUND", "message": BAD_CODE_TEXT}}, headers=algo_message.with_mark(_cors(request), BAD_CODE_TEXT))


def register(app) -> None:
    from sqlalchemy.exc import DataError

    from .payments_service import PaymentError  # lazy: the money modules are heavy

    app.add_exception_handler(DataError, bad_code_handler)
    app.add_exception_handler(PlatformError, platform_error_handler)
    app.add_exception_handler(PaymentError, payment_error_handler)
    app.add_exception_handler(RequestValidationError, validation_handler)
