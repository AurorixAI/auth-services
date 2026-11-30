"""DAYOFF-2А Р2-6 (PostgreSQL): the trial run of the nightly check (without ``--apply``) says ``new`` the way the real run does: the findings of the last real run are read, nothing is written."""
from __future__ import annotations

import pytest

from src.auth import money_reconcile as mr
from src.models.auth import MoneyReconcileFinding, MoneyReconcileRun

from tests.money1_helpers import sheet, tashkent  # noqa: F401  (fixtures)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]  # a hang is a failure with a name (tests/hang_guard.py)


def test_the_trial_run_does_not_call_a_known_finding_new_and_writes_nothing(world):
    """Hand: one saved sheet whose total is not the sum of its lines (an I-3 finding).  The real run (``--apply``): 1 finding, 1 new.  The real run again: 1 finding, 0 new.  The TRIAL run (no ``--apply``): 1
    finding, 0 new (it used to say 1 new: it read no previous findings); a centre that was never checked: the trial run says 1 new; neither trial run writes a run or a finding."""
    from datetime import date

    row = sheet(world, world.teacher, date(2026, 10, 1), tashkent(2026, 10, 30), total=100_000)
    row.total_amount = 999_000
    world.db.commit()
    only = [world.org.id]
    never = mr.run(world.db, only=only)
    assert (never["findings"], never["new"], never["apply"]) == (1, 1, False)
    first = mr.run(world.db, apply=True, only=only)
    assert (first["findings"], first["new"]) == (1, 1)
    again = mr.run(world.db, apply=True, only=only)
    assert (again["findings"], again["new"]) == (1, 0)
    runs, found = world.db.query(MoneyReconcileRun).count(), world.db.query(MoneyReconcileFinding).count()
    trial = mr.run(world.db, only=only)
    assert (trial["findings"], trial["new"], trial["apply"]) == (1, 0, False)
    assert (world.db.query(MoneyReconcileRun).count(), world.db.query(MoneyReconcileFinding).count()) == (runs, found)
