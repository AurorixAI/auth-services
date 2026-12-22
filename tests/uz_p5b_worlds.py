"""UZ-П5-Б: the worlds of the files (payroll, the journal of payments, the statement) and the ways to ask for a file in Russian and in Uzbek.

A world is built the way a person builds it (through the roads of the product); the helpers of other tests lay the money of a hand-calculated centre.  Nothing here writes into the database by itself."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Dict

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
    assert owner.post(url, json={"amount": 100_000, "paid_on": "2026-12-01", "method": "cash", "note": "аванс"}).status_code == 201
    wrong = owner.post(url, json={"amount": 80_000, "paid_on": "2026-12-01", "method": "card"})
    assert wrong.status_code == 201, wrong.text
    voided = owner.post(f"{ORG}/payroll/payouts/{wrong.json()['payout']['id']}/void", json={"reason": "Ошибка ввода"})
    assert voided.status_code == 200, voided.text
    assert owner.post(url, json={"amount": 100_000, "paid_on": "2026-12-01", "method": "bank_transfer"}).status_code == 201
    return w, sheet_id
