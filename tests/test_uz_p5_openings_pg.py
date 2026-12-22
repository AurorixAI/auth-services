"""UZ-P5 (ALGO-113): «Остатки на начало» there and back in two languages, through the routes of the product (PostgreSQL).

The same data in a Russian and in an Uzbek file gives ONE plan; a Russian file is read by an Uzbek owner and the other way round; a column the file lost is not an empty cell
(LESSONS 340); the words «ha» / «yoʻq»; the date of a debt that the file does not mention; «Jami» is skipped; a centre that pays by lessons. The language of the person is the header ``X-Lang``
with the switch of the texts on; the Uzbek file is written by the product itself (the export), edited by name and uploaded."""
import io
from datetime import datetime

import pytest
from openpyxl import load_workbook

from src.auth import openings_excel as ox
from src.core.request_lang import RequestLanguage

from tests import uz_p5_books as bk
from tests.pg_world import give_group_price, make_client
from tests.test_opening_bulk_pg import BASE, XLSX, apply, centre, enrolled, live_openings, membership, stay  # noqa: F401
from tests.test_opening_bulk_pg import pytestmark as _pm  # noqa: F401
from tests.test_pay2_api_pg import D, fixed_today, settings_block  # noqa: F401
from tests.pg_world import pg_session, world  # noqa: F401  (fixtures)
from tests.test_payment_carry_over_pg import engine  # noqa: F401

pytestmark = [_pm, pytest.mark.time_limit(300)] if not isinstance(_pm, list) else [*_pm, pytest.mark.time_limit(300)]


@pytest.fixture(autouse=True)
def texts_on(monkeypatch):
    monkeypatch.setenv("ALGO_UZ_TEXTS", "1")


def person(w, lang):
    c = make_client(w, user=w.owner)
    c.app.add_middleware(RequestLanguage)
    c.headers.update({"X-Lang": lang})
    return c


def export(w, lang, **params):
    r = person(w, lang).get(f"{BASE}/export", params=params)
    assert r.status_code == 200, r.text[:300]
    return r.content


def upload(w, data, lang, expect=200):
    r = person(w, lang).post(f"{BASE}/import/preview", files={"file": ("ostatki.xlsx", data, XLSX)})
    assert r.status_code == expect, r.text[:500]
    return r.json()


def sheet(data):
    """``(workbook, sheet, {key: column}, first row)`` of a file of either language: the columns are found by their NAME (the Russian or the Uzbek one of the spec), never by a position."""
    wb = load_workbook(io.BytesIO(data))
    ws = wb["Остатки"] if "Остатки" in wb.sheetnames else wb["Qoldiqlar"]
    names = {}
    for key, ru in ox.COLUMN_HEADERS.items():
        names[ru], names[bk.fold(bk.UZ[ru])] = key, key
    head = next(r for r in range(1, 30) if ws.cell(r, 1).value in ("Фамилия*", "Familiya*"))
    ws.COL = {names[bk.fold(ws.cell(head, c).value)]: c for c in range(1, ws.max_column + 1) if bk.fold(ws.cell(head, c).value) in names}
    return wb, ws, ws.COL, head + 1


def row_of(ws, m):
    return next(r for r in range(1, ws.max_row + 1) if ws.cell(r, ws.COL["membership"]).value == str(m.id))


def saved(wb):
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def three(world):
    """The centre of the spec's example: a has «paid until», b a debt of 450 000 on 31.10.2026, c nothing."""
    centre(world)
    a, b, c = (enrolled(world, D(2026, 9, 1), s) for s in world.students)
    apply(world, [dict(membership_id=str(a.id), version="-", paid_until="2026-11-30"), dict(membership_id=str(b.id), version="-", debt_amount=450_000, debt_on="2026-10-31")])
    return a, b, c


def edit_debt(data, m, value):
    wb, ws, col, _first = sheet(data)
    ws.cell(row_of(ws, m), col["debt"]).value = value
    return saved(wb)


@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_3_an_uzbek_file_edited_by_one_sum_is_one_change_and_the_russian_file_gives_the_same_items(world, fixed_today, lang):
    a, b, c = three(world)
    uz, ru = export(world, "uz"), export(world, "ru")
    _wb, ws, col, first = sheet(uz)
    assert ws.title == "Qoldiqlar" and ws.cell(first + 3, 1).value == "Jami" and sheet(ru)[1].title == "Остатки"
    assert [ws.cell(first - 1, k).value for k in range(1, 9)] == ["Familiya*", "Ism*", "Sinf (1-11)*", "Guruh*", "Qaysi kungacha toʻlangan (sana)", "Qarz, soʻm", "Qarz sanasi", "Qoldiq yoʻq (ha)"]
    for data in (uz, ru):                                             # nothing edited: nothing changes, the total row is not a student
        pv = upload(world, data, lang)
        assert pv["ok"] and pv["batch_items"] == [] and pv["file"]["rows_read"] == 3 and pv["file"]["unchanged"] == 3 and pv["file"]["errors"] == 0
    got = [upload(world, edit_debt(data, b, 300_000), lang) for data in (uz, ru)]
    for pv in got:
        assert pv["file"]["changed"] == 1 and pv["file"]["unchanged"] == 2 and [i["membership_id"] for i in pv["batch_items"]] == [str(b.id)]
        assert pv["batch_items"][0]["debt_amount"] == 300_000 and pv["batch_items"][0]["debt_on"] == "2026-10-31" and pv["rows"][-1]["status"] in ("noop", "ok")
    assert got[0] == got[1]                                           # the same items, the same plan, the same digest, whatever the language of the file
    assert len(live_openings(world)) == 2                             # a preview writes nothing


def test_4_a_russian_file_is_read_by_an_uzbek_owner_and_the_other_way_round_with_one_plan(world, fixed_today):
    a, b, c = three(world)
    ru, uz = edit_debt(export(world, "ru"), b, 300_000), edit_debt(export(world, "uz"), b, 300_000)
    handmade = bk.translate(ru)                                      # an Uzbek file by the spec's table (not by our writer)
    assert sheet(handmade)[1].title == "Qoldiqlar" and upload(world, handmade, "ru") == upload(world, ru, "ru")
    for lang in ("ru", "uz"):
        assert upload(world, ru, lang) == upload(world, uz, lang), lang
    assert upload(world, ru, "uz")["batch_items"] == upload(world, uz, "ru")["batch_items"] != []


def test_1_a_formula_without_a_value_in_an_uzbek_file_is_an_error_of_the_row_never_the_removal_of_the_debt(world, fixed_today):
    a, b, c = three(world)
    wb, ws, col, _first = sheet(export(world, "uz"))
    ws.cell(row_of(ws, b), col["debt"]).value = "=SUM(1,449999)"               # no cached value: the file was never opened by Excel
    pv = upload(world, saved(wb), "uz")
    by = {r["membership_id"]: r for r in pv["rows"]}
    assert by[str(b.id)]["status"] == "error" and by[str(b.id)]["code"] == "FORMULA" and pv["batch_items"] == [] and pv["file"]["changed"] == 0
    # a file that was made Uzbek by hand (every name of the spec in the file, the formula in a cell): the same answer - the second pass reads the SAME sheet by its real name
    handmade = bk.translate(export(world, "ru"))
    wb, ws, col, _first = sheet(handmade)
    assert ws.title == "Qoldiqlar"
    ws.cell(row_of(ws, b), col["debt"]).value = "=SUM(1,449999)"
    pv = upload(world, saved(wb), "ru")
    assert {r["membership_id"]: r["code"] for r in pv["rows"]}[str(b.id)] == "FORMULA" and pv["batch_items"] == []
    # the same cells emptied (a person erased the debt and its date) are the removal of it - the row says so
    wb, ws, col, _first = sheet(export(world, "uz"))
    ws.cell(row_of(ws, b), col["debt"]).value = ws.cell(row_of(ws, b), col["debt_on"]).value = None
    pv = upload(world, saved(wb), "uz")
    assert [i["clear"] for i in pv["batch_items"]] == [True]


def test_8_a_lost_column_refuses_the_file_when_algo_holds_a_value_in_it_and_accepts_it_when_there_is_nothing_to_lose(world, fixed_today):
    a, b, c = three(world)

    def without(data, key):
        wb, ws, col, _first = sheet(data)
        ws.delete_cols(col[key])
        return saved(wb)

    for lang, data, name in (("uz", export(world, "uz"), "Qarz, soʻm"), ("ru", export(world, "ru"), "Долг, сум")):
        r = person(world, lang).post(f"{BASE}/import/preview", files={"file": ("x.xlsx", without(data, "debt"), XLSX)})
        body = r.json()["detail"]
        assert r.status_code == 422 and body["code"] == "COLUMN_MISSING" and f"«{name}»" in body["message"] and "(их 1)" in body["message"], body
        assert upload(world, data, lang)["ok"]                                                # the whole file is fine
    r = person(world, "uz").post(f"{BASE}/import/preview", files={"file": ("x.xlsx", without(export(world, "uz"), "paid"), XLSX)})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "COLUMN_MISSING" and "«Qaysi kungacha toʻlangan (sana)»" in r.json()["detail"]["message"]
    # nothing to lose: ALGO holds no debt in the file's students -> a file without the column is read as before
    from tests.test_opening_bulk_pg import ver

    apply(world, [dict(membership_id=str(b.id), version=ver(world, b), clear=True)])
    pv = upload(world, without(export(world, "uz"), "debt"), "uz")
    assert pv["ok"] and pv["file"]["errors"] == 0 and pv["file"]["rows_read"] == 3
    assert upload(world, without(export(world, "uz"), "debt_on"), "uz")["ok"]


@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_8_no_column_of_the_date_of_the_debt_keeps_the_date_algo_holds_and_an_empty_cell_resets_it(world, fixed_today, lang):
    centre(world)                                                   # the accounting starts 01.11.2026
    a, b, c = (enrolled(world, D(2026, 9, 1), s) for s in world.students)
    apply(world, [dict(membership_id=str(b.id), version="-", debt_amount=450_000, debt_on="2026-08-15")])
    data = export(world, lang)
    wb, ws, col, _first = sheet(data)
    ws.delete_cols(col["debt_on"])
    pv = upload(world, saved(wb), lang)
    assert pv["ok"] and pv["batch_items"] == [] and pv["file"]["changed"] == 0 and pv["file"]["unchanged"] == 3, pv["file"]       # 450 000 on 15.08: the file says nothing about the date -> no change (it used to be «move to 31.10»)
    wb, ws, col, _first = sheet(data)
    ws.cell(row_of(ws, b), col["debt_on"]).value = None
    pv = upload(world, saved(wb), lang)
    assert pv["file"]["changed"] == 1 and pv["batch_items"][0]["debt_on"] is None             # the column is there and the cell is empty: the day by default (as it was)
    wb, ws, col, _first = sheet(data)
    ws.cell(row_of(ws, b), col["debt_on"]).value = datetime(2026, 9, 1)
    assert upload(world, saved(wb), lang)["batch_items"][0]["debt_on"] == "2026-09-01"


def test_7_ha_is_yes_and_any_other_word_is_a_row_error_with_its_own_code(world, fixed_today):
    a, b, c = three(world)
    for word in ("ha", "Ha ", "ҲА", "xa"):
        wb, ws, col, _first = sheet(export(world, "uz"))
        ws.cell(row_of(ws, c), col["none"]).value = word
        pv = upload(world, saved(wb), "uz")
        assert pv["file"]["changed"] == 1 and pv["batch_items"] == [{"membership_id": str(c.id), "version": "-", "paid_until": "2026-10-31", "debt_amount": None, "debt_on": None,
                                                                    "lessons_left": None, "clear": False}], word
    for word in ("yoʻq", "нет", "no"):
        wb, ws, col, _first = sheet(export(world, "uz"))
        ws.cell(row_of(ws, c), col["none"]).value = word
        pv = upload(world, saved(wb), "uz")
        row = next(r for r in pv["rows"] if r["membership_id"] == str(c.id))
        assert row["status"] == "error" and row["code"] == "NONE_NOT_YES" and "«да»" in row["message"] and pv["batch_items"] == [], word
    wb, ws, col, _first = sheet(export(world, "uz"))
    ws.cell(row_of(ws, c), col["none"]).value = "ha"
    ws.cell(row_of(ws, c), col["debt"]).value = 5000                                          # «ha» together with a value is the conflict of the row, as before
    row = next(r for r in upload(world, saved(wb), "uz")["rows"] if r["membership_id"] == str(c.id))
    assert row["code"] == "ROW_CONFLICT"


def test_the_centre_that_pays_by_lessons_works_in_uzbek(world, fixed_today):
    world.group.schedule = [{"id": f"d{d}", "dayOfWeek": d, "startTime": "10:00", "endTime": "11:00", "format": "offline"} for d in (1, 3, 5)]
    world.db.commit()
    settings_block(world, accounting_start_date="2026-11-01", period_mode="lessons", lessons_per_payment=8)
    give_group_price(world.db, world.group, 1_200_000, valid_from=D(2026, 1, 1))
    a = enrolled(world, D(2026, 9, 1), world.students[0])
    gone = membership(world, world.students[1])
    stay(world, gone, D(2026, 3, 1), D(2026, 6, 30))
    wb, ws, col, _first = sheet(export(world, "uz", include_left=1))
    assert "lessons" in col and ws.cell(_first - 1, col["lessons"]).value == "Qolgan darslar (paket)"
    ws.cell(row_of(ws, a), col["lessons"]).value = 8
    pv = upload(world, saved(wb), "uz")
    (item,) = pv["batch_items"]
    assert item["lessons_left"] == 8 and item["membership_id"] == str(a.id)
    ru = upload(world, edit_lessons(export(world, "ru", include_left=1), a, 8), "ru")
    assert ru["batch_items"] == pv["batch_items"] and ru["file"] == pv["file"]


def edit_lessons(data, m, value):
    wb, ws, col, _first = sheet(data)
    ws.cell(row_of(ws, m), col["lessons"]).value = value
    return saved(wb)


def test_the_blue_total_row_and_the_hidden_ids_of_the_uzbek_export(world, fixed_today):
    three(world)
    wb, ws, col, first = sheet(export(world, "uz"))
    assert ws.cell(first + 3, 1).value == "Jami" and ws.cell(first + 3, col["debt"]).value == 450_000
    assert ws.column_dimensions[chr(64 + col["student"])].hidden and ws.column_dimensions[chr(64 + col["membership"])].hidden
