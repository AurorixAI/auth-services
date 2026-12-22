"""UZ-С4 В2 / В3 (the two small findings of the review of «Остатки»), through the routes of the product:

В2 (money): a column the file lost is still a refusal when ALGO holds a value in it and the row says nothing new; a row that ITSELF says the new value (a filled «Осталось уроков» in place of a lost «Оплачено до»,
«Без остатка» = «ha») is not a loss; a filled «Осталось уроков» does NOT excuse a lost «Долг»; a centre with a date / a debt in the base loses nothing.
В3: a column with data that nobody reads («Долг» instead of «Долг, сум») is a note of the file, the same code and words as in the import of students."""
import pytest

from tests.uz_e2e import needs_uz

from tests.test_uz_p5_openings_pg import (  # noqa: F401
    BASE, XLSX, D, apply, centre, enrolled, export, fixed_today, give_group_price, live_openings, person, pg_session, row_of, saved, settings_block, sheet, three, upload, world,
)
from tests.test_uz_p5_openings_pg import pytestmark as _pm

pytestmark = [*_pm, pytest.mark.time_limit(300)] if isinstance(_pm, list) else [_pm, pytest.mark.time_limit(300)]


def without(data, key):
    wb, ws, col, _first = sheet(data)
    ws.delete_cols(col[key])
    return saved(wb)


def upload_shown(w, data, lang):
    """The preview as the real application answers it: the layer of the texts (UzOutgoing) is in front for an Uzbek person."""
    from tests.pg_world import make_client
    from tests.uz_e2e import uz_client

    c = make_client(w, user=w.owner)
    c = uz_client(c) if lang == "uz" else c
    r = c.post(f"{BASE}/import/preview", files={"file": ("ostatki.xlsx", data, XLSX)})
    assert r.status_code == 200, r.text[:300]
    return r.json()


def refused(w, data, lang="uz"):
    r = person(w, lang).post(f"{BASE}/import/preview", files={"file": ("x.xlsx", data, XLSX)})
    return r


def lessons_world(world):
    world.group.schedule = [{"id": f"d{d}", "dayOfWeek": d, "startTime": "10:00", "endTime": "11:00", "format": "offline"} for d in (1, 3, 5)]
    world.db.commit()
    settings_block(world, accounting_start_date="2026-11-01", period_mode="lessons", lessons_per_payment=8)
    give_group_price(world.db, world.group, 1_200_000, valid_from=D(2026, 1, 1))
    return [enrolled(world, D(2026, 9, 1), s) for s in world.students[:2]]


def test_b2_a_centre_by_lessons_deletes_the_date_and_fills_the_lessons_in_every_row_and_nothing_is_lost(world, fixed_today):
    a, b = lessons_world(world)
    apply(world, [dict(membership_id=str(m.id), version="-", lessons_left=5) for m in (a, b)])
    assert all(o.paid_until for o in live_openings(world))                    # the base holds a date (the lessons are turned into the day)
    for lang in ("ru", "uz"):
        wb, ws, col, _first = sheet(export(world, lang))
        assert "paid" in col and "lessons" in col
        ws.delete_cols(col["paid"])
        wb2, ws2, col2, _f = sheet(saved(wb))
        for m in (a, b):
            ws2.cell(row_of(ws2, m), col2["lessons"]).value = 5
        pv = upload(world, saved(wb2), lang)
        assert pv["ok"] and pv["file"]["errors"] == 0 and pv["file"]["rows_read"] == 3, (lang, pv["file"])           # before: 422 COLUMN_MISSING, the rows say their new value themselves
    # one row says nothing (its lessons cell is empty): the date of THAT row would be lost, the file is refused as before
    wb, ws, col, _first = sheet(export(world, "uz"))
    ws.delete_cols(col["paid"])
    wb2, ws2, col2, _f = sheet(saved(wb))
    ws2.cell(row_of(ws2, a), col2["lessons"]).value = 5
    ws2.cell(row_of(ws2, b), col2["lessons"]).value = None
    r = refused(world, saved(wb2))
    assert r.status_code == 422 and r.json()["detail"]["code"] == "COLUMN_MISSING" and "(их 1)" in r.json()["detail"]["message"], r.text
    assert len(live_openings(world)) == 2                                     # a preview writes nothing


def test_b2_a_filled_lessons_do_not_excuse_a_lost_debt_and_ha_does(world, fixed_today):
    a, b, c = three(world)                                                    # b: a debt of 450 000
    data = without(export(world, "uz"), "debt")
    assert refused(world, data).status_code == 422                            # nothing says what becomes of the debt of b
    wb, ws, col, _first = sheet(data)
    ws.cell(row_of(ws, b), col["debt_on"]).value = None
    ws.cell(row_of(ws, b), col["none"]).value = "ha"                          # the row itself says «no balance»: the debt is removed on purpose
    pv = upload(world, saved(wb), "uz")
    assert pv["ok"] and pv["file"]["errors"] == 0 and [(i["membership_id"], i["paid_until"], i["debt_amount"]) for i in pv["batch_items"]] == [(str(b.id), "2026-10-31", None)]      # «reviewed, nothing owed»: the day before the start, no debt
    assert len(live_openings(world)) == 2                                     # a preview writes nothing: the debt of b is still in the base


def test_b2_the_centre_with_a_date_and_a_debt_loses_nothing_when_the_columns_are_there(world, fixed_today):
    a, b, c = three(world)
    for lang in ("ru", "uz"):
        pv = upload(world, export(world, lang), lang)
        assert pv["ok"] and pv["batch_items"] == [] and pv["file"]["notes"] == []        # the file as it was exported: no change, no note
    assert len(live_openings(world)) == 2


@needs_uz
def test_b3_a_column_with_data_that_nobody_reads_is_a_note_of_the_file_with_the_code_of_the_import(world, fixed_today):
    centre(world)
    a, b, c = (enrolled(world, D(2026, 9, 1), s) for s in world.students)         # a centre without debts: nothing to lose, so the file is accepted - and the sums in «Долг» would be lost silently
    for lang, head, name in (("uz", "Qarz", "Qarz, soʻm"), ("ru", "Долг", "Долг, сум")):
        wb, ws, col, first = sheet(export(world, lang))
        ws.cell(first - 1, col["debt"]).value = head                              # the person shortened the header: «Долг» is not «Долг, сум»
        ws.cell(row_of(ws, b), col["debt"]).value = 300_000
        pv = upload_shown(world, saved(wb), lang)
        notes = pv["file"]["notes"]
        assert len(notes) == 1 and notes[0]["code"] == "COLUMN_UNKNOWN" and f"«{head}»" in notes[0]["message"] and pv["batch_items"] == [], (lang, notes)
        assert (lang == "uz") == (not any("\u0400" <= ch <= "\u04ff" for ch in notes[0]["message"].replace(head, "")))
    # the same words as the import of students (one function writes both)
    from src.auth import excel_names as en

    assert notes[0]["message"] == en.unknown_column_text("Долг", notes[0]["message"].split("(")[1].split(")")[0])


@needs_uz
def test_the_refusal_that_asks_for_a_reason_says_so_itself_in_both_languages(world, fixed_today):
    """UZ-С4: `reasonAsked` on 422 REASON_REQUIRED of the batch: its words ask for the reason, the screen does not add «Укажите причину ниже» and does not read the words to know it."""
    import os
    import uuid

    from tests.pg_world import make_client
    from tests.test_opening_bulk_pg import it, preview, seed_payment
    from tests.uz_e2e import uz_client

    centre(world)
    a, c = enrolled(world, D(2026, 9, 1), world.students[0]), enrolled(world, D(2026, 9, 1), world.students[2])
    seed_payment(world, c, 100_000, D(2026, 10, 5))
    items = [it(world, a, paid_until="2026-11-30"), it(world, c, paid_until="2026-12-15")]
    pv = preview(world, items)
    got = {}
    for lang in ("ru", "uz"):
        client = make_client(world, user=world.owner)
        client = uz_client(client) if lang == "uz" else client
        r = client.post(f"{BASE}/batch", json={"items": items, "idempotency_key": str(uuid.uuid4()), "digest": pv["digest"]})
        assert r.status_code == 422, r.text
        got[lang] = r.json()["detail"]
        folder = os.environ.get("C4_DUMP")
        if folder:
            import json

            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, f"reason_required.{lang}.json"), "w", encoding="utf-8") as f:
                json.dump(r.json(), f, ensure_ascii=False, indent=1)
    assert got["ru"]["code"] == got["uz"]["code"] == "REASON_REQUIRED" and got["ru"]["reasonAsked"] is True and got["uz"]["reasonAsked"] is True
    assert "укажите причину" in got["ru"]["message"] and not any("\u0400" <= ch <= "\u04ff" for ch in got["uz"]["message"])
