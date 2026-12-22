"""UZ-С1 п. 15: the cost of the list «Оплаты» (the status of a centre of N students) in CPU time: the median and the LEAST of PERF_RUNS (5) runs (the least is what a busy machine distorts least).  NOT a test of the suite (the file is not ``test_*``):

    PERF_N=200 PERF_OUT=file.json [PERF_LANG=uz] [ALGO_UZ_TEXTS=1] scripts/test_fast.sh -p no:cacheprovider tests/perf_uz_c1.py

Three modes: no variable (as the production runs); ``ALGO_UZ_TEXTS=1`` with a Russian request; ``ALGO_UZ_TEXTS=1`` with ``PERF_LANG=uz`` (X-Lang: uz, the layer at the exit).
The calculation of the centre is asked FRESH each time (``fresh=1``: the shared result is not served from the store) through the index, and the old path (flag off) the same way.
"""
import json
import os
import statistics
import time
from datetime import date

import pytest

from tests.money1b_helpers import fresh_student
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, owner  # noqa: F401  (fixtures)
from tests.test_pay_tails_upcoming_pg import world_om

pytestmark = [needs_pg, pytest.mark.time_limit(1800)]
N = int(os.environ.get("PERF_N", "200"))
D = date


def client(w):
    c = owner(w)
    if os.environ.get("ALGO_UZ_TEXTS") == "1":
        from src.core.uz.outgoing import UzOutgoing, load_fields

        load_fields()
        c.app.add_middleware(UzOutgoing)
        if os.environ.get("PERF_LANG") == "uz":
            c.headers["X-Lang"] = "uz"
    return c


def test_cost_of_the_list(world, fixed_today, monkeypatch):
    from tests.test_payments_service_pg import pay

    g = world_om(world, fixed_today, today=D(2026, 11, 3))
    g.max_students = None
    world.db.commit()
    ids = [fresh_student(world, f"Ученик{i:04d}") for i in range(N)]
    for start in range(0, N, 500):
        r = owner(world).post(f"{API}/org/groups/{g.id}/students/bulk", params={"mode": "add"}, json={"student_ids": [str(s.id) for s in ids[start:start + 500]]})
        assert r.status_code == 200, r.text[:200]
    for s in ids[: N // 2]:
        pay(world, s, g, amount=300_000, paid_on=D(2026, 11, 3))                     # half of them paid, half owe
    fixed_today(D(2026, 11, 24))
    c = client(world)
    out = {"n": N, "mode": "uz" if os.environ.get("PERF_LANG") == "uz" else ("ru+variable" if os.environ.get("ALGO_UZ_TEXTS") == "1" else "plain")}
    for flag in ("1", "0"):
        monkeypatch.setenv("PAYMENTS_INDEX", flag)
        from src.core.config import get_settings

        get_settings.cache_clear()
        runs = []
        for _ in range(int(os.environ.get("PERF_RUNS", "5")) + 1):                                                           # the first run warms the code and is dropped
            world.db.expire_all()
            start = time.process_time()
            r = c.get(f"{API}/org/payments/status", params={"bucket": "debtors", "limit": 500, "fresh": 1})
            runs.append(time.process_time() - start)
            assert r.status_code == 200, r.text[:200]
        out["index" if flag == "1" else "old_path"] = round(statistics.median(runs[1:]) * 1000, 1)
        out["index_least" if flag == "1" else "old_path_least"] = round(min(runs[1:]) * 1000, 1)
        out["rows"] = r.json()["total"]
    open(os.environ["PERF_OUT"], "w", encoding="utf-8").write(json.dumps(out))
