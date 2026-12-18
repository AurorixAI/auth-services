"""ALGO-72 А7 (+ В11): the window of a price tells «the measure of the saved payroll did not happen» (``stale_payroll_sheets: null``) apart from «no sheets» (0) and from a number.  ``null`` only
in the window (dry run); the write answers a number as before.  Hand: the individual price 360 000 -> 300 000 from 01.11 moves the one saved sheet of November (12 x 15 000 = 180 000 -> 150 000)."""
import logging

import pytest

from src.auth import money_effects
from tests.test_ledger_freeze_closed_sheets_pg import clock, group_put, make, needs_pg, override_put, pg_session  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def _fall_after_the_write_was_measured(monkeypatch):
    """The pass of the effects does its real write inside the rolled-back transaction (the sheets are measured by it) and THEN falls: the sheets were counted, the pass was not finished."""
    real = money_effects.run_with_effects

    def falls(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("the pass of the effects fell")

    monkeypatch.setattr(money_effects, "run_with_effects", falls)


def test_a_measured_window_says_a_number_the_one_sheet_that_moves(pg_session, clock):
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000, close=False)
    r = override_put(w, members[0], 300_000, dry=True, correction=True)
    assert r.status_code == 200, r.text
    assert r.json()["impact"]["stale_payroll_sheets"] == 1 and len(r.json()["impact"]["stale_sheets"]) == 1


def test_a_measured_window_without_sheets_that_move_says_zero_not_null(pg_session, clock):
    w, g, people, members = make(pg_session, clock, base="group", override_amount=360_000, paid=360_000, close=False)
    r = override_put(w, members[0], 300_000, dry=True, correction=True)             # the rule «from the price of the group»: the price of the student is not in the pay
    assert r.status_code == 200, r.text
    assert r.json()["impact"]["stale_payroll_sheets"] == 0 and r.json()["impact"]["stale_sheets"] == []


def test_a_window_whose_measure_fell_says_null_the_price_of_the_student(pg_session, clock, monkeypatch, caplog):
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000, close=False)
    _fall_after_the_write_was_measured(monkeypatch)
    caplog.set_level(logging.ERROR)
    r = override_put(w, members[0], 300_000, dry=True, correction=True)
    assert r.status_code == 200, r.text                                                # the window still answers: the failure is not an error of the price
    assert r.json()["impact"]["stale_payroll_sheets"] is None and r.json()["impact"]["stale_sheets"] is None and r.json()["impact"]["students_following"] is not None          # Д-3 VI-7: the list is null too, not []
    assert any("could not be measured" in rec.getMessage() for rec in caplog.records)  # and it is not silent in the journal


def test_a_window_whose_measure_fell_says_null_the_price_of_the_group(pg_session, clock, monkeypatch):
    w, g, people, members = make(pg_session, clock, base="group", price=450_000, close=False)
    _fall_after_the_write_was_measured(monkeypatch)
    r = group_put(w, g, 400_000, valid_from="2026-11-15", dry=True, correction=False)
    assert r.status_code == 200, r.text
    assert r.json()["impact"]["stale_payroll_sheets"] is None and r.json()["impact"]["stale_sheets"] is None


def test_the_write_after_a_fallen_window_answers_a_number_not_null(pg_session, clock, monkeypatch):
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000, close=False)
    _fall_after_the_write_was_measured(monkeypatch)
    monkeypatch.undo()                                                                # the pass is whole again for the write
    done = override_put(w, members[0], 300_000, correction=True)
    assert done.status_code == 200, done.text
    assert done.json()["impact"]["stale_payroll_sheets"] == 1                          # a number in the record of the write
