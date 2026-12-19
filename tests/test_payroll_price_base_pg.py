"""ALGO-64: «От какой цены считаем зарплату» - the rule (``student`` | ``group``) and the pay of a student with an individual price.

World W1 (``payroll_b1_helpers``): the group «Г» Mon / Wed / Fri, the shared month, 450 000, the rate 50 %, the divisor 12: one student at one lesson = 450 000 x 50 % / 12 = 18 750 (the price of the group);
a student with an individual price 360 000 gives 360 000 x 50 % / 12 = 15 000 at a lesson.  The numbers of the scenarios are the spec's (``PAYROLL_PRICE_BASE_SPEC.md`` С8); the expectation is worked out by hand in the
comment before the call and never adjusted.  The rule is chosen the way the owner does it: through the route, in the month BEFORE the one that is read (a change acts from the 1st day of the next month)."""
import pytest

from tests.no_sum import without_ids
from tests.payroll_b1_helpers import FRI, MON, WED, build, calc, choose, hold, line_of, save_sheet, clock, pg_session, needs_pg, client, ORG  # noqa: F401
from tests.payf_helpers import D, pay

pytestmark = [needs_pg, pytest.mark.time_limit(300)]

NOVEMBER_LESSONS = ["2026-11-02", "2026-11-04", "2026-11-06", "2026-11-09", "2026-11-11", "2026-11-13", "2026-11-16", "2026-11-18", "2026-11-20", "2026-11-23", "2026-11-25", "2026-11-27"]
DAY_OF = {"2026-11-02": MON, "2026-11-04": WED, "2026-11-06": FRI, "2026-11-09": MON, "2026-11-11": WED, "2026-11-13": FRI, "2026-11-16": MON, "2026-11-18": WED, "2026-11-20": FRI, "2026-11-23": MON,
          "2026-11-25": WED, "2026-11-27": FRI}


def price_base_body(c, value: str) -> dict:
    """The body of ``PUT /org/payroll/price-base`` the way the screen sends it: the choice and what the owner SAW (the answer of the reading ``GET``)."""
    d = c.get(f"{ORG}/payroll/price-base").json()
    return {"price_base": value, "expected": {"price_base": d["price_base"], "pending_from": d["pending"]["from_month"] if d["pending"] else None}}


def choose_base(w, clock, value: str, *, when: str = "2026-10-15 10:00") -> dict:
    """The owner chooses the base on ``when`` (a day BEFORE the month that is read) and the clock goes back where it was."""
    was = clock.state["now"]
    clock.set(when)
    owner = client(w, "owner")
    r = owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, value))
    assert r.status_code == 200, r.text
    clock.state["now"] = was
    return r.json()


def override(w, member, amount, valid_from: str = "2026-11-01"):
    r = client(w, "owner").put(f"/api/v1/auth/org/memberships/{member.id}/price-override", json={"amount": amount, "valid_from": valid_from, "reason": "По договорённости с семьёй", "confirm_unusual": True})
    assert r.status_code == 200, r.text
    return r


def held_november(w, g, people, days=NOVEMBER_LESSONS):
    for day in days:
        hold(w, g, people, day, DAY_OF[day])


def world(pg_session, clock, *, basis: str = "held", base: str = "student", students: int = 2):
    """Two students: ``people[0]`` is the one with the individual price (360 000 from 01.11, paid 360 000), ``people[1]`` pays the price of the group (paid 450 000); the clock is 27.11."""
    w, g, people, members = build(pg_session, clock, students=students, payers=[i for i in range(students) if i != 0])
    override(w, members[0], 360_000)
    pay(w, members[0], 360_000, D(2026, 11, 1))
    choose(w, basis)
    if base != "student":
        choose_base(w, clock, base)
    clock.set("2026-11-27 18:00")
    return w, g, people, members


# ------------------------------------------------------------------------------------------------ the rule: routes, roles, the first choice
def test_the_rule_reads_writes_and_acts_from_the_next_month_even_when_nothing_is_written(pg_session, clock):
    """С1: the centre has no sheet; the owner chooses ``group`` on 15.12: December stays ``student``, January is ``group``; the history says «с 1 января», the journal has the line."""
    w, g, people, members = build(pg_session, clock, students=1)
    clock.set("2026-12-15 10:00")
    owner = client(w, "owner")
    first = owner.get(f"{ORG}/payroll/price-base").json()
    assert (first["price_base"], first["since"], first["pending"], first["change_immediate"]) == ("student", None, None, False)
    assert first["label"] == "От какой цены считаем зарплату" and first["since_line"] == "От цены ученика · действует с самого начала"
    assert [(o["value"], o["title"]) for o in first["options"]] == [("student", "От цены ученика"), ("group", "От цены группы")]
    assert first["change_text"] == "Начнёт действовать с 1 января. Декабрь и прошлые месяцы не меняются."
    r = owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "group"))
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["price_base"], d["pending"]["price_base"], d["pending"]["from_month"], d["change_immediate"]) == ("student", "group", "2027-01", False)
    assert (d["pending_line"], d["cancel_label"]) == ("С 1 января: от цены группы", "Отменить смену с 1 января")
    from src.auth.payroll_service import PayrollService
    svc = PayrollService(pg_session)
    assert (svc.price_base_at(str(w.org.id), D(2026, 12, 1)), svc.price_base_at(str(w.org.id), D(2027, 1, 1)), svc.price_base_at(str(w.org.id), D(2026, 11, 1))) == ("student", "group", "student")
    lines = [x["text"] for x in owner.get(f"{ORG}/payroll/price-base/history").json()["items"]]
    assert lines == ["От какой цены считаем зарплату: от цены ученика → от цены группы (с января 2027)"]
    assert owner.get(f"{ORG}/payroll/basis/history").json()["items"] == []          # the journal of the basis does not carry the lines of this rule


def test_a_stale_expected_is_409_with_the_current_state_and_nothing_is_written(pg_session, clock):
    w, g, people, members = build(pg_session, clock, students=1)
    owner = client(w, "owner")
    stale = price_base_body(owner, "group")
    assert owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "group")).status_code == 200      # another window got there first
    r = owner.put(f"{ORG}/payroll/price-base", json=stale)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "PAYROLL_PRICE_BASE_CHANGED", r.text
    assert r.json()["detail"]["current"]["pending"]["from_month"] == "2026-12"
    assert owner.put(f"{ORG}/payroll/price-base", json={"price_base": "weird", "expected": stale["expected"]}).status_code == 422
    assert owner.put(f"{ORG}/payroll/price-base", json={"price_base": "group"}).status_code == 422            # no ``expected``


def test_the_value_in_force_does_not_withdraw_a_waiting_change_only_the_cancel_does(pg_session, clock):
    w, g, people, members = build(pg_session, clock, students=1)
    owner = client(w, "owner")
    assert owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "group")).status_code == 200
    again = owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "student"))              # the card in force is chosen again: NOTHING changes
    assert again.status_code == 200 and again.json()["pending"]["price_base"] == "group"
    assert owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "group")).json()["pending"]["price_base"] == "group"     # the same waiting value: nothing new
    gone = owner.delete(f"{ORG}/payroll/price-base/pending", params={"from": "2026-12"})
    assert gone.status_code == 200 and gone.json()["pending"] is None
    r = owner.delete(f"{ORG}/payroll/price-base/pending", params={"from": "2026-12"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "PAYROLL_PRICE_BASE_CHANGED"
    items = [x["text"] for x in owner.get(f"{ORG}/payroll/price-base/history").json()["items"]]
    assert len(items) == 2 and sum("отменена" in x for x in items) == 1 and sum("(с декабря 2026)" in x for x in items) == 1


def test_a_second_change_in_the_same_month_replaces_the_waiting_one(pg_session, clock):
    w, g, people, members = build(pg_session, clock, students=1)
    owner = client(w, "owner")
    owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "group"))
    d = owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "student"))
    assert d.json()["pending"]["price_base"] == "group"             # student is the value in force: no replacement, no new version
    from src.auth.centre_policy import CentrePolicy
    block = CentrePolicy.of(pg_session, w.org.id).block["payroll_price_base"]
    assert len(block) == 1 and block[0]["value"] == "group"


@pytest.mark.parametrize("who, status", [("admin", 403), ("A", 403)])
def test_the_rule_is_the_owners_alone(pg_session, clock, who, status):
    w, g, people, members = build(pg_session, clock, students=1)
    c = client(w, "owner" if who == "owner" else ("admin" if who == "admin" else "A"))
    for call in (lambda: c.get(f"{ORG}/payroll/price-base"), lambda: c.put(f"{ORG}/payroll/price-base", json={"price_base": "group", "expected": {"price_base": "student", "pending_from": None}}),
                 lambda: c.get(f"{ORG}/payroll/price-base/preview", params={"value": "group"}), lambda: c.delete(f"{ORG}/payroll/price-base/pending", params={"from": "2026-12"}),
                 lambda: c.get(f"{ORG}/payroll/price-base/history")):
        assert call().status_code == status


# ------------------------------------------------------------------------------------------------ С8: the numbers
def test_c1_an_individual_price_360000_twelve_lessons_both_bases(pg_session, clock):
    """Ц-1 ★ student: 12 x 360 000 x 50 % / 12 = 12 x 15 000 = 180 000; group: 12 x 18 750 = 225 000 (the line of the student with an individual price)."""
    out = {}
    for base in ("student", "group"):
        w, g, people, members = world(pg_session, clock, base=base)
        held_november(w, g, people)
        sheet = calc(w)
        out[base] = (line_of(sheet, people[0])["amount"], line_of(sheet, people[1])["amount"], sheet["price_base"], sheet["pay_header_words"])
    assert out["student"] == (180_000, 225_000, "student", "за все проведённые уроки · процент от цены ученика")
    assert out["group"] == (225_000, 225_000, "group", "за все проведённые уроки · процент от цены группы")


def test_c1_the_group_line_says_what_the_student_pays_and_does_not_say_individual(pg_session, clock):
    w, g, people, members = world(pg_session, clock, base="group")
    held_november(w, g, people, NOVEMBER_LESSONS[:3])
    sheet = calc(w)
    line, plain = line_of(sheet, people[0]), line_of(sheet, people[1])
    assert (line["monthly_fee"], line["price_source"], line.get("price_student_text"), line.get("group_price_missing", False)) == (450_000, "group", "ученик платит 360 000", False)
    assert (plain["monthly_fee"], plain["price_source"], plain.get("price_student_text")) == (450_000, "group", None)
    assert all(m["price"] == 450_000 and m["student_price"] == 360_000 for m in line["marks"] if m["state"] == "counted")
    assert all("student_price" not in m or m["student_price"] is None for m in plain["marks"])
    student_mode = world(pg_session, clock, base="student")
    w2, g2, p2, _ = student_mode
    held_november(w2, g2, p2, NOVEMBER_LESSONS[:3])
    own = line_of(calc(w2), p2[0])
    assert (own["monthly_fee"], own["price_source"], own.get("price_student_text")) == (360_000, "override", None)


def test_c2_an_individual_price_above_the_group_is_the_group_price(pg_session, clock):
    """Ц-2 individual 600 000, 11 lessons: student 11 x 600 000 x 50 % / 12 = 11 x 25 000 = 275 000; group 11 x 18 750 = 206 250."""
    out = {}
    for base in ("student", "group"):
        w, g, people, members = build(pg_session, clock, students=1, payers=[])
        override(w, members[0], 600_000)
        pay(w, members[0], 600_000, D(2026, 11, 1))
        choose(w, "held")
        if base == "group":
            choose_base(w, clock, "group")
        clock.set("2026-11-27 18:00")
        held_november(w, g, people, NOVEMBER_LESSONS[:11])
        sheet = calc(w)
        out[base] = (sheet["total_amount"], line_of(sheet, people[0]).get("price_student_text"))
    assert out == {"student": (275_000, None), "group": (206_250, "ученик платит 600 000")}


@pytest.mark.parametrize("basis", ["paid", "held"])
def test_c3_a_free_student_with_an_unpaid_past_month_in_the_common_month(pg_session, clock, basis):
    """Ц-3 ★ the student pays 0 from 01.11 and owes October (the accounting starts 01.10; the lesson of the next period is «не оплачено» by the prefix of «оплачено до»), 11 lessons.  student: 0 in both bases;
    group: 11 x 18 750 = 206 250 in both bases; the counter «не оплачено» is the old one (the student owes nothing for the lessons: 0)."""
    out = {}
    for base in ("student", "group"):
        w, g, people, members = build(pg_session, clock, students=1, payers=[], block={"accounting_start_date": "2026-10-01"})
        override(w, members[0], 0)
        choose(w, basis)
        if base == "group":
            choose_base(w, clock, "group")
        clock.set("2026-11-27 18:00")
        held_november(w, g, people, NOVEMBER_LESSONS[:11])
        sheet = calc(w)
        line = line_of(sheet, people[0])
        out[base] = (sheet["total_amount"], line["counted"], line["unpaid"], line.get("price_student_text"))
    assert out["student"] == (0, 0, 11, None) if basis == "paid" else out["student"] == (0, 11, 0, None)       # the world is real: «за оплаченные» the free lessons of the student are «не оплачено» by the prefix of «оплачено до»
    assert out["group"] == (206_250, 11, 0, "учится бесплатно")


def test_c4_a_group_without_a_common_price_is_paid_from_the_price_of_the_student_and_says_so(pg_session, clock):
    """Ц-4 the group has no price of its own (the first and the only price is the individual one): 12 x 500 000 x 50 % / 12 = 250 000 in both; group: ``group_price_missing`` and the line says so."""
    from src.models.auth import GroupPrice
    out = {}
    for base in ("student", "group"):
        w, g, people, members = build(pg_session, clock, students=1, payers=[])
        pg_session.query(GroupPrice).filter(GroupPrice.group_id == g.id).delete()
        pg_session.commit()
        override(w, members[0], 500_000)
        pay(w, members[0], 500_000, D(2026, 11, 1))
        choose(w, "held")
        if base == "group":
            choose_base(w, clock, "group")
        clock.set("2026-11-27 18:00")
        held_november(w, g, people)
        sheet = calc(w)
        line = line_of(sheet, people[0])
        out[base] = (sheet["total_amount"], line.get("group_price_missing", False), line.get("price_student_text"), line["price_source"])
    assert out["student"] == (250_000, False, None, "override")
    assert out["group"] == (250_000, True, "цена ученика: у группы цена не задана", "override")


# ------------------------------------------------------------------------------------------------ the month of January 2027
JAN = [("2027-01-01", FRI), ("2027-01-04", MON), ("2027-01-06", WED), ("2027-01-08", FRI), ("2027-01-11", MON), ("2027-01-13", WED), ("2027-01-15", FRI), ("2027-01-18", MON), ("2027-01-20", WED),
       ("2027-01-22", FRI), ("2027-01-25", MON), ("2027-01-27", WED), ("2027-01-29", FRI)]


def january(pg_session, clock, *, basis: str, base: str, students: int = 1, price_paid=None, individual: int = 360_000, group_price_from_16th=None, individual_from: str = "2027-01-01"):
    """The centre that starts the accounting on 01.01.2027; ``people[0]`` has the individual price (360 000 from 01.01), pays ``price_paid`` on 01.01 (``None``: all of it); the rate 50 %, the divisor 12."""
    w, g, people, members = build(pg_session, clock, students=students, payers=[], block={"accounting_start_date": "2027-01-01"})
    override(w, members[0], individual, individual_from)
    for i, m in enumerate(members):
        pay(w, m, (price_paid if price_paid is not None else individual) if i == 0 else 450_000, D(2027, 1, 1))
    if group_price_from_16th:
        from tests.pg_world import give_group_price
        give_group_price(pg_session, g, group_price_from_16th, valid_from=D(2027, 1, 16))
    choose(w, basis)
    if base != "student":
        choose_base(w, clock, base, when="2026-12-15 10:00")
    clock.set("2027-01-30 12:00")
    return w, g, people, members


def held_january(w, g, people, count: int = 13):
    for day, lesson in JAN[:count]:
        hold(w, g, people, day, lesson)


def test_c5_paid_basis_seven_lessons_are_covered_both_modes_count_six_unpaid(pg_session, clock):
    """Ц-5 основа «за оплаченные», январь 2027, пн-ср-пт (13 уроков), цена 360 000, оплачено 180 000: оплачено до 31 x 180 000 // 360 000 = 15 дней = 15.01, покрыто 7 уроков (1, 4, 6, 8, 11, 13, 15).
    student: 7 x 15 000 = 105 000; group: 7 x 18 750 = 131 250; «Не оплачено уроков: 6» в обоих."""
    out = {}
    for base in ("student", "group"):
        w, g, people, members = january(pg_session, clock, basis="paid", base=base, price_paid=180_000)
        held_january(w, g, people)
        sheet = calc(w, "2027-01")
        line = line_of(sheet, people[0])
        out[base] = (line["amount"], line["counted"], line["unpaid"], [x["message"] for x in line["warnings"] if x["code"] == "UNPAID_LESSONS"], sheet["price_base"])
    assert out["student"] == (105_000, 7, 6, ["Не оплачено уроков: 6"], "student")
    assert out["group"] == (131_250, 7, 6, ["Не оплачено уроков: 6"], "group")


def test_c9_the_group_price_that_starts_on_the_16th_is_the_price_of_the_period_first_day(pg_session, clock):
    """Ц-9 цена группы 450 000 с начала и 480 000 с 16.01; индивидуальная 360 000; 8 уроков (1 .. 18 января): student 8 x 15 000 = 120 000; group 8 x 18 750 = 150 000 (цена периода — цена его первого дня),
    как у ученика без индивидуальной цены (второй ученик: 8 x 18 750 = 150 000)."""
    out = {}
    for base in ("student", "group"):
        w, g, people, members = january(pg_session, clock, basis="held", base=base, students=2, group_price_from_16th=480_000)
        held_january(w, g, people, 8)
        sheet = calc(w, "2027-01")
        out[base] = (line_of(sheet, people[0])["amount"], line_of(sheet, people[1])["amount"])
    assert out == {"student": (120_000, 150_000), "group": (150_000, 150_000)}


def test_c16_the_first_price_of_the_group_typed_in_the_middle_of_the_period_equals_the_line_without_an_individual_price(pg_session, clock):
    """Ц-16 у группы нет цены, индивидуальная с 01.01 (360 000), первая цена группы 450 000 назначена с 10.01: у ученика без индивидуальной цены период январь стоит 450 000 («первая цена действует с начала»):
    8 уроков x 18 750 = 150 000; group: у ученика с индивидуальной ценой те же 150 000 (не цена ученика и не ноль)."""
    from src.models.auth import GroupPrice
    from tests.pg_world import give_group_price

    w, g, people, members = build(pg_session, clock, students=2, payers=[], block={"accounting_start_date": "2027-01-01"})
    pg_session.query(GroupPrice).filter(GroupPrice.group_id == g.id).delete()
    pg_session.commit()
    override(w, members[0], 360_000, "2027-01-01")
    pay(w, members[0], 360_000, D(2027, 1, 1))
    give_group_price(pg_session, g, 450_000, valid_from=D(2027, 1, 10))
    pay(w, members[1], 450_000, D(2027, 1, 10))
    choose(w, "held")
    choose_base(w, clock, "group", when="2026-12-15 10:00")
    clock.set("2027-01-30 12:00")
    held_january(w, g, people, 8)
    sheet = calc(w, "2027-01")
    plain, own = line_of(sheet, people[1]), line_of(sheet, people[0])
    assert (plain["amount"], own["amount"], own.get("group_price_missing", False), own["monthly_fee"]) == (150_000, 150_000, False, 450_000)
    assert own.get("price_student_text") == "ученик платит 360\u00a0000"


def test_c10_a_saved_january_stays_from_the_group_price_when_the_rule_is_turned_back_and_the_month_is_reopened(pg_session, clock):
    """Ц-10 январь сохранён при group; в феврале ключ вернули на student (с марта); январь пересчитан: по-прежнему 3 x 18 750 = 56 250 у ученика с индивидуальной ценой (правило ЕГО месяца)."""
    w, g, people, members = january(pg_session, clock, basis="held", base="group")
    held_january(w, g, people, 3)
    assert save_sheet(w, "2027-01").status_code == 201
    clock.set("2027-02-10 10:00")
    choose_base(w, clock, "student", when="2027-02-10 10:00")
    clock.set("2027-03-02 10:00")
    sheet = calc(w, "2027-01")
    assert (line_of(sheet, people[0])["amount"], sheet["price_base"]) == (56_250, "group")
    saved = client(w, "owner").get(f"{ORG}/payroll/sheets", params={"month": "2027-01"}).json()[0]
    assert (saved["price_base"], saved["pay_header_words"]) == ("group", "за все проведённые уроки · процент от цены группы")


def test_c6_the_owner_chooses_group_on_the_15th_december_and_nothing_closed_moves(pg_session, clock):
    """Ц-6 ★ владелец 15.12 выбирает group: ноябрь (сохранённая ведомость) и декабрь не меняются, ночная сверка видит 0; январь — от цены группы, у листа price_base = group, преподаватель видит новую сумму.
    Ноябрь: 12 x 15 000 = 180 000 (student); январь: 3 урока x 18 750 = 56 250."""
    w, g, people, members = world(pg_session, clock, base="student", students=1)
    held_november(w, g, people)
    assert save_sheet(w).status_code == 201
    clock.set("2026-12-15 10:00")
    owner = client(w, "owner")
    assert owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "group")).status_code == 200
    saved = owner.get(f"{ORG}/payroll/sheets", params={"month": "2026-11"}).json()[0]
    assert (saved["total_amount"], saved["price_base"], saved["stale"]) == (180_000, "student", False)
    assert calc(w, "2026-11")["total_amount"] == 180_000 and calc(w, "2026-12")["price_base"] == "student"
    from src.auth import money_reconcile as mr
    clock.set("2027-01-10 10:00")
    out = mr.run(pg_session, only=[w.org.id])
    assert out["findings"] == 0, out
    for day, lesson in JAN[:3]:
        hold(w, g, people, day, lesson)
    jan = calc(w, "2027-01")
    assert (jan["price_base"], jan["total_amount"]) == ("group", 56_250)
    assert save_sheet(w, "2027-01").status_code == 201
    mine = client(w, "A").get(f"{ORG}/me/payroll", params={"month": "2027-01"})
    assert mine.status_code == 200 and mine.json()["total"] == 56_250, mine.text


def test_c7_a_pending_change_cancelled_on_the_20th_leaves_january_from_the_price_of_the_student(pg_session, clock):
    w, g, people, members = world(pg_session, clock, base="student", students=1)
    clock.set("2026-12-15 10:00")
    owner = client(w, "owner")
    owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "group"))
    clock.set("2026-12-20 10:00")
    assert owner.delete(f"{ORG}/payroll/price-base/pending", params={"from": "2027-01"}).status_code == 200
    clock.set("2027-01-10 10:00")
    for day, lesson in JAN[:3]:
        hold(w, g, people, day, lesson)
    jan = calc(w, "2027-01")
    assert (jan["price_base"], jan["total_amount"]) == ("student", 45_000)       # 3 x 15 000


def test_the_rule_of_a_month_is_read_once_and_a_save_of_that_month_writes_it(pg_session, clock):
    """С4: the sheet keeps the base it was saved with; a recalculation (PATCH) of a saved sheet writes the base of the month; the Excel says it in the header."""
    w, g, people, members = january(pg_session, clock, basis="held", base="group")
    held_january(w, g, people, 3)
    r = save_sheet(w, "2027-01")
    assert r.status_code == 201 and r.json()["price_base"] == "group"
    sheet_id = r.json()["id"]
    owner = client(w, "owner")
    patched = owner.patch(f"{ORG}/payroll/sheets/{sheet_id}", json={"revision": r.json()["revision"], "recalculate": True, "expected_fingerprint": r.json()["source_fingerprint"]})
    assert patched.status_code == 200 and patched.json()["price_base"] == "group", patched.text
    export = owner.get(f"{ORG}/payroll/sheets/{sheet_id}/export.xlsx")
    assert export.status_code == 200
    import io
    import openpyxl
    book = openpyxl.load_workbook(io.BytesIO(export.content))
    cells = [str(c.value) for row in book.worksheets[0].iter_rows() for c in row if c.value is not None]
    assert any("процент от цены группы" in c for c in cells)
    assert any(c == "ученик платит 360\u00a0000" for c in [str(cell.comment.text).strip() for row in book.worksheets[0].iter_rows() for cell in row if cell.comment] ), "the comment of the price cell"
    assert 450000 in [c.value for row in book.worksheets[0].iter_rows() for c in row]


# ------------------------------------------------------------------------------------------------ packages, the estimate, the windows, the preview
@pytest.mark.parametrize("base, total", [
    # packages of 8, the package of the group 400 000 (a lesson 50 000), the student's individual 320 000 (a lesson 40 000), 50 %, 8 lessons held:
    # student: 8 x 320 000 x 50 % / 8 = 8 x 20 000 = 160 000;  group: 8 x 400 000 x 50 % / 8 = 8 x 25 000 = 200 000
    ("student", 160_000),
    ("group", 200_000),
])
def test_c12_a_package_student_with_an_individual_price(pg_session, clock, base, total):
    w, g, people, members = build(pg_session, clock, students=1, price=400_000, payers=[], block={"period_mode": "lessons", "lessons_per_payment": 8})
    override(w, members[0], 320_000)
    pay(w, members[0], 320_000, D(2026, 11, 1))
    choose(w, "held")
    if base == "group":
        choose_base(w, clock, "group")
    clock.set("2026-11-27 18:00")
    held_november(w, g, people, NOVEMBER_LESSONS[:8])
    assert calc(w)["total_amount"] == total


@pytest.mark.parametrize("basis", ["paid", "held"])
def test_c3_packages_a_free_student_whose_calendar_months_before_the_packages_are_unpaid(pg_session, clock, basis):
    """Ц-3 (пакеты): октябрь по календарю не оплачен (долг), с 01.11 пакеты по 12 уроков за 450 000 (урок 37 500, преподавателю 450 000 x 50 % / 12 = 18 750), цена ученика с 01.11 — 0; проведено 11.
    student: 0 в обеих основах; group: 11 x 18 750 = 206 250 в обеих."""
    out = {}
    for base in ("student", "group"):
        w, g, people, members = build(pg_session, clock, students=1, payers=[], block={"accounting_start_date": "2026-10-01"})
        override(w, members[0], 0)
        clock.set("2026-11-01 09:00")
        r = client(w, "owner").put("/api/v1/auth/org/settings/payments", json={"period_mode": "lessons", "lessons_per_payment": 12})
        assert r.status_code == 200, r.text
        choose(w, basis)
        if base == "group":
            choose_base(w, clock, "group")
        clock.set("2026-11-27 18:00")
        held_november(w, g, people, NOVEMBER_LESSONS[:11])
        sheet = calc(w)
        line = line_of(sheet, people[0])
        out[base] = (sheet["total_amount"], line["counted"], line["unpaid"])
    assert out["student"] == (0, 0, 11) if basis == "paid" else out["student"] == (0, 11, 0)
    assert out["group"] == (206_250, 11, 0)


def test_c11_the_estimate_of_a_substitute_is_the_line_of_the_sheet_in_both_modes_a_free_student_with_a_debt_included(pg_session, clock):
    """Ц-11 оценка замены = строка ведомости того же урока: бесплатный ученик с долгом (основа «за оплаченные»), урок пятницы 27.11 (его ещё не провели).  Мир как в Ц-3.
    student: 0 (бесплатный ученик, цена 0, урок не оплачен); group: 450 000 x 50 % / 12 = 18 750 — столько же даёт строка ведомости за проведённый урок этого дня."""
    from src.auth import payroll_estimate
    from src.auth.service import AuthService

    out = {}
    for base in ("student", "group"):
        w, g, people, members = build(pg_session, clock, students=1, payers=[], block={"accounting_start_date": "2026-10-01"})
        override(w, members[0], 0)
        choose(w, "paid")
        if base == "group":
            choose_base(w, clock, "group")
        clock.set("2026-11-27 18:00")
        held_november(w, g, people, NOVEMBER_LESSONS[:11])
        estimate = payroll_estimate.substitute_pay_estimates(AuthService(pg_session), w.org.id, g, FRI, "2026-11-27", 600, [w.A.id], is_owner=True)[w.A.id]["amount"]
        hold(w, g, people, "2026-11-27", FRI)
        sheet = calc(w)
        mark_sum = sheet["total_amount"]
        out[base] = (estimate, mark_sum)
    assert out["student"] == (0, 0)
    assert out["group"] == (18_750, 12 * 18_750)
    # and for a student with an individual price (both paid): the estimate = the share of the lesson of the sheet
    for base, expect in (("student", 15_000 + 18_750), ("group", 18_750 + 18_750)):
        w, g, people, members = world(pg_session, clock, base=base)
        estimate = payroll_estimate.substitute_pay_estimates(AuthService(pg_session), w.org.id, g, FRI, "2026-11-27", 600, [w.A.id], is_owner=True)[w.A.id]["amount"]
        assert estimate == expect


def test_c14_the_windows_of_the_prices_name_the_rule_without_a_sum(pg_session, clock):
    """Ц-14 окна цены: без ожидающей смены в каждом режиме; группа, где у всех индивидуальная цена (оба режима); при ожидающей смене — фраза «До 1 января … с 1 января …»; группа без цены — фраза student."""
    w, g, people, members = build(pg_session, clock, students=2, payers=[])
    owner = client(w, "owner")
    API_ = "/api/v1/auth"

    def individual(member):
        r = owner.put(f"{API_}/org/memberships/{member.id}/price-override", params={"dry_run": "true"}, json={"amount": 360_000, "valid_from": "2026-11-26", "reason": "По договорённости с семьёй"})
        assert r.status_code == 200, r.text
        return r.json()["teacher_share"]["text"]

    def group_window():
        r = owner.put(f"{API_}/org/groups/{g.id}/price", params={"dry_run": "true"}, json={"amount": 500_000, "valid_from": "2026-11-26"})
        assert r.status_code == 200, r.text
        return r.json()["teacher_share"]["text"]

    nb = " "
    student_i = f"Зарплата преподавателя считается от цены ученика{nb}— за этого ученика она изменится."
    group_i = f"Зарплата преподавателя считается от цены группы{nb}— индивидуальная цена её не меняет."
    student_g = f"Зарплата преподавателя считается от цены ученика{nb}— она изменится за учеников без индивидуальной цены."
    group_g = f"Зарплата преподавателя считается от цены группы{nb}— она изменится за всех учеников группы, в том числе с индивидуальной ценой."
    assert (individual(members[0]), group_window()) == (student_i, student_g)
    override(w, members[0], 360_000, "2026-11-26")
    assert group_window() == student_g                           # one of two has an individual price
    override(w, members[1], 360_000, "2026-11-26")
    assert group_window() == f"У всех 2 учеников индивидуальная цена{nb}— зарплата преподавателя не изменится."
    choose_base(w, clock, "group", when="2026-10-15 10:00")
    clock.set("2026-12-02 10:00")                                  # the rule «group» is in force
    assert (individual(members[0]), group_window()) == (group_i, f"У всех 2 учеников индивидуальная цена{nb}— цена группы меняет только зарплату преподавателя.")
    # a pending change (student from 01.01) in both windows
    owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "student"))
    pending = f"До 1{nb}января зарплата преподавателя считается от цены группы, с 1{nb}января{nb}— от цены ученика."
    assert (individual(members[0]), group_window()) == (pending, pending)
    # a group without a price of its own: the phrase of the student whatever the rule is
    from src.models.auth import GroupPrice
    owner.delete(f"{ORG}/payroll/price-base/pending", params={"from": "2027-01"})
    pg_session.query(GroupPrice).filter(GroupPrice.group_id == g.id).delete()
    pg_session.commit()
    assert individual(members[0]) == student_i
    # the roles: an administrator without the right to money is refused
    assert client(w, "admin").put(f"{API_}/org/memberships/{members[0].id}/price-override", params={"dry_run": "true"}, json={"amount": 1, "valid_from": "2026-12-02", "reason": "x"}).status_code in (403, 404)


def test_c8_the_preview_says_what_changes_in_the_words_of_the_server_and_writes_nothing(pg_session, clock):
    """Ц-8 семь учеников по 360 000, полный ноябрь, у каждого 12 засчитанных уроков (основа «за все», ставка 50 %): student -> group: 7 x 12 x (18 750 - 15 000) = 7 x 45 000 = 315 000 больше.
    Остальной центр (второй преподаватель) даёт 2 865 000 — здесь он не нужен: разница 315 000 та же; суммы: 7 x 180 000 = 1 260 000 до, 7 x 225 000 = 1 575 000 после."""
    w, g, people, members = build(pg_session, clock, students=7, payers=[])
    for m in members:
        override(w, m, 360_000)
        pay(w, m, 360_000, D(2026, 11, 1))
    choose(w, "held")
    clock.set("2026-11-27 18:00")
    held_november(w, g, people)
    clock.set("2026-12-02 10:00")
    owner = client(w, "owner")
    from sqlalchemy import text
    tables = ("payroll_sheets", "payroll_payouts", "student_payments", "student_writeoffs", "org_money_audit", "organizations")
    marks = {t: pg_session.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in tables}
    settings_before = pg_session.execute(text("SELECT settings::text FROM organizations")).scalars().all()
    nb = " "
    r = owner.get(f"{ORG}/payroll/price-base/preview", params={"value": "group"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["change_text"] == f"Начнёт действовать с 1{nb}января. Декабрь и прошлые месяцы не меняются."
    assert d["students_text"] == f"У 7{nb}учеников сейчас индивидуальная цена."
    assert d["example_text"] == f"Пример за ноябрь по текущим данным: зарплата 1{nb}575{nb}000 вместо 1{nb}260{nb}000{nb}сум, на 315{nb}000 больше."
    assert d["lines"] == [d["change_text"], d["students_text"], d["example_text"]] and (d["same"], d["cancels"], d["button"]) == (False, False, f"Изменить с 1{nb}января")
    assert {t: pg_session.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in tables} == marks
    assert pg_session.execute(text("SELECT settings::text FROM organizations")).scalars().all() == settings_before
    # the way back: «меньше»; the value in force without a waiting change: nothing to say; a wrong value: 422
    owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "group"))
    same = owner.get(f"{ORG}/payroll/price-base/preview", params={"value": "student"}).json()
    assert (same["same"], same["cancels"], same["lines"], same["button"]) == (True, True, ["Смена с 1 января отменится."], "Оставить как сейчас")
    assert owner.get(f"{ORG}/payroll/price-base/preview", params={"value": "weird"}).status_code == 422


def test_c8_the_preview_for_the_way_back_says_less_and_no_individual_prices_means_nothing_changes(pg_session, clock):
    w, g, people, members = world(pg_session, clock, base="group", students=1)
    held_november(w, g, people)
    clock.set("2026-12-02 10:00")
    owner = client(w, "owner")
    nb = " "
    d = owner.get(f"{ORG}/payroll/price-base/preview", params={"value": "student"}).json()
    assert d["example_text"] == f"Пример за ноябрь по текущим данным: зарплата 180{nb}000 вместо 225{nb}000{nb}сум, на 45{nb}000 меньше.", d
    w2, g2, p2, _ = build(pg_session, clock, students=1)
    choose(w2, "held")
    clock.set("2026-12-02 10:00")
    none = client(w2, "owner").get(f"{ORG}/payroll/price-base/preview", params={"value": "group"}).json()
    assert (none["students"], none["students_text"], none["example_text"]) == (0, "Учеников с индивидуальной ценой сейчас нет: зарплата не изменится.", None)


def test_the_preview_names_the_groups_without_a_price_only_for_the_move_to_group_and_without_a_basis_has_no_example(pg_session, clock):
    from src.models.auth import GroupPrice

    w, g, people, members = build(pg_session, clock, students=1, payers=[])
    override(w, members[0], 360_000)
    pg_session.query(GroupPrice).filter(GroupPrice.group_id == g.id).delete()
    pg_session.commit()
    owner = client(w, "owner")                                        # the basis is NOT chosen: no example, the rest is said
    d = owner.get(f"{ORG}/payroll/price-base/preview", params={"value": "group"}).json()
    assert d["groups_text"] == "В 1 группе цена группы не задана: там зарплата считается от цены ученика." and d["example_text"] is None and d["students"] == 0       # no price of the group: nobody «differs»
    assert owner.get(f"{ORG}/payroll/price-base/preview", params={"value": "student"}).json()["same"] is True


def test_the_race_of_a_change_and_a_save_of_the_first_day_of_the_month_meets_in_one_order(pg_session, clock):
    """Ц-15: the change at 31.12 23:59:59 acts from 01.01; the sheet of January saved at 00:00:01 is the sheet of ``group`` and the rule of its month says the same."""
    w, g, people, members = january(pg_session, clock, basis="held", base="student")
    clock.set("2026-12-31 23:59:59")
    owner = client(w, "owner")
    assert owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "group")).json()["pending"]["from_month"] == "2027-01"
    clock.set("2027-01-01 00:00:01")
    assert owner.get(f"{ORG}/payroll/price-base").json()["price_base"] == "group"
    clock.set("2027-01-01 12:30")
    hold(w, g, people, "2027-01-01", FRI)
    saved = save_sheet(w, "2027-01")
    assert saved.status_code == 201 and saved.json()["price_base"] == "group"
    from src.auth.payroll_service import PayrollService
    assert PayrollService(pg_session).price_base_at(str(w.org.id), D(2027, 1, 1)) == "group"


def test_a_recalculation_and_a_save_take_the_lock_of_the_basis_shared_before_they_collect_and_a_change_takes_it_exclusive(pg_session, clock, monkeypatch):
    from src.auth.payroll_price_base import PriceBaseService
    from src.auth.payroll_service import PayrollService

    w, g, people, members = january(pg_session, clock, basis="held", base="group")
    hold(w, g, people, "2027-01-01", FRI)
    saved = save_sheet(w, "2027-01").json()
    assert saved["price_base"] == "group"
    log = []
    lock, collect = PayrollService._lock_basis, PayrollService._collect
    monkeypatch.setattr(PayrollService, "_lock_basis", lambda self, org_id, *, shared: (log.append(("lock", shared)), lock(self, org_id, shared=shared))[1])
    monkeypatch.setattr(PayrollService, "_collect", lambda self, *a, **kw: (log.append(("collect",)), collect(self, *a, **kw))[1])
    r = client(w, "owner").patch(f"{ORG}/payroll/sheets/{saved['id']}", json={"revision": saved["revision"], "recalculate": True, "expected_fingerprint": saved["source_fingerprint"]})
    assert r.status_code == 200, r.text
    assert log.index(("lock", True)) < log.index(("collect",)) and ("lock", False) not in log
    log.clear()
    client(w, "owner").put(f"{ORG}/payroll/price-base", json=price_base_body(client(w, "owner"), "student"))
    assert log[0] == ("lock", False)
    assert PriceBaseService is not None


def test_the_other_order_a_sheet_saved_before_the_change_keeps_its_base_and_the_night_finds_nothing(pg_session, clock):
    """Ц-15 (the other order): the sheet of November is saved at 30.11 23:59:58, the change is written at 23:59:59 and acts from 01.12: the sheet stays ``student``, the rule of November is ``student``, the night has nothing."""
    from src.auth import money_reconcile as mr

    w, g, people, members = world(pg_session, clock, base="student", students=1)
    held_november(w, g, people)
    clock.set("2026-11-30 23:59:58")
    assert save_sheet(w).status_code == 201
    clock.set("2026-11-30 23:59:59")
    owner = client(w, "owner")
    assert owner.put(f"{ORG}/payroll/price-base", json=price_base_body(owner, "group")).json()["pending"]["from_month"] == "2026-12"
    clock.set("2026-12-02 10:00")
    saved = owner.get(f"{ORG}/payroll/sheets", params={"month": "2026-11"}).json()[0]
    assert (saved["price_base"], saved["total_amount"], saved["stale"]) == ("student", 180_000, False)
    assert mr.run(pg_session, only=[w.org.id])["findings"] == 0


def test_the_night_finds_a_closed_sheet_whose_base_is_not_the_rule_of_its_month():
    import uuid
    from src.auth import money_reconcile as mr

    org = uuid.uuid4()
    assert mr.check_price_base(org, uuid.uuid4(), "2026-11", "student", "student") is None
    found = mr.check_price_base(org, "s1", "2026-11", "student", "group")
    assert (found.invariant, found.subject_key, found.details["what"]) == ("I-3", "sheet-price-base:s1", "price_base")


# ------------------------------------------------------------------------------------------------ the closed month and the individual price backdated
def _backdated(w, member, amount: int):
    return client(w, "owner").put(f"/api/v1/auth/org/memberships/{member.id}/price-override", json={"amount": amount, "valid_from": "2026-11-01", "reason": "Исправление договорённости", "confirm_unusual": True, "correction": True,
                                                                                                    "correction_reason": "Опечатка в сумме"})


def test_probe_a_basis_held_an_individual_price_backdated_into_a_closed_month_in_group_mode_does_not_move_the_sheet(pg_session, clock):
    """(а) основа «за все проведённые», group: цена ученика задним числом в закрытый месяц — зарплата и отпечаток листа те же (отказ «закрытый месяц зарплаты» не срабатывает), счёт ученика пересчитан,
    подпись листа «на момент расчёта» (ученик платит 360 000 в листе, цена в счёте стала 300 000)."""
    w, g, people, members = world(pg_session, clock, base="group", students=1)
    held_november(w, g, people)
    assert save_sheet(w).status_code == 201
    clock.set("2026-12-03 10:00")
    saved = save_sheet(w)                                             # saved after the month is over: the month is CLOSED (``closed_period``)
    assert saved.status_code == 201
    before = calc(w, "2026-11")
    r = _backdated(w, members[0], 300_000)
    assert r.status_code == 200, r.text
    after = calc(w, "2026-11")
    assert (after["source_fingerprint"], after["total_amount"]) == (before["source_fingerprint"], 225_000)
    assert client(w, "owner").get(f"{ORG}/payroll/sheets", params={"month": "2026-11"}).json()[0]["stale"] is False
    kept = client(w, "owner").get(f"{ORG}/payroll/sheets/{saved.json()['id']}").json()
    assert line_of(kept, people[0]).get("price_student_text") == "ученик платит 360 000"
    from src.auth.payments_service import PaymentService
    assert PaymentService(pg_session)._row(w.org.id, members[0].id).price.amount == 300_000


@pytest.mark.parametrize("base", ["student", "group"])
def test_probe_b_the_closed_month_after_the_same_change_student_refuses_group_does_not_move_the_sheet(pg_session, clock, base):
    """(б) LEDGER-FREEZE Д (ALGO-70; was: a FACT that did not match the spec - the refusal «закрытый месяц зарплаты» did not fire on a correction of the price of a student in either rule, because the lessons are priced by the
    account, not by the replaced price books).  Now the write itself is measured: «от цены ученика» - the sheet of the closed month moves (12 x 15 000 = 180 000 -> 12 x 12 500 = 150 000) -> 409 ``PERIOD_CLOSED``
    (window and write), the price stays 360 000; «от цены группы» - the price of the student is not in the pay (225 000 and the same fingerprint) -> 200, the sheet is not «данные изменились».  The scenarios of the
    whole table: ``test_ledger_freeze_closed_sheets_pg``."""
    w, g, people, members = world(pg_session, clock, basis="held", base=base, students=1)
    held_november(w, g, people)
    assert save_sheet(w).status_code == 201
    clock.set("2026-12-03 10:00")
    assert save_sheet(w).status_code == 201                          # saved after the month is over: the month is CLOSED
    owner = client(w, "owner")
    if base == "student":
        for dry in (True, False):
            r = owner.put(f"/api/v1/auth/org/memberships/{members[0].id}/price-override", params={"dry_run": "true"} if dry else None,
                          json={"amount": 300_000, "valid_from": "2026-11-01", "reason": "Исправление договорённости", "confirm_unusual": True, "correction": True, "correction_reason": "Опечатка в сумме"})
            d = r.json()["detail"]
            assert r.status_code == 409 and (d["code"], d["month"], d["can_reopen"]) == ("PERIOD_CLOSED", "2026-11", True), r.text
        assert owner.get(f"/api/v1/auth/org/memberships/{members[0].id}/price-override").json()["price"]["amount"] == 360_000
        assert calc(w)["total_amount"] == 180_000 and owner.get(f"{ORG}/payroll/sheets", params={"month": "2026-11"}).json()[0]["stale"] is False
    else:
        assert _backdated(w, members[0], 300_000).status_code == 200
        assert owner.get(f"{ORG}/payroll/sheets", params={"month": "2026-11"}).json()[0]["stale"] is False


# ------------------------------------------------------------------------------------------------ the pure choice of the price
@pytest.mark.parametrize("price, base, group_price, expect", [
    (None, "group", 450_000, (None, None, False)),
    (None, "student", None, (None, None, False)),
])
def test_pay_price_a_lesson_without_a_price(price, base, group_price, expect):
    from src.auth import payroll_engine as engine
    assert engine.pay_price(price, base, group_price) == expect


def test_pay_price_the_two_objects_the_rules_of_the_base():
    from src.auth import billing_ledger as bl, payroll_engine as engine, pricing

    def both(amount, group_amount):
        return [bl.PriceInfo(amount, "override", None, group_amount), pricing.Price(amount, "override", None, group_amount)]

    for p in both(360_000, 450_000):
        assert engine.pay_price(p, "student", None) == (360_000, 360_000, False)
        assert engine.pay_price(p, "group", None) == (450_000, 360_000, False)          # a price below the group
    for p in both(600_000, 450_000):
        assert engine.pay_price(p, "group", None) == (450_000, 600_000, False)          # above the group: exactly the group
    for p in both(0, 450_000):
        assert engine.pay_price(p, "group", None) == (450_000, 0, False)                # free: the group
    for p in both(500_000, None):
        assert engine.pay_price(p, "group", None) == (500_000, 500_000, True)           # the group has no price: the price of the student, said aloud
        assert engine.pay_price(p, "group", 450_000) == (450_000, 500_000, False)       # the first price of the group typed in the middle of the period stands in
    assert engine.pay_price(bl.PriceInfo(450_000, "group", None, 450_000), "group", None) == (450_000, 450_000, False)


def test_the_first_price_of_a_group_for_a_period_reads_only_the_rows_of_the_group():
    from datetime import date
    from uuid import uuid4

    from src.auth import pricing

    gid, mid = uuid4(), uuid4()
    books = pricing.PriceBooks({gid: pricing.GroupBook([(date(2027, 1, 10), 450_000), (date(2027, 2, 1), 500_000)])}, {mid: pricing.OverrideBook([(date(2027, 1, 1), 360_000, "x")])})
    assert books.first_group_price(gid, date(2027, 1, 1), date(2027, 1, 31)) == 450_000       # the earliest row inside the period
    assert books.first_group_price(gid, date(2027, 1, 1), date(2027, 1, 9)) is None             # the row begins after the period
    assert books.first_group_price(gid, date(2027, 1, 12), date(2027, 1, 31)) == 450_000       # the row on the day
    assert books.first_group_price(gid, date(2026, 12, 1), None) == 450_000                    # no end (a lesson before the accounting)
    assert books.price(mid, gid, date(2027, 1, 1)).group_amount is None                         # why the object alone cannot tell: the individual price hides the missing group one


def test_the_hint_of_the_unit_of_the_teacher_is_the_servers_by_the_base_of_the_month(pg_session, clock):
    """С7, review П7: group: «Цена группы за месяц ÷ 12 уроков × ваш процент», student: «Цена ученика за месяц ÷ 12 уроков × ваш процент» (the divisor is the real one, a no-break space before «уроков»); no price and no name of a student in either."""
    out = {}
    for base in ("student", "group"):
        w, g, people, members = world(pg_session, clock, base=base)
        held_november(w, g, people, NOVEMBER_LESSONS[:3])
        r = client(w, "A").get(f"{ORG}/me/payroll/profile", params={"month": "2026-11"})
        assert r.status_code == 200, r.text
        body = r.json()
        out[base] = (base, body["groups"][0]["unit"].get("hint"), body["groups"][0]["unit"]["label"], body["rule_text"])
        assert "360" not in without_ids(r.text) and "Ученик" not in r.text          # no price and no name of a student reaches the teacher
    assert out["student"][:3] == ("student", "Цена ученика за месяц ÷ 12\u00a0уроков × ваш процент", "За ученика на уроке")
    assert out["group"][:3] == ("group", "Цена группы за месяц ÷ 12\u00a0уроков × ваш процент", "За ученика на уроке")
    assert out["group"][3] == out["student"][3]


# ------------------------------------------------------------------------------------------------ the transfer and the series
@pytest.mark.parametrize("base, amount_a, amount_b", [
    # Ц-13 перевод 19.11 из А (450 000; индивидуальная 360 000) в Б (600 000); по 4 урока (А: 11 13 16 18 ноября; Б: 19 21 24 26 ноября), основа «за все проведённые», 50 %, делитель 12:
    # student: А 4 x 360 000 x 50 % / 12 = 60 000; Б 4 x 600 000 x 50 % / 12 = 100 000;   group: А 4 x 450 000 x 50 % / 12 = 75 000; Б 100 000
    ("student", 60_000, 100_000),
    ("group", 75_000, 100_000),
])
def test_c13_a_transfer_the_old_group_by_its_price_the_new_group_by_its_own(pg_session, clock, base, amount_a, amount_b):
    from decimal import Decimal

    from src.models.auth import PayrollRate
    from tests.payf_helpers import build_org
    from tests.pg_world import give_group_price
    from tests.test_transfer_proration_pg import member, transfer, world3
    from tests.payroll_b1_helpers import calc as pcalc

    w = build_org(pg_session)
    a, b, s, m = world3(w, clock, price=450_000, paid=0)
    give_group_price(pg_session, b, 600_000, valid_from=D(2026, 11, 1))
    pg_session.add(PayrollRate(org_id=w.org.id, teacher_id=w.A.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=w.owner.id))
    pg_session.add(PayrollRate(org_id=w.org.id, teacher_id=w.B.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=w.owner.id))
    pg_session.commit()
    override(w, m, 360_000, "2026-11-11")
    choose(w, "held")
    if base == "group":
        choose_base(w, clock, "group")
    for day, lesson in (("2026-11-11", "a3"), ("2026-11-13", "a5"), ("2026-11-16", "a1"), ("2026-11-18", "a3")):
        clock.set(f"{day} 20:30")
        hold(w, a, [s], day, lesson)
    clock.set("2026-11-19 12:00")
    transfer(w, s, a, b)
    for day, lesson in (("2026-11-19", "b4"), ("2026-11-21", "b6"), ("2026-11-24", "b2"), ("2026-11-26", "b4")):
        clock.set(f"{day} 20:30")
        hold(w, b, [s], day, lesson)
    clock.set("2026-11-27 12:00")
    assert pcalc(w, teacher=w.A)["total_amount"] == amount_a
    assert pcalc(w, teacher=w.B)["total_amount"] == amount_b


@pytest.mark.load          # an ABSOLUTE bound of time: out of the general run (rule 206); run alone: scripts/test_fast.sh -m load tests/test_payroll_price_base_pg.py
def test_the_preview_of_a_centre_of_300_students_answers_within_two_seconds(pg_session, clock):
    import time

    w, g, people, members = build(pg_session, clock, students=300, payers=[])
    for m in members[:60]:
        override(w, m, 360_000)
    choose(w, "held")
    clock.set("2026-11-27 18:00")
    held_november(w, g, people, NOVEMBER_LESSONS[:3])
    clock.set("2026-12-02 10:00")
    owner = client(w, "owner")
    best = None
    for _ in range(3):
        pg_session.expire_all()
        start = time.perf_counter()
        r = owner.get(f"{ORG}/payroll/price-base/preview", params={"value": "group"})
        took = time.perf_counter() - start
        assert r.status_code == 200, r.text
        best = took if best is None else min(best, took)
    assert r.json()["students"] == 60 and r.json()["example_text"] is not None
    assert best <= 2.0, best


def test_the_account_of_the_student_does_not_depend_on_the_rule_of_the_pay(pg_session, clock):
    """Инвариант: долг и счёт ученика (начислено, оплачено, долг, «оплачено до») от режима зарплаты не зависят — в обоих режимах мир один."""
    out = {}
    for base in ("student", "group"):
        w, g, people, members = world(pg_session, clock, base=base)
        held_november(w, g, people, NOVEMBER_LESSONS[:5])
        st = client(w, "owner").get(f"/api/v1/auth/org/memberships/{members[0].id}/statement").json()["summary"]
        out[base] = (st["charged"], st["paid"], st["unpaid"], st["advance"], st.get("paid_until"))
    assert out["student"] == out["group"] and out["student"][0] == 360_000


def test_a_foreign_centre_and_an_administrator_without_the_money_get_no_sum_from_the_preview(pg_session, clock):
    w, g, people, members = world(pg_session, clock, base="student")
    for who in ("admin", "A"):
        assert client(w, who).get(f"{ORG}/payroll/price-base/preview", params={"value": "group"}).status_code == 403
    w2, g2, p2, _ = build(pg_session, clock, students=1)
    other = client(w2, "owner").get(f"{ORG}/payroll/price-base/preview", params={"value": "group"})
    assert other.status_code == 200 and other.json()["students"] == 0 and "сум" not in " ".join(other.json()["lines"]) .replace("сейчас", "")


@pytest.mark.parametrize("month, word", list(enumerate(("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"), 1)))
def test_the_example_names_the_month_in_the_accusative_after_za(month, word):
    # hand: «Пример за ноябрь…», «Пример за март…» — all 12 months (for an inanimate masculine noun the accusative is the nominative); not «на ноябре»
    from datetime import date

    from src.auth.payroll_price_base import example_lead

    assert example_lead(date(2026, month, 1)) == f"Пример за {word} по текущим данным"
