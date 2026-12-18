"""ALGO-79 C1a: the joining of the readers of «Оплаты» (``payments_index.CentreCoalescer``) - no database, no Redis.

A «calculation» here is a function that reads a number (the version of the centre) at its start, as a snapshot does.  Every race is made at the named POINTS of the leader (``before_token``: the window of
joining is open; ``after_snapshot``; ``before_publish``) and at ``joined`` (a reader has joined): no sleep stands in for an order of events (LESSONS 144).  Every thread is a daemon, every wait has a limit."""
from __future__ import annotations

import threading
from dataclasses import dataclass

import pytest
from sqlalchemy.exc import OperationalError

from src.auth import payments_index as pi

pytestmark = pytest.mark.time_limit(60)
WAIT = 10.0


@dataclass
class Fake:
    """Stands for ``CentreResult`` (the coalescer never looks inside)."""
    version: int


class World:
    def __init__(self):
        self.version = 1                  # the «database»: a write bumps it
        self.calculations = 0
        self.lock = threading.Lock()

    def compute(self, at):
        with self.lock:
            self.calculations += 1
        snapshot = self.version          # the snapshot is taken here
        at("after_snapshot")
        return Fake(snapshot)


def reader(co, world, org="org", results=None, compute=None):
    """A reader in a thread of its own; ``results[i]`` = ``("ok", value)`` or ``("err", exception)``."""
    results = results if results is not None else []
    slot = len(results)
    results.append(None)

    def run():
        try:
            results[slot] = ("ok", co.get(org, compute or world.compute))
        except BaseException as exc:      # noqa: BLE001
            results[slot] = ("err", exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, results, slot


def finish(*threads):
    for thread in threads:
        thread.join(WAIT)
        assert not thread.is_alive(), "a reader never came back"


class Gate:
    """A point of the leader that holds it until ``open`` (and says when it has arrived)."""

    def __init__(self):
        self.reached, self.go = threading.Event(), threading.Event()

    def __call__(self):
        self.reached.set()
        assert self.go.wait(WAIT), "the gate was never opened"


def counted_joins(co, need):
    """``joined`` fires ``need`` times -> the Event is set."""
    box = {"n": 0}
    lock, done = threading.Lock(), threading.Event()

    def point():
        with lock:
            box["n"] += 1
            if box["n"] >= need:
                done.set()

    co.points["joined"] = point
    return done


def test_twenty_readers_who_came_before_the_start_share_one_calculation():
    world, co = World(), pi.CentreCoalescer()
    gate = Gate()
    co.points["before_token"] = gate
    joined = counted_joins(co, 19)
    first, results, _ = reader(co, world)
    assert gate.reached.wait(WAIT)                                     # the leader stands before its start: the window of joining is open
    others = [reader(co, world, results=results)[0] for _ in range(19)]
    assert joined.wait(WAIT), "the other 19 readers never joined"
    gate.go.set()
    finish(first, *others)
    assert world.calculations == 1 and co.calculations == 1
    assert [r[0] for r in results] == ["ok"] * 20
    assert len({id(r[1]) for r in results}) == 1                      # ONE result object for all (the readers copy what they change)


def test_a_reader_who_comes_after_the_start_gets_the_NEXT_calculation_and_sees_the_write():
    world, co = World(), pi.CentreCoalescer()
    gate = Gate()
    co.points["after_snapshot"] = gate
    a, results, ia = reader(co, world)
    assert gate.reached.wait(WAIT)                                     # the leader has its snapshot (version 1) and stands
    world.version = 2                                                  # a payment is saved; its writer's request is answered
    b, _, ib = reader(co, world, results=results)                      # a reader comes AFTER that write while the first calculation is on
    co.points.pop("after_snapshot")
    gate.go.set()
    finish(a, b)
    assert results[ia][1].version == 1                                 # the first leader keeps what its snapshot saw (he came before the write)
    assert results[ib][1].version == 2, "the reader got a calculation that started before his arrival"
    assert world.calculations == 2                                     # he waited for two calculations at most


def test_a_reader_who_joined_the_next_calculation_sees_a_write_that_landed_before_it_started():
    world, co = World(), pi.CentreCoalescer()
    gate, joined = Gate(), counted_joins(co, 0)
    co.points["after_snapshot"] = gate
    a, results, ia = reader(co, world)
    assert gate.reached.wait(WAIT)
    b, _, ib = reader(co, world, results=results)                      # B comes while A runs: he leads the NEXT calculation and waits for A (nothing is held but the thread)
    world.version = 3                                                  # a write lands after B came, before B's calculation starts
    co.points.pop("after_snapshot")
    gate.go.set()
    finish(a, b)
    assert results[ib][1].version == 3 and world.calculations == 2


def test_a_failed_leader_is_taken_over_once_by_a_waiter():
    world, co = World(), pi.CentreCoalescer()
    gate, joined = Gate(), counted_joins(co, 1)
    co.points["before_token"] = gate
    calls = []

    def compute(at):
        calls.append(1)
        if len(calls) == 1:
            raise OperationalError("select", {}, Exception("the database went away"))
        return world.compute(at)

    a, results, ia = reader(co, world, compute=compute)
    assert gate.reached.wait(WAIT)
    b, _, ib = reader(co, world, results=results, compute=compute)
    assert joined.wait(WAIT)
    co.points.pop("before_token")
    gate.go.set()
    finish(a, b)
    assert results[ia][0] == "err" and isinstance(results[ia][1], OperationalError)      # the leader's own client gets his own error
    assert results[ib][0] == "ok" and results[ib][1].version == 1                          # the waiter led the next one and answered
    assert len(calls) == 2 and not co._slots, "a calculation stayed «busy»"
    assert co._leaders.acquire(blocking=False)                                             # the only place is free again
    co._leaders.release()


def test_two_failures_in_a_row_are_a_503_for_the_waiter():
    world, co = World(), pi.CentreCoalescer()
    gate, joined = Gate(), counted_joins(co, 1)
    co.points["before_token"] = gate

    def compute(at):
        raise OperationalError("select", {}, Exception("down"))

    a, results, ia = reader(co, world, compute=compute)
    assert gate.reached.wait(WAIT)
    b, _, ib = reader(co, world, results=results, compute=compute)
    assert joined.wait(WAIT)
    co.points.pop("before_token")
    gate.go.set()
    finish(a, b)
    assert isinstance(results[ia][1], OperationalError)
    assert results[ib][0] == "err" and isinstance(results[ib][1], pi.PaymentsBusy), results[ib]       # the waiter took over, the second calculation failed too: a 503 with Retry-After
    assert not co._slots


def test_two_waiters_after_two_failed_calculations_both_get_a_503_and_nobody_tries_a_third_time():
    """Two waiters: the first takes over and fails again (503); the second joined that calculation and gets the 503 as well - nobody tries a third time."""
    world, co = World(), pi.CentreCoalescer()
    gate, joined = Gate(), counted_joins(co, 2)
    co.points["before_token"] = gate

    def compute(at):
        raise OperationalError("select", {}, Exception("down"))

    a, results, ia = reader(co, world, compute=compute)
    assert gate.reached.wait(WAIT)
    waiters = [reader(co, world, results=results, compute=compute)[0] for _ in range(2)]
    assert joined.wait(WAIT)
    co.points.pop("before_token")
    gate.go.set()
    finish(a, *waiters)
    kinds = sorted(type(r[1]).__name__ for r in results)
    assert kinds == ["OperationalError", "PaymentsBusy", "PaymentsBusy"], kinds
    assert 2 <= co.calculations <= 3      # a waiter takes over ONCE: either the second joins the first's retry or (it came after that one had failed) leads his own
    assert not co._slots


def test_a_mistake_of_the_data_is_the_same_mistake_for_everybody_and_nobody_retries():
    world, co = World(), pi.CentreCoalescer()
    gate, joined = Gate(), counted_joins(co, 2)
    co.points["before_token"] = gate
    calls = []

    def compute(at):
        calls.append(1)
        raise ValueError("a price that cannot be read")

    a, results, _ = reader(co, world, compute=compute)
    assert gate.reached.wait(WAIT)
    waiters = [reader(co, world, results=results, compute=compute)[0] for _ in range(2)]
    assert joined.wait(WAIT)
    gate.go.set()
    finish(a, *waiters)
    assert [type(r[1]) for r in results] == [ValueError] * 3 and len(calls) == 1 and not co._slots      # one calculation, three equal answers; no second try of the same mistake


def test_a_leader_stopped_by_something_that_is_not_an_exception_frees_everything():
    class Stop(BaseException):
        pass

    world, co = World(), pi.CentreCoalescer()

    def compute(at):
        raise Stop()

    thread, results, i = reader(co, world, compute=compute)
    finish(thread)
    assert isinstance(results[i][1], Stop) and not co._slots
    thread2, results2, j = reader(co, world)                           # the next reader leads a new calculation: nothing stays «busy for ever»
    finish(thread2)
    assert results2[j][0] == "ok"


def test_the_ceiling_of_the_wait_is_a_503_and_the_slow_leader_is_not_interrupted():
    world, co = World(), pi.CentreCoalescer(ceiling=0.3)
    gate = Gate()
    co.points["after_snapshot"] = gate
    a, results, ia = reader(co, world)
    assert gate.reached.wait(WAIT)
    b, _, ib = reader(co, world, results=results)                      # leads the next, waits for the slow one, the ceiling runs out
    finish(b)
    assert results[ib][0] == "err" and isinstance(results[ib][1], pi.PaymentsBusy)
    co.points.pop("after_snapshot")
    gate.go.set()
    finish(a)
    assert results[ia][0] == "ok" and world.calculations == 1 and not co._slots      # nobody started a second calculation of the same centre on a timeout


def test_the_wait_for_a_place_counts_in_the_ceiling_and_leaves_nothing_behind():
    world, co = World(), pi.CentreCoalescer(leaders=1, ceiling=0.3)
    gate = Gate()
    co.points["after_snapshot"] = gate
    a, results, ia = reader(co, world, org="one")
    assert gate.reached.wait(WAIT)
    b, _, ib = reader(co, world, org="two", results=results)           # another centre: the only place is taken
    finish(b)
    assert isinstance(results[ib][1], pi.PaymentsBusy) and "two" not in co._slots
    co.points.pop("after_snapshot")
    gate.go.set()
    finish(a)
    c, results3, ic = reader(co, world, org="two")
    finish(c)
    assert results3[ic][0] == "ok"                                     # the centre is not stuck


def test_at_most_the_given_number_of_centres_are_calculated_at_once():
    world, co = World(), pi.CentreCoalescer(leaders=2)
    inside, peak, lock = [0], [0], threading.Lock()
    hold = threading.Event()

    def compute(at):
        with lock:
            inside[0] += 1
            peak[0] = max(peak[0], inside[0])
        try:
            hold.wait(0.3)
            return Fake(1)
        finally:
            with lock:
                inside[0] -= 1

    threads = [reader(co, world, org=f"org{i}", compute=compute)[0] for i in range(6)]
    finish(*threads)
    assert peak[0] == 2


def test_nothing_is_kept_without_a_token():
    """No token (Redis does not answer): nothing is kept, the joining still works (the kept results: ``test_payments_store_unit``)."""
    world, co = World(), pi.CentreCoalescer(token_reader=lambda org: None)
    for expected in (1, 2):
        thread, results, i = reader(co, world)
        finish(thread)
        assert results[i][1].version == 1 and not co._slots
    assert world.calculations == 2                                     # the second reader worked the centre out again: without a token a result is not kept
