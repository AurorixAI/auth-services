"""READY-1 (A2): the journal of long requests and the watchdog (src/core/request_watch.py). No database: the clock is the test's own, the evidence goes to the log."""
import asyncio
import logging
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core import overload, request_watch
from src.core.middleware import RequestIDMiddleware

pytestmark = pytest.mark.time_limit(60)

WATCH = "src.core.request_watch"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(request_watch, "clock", c)
    request_watch._ACTIVE.clear()
    yield c
    request_watch._ACTIVE.clear()


def _app(clock, advance, limit=2):
    app = FastAPI()

    @app.get("/org/students/{student_id}/card")
    async def card(student_id: str):
        clock.now += advance
        return {"ok": True}

    app.add_middleware(overload.ConcurrencyFuse, settings=lambda: (limit, 3.0))
    app.add_middleware(RequestIDMiddleware)
    return app


def test_a_request_longer_than_five_seconds_is_one_warning_with_the_route_and_without_the_values(clock, caplog):
    caplog.set_level(logging.INFO)
    r = TestClient(_app(clock, advance=6.0)).get("/org/students/4f1c9d2e-aaaa-bbbb-cccc-123456789012/card?q=secret-name", headers={"X-Request-ID": "req-slow-1"})
    assert r.status_code == 200
    lines = [rec.getMessage() for rec in caplog.records if rec.name == WATCH and rec.levelno == logging.WARNING]
    assert len(lines) == 1, lines
    line = lines[0]
    assert "GET /org/students/{student_id}/card" in line and "request_id=req-slow-1" in line
    assert "waited_for_place=0.0s" in line and "in_work=6.0s" in line
    assert "4f1c9d2e" not in line and "secret-name" not in line


def _app_with_background(clock, answer, background, limit=2):
    from fastapi import BackgroundTasks

    app = FastAPI()

    @app.post("/org/payments/{payment_id}/notify")
    async def notify(payment_id: str, tasks: BackgroundTasks):
        clock.now += answer                              # the time until the answer is sent

        def later():
            clock.now += background                      # the work AFTER the answer (the person has the answer already)
        tasks.add_task(later)
        return {"ok": True}

    app.add_middleware(overload.ConcurrencyFuse, settings=lambda: (limit, 3.0))
    app.add_middleware(RequestIDMiddleware)
    return app


@pytest.mark.parametrize("limit", [2, 0], ids=["fuse on", "fuse off"])
def test_a_slow_background_task_after_a_quick_answer_is_not_a_slow_request(clock, caplog, limit):
    """ALGO-72 А3: the count stops when the answer is sent: answer 0.1 s + a background task of 6 s - no line; the place of the fuse goes back after the task as before."""
    caplog.set_level(logging.INFO)
    r = TestClient(_app_with_background(clock, answer=0.1, background=6.0, limit=limit)).post("/org/payments/p1/notify", headers={"X-Request-ID": "req-bg"})
    assert r.status_code == 200
    assert [rec for rec in caplog.records if rec.name == WATCH and rec.levelno == logging.WARNING] == []
    assert request_watch.in_work() == 0


@pytest.mark.parametrize("limit", [2, 0], ids=["fuse on", "fuse off"])
def test_a_request_that_answers_in_six_seconds_itself_is_still_one_line(clock, caplog, limit):
    caplog.set_level(logging.INFO)
    r = TestClient(_app_with_background(clock, answer=6.0, background=0.0, limit=limit)).post("/org/payments/p1/notify", headers={"X-Request-ID": "req-slow-answer"})
    assert r.status_code == 200
    lines = [rec.getMessage() for rec in caplog.records if rec.name == WATCH and rec.levelno == logging.WARNING]
    assert len(lines) == 1 and "request_id=req-slow-answer" in lines[0] and "in_work=6.0s" in lines[0], lines     # once, not twice (the end after the answer and after the task)


def test_the_end_of_the_same_entry_twice_is_one_line(clock, caplog):
    caplog.set_level(logging.INFO)
    entry = request_watch.begin({"method": "GET", "path": "/x", "state": {"request_id": "req-twice"}}, 0.0)
    clock.now += 6.0
    request_watch.end(entry)
    request_watch.end(entry)
    assert len([rec for rec in caplog.records if rec.name == WATCH and rec.levelno == logging.WARNING]) == 1


def test_a_quick_request_writes_nothing(clock, caplog):
    caplog.set_level(logging.INFO)
    assert TestClient(_app(clock, advance=4.9)).get("/org/students/1/card").status_code == 200
    assert [rec for rec in caplog.records if rec.name == WATCH] == []
    assert request_watch.in_work() == 0


def test_the_wait_for_a_place_counts_into_the_time_of_a_long_request(clock, caplog):
    caplog.set_level(logging.INFO)
    entry = request_watch.begin({"method": "POST", "path": "/org/payments/9", "state": {"request_id": "req-w"}}, waited=3.0)
    clock.now += 2.5
    request_watch.end(entry)
    (rec,) = [r for r in caplog.records if r.name == WATCH]
    assert "waited_for_place=3.0s in_work=2.5s" in rec.getMessage() and "POST /org/payments/{}" in rec.getMessage()


def test_without_a_route_the_segments_with_values_are_masked():
    assert request_watch.route_path({"path": "/api/v1/auth/diagnostic/ABCD1234/confirm"}) == "/api/v1/auth/diagnostic/{}/confirm"
    assert request_watch.route_path({"path": "/api/v1/auth/org/groups"}) == "/api/v1/auth/org/groups"


def test_the_line_of_the_fuse_tells_how_many_are_in_work(clock, caplog):
    caplog.set_level(logging.INFO)
    held = [request_watch.begin({"method": "GET", "path": "/x"}, 0.0) for _ in range(3)]
    overload.STATS.waited = 1
    overload.STATS.flush()
    assert any("in work now 3" in rec.getMessage() for rec in caplog.records)
    for e in held:
        request_watch.end(e)


# ---- the watchdog ---------------------------------------------------------------------------------------


@pytest.fixture
def loop_thread():
    loop = asyncio.new_event_loop()
    started = threading.Event()

    async def parked():
        await asyncio.sleep(3600)

    def run():
        asyncio.set_event_loop(loop)
        loop.create_task(parked(), name="parked-task")
        loop.call_soon(started.set)
        loop.run_forever()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    assert started.wait(5)
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    t.join(5)


def test_a_request_in_work_25_seconds_is_an_error_with_stacks_tasks_and_the_snapshot_then_silence_for_a_minute(clock, caplog, loop_thread):
    caplog.set_level(logging.INFO)
    snapshots = []
    dog = request_watch.Watchdog(snapshot=lambda: snapshots.append(1) or ["pid=1 state=active wait=Lock/transactionid query_age_s=24.0 xact_age_s=24.0 blocked_by=[2] operator='UPDATE t SET x = ?'"])
    request_watch.begin({"method": "PUT", "path": "/x", "state": {"request_id": "req-stuck"}, "route": type("R", (), {"path": "/org/students/{student_id}"})()}, 1.5, loop_thread)
    clock.now += 19.0
    assert dog.scan() is False and caplog.records == []                 # not yet 20 s
    clock.now += 6.0                                                      # 25 s in work
    assert dog.scan() is True
    errors = [r for r in caplog.records if r.name == WATCH and r.levelno == logging.ERROR]
    texts = [r.getMessage() for r in errors]
    assert "request_id=req-stuck" in texts[0] and "PUT /org/students/{student_id}" in texts[0] and "in_work=25.0s" in texts[0] and "waited_for_place=1.5s" in texts[0]
    joined = "\n".join(texts)
    assert "stacks of all threads" in joined and "run_forever" in joined       # the stack of another thread (the loop's); the thread of the watchdog itself is not shown
    assert "parked-task" in joined or "parked" in joined                                             # the task of the loop, asked from the loop
    assert "pg_stat_activity" in joined and "blocked_by=[2]" in joined and snapshots == [1]
    caplog.clear()
    clock.now += 30.0
    assert dog.scan() is False and caplog.records == []                 # not more than once a minute
    clock.now += 30.0
    assert dog.scan() is True and snapshots == [1, 1]                   # a minute has passed and the request is still there


def test_a_blocked_event_loop_is_an_error_of_its_own(clock, caplog, monkeypatch):
    monkeypatch.setattr(request_watch, "LOOP_WAIT_SECONDS", 0.2)
    caplog.set_level(logging.INFO)
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def run():
        asyncio.set_event_loop(loop)
        loop.call_soon(lambda: (ready.set(), time.sleep(1.2)))           # the loop stands inside a call and answers nothing
        loop.run_forever()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    assert ready.wait(5)
    request_watch.begin({"method": "GET", "path": "/x", "state": {"request_id": "req-blocked"}}, 0.0, loop)
    clock.now += 30.0
    assert request_watch.Watchdog(snapshot=lambda: ["pg: -"]).scan() is True
    assert any("event loop is blocked" in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)
    loop.call_soon_threadsafe(loop.stop)
    t.join(5)


def test_a_snapshot_that_cannot_be_taken_is_a_line_with_the_class_of_the_error_only(monkeypatch):
    from src.core import config

    monkeypatch.setattr(config.get_settings(), "database_url", "postgresql+psycopg2://someone:hunter2@127.0.0.1:1/nowhere")
    lines = request_watch.pg_snapshot()
    assert len(lines) == 1 and lines[0].startswith("pg_stat_activity: not taken (") and "hunter2" not in lines[0] and "127.0.0.1" not in lines[0]


def test_the_operator_in_the_snapshot_has_no_literals_and_no_numbers_and_is_cut_to_60():
    sql = "UPDATE students SET phone = '+998 90 123 45 67', note = 'it''s private' WHERE id = 12345 AND email = 'a@b.uz'"
    masked = request_watch.mask_operator(sql)
    assert "998" not in masked and "private" not in masked and "a@b.uz" not in masked and "12345" not in masked
    assert masked.startswith("UPDATE students SET phone = '?', note = '?' WHERE id = ?")
    assert len(request_watch.mask_operator("SELECT " + "x, " * 100)) == 60
    assert "secret" not in request_watch.mask_operator("SELECT 1 FROM t WHERE name = 'secret person that is cut here and not closed")


# ---- the watchdog costs nothing --------------------------------------------------------------------------


def test_the_registry_costs_fractions_of_a_millisecond_and_a_slow_watchdog_does_not_hold_it(monkeypatch):
    scope = {"method": "GET", "path": "/x", "state": {"request_id": "r"}}
    request_watch._ACTIVE.clear()
    started = time.perf_counter()
    for _ in range(20000):
        request_watch.end(request_watch.begin(scope, 0.0))
    per_request_ms = (time.perf_counter() - started) * 1000 / 20000
    assert per_request_ms < 0.1, per_request_ms

    # a round of the watchdog that stands 1.5 s inside the snapshot: requests go on at the same speed (nothing is locked)
    slow = threading.Event()
    dog = request_watch.Watchdog(snapshot=lambda: (slow.set(), time.sleep(1.5), ["pg"])[2])
    monkeypatch.setattr(request_watch, "collect_tasks", lambda loop: [])
    old = request_watch.begin(scope, 0.0)
    old.started -= 100.0
    t = threading.Thread(target=dog.scan, daemon=True)
    t.start()
    assert slow.wait(5)
    started = time.perf_counter()
    for _ in range(5000):
        request_watch.end(request_watch.begin(scope, 0.0))
    assert (time.perf_counter() - started) * 1000 / 5000 < 0.1
    t.join(5)
    request_watch.end(old)
    assert request_watch.in_work() == 0


def test_a_new_stuck_request_is_written_at_once_inside_the_minute_only_the_heavy_evidence_waits(clock, caplog):
    """A-4: the throttle of a minute belongs to the stacks / tasks / snapshot; the line about a NEW stuck request is never held back."""
    caplog.set_level(logging.INFO)
    snapshots = []
    dog = request_watch.Watchdog(snapshot=lambda: snapshots.append(1) or ["pg: -"])
    request_watch.begin({"method": "PUT", "path": "/x", "state": {"request_id": "req-first"}}, 0.0, None)
    clock.now += 25.0
    assert dog.scan() is True and snapshots == [1]
    caplog.clear()
    request_watch.begin({"method": "POST", "path": "/y", "state": {"request_id": "req-second"}}, 0.0, None)    # a second one starts and gets stuck inside the same minute
    clock.now += 21.0                                                                                             # the first: 46 s, the second: 21 s - a quarter of a minute since the evidence
    assert dog.scan() is False                                                                                    # no new evidence (stacks, snapshot) ...
    lines = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(lines) == 1 and "request_id=req-second" in lines[0] and "request in work too long" in lines[0]    # ... but the new request has its line, the old one is not repeated
    assert snapshots == [1] and not any("stacks of all threads" in r.getMessage() for r in caplog.records)
    caplog.clear()
    clock.now += 5.0
    assert dog.scan() is False and caplog.records == []                                                           # nothing new: silence
    clock.now += 40.0
    assert dog.scan() is True and snapshots == [1, 1]                                                            # the minute is over: the evidence again, with the lines of both
    assert {"req-first", "req-second"} <= {t.split("request_id=")[1].split()[0] for t in (r.getMessage() for r in caplog.records) if "request in work too long" in t}


def test_a_new_stuck_request_with_the_reused_id_of_an_ended_one_is_not_held_back_for_the_minute(clock, caplog):
    """A-4: CPython reuses the id of a freed object; the key of the reported set is (id, start time), so a NEW request on an address of an ended one still has its line at once."""
    caplog.set_level(logging.INFO)
    dog = request_watch.Watchdog(snapshot=lambda: ["pg: -"])
    first = request_watch.begin({"method": "PUT", "path": "/x", "state": {"request_id": "req-old"}}, 0.0, None)
    clock.now += 25.0
    assert dog.scan() is True                                                      # the first one is written (with the evidence)
    key = id(first)
    request_watch._ACTIVE.clear()                                                  # it ended ...
    second = request_watch.begin({"method": "POST", "path": "/y", "state": {"request_id": "req-new"}}, 0.0, None)
    request_watch._ACTIVE.clear()
    request_watch._ACTIVE[key] = second                                            # ... and the new one got the very same id
    clock.now += 21.0
    caplog.clear()
    assert dog.scan() is False                                                     # inside the minute: no heavy evidence
    lines = [r.getMessage() for r in caplog.records if "request in work too long" in r.getMessage()]
    assert len(lines) == 1 and "request_id=req-new" in lines[0]                  # but the line of the new request is there


# ---- MONEY-ISSUED Д-3 (VI-4): the entry of an answered request stays while a background task holds the place ----------------------------------------------------------------------------


@pytest.mark.parametrize("limit", [2, 0], ids=["fuse on", "fuse off"])
def test_vi4_the_answered_request_stays_in_the_registry_marked_while_its_background_task_works(clock, limit):
    """After the answer the entry is not gone: the background task sees it in the registry, marked «ответ отдан» (``answered``), counted in «in work» and «in background»; after the task it is gone."""
    from fastapi import BackgroundTasks

    seen = []
    app = FastAPI()

    @app.post("/org/payments/{payment_id}/notify")
    async def notify(payment_id: str, tasks: BackgroundTasks):
        def later():
            seen.append((request_watch.in_work(), request_watch.in_background(), [e.answered is not None for e in request_watch._ACTIVE.values()]))
        tasks.add_task(later)
        return {"ok": True}

    app.add_middleware(overload.ConcurrencyFuse, settings=lambda: (limit, 3.0))
    app.add_middleware(RequestIDMiddleware)
    assert TestClient(app).post("/org/payments/p1/notify").status_code == 200
    assert seen == [(1, 1, [True])] and request_watch.in_work() == 0 and request_watch.in_background() == 0


def test_vi4_a_hung_background_task_is_an_error_of_its_own_counted_from_the_answer(clock, caplog):
    """The request answered in 0.1 s (a quick one: no line), the task after it hangs: 19 s after the answer - silence, 21 s - an ERROR with the words «фоновая задача», the time of the answer and of the background, the count
    of the places (1 in work, 1 in background); not the line «request in work too long»."""
    caplog.set_level(logging.INFO)
    dog = request_watch.Watchdog(snapshot=lambda: ["pid=1"])
    entry = request_watch.begin({"method": "POST", "path": "/org/payments/9/notify", "state": {"request_id": "req-hung-bg"}}, 0.0)
    clock.now += 0.1
    request_watch.answer_sent(entry)
    assert [r for r in caplog.records if r.name == WATCH] == []          # a quick answer: no slow line
    clock.now += 19.0
    assert dog.scan() is False
    clock.now += 2.0                                                      # 21.0 s after the answer, 21.1 s after the start
    assert dog.scan() is True
    first = [r.getMessage() for r in caplog.records if r.name == WATCH and r.levelno == logging.ERROR][0]
    assert "фоновая задача" in first and "request_id=req-hung-bg" in first and "answered_after=0.1s" in first and "in_background=21.0s" in first and "in work now 1 (in background 1)" in first, first
    assert "request in work too long" not in first
    request_watch.end(entry)
    assert request_watch.in_work() == 0


def test_vi4_a_slow_answer_is_one_line_at_the_answer_and_the_task_after_it_adds_nothing(clock, caplog):
    """The time to the answer 6 s: one WARNING at the answer with in_work=6.0s; the background 30 s after it does not make a second line and not a longer time."""
    caplog.set_level(logging.INFO)
    entry = request_watch.begin({"method": "POST", "path": "/x", "state": {"request_id": "req-ans6"}}, 0.0)
    clock.now += 6.0
    request_watch.answer_sent(entry)
    clock.now += 30.0
    request_watch.answer_sent(entry)
    request_watch.end(entry)
    lines = [r.getMessage() for r in caplog.records if r.name == WATCH and r.levelno == logging.WARNING]
    assert len(lines) == 1 and "in_work=6.0s" in lines[0], lines


def test_vi4_an_error_before_the_answer_is_still_one_line_at_the_end(clock, caplog):
    caplog.set_level(logging.INFO)
    entry = request_watch.begin({"method": "POST", "path": "/x", "state": {"request_id": "req-noans"}}, 0.0)
    clock.now += 7.0
    request_watch.end(entry)
    assert len([r for r in caplog.records if r.name == WATCH and r.levelno == logging.WARNING]) == 1


def test_vi4_the_time_of_a_background_task_counts_from_the_answer_not_from_the_start(clock, caplog):
    """A request that worked 30 s and answered: a task that began a moment ago is not stuck - the 30 s before the answer are not the task's (the watchdog is silent at once after the answer, writes at 21 s after it)."""
    caplog.set_level(logging.INFO)
    dog = request_watch.Watchdog(snapshot=lambda: ["pid=1"])
    entry = request_watch.begin({"method": "POST", "path": "/x", "state": {"request_id": "req-late-answer"}}, 0.0)
    clock.now += 30.0
    request_watch.answer_sent(entry)
    caplog.clear()
    assert dog.scan() is False and [r for r in caplog.records if r.levelno == logging.ERROR] == []
    clock.now += 21.0
    assert dog.scan() is True
    request_watch.end(entry)


# ---------------------------------------------------------------------------------------------------------------- REL-7 п.4: the write of an import is «too long» only past 110 s
IMPORT_COMMIT = {"path": "/api/v1/auth/org/import/commit", "route": type("R", (), {"path": "/api/v1/auth/org/import/commit"})()}


def _errors(caplog):
    return [r.getMessage() for r in caplog.records if r.name == WATCH and r.levelno == logging.ERROR and "request in work too long" in r.getMessage()]


def test_the_write_of_an_import_is_not_a_long_request_at_100_seconds_and_is_one_past_110(clock, caplog):
    caplog.set_level(logging.INFO)
    dog = request_watch.Watchdog(snapshot=lambda: ["pg: -"])
    request_watch.begin({"method": "POST", "state": {"request_id": "req-import"}, **IMPORT_COMMIT}, 0.0, None)
    for seconds in (25.0, 75.0):      # 25 s, then 100 s in work: the ordinary 20 s are NOT the bound of this route
        clock.now += seconds
        assert dog.scan() is False and _errors(caplog) == []
    clock.now += 12.0      # 112 s
    assert dog.scan() is True
    (line,) = _errors(caplog)
    assert "POST /api/v1/auth/org/import/commit" in line and "request_id=req-import" in line and "in_work=112.0s" in line


@pytest.mark.parametrize("method,path", [("POST", "/api/v1/auth/org/import/preview"), ("GET", "/api/v1/auth/org/import/commit"), ("POST", "/api/v1/auth/org/students")])
def test_every_other_route_keeps_the_twenty_seconds(clock, caplog, method, path):
    caplog.set_level(logging.INFO)
    request_watch.begin({"method": method, "state": {"request_id": "req-other"}, "path": path, "route": type("R", (), {"path": path})()}, 0.0, None)
    clock.now += 25.0
    assert request_watch.Watchdog(snapshot=lambda: ["pg: -"]).scan() is True and len(_errors(caplog)) == 1
