"""UZ-П5-Б, work 2: the journal of payments in Uzbek, as xlsx and as csv.  The centre is the hand-calculated one of INCOME-2 (``income2_world``: 11 live payments, one cancelled, one replaced by a newer one, a refund, a write-off;
today 21.10.2026); the same request in Russian and in Uzbek, the Uzbek one has no Cyrillic but the words of people and the same figures.  Run with ``ALGO_UZ_TEXTS=1``."""
import csv
import io

import pytest

from tests.income2_helpers import income2_world
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, owner  # noqa: F401
from tests.uz_e2e import needs_uz, uz_dictionary  # noqa: F401
from tests.uz_p5b_worlds import ask_with, cells_of, left_russian, people_words, same_figures, uz_words, uzbek  # noqa: F401
from tests.uz_p5b_worlds import CYR

pytestmark = [needs_pg, needs_uz, pytest.mark.time_limit(300)]
OCT = {"from": "2026-10-01", "to": "2026-10-31"}
URL = f"{API}/org/payments/journal/export"


PEOPLE = ("=SUM(A1)", "Исправлено", "Ошибочный ввод")           # the words of people the world holds: the note of a payment, the reasons of a correction and of a cancellation
FULL = {**OCT, "cancelled_in_period": "true", "with_replaced": "true"}


def both(world, params):
    return ask_with(owner(world), uzbek(owner(world)), URL, params)


def rows_of(response):
    return list(csv.reader(io.StringIO(response.text.lstrip("\ufeff")), delimiter=";"))


def test_the_journal_of_october_in_uzbek_as_xlsx(world, fixed_today, uz_words):
    """Hand (today 21.10.2026): seven live payments 900 000 + 500 000 + 1 250 000 + 200 000 + 350 000 (the correction of 400 000) + 100 000 + 150 000 = 3 450 000, one cancelled (777 000, not in the sum), the replaced
    version is no row.  The cells say the words of the server in Uzbek; the names, the note «=SUM(A1)» and the reason of the cancellation stay as the people typed them."""
    income2_world(world)
    ru, uz = both(world, {**FULL, "format": "xlsx"})
    names = people_words(world, *PEOPLE)
    assert left_russian(uz.content, names) == []
    same_figures(ru.content, uz.content)
    cells = dict(cells_of(uz.content))
    sheet = "Toʻlovlar jurnali"
    assert [k for k in cells if k.endswith("!title")] == [f"{sheet}!title"]
    assert cells[f"{sheet}!A1"] == f"{sheet} — N13 org"
    assert cells[f"{sheet}!A2"] == "21.10.2026 holatiga koʻra · Davr: Oktabr 2026"
    assert cells[f"{sheet}!A3"] == "Toʻlovlar soni: 7 · Toʻlangan: 3 450 000 · Bekor qilinganlar: 1"
    assert [cells[f"{sheet}!{c}5"] for c in "ABCDEFGHIJKLM"] == ["Kvitansiya №", "Sana", "Oʻquvchi", "Oʻquvchi ID", "Guruh", "Oʻqituvchi", "Toʻlangan", "Usul", "Kim kiritdi", "Kiritilgan", "Holat", "Izoh", "Tafsilotlar"]
    assert cells[f"{sheet}!L6"] == "=SUM(A1)" and cells[f"{sheet}!M6"] == "oktabr uchun — 150 000 soʻm" and cells[f"{sheet}!K6"] == "Amalda"
    voided = next(r for r in range(6, 20) if cells.get(f"{sheet}!K{r}") == "Bekor qilingan")
    assert cells[f"{sheet}!M{voided}"] == "bekor qilingan 20.10 · Нодира Саидова · sabab: Ошибочный ввод"                  # the reason as the owner typed it
    fixed = next(r for r in range(6, 20) if str(cells.get(f"{sheet}!K{r}", "")).startswith("Amalda (tuzatilgan"))
    assert cells[f"{sheet}!K{fixed}"] == "Amalda (tuzatilgan)"
    assert cells[f"{sheet}!M{fixed}"] == "oktabr uchun — 350 000 soʻm\ntuzatilgan 15.10: avval 400 000 soʻm (№ 9), usul: Karta · tuzatdi: Азиз Хакимов"
    assert "Jami" in cells.values() and "Usullar boʻyicha jami" in cells.values() and "Toʻlovlar soni: 7" in cells.values()
    assert uz.headers["content-disposition"] == "attachment; filename=\"Tolovlar_jurnali_2026-oktabr.xlsx\"; filename*=UTF-8''To%CA%BBlovlar_jurnali_2026-oktabr.xlsx"
    assert 'filename="Журнал' not in ru.headers["content-disposition"] and ru.headers["content-disposition"].startswith('attachment; filename="Zhurnal_oplat_oktyabr-2026.xlsx"')


def test_the_journal_in_uzbek_as_csv_has_the_same_rows_and_figures(world, fixed_today, uz_words):
    """Hand: the csv has the title lines, an empty line, the header, the rows; the BOM and the semicolon are what they were; a figure and a date are the same text in both languages."""
    income2_world(world)
    ru, uz = both(world, {**FULL, "format": "csv"})
    assert uz.content.startswith("\ufeff".encode()) and ru.content.startswith("\ufeff".encode())
    a, b = rows_of(ru), rows_of(uz)
    assert len(a) == len(b) and [len(x) for x in a] == [len(x) for x in b]
    assert b[0] == ["Toʻlovlar jurnali — N13 org"] and b[1] == ["21.10.2026 holatiga koʻra · Davr: Oktabr 2026"]
    assert b[2] == ["Toʻlovlar soni: 7 · Toʻlangan: 3 450 000 · Bekor qilinganlar: 1 · Tuzatilganlar: 1"]            # the csv of «with_replaced» holds the replaced version too and b[3] == []
    assert b[4] == ["Kvitansiya №", "Sana", "Oʻquvchi", "Oʻquvchi ID", "Guruh", "Oʻqituvchi", "Toʻlangan", "Usul", "Kim kiritdi", "Kiritilgan", "Holat", "Izoh", "Tafsilotlar"]
    for ra, rb in zip(a[5:], b[5:]):
        assert [ra[i] for i in (0, 1, 2, 3, 4, 5, 6, 8, 9, 11)] == [rb[i] for i in (0, 1, 2, 3, 4, 5, 6, 8, 9, 11)]        # numbers, dates, people: the same cells
    names = people_words(world, *PEOPLE)
    left = []
    for row in b:
        for cell in row:
            rest = cell
            for name in sorted(names, key=len, reverse=True):
                rest = rest.replace(name, "")
            if CYR.search(rest):
                left.append(cell)
    assert left == []
    assert any(r[7] == "Naqd" and r[10] == "Amalda" for r in b[5:]) and any(r[10] == "Bekor qilingan" and r[12].startswith("bekor qilingan 20.10 · ") for r in b[5:])
    assert any(r[11] == "'=SUM(A1)" for r in b[5:]) and any(r[11] == "'=SUM(A1)" for r in a[5:])                       # the note of a person never runs as a formula, in both


def test_the_filters_of_the_journal_are_said_in_uzbek_in_the_csv_and_the_xlsx(world, fixed_today, uz_words):
    """Hand: the cash payments of the group B, of the teacher Maria Kim, entered by the owner, found by «алиев», with the part «current» - one payment of 150 000 (21.10).  The line of the filters is the words of the
    server joined by « · » with the names as typed; the third line says the sum of the kind."""
    seeded = income2_world(world)
    params = {**OCT, "method": "cash", "q": "алиев", "kind": "current", "teacher_id": str(world.teacher2.id), "created_by": str(world.owner.id), "group_id": str(seeded["groups"]["B"].id)}
    ru, uz = both(world, {**params, "format": "csv"})
    rows = rows_of(uz)
    assert rows[1] == ["21.10.2026 holatiga koʻra · Davr: Oktabr 2026 · Usul: Naqd · Guruh: Английский 7Б · Oʻqituvchi: Мария Ким · Kim kiritdi: Азиз Хакимов · Qidiruv: «алиев» · "
                       "Faqat tarkibida shu qism bor toʻlovlar: joriy davr uchun"]
    assert rows[2] == ["Toʻlovlar soni: 1 · Toʻlangan: 150 000 · Summa «joriy davr uchun»: 150 000"]
    xru, xuz = both(world, {**params, "format": "xlsx"})
    assert left_russian(xuz.content, people_words(world, "алиев", *PEOPLE)) == []
    same_figures(xru.content, xuz.content)
    cells = dict(cells_of(xuz.content))
    assert cells["Toʻlovlar jurnali!A2"] == rows[1][0] and cells["Toʻlovlar jurnali!A3"] == rows[2][0]


def test_an_empty_period_and_a_range_of_days_in_uzbek(world, fixed_today, uz_words):
    """Hand: no payment between 01.10 and 15.11 with the status «replaced» (a replaced version is never a row): the band says so; the name of a range is the two days."""
    income2_world(world)
    ru, uz = both(world, {"from": "2026-10-01", "to": "2026-11-15", "format": "xlsx", "status": "replaced"})
    assert left_russian(uz.content, people_words(world)) == []
    same_figures(ru.content, uz.content)
    cells = dict(cells_of(uz.content))
    assert cells["Toʻlovlar jurnali!A6"] == "Bu davrda toʻlovlar yoʻq"
    assert cells["Toʻlovlar jurnali!A2"].endswith("Faqat tuzatilganlari (almashtirilgan versiyalar faylga chiqarilmaydi — ularning tarixi «tafsilotlar» ustunida)")
    assert uz.headers["content-disposition"].startswith('attachment; filename="Tolovlar_jurnali_01.10-15.11.2026.xlsx"')


def test_a_russian_request_and_a_server_without_the_texts_get_the_russian_file(world, fixed_today, uz_words, monkeypatch):
    """The header says Uzbek and the texts are switched off: the file is Russian, cell by cell as the Russian request's."""
    income2_world(world)
    ru = owner(world).get(URL, params={**FULL, "format": "xlsx"})
    c = uzbek(owner(world))
    monkeypatch.setenv("ALGO_UZ_TEXTS", "0")
    off = c.get(URL, params={**FULL, "format": "xlsx"})
    assert dict(cells_of(off.content)) == dict(cells_of(ru.content)) and off.headers["content-disposition"] == ru.headers["content-disposition"]
