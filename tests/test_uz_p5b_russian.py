"""UZ-П5-Б, invariant 1: the Russian files of the six kinds (the month book and the sheet of a teacher, the journal and the statement as xlsx and csv) are what they were before the Uzbek work, part by part of the zip
(the moment of creation left out) and byte by byte for the csv.  The references are in ``tests/fixtures/uz_p5b/`` and were taken from the head 97117923 with the clock stopped:

    UZ_P5B_WRITE=1 pytest tests/test_uz_p5b_russian.py        # writes the references (only from a head whose Russian files are the wanted ones)
"""
import os

import pytest

from tests.income2_helpers import income2_world
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, owner  # noqa: F401
from tests.uz_p5b_worlds import FIX, ORG, client, parts_of, payroll_world
from tests.ops_helpers import clock  # noqa: F401

pytestmark = [needs_pg, pytest.mark.time_limit(180)]
WRITE = os.environ.get("UZ_P5B_WRITE") == "1"
OCT = {"from": "2026-10-01", "to": "2026-10-31", "cancelled_in_period": "true", "with_replaced": "true"}


def check(name: str, content: bytes) -> None:
    target = FIX / name
    if WRITE:
        FIX.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return
    want = target.read_bytes()
    if name.endswith(".xlsx"):
        got, ref = parts_of(content), parts_of(want)
        assert sorted(got) == sorted(ref), name
        assert [p for p in got if got[p] != ref[p]] == [], name
    else:
        assert content == want, name


def test_the_russian_files_of_the_payroll_are_what_they_were(pg_session, clock):
    w, sheet_id = payroll_world(pg_session, clock)
    c = client(w, "owner")
    book = c.get(f"{ORG}/payroll/months/2026-11/export.xlsx")
    sheet = c.get(f"{ORG}/payroll/sheets/{sheet_id}/export.xlsx")
    assert book.status_code == sheet.status_code == 200
    check("payroll_month.xlsx", book.content)
    check("payroll_sheet.xlsx", sheet.content)
    assert book.headers["content-disposition"].startswith('attachment; filename="Zarplata_noyabr-2026.xlsx"')


def test_the_russian_files_of_the_journal_and_the_statement_are_what_they_were(world, fixed_today):
    seeded = income2_world(world)
    c = owner(world)
    for fmt in ("xlsx", "csv"):
        journal = c.get(f"{API}/org/payments/journal/export", params={**OCT, "format": fmt})
        assert journal.status_code == 200, journal.text
        check(f"journal.{fmt}", journal.content)
        st = c.get(f"{API}/org/memberships/{seeded['memberships']['b2'].id}/statement/export", params={"format": fmt, "include_voided": "true"})
        assert st.status_code == 200, st.text
        check(f"statement.{fmt}", st.content)
