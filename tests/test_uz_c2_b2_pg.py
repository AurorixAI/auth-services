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
