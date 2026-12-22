"""
ALGO Auth Service — FastAPI REST API
Аутентификация, организации, студенты, группы, diagnostic invites.
"""

from dotenv import load_dotenv

load_dotenv()  # Загрузить .env до чтения os.getenv()

import logging
import os
import traceback
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

# Centralised database config (single source of truth)
from src.core.database import get_db
from src.core.config import get_settings as _get_settings

# Dev (quick login)
from src.auth.dev_router import router as dev_router

# Auth
from src.auth.router import router as auth_router
from src.auth.attendance_excuses_router import router as attendance_excuses_router
from src.auth.payments_router import router as payments_router
from src.auth.payroll_router import router as payroll_router
from src.auth.my_payroll_router import router as my_payroll_router
from src.api.internal_router import router as internal_router

# Platform console (pack «Консоль-1»): /api/v1/platform/*, the public demo request, «Задать пароль» by link
from src.auth import platform_errors
from src.auth.platform_router import router as platform_router
from src.auth.demo_requests_router import router as demo_requests_router
from src.auth.password_links_router import router as password_links_router
from src.auth.password_reset_router import router as password_reset_router
from src.auth.email_change_router import router as email_change_router
from src.auth.support_router import router as support_router

# Настройка логирования через structlog
from src.core.middleware import configure_logging, RequestIDMiddleware
from src.core.startup_guard import is_dev_env
from src.auth import business_clock as bc
configure_logging(is_development=is_dev_env())
logger = logging.getLogger(__name__)


# ============================================================================
# КОНФИГУРАЦИЯ
# ============================================================================


class Settings:
    """Настройки приложения (non-DB settings live here; DB is in database.py)"""

    DEBUG: bool = os.getenv("DEBUG", "false").lower() == "true"


settings = Settings()


# ============================================================================
# LIFESPAN
# ============================================================================


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifecycle управление приложением"""
    # Startup
    logger.info("Starting ALGO Auth Service...")

    # AUTH-GATE: the places of the thread pool (anyio keeps one per event loop) and the rule that keeps the pools from locking each other (a warning, not a refusal)
    import anyio.to_thread
    anyio.to_thread.current_default_thread_limiter().total_tokens = _get_settings().thread_pool_size
    from src.core import overload
    overload.warn_if_rule_broken()
    overload.warn_if_workers_exceed_connections()    # READY1-FIX-B 13.1: WEB_CONCURRENCY x pools against max_connections
    from src.core import request_watch
    request_watch.WATCHDOG.start()                   # READY-1: the watchdog of requests that do not come back (a thread of its own, holds no lock)

    # Сессия БД обязана быть в UTC (ROADMAP #49): иначе now()/aware-значения в naive-колонках сдвинутся.
    # Проверяем до миграций; при другом поясе сервис не стартует.
    from src.core.database import engine as _engine
    from src.core.db_timezone import verify_database_timezone

    verify_database_timezone(_engine)

    # Letters carry links built from FRONTEND_URL / CONSOLE_URL: on a deployed stack they must not point at localhost.
    from src.mail.config import localhost_urls

    if os.getenv("APP_ENV", "production") in ("staging", "production") and (bad_urls := localhost_urls()):
        logger.warning(
            "MAIL LINKS POINT AT LOCALHOST: %s is not set to the public address. The letters 'Задать пароль' / 'Сброс пароля' / 'Новая заявка' "
            "would carry useless links.", ", ".join(bad_urls),
        )

    # K3 (A9): the product and the landing on different hosts (fatal with REQUIRE_DISTINCT_SITE_HOSTS=true); Turnstile key present
    from src.core.startup_guard import check_origin_settings, check_public_urls

    check_public_urls()
    check_origin_settings()  # AD-2: no ``*`` in CORS_ORIGINS on a deployed stack; a path in FRONTEND_URL is reported

    # R1-B 4.3: the migrations are applied ONCE before gunicorn (docker-entrypoint.sh); the worker only checks that the database is at the head
    from src.core.schema_head import check_schema_at_head

    try:
        check_schema_at_head(_engine)
        logger.info("Schema is at the head of the migrations.")
    except Exception as e:
        logger.error("Start refused: %s", e)
        raise

    # The schema comes from the migrations only (LD-27): no Base.metadata.create_all here - it swallowed its own errors and
    # quietly added a table that a migration forgot (tests/test_schema_comes_from_migrations_pg.py pins head == models).

    # R3 4 (LD-23): the background retry of the release of exams (every 15 minutes, one executor among the workers); stops with the application
    import asyncio

    from src.auth import exam_release_worker

    sweep_stop = asyncio.Event()
    sweep_task = asyncio.create_task(exam_release_worker.run_forever(sweep_stop)) if exam_release_worker.enabled() else None

    yield

    # Shutdown
    logger.info("Shutting down ALGO Auth Service...")
    request_watch.WATCHDOG.stop()
    if sweep_task is not None:
        sweep_stop.set()
        try:
            await asyncio.wait_for(sweep_task, timeout=10)
        except (asyncio.TimeoutError, Exception):      # a round that is waiting for exam-service is abandoned; the markers stay for the next start
            sweep_task.cancel()


# ============================================================================
# ПРИЛОЖЕНИЕ
# ============================================================================

_is_dev = is_dev_env()
app = FastAPI(
    title="ALGO Auth Service",
    description="Аутентификация, управление организациями, студентами, группами и diagnostic invites.",
    version="1.0.0",
    docs_url="/docs" if _is_dev else None,
    redoc_url="/redoc" if _is_dev else None,
    lifespan=lifespan,
)

# CORS — use core settings (handles JSON list from .env correctly)
_allowed_origins = _get_settings().cors_origins
# DM-001: an import file declared larger than the limit is refused (413) before its body is read; no Content-Length at all -> 411
from src.auth.import_limits import MAX_IMPORT_BYTES as _MAX_IMPORT_BYTES
from src.auth.support_rules import MAX_ATTACHMENT_BYTES as _SUPPORT_MAX_BYTES
from src.core.upload_limit import UploadSizeLimitMiddleware
from src.core.overload import ConcurrencyFuse
app.add_middleware(ConcurrencyFuse)  # AUTH-GATE: the first added is the innermost - INSIDE CORS and RequestID, so the 503 of a full server carries the CORS headers and the request id; /health* are outside it
app.add_middleware(
    UploadSizeLimitMiddleware,
    limits={
        "/org/import/preview": (_MAX_IMPORT_BYTES, "5 МБ"),
        "/org/import/commit": (_MAX_IMPORT_BYTES, "5 МБ"),
        "/attachments": (_SUPPORT_MAX_BYTES, "2 МБ"),  # K4a: one screenshot per request, POST …/support/tickets/{id}/attachments
    },
)
from src.core.origin_guard import OriginGuardMiddleware
app.add_middleware(OriginGuardMiddleware)  # AD-2: a POST/PUT/PATCH/DELETE that another site started is 403 before anything is read (outside the upload limit: a foreign upload is refused first; inside RequestID: the 403 carries X-Request-ID)
app.add_middleware(RequestIDMiddleware)  # wraps the upload limit: its 411/413 carry X-Request-ID too
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Algo-Message"],  # UZ-P0 С10: a screen on another origin may read it
)

from src.auth.platform_http import PlatformResponseHeaders
app.add_middleware(PlatformResponseHeaders)  # after CORS = outside it: /api/v1/platform answers carry no CORS headers and no cache

from src.core.request_lang import RequestLanguage
app.add_middleware(RequestLanguage)  # UZ-C3 B: ``X-Lang`` of EVERY request (files too) for ``request_language()``: the language a new person is created with

if os.environ.get("ALGO_UZ_TEXTS") == "1":    # UZ-C1: the OUTERMOST layer (503, 413, 403 pass through it); not imported without the variable
    try:
        from src.core.uz.outgoing import UzOutgoing, load_fields as _uz_load_fields
        _uz_load_fields()
        from src.core.uz.rewrite import load_all
        load_all()                             # the modules a request would load later: a translation by the text must not depend on what was opened before
        app.add_middleware(UzOutgoing)
    except Exception as _uz_exc:               # a broken layer never stops the service: Russian only
        os.environ["ALGO_UZ_TEXTS"] = "0"
        logging.getLogger("algo.uz").error("uz_off why=%s", f"{type(_uz_exc).__name__}: {_uz_exc}".replace("\n", " ")[:300])

# Prometheus metrics
from prometheus_fastapi_instrumentator import Instrumentator
Instrumentator(excluded_handlers=["/metrics", "/health/live", "/health/ready"]).instrument(app).expose(app)


def _cors_headers(request) -> dict:
    """Build CORS headers for error responses so the browser shows the real error."""
    origin = request.headers.get("origin", "")
    if origin in _allowed_origins or "*" in _allowed_origins:
        return {
            "Access-Control-Allow-Origin": origin or _allowed_origins[0],
            "Access-Control-Allow-Credentials": "true",
        }
    return {}


from src.core import algo_message  # UZ-P0 С10: ``X-Algo-Message: 1`` on an error whose text is ours


# Handle HTTPException with CORS headers (401, 403, 404 etc.)
@app.exception_handler(HTTPException)
async def http_exception_handler(request, exc: HTTPException):
    # exc.headers carries Retry-After (429) / WWW-Authenticate (401): the CORS headers must not replace them
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=algo_message.with_mark({**(exc.headers or {}), **_cors_headers(request)}, exc.detail),
    )


# Handle domain/service errors (InvalidCredentialsError, etc.)
# Detail is {code, message} so the frontend can branch on `code` instead of
# pattern-matching the (Russian) message text.
from src.core.exceptions import AlgoException, EXCEPTION_STATUS_MAP


@app.exception_handler(AlgoException)
async def algo_exception_handler(request, exc: AlgoException):
    status_code = EXCEPTION_STATUS_MAP.get(type(exc), 400)
    return JSONResponse(
        status_code=status_code,
        content={"detail": {"code": exc.code, "message": exc.message}},
        headers=algo_message.with_mark(_cors_headers(request), exc.message),
    )


# AUTH-GATE: no connection in ``pool_timeout`` seconds is an honest 503 (the text for a write says the action may have been saved), not the 500 below
import sqlalchemy.exc as _sa_exc
from src.core.overload import pool_timeout_handler

app.add_exception_handler(_sa_exc.TimeoutError, pool_timeout_handler)


# READY-1: a statement or a lock wait that ran out its limit (120 s / 60 s, engine of the application) is a 503 «Не сохранено, повторите» with Retry-After, not a 500; any other OperationalError goes to the global handler below
from src.core.overload import db_limit_handler, is_db_limit


async def _operational_error_handler(request, exc):
    if is_db_limit(exc):
        return await db_limit_handler(request, exc)
    return await global_exception_handler(request, exc)


app.add_exception_handler(_sa_exc.OperationalError, _operational_error_handler)


# Global exception handler. The client gets a fixed text and the request id; everything else (the exception text, which can carry
# SQL, parameters and hosts, and the traceback) goes to the log only, in every environment (LD-18).
INTERNAL_ERROR_TEXT = "Внутренняя ошибка сервера"


@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    request_id = getattr(request.state, "request_id", None) or str(uuid.uuid4())
    tb = traceback.format_exception(type(exc), exc, exc.__traceback__)
    logger.error("Unhandled error [request_id=%s] %s %s: %s", request_id, request.method, request.url.path, "".join(tb))
    response = JSONResponse(
        status_code=500,
        content={"detail": INTERNAL_ERROR_TEXT, "request_id": request_id},
        headers=algo_message.with_mark({**_cors_headers(request), "X-Request-ID": request_id}, INTERNAL_ERROR_TEXT),
    )
    if os.environ.get("ALGO_UZ_TEXTS") == "1":     # UZ-C1: a 500 is made outside every layer, so the handler translates its own answer
        try:
            from src.core.uz.outgoing import translate_response
            response = translate_response(request, response)
        except Exception:                      # noqa: BLE001 - the 500 itself must go out
            pass
    return response


# ─── Routers ───
app.include_router(auth_router, prefix="/api/v1")
app.include_router(attendance_excuses_router, prefix="/api/v1")
app.include_router(payments_router, prefix="/api/v1")
app.include_router(payroll_router, prefix="/api/v1")
app.include_router(my_payroll_router, prefix="/api/v1")
app.include_router(internal_router, prefix="/api/v1")
platform_errors.register(app)  # PlatformError -> {"detail", "code"}; Russian 422 for the new routes only
app.include_router(platform_router, prefix="/api/v1")
app.include_router(demo_requests_router, prefix="/api/v1")
app.include_router(password_links_router, prefix="/api/v1")
app.include_router(password_reset_router, prefix="/api/v1")
app.include_router(email_change_router, prefix="/api/v1")
app.include_router(support_router, prefix="/api/v1")
# analytics_router removed — analytics live in diagnostic-service (port 8002)

# ─── Dev Router (quick login) — dev environment only, never in staging/prod ───
if _is_dev:
    app.include_router(dev_router, prefix="/api/v1")



# ============================================================================
# PYDANTIC МОДЕЛИ (только для оставшихся эндпоинтов)
# ============================================================================


class HealthResponse(BaseModel):
    """Проверка здоровья"""

    status: str
    version: str
    database: str
    timestamp: datetime
    test_clock: bool = False  # TIME-TESTS: true only on the end-to-end stand; the smoke check of stage / prod requires false


# ============================================================================
# ENDPOINTS: HEALTH
# ============================================================================


@app.get("/health/live", tags=["System"], summary="Liveness probe")
async def health_live():
    """Always 200 — no dependency checks, no database, no thread of the pool (outside the fuse)."""
    return {"status": "alive"}


@app.get("/version", tags=["System"], summary="Deployed release metadata")
def release_version():
    """Return non-secret metadata for the exact deployed auth-service release.

    This endpoint deliberately does not replace ``/health``: health probes
    answer whether dependencies are available, while release metadata answers
    which immutable source revision is currently running.
    """
    return {
        "service": "auth-service",
        "app_version": "1.0.0",
        "release_sha": os.getenv("RELEASE_SHA", "unknown"),
        "release_ref": os.getenv("RELEASE_REF", "unknown"),
        "released_at": os.getenv("RELEASED_AT", "unknown"),
    }


@app.get("/health/ready", tags=["System"], summary="Readiness probe")
def health_ready(db: Session = Depends(get_db)):
    """Returns 200 if DB reachable, 503 otherwise. A sync ``def``: the query runs in the thread pool, not in the event loop (AUTH-GATE Г4); outside the fuse."""
    db_ok = True
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("Readiness DB check failed: %s", exc)
        db_ok = False

    payload = {
        "status": "ready" if db_ok else "not_ready",
        "version": "1.0.0",
        "database": "ok" if db_ok else "error",
    }
    return JSONResponse(status_code=200 if db_ok else 503, content=payload)


@app.get("/health", response_model=HealthResponse, tags=["System"], summary="Health check (legacy)")
def health_check(db: Session = Depends(get_db)):
    """Backward-compatible health check (the Docker probe). A sync ``def``: the query runs in the thread pool, not in the event loop; outside the fuse."""
    try:
        db.execute(text("SELECT 1"))
        db_status = "connected"
    except Exception as e:
        logger.warning("Health check: database unreachable: %s", e)
        db_status = "error"  # the text of the failure (host, DSN, SQL) is for the log, not for an anonymous caller

    return HealthResponse(
        status="healthy" if db_status == "connected" else "degraded",
        version="1.0.0",
        database=db_status,
        timestamp=datetime.now(timezone.utc),
        test_clock=bc.TEST_CLOCK_MODE,
    )

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=settings.DEBUG)
