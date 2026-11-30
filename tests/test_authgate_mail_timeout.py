"""AUTH-GATE ГФ1: a slow mail server cannot hold a place of the fuse for long.

A background task runs INSIDE the call of the application, so the place of the fuse is held until the letter is over (``overload.py``). The letter is cut by one
deadline for the whole send (SMTP_DEADLINE_SECONDS, 10 s by default), each step by SMTP_TIMEOUT_SECONDS (5 s). A local «deaf» SMTP server is used: a socket that
accepts the connection and says nothing. No network outside the machine.
"""
import asyncio
import contextlib
import os
import socket
import threading
import time

import pytest

pytestmark = pytest.mark.time_limit(120)  # a hang is a failure with a name (tests/hang_guard.py)

os.environ.setdefault("SECRET_KEY", "test-secret-key-must-be-at-least-32-chars-ok")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-key-must-be-at-least-32")
os.environ.setdefault("APP_ENV", "testing")

from email.message import EmailMessage  # noqa: E402

from src.core.overload import ConcurrencyFuse  # noqa: E402
from src.mail import config as mail_config  # noqa: E402
from src.mail import sender  # noqa: E402


@contextlib.contextmanager
def deaf_smtp(delay=None):
    """Accepts connections and keeps them. ``delay`` = None: says nothing at all; a number: answers every line (EHLO: with STARTTLS offered) after that many seconds
    (greeting first), so each step is slow but none of them is silent for long."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    stop = threading.Event()
    clients = []

    def serve(conn):
        conn.settimeout(0.1)
        if delay is None:
            return
        try:
            time.sleep(delay)
            conn.sendall(b"220 slow\r\n")
            while not stop.is_set():
                try:
                    data = conn.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    return
                time.sleep(delay)
                if data.upper().startswith(b"STARTTLS"):
                    conn.sendall(b"220 go\r\n")
                    stop.wait(30)                          # then silence: the TLS handshake of the client hangs
                    return
                conn.sendall(b"250-slow\r\n250 STARTTLS\r\n")
        except OSError:
            return

    def accept():
        server.settimeout(0.1)
        while not stop.is_set():
            try:
                conn, _ = server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            clients.append(conn)
            threading.Thread(target=serve, args=(conn,), daemon=True).start()

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    try:
        yield server.getsockname()[1]
    finally:
        stop.set()
        thread.join(2)
        for conn in clients:
            with contextlib.suppress(OSError):
                conn.close()
        server.close()


def mail_env(monkeypatch, port, *, timeout=None, deadline=None):
    monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("SMTP_PORT", str(port))
    monkeypatch.setenv("SMTP_USER", "u")
    monkeypatch.setenv("SMTP_PASSWORD", "p")
    monkeypatch.delenv("MAIL_STAGE_MODE", raising=False)
    monkeypatch.delenv("MAIL_ALLOWLIST", raising=False)
    for name, value in (("SMTP_TIMEOUT_SECONDS", timeout), ("SMTP_DEADLINE_SECONDS", deadline)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, str(value))


def letter():
    msg = EmailMessage()
    msg["To"] = "someone@example.com"
    msg["Subject"] = "x"
    msg.set_content("x")
    msg.letter_kind = "probe"
    return msg


def test_the_defaults_are_5_seconds_a_step_and_10_seconds_a_letter(monkeypatch):
    mail_env(monkeypatch, 25)
    cfg = mail_config.load()
    assert (cfg.smtp_timeout, cfg.smtp_deadline) == (5.0, 10.0)


def test_the_environment_sets_both_numbers(monkeypatch):
    mail_env(monkeypatch, 25, timeout=2, deadline=7)
    cfg = mail_config.load()
    assert (cfg.smtp_timeout, cfg.smtp_deadline) == (2.0, 7.0)


def test_a_deaf_server_cuts_the_letter_at_the_step_timeout(monkeypatch):
    with deaf_smtp() as port:
        mail_env(monkeypatch, port, timeout=0.5, deadline=3)
        started = time.perf_counter()
        assert sender.deliver(letter()) is False
        assert time.perf_counter() - started < 2.0


def test_one_deadline_for_the_whole_letter_not_a_timeout_per_step(monkeypatch):
    """Every step answers in 0.5 s (under the step timeout 0.9), so no step is silent for long; the letter is still cut at the deadline 1.2 s (before: after the sum of the steps)."""
    with deaf_smtp(delay=0.5) as port:
        mail_env(monkeypatch, port, timeout=0.9, deadline=1.2)
        started = time.perf_counter()
        assert sender.deliver(letter()) is False
        spent = time.perf_counter() - started
    assert spent < 1.9, spent


def test_the_place_of_the_fuse_is_freed_after_the_deadline_and_the_request_has_answered(monkeypatch):
    """A request whose background task is a letter to a deaf server: the answer (201) goes at once, the place is held up to the deadline, then it is free."""
    from starlette.applications import Starlette
    from starlette.background import BackgroundTask
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    with deaf_smtp() as port:
        mail_env(monkeypatch, port, timeout=5, deadline=1.0)

        async def endpoint(request):
            return JSONResponse({"ok": True}, status_code=201, background=BackgroundTask(sender.deliver, letter()))

        fuse = ConcurrencyFuse(Starlette(routes=[Route("/x", endpoint, methods=["POST"])]), settings=lambda: (1, 3.0))
        scope = {"type": "http", "method": "POST", "path": "/x", "headers": [], "query_string": b""}

        async def go():
            seen = {}
            started = time.perf_counter()

            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message):
                if message["type"] == "http.response.start":
                    seen["status"], seen["answered"] = message["status"], time.perf_counter() - started
                    seen["active_after_answer"] = fuse._gate.active

            await fuse(scope, receive, send)
            seen["done"] = time.perf_counter() - started
            seen["active_end"] = fuse._gate.active
            return seen

        seen = asyncio.run(go())
    assert seen["status"] == 201 and seen["answered"] < 0.5, seen
    assert seen["active_after_answer"] == 1                          # the place is held while the letter is sent (the accepted behaviour)
    assert 0.9 <= seen["done"] < 2.5, seen                           # and no longer than the deadline
    assert seen["active_end"] == 0
