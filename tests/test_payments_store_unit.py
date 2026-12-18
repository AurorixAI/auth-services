"""ALGO-79 stage 2 (C1b): the kept result of the shared calculation of «Оплаты» (``payments_index.CentreCoalescer``) - no database, no Redis.

The world here is a counter of writes (the «generation») and a number (the «version» a calculation reads at its snapshot); the token of a process is ``(generation, general, day, counter of the process)``.
Every race is made at the named POINTS of the leader (no sleep stands for an order of events; LESSONS 144); the age of a kept result is read from a clock the test moves."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import date

import pytest

from src.auth import payments_index as pi
from src.core import ledger_generation as lg

pytestmark = pytest.mark.time_limit(60)
WAIT = 10.0
DAY = date(2026, 12, 13)


@dataclass
class Result:
    version: int
    day: date = DAY
    size: int = 1000


class Redis:
    """The counters Redis holds, shared by the «processes» of a test."""

    def __init__(self):
        self.generation = 1
        self.up = True


class Process:
    """One «process»: its own counter, its own store, and the Redis and the database it shares with the others."""

    def __init__(self, redis, db, clock=None, **options):
        self.local = lg.LocalGenerations()
        self.redis, self.db = redis, db
        self.today = DAY
        self.clock = clock
        self.calculations = 0
        kw = dict(token_reader=self.token, **{"ttl": 15.0, **options})      # (the suite sets the setting to 0: a test that wants the store gives its time)
        if clock is not None:
            kw["clock"] = clock
        self.co = pi.CentreCoalescer(**kw)

    def token(self, org):
        if not self.redis.up:
            return None
        return (str(self.redis.generation), "0", self.today.isoformat(), self.local.read(org))

    def compute(self, at):
        self.calculations += 1
        version = self.db["version"]
        at("after_snapshot")
        return Result(version, day=self.today)

    def write(self, *, redis=True, local=True):
        """A write of THIS process: the version, then the counters (the hook raises the local one first, then Redis; a lost raise is a flag off)."""
        self.db["version"] += 1
        if local:
            self.local.raise_(["org"])
        if redis:
            self.redis.generation += 1

    def get(self, **kw):
        return self.co.get("org", self.compute, **kw)


@pytest.fixture
def one():
    return Process(Redis(), {"version": 1})


def test_one_reader_without_writes_makes_one_calculation(one):
    """The summary, the tabs, a second page, the summary again: ONE calculation (they are all slices of one result)."""
    answers = [one.get().version for _ in range(5)]
    assert answers == [1] * 5 and one.calculations == 1 and one.co.served_from_store == 4


def test_a_write_makes_the_next_request_calculate_again_and_see_it(one):
    assert one.get().version == 1
    one.write()
    assert one.get().version == 2 and one.calculations == 2
    assert one.get().version == 2 and one.calculations == 2


def test_a_write_of_another_process_is_seen_through_the_counter_of_redis(one):
    other = Process(one.redis, one.db)
    assert one.get().version == 1 and other.get().version == 1
    other.write()                                               # the other process saved a payment and raised Redis (not this process's own counter)
    assert one.get().version == 2 and other.get().version == 2
    assert (one.calculations, other.calculations) == (2, 2)


def test_a_write_whose_raise_in_redis_failed_is_seen_at_once_by_its_own_process_through_the_local_counter(one):
    other = Process(one.redis, one.db)
    one.get(), other.get()
    one.write(redis=False)                                      # the raise in Redis was lost; the counter of the process went up first
    assert one.get().version == 2
    assert other.get().version == 1, "the other process cannot know (the known, accepted lag of the time of the store)"


def test_fresh_never_takes_a_kept_result_and_still_joins(one):
    one.get()
    one.write(redis=False, local=False)                         # a write that no counter of this process knows (as if another process had saved it and its raise was lost)
    assert one.get().version == 1, "the kept result is good while the token is the same"
    assert one.get(fresh=True).version == 2 and one.calculations == 2, "the reader who has just written must see his write"
    assert one.get().version == 2 and one.calculations == 2     # his calculation is kept for the others


@pytest.mark.parametrize("order", ["before_token", "after_token", "after_snapshot"])
def test_fresh_reader_gets_a_calculation_that_started_after_his_arrival(order, one):
    """Whatever the leader of the running calculation is doing, a ``fresh`` reader who came after a write is answered by a calculation that started after he came."""
    gate, reached = threading.Event(), threading.Event()

    def stand():
        reached.set()
        assert gate.wait(WAIT)

    one.co.points[order] = stand
    out = {}
    first = threading.Thread(target=lambda: out.setdefault("first", one.get(fresh=True)), daemon=True)
    first.start()
    assert reached.wait(WAIT)
    one.co.points.pop(order)
    one.write()                                                 # saved while the first calculation stands
    second = threading.Thread(target=lambda: out.setdefault("second", one.get(fresh=True)), daemon=True)
    second.start()
    gate.set()
    for t in (first, second):
        t.join(WAIT)
        assert not t.is_alive()
    assert out["second"].version == 2, order
    if order == "before_token":
        assert out["first"].version == 2                        # he began after the write: nothing is older than it


def test_a_write_between_the_token_and_the_snapshot_is_not_kept_as_current(one):
    """The token is read BEFORE the snapshot: a result that saw a write the token does not know of is simply recomputed by the next reader (never the other way round)."""
    state = {"done": False}

    def write_now():
        if not state["done"]:
            state["done"] = True
            one.write()

    one.co.points["after_token"] = write_now
    assert one.get().version == 2                               # the snapshot saw the write (version 2) ...
    one.co.points.clear()
    assert one.get().version == 2 and one.calculations == 2, "... but it is kept under the OLD token: the next reader works it out again"
    assert one.get().version == 2 and one.calculations == 2


def test_a_write_after_the_snapshot_is_seen_by_the_next_reader(one):
    one.co.points["after_snapshot"] = lambda: one.write()      # lands after the snapshot of the calculation
    first = one.get()
    one.co.points.clear()
    assert first.version == 1                                   # the first leader's own answer is of his snapshot
    assert one.get().version == 2 and one.calculations == 2


def test_the_age_of_a_kept_result_counts_from_the_reading_of_its_token():
    clock = {"now": 100.0}
    p = Process(Redis(), {"version": 1}, clock=lambda: clock["now"], ttl=15.0)

    def slow_calculation():
        clock["now"] += 14.0                                    # the calculation itself takes 14 s after the token was read
        p.co.points.pop("after_snapshot")

    p.co.points["after_snapshot"] = slow_calculation
    p.get()
    assert p.get().version == 1 and p.calculations == 1         # 14 s from the token: still good
    clock["now"] += 1.5                                         # 15.5 s from the token
    assert p.get().version == 1 and p.calculations == 2, "a result older than the time of the store was served"


def test_a_store_off_by_the_setting_keeps_nothing():
    p = Process(Redis(), {"version": 1}, ttl=0)
    p.get(), p.get()
    assert p.calculations == 2 and p.co.kept_orgs == []


def test_without_redis_nothing_is_kept_but_the_joining_works():
    redis = Redis()
    redis.up = False
    p = Process(redis, {"version": 1})
    p.get(), p.get()
    assert p.calculations == 2 and p.co.kept_orgs == []
    gate, joined, box = threading.Event(), threading.Event(), {"n": 0}
    reached = threading.Event()

    def stand():
        reached.set()
        assert gate.wait(WAIT)

    def count():
        box["n"] += 1
        if box["n"] >= 9:
            joined.set()

    p.co.points["before_token"], p.co.points["joined"] = stand, count
    threads = [threading.Thread(target=p.get, daemon=True) for _ in range(10)]
    threads[0].start()
    assert reached.wait(WAIT)
    for t in threads[1:]:
        t.start()
    assert joined.wait(WAIT)
    gate.set()
    for t in threads:
        t.join(WAIT)
        assert not t.is_alive()
    assert p.calculations == 3, "ten readers who came before the start share one calculation"


def test_a_token_that_cannot_be_read_is_the_same_as_no_token(one):
    one.get()

    def boom(org):
        raise RuntimeError("redis client broke")

    one.co._token = boom
    assert one.get().version == 1 and one.calculations == 2     # nothing served from the store, nothing kept
    assert one.co.kept_orgs == ["org"] and one.co.served_from_store == 0


def test_the_midnight_of_tashkent_drops_the_kept_result(one):
    one.get()
    one.today = date(2026, 12, 14)
    assert one.get().version == 1 and one.calculations == 2 and one.co.served_from_store == 0


def test_a_result_of_another_day_than_its_token_is_not_kept(one):
    def midnight():
        one.today = date(2026, 12, 14)                          # the day turns after the token (day 13) was read, the calculation is of day 14

    one.co.points["after_token"] = midnight
    one.get()
    assert one.co.kept_orgs == []


def test_the_store_is_bounded_in_bytes_and_leaves_the_least_recently_used():
    p = Process(Redis(), {"version": 1}, max_bytes=2500)

    def get(org):
        return p.co.get(org, lambda at: Result(1, size=1000))

    get("a"), get("b")
    assert p.co.kept_bytes == 2000
    get("a")                                                    # "a" is used again: "b" is now the least recent
    p.co.get("a", lambda at: Result(2, size=1000), fresh=True)
    get("c")
    assert sorted(p.co.kept_orgs) == ["a", "c"] and p.co.kept_bytes == 2000


def test_a_result_bigger_than_the_limit_is_given_to_the_waiters_and_not_kept():
    p = Process(Redis(), {"version": 1}, max_bytes=500)
    got = p.co.get("org", lambda at: Result(1, size=900))
    assert got.version == 1 and p.co.kept_orgs == [] and p.co.kept_bytes == 0


def test_nine_centres_keep_at_most_eight_results():
    p = Process(Redis(), {"version": 1}, max_bytes=10**9)
    for i in range(9):
        p.co.get(f"c{i}", lambda at: Result(1, size=10))
    assert len(p.co.kept_orgs) == 8 and "c0" not in p.co.kept_orgs and p.co.kept_bytes == 80


def test_an_expired_result_is_removed_when_the_store_is_touched():
    clock = {"now": 0.0}
    p = Process(Redis(), {"version": 1}, clock=lambda: clock["now"], ttl=15.0)
    p.co.get("old", lambda at: Result(1, size=10))
    clock["now"] = 20.0
    p.co.get("new", lambda at: Result(1, size=10))
    assert p.co.kept_orgs == ["new"] and p.co.kept_bytes == 10


def test_clearing_the_local_caches_empties_the_store_and_raises_the_counter(monkeypatch):
    p = Process(Redis(), {"version": 1})
    monkeypatch.setattr(pi, "COALESCER", p.co)
    p.get()
    assert p.co.kept_orgs == ["org"]
    lg.clear_local_caches()                                      # the hook calls it when a raise could not be made: every kept result of the process is forgotten
    assert p.co.kept_orgs == []


def test_the_local_counter_is_raised_by_the_hook_before_redis(monkeypatch):
    order = []
    monkeypatch.setattr(lg, "local_bump", lambda orgs, general=False: order.append("local"))
    monkeypatch.setattr(lg, "bump", lambda orgs, general=False: order.append("redis"))
    from src.core import ledger_hook

    class Fake:
        info = {ledger_hook._KEY: {"orgs": {"o"}, "general": False}}

        def in_nested_transaction(self):
            return False

    ledger_hook.on_after_commit(Fake())
    assert order == ["local", "redis"]


def test_the_local_counter_of_a_centre_and_the_general_one():
    local = lg.LocalGenerations()
    assert local.read("a") == (0, 0)
    local.raise_(["a"])
    assert local.read("a") == (1, 0) and local.read("b") == (0, 0)
    local.raise_([], general=True)
    assert local.read("a") == (1, 1) and local.read("b") == (0, 1)
    local.raise_all()
    assert local.read("b") == (0, 2)


def test_the_wait_is_counted_from_the_arrival_of_the_request_not_from_the_call(one):
    """A request that waited 24 s in the queues has 1 s left (nginx gives up at 30 s, the ceiling is 25 s)."""
    import time

    gate, reached = threading.Event(), threading.Event()

    def stand():
        reached.set()
        assert gate.wait(WAIT)

    one.co.points["after_snapshot"] = stand
    first = threading.Thread(target=one.get, daemon=True)
    first.start()
    assert reached.wait(WAIT)
    arrived = time.monotonic() - (pi.CEILING_SECONDS - 0.2)     # 0.2 s of the ceiling are left
    started = time.monotonic()
    with pytest.raises(pi.PaymentsBusy):
        one.get(arrived_at=arrived)                             # he leads the next calculation and waits for the slow one
    assert time.monotonic() - started < 5.0
    gate.set()
    first.join(WAIT)
    assert not first.is_alive()


def test_every_waiter_gets_a_new_exception_from_the_original(one):
    """One exception object must not travel between threads (each would write its own traceback into it): the waiters get a copy of the same kind, ``from`` the leader's."""
    gate, reached, joined = threading.Event(), threading.Event(), threading.Event()
    box = {"n": 0}

    def stand():
        reached.set()
        assert gate.wait(WAIT)

    def count():
        box["n"] += 1
        if box["n"] >= 3:
            joined.set()

    original = ValueError("a price that cannot be read")

    def compute(at):
        raise original

    one.co.points["before_token"], one.co.points["joined"] = stand, count
    errors = []
    threads = [threading.Thread(target=lambda: errors.append(_catch(lambda: one.co.get("org", compute))), daemon=True) for _ in range(4)]
    threads[0].start()
    assert reached.wait(WAIT)
    for t in threads[1:]:
        t.start()
    assert joined.wait(WAIT)
    gate.set()
    for t in threads:
        t.join(WAIT)
        assert not t.is_alive()
    waiters = [e for e in errors if e is not original]
    assert len(errors) == 4 and len(waiters) == 3
    assert all(type(e) is ValueError and e.__cause__ is original and str(e) == str(original) for e in waiters)
    assert len({id(e) for e in waiters}) == 3


def _catch(fn):
    try:
        fn()
    except BaseException as exc:      # noqa: BLE001
        return exc
    raise AssertionError("no error")


def test_the_estimate_of_a_row_holds_for_a_big_centre():
    """``ROW_OVERHEAD_BYTES`` is not below what an ``IndexRow`` weighs besides its JSON when the centre is big (the ranks are then real ints, not the cached small ones): 5000 rows, ids of 36 characters."""
    import gc
    import tracemalloc
    import uuid

    count, payload = 5000, b"x" * 2000
    gc.collect()
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        rows = tuple(
            pi.IndexRow(
                payload=payload + bytes([i % 7]), membership_id=str(uuid.uuid4()), student_id=str(uuid.uuid4()), teacher_id="t", tracked=True, status="debtor", tabs=5, closed=False,
                debt=150_000 + i, due=300_000 + i, advance=0, age_bucket="to_30", advance_words=(None, None), ranks=tuple(1000 + i + k for k in range(6)),
            )
            for i in range(count)
        )
        held = tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()
    assert len(rows) == count
    per_row = held / count - len(payload) - 1
    assert per_row <= pi.ROW_OVERHEAD_BYTES, per_row
    assert per_row >= pi.ROW_OVERHEAD_BYTES * 0.4, f"the estimate is far above the truth ({per_row:.0f} bytes): the store would hold half of what it may"


def _readers_come_while_a_calculation_runs(one, *, fresh_second=False, write=False):
    """A calculation stands after its snapshot; two readers come AFTER its start: one leads the plan and stands at ``waiting_turn`` (it waits for the running calculation), the other has joined
    (``joined``); only when BOTH are there (events, not time) is a write saved (``write``) and the running calculation let go."""
    gate, reached, leader_waits, joined = threading.Event(), threading.Event(), threading.Event(), threading.Event()

    def stand():
        reached.set()
        assert gate.wait(WAIT)

    one.co.points["after_snapshot"] = stand
    out = {}
    first = threading.Thread(target=lambda: out.setdefault("first", one.get()), daemon=True)
    first.start()
    assert reached.wait(WAIT)
    one.co.points.pop("after_snapshot")
    one.co.points["waiting_turn"], one.co.points["joined"] = leader_waits.set, joined.set
    a = threading.Thread(target=lambda: out.setdefault("a", one.get()), daemon=True)
    b = threading.Thread(target=lambda: out.setdefault("b", one.get(fresh=fresh_second)), daemon=True)
    a.start()
    b.start()
    assert leader_waits.wait(WAIT) and joined.wait(WAIT)
    if write:
        one.write()                                              # certainly after both have come
    gate.set()
    for t in (first, a, b):
        t.join(WAIT)
        assert not t.is_alive()
    return out


def test_readers_who_waited_for_a_running_calculation_take_its_kept_result_when_nothing_was_written(one):
    """No second calculation of the same state: the readers who came after the start wait for it, and (the token is the same) are served what it kept."""
    out = _readers_come_while_a_calculation_runs(one)
    assert one.calculations == 1 and {out["first"].version, out["a"].version, out["b"].version} == {1}


def test_readers_who_waited_calculate_again_when_something_was_written(one):
    out = _readers_come_while_a_calculation_runs(one, write=True)
    assert out["first"].version == 1                              # the running calculation keeps what its snapshot saw
    assert out["a"].version == out["b"].version == 2 and one.calculations == 2


def test_a_fresh_reader_among_those_who_wait_is_never_served_a_kept_result(one):
    out = _readers_come_while_a_calculation_runs(one, fresh_second=True)
    assert one.calculations == 2, "the reader who has just written was served a result that began before he came"
    assert {out["a"].version, out["b"].version} == {1}


# ---- 11.1: the leader of a planned calculation checks the store, THEN closes the plan (two takings of the lock): a write between them
def _race_of_the_plan(one, order):
    """X calculates and stands after its snapshot; L (a reader who came after X started) plans the next calculation and waits for X; X ends and keeps v1; then, AT THE CHECK of L's
    (the point is the store check itself: ``_stored`` is wrapped), a write is saved and a new reader R (no ``fresh``) comes and joins the plan L still holds open."""
    gate, reached, planned, r_joined = threading.Event(), threading.Event(), threading.Event(), threading.Event()
    box = {"l": None, "calls": 0}
    out = {}

    def stand():
        reached.set()
        assert gate.wait(WAIT)

    original_join, original_stored = one.co._join, one.co._stored

    def join(org, arrival, fresh=False):
        got = original_join(org, arrival, fresh)
        if box["l"] is not None:
            planned.set()
        return got

    def intervene():
        one.write()                                              # saved and committed: Redis and the counter of the process are raised
        r = threading.Thread(target=lambda: out.setdefault("r", one.get()), daemon=True)
        out["r_thread"] = r
        r.start()
        assert r_joined.wait(WAIT)                               # R has joined the plan that is still open

    def stored(org):
        if threading.current_thread() is not box["l"]:
            return original_stored(org)
        box["calls"] += 1
        if box["calls"] < 2:                                     # the first look of L is at his arrival; the check of the leader of the plan is the second
            return original_stored(org)
        if order == "write_before_check":
            intervene()
            return original_stored(org)
        kept = original_stored(org)
        intervene()
        return kept

    one.co._join, one.co.points["after_snapshot"], one.co.points["joined"] = join, stand, r_joined.set
    x = threading.Thread(target=lambda: out.setdefault("x", one.get()), daemon=True)
    x.start()
    assert reached.wait(WAIT)
    one.co.points.pop("after_snapshot")
    box["l"] = l = threading.Thread(target=lambda: out.setdefault("l", one.get()), daemon=True)
    one.co._stored = stored
    l.start()
    assert planned.wait(WAIT)                                    # L holds the open plan and waits for X
    gate.set()
    for t in (x, l):
        t.join(WAIT)
        assert not t.is_alive()
    out["r_thread"].join(WAIT)
    assert not out["r_thread"].is_alive()
    return out


@pytest.mark.parametrize("order", ["write_after_check", "write_before_check"])
def test_a_reader_who_comes_after_a_write_never_gets_the_kept_result_from_the_plan_he_joined(order, one):
    out = _race_of_the_plan(one, order)
    assert out["x"].version == 1
    assert out["r"].version == 2, f"R came after the write and was given a result of before it ({order})"
    assert out["l"].version == 2, f"the leader of the plan was given the result of before the write ({order})"
    assert one.calculations == 2, f"X and ONE calculation after the refusal: not a third, not none ({order})"
    assert one.co.served_from_store == 0, f"the refused closing is not counted as served from the store ({order})"
    assert one.get().version == 2


def test_the_estimate_of_a_row_holds_for_rows_of_the_tab_advance_with_cyrillic_words():
    """11.4: the words of the tab «Аванс» (each row its own two Cyrillic strings, ~20 and ~70 characters: 2 bytes a character in memory) are in the weight of a row besides its JSON."""
    import gc
    import tracemalloc
    import uuid

    count, payload = 5000, b"x" * 2000
    gc.collect()
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        rows = tuple(
            pi.IndexRow(
                payload=payload + bytes([i % 7]), membership_id=str(uuid.uuid4()), student_id=str(uuid.uuid4()), teacher_id="t", tracked=True, status="paid", tabs=1, closed=True,
                debt=0, due=0, advance=150_000 + i,
                age_bucket="none",
                advance_words=(f"Аванс {(150_000 + i):,} сум".replace(",", " "), f"ушёл {i % 28 + 1:02d}.11 · оплачено до {i % 28 + 1:02d}.12 · абонемент закрыт, остаток {i} сум не возвращён"),
                ranks=tuple(1000 + i + k for k in range(6)),
            )
            for i in range(count)
        )
        held = tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()
    assert len(rows) == count
    per_row = held / count - len(payload) - 1
    assert per_row <= pi.ROW_OVERHEAD_BYTES, f"{per_row:.0f} bytes besides the JSON: raise ROW_OVERHEAD_BYTES"


def test_a_leader_that_started_later_than_fifteen_seconds_after_the_arrival_is_written_to_the_log(one, caplog):
    import logging
    import time

    caplog.set_level(logging.WARNING, logger=pi.logger.name)
    one.get(arrived_at=time.monotonic() - (pi.LATE_START_SECONDS + 3))      # the queues and the wait took 18 s; it begins all the same (and keeps its result)
    assert any("began" in r.getMessage() and r.levelno == logging.WARNING for r in caplog.records)
    assert one.calculations == 1 and one.co.kept_orgs == ["org"]
    caplog.clear()
    one.write()
    one.get(arrived_at=time.monotonic() - 1.0)
    assert not [r for r in caplog.records if "began" in r.getMessage()], "a calculation that began at once was written to the log"


def test_a_domain_error_with_its_code_stays_the_same_error_at_the_waiters(one):
    """11.4: ``_copy_of`` keeps the kind, the status and the body of a domain error (a 4xx must not become a 500 for those who waited)."""
    from src.auth.payments_service import DuplicatePayment, PaymentNotFound

    for original in (DuplicatePayment("Такая оплата уже внесена", payment_id="p1"), PaymentNotFound("Оплата не найдена")):
        copy_ = pi._copy_of(original)
        assert copy_ is not original and type(copy_) is type(original)
        assert (copy_.status_code, copy_.detail, str(copy_)) == (original.status_code, original.detail, str(original))
        assert 400 <= copy_.status_code < 500
