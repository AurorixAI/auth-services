"""ALGO-72 А9: «transfer into the same group» with an individual price - the WINDOW (``dry_run``) measures the closed month like the write does (it measured only when ``not dry_run``): the window and the write say the same.
World of ``test_ledger_freeze_t4_gap_pg`` (T4): the packages centre, the student with 400 000 since 01.09 who left 20.11 and came back 25.11 - NO price from 21.11, so a price «from today» (05.12) moves the past;
November = 3 lessons x 25 000 = 75 000 by the price and 0 without it; the sheet of November saved 02.12 is CLOSED, saved 30.11 (inside the month) is open."""
from datetime import datetime

import pytest

from tests.payroll_b1_helpers import calc, clock, client, needs_pg, pg_session, save_sheet  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_closed_sheets_pg import API, sheets
from tests.test_ledger_freeze_review_fix_p1_pg import PACKAGES, refused
from tests.test_ledger_freeze_t4_gap_pg import OWN_MONTH, gap_world, history

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def same_group(w, g, student, price, *, dry):
    params = {"mode": "transfer", **({"dry_run": "true"} if dry else {})}
    return client(w, "owner").post(f"{API}/org/groups/{g.id}/students/{student.id}", params=params, json={"price_override": {"amount": price, "reason": "По договорённости"}})


def test_a_the_sheet_that_is_open_the_window_and_the_write_say_the_same(pg_session, clock):
    w, g, student, member = gap_world(pg_session, clock, PACKAGES, 400_000, close=False, joined=datetime(2026, 11, 19, 6, 0))
    clock.set("2026-11-30 19:00")                                                         # inside the month: the sheet of November is saved and stays open
    assert save_sheet(w, "2026-11").status_code == 201
    clock.set("2026-12-01 10:00")                                                         # the next day, still before the month is closed by the owner (the sheet was saved inside the month)
    was = history(w, member)
    window = same_group(w, g, student, 400_000, dry=True)
    assert window.status_code == 200 and window.json()["status"] == "unchanged", window.text
    assert history(w, member) == was                                                      # the window wrote nothing
    done = same_group(w, g, student, 400_000, dry=False)
    assert done.status_code == 200 and done.json()["status"] == "unchanged", done.text    # the write says the same


def test_b_the_sheet_that_is_closed_the_window_refuses_like_the_write_and_the_price_is_not_written(pg_session, clock):
    w, g, student, member = gap_world(pg_session, clock, PACKAGES, 400_000, joined=datetime(2026, 11, 19, 6, 0))
    clock.set("2026-12-05 10:00")
    was = history(w, member)
    refused(same_group(w, g, student, 400_000, dry=True), "2026-11", "ноябр")             # the window
    assert history(w, member) == was
    refused(same_group(w, g, student, 400_000, dry=False), "2026-11", "ноябр")            # the write
    assert history(w, member) == was                                                      # the price is not written in either
    assert calc(w)["total_amount"] == 0 and sheets(w)[0]["stale"] is False                # November has no price on the days of the gap (see the module): 0, the saved sheet is whole


def test_c_a_price_that_already_stands_before_the_date_is_not_measured_the_window_goes_through(pg_session, clock):
    w, g, student, member = gap_world(pg_session, clock, OWN_MONTH, 600_000, gap=False)  # no gap: the price exists on every day, the sheet of November is closed
    clock.set("2026-12-05 10:00")
    window = same_group(w, g, student, 700_000, dry=True)
    assert window.status_code == 200 and window.json()["status"] == "unchanged", window.text
    done = same_group(w, g, student, 700_000, dry=False)
    assert done.status_code == 200, done.text
    assert calc(w)["total_amount"] == 75_000 and sheets(w)[0]["stale"] is False
