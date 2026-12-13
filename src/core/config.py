"""
ALGO V1 — Application Settings (Pydantic BaseSettings)

Usage:
    from src.core.config import get_settings
    settings = get_settings()         # cached singleton

    # As a FastAPI dependency:
    from fastapi import Depends
    def my_route(s: Settings = Depends(get_settings)): ...
"""

from __future__ import annotations

from functools import lru_cache
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",  # silently ignore unknown env vars
    )

    # ── Application ───────────────────────────────────────────────────────────
    app_name: str = "ALGO Auth Service"
    app_version: str = "1.0.0"
    app_env: str = Field(
        default="production",
        pattern="^(development|staging|production|testing)$",
    )
    debug: bool = False

    # ── Database ──────────────────────────────────────────────────────────────
    database_url: str = "postgresql://postgres:password@localhost:5432/algo_v1"

    # Pools and the fuse of concurrent requests (AUTH-GATE). The rule that keeps the server from freezing: L < T and 2 * L + 6 <= C, where
    # L = http_concurrency_limit, T = thread_pool_size, C = db_pool_size + db_max_overflow (src/core/overload.py). A broken rule is a warning at the start.
    db_pool_size: int = 10
    db_max_overflow: int = 28
    db_pool_timeout: float = 5.0                  # seconds to wait for a connection (nginx waits 30)
    db_statement_timeout_ms: int = 120_000        # READY-1: ONE statement of a request runs at most this long (the engine of the application only; Alembic and the nightly reconcile do not get it); 0 = off
    db_lock_timeout_ms: int = 60_000              # READY-1: a request waits for a lock of a row / an advisory lock at most this long; 0 = off. Both are above the 30 s of nginx: whoever reaches them is lost for the human already
    thread_pool_size: int = 40                    # places of the thread pool every sync step of a request runs in (anyio's default)
    http_concurrency_limit: int = 16              # requests in work at the same time; 0 = the fuse is off (the quick rollback)
    http_heavy_read_limit: int = 10               # ALGO-79 C2: the reads that calculate the whole centre («Оплаты»: summary, status, income, balances) take at most this many of the places above; the rest is for writes and light reads (clamped to http_concurrency_limit - 4)
    http_heavy_queue_wait_seconds: float = 8.0    # how long such a read waits in its OWN queue (outside the general one: it holds no place, no thread, no connection) before the fast 503
    payments_index: bool = True                   # ALGO-79: the summary and the tabs of «Оплаты» (the routes only) share ONE calculation of the centre among the readers who came before it started; False = every reader works the centre out himself, as before
    http_queue_wait_seconds: float = 3.0          # how long a request waits for a place before the fast 503 (the exam and diagnostic services wait 5)

    # ── Redis ─────────────────────────────────────────────────────────────────
    redis_url: str = "redis://localhost:6379"
    redis_host: str = "localhost"
    redis_port: int = 6379

    # ── Auth — JWT ────────────────────────────────────────────────────────────
    secret_key: str = Field(
        default="change-me-in-production-must-be-at-least-32-chars",
        min_length=32,
    )
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 30
    algorithm: str = "HS256"

    # ── External APIs ─────────────────────────────────────────────────────────
    # Exam-service receives authoritative lifecycle notifications from this
    # service after an attendance-backed lesson cancellation.
    exam_service_url: str = "http://exam-service:8003/api/v1"
    internal_service_token: str = ""

    # ── Organization onboarding ───────────────────────────────────────────────
    # (Default is now False.) When True, a new org application is activated immediately (owner can log
    # in right away with the credentials they registered with) instead of
    # sitting in "pending" for manual admin review. The manual review path
    # (approve_organization / approve_org.sh) stays fully functional — flip
    # this back to False to require it again, no code changes needed.
    auto_approve_organizations: bool = Field(default=False)  # off since the console (pack «Консоль-1»): access is by invitation

    # Self-registration is closed: ``POST /auth/apply`` answers 410 «Регистрация по приглашению — оставьте заявку на демо»
    # (access comes from a demo request approved in the console). ``SELF_REGISTRATION_CLOSED=false`` reopens the old route.
    self_registration_closed: bool = Field(default=True)

    # ── CORS ──────────────────────────────────────────────────────────────────
    cors_origins: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    # ── Derived properties ────────────────────────────────────────────────────
    @property
    def is_testing(self) -> bool:
        return self.app_env == "testing"

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    """
    Cached settings singleton.

    The .env file is parsed exactly once at startup.
    Missing required fields raise a ValidationError immediately.
    """
    return Settings()
