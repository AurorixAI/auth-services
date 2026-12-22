"""UZ-П5-Б, work 1: the payroll files in Uzbek (the month book and the sheet of a teacher).  A person asks for the file in Russian and in Uzbek in the SAME world (two clients of the same owner); the Uzbek one has no Cyrillic but
the words of people, the same numbers, dates and formats at the same addresses, and the phrases of the table ``twins_s2.md`` rows 87-126 (read by hand, written here as they are).  Run with ``ALGO_UZ_TEXTS=1``."""
import pytest

from tests.test_payroll_b1_answers_pg import two_months  # noqa: F401  (fixture)
from tests.payroll_b1_helpers import FRI, MON, ORG, WED, build, calc, choose, client, hold, save_sheet  # noqa: F401
from tests.pg_world import needs_pg, pg_session  # noqa: F401
from tests.ops_helpers import clock  # noqa: F401
from tests.uz_e2e import needs_uz, uz_dictionary  # noqa: F401
from tests.uz_p5b_worlds import NBSP, ask, cells_of, left_russian, payroll_world, people_words, same_figures, second_teacher_held, uz_words, uzbek  # noqa: F401

pytestmark = [needs_pg, needs_uz, pytest.mark.time_limit(300)]
NAMES = ("Иван Иванов", "Алго Тест", "Г", "Ученик1 Тест", "Ученик2 Тест", "Ученик3 Тест", "Ученик4 Тест", "Ученик5 Тест", "Ученик6 Тест", "Ученик7 Тест", "Ученик8 Тест", "Ученик9 Тест", "аванс", "Ошибка ввода")


def texts(content: bytes) -> dict:
    return dict(cells_of(content))


def test_the_month_book_and_the_sheet_of_a_teacher_in_uzbek(pg_session, clock, uz_words):
    """Hand (twins_s2 87, 89, 96-98, 100-101, 109, 115-118, 124-125): the November of the world W1, paid basis, closed on 01.12, saved: 8 x 18 750 x 2 lessons = 300 000; paid 100 000 (cash, «аванс») and 100 000
    (transfer), 80 000 by card cancelled with the reason; to pay 100 000."""
    w, sheet_id = payroll_world(pg_session, clock)
    ru_book, uz_book = ask(w, f"{ORG}/payroll/months/2026-11/export.xlsx")
    ru_sheet, uz_sheet = ask(w, f"{ORG}/payroll/sheets/{sheet_id}/export.xlsx")
    for ru, uz in ((ru_book, uz_book), (ru_sheet, uz_sheet)):
        assert left_russian(uz.content, NAMES) == []
        same_figures(ru.content, uz.content)
    assert uz_book.headers["content-disposition"] == "attachment; filename=\"Oylik_2026-noyabr.xlsx\"; filename*=UTF-8''Oylik_2026-noyabr.xlsx"
    assert uz_sheet.headers["content-disposition"] == ("attachment; filename=\"Oylik_Ivan_Ivanov_2026-noyabr.xlsx\"; "
                                                      "filename*=UTF-8''Oylik_%D0%98%D0%B2%D0%B0%D0%BD_%D0%98%D0%B2%D0%B0%D0%BD%D0%BE%D0%B2_2026-noyabr.xlsx")
    book, sheet = texts(uz_book.content), texts(uz_sheet.content)
    assert [k for k in book if k.endswith("!title")] == ["Jami!title", "Иван Иванов!title"]                                                      # the sheet «Итого» is «Jami», the name of a teacher is his
    assert book["Jami!A1"] == "Oylik — 2026-yil noyabr · Алго Тест"                                                                             # row 115
    assert book["Jami!A2"] == "01.12.2026 holatiga koʻra · Oʻqituvchilar: 1 · Hisoblash asosi: toʻlangan darslar uchun"                         # row 116
    assert book["Jami!A3"] == "Ishlab topilgan: 300 000 soʻm · Toʻlab berildi: 200 000 soʻm · Toʻlanadigan summa: 100 000 soʻm"                  # row 118
    assert [book[f"Jami!{c}5"] for c in "ABCDEFG"] == ["Oʻqituvchi", "Guruhlar", "Oʻtkazilgan darslar", "Ishlab topilgan", "Toʻlab berildi", "Toʻlanadigan summa", "Izoh"]
    assert book["Jami!A6"] == "Иван Иванов" and book["Jami!A7"] == "Jami"
    assert sheet["Иван Иванов!A1"] == "Oylik — Иван Иванов · 2026-yil noyabr"                                                                   # row 87
    assert sheet["Иван Иванов!A2"] == "Versiya 1 · saqlangan: 01.12.2026 10:00 · Hisoblash asosi: toʻlangan darslar uchun"                      # row 89
    assert sheet["Иван Иванов!A3"] == "Ishlab topilgan: 300 000 soʻm · Toʻlab berildi: 200 000 soʻm · Toʻlanadigan summa: 100 000 soʻm"          # row 109
    assert [sheet[f"Иван Иванов!{c}5"] for c in "ABCDEF"] == ["Guruh", "Dars turi", "Dars vaqti", "Oʻquvchi", "Bir oylik narx", "Foiz"]
    assert [sheet[f"Иван Иванов!{c}5"] for c in "IJK"] == ["Hisobga olingan darslar", "Oʻquvchi toʻlamagan darslar", "Ishlab topilgan"]
    assert [sheet[f"Иван Иванов!{c}18"] for c in "ABC"] == ["Ishlab topilgan", "Toʻlab berildi", "Toʻlanadigan summa"] and sheet["Иван Иванов!A16"] == "Jami"
    assert [sheet[f"Иван Иванов!{c}21"] for c in "ABCD"] == ["Toʻlab berilgan sana", "Usul", "Summa", "Izoh"]
    assert [sheet[f"Иван Иванов!B{r}"] for r in (22, 23, 24)] == ["Naqd", "Karta", "Oʻtkazma"]                                                  # by the moment they were made
    assert sheet["Иван Иванов!D22"] == "аванс" and sheet["Иван Иванов!D23"] == "bekor qilingan: Ошибка ввода" and sheet["Иван Иванов!A6"] == "Г · Guruh"      # row 98: the words of a person as typed
    assert sheet["Иван Иванов!A26"] == (                                                                                                          # row 101: the grey cell, no column «Включено»
        "Belgilar: 1 — dars hisobga olingan · 0 — hisobga olinmagan (uzrli sabab tasdiqlangan) · Uzr? — uzrli sabab, markaz egasi qarorini kutmoqda · qaror kutmoqda — qoʻshimcha dars: "
        "oylikka qoʻshish-qoʻshmaslik hali hal qilinmagan («Ishlab topilgan»ga kirmaydi) · qoʻshilmagan — qoʻshimcha dars oylikka kirmaydi · kulrang 1 — dars oʻtgan, lekin oʻquvchi "
        "toʻlamagan («Ishlab topilgan»ga kirmaydi) · boʻsh — oʻquvchi guruhda boʻlmagan")


def test_the_words_of_people_stay_as_typed_even_when_the_dictionary_knows_them(pg_session, clock, uz_words):
    """Hand: the group is called «Итого», the note of the payout is «аванс», the reason of the cancellation is «Болезнь» - all three are words of the dictionary and all three stay as the person typed them (the
    section band is «Итого · Guruh»: the name, the word of the server in the language of the file)."""
    w, sheet_id = payroll_world(pg_session, clock, group_name="Итого", reason="Болезнь", note="аванс")
    ru, uz = ask(w, f"{ORG}/payroll/sheets/{sheet_id}/export.xlsx")
    sheet = texts(uz.content)
    assert sheet["Иван Иванов!A6"] == "Итого · Guruh" and sheet["Иван Иванов!A7"] == "Итого" and sheet["Иван Иванов!D22"] == "аванс" and sheet["Иван Иванов!D23"] == "bekor qilingan: Болезнь"
    assert sheet["Иван Иванов!A16"] == "Jami"                                                                                                    # the TOTAL row is the word of the server
    assert left_russian(uz.content, ("Итого", "Болезнь", "аванс", "Иван Иванов", "Алго Тест") + NAMES[3:12]) == []
    same_figures(ru.content, uz.content)


def test_a_teacher_without_a_sheet_and_the_teacher_without_a_name(pg_session, clock, uz_words):
    """Hand (rows 88, 117, 123, 126): the teacher B held a lesson and has no sheet: the book says «Saqlanmagan oyliklar: 1» and gives his row the note; a teacher whose name is empty is the word «oʻqituvchi»."""
    w, sheet_id = payroll_world(pg_session, clock)
    second_teacher_held(w)
    w.db.expire_all()
    w.B.first_name, w.B.last_name = "Борис", "Борисов"
    w.A.first_name, w.A.last_name = "", ""
    w.db.commit()
    ru, uz = ask(w, f"{ORG}/payroll/months/2026-11/export.xlsx")
    book = texts(uz.content)
    assert left_russian(uz.content, ("Борис Борисов", "Алго Тест", "Г", "Группа Б", "аванс", "Ошибка ввода") + NAMES[3:12]) == []
    same_figures(ru.content, uz.content)
    assert book["Jami!A2"] == "01.12.2026 holatiga koʻra · Oʻqituvchilar: 2 · Saqlanmagan oyliklar: 1 · Hisoblash asosi: toʻlangan darslar uchun"
    rows = {book[f"Jami!A{r}"]: book.get(f"Jami!G{r}") for r in range(6, 8)}
    assert rows == {"Oʻqituvchi": None, "Борис Борисов": "bu oy uchun oylik saqlanmagan — jami summaga kirmagan"}                                  # rows 88 (the word for an empty name) and 123
    assert uz.headers["content-disposition"].startswith('attachment; filename="Oylik_2026-noyabr.xlsx"')


def pay_out(w, sheet_id, amount, day, **more):
    """The owner pays a teacher through the road of the screen; a payout above the balance is asked twice: the owner is shown the sum and confirms THAT sum."""
    owner = client(w, "owner")
    url = f"{ORG}/payroll/sheets/{sheet_id}/payouts"
    body = {"amount": amount, "paid_on": day, "method": "cash", **more}
    r = owner.post(url, json=body)
    if r.status_code == 409:
        r = owner.post(url, json={**body, "confirm_overpay": True, "overpay": r.json()["detail"]["overpay"]})
    assert r.status_code == 201, r.text
    return r


def test_an_open_month_paid_for_all_held_lessons_and_paid_ahead(two_months, uz_words):
    """Hand (rows 91, 95, 100, 110, 119): December (basis «за все проведённые уроки», the month goes on): 9 x 18 750 = 168 750 earned; the owner pays 200 000: 31 250 ahead.  The sheet has no column «Oʻquvchi
    toʻlamagan darslar», the legend has no grey cell, the line says the month goes on; the book says the basis of the month and the note says the 31 250 will be covered by what is earned."""
    w, g, people, members = two_months
    sheet_id = save_sheet(w, "2026-12").json()["id"]
    pay_out(w, sheet_id, 200_000, "2026-12-02")
    ru_sheet, uz_sheet = ask(w, f"{ORG}/payroll/sheets/{sheet_id}/export.xlsx")
    ru_book, uz_book = ask(w, f"{ORG}/payroll/months/2026-12/export.xlsx")
    names = ("Иван Иванов", "Алго Тест", "Г") + NAMES[3:12]
    for ru, uz in ((ru_sheet, uz_sheet), (ru_book, uz_book)):
        assert left_russian(uz.content, names) == []
        same_figures(ru.content, uz.content)
    sheet, book = texts(uz_sheet.content), texts(uz_book.content)
    assert sheet["Иван Иванов!A2"] == "Versiya 1 · saqlangan: 02.12.2026 12:00 · oy hali tugamagan · Hisoblash asosi: oʻtkazilgan barcha darslar uchun"       # row 91 (+ the revision, the moment)
    assert sheet["Иван Иванов!A3"] == "Ishlab topilgan: 168 750 soʻm · Toʻlab berildi: 200 000 soʻm · Oldindan toʻlab berilgan: 31 250 soʻm"                  # row 110
    heads = [t for k, t in sheet.items() if k.startswith("Иван Иванов!") and k.endswith("5") and k[len("Иван Иванов!"):-1].isalpha()]
    assert "Hisobga olingan darslar" in heads and "Oʻquvchi toʻlamagan darslar" not in heads
    assert [sheet[f"Иван Иванов!{c}18"] for c in "ABC"] == ["Ishlab topilgan", "Toʻlab berildi", "Oldindan toʻlab berilgan"]
    legend = next(t for t in sheet.values() if t.startswith("Belgilar:"))
    assert legend.endswith(" · qoʻshilmagan — qoʻshimcha dars oylikka kirmaydi · boʻsh — oʻquvchi guruhda boʻlmagan") and "kulrang" not in legend                  # row 100
    assert book["Jami!A2"] == "02.12.2026 holatiga koʻra · Oʻqituvchilar: 1 · oy hali tugamagan · Hisoblash asosi: oʻtkazilgan barcha darslar uchun"
    assert book["Jami!G6"] == "Oldindan toʻlab berilgan: 31 250 soʻm — oy oxirigacha hisoblanadigan summalar bilan qoplanadi"                                  # row 119


def test_a_closed_month_paid_more_and_the_data_that_moved_after_it_closed(pg_session, clock, uz_words):
    """Hand (rows 93, 111, 114, 120): October of the teacher A: five students, 25 000 a lesson each; the sheet of 125 000 is saved on 22.10, 300 000 are paid, a second lesson on 23.10 makes the data 250 000;
    on 02.11 the owner saves again (the month is closed: 250 000, paid 50 000 more), and one more lesson (28.10, 125 000) is written after the closing: the data say 375 000 now."""
    from tests.money1_helpers import reopen_now  # noqa: F401
    from tests.test_money1_payout_list_pg import MONTH, _world
    from tests.test_p154_money_pg import hold, sheet

    w, g, st = _world(pg_session, clock)
    clock.set("2026-11-02 12:00")
    calc = sheet(w, MONTH)
    again = client(w, "owner").post(f"{ORG}/payroll/sheets", json={"month": MONTH, "teacher_id": str(w.A.id), "revision": 1, "expected_fingerprint": calc["source_fingerprint"]})
    assert again.status_code in (200, 201), again.text
    hold(w, g, "lesson-wed", "2026-10-28", {x: "present" for x in st}, start="10:00", end="11:00")
    ru_sheet, uz_sheet = ask(w, f"{ORG}/payroll/sheets/{w.sheet_id}/export.xlsx")
    ru_book, uz_book = ask(w, f"{ORG}/payroll/months/{MONTH}/export.xlsx")
    names = people_words(w)
    for ru, uz in ((ru_sheet, uz_sheet), (ru_book, uz_book)):
        assert left_russian(uz.content, names) == []
        same_figures(ru.content, uz.content)
    sheet_cells, book = texts(uz_sheet.content), texts(uz_book.content)
    first = next(k for k in sheet_cells if k.endswith("!A2"))
    assert sheet_cells[first].endswith("jadvalda saqlangan versiya; bugungi kunga hisoblangan: 375 000 soʻm — yangi summani saqlang · Hisoblash asosi: toʻlangan darslar uchun")      # row 93
    third = next(k for k in sheet_cells if k.endswith("!A3"))
    assert sheet_cells[third] == "Ishlab topilgan: 250 000 soʻm · Toʻlab berildi: 300 000 soʻm · Ortiqcha toʻlab berilgan: 50 000 soʻm"                                      # row 111
    assert any(t == "Keyingi oylik berilganda ushlab qolinadi: 50 000 soʻm" for t in sheet_cells.values())                                                                  # row 114
    assert any(k.endswith(("!G6", "!G7", "!G8")) and t == "Ortiqcha toʻlab berilgan: 50 000 soʻm — keyingi oylik berilganda ushlab qolinadi" for k, t in book.items())       # row 120


def test_the_advance_of_the_month_before_is_taken_off_the_next_one(pg_session, clock, uz_words):
    """Hand (rows 113, 121, 122): October closed at 250 000 with 300 000 paid: 50 000 goes forward.  November: one lesson of five students (5 x 25 000 = 125 000), the sheet saved on 02.11: the 50 000 are taken off
    («Oʻtgan oyda ortiqcha toʻlab berilgan: 50 000 soʻm — ushlab qolindi …»), the book says it in the note."""
    from tests.test_money1_payout_list_pg import MONTH, _world
    from tests.test_p154_money_pg import hold, sheet

    w, g, st = _world(pg_session, clock)
    clock.set("2026-11-02 12:00")
    calc = sheet(w, MONTH)
    assert client(w, "owner").post(f"{ORG}/payroll/sheets", json={"month": MONTH, "teacher_id": str(w.A.id), "revision": 1, "expected_fingerprint": calc["source_fingerprint"]}).status_code in (200, 201)
    hold(w, g, "lesson-mon", "2026-11-02", {x: "present" for x in st}, start="10:00", end="11:00")
    nov = sheet(w, "2026-11")
    saved = client(w, "owner").post(f"{ORG}/payroll/sheets", json={"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": nov["source_fingerprint"]})
    assert saved.status_code == 201, saved.text
    ru_sheet, uz_sheet = ask(w, f"{ORG}/payroll/sheets/{saved.json()['id']}/export.xlsx")
    ru_book, uz_book = ask(w, f"{ORG}/payroll/months/2026-11/export.xlsx")
    names = people_words(w)
    for ru, uz in ((ru_sheet, uz_sheet), (ru_book, uz_book)):
        assert left_russian(uz.content, names) == []
        same_figures(ru.content, uz.content)
    cells, book = texts(uz_sheet.content), texts(uz_book.content)
    assert any(t == "Oʻtgan oyda ortiqcha toʻlab berilgan: 50 000 soʻm — ushlab qolindi, «Toʻlanadigan summa» shu summaga kamaytirilgan" for t in cells.values())          # row 113
    assert any(t.endswith("oʻtgan oyda ortiqcha toʻlangani uchun ushlab qolindi: 50 000 soʻm") for t in book.values())                          # row 121


def test_the_notes_of_the_price_cell_and_the_caption_of_a_month_paid_from_the_price_of_the_group(pg_session, clock, uz_words):
    """Hand (rows 90, 105, 107): November, the rule «от цены группы» (chosen in October), basis «за все проведённые уроки»; the student 1 has an individual price 360 000 and pays it, the student 2 pays the 450 000 of the
    group.  The cell of the price of the student 1 says «oʻquvchi 360 000 soʻm toʻlaydi»; the line of the sheet ends with «guruh narxidan foiz»."""
    from tests.test_payroll_price_base_pg import NOVEMBER_LESSONS, held_november, world

    w, g, people, members = world(pg_session, clock, basis="held", base="group", students=2)
    held_november(w, g, people, NOVEMBER_LESSONS[:3])
    clock.set("2026-11-27 18:00")
    saved = save_sheet(w, "2026-11")
    assert saved.status_code == 201, saved.text
    ru, uz = ask(w, f"{ORG}/payroll/sheets/{saved.json()['id']}/export.xlsx")
    assert left_russian(uz.content, people_words(w)) == []
    same_figures(ru.content, uz.content)
    cells = texts(uz.content)
    screen = uzbek(client(w, "owner")).get(f"{ORG}/payroll/sheets/{saved.json()['id']}").json()
    said = [x["price_student_text"] for x in screen["lines"] if x.get("price_student_text")]
    assert said == [f"oʻquvchi 360{NBSP}000 toʻlaydi"]                                                                                           # the words of the screen (row 107 writes «… soʻm …»: the dictionary does not)
    assert [t for k, t in cells.items() if k.endswith("!comment")] == said                                                                       # the file says what the screen says
    assert next(t for k, t in cells.items() if k.endswith("!A2")).endswith(" · Hisoblash asosi: oʻtkazilgan barcha darslar uchun · guruh narxidan foiz")      # row 90


def test_a_price_that_changed_inside_the_month_has_a_note_with_its_steps(pg_session, clock, uz_words):
    """Hand (row 103): October (before the accounting of the centre starts on 01.11): the group price is 400 000 from the beginning and 500 000 from 22.10; two lessons, on 21.10 and 23.10: the steps of the price are
    the days of the lessons - «21.10 dan boshlab: 400 000 soʻm; 23.10 dan boshlab: 500 000 soʻm»."""
    from datetime import date as _d

    from tests.pg_world import give_group_price

    w, g, people, members = build(pg_session, clock, students=2, price=None, payers=[])
    give_group_price(w.db, g, 400_000, valid_from=_d(2026, 1, 1))
    give_group_price(w.db, g, 500_000, valid_from=_d(2026, 10, 22))
    w.db.commit()
    choose(w, "held")
    clock.set("2026-11-27 12:00")
    hold(w, g, people, "2026-10-21", WED)
    hold(w, g, people, "2026-10-23", FRI)
    saved = save_sheet(w, "2026-10")
    assert saved.status_code == 201, saved.text
    ru, uz = ask(w, f"{ORG}/payroll/sheets/{saved.json()['id']}/export.xlsx")
    assert left_russian(uz.content, people_words(w)) == []
    same_figures(ru.content, uz.content)
    notes = {t for k, t in texts(uz.content).items() if k.endswith("!comment")}
    assert notes == {"Narx bu oyda oʻzgargan — 21.10 dan boshlab: 400 000 soʻm; 23.10 dan boshlab: 500 000 soʻm"}                                        # row 103


def test_the_column_of_a_lesson_the_owner_included_and_its_legend(pg_session, clock, uz_words):
    """Hand (rows 102, 97): the ninth student of the world W1 did not pay; the owner puts his two lessons into the pay (the tick of the column): the column «Oylikka qoʻshilgan» has «ha» for him and the legend names the column
    («… faqat «Oylikka qoʻshilgan» ustunida «ha» boʻlsa kiradi»)."""
    w, sheet_id = payroll_world(pg_session, clock)
    owner = client(w, "owner")
    unpaid = next(x for x in owner.get(f"{ORG}/payroll/sheets/{sheet_id}").json()["lines"] if x["unpaid"])
    patched = owner.patch(f"{ORG}/payroll/sheets/{sheet_id}", json={"revision": 1, "line_overrides": [{"membership_id": unpaid["membership_id"], "include_unpaid": True}], "confirm_open_lessons": True})
    assert patched.status_code == 200, patched.text
    ru, uz = ask(w, f"{ORG}/payroll/sheets/{sheet_id}/export.xlsx")
    assert left_russian(uz.content, NAMES) == []
    same_figures(ru.content, uz.content)
    cells = texts(uz.content)
    assert "Oylikka qoʻshilgan" in cells.values() and "ha" in cells.values()
    legend = next(t for t in cells.values() if t.startswith("Belgilar:"))
    assert legend.endswith("kulrang 1 — dars oʻtgan, lekin oʻquvchi toʻlamagan («Ishlab topilgan»ga faqat «Oylikka qoʻshilgan» ustunida «ha» boʻlsa kiradi) · boʻsh — oʻquvchi guruhda boʻlmagan")
