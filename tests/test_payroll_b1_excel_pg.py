"""PAYROLL-MONTH B1 / Б6: the Excel of a month paid «за все проведённые уроки» has no column «Не оплачено уроков», no grey cell and no word about them in the legend, and says the basis in the head of the sheet;
the Excel of a month paid «за оплаченные уроки» is as before the pack.  World: ``test_payroll_b1_answers_pg.two_months`` (November ``paid``, December ``held``, both saved)."""
from io import BytesIO

import pytest
from openpyxl import load_workbook

from tests.test_payroll_b1_answers_pg import two_months  # noqa: F401  (fixture)
from tests.payroll_b1_helpers import ORG, save_sheet, clock, pg_session, needs_pg, client  # noqa: F401

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]


def strings(content: bytes):
    """Every text of every sheet of a workbook: ``{sheet title: [text, ...]}``."""
    book = load_workbook(BytesIO(content), data_only=True)
    return {ws.title: [c.value for row in ws.iter_rows() for c in row if c.value is not None] for ws in book.worksheets}


def test_the_excel_of_a_month_paid_for_all_held_lessons_has_no_unpaid_column_no_grey_and_says_the_basis(two_months):
    """Hand: both sheets saved.  November (paid): the column «Не оплачено уроков» is there, the legend has the grey cell, no caption of the basis (as before the pack).  December (held): no such column, no
    word about a grey cell, the head says «Основа: за все проведённые уроки»; the totals are the same numbers (168 750); the Excel of the month has the same caption on the first sheet."""
    w, g, people, members = two_months
    owner = client(w, "owner")
    ids = {}
    for month in ("2026-11", "2026-12"):
        ids[month] = save_sheet(w, month).json()["id"]
    nov = owner.get(f"{ORG}/payroll/sheets/{ids['2026-11']}/export.xlsx")
    dec = owner.get(f"{ORG}/payroll/sheets/{ids['2026-12']}/export.xlsx")
    assert nov.status_code == dec.status_code == 200
    (nov_cells,), (dec_cells,) = list(strings(nov.content).values()), list(strings(dec.content).values())
    nov_text, dec_text = [c for c in nov_cells if isinstance(c, str)], [c for c in dec_cells if isinstance(c, str)]
    assert "Не оплачено уроков" in nov_text and any("серая 1" in t for t in nov_text) and any("Основа: за оплаченные уроки" in t for t in nov_text) and not any("Основа: за все проведённые" in t for t in nov_text)      # Б9.5: the caption is in BOTH modes (a centre has months of both)
    assert "Не оплачено уроков" not in dec_text and not any("серая" in t or "не заплатил" in t for t in dec_text)
    assert any("Основа: за все проведённые уроки" in t for t in dec_text) and 168_750 in dec_cells                    # the same total as the screen: 9 x 18 750
    month = owner.get(f"{ORG}/payroll/months/2026-12/export.xlsx")
    assert month.status_code == 200 and any("Основа: за все проведённые уроки" in t for cells in strings(month.content).values() for t in cells if isinstance(t, str))
    nov_month = owner.get(f"{ORG}/payroll/months/2026-11/export.xlsx")
    nov_texts = [t for cells in strings(nov_month.content).values() for t in cells if isinstance(t, str)]
    assert any("Основа: за оплаченные уроки" in t for t in nov_texts) and not any("Основа: за все проведённые" in t for t in nov_texts)
