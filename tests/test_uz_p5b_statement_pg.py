"""UZ-П5-Б, work 3: the statement of a student in Uzbek, as xlsx and as csv."""
import csv
import io

import pytest

from tests.income2_helpers import income2_world
from tests.ops_helpers import clock  # noqa: F401
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, owner  # noqa: F401
from tests.uz_e2e import needs_uz, uz_dictionary  # noqa: F401
from tests.uz_p5b_worlds import CYR, ask_with, cells_of, left_russian, people_words, same_figures, uz_words, uzbek  # noqa: F401

pytestmark = [needs_pg, needs_uz, pytest.mark.time_limit(300)]
PEOPLE = ("=SUM(A1)", "Исправлено", "Ошибочный ввод", "Болезнь", "Переплата")


def both(world, member, params):
    return ask_with(owner(world), uzbek(owner(world)), f"{API}/org/memberships/{member.id}/statement/export", params)


def both_csv_xlsx(world, member, params):
    return {fmt: both(world, member, {"format": fmt, **params}) for fmt in ("xlsx", "csv")}


def rows_of(response):
    return list(csv.reader(io.StringIO(response.text.lstrip("\ufeff")), delimiter=";"))


def cyrillic_left(response, names):
    """The cells of an Uzbek csv that still have Cyrillic once the words of the people are taken away."""
    left = []
    for row in rows_of(response):
        for cell in row:
            rest = cell
            for name in sorted(names, key=len, reverse=True):
                rest = rest.replace(name, "")
            if CYR.search(rest):
                left.append(cell)
    return left


@pytest.mark.parametrize("key", ["a1", "a2", "a3", "b2", "c1"])
@pytest.mark.parametrize("params", [{}, {"from": "2026-10-01", "to": "2026-10-31"}, {"from": "2026-09-01", "to": "2026-10-15"}, {"include_voided": "true"}], ids=["whole", "month", "range", "voided"])
def test_every_student_of_the_centre_in_every_view_of_the_statement_has_no_russian_word_left(world, fixed_today, uz_words, key, params):
    """Hand: five students (payments, a cancelled payment, a correction, a write-off, a refund, an advance); the whole account, a month, a range of days and with the cancelled records, as xlsx and as csv:
    in the Uzbek file only the words of people are Russian, and the figures and the dates are those of the Russian file."""
    seeded = income2_world(world)
    files = both_csv_xlsx(world, seeded["memberships"][key], params)
    names = people_words(world, *PEOPLE)
    ru, uz = files["xlsx"]
    assert left_russian(uz.content, names) == []
    same_figures(ru.content, uz.content)
    ru, uz = files["csv"]
    assert cyrillic_left(uz, names) == []
    a, b = rows_of(ru), rows_of(uz)
    assert [len(r) for r in a] == [len(r) for r in b]
    for ra, rb in zip(a[6:], b[6:]):
        assert [ra[i] for i in (0, 1, 3, 4, 5)] == [rb[i] for i in (0, 1, 3, 4, 5)]                    # the number, the date and the three money columns


def test_the_statement_of_a_student_with_a_debt_and_a_cancelled_payment_in_uzbek(world, fixed_today, uz_words):
    """Hand (21.10.2026, price 300 000 a month, September paid 300 000, October paid 150 000, a payment of 777 000 cancelled): the debt is 150 000; the file says so in the words of the page."""
    seeded = income2_world(world)
    ru, uz = both(world, seeded["memberships"]["b2"], {"format": "xlsx", "include_voided": "true"})
    cells = dict(cells_of(uz.content))
    s = "Koʻchirma"
    assert uz.headers["content-disposition"].startswith('attachment; filename="Kochirma_Aliev_Timur_21.10.2026.xlsx"')
    assert cells[f"{s}!A1"] == "Koʻchirma — Алиев Тимур · ID INC-005 · Английский 7Б · Мария Ким"
    assert cells[f"{s}!A2"] == "21.10.2026 holatiga · Toʻlovlar hisobi 01.09.2026 dan yuritiladi · Davr: Barcha oylar"
    assert cells[f"{s}!A3"] == "Oʻqish haqi: 600 000 · Toʻlangan: 450 000 · Qoldiq: Qarz 150 000 soʻm"
    assert [cells[f"{s}!{c}5"] for c in "ABCDEF"] == ["Sana", "Amal", "Oʻqish haqi", "Toʻlangan", "Qoldiq", "Tafsilotlar"]
    assert cells[f"{s}!B8"] == "Toʻlov № 2 · naqd · kiritdi: Нодира Саидова" and cells[f"{s}!F8"] == "sentabr uchun — 300 000 (sentabr toʻlangan)"
    assert cells[f"{s}!E10"] == "Qarz 150 000 soʻm · muddati 05.10 edi" and cells[f"{s}!F11"].startswith("izoh: =SUM(A1)")
    assert "Jami" in cells.values() and cells[f"{s}!A14"] == "Bekor qilingan yozuvlar" and cells[f"{s}!F15"] == "Bekor qilingan: Ошибочный ввод · Нодира Саидова"
    rows = rows_of(uz_csv := both(world, seeded["memberships"]["b2"], {"format": "csv", "include_voided": "true"})[1])
    assert rows[0] == ["Koʻchirma", "Алиев Тимур · Английский 7Б", "21.10.2026 holatiga"] and rows[3] == ["Qoldiq", "Qarz 150 000 soʻm"]
    assert rows[5] == ["№", "Sana", "Amal", "Oʻqish haqi", "Toʻlangan / qarz kechirilgan", "Qaytarilgan / boshqa guruhlarga oʻtgan pul", "Qoldiq", "Tafsilotlar"]
    assert rows[7][7] == "usul: Naqd | Joriy davr uchun (01.09–30.09): 300 000" and rows[-1][7] == "usul: Naqd | BEKOR QILINGAN: Ошибочный ввод"


def test_the_range_the_month_and_the_refund_in_uzbek(world, fixed_today, uz_words):
    """Hand: Bek (price 500 000: 300 000 + 200 000 paid for September, 100 000 for October, 100 000 forgiven for the reason «Болезнь»): the month view says «Davr uchun» for the sums of October (500 000 asked, 300 000 paid,
    100 000 forgiven) and «Butun hisob boʻyicha» for the whole account (debt 300 000); Dana's refund and her advance (150 000 paid ahead for November) are in the words of the page."""
    seeded = income2_world(world)
    ru, uz = both(world, seeded["memberships"]["a2"], {"format": "xlsx", "from": "2026-10-01", "to": "2026-10-31"})
    cells = dict(cells_of(uz.content))
    assert cells["Koʻchirma!A3"] == ("Davr uchun: Oʻqish haqi 500 000 · Toʻlangan 300 000 · Qarz kechirildi 100 000. "
                                     "Butun hisob boʻyicha: Oʻqish haqi: 1 000 000 · Toʻlangan: 600 000 · Qarz kechirildi: 100 000 · Qoldiq: Qarz 300 000 soʻm")
    assert cells["Koʻchirma!B9"] == "Qarz kechirildi: 100 000 soʻm — sabab: Болезнь · Азиз Хакимов" and uz.headers["content-disposition"].startswith('attachment; filename="Kochirma_Yusupov_Bek_2026-oktabr.xlsx"')
    ru, uz = both(world, seeded["memberships"]["a3"], {"format": "xlsx"})
    cells = dict(cells_of(uz.content))
    assert cells["Koʻchirma!A3"] == "Oʻqish haqi: 1 000 000 · Toʻlangan: 1 250 000 · Qaytarildi: 100 000 · Qoldiq: Oldindan toʻlov 150 000"
    assert cells["Koʻchirma!B10"] == "Toʻlov № 7 · Click · kiritdi: Азиз Хакимов" and cells["Koʻchirma!B11"] == "Oldindan toʻlovni qaytarish — naqd · Азиз Хакимов"
    assert cells["Koʻchirma!G10"] == "sentabr uchun — 500 000 (sentabr toʻlangan)\noktabr uchun — 500 000 (oktabr toʻlangan)\nnoyabr uchun oldindan toʻlov — 150 000"
    assert cells["Koʻchirma!A14"] == "Keyingi davrlar (hali boshlanmagan)" and cells["Koʻchirma!A15"] == "01.11–30.11 — toʻlangan: 150 000 / 500 000 soʻm"
    ru, uz = both(world, seeded["memberships"]["a1"], {"format": "xlsx", "from": "2026-09-01", "to": "2026-10-15"})
    assert uz.headers["content-disposition"].startswith('attachment; filename="Kochirma_Karimova_Aliya_01.09.2026-15.10.2026.xlsx"')
    ru, uz = both(world, seeded["memberships"]["a1"], {"format": "xlsx"})
    assert uz.headers["content-disposition"].startswith('attachment; filename="Kochirma_Karimova_Aliya_21.10.2026.xlsx"')


def left_russian_cells(content, names):
    import re
    res = []
    for where, text in cells_of(content):
        rest = text
        for name in sorted(names, key=len, reverse=True):
            rest = re.sub(r"(?<!\w)" + re.escape(name) + r"(?!\w)", "", rest)
        if CYR.search(rest):
            res.append((where, text[:150]))
    return res


# ---------------------------------------------------------------------------------------------------------- the worlds of the lessons: a recalculation, a stay cut by a leaving, a transfer, a forecast


def lesson_world_both(w, member, params):
    from tests.ops_helpers import client

    return ask_with(client(w, "owner"), uzbek(client(w, "owner")), f"{API}/org/memberships/{member.id}/statement/export", params)


def screen_titles(w, member):
    """The words of the page in Uzbek: the titles of the rows of the statement the screen draws (the same request, the same person)."""
    from tests.ops_helpers import client

    d = uzbek(client(w, "owner")).get(f"{API}/org/memberships/{member.id}/statement").json()
    return [r["title"] for r in d["rows"] if r["title"] and r["type"] in ("recalc", "transfer_in", "transfer_out")]          # the other rows the file tells in the words of its own (the Russian file does too)


def check_pair(w, member, names, params=None):
    out = {}
    for fmt in ("xlsx", "csv"):
        ru, uz = lesson_world_both(w, member, {"format": fmt, **(params or {})})
        if fmt == "xlsx":
            assert left_russian(uz.content, names) == []
            same_figures(ru.content, uz.content)
            cells = [t for _, t in cells_of(uz.content)]
            for title in screen_titles(w, member):                      # the file says what the page says (rule 143: the words are the server's)
                assert any(title == c or title in c for c in cells), (title, cells[:40])
        else:
            assert cyrillic_left(uz, names) == []
        out[fmt] = uz
    return out


def test_a_recalculation_for_a_lesson_the_centre_cancelled_in_uzbek(pg_session, clock, uz_words):
    """Hand (PAY-F): the student of the own month pays 600 000, the centre cancels the lesson of 21.10: 46 000 are taken off the next payment, a row «Qayta hisob-kitob» with its own column."""
    from tests.payf_helpers import build_org, cancel
    from tests.test_payf_recalc_pg import month_world

    w = build_org(pg_session)
    g, s, m = month_world(w, clock)
    cancel(w, g, "lesson-wed", "2026-10-21")
    files = check_pair(w, m, people_words(w))
    cells = [t for _, t in cells_of(files["xlsx"].content)]
    assert "Qayta hisob-kitob" in cells and any(c.startswith("Qayta hisob-kitob:") for c in cells)


def test_a_stay_cut_by_a_leaving_and_the_two_sides_of_a_transfer_in_uzbek(pg_session, clock, uz_words):
    """Hand (TRANSFER-PRORATION): A -> B on Wed 02.12 08:43: the period of A is cut (9 of 13 lessons = 485 000, 215 000 go with the student); the old group says the cut period and the money that went, the new one the money that came."""
    from tests.payf_helpers import build_org
    from tests.test_transfer_proration_pg import member, transfer, world3

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock)
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    clock.set("2026-12-04 12:00")
    names = people_words(w)
    old = check_pair(w, ma, names)
    new = check_pair(w, member(w, s, b), names)
    assert len([t for t in screen_titles(w, ma)]) == 1 and len([t for t in screen_titles(w, member(w, s, b))]) == 1          # a side of the transfer is ONE row of the page, and the file has it (``check_pair``)
    assert old["xlsx"].content and new["xlsx"].content


def test_a_leaving_in_the_middle_of_a_period_in_uzbek(pg_session, clock, uz_words):
    """Hand: A leaves on Wed 02.12 08:43: 9 of 13 lessons = 485 000, the page says «Стоимость 11.11–02.12» / «за 9 уроков из 13 · цена периода 700 000»; the file says it in Uzbek."""
    from tests.payf_helpers import build_org
    from tests.test_transfer_proration_pg import leave, world3

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock)
    clock.set("2026-12-02 08:43")
    leave(w, s, a)
    check_pair(w, ma, people_words(w))


def test_the_forecast_and_the_periods_to_come_in_uzbek(world, fixed_today, uz_words):
    """Hand (PAY-TAILS Б1.4): a student added on 21.11 to a group whose first lesson is on 24.11: one line «Prognoz» below the totals (no debt yet)."""
    from tests.test_pay_tails_upcoming_pg import add, fresh_student, membership, world_om

    g = world_om(world, fixed_today)
    s = fresh_student(world, "Файл")
    add(world, s, group=g, mode="add")
    m = membership(world, s, g)
    ru, uz = both(world, m, {"format": "xlsx"})
    assert left_russian(uz.content, people_words(world, "Файл")) == []
    same_figures(ru.content, uz.content)
    cells = [t for _, t in cells_of(uz.content)]
    assert "Prognoz" in cells
