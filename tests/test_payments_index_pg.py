"""ALGO-79 C1a (PostgreSQL): the readers of «Оплаты» share ONE calculation of the centre - the races, the snapshot, the rights, the session of the leader, the route.

Every race stops the leader at a named point of ``CentreCoalescer`` (no pause stands for an order of events; LESSONS 144).  The coalescer of the process is replaced by a fresh object in every test (the store of
the joining is an object, not a global).  Redis is never touched here: the shared calculation reads no generation (nothing is stored after the answer; C1b will)."""
from __future__ import annotations

import threading
import tracemalloc
import types

import pytest
from sqlalchemy.orm import Session

from src.auth import payments_index as pi
from src.auth import payments_router as router_module
from src.auth import payments_service as ps_module
from src.auth.payments_service import PaymentService
from src.core import ledger_generation as lg
from src.core.config import get_settings
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_generation_pg import SUMMARY, _centre, day  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, owner

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
WAIT = 20.0


@pytest.fixture
def co(monkeypatch):
    """A fresh store of the joining for the test; the generations are not read (a test that does would fail loudly)."""
    fresh = pi.CentreCoalescer()
    monkeypatch.setattr(pi, "COALESCER", fresh)

    def never(*a, **k):
        raise AssertionError("the shared calculation read a generation of the ledger (it keeps nothing, it needs no token)")

    monkeypatch.setattr(lg, "read_token", never)
    return fresh


@pytest.fixture(autouse=True)
def flag_on(monkeypatch):
    monkeypatch.setenv("PAYMENTS_INDEX", "1")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class Gate:
    def __init__(self):
        self.reached, self.go = threading.Event(), threading.Event()

    def __call__(self):
        self.reached.set()
        assert self.go.wait(WAIT), "the gate was never opened"


def sess(w):
    return Session(bind=w.db.get_bind(), autoflush=False)


def read_in_thread(w, out, key, *, kind="summary", org=None):
    """One reader in a thread of its own, with a session of its own (the way a request has one)."""
    def run():
        try:
            with sess(w) as s:
                svc = PaymentService(s)
                out[key] = ("ok", svc.summary(org or str(w.org.id), use_index=True) if kind == "summary" else svc.status_page(org or str(w.org.id), bucket="debtors", age=None, use_index=True))
        except BaseException as exc:      # noqa: BLE001
            out[key] = ("err", exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def join_all(*threads):
    for t in threads:
        t.join(WAIT)
        assert not t.is_alive(), "a reader never came back"


def pay(w, m, amount):
    r = owner(w).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": amount, "paid_on": "2026-10-21", "method": "cash"})
    assert r.status_code == 201, r.text


def counting(monkeypatch):
    calls = []
    real = PaymentService._centre_result

    def counted(self, org_id):
        calls.append(org_id)
        return real(self, org_id)

    monkeypatch.setattr(PaymentService, "_centre_result", counted)
    return calls


def fresh_debt(w):
    """The old way, as the reference."""
    with sess(w) as s:
        return PaymentService(s).summary(str(w.org.id)).debt_total


def test_twenty_readers_after_a_write_make_one_calculation(world, co, day, monkeypatch):
    m = _centre(world)
    pay(world, m, 100_000)                                              # a write; its answer has gone to the client
    calls = counting(monkeypatch)
    gate, joined = Gate(), threading.Event()
    box = {"n": 0}
    lock = threading.Lock()

    def count_join():
        with lock:
            box["n"] += 1
            if box["n"] >= 19:
                joined.set()

    co.points["before_token"], co.points["joined"] = gate, count_join
    out = {}
    first = read_in_thread(world, out, 0)
    assert gate.reached.wait(WAIT)
    others = [read_in_thread(world, out, i) for i in range(1, 20)]
    assert joined.wait(WAIT)
    gate.go.set()
    join_all(first, *others)
    assert len(calls) == 1 and co.calculations == 1, calls
    assert [v[0] for v in out.values()] == ["ok"] * 20
    expected = fresh_debt(world)
    assert {v[1].debt_total for v in out.values()} == {expected}        # every one of them sees the write
    assert world.db.get_bind().pool.checkedout() <= 1, "a connection of a waiting reader is held"


@pytest.mark.parametrize("order", ["write_then_reader", "reader_then_write"])
def test_a_reader_never_gets_a_calculation_that_started_before_his_arrival(world, co, day, order):
    m = _centre(world)
    before = fresh_debt(world)
    gate = Gate()
    co.points["after_snapshot"] = gate                                  # the leader has its snapshot (before the payment) and stands
    out = {}
    first = read_in_thread(world, out, "first")
    assert gate.reached.wait(WAIT)
    if order == "write_then_reader":
        pay(world, m, 100_000)                                          # saved, answered; THEN a reader comes
        second = read_in_thread(world, out, "second")
    else:
        second = read_in_thread(world, out, "second")                  # the reader comes (he leads the next calculation and waits for the running one) ...
        pay(world, m, 100_000)                                          # ... a write lands before the next one starts
    co.points.pop("after_snapshot")
    gate.go.set()
    join_all(first, second)
    assert out["first"][1].debt_total == before                          # the first leader's snapshot is older than the payment: that is the answer of his time
    assert out["second"][1].debt_total == before - 100_000, "the reader got a calculation that began before his arrival / before the write"
    assert co.calculations == 2


def test_the_leader_reads_one_snapshot_a_payment_saved_in_the_middle_is_in_none_of_the_parts(world, co, day):
    m = _centre(world)
    before = fresh_debt(world)

    def a_payment_lands():
        pay(world, m, 100_000)                                          # committed by another connection while the leader stands in the middle of its snapshot

    co.points["after_snapshot"] = a_payment_lands
    with sess(world) as s:
        result = PaymentService(s)._indexed(str(world.org.id))
    co.points.pop("after_snapshot")
    assert result.summary.debt_total == sum(r.debt for r in result.rows) == before, "the summary and the rows are not of one moment"
    assert fresh_debt(world) == before - 100_000                        # the payment is saved; the next calculation sees it


def test_no_money_right_is_a_403_before_any_calculation(world, co, monkeypatch):
    _centre(world)
    calls = counting(monkeypatch)
    for path in (SUMMARY, f"{API}/org/payments/status"):
        r = make_client(world, user=world.admin).get(path)
        assert r.status_code == 403, r.text
        r = make_client(world, user=world.teacher).get(path)
        assert r.status_code == 403
    assert calls == [] and co.calculations == 0


def test_the_leader_session_is_on_the_engine_of_the_request_and_closed_in_any_outcome(world, co, day, monkeypatch):
    _centre(world)
    made = []
    real = ps_module.Session

    class Spy(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

    monkeypatch.setattr(ps_module, "Session", Spy)
    engine = world.db.get_bind()
    with sess(world) as s:
        PaymentService(s)._indexed(str(world.org.id))
    assert len(made) == 1 and made[0].get_bind() is engine and not made[0].in_transaction()

    def boom():
        raise RuntimeError("the snapshot is open and the leader fails")

    co.points["after_snapshot"] = boom
    with sess(world) as s:
        with pytest.raises(RuntimeError):
            PaymentService(s)._indexed(str(world.org.id))
    assert len(made) == 2 and not made[1].in_transaction() and not co._slots
    co.points.pop("after_snapshot")
    with sess(world) as s:                                              # nothing stayed «busy»: the next reader leads a new calculation
        assert PaymentService(s)._indexed(str(world.org.id)).summary.debt_total == fresh_debt(world)


def test_the_snapshot_is_repeatable_read_and_read_only(world, co, day, monkeypatch):
    from sqlalchemy import text

    _centre(world)
    made, said = [], {}
    real = ps_module.Session

    class Spy(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

    def look():                                                         # in the leader's thread, after its first command: what its own connection says
        said["level"] = made[-1].execute(text("show transaction_isolation")).scalar()
        said["read_only"] = made[-1].execute(text("show transaction_read_only")).scalar()

    monkeypatch.setattr(ps_module, "Session", Spy)
    co.points["after_snapshot"] = look
    with sess(world) as s:
        PaymentService(s)._indexed(str(world.org.id))
    assert said == {"level": "repeatable read", "read_only": "on"}


def test_the_route_rolls_back_a_clean_session_but_never_an_unsaved_one(world):
    from src.models.auth import Student

    clean = world.db
    clean.query(Student).first()                                        # a transaction is open (the check of the rights read something)
    assert clean.in_transaction() and router_module._shared_calculation(clean) is True and not clean.in_transaction()
    pending = Student(org_id=world.org.id, first_name="Не", last_name="Сохранён", class_level=9, status="new")
    clean.add(pending)
    assert router_module._shared_calculation(clean) is True and pending in clean.new, "the rollback of the route lost an unsaved change"
    clean.expunge(pending)


def test_flag_off_the_route_does_not_share_anything(world, co, monkeypatch, day):
    _centre(world)
    monkeypatch.setenv("PAYMENTS_INDEX", "0")
    get_settings.cache_clear()
    assert router_module._shared_calculation(world.db) is False
    calls = counting(monkeypatch)
    assert owner(world).get(SUMMARY).status_code == 200 and owner(world).get(f"{API}/org/payments/status").status_code == 200
    assert calls == [] and co.calculations == 0


def test_a_calculation_that_does_not_come_in_time_is_a_503_with_retry_after_one(world, co, monkeypatch):
    _centre(world)

    def busy(self, *a, **k):
        raise pi.PaymentsBusy("no answer in time")

    monkeypatch.setattr(pi.CentreCoalescer, "get", busy)
    for path in (SUMMARY, f"{API}/org/payments/status"):
        r = owner(world).get(path)
        assert r.status_code == 503 and r.headers["retry-after"] == "1", r.text
        assert r.json() == {"detail": "Сервис занят, повторите через несколько секунд", "code": "server_busy"}


def test_the_day_of_the_answer_is_the_day_the_calculation_began(world, co, day, monkeypatch):
    from datetime import date

    from src.auth import payment_status as ps

    _centre(world)
    assert owner(world).get(SUMMARY).json()["as_of"] == "2026-10-21"
    monkeypatch.setattr(ps, "business_today", lambda tz=None: date(2026, 10, 22))        # Tashkent midnight passed: nothing from the old day is kept
    assert owner(world).get(SUMMARY).json()["as_of"] == "2026-10-22"


def test_the_result_holds_plain_values_only(world, co, day):
    """No ORM object, session or loader in what the leader publishes (the memory of a result is its rows, nothing hangs on them)."""
    import gc

    from sqlalchemy.orm import Session as OrmSession
    from sqlalchemy.orm.state import InstanceState

    from src.auth import ledger_service as ls

    _centre(world)
    with sess(world) as s:
        result = PaymentService(s)._indexed(str(world.org.id))
    seen, stack, bad = set(), [result], []
    while stack:
        obj = stack.pop()
        if id(obj) in seen:
            continue
        seen.add(id(obj))
        if isinstance(obj, (OrmSession, ls.LedgerLoader, InstanceState)) or str(getattr(type(obj), "__module__", "")).startswith("src.models"):
            bad.append(type(obj).__name__)
            continue
        stack.extend(r for r in gc.get_referents(obj) if not isinstance(r, (type, types.ModuleType, types.FunctionType, types.BuiltinFunctionType, types.MethodType)))      # the data, not the code of its class
    assert not bad, bad


def test_twenty_readers_peak_at_about_one_calculation_of_memory(world, co, day):
    """With the old way 20 readers hold 20 calculations; here the peak of 20 readers is ~one (``tracemalloc``; the bound is loose: threads and sessions of the readers cost something too)."""
    _centre(world)
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        with sess(world) as s:
            PaymentService(s)._indexed(str(world.org.id))
        _, one = tracemalloc.get_traced_memory()
        tracemalloc.reset_peak()
        gate, joined, box, lock = Gate(), threading.Event(), {"n": 0}, threading.Lock()

        def count_join():
            with lock:
                box["n"] += 1
                if box["n"] >= 19:
                    joined.set()

        co.points["before_token"], co.points["joined"] = gate, count_join
        out = {}
        first = read_in_thread(world, out, 0)
        assert gate.reached.wait(WAIT)
        others = [read_in_thread(world, out, i) for i in range(1, 20)]
        assert joined.wait(WAIT)
        gate.go.set()
        join_all(first, *others)
        _, twenty = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert [v[0] for v in out.values()] == ["ok"] * 20
    assert twenty <= one * 1.5, (one, twenty)
