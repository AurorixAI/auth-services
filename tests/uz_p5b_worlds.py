"""UZ-П5-Б: the worlds of the files (payroll, the journal of payments, the statement) and the ways to ask for a file in Russian and in Uzbek.

A world is built the way a person builds it (through the roads of the product); the helpers of other tests lay the money of a hand-calculated centre.  Nothing here writes into the database by itself."""
from __future__ import annotations

import io
import re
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


def payroll_world(pg_session, clock, *, group_name: str = "Г", reason: str = "Ошибка ввода", note: str = "аванс"):
    """November (basis «за оплаченные уроки»): 9 students, 8 of them paid; two lessons held (25.11 and 30.11), the sheet saved on 01.12 (a closed month): 8 x 18 750 x 2 = 300 000.
    The owner pays 100 000 with the note «аванс», then 80 000 by card and cancels it («Ошибка ввода»); the words of a person (the group, the note, the reason) can be given, then 100 000 by a bank transfer: to pay 100 000.  Returns ``(w, sheet_id)``."""
    w, g, people, members = build(pg_session, clock, payers=range(8), group_name=group_name)
    choose(w, "paid")
    hold(w, g, people, "2026-11-25", WED)
    clock.set("2026-12-01 10:00")
    hold(w, g, people, "2026-11-30", MON)
    saved = save_sheet(w, "2026-11")
    assert saved.status_code == 201, saved.text
    sheet_id = saved.json()["id"]
    owner = client(w, "owner")
    url = f"{ORG}/payroll/sheets/{sheet_id}/payouts"
    assert owner.post(url, json={"amount": 100_000, "paid_on": "2026-11-28", "method": "cash", "note": note}).status_code == 201
    clock.set("2026-12-01 10:01")                                               # the payments are told apart by the moment they were made
    wrong = owner.post(url, json={"amount": 80_000, "paid_on": "2026-11-29", "method": "card"})
    assert wrong.status_code == 201, wrong.text
    voided = owner.post(f"{ORG}/payroll/payouts/{wrong.json()['payout']['id']}/void", json={"reason": reason})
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
    return {(i, cell.coordinate): (cell.value, cell.number_format) for i, ws in enumerate(book.worksheets) for row in ws.iter_rows()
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


# ------------------------------------------------------------------------------------------------------------------------------ the two files of one world, and what must be true of a pair


CYR = re.compile("[\u0400-\u04ff]")
NBSP = "\u00a0"


def ask(w, url, *, params=None, who="owner"):
    """``(Russian answer, Uzbek answer)`` of the SAME request of the same person in the same world: two clients, one asks in Russian, one in Uzbek."""
    ru = client(w, who).get(url, params=params)
    uz = uzbek(client(w, who)).get(url, params=params)
    assert ru.status_code == uz.status_code == 200, (ru.text[:200], uz.text[:200])
    return ru, uz


def left_russian(content: bytes, names=()):
    """The cells, the notes, the names of the sheets and the print texts of an Uzbek file that still have Cyrillic once the words of the people the test put in (``names``) are taken away."""
    bad = []
    for where, text in cells_of(content):
        rest = text
        for name in sorted(names, key=len, reverse=True):
            rest = re.sub(r"(?<!\w)" + re.escape(name) + r"(?!\w)", "", rest)
        if CYR.search(rest):
            bad.append((where, text[:120]))
    return bad


def digits_of(text: str):
    return sorted(re.findall(r"\d+", re.sub(r"(?<=\d)[ \u00a0](?=\d)", "", text)))


def same_figures(ru: bytes, uz: bytes) -> None:
    """Invariant 2: the same cells hold the same numbers, dates and moments in the same formats, and a text has the same digits at the same address; the sheets are the same in number and order."""
    assert numbers_of_file(ru) == numbers_of_file(uz)
    a, b = dict(cells_of(ru)), dict(cells_of(uz))
    assert len(a) == len(b)
    sheets_ru = [w for w, _ in cells_of(ru) if w.endswith("!title")]
    sheets_uz = [w for w, _ in cells_of(uz) if w.endswith("!title")]
    assert len(sheets_ru) == len(sheets_uz)
    wrong = []
    for (wa, ta), (wb, tb) in zip(cells_of(ru), cells_of(uz)):
        if wa.split("!")[1:] != wb.split("!")[1:] or digits_of(ta) != digits_of(tb):
            wrong.append((wa, ta[:60], wb, tb[:60]))
    assert not wrong, wrong[:5]


def second_teacher_held(w, day: str = "2026-11-25", lesson: str = WED):
    """The teacher B holds a lesson of his own group in the month and has NO sheet: the month book must say so (the other teacher is A)."""
    from decimal import Decimal

    from src.models.auth import PayrollRate
    from tests.ops_helpers import new_group, new_slot, new_student
    from tests.payf_helpers import D, pay
    from tests.pg_world import give_group_price
    from datetime import datetime
    from src.models.auth import StudentGroup

    slots = [new_slot(MON, 1, "12:00", "13:00", "2026-01-01"), new_slot(WED, 3, "12:00", "13:00", "2026-01-01"), new_slot(FRI, 5, "12:00", "13:00", "2026-01-01")]
    group = new_group(w.db, w.org, w.ids, "GB", "Группа Б", w.B, slots)
    give_group_price(w.db, group, 300_000, valid_from=D(2026, 1, 1))
    people = [new_student(w.db, w.org, w.ids, f"b{i}", f"Борис{i + 1}", "Тест", group, joined=datetime(2026, 10, 20, 6, 0)) for i in range(2)]
    w.db.add(PayrollRate(org_id=w.org.id, teacher_id=w.B.id, lesson_type="group", percent=Decimal("40"), valid_from=D(2020, 1, 1), created_by=w.owner.id))
    w.db.commit()
    for person in people:
        pay(w, w.db.query(StudentGroup).filter_by(group_id=group.id, student_id=person.id).one(), 300_000, D(2026, 11, 1))
    hold(w, group, people, day, lesson)
    return group, people


def people_words(w, *extra):
    """The words of the PEOPLE of the world as a file prints them: the full names of the students and of the staff, the groups, the centre; whatever a test typed (``extra``) goes with them."""
    from src.models.auth import Group, Organization, Student

    w.db.expire_all()
    out = {str(x) for x in extra}
    for s in w.db.query(Student).filter(Student.org_id == w.org.id).all():
        out |= {f"{s.first_name} {s.last_name}".strip(), s.first_name, s.last_name}
    for g in w.db.query(Group).filter(Group.org_id == w.org.id).all():
        out.add(g.name)
    out.add(w.db.get(Organization, w.org.id).name)
    for who in ("owner", "admin", "A", "B", "teacher", "teacher2"):
        u = getattr(w, who, None)
        if u is not None:
            out |= {f"{u.first_name} {u.last_name}".strip(), u.first_name, u.last_name}
    return tuple(x for x in out if x)


def ask_with(ru_client, uz_client, url, params=None):
    """The same request of the same person in Russian and in Uzbek (the clients of a world that has its own door, e.g. the money centre)."""
    ru = ru_client.get(url, params=params)
    uz = uz_client.get(url, params=params)
    assert ru.status_code == uz.status_code == 200, (ru.text[:200], uz.text[:200])
    return ru, uz
