"""MONEY-ISSUED Д-3 (VI-7, А8): the time of the window of a price that is REFUSED backdated (the exact measure: the real write inside a rolled-back transaction) on a group of 30 students, nobody refunded.  An ABSOLUTE
measurement, out of the general run (``-m load``): the numbers are printed for the report of the pack; the bound is the family's - the window of the refusal is not longer than 20 s (the limit of the fuse is 25 s)."""
import time

import pytest

from tests.test_ledger_freeze_closed_sheets_pg import clock, group_put, make, needs_pg, override_put, pg_session, refused_as_closed  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.load, pytest.mark.time_limit(900)]


def test_the_window_of_a_refused_backdated_price_on_a_group_of_30(pg_session, clock):
    w, g, people, members = make(pg_session, clock, students=30, override_amount=360_000, paid=360_000)
    took = {}
    for name, call in (("override", lambda: override_put(w, members[0], 300_000, dry=True, correction=False)), ("group", lambda: group_put(w, g, 400_000, valid_from="2026-11-01", dry=True, correction=False))):
        best = 1e9
        for _ in range(3):
            t = time.perf_counter()
            r = call()
            best = min(best, time.perf_counter() - t)
        assert r.status_code == 409, r.text
        took[name] = best
    print("D3 A8 timing, 30 students: window of a refused backdated price: student %.0f ms | group %.0f ms" % (took["override"] * 1000, took["group"] * 1000))
    assert max(took.values()) < 20
