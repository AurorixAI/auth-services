"""AUTH-GATE ГФ2: a cancelled task is cancelled in the fuse - in the queue, in the work, at the moment the watcher of the queue is stopped.

Python of the tests 3.12, of the image 3.11: ``Task.cancelling()`` exists in both. A cancel that arrived while the fuse cleaned up after its watcher used to be swallowed
(``except BaseException: pass``): the request went on working under a stopped server.
"""
import asyncio
import gc

import pytest

pytestmark = pytest.mark.time_limit(120)  # a hang is a failure with a name (tests/hang_guard.py)

from src.core.overload import ConcurrencyFuse

SCOPE = {"type": "http", "method": "GET", "path": "/api/v1/x", "headers": [], "query_string": b""}


class Inner:
    def __init__(self, delay=0.3):
        self.delay, self.entered, self.finished = delay, 0, 0

    async def __call__(self, scope, receive, send):
        self.entered += 1
        await asyncio.sleep(self.delay)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})
        self.finished += 1


async def quiet_send(message):
    return None


def request_receive():
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    return receive


def waiting_receive(slow_cancel=0.0):
    """The first call (the watcher of the queue) waits for a message that never comes and is slow to die; later calls (the route) get an empty body."""
    state = {"calls": 0}

    async def receive():
        state["calls"] += 1
        if state["calls"] > 1:
            return {"type": "http.request", "body": b"", "more_body": False}
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            if slow_cancel:                                # dies slowly AND ignores a repeated cancel meanwhile (the fuse repeats it, READY-1 A-6)
                until = asyncio.get_running_loop().time() + slow_cancel
                while asyncio.get_running_loop().time() < until:
                    try:
                        await asyncio.sleep(until - asyncio.get_running_loop().time())
                    except asyncio.CancelledError:
                        pass
            raise

    return receive


async def outcome(task):
    try:
        await task
    except asyncio.CancelledError:
        return "cancelled"
    return "finished"


def test_a_cancel_in_the_queue_reaches_the_task_and_takes_no_place():
    inner = Inner(0.4)
    fuse = ConcurrencyFuse(inner, settings=lambda: (1, 5))

    async def go():
        holder = asyncio.create_task(fuse(SCOPE, request_receive(), quiet_send))
        await asyncio.sleep(0.05)
        waiter = asyncio.create_task(fuse(SCOPE, waiting_receive(), quiet_send))
        await asyncio.sleep(0.1)
        waiter.cancel()
        result = await outcome(waiter)
        mid = (fuse._gate.active, len(fuse._gate.waiters))
        await holder
        return result, mid, fuse._gate.active, inner.entered

    result, mid, active, entered = asyncio.run(go())
    assert result == "cancelled"
    assert mid == (1, 0)                                           # the holder only; the cancelled one left the queue
    assert active == 0 and entered == 1


def test_a_cancel_in_the_work_reaches_the_task_and_frees_the_place():
    inner = Inner(5)
    fuse = ConcurrencyFuse(inner, settings=lambda: (1, 5))

    async def go():
        task = asyncio.create_task(fuse(SCOPE, request_receive(), quiet_send))
        await asyncio.sleep(0.1)
        assert fuse._gate.active == 1
        task.cancel()
        return await outcome(task), fuse._gate.active

    assert asyncio.run(go()) == ("cancelled", 0)


def test_a_cancel_while_the_watcher_of_the_queue_is_being_stopped_is_not_swallowed():
    """The place is handed over, the watcher is slow to stop (0.3 s), the cancel comes in that window: the task must end cancelled and the place be free."""
    inner = Inner(0.3)
    fuse = ConcurrencyFuse(inner, settings=lambda: (1, 5))

    async def go():
        holder = asyncio.create_task(fuse(SCOPE, request_receive(), quiet_send))
        await asyncio.sleep(0.05)
        waiter = asyncio.create_task(fuse(SCOPE, waiting_receive(slow_cancel=0.3), quiet_send))
        await asyncio.sleep(0.45)                                  # the holder is done at 0.35: the waiter got the place, its watcher is dying until ~0.65
        waiter.cancel()
        result = await outcome(waiter)
        await holder
        await asyncio.sleep(0.05)
        return result, fuse._gate.active, inner.entered

    result, active, entered = asyncio.run(go())
    assert result == "cancelled"
    assert active == 0                                              # the place handed over to the cancelled one is given back
    assert entered == 1                                             # the cancelled request never entered the route


def test_an_error_of_send_in_the_middle_of_a_streamed_answer_frees_the_place():
    class Streaming:
        async def __call__(self, scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"a", "more_body": True})
            await send({"type": "http.response.body", "body": b"b", "more_body": False})

    sent = []

    async def broken_send(message):
        sent.append(message)
        if len(sent) == 2:
            raise ConnectionResetError("client gone")

    fuse = ConcurrencyFuse(Streaming(), settings=lambda: (1, 5))

    async def go():
        with pytest.raises(ConnectionResetError):
            await fuse(SCOPE, request_receive(), broken_send)
        return fuse._gate.active

    assert asyncio.run(go()) == 0


def test_an_error_of_the_watcher_is_taken_not_left_for_the_garbage_collector():
    """``receive`` of the waiting request fails: the place is still given in turn and no «Task exception was never retrieved» is left."""
    inner = Inner(0.2)
    fuse = ConcurrencyFuse(inner, settings=lambda: (1, 5))
    complaints = []

    async def broken_receive():
        raise ValueError("receive failed")

    async def go():
        asyncio.get_running_loop().set_exception_handler(lambda loop, context: complaints.append(context.get("message")))
        holder = asyncio.create_task(fuse(SCOPE, request_receive(), quiet_send))
        await asyncio.sleep(0.05)
        waiter = asyncio.create_task(fuse(SCOPE, broken_receive, quiet_send))
        await asyncio.gather(holder, waiter, return_exceptions=True)
        gc.collect()
        await asyncio.sleep(0.05)
        return fuse._gate.active

    assert asyncio.run(go()) == 0
    gc.collect()
    assert not [c for c in complaints if c and "never retrieved" in c], complaints


def test_a_watcher_that_fails_after_our_cancel_in_the_stop_is_taken_not_left_for_the_garbage_collector():
    """READY-1 A-6 (mini-check): OUR task is cancelled while the watcher is being stopped, the watcher then dies with an error: its outcome is read, the place is back."""
    inner = Inner(0.3)
    fuse = ConcurrencyFuse(inner, settings=lambda: (1, 5))
    complaints = []
    state = {"calls": 0}

    async def failing_receive():
        state["calls"] += 1
        if state["calls"] > 1:
            return {"type": "http.request", "body": b"", "more_body": False}
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            until = asyncio.get_running_loop().time() + 0.3          # slow to stop, then fails with an error instead of the cancel
            while asyncio.get_running_loop().time() < until:
                try:
                    await asyncio.sleep(until - asyncio.get_running_loop().time())
                except asyncio.CancelledError:
                    pass
            raise ValueError("receive failed while stopping")

    async def go():
        asyncio.get_running_loop().set_exception_handler(lambda loop, context: complaints.append(context.get("message")))
        holder = asyncio.create_task(fuse(SCOPE, request_receive(), quiet_send))
        await asyncio.sleep(0.05)
        waiter = asyncio.create_task(fuse(SCOPE, failing_receive, quiet_send))
        await asyncio.sleep(0.45)                                    # the place is handed over at 0.35, the watcher is dying until ~0.65
        waiter.cancel()
        result = await outcome(waiter)
        await holder
        await asyncio.sleep(0.6)                                     # the watcher ends with its error
        gc.collect()
        await asyncio.sleep(0.05)
        return result, fuse._gate.active, inner.entered

    result, active, entered = asyncio.run(go())
    gc.collect()
    assert (result, active, entered) == ("cancelled", 0, 1)
    assert not [c for c in complaints if c and "never retrieved" in c], complaints


def test_a_message_the_left_watcher_writes_later_is_seen_by_the_route_first():
    """READY-1 A-6 (mini-check): the buffer is empty when the wrapper is made (the watcher was left alive), the message comes later: the route gets it before the client's receive."""
    from src.core.overload import _replaying

    buffered = []
    calls = []

    async def own_receive():
        calls.append(1)
        return {"type": "http.request", "body": b"from-client", "more_body": False}

    async def go():
        wrapper = _replaying(buffered, own_receive, True)
        buffered.append({"type": "http.request", "body": b"late", "more_body": True})
        first = await wrapper()
        second = await wrapper()
        return first, second

    first, second = asyncio.run(go())
    assert first["body"] == b"late" and second["body"] == b"from-client" and len(calls) == 1
    assert _replaying([], own_receive, False) is own_receive          # a request that did not wait keeps its own receive
