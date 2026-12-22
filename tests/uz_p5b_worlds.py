"""UZ-П5-Б: the worlds of the files (payroll, the journal of payments, the statement) and the ways to ask for a file in Russian and in Uzbek.

A world is built the way a person builds it (through the roads of the product); the helpers of other tests lay the money of a hand-calculated centre.  Nothing here writes into the database by itself."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Dict

import pytest

from tests.payroll_b1_helpers import FRI, MON, ORG, WED, build, choose, client, hold, save_sheet  # noqa: F401

FIX = Path(__file__).resolve().parent / "fixtures" / "uz_p5b"
CORE = "docProps/core.xml"            # the only part that holds the moment the file was made


def parts_of(content: bytes) -> Dict[str, bytes]:
    """The parts of an xlsx (a zip) by name, the creation time left out: two files of the same world are equal part by part."""
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        return {n: z.read(n) for n in sorted(z.namelist()) if n != CORE}


def payroll_world(pg_session, clock):
    """November (basis «за оплаченные уроки»): 9 students, 8 of them paid; two lessons held (25.11 and 30.11), the sheet saved on 01.12 (a closed month): 8 x 18 750 x 2 = 300 000.
    The owner pays 100 000 with the note «аванс», then 80 000 by card and cancels it («Ошибка ввода»), then 100 000 by a bank transfer: to pay 100 000.  Returns ``(w, sheet_id)``."""
    w, g, people, members = build(pg_session, clock, payers=range(8))
    choose(w, "paid")
    hold(w, g, people, "2026-11-25", WED)
    clock.set("2026-12-01 10:00")
    hold(w, g, people, "2026-11-30", MON)
    saved = save_sheet(w, "2026-11")
    assert saved.status_code == 201, saved.text
    sheet_id = saved.json()["id"]
    owner = client(w, "owner")
    url = f"{ORG}/payroll/sheets/{sheet_id}/payouts"
    assert owner.post(url, json={"amount": 100_000, "paid_on": "2026-11-28", "method": "cash", "note": "аванс"}).status_code == 201
    clock.set("2026-12-01 10:01")                                               # the payments are told apart by the moment they were made
    wrong = owner.post(url, json={"amount": 80_000, "paid_on": "2026-11-29", "method": "card"})
    assert wrong.status_code == 201, wrong.text
    voided = owner.post(f"{ORG}/payroll/payouts/{wrong.json()['payout']['id']}/void", json={"reason": "Ошибка ввода"})
    assert voided.status_code == 200, voided.text
    clock.set("2026-12-01 10:02")
    assert owner.post(url, json={"amount": 100_000, "paid_on": "2026-11-30", "method": "bank_transfer"}).status_code == 201
    return w, sheet_id


# ------------------------------------------------------------------------------------------------------------------------------ reading a file


def cells_of(content: bytes):
    """Every text the person can read in a workbook: ``(where, text)`` of the cells, the notes of the cells, the names of the sheets, the headers and footers of the print."""
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(content))
    out = []
    for ws in book.worksheets:
        out.append((f"{ws.title}!title", ws.title))
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    out.append((f"{ws.title}!{cell.coordinate}", cell.value))
                if cell.comment is not None:
                    out.append((f"{ws.title}!{cell.coordinate}!comment", cell.comment.text))
        for part in (ws.oddHeader, ws.oddFooter, ws.evenHeader, ws.evenFooter, ws.firstHeader, ws.firstFooter):
            for piece in (part.left.text, part.center.text, part.right.text):
                if piece:
                    out.append((f"{ws.title}!print", piece))
    return out


def numbers_of_file(content: bytes):
    """``{(sheet, coordinate): (value, number format)}`` of the cells that are not texts: the numbers, the dates and the moments."""
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(content))
    return {(ws.title if False else i, cell.coordinate): (cell.value, cell.number_format) for i, ws in enumerate(book.worksheets) for row in ws.iter_rows()
            for cell in row if cell.value is not None and not isinstance(cell.value, str)}


def uzbek(c):
    """The client of a person who works in Uzbek: the exit layer of the answers AND the layer that remembers ``X-Lang`` for the whole request (a file asks it too); a client of a test has only the first."""
    from src.core.request_lang import RequestLanguage
    from tests.uz_e2e import uz_client

    c.app.add_middleware(RequestLanguage)
    return uz_client(c)


def p5b_entries():
    import json

    return json.loads((FIX.parent / "uz_p5b_entries.json").read_text(encoding="utf-8"))


@pytest.fixture
def uz_words(uz_dictionary):
    """The dictionary of the lead + the entries of C2 not yet in it + the entries of this part (``tests/fixtures/uz_p5b_entries.json`` = ``artifacts/uz-translate/server/new_p5_export.json``), put back after."""
    from src.core.uz import catalog, registry

    saved = list(catalog.ENTRIES)
    have = {(e["ru"], tuple(e["places"])) for e in saved}
    catalog.set_entries(saved + [e for e in p5b_entries() if (e["ru"], tuple(e["places"])) not in have])
    registry.rebind_all()
    yield
    catalog.set_entries(saved)
    registry.rebind_all()
