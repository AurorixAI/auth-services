"""ALGO-79 stage 2 (PostgreSQL): the compact result of the shared calculation on the rich centre (~75 participations: packages and a calendar month, pauses, leavers, transfers, openings, forgiveness).

* the rows are made into their pydantic form a CHUNK at a time (``PaymentService.INDEX_CHUNK``) and kept as JSON bytes; the answer from a result calculated in chunks of 3 equals the old way field by field;
* the size a result says it has (``CentreResult.size``, what the store counts its limit in) is never below what it weighs (``tracemalloc``), and the compact form weighs less than the pydantic rows it replaces;
* 20 readers who share one calculation peak at about one calculation of memory."""
from __future__ import annotations

import gc
import os
import threading
import tracemalloc

import pytest
from sqlalchemy.orm import Session

from src.auth import payments_index as pi
from src.auth.payments_service import PaymentService
from src.core.config import get_settings
from tests.ledger_redis_helpers import shared_redis  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import fixed_today  # noqa: F401  (fixture)
from tests.test_payments_index_equal_pg import TABS, both, get, rich_world

pytestmark = [needs_pg, pytest.mark.time_limit(900)]
WAIT = 30.0


@pytest.fixture
def centre(world, fixed_today, monkeypatch):
    monkeypatch.setenv("PAYMENTS_INDEX", "1")
    get_settings.cache_clear()
    yield rich_world(world, fixed_today, "lessons")
    get_settings.cache_clear()


def test_a_result_made_in_chunks_equals_the_old_way(centre, world, monkeypatch):
    g1, g2, g3, people = centre
    monkeypatch.setattr(PaymentService, "INDEX_CHUNK", 3)           # the 75 rows are worked into pydantic in groups of at least 3 (whole groups: 10 chunks or so)
    chunks = []
    real = PaymentService._rows

    def counted(self, entries, tab=None):
        chunks.append(len(entries))
        return real(self, entries, tab)

    monkeypatch.setattr(PaymentService, "_rows", counted)
    teacher = str(world.teacher.id)
    n = 0
    for tab in TABS:
        for flt in ({}, {"group_id": str(g1.id)}, {"teacher_id": teacher}):
            for sort in (None, "debt"):
                old, new = both(world, monkeypatch, "/org/payments/status", bucket=tab, limit=500, sort=sort, **flt)
                old.pop("tab_counts"), new.pop("tab_counts")
                assert new == old, (tab, flt, sort)
                n += bool(old["total"])
    summary = both(world, monkeypatch, "/org/payments/summary")
    assert summary[0] == summary[1] and n > 15
    assert len(chunks) > 3 and max(chunks) >= 3, chunks                # the centre really was made in several pieces (the groups are 14-17 rows: whole groups per chunk)


def _retained(build):
    """The memory still held after ``build()`` returned its result (the loader and everything else it used are gone)."""
    gc.collect()
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        result = build()
        gc.collect()
        return result, tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()


def test_the_size_of_a_result_is_not_below_what_it_weighs_and_the_compact_form_is_smaller(centre, world):
    org = str(world.org.id)
    with Session(bind=world.db.get_bind(), autoflush=False) as s:
        svc = PaymentService(s)
        loader = svc._loader(org)
        entries = loader.run(loader.select(scope="all"))
        count = len(entries)
        pydantic_rows, as_objects = _retained(lambda: svc._rows(entries))        # what the first stage kept: the pydantic rows
        del pydantic_rows
        PaymentService(s)._centre_result(org)        # the modules the calculation imports on its first use are not the weight of the result (GitHub 20.12: 100 KB of ``lessons_start`` and its neighbours when no earlier test had imported them)
        result, compact = _retained(lambda: PaymentService(s)._centre_result(org))
    assert len(result.rows) == count >= 60
    per_row, per_object = compact / count, as_objects / count
    line = (f"BYTES PER ROW ({count} rows): compact {per_row:.0f}  pydantic rows (stage 1) {per_object:.0f}  estimate {result.size / count:.0f}  json {sum(len(r.payload) for r in result.rows) / count:.0f}  "
            f"the whole result {compact} bytes, estimate {result.size}")
    assert not os.environ.get("BYTES_SHOW"), line                       # (a measuring run: BYTES_SHOW=1 shows the numbers in the report of the failure)
    assert result.size >= compact, (result.size, compact)             # the store counts its limit in this number: it must not be below the truth
    assert compact < as_objects * 0.75, (compact, as_objects)


def test_twenty_readers_peak_at_about_one_calculation_of_memory_on_the_rich_centre(centre, world, monkeypatch):
    co = pi.CentreCoalescer(token_reader=lambda org: None)
    monkeypatch.setattr(pi, "COALESCER", co)
    org = str(world.org.id)

    def read(out, i):
        try:
            with Session(bind=world.db.get_bind(), autoflush=False) as s:
                out[i] = PaymentService(s).summary(org, use_index=True).debt_total
        except BaseException as exc:      # noqa: BLE001
            out[i] = exc

    gc.collect()
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        base = tracemalloc.get_traced_memory()[0]
        out = {}
        read(out, "one")
        one = tracemalloc.get_traced_memory()[1] - base
        gc.collect()
        tracemalloc.reset_peak()
        base = tracemalloc.get_traced_memory()[0]
        gate, joined, box, lock = threading.Event(), threading.Event(), {"n": 0}, threading.Lock()
        reached = threading.Event()

        def stand():
            reached.set()
            assert gate.wait(WAIT)

        def count_join():
            with lock:
                box["n"] += 1
                if box["n"] >= 19:
                    joined.set()

        co.points["before_token"], co.points["joined"] = stand, count_join
        threads = [threading.Thread(target=read, args=(out, i), daemon=True) for i in range(20)]
        threads[0].start()
        assert reached.wait(WAIT)
        for t in threads[1:]:
            t.start()
        assert joined.wait(WAIT)
        gate.set()
        for t in threads:
            t.join(WAIT)
            assert not t.is_alive()
        twenty = tracemalloc.get_traced_memory()[1] - base
    finally:
        tracemalloc.stop()
    assert co.calculations == 2 and {out[i] for i in range(20)} == {out["one"]}, (co.calculations, out)
    assert twenty <= one * 1.2, (one, twenty)


def test_a_kept_result_answers_every_tab_like_the_old_way_again_and_again(centre, world, shared_redis, monkeypatch):
    """The store is ON (the token of the Redis double): every answer after the first comes from ONE kept result and still equals the old way; the page objects are new every time, so nothing a request does
    to its page reaches the next reader (the second and third answer of the same request are equal to the first)."""
    g1, g2, g3, people = centre
    monkeypatch.setattr(pi, "STORE_TTL_SECONDS", 15.0)
    co = pi.CentreCoalescer(clock=lambda: 0.0)                         # (a clock that stands still: the age of the result is not under test here, the run takes longer than 15 s)
    monkeypatch.setattr(pi, "COALESCER", co)
    teacher = str(world.teacher.id)
    asked = 0
    for tab in TABS:
        for flt in ({}, {"teacher_id": teacher}):
            for sort in (None, "debt"):
                old, new = both(world, monkeypatch, "/org/payments/status", bucket=tab, limit=500, sort=sort, **flt)       # (the old way first, then the shared one: the store holds the shared result)
                old.pop("tab_counts"), new.pop("tab_counts")
                assert new == old, (tab, flt, sort)
                monkeypatch.setenv("PAYMENTS_INDEX", "1")
                get_settings.cache_clear()
                for _ in range(2):
                    again = get(world, "/org/payments/status", bucket=tab, limit=500, sort=sort, **flt)
                    again.pop("tab_counts")
                    assert again == new
                asked += 3
    assert co.calculations == 1 and co.served_from_store == asked - 1, (co.calculations, co.served_from_store, asked)
