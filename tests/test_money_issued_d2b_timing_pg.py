"""MONEY-ISSUED Д-2б 2.7: the time of the new places of the check on a group of 30 students WITHOUT any refund (an ABSOLUTE measurement: out of the general run, ``pytest -m load``; the numbers are printed).

Nobody holds money handed out: the check costs the two cheap queries of ``holders`` and no account is run, so the new places are not slower than their own work by more than 10 % (the spec).  The bound the test holds is
the one of the family (``test_ledger_freeze_b_timing_pg``): a window of the new place is not longer than TWICE the window of the kind of a cancellation of the same group (+ 0.5 s of slack); the numbers before / after the
change (the same file on the head before the pack and on the head after it) are in the report of the pack."""
import os
import time

import pytest

from tests.lesson_rules_helpers import MON, WED, PAST_MON, set_kind, teacher_cancels, world as lr_world
from tests.ops_helpers import clock, client  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session  # noqa: F401  (fixture)
from tests.payf_helpers import API, cancel

PROBE = True          # the probe ``?dry_run=true`` of the cancel of a scheduled price exists since Д-2б 2.9 (before it the parameter was ignored and the DELETE was real)
pytestmark = [needs_pg, pytest.mark.load, pytest.mark.time_limit(900)]


def took(call):
    t = time.perf_counter()
    out = call()
    return time.perf_counter() - t, out


def test_the_new_places_on_a_group_of_30_without_refunds(pg_session, clock):
    w, g, people, members = lr_world(pg_session, clock, students=30)
    owner = client(w, "owner")
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    kind = min(took(lambda: set_kind(w, g, "holiday", day=PAST_MON, lesson=MON, expected="centre", reason="Это был праздник", dry_run=True))[0] for _ in range(3))
    # 1 the creation of a make-up (three cancelled lessons, three make-ups: the best of three)
    made = []
    for lesson, day, makeup_day in ((MON, "2026-11-30", "2026-12-01"), (WED, "2026-12-02", "2026-12-03"), (MON, "2026-12-07", "2026-12-08")):
        cancel(w, g, lesson, day, kind="centre")
        t, r = took(lambda: owner.post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": makeup_day, "startTime": "15:00", "endTime": "16:00", "purpose": "makeup", "madeUpLessonId": lesson, "madeUpDate": day}))
        assert r.status_code == 201, r.text
        made.append((t, r.json()["id"], makeup_day))
    create = min(t for t, _, _ in made)
    # 2 the return of a cancelled lesson of ANY kind (a make-up cancelled as a holiday, then given back): the window (dry run) and the write
    restore_ms = []
    for _t, lid, day in made:
        cancel(w, g, lid, day, kind="holiday")
        body = {"lessonDate": day, "lessonId": lid, "reason": "Урок был", "expectedKind": "holiday"}
        t_dry, r = took(lambda: owner.post(f"{API}/org/groups/{g.id}/lessons/restore", json={**body, "dryRun": True}))
        assert r.status_code == 200, r.text
        t_write, r = took(lambda: owner.post(f"{API}/org/groups/{g.id}/lessons/restore", json=body))
        assert r.status_code == 200, r.text
        restore_ms.append((t_dry, t_write))
    dry, write = min(a for a, _ in restore_ms), min(b for _, b in restore_ms)
    # 3 the cancel of a scheduled group price (the write, and the probe)
    cancels, probes = [], []
    for day in ("2026-12-10", "2026-12-11", "2026-12-12"):
        r = owner.put(f"{API}/org/groups/{g.id}/price", json={"amount": 500_000, "valid_from": day, "note": "План"})
        assert r.status_code == 200, r.text
        row = next(x for x in owner.get(f"{API}/org/groups/{g.id}/prices").json()["history"] if x["valid_from"] == day)
        if PROBE:
            t_probe, r = took(lambda: owner.delete(f"{API}/org/groups/{g.id}/prices/{row['id']}", params={"dry_run": "true"}))
            assert r.status_code == 200, r.text
            probes.append(t_probe)
        t, r = took(lambda: owner.delete(f"{API}/org/groups/{g.id}/prices/{row['id']}"))
        assert r.status_code == 200, r.text
        cancels.append(t)
    line = (f"D2B timing, 30 students, no refunds: kind window {kind * 1000:.0f} ms | makeup create {create * 1000:.0f} | restore dry {dry * 1000:.0f} write {write * 1000:.0f} | plan cancel write {min(cancels) * 1000:.0f} probe {min(probes or [0]) * 1000:.0f}")
    print("\n" + line)
    if os.environ.get("D2B_TIMING_OUT"):          # the xdist worker does not show the output: the numbers go to the file the caller names
        with open(os.environ["D2B_TIMING_OUT"], "a", encoding="utf-8") as out:
            out.write(line + "\n")
    for name, value in (("create", create), ("restore dry", dry), ("restore write", write), ("plan cancel", min(cancels))):
        assert value <= 2 * kind + 0.5, (name, kind, value)
