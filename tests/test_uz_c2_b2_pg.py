"""UZ-С2 part B, second half: through the doors of the product (X-Lang: uz, the real dictionary + the entries of ``new_c2_work.json``): the rows of the tables 56-73, 81-86, 127-129, 137-144, 165-171 and a request
per area.  A person goes the way a person goes (the owner chooses, the owner looks); nothing is written into the database by the test.  Expected Uzbek text is by hand from ``twins_s2.md`` (rows named)."""
import re

import pytest

from tests.payroll_b1_helpers import FRI, MON, WED, build, calc, choose, hold, line_of, save_sheet, clock, pg_session, needs_pg, client, ORG  # noqa: F401
from tests.payf_helpers import D, pay
from tests.test_payroll_price_base_pg import choose_base, held_november, override, price_base_body, world as pb_world  # noqa: F401
from tests.uz_e2e import Spy, needs_uz, uz_client, uz_dictionary  # noqa: F401

pytestmark = [needs_pg, needs_uz, pytest.mark.time_limit(300)]
NB = "\u00a0"


def owner_uz(w):
    return uz_client(client(w, "owner"))


# ------------------------------------------------------------------------------------------------------------------------------ the window of the price base (rows 137-144)


def test_rows_137_144_the_preview_of_the_price_base(pg_session, clock, uz_dictionary):
    w, g, people, members = build(pg_session, clock, students=7, payers=[])
    for m in members:
        override(w, m, 360_000)
        pay(w, m, 360_000, D(2026, 11, 1))
    choose(w, "held")
    clock.set("2026-11-27 18:00")
    held_november(w, g, people)
    clock.set("2026-12-02 10:00")
    c = owner_uz(w)
    with Spy() as spy:
        d = c.get(f"{ORG}/payroll/price-base/preview", params={"value": "group"}).json()
        assert d["change_text"] == "1-yanvardan kuchga kiradi. Dekabr va oldingi oylar oʻzgarmaydi."
        assert d["students_text"] == f"Hozir 7{NB}ta oʻquvchida individual narx bor."                                                  # row 139
        assert d["example_text"] == f"Misol (joriy maʼlumotlar boʻyicha), noyabr: jami oylik 1{NB}260{NB}000{NB}soʻm oʻrniga 1{NB}575{NB}000{NB}soʻm boʻlar edi — 315{NB}000{NB}soʻm koʻp."    # row 141
        assert d["lines"] == [d["change_text"], d["students_text"], d["example_text"]]
        assert d["button"] == "Oʻzgartirish — 1-yanvar"
        c.put(f"{ORG}/payroll/price-base", json=price_base_body(c, "group"))
        back = c.get(f"{ORG}/payroll/price-base/preview", params={"value": "student"}).json()
        assert back["lines"] == ["1-yanvardagi oʻzgarish bekor qilinadi."] and back["button"] == "Hozirgidek qoldirish"                 # row 137
        assert back["change_text"] == back["lines"][0]
    spy.assert_clean()


def test_rows_140_142_143_144_the_way_back_no_individual_price_groups_without_a_price(pg_session, clock, uz_dictionary):
    from src.models.auth import GroupPrice
    from tests.ops_helpers import new_group, new_slot, new_student

    w, g, people, members = pb_world(pg_session, clock, base="group", students=1)
    held_november(w, g, people)
    clock.set("2026-12-02 10:00")
    c = owner_uz(w)
    with Spy() as spy:
        d = c.get(f"{ORG}/payroll/price-base/preview", params={"value": "student"}).json()
        assert d["example_text"] == f"Misol (joriy maʼlumotlar boʻyicha), noyabr: jami oylik 225{NB}000{NB}soʻm oʻrniga 180{NB}000{NB}soʻm boʻlar edi — 45{NB}000{NB}soʻm kam."          # row 142
        assert d["students_text"] == f"Hozir 1{NB}ta oʻquvchida individual narx bor."                                                         # row 138
        w2, g2, p2, _ = build(pg_session, clock, students=1)
        choose(w2, "held")
        clock.set("2026-12-02 10:00")
        none = uz_client(client(w2, "owner")).get(f"{ORG}/payroll/price-base/preview", params={"value": "group"}).json()
        assert none["students_text"] == "Hozir individual narxli oʻquvchilar yoʻq: oylik oʻzgarmaydi." and none["example_text"] is None          # row 140
        for m in (g2,):
            pg_session.query(GroupPrice).filter(GroupPrice.group_id == m.id).delete()
        pg_session.commit()
        one = uz_client(client(w2, "owner")).get(f"{ORG}/payroll/price-base/preview", params={"value": "group"}).json()
        assert one["groups_text"] == f"1{NB}ta guruhda guruh narxi belgilanmagan: u yerda oylik oʻquvchi narxidan hisoblanadi."               # row 143
        slots = [new_slot("lesson-tue", 2, "12:00", "13:00", "2026-01-01")]
        g3 = new_group(pg_session, w2.org, w2.ids, "G3", "Группа Б", w2.A, slots)
        new_student(pg_session, w2.org, w2.ids, "x1", "Ученик9", "Тест", g3, joined=__import__("datetime").datetime(2026, 10, 20, 6, 0))
        pg_session.commit()
        two = uz_client(client(w2, "owner")).get(f"{ORG}/payroll/price-base/preview", params={"value": "group"}).json()
        assert two["groups_text"] == f"2{NB}ta guruhda guruh narxi belgilanmagan: u yerda oylik oʻquvchi narxidan hisoblanadi."               # row 144
    spy.assert_clean()


# ------------------------------------------------------------------------------------------------------------------------------ the payouts (rows 127-129)

from tests.pg_world import world  # noqa: E402,F401  (fixture)
from tests.test_logicA_payroll_pg import API as PAY_API, g_pay_world, owner as pay_owner, save_sheet as pay_save_sheet  # noqa: E402
from tests.test_pay2_api_pg import fixed_today  # noqa: E402,F401  (fixture)


@pytest.mark.usefixtures("fixed_today")
def test_row_127_a_payout_above_the_balance_is_refused_in_uzbek_and_the_journal_of_the_money_shows_no_russian(world, uz_dictionary):
    from src.auth import payment_status as ps

    m, s1, s2 = g_pay_world(world)
    sheet = pay_save_sheet(world, m)                                           # 475 000 to pay
    c = uz_client(pay_owner(world))
    body = {"amount": 500_000, "paid_on": ps.business_today().isoformat(), "method": "cash"}
    with Spy() as spy:
        r = c.post(f"{PAY_API}/org/payroll/sheets/{sheet['id']}/payouts", json=body)
        assert r.status_code == 409
        assert r.json()["detail"]["message"] == (f"Toʻlab beriladigan summa qoldiqdan 25{NB}000{NB}soʻm koʻp. Oyna ortiqchasini oldindan toʻlab berilgan deb yozishni taklif qilmagan boʻlsa — "
                                                 "sahifani yangilab, qayta urinib koʻring")                                                                        # row 127
        done = c.post(f"{PAY_API}/org/payroll/sheets/{sheet['id']}/payouts", json={**body, "confirm_overpay": True, "overpay": 25_000})
        assert done.status_code == 201, done.text
        listed = c.get(f"{PAY_API}/org/payroll/payouts")
        assert listed.status_code == 200, listed.text
        voided = c.post(f"{PAY_API}/org/payroll/payouts/{done.json()['payout']['id']}/void", json={"reason": "Ошибка кассира"})
        assert voided.status_code == 200, voided.text
        history = c.get(f"{PAY_API}/org/settings/payments/history")
        assert history.status_code == 200 and not [i for i in history.json()["items"] if i["action"].startswith("payroll_payout")]       # rows 128-129: the line of a payout is not for the centre's page
    spy.assert_clean(names=("Ошибка кассира", "Иван Owner"))


# ------------------------------------------------------------------------------------------------------------------------------ the pay of a month: the calculation and the saved sheet (rows 81-85)


def names_of(people, *more):
    out = {"Г", "Иван", "Owner", "Teacher", "Тест", "Иванов", "Иван Иванов", "Улугбек Усманов", "Улугбек", "Усманов", "Группа", "Пётр", "Пётр Teacher"}
    for p in people:
        out.update({p.first_name, p.last_name, f"{p.first_name} {p.last_name}", f"{p.last_name} {p.first_name}"})
    return tuple(out | set(more))


def test_the_calculation_and_the_saved_sheet_of_a_month_in_uzbek(pg_session, clock, uz_dictionary):
    w, g, people, members = build(pg_session, clock, students=9, payers=range(6))
    choose(w, "paid")
    for day, lesson in (("2026-11-02", MON), ("2026-11-04", WED), ("2026-11-06", FRI), ("2026-11-09", MON)):
        hold(w, g, people, day, lesson)
    c = owner_uz(w)
    with Spy() as spy:
        shown = c.post(f"{ORG}/payroll/months/2026-11/calculate", json={"teacher_ids": [str(w.A.id)]})
        assert shown.status_code == 200, shown.text
        sheet = shown.json()["sheets"][0]
        saved = c.post(f"{ORG}/payroll/sheets", json={"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": sheet["source_fingerprint"], "confirm_open_lessons": True})
        assert saved.status_code == 201, saved.text
        again = c.get(f"{ORG}/payroll/sheets/{saved.json()['id']}")
        assert again.status_code == 200
        listed = c.get(f"{ORG}/payroll/months/2026-11")
        assert listed.status_code == 200
    warned = [x for line in again.json()["lines"] for x in line["warnings"]]
    assert warned, "the world has students who have not paid: the lines carry the warning"
    assert all(x["message"].startswith("Oʻquvchi toʻlamagan darslar:") for x in warned), warned[:2]
    spy.assert_clean(names_of(people))


def test_row_81_a_saved_sheet_keeps_its_pending_excuse_warning_in_uzbek(world, uz_dictionary):
    """The saved line holds the Russian sentence (the database keeps no Uzbek); the sheet read in an Uzbek request rebuilds it from the numbers of the line (``line_warnings``)."""
    from tests.test_payroll_pg import API as P_API, excuse, lesson, owner as p_owner, pay_calendar, previous_month, save as p_save

    m = previous_month()
    s0, s1, s2 = world.students
    for s in world.students:
        pay_calendar(world, s, m.first, m.last)
    att = lesson(world, m.d(1), {s0: "excused", s1: "excused", s2: "excused"})
    excuse(world, att, s1, "pending")
    saved = p_save(world, m)
    from src.models.auth import AttendanceExcuse

    world.db.query(AttendanceExcuse).filter_by(attendance_id=att.id, student_id=s1.id).update({"status": "confirmed"})          # the owner confirms it after the save: the sheet is «stale», its lines are the saved ones
    world.db.commit()
    c = uz_client(p_owner(world))
    with Spy() as spy:
        again = c.get(f"{P_API}/org/payroll/sheets/{saved['id']}")
        assert again.status_code == 200, again.text
        assert again.json()["stale"] is True
        warned = [x["message"] for line in again.json()["lines"] for x in line["warnings"]]
        assert warned == ["Tasdiqlanishini kutayotgan uzrli qoldirilgan darslar: 1"], warned                                              # row 81
    spy.assert_clean(names_of(world.students))


# ------------------------------------------------------------------------------------------------------------------------------ the diff of a saved sheet: the words of the change and the manual price that is dropped (rows 84-85, 169-171)


def old_sheet_with_manual_price(world):
    """The world of ``test_a_manual_price_of_an_old_sheet...``: a sheet saved with a manual price of 300 000 (the code of today cannot write it), the price of the group is 450 000 (FEE)."""
    from sqlalchemy.orm.attributes import flag_modified

    from src.auth import payroll_engine as engine
    from tests.pg_world import give_group_price
    from tests.test_payroll_pg import FEE, lesson, pay_calendar, previous_month
    from tests.test_payroll_rates_pg import line_of, put, save

    m = previous_month()
    s0, s1, _ = world.students
    for n in range(1, 7):
        lesson(world, m.d(n), {s: "present" for s in world.students})
    give_group_price(world.db, world.group, FEE)
    for s in world.students:
        pay_calendar(world, s, m.first, m.last, fee=None)
    put(world, world.teacher, m.label, {"group": "50"})
    sheet = save(world, m)
    row = world.db.query(world.PayrollSheet).filter_by(id=sheet["id"]).one() if hasattr(world, "PayrollSheet") else None
    from src.models.auth import PayrollSheet
    from decimal import Decimal

    row = world.db.query(PayrollSheet).filter_by(id=sheet["id"]).one()
    lines = [engine.recompute_line(line, percent=Decimal("50"), fee_override=300_000) if line["student_id"] == str(s0.id) else line for line in row.lines]
    row.lines = lines
    row.total_amount = engine.sheet_total(lines)
    flag_modified(row, "lines")
    world.db.commit()
    return m, sheet, s0


@pytest.mark.parametrize("how, expect", [
    ("group", f"«Guruh narxlari»dagi narx (qoʻlda kiritilgan 300{NB}000{NB}soʻm oʻrniga)"),                                                    # row 169
    ("none", f"narx belgilanmagan (qoʻlda kiritilgan 300{NB}000{NB}soʻm oʻrniga)"),                                                           # row 171
])
def test_rows_84_85_169_171_the_diff_of_a_saved_sheet_says_where_the_price_comes_from_now(world, uz_dictionary, how, expect):
    from src.models.auth import GroupPrice
    from tests.test_payroll_pg import API as P_API, owner as p_owner

    m, sheet, s0 = old_sheet_with_manual_price(world)
    if how == "none":
        world.db.query(GroupPrice).filter(GroupPrice.group_id == world.group.id).delete()
        world.db.commit()
    c = uz_client(p_owner(world))
    with Spy() as spy:
        diff = c.get(f"{P_API}/org/payroll/sheets/{sheet['id']}/diff")
        assert diff.status_code == 200, diff.text
        changed = [x for x in diff.json()["lines"] if x["student_name"] == "Каримова Алия"]
        assert changed and changed[0]["status"] == "changed", diff.text[:400]
        assert "bir oylik narx" in changed[0]["changes"] and expect in changed[0]["changes"], changed[0]["changes"]
    spy.assert_clean(names_of(world.students, "Каримова Алия", "Каримова", "Алия"))


# ------------------------------------------------------------------------------------------------------------------------------ new lessons (a series): the teacher adds, the owner looks at the window of the decision, the sheet waits (rows 168)


def test_row_168_new_lessons_the_window_of_the_decision_and_the_refusal_of_the_sheet(world, fixed_today, uz_dictionary):
    import json

    from src.core.uz import outgoing  # noqa: F401
    from tests.pg_world import make_client
    from tests.test_ledger_freeze_v_pg import add_series, alia_world, decide, hold, owner as v_owner, pair_states, D as VD, API as V_API

    g, alia, full = alia_world(world, fixed_today)
    teacher = uz_client(make_client(world, user=world.teacher))
    boss = uz_client(v_owner(world))
    with Spy() as spy:
        made = add_series(world, fixed_today, g, VD(2026, 11, 14), "2026-11-18", who=teacher)
        window = decide(world, g, made["id"], students="paid", payroll="include", dry=True, who=boss)
        assert made["newLessons"]["headline"] == "Bu oʻquvchilar uchun oy allaqachon hisoblangan — yangi darslar unga kirmagan" and made["newLessons"]["datesText"] == "cho 18.11, cho 25.11"
        assert window["newLessons"]["calcText"].replace(NB, " ") == "Hisoblangan: 2 ta dars × 100 000 = 200 000 soʻm har bir oʻquvchidan" and window["text"] == "oʻquvchilarga pullik, oylikka qoʻshish"
        listed = boss.get(f"{V_API}/org/groups/{g.id}/series")
        hold(world, fixed_today, g, made["id"], VD(2026, 11, 18), v_owner(world), [alia, full])
        fixed_today(VD(2026, 11, 27))
        states, sheet = pair_states(world)
        body = {"month": "2026-11", "teacher_id": str(world.teacher.id), "expected_fingerprint": sheet["source_fingerprint"]}
        r = boss.post(f"{V_API}/org/payroll/sheets", json=body)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["message"] == "Avval yangi darslar boʻyicha qaror qiling. Qaror kutmoqda: 1"                                      # row 168
    spy.assert_clean(("Аля", "Полный", "Алия", "Иван Иванов", "Иванов", "Иван", "Улугбек Усманов", "Улугбек", "Усманов", "Пётр", "Пётр Teacher", "Группа", "Teacher", "Owner", "5А", "Математика"))


# ------------------------------------------------------------------------------------------------------------------------------ the settings of the pay: divisor, rates, «what do we pay for» (rows 86, 165)


def test_rows_86_165_the_refusals_of_the_divisor_and_of_a_rate_and_the_window_of_the_basis(pg_session, clock, uz_dictionary):
    from tests.payroll_b1_helpers import basis_body

    w, g, people, members = build(pg_session, clock, students=3)
    c = owner_uz(w)
    with Spy() as spy:
        bad = c.put(f"{ORG}/payroll/settings", json={"divisor": 99})
        assert bad.status_code == 422, bad.text
        assert bad.json()["detail"]["message"] == "Boʻluvchi: 1 dan 31 gacha"                                                                                 # row 165
        rate = c.put(f"{ORG}/payroll/rates/{w.A.id}", json={"valid_from": "2026-11", "percents": {"group": "50.123"}, "confirm_unusual": True})
        assert rate.status_code in (400, 422), rate.text
        assert (rate.json()["detail"]["message"] if isinstance(rate.json()["detail"], dict) else rate.json()["detail"]) == "Guruh: foizda verguldan keyin koʻpi bilan ikki raqam boʻlsin"                                             # row 86
        first = c.get(f"{ORG}/payroll/basis")
        assert first.status_code == 200
        chosen = c.put(f"{ORG}/payroll/basis", json=basis_body(c, "held"))
        assert chosen.status_code == 200, chosen.text
        chosen2 = c.put(f"{ORG}/payroll/basis", json=basis_body(c, "paid"))
        assert chosen2.status_code == 200, chosen2.text
        c.get(f"{ORG}/payroll/basis/history")
        c.get(f"{ORG}/payroll/rates")
        c.get(f"{ORG}/payroll/rates/{w.A.id}/history")
        c.get(f"{ORG}/payroll/settings")
    # what stays Russian: the lines of the journal of the basis are written into the database as a sentence when the choice is made (``centre_policy._journal``, the file of part A) and read as they are.  Nothing else.
    left = {r[3] for r in spy.russian(names_of(people, "Пётр Петров", "Сергей Сидоров", "Тимур Рахимов"))}
    assert left == {"За что платим преподавателю: за все проведённые уроки → за оплаченные уроки (исправлен первый выбор)",
                    "За что платим преподавателю: за оплаченные уроки → за все проведённые уроки (исправлен первый выбор)"}


# ------------------------------------------------------------------------------------------------------------------------------ the closing of a month: lessons without a mark, cancellations that wait (rows 166-167)


@pytest.mark.usefixtures("fixed_today")
def test_row_167_the_question_of_the_lessons_without_a_mark(world, uz_dictionary):
    from tests.test_logicA_payroll_pg import LESSONS, fp
    from tests.test_payroll_pg import lesson as lesson_row

    m, s1, s2 = g_pay_world(world)
    for day in [d for d in range(1, 29) if d not in LESSONS][:3]:
        lesson_row(world, m.d(day), {world.students[0]: "present"}, status="in_progress")
    c = uz_client(pay_owner(world))
    with Spy() as spy:
        asked = c.post(f"{PAY_API}/org/payroll/sheets", json={"month": m.label, "teacher_id": str(world.teacher.id), "expected_fingerprint": fp(world, m), "confirm_open_lessons": False})
        assert asked.status_code == 409, asked.text
        assert asked.json()["detail"]["message"] == "Davomati belgilanmagan va siz hali tasdiqlamagan darslar: 3. Ular oylikka kirmaydi, oy esa yopiladi. Baribir saqlansinmi?"      # row 167
    spy.assert_clean(names_of(world.students, "Пётр Петров"))


def test_row_166_cancellations_that_wait_for_the_owner(pg_session, clock, uz_dictionary):
    from tests.lesson_rules_helpers import give_rate, teacher_cancels, world as lr_world

    w, g, people, members = lr_world(pg_session, clock)
    give_rate(w)
    teacher_cancels(w, g)
    clock.set("2026-12-02 12:00")
    c = uz_client(client(w, "owner"))
    with Spy() as spy:
        shown = c.post(f"{ORG}/payroll/months/2026-11/calculate", json={"teacher_ids": [str(w.A.id)]}).json()["sheets"][0]
        r = c.post(f"{ORG}/payroll/sheets", json={"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": shown["source_fingerprint"]})
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["message"] == ("Markaz egasi tasdigʻini kutayotgan bekor qilingan darslar: 1. Ularni «Almashtirishlar → Qaror kutayotganlar»da hal qiling, keyin oylikni saqlang")   # row 166
    spy.assert_clean(names_of(people))


# ------------------------------------------------------------------------------------------------------------------------------ the opening balances: the table, the state, the refusals of a file (rows 56-73)

from tests.test_opening_bulk_pg import BASE as OPEN, XLSX, build_file, centre, enrolled, export_xlsx, it, lst, owner as o_owner, sheet_of, to_bytes  # noqa: E402
from tests.test_pay2_api_pg import D as OD, API as OAPI  # noqa: E402

API_SETTINGS = f"{OAPI}/org/settings/payments"


def test_rows_65_68_the_launch_of_the_openings_is_told_in_uzbek_and_the_journal_line_is_a_stored_sentence(world, fixed_today, uz_dictionary):
    centre(world)
    enrolled(world, OD(2026, 9, 1), world.students[0])
    c = uz_client(o_owner(world))
    with Spy() as spy:
        assert c.get(OPEN).status_code == 200
        assert c.get(f"{OPEN}/summary").status_code == 200
        for state in ("skipped", "done", "pending", "done"):
            assert c.post(f"{OPEN}/state", json={"state": state}).status_code == 200
        history = c.get(f"{API_SETTINGS}/history").json()["items"]
    lines = [i["text"] for i in history if i["action"] == "openings_state_changed"]
    assert sorted(lines) == sorted(["Qoldiqlar hisobini ishga tushirish: oʻtkazib yuborildi («Kerak emas»)", "Qoldiqlar hisobini ishga tushirish: yakunlandi («Tayyor»)",
                                    "Qoldiqlar hisobini ishga tushirish: markaz egasi qaytardi", "Qoldiqlar hisobini ishga tushirish: yakunlandi («Tayyor»)"]), lines          # rows 65, 66, 67
    spy.assert_clean(names_of(world.students, "Группа", "Иван Owner"))


def test_row_68_the_launch_closed_over_the_automatic_one(world, fixed_today, uz_dictionary):
    from tests.test_opening_bulk_pg import apply, settings_block

    centre(world)
    a, b, c = (enrolled(world, OD(2026, 9, 1), s) for s in world.students)
    settings_block(world, openings_state="pending", openings_pending_since="2026-10-20")
    assert apply(world, [it(world, a, paid_until="2026-10-31"), it(world, b, paid_until="2026-11-30"), it(world, c, paid_until="2026-10-31")])["state"] == "done"      # the last row makes it «done» by itself
    c_ = uz_client(o_owner(world))
    with Spy() as spy:
        assert c_.post(f"{OPEN}/state", json={"state": "done"}).status_code == 200
        lines = [i["text"] for i in c_.get(f"{API_SETTINGS}/history").json()["items"] if i["action"] == "openings_state_changed"]
    assert lines == ["Qoldiqlar hisobini ishga tushirish: yakunlandi («Tayyor»). Bundan oldin roʻyxat avtomatik toʻldirilgan edi"], lines                                  # row 68
    spy.assert_clean(names_of(world.students, "Группа", "Иван Owner"))


def import_uz(c, data, expect=200):
    r = c.post(f"{OPEN}/import/preview", files={"file": ("ostatki.xlsx", data, XLSX)})
    assert r.status_code == expect, r.text[:300]
    return r.json()


def test_rows_56_62_the_errors_of_the_rows_of_the_file(world, fixed_today, uz_dictionary):
    from datetime import datetime

    centre(world)
    a, b, c = (enrolled(world, OD(2026, 9, 1), s) for s in world.students)
    cl = uz_client(o_owner(world))
    with Spy() as spy:
        pv = import_uz(cl, to_bytes(build_file([{"membership": str(a.id), "paid": datetime(2026, 11, 30)}, {"membership": str(a.id), "paid": datetime(2026, 12, 30)}, {"membership": str(b.id), "paid": datetime(2026, 11, 30)}])))
        assert [r["message"] for r in pv["rows"] if r["code"] == "DUPLICATE"] == ["Oʻquvchi faylda ikki marta uchraydi (2- va 3-qatorlar): hech biri qoʻllanmadi"] * 2                      # row 56
        pv = import_uz(cl, to_bytes(build_file([{"membership": str(a.id), "paid": datetime(2026, 11, 30)}] * 3)))
        assert {r["message"] for r in pv["rows"] if r["code"] == "DUPLICATE"} == {"Oʻquvchi faylda bir necha marta uchraydi (2-, 3- va 4-qatorlar): hech biri qoʻllanmadi"}                  # row 57
        wb = build_file([{"membership": str(a.id), "paid": "=1+1"}, {"membership": str(b.id), "debt_on": "abc", "debt": 5}, {"membership": str(c.id), "debt": True},
                         {"membership": str(world.students[0] and a.id), "lessons": "2,5"}, {"membership": str(b.id), "debt": 10 ** 15}])
        by = {r["row"]: r["message"] for r in import_uz(cl, to_bytes(wb))["rows"]}
        assert by[2] == "Qaysi kungacha toʻlangan: katakda qiymatsiz formula bor — faylni qiymatlar sifatida saqlang"                                                                      # row 58
        assert by[3] == "Qarz sanasi: «abc» — sana emas"                                                                                                                                  # row 59
        assert by[4] == "Qarz: «True» — son emas"                                                                                                                                         # row 60 (a bool cell; the text «abc» is the next case)
        assert by[5] == "Qolgan darslar: «2,5» — butun son emas"                                                                                                                          # row 61
        assert by[6] == "Qarz: son juda katta"                                                                                                                                            # row 62
        text = import_uz(cl, to_bytes(build_file([{"membership": str(a.id), "debt": "abc"}])))["rows"][0]["message"]
        assert text == "Qarz: «abc» — butun son emas"
    spy.assert_clean(names_of(world.students, "Группа", "Иван Owner"))


def test_rows_63_64_the_limits_of_a_file(world, fixed_today, uz_dictionary, monkeypatch):
    from datetime import datetime

    from src.auth import openings_excel

    centre(world)
    a, b, c = (enrolled(world, OD(2026, 9, 1), s) for s in world.students)
    monkeypatch.setattr(openings_excel, "MAX_FILE_ROWS", 3)
    monkeypatch.setattr(openings_excel, "MAX_CHANGES", 2)
    cl = uz_client(o_owner(world))
    with Spy() as spy:
        big = import_uz(cl, to_bytes(build_file([{"last": f"Ф{i}", "first": "И", "group": "Г", "paid": datetime(2026, 11, 30)} for i in range(4)])), expect=422)
        assert big["detail"]["message"] == "Faylda 3 tadan ortiq qator bor"                                                                                                                # row 63
        monkeypatch.setattr(openings_excel, "MAX_FILE_ROWS", 5000)
        many = import_uz(cl, to_bytes(build_file([{"membership": str(m.id), "paid": datetime(2026, 11, 30)} for m in (a, b, c)])), expect=422)
        assert many["detail"]["message"] == "Faylda 2 tadan ortiq oʻzgarish bor — faylni guruhlar boʻyicha yuklang"                                                                         # row 64
    spy.assert_clean(names_of(world.students))


def test_rows_69_72_the_preview_of_a_batch_in_lessons_mode_and_the_day_before_the_start(world, fixed_today, uz_dictionary):
    from src.models.auth import Organization  # noqa: F401
    from tests.pg_world import give_group_price
    from tests.test_opening_bulk_pg import settings_block

    world.group.schedule = [{"id": f"d{d}", "dayOfWeek": d, "startTime": "10:00", "endTime": "11:00", "format": "offline"} for d in (1, 3, 5)]
    world.db.commit()
    settings_block(world, accounting_start_date="2026-11-01", period_mode="lessons", lessons_per_payment=8)
    give_group_price(world.db, world.group, 1_200_000, valid_from=OD(2026, 1, 1))
    a, b = enrolled(world, OD(2026, 9, 1), world.students[0]), enrolled(world, OD(2026, 9, 1), world.students[1])
    c = uz_client(o_owner(world))
    with Spy() as spy:
        body = lambda items: {"items": items, "reason": None}                                                         # noqa: E731
        pv = c.post(f"{OPEN}/batch/preview", json=body([it(world, a, lessons_left=8), it(world, b, lessons_left=0)])).json()
        ra, rb = pv["items"]
        assert ra["lessons"]["text"] == "8 ta dars qoldi → 18.11 gacha toʻlangan"                                      # row 71
        assert rb["lessons"]["text"] == "0 ta dars qoldi → boshlanishda qarz yoʻq (31.10 gacha toʻlangan)"             # row 72
        pv = c.post(f"{OPEN}/batch/preview", json=body([it(world, b, paid_until="2026-10-31")])).json()
        assert [w["message"] for w in pv["items"][0]["warnings"]] == ["«31.10 gacha toʻlangan»: hisob boshlanishida qarz yoʻq (qator tekshirilgan deb belgilandi)"]            # row 69
        world.group.schedule = [{"id": "d1", "dayOfWeek": 1, "startTime": "10:00", "endTime": "11:00", "format": "offline"}]
        world.db.commit()
        pv = c.post(f"{OPEN}/batch/preview", json=body([it(world, b, lessons_left=399)])).json()
        assert pv["items"][0]["message"].startswith("Guruh jadvalida kelgusi bir yilda atigi ") and pv["items"][0]["message"].endswith(" ta dars bor")                       # row 70
    spy.assert_clean(names_of(world.students, "Группа"))


# ------------------------------------------------------------------------------------------------------------------------------ «Моя зарплата» of a teacher (rows 1-50 of the table, done in the first half) through the door


def world_names(w):
    from tests.payroll_profile_world import NAMES, PHYSICS

    out = {"Эргашев Камол", "Эргашев", "Камол", "Ли Сергей", "Ли", "Сергей", "Валиев Рустам", "Валиев", "Рустам", "Каримова Дилноза", "Каримова", "Дилноза", "Математика 7", "Азизов", "Азизов Фарход", "Фарход", "Физика 9", "Ли С.", "Отключили свет"}
    for last, first in list(NAMES) + list(PHYSICS):
        out.update({last, first, f"{last} {first}", f"{first} {last}"})
    return tuple(out)


def test_my_payroll_of_a_teacher_in_uzbek_has_no_russian_phrase_of_the_code(pg_session, clock, uz_dictionary):
    from tests.payf_helpers import API as P_API
    from tests.payroll_profile_world import build_world

    w = build_world(pg_session, clock, unpaid_tail=True, day_off=True)
    c = uz_client(client(w, "A"))
    with Spy() as spy:
        profile = c.get(f"{P_API}/org/me/payroll/profile", params={"month": "2026-11"})
        assert profile.status_code == 200, profile.text
        assert c.get(f"{P_API}/org/me/payroll/months").status_code == 200
        c2 = uz_client(client(w, "owner"))
        assert c2.get(f"{ORG}/payroll/months/2026-11").status_code == 200
        shown = c2.post(f"{ORG}/payroll/months/2026-11/calculate", json={"teacher_ids": [str(w.A.id), str(w.B.id)]})
        assert shown.status_code == 200, shown.text
    spy.assert_clean(world_names(w))


# ------------------------------------------------------------------------------------------------------------------------------ the check of the import (students): the people who look alike, the rows of the file, the answers


from tests.test_import_existing_group_pg import w  # noqa: E402,F401  (fixture of the world of the import)


def test_the_check_of_the_matches_of_the_import_in_uzbek(w, monkeypatch, uz_dictionary):
    import tests.import_q_helpers as iqh
    from tests.test_import_matches_pg import book, stranger
    from tests.import_q_helpers import preview as q_preview

    monkeypatch.setattr(iqh, "client", lambda wd, who="admin", **k: uz_client(client(wd, who, **k)))
    stranger(w, "a", "Орлов", "Тимур", w.G2, None)
    stranger(w, "b", "Орлов", "Тимур", w.G1, None)
    stranger(w, "c", "Юсупов", "Алим", w.G2, None)
    stranger(w, "d", "Юсупов", "Алим", w.G2, "+998 90 000 00 01")
    with Spy() as spy:
        (e,) = q_preview(w, book([], [["Орлов", "Тимур", 9, None, "8-В"]]))["review"]
        (f,) = q_preview(w, book([], [["Юсупов", "Алим", 9, None, "8-В"]]))["review"]
        g = q_preview(w, book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"]]))
    assert [o["label"] for o in e["options"]][-1] == "Yangi oʻquvchi"
    assert e["options"][0]["label"].startswith("Bu oʻsha — ") and f["options"][0]["label"].startswith("Bu oʻsha — markazdagi 1-oʻquvchi (") and f["options"][1]["label"].startswith("Bu oʻsha — markazdagi 2-oʻquvchi (")
    spy.assert_clean(("Орлов", "Тимур", "Орлов Тимур", "Юсупов", "Алим", "Юсупов Алим", "Ахмедов Тимур", "Ахмедов", "7‑Б", "9‑А", "8‑В", "7-Б", "8-В", "9-А", "Иван Owner"))


def test_the_openings_one_row_the_batch_and_the_refusals_of_a_file_in_uzbek(world, fixed_today, uz_dictionary):
    from openpyxl import Workbook

    centre(world)
    a, b, c = (enrolled(world, OD(2026, 9, 1), s) for s in world.students)
    cl = uz_client(o_owner(world))
    with Spy() as spy:
        one = cl.put(f"{PAY_API}/org/memberships/{a.id}/opening-balance", json={"paid_until": "2026-10-31"})
        assert one.status_code == 200, one.text
        bad = cl.put(f"{PAY_API}/org/memberships/{b.id}/opening-balance", json={"paid_until": "2026-10-01"})
        assert bad.status_code in (409, 422), bad.text
        listed = cl.get(OPEN)
        assert listed.status_code == 200
        prev = cl.post(f"{OPEN}/batch/preview", json={"items": [it(world, b, paid_until="2026-10-01"), it(world, c, debt_amount=100_000)], "reason": None})
        assert prev.status_code == 200
        r1 = cl.post(f"{OPEN}/import/preview", files={"file": ("x.xlsx", b"not a workbook", XLSX)})
        other = Workbook()
        other.active.title = "Ученики"
        r2 = cl.post(f"{OPEN}/import/preview", files={"file": ("x.xlsx", to_bytes(other), XLSX)})
        r3 = cl.post(f"{OPEN}/import/preview", files={"file": ("x.xlsx", b"\0" * (5 * 1024 * 1024 + 10), XLSX)})
        assert [r.status_code for r in (r1, r2, r3)] == [422, 422, 422]
        texts = [r.json()["detail"]["message"] for r in (r1, r2, r3)]
        assert texts == ["Faylni oʻqib boʻlmadi. ALGO tizimidan yuklab olingan .xlsx faylni yuklang", "Faylda «Qoldiqlar» varagʻi yoʻq. Eng soʻnggi faylni yuklab oling", "Fayl juda katta (eng koʻpi 5 MB)"], texts
    spy.assert_clean(names_of(world.students, "Группа", "Иван Owner"))
