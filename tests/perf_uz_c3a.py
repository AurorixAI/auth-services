"""UZ-С3 А1 п. «замер»: the cost in CPU time of a RUSSIAN write in a centre of N students: a payment and a saving of the marks of the group (median and least of PERF_RUNS runs).  NOT in the suite.

    PERF_N=500 PERF_OUT=file.json [ALGO_UZ_TEXTS=1] scripts/test_fast.sh -p no:cacheprovider tests/perf_uz_c3a.py

With the variable the client carries the layer of the exit (as the application does); the request is Russian.  The same file runs in the tree before the change (the list of pairs is not kept there) and after."""
import json
import os
import statistics
import time

import pytest

from tests.lesson_rules_helpers import PAST_MON, MON, marks_of, reconcile, world as rules_world
from tests.ops_helpers import client, clock, seen_version  # noqa: F401  (fixture)
from tests.payf_helpers import API
from tests.pg_world import needs_pg, pg_session  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(1800)]
N = int(os.environ.get("PERF_N", "500"))
RUNS = int(os.environ.get("PERF_RUNS", "5"))


def test_cost_of_a_payment_and_of_the_marks(pg_session, clock):
    w, group, people, members = rules_world(pg_session, clock, students=N, recalc=False)
    c = client(w, "owner")
    if os.environ.get("ALGO_UZ_TEXTS") == "1":
        from src.core.uz.outgoing import UzOutgoing, load_fields

        load_fields()
        c.app.add_middleware(UzOutgoing)
    reconcile(w, group, PAST_MON, MON, who="owner")
    pay_times, mark_times = [], []
    for i in range(RUNS + 1):                                                    # the first run warms the code and is dropped
        w.db.expire_all()
        start = time.process_time()
        r = c.post(f"{API}/org/memberships/{members[i].id}/payments", json={"amount": 100_000, "paid_on": "2026-11-26", "method": "cash"})
        pay_times.append(time.process_time() - start)
        assert r.status_code == 201, r.text[:200]
        body = {"lessonDate": PAST_MON, "lessonId": MON, "status": "completed", "records": marks_of(people, first_present=N - i), **seen_version(w, group, PAST_MON, MON), **({"correctionReason": "Исправил отметки"} if i else {})}
        start = time.process_time()
        r = c.post(f"{API}/org/groups/{group.id}/attendance", json=body)
        mark_times.append(time.process_time() - start)
        assert r.status_code == 200, r.text[:200]
    out = {"n": N, "mode": "variable" if os.environ.get("ALGO_UZ_TEXTS") == "1" else "plain"}
    for name, t in (("payment", pay_times), ("marks", mark_times)):
        out[name] = round(statistics.median(t[1:]) * 1000, 1)
        out[name + "_least"] = round(min(t[1:]) * 1000, 1)
    open(os.environ["PERF_OUT"], "w", encoding="utf-8").write(json.dumps(out))
