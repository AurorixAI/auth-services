"""ALGO-103 (FIRST_MONTH_THEORY 15.1) by the way of a person (PostgreSQL): the month a group opened in is counted by lessons for every student.  February 2027 (1.02 is a Monday), Mon / Wed / Fri written on 18.01 «from 15.02»
(12 lessons in the month, 6 from the 15th), price 800 000, the common month from the 1st, the term 5 days; the sums are counted by hand.  A student is added «Оплата с 01.02» through the route; the card, the tab «Оплаты», the
statement, the window of adding, the nightly reconciliation and the payroll say the same thing.
"""
from datetime import date

import pytest

from src.auth import money_reconcile as mr
from src.auth import payments_texts as tx
from tests.money1b_helpers import add, clock_at, fresh_student
from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import led, no_exams, paid, part, stand, written_down  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)
from tests.test_pay_tails_golden_pg import get

SLOTS = {}

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date
FEB = D(2027, 2, 1)
M = tx.money


def night(w):
    with clock_at("23:30"):
        return mr.run(w.db, apply=True, only=[w.org.id])["items"]


def opened_group(w, fixed_today, name="5А"):
    """Mon / Wed / Fri written on 18.01 «from 15.02»: the first lesson of the group is Monday 15.02."""
    g = stand(w, fixed_today, name=name, price=800_000, slots=[], start="2027-01-01", day=D(2027, 1, 5))
    with clock_at("09:00"):
        for hour, weekday in ((15, 1), (16, 3), (17, 5)):
            fixed_today(D(2027, 1, 18))
            r = owner(w).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": weekday, "startTime": f"{hour}:00", "endTime": f"{hour + 1}:00", "validFrom": "2027-02-15", "format": "offline"})
            assert r.status_code == 201, r.text
            SLOTS[weekday] = r.json()["id"]
    return g


def student_from(w, fixed_today, g, name, pay_from, today=D(2027, 1, 20)):
    fixed_today(today)
    s = fresh_student(w, name)
    with clock_at("10:00"):
        add(w, s, group=g, mode="add", pay_from=pay_from)
    return s


def row(w, s, g, bucket):
    page = get(w, "/org/payments/status", bucket=bucket, limit=200)
    (r,) = [x for x in page["items"] if x["student_id"] == str(s.id) and x["group_id"] == str(g.id)]
    return r


def test_the_students_of_the_1st_the_3rd_and_the_15th_pay_the_same_the_account_and_the_night_agree(world, fixed_today):
    """400 000 = 6 of 12 for all three (before: 800 000, 400 000, 400 000); the nightly reconciliation finds nothing."""
    g = opened_group(world, fixed_today)
    people = [student_from(world, fixed_today, g, f"Ученик {d}", f"2027-02-{d}") for d in ("01", "03", "15")]
    for s in people:
        assert part(led(world, s, g, D(2027, 2, 28)), FEB) == (400_000, "lessons", 6, 12)
    assert night(world) == []


def test_the_term_the_tabs_and_the_card_count_from_the_opening(world, fixed_today):
    """07.02: no debt, «Начнётся 15.02» (the tab without debt); 16.02: «К оплате до 19.02» 400 000; 21.02: a debt of 400 000 (before: a debt of 800 000 from 06.02)."""
    g = opened_group(world, fixed_today)
    s = student_from(world, fixed_today, g, "Срок", "2027-02-01")
    fixed_today(D(2027, 2, 7))
    r = row(world, s, g, "active")
    assert (r["state"], r["state_text"], r["status"], r["upcoming"]["amount"]) == ("starts", "Начнётся 15.02", "none", 400_000)
    assert get(world, "/org/payments/summary")["debt_total"] == 0
    fixed_today(D(2027, 2, 16))
    r = row(world, s, g, "to_pay")
    assert (r["state"], r["state_text"], r["due_until"]) == ("to_pay", "К оплате " + M(400_000), "2027-02-19")
    fixed_today(D(2027, 2, 21))
    assert row(world, s, g, "debtors")["state_text"] == "Долг " + M(400_000)


def test_the_statement_names_the_month_of_the_opening_an_incomplete_one_from_the_first_lesson(world, fixed_today):
    """Before the opening the grey forecast row says «неполный месяц (с 15.02, 6 уроков из 12)»; after the charge the row of the month says «с 15.02 (6 уроков из 12)» and costs 400 000."""
    g = opened_group(world, fixed_today)
    s = student_from(world, fixed_today, g, "Выписка", "2027-02-01")
    fixed_today(D(2027, 2, 7))
    st = get(world, f"/org/memberships/{membership(world, s, g).id}/statement")
    assert st["forecast"]["title"] == "Февраль 2027 — неполный месяц (с 15.02, 6 уроков из 12)" and st["rows"] == []
    fixed_today(D(2027, 2, 16))
    st = get(world, f"/org/memberships/{membership(world, s, g).id}/statement")
    assert st["forecast"] is None and [(r["title"], r["debit"], r["details"]["segment"]["days_text"]) for r in st["rows"]] == [("Стоимость 01.02–28.02", 400_000, "с 15.02 (6 уроков из 12)")]


def test_the_window_of_adding_says_the_group_works_from_the_opening(world, fixed_today):
    """16.02, «Оплата с 01.02»: «Группа занимается с 15.02 — начислится с этого дня», then the term of the six lessons."""
    g = opened_group(world, fixed_today)
    fixed_today(D(2027, 2, 16))
    s = fresh_student(world, "Окно")
    with clock_at("10:00"):
        probe = add(world, s, group=g, mode="add", dry_run=True, pay_from="2027-02-01")["billing"]["immediate"]
    assert probe["lines"] == [tx.opening_line(D(2027, 2, 15)), "К оплате до 19.02: " + M(400_000) + " (за 6 уроков)"] and "opened_from" not in probe      # R6: the key is gone, the screens read the line


def test_a_student_of_the_opening_day_has_no_such_line(world, fixed_today):
    g = opened_group(world, fixed_today)
    fixed_today(D(2027, 2, 16))
    s = fresh_student(world, "Свой день")
    with clock_at("10:00"):
        probe = add(world, s, group=g, mode="add", dry_run=True, pay_from="2027-02-15")["billing"]["immediate"]
    assert "opened_from" not in probe and not any("Группа занимается" in x for x in probe["lines"])


def test_paid_in_advance_the_advance_stays_until_the_opening_then_half_of_it_is_spent(world, fixed_today):
    g = opened_group(world, fixed_today)
    s = student_from(world, fixed_today, g, "Аванс", "2027-02-01")
    paid(world, fixed_today, s, g, 800_000, D(2027, 2, 3))
    before = led(world, s, g, D(2027, 2, 10))
    assert (before.advance, before.debt) == (800_000, 0)
    after = led(world, s, g, D(2027, 2, 28))
    assert (after.advance, after.debt) == (400_000, 0)
    assert night(world) == []


def test_the_payroll_by_the_price_of_the_student_is_the_same_for_both(world, fixed_today):
    """The student of 01.02 and of 15.02 pay 400 000 and are present at the six lessons 15 .. 26.02: the payroll reads the same lines for both and the cover of each is the six lessons (no lesson is «outside»)."""
    from types import SimpleNamespace

    from src.auth.payments_service import PaymentService
    from tests.test_payroll_pg import calc, lesson

    g = opened_group(world, fixed_today)
    early = student_from(world, fixed_today, g, "Ранний", "2027-02-01")
    late = student_from(world, fixed_today, g, "Поздний", "2027-02-15")
    for s in (early, late):
        paid(world, fixed_today, s, g, 400_000, D(2027, 2, 15))
    fixed_today(D(2027, 2, 28))
    for day in (15, 17, 19, 22, 24, 26):
        lesson(world, D(2027, 2, day), {early: "present", late: "present"}, group=g, lesson_id=SLOTS[D(2027, 2, day).isoweekday()])
    mems = [membership(world, s, g).id for s in (early, late)]
    cover = PaymentService(world.db).lesson_coverage(str(world.org.id), mems, D(2027, 2, 1), D(2027, 2, 28))
    for m in mems:
        assert sum(1 for (mm, _, _), c in cover.items() if mm == m and not c.outside) == 6
    sheet = calc(world, SimpleNamespace(label="2027-02"), teacher_ids=[str(world.teacher.id)])["sheets"][0]
    got = {line["student_name"]: (line["counted"], line["unpaid"], line["amount"]) for line in sheet["lines"]}
    assert got == {"Ученик Ранний": (6, 0, 200_000), "Ученик Поздний": (6, 0, 200_000)}


def test_a_return_after_the_opening_has_no_line_about_the_opening_and_the_phrase_names_the_first_lesson(world, fixed_today):
    """R6 rule 10.  Left 19.02, back 24.02 into the group of 15.02: the new stay begins AFTER the opening - no «Группа занимается с 15.02» (the old stay was shifted, the new one is not).  «Оплата с 01.02» chosen by hand for a new student:
    the answer of the dry run and of the adding say ONE phrase - «Оплата считается с 15.02.2027 — с первого занятия группы» - next to «Начисление с 15.02» (before: «с 01.02.2027: так выбрал сотрудник»); the day 15.02 chosen by hand keeps «так выбрал»."""
    from tests.test_ledger_freeze_a_pg import leave
    g = opened_group(world, fixed_today)
    s = student_from(world, fixed_today, g, "Возврат", "2027-02-01")
    leave(world, fixed_today, g, s, D(2027, 2, 19), hhmm="20:00")
    fixed_today(D(2027, 2, 24))
    with clock_at("10:00"):
        probe = add(world, s, group=g, mode="add", dry_run=True, pay_from="2027-02-24")["billing"]
    assert not any("Группа занимается" in x for x in (probe.get("immediate") or {}).get("lines", []))
    fixed_today(D(2027, 1, 20))
    n = fresh_student(world, "Новый")
    with clock_at("10:00"):
        dry = add(world, n, group=g, mode="add", dry_run=True, pay_from="2027-02-01")["billing"]
        done = add(world, n, group=g, mode="add", pay_from="2027-02-01")["billing"]
    assert dry["text"] == done["text"] == "Оплата считается с 15.02.2027 — с первого занятия группы" and done["pay_from"] == "2027-02-01"
    own = fresh_student(world, "Свой день")
    with clock_at("10:00"):
        same = add(world, own, group=g, mode="add", pay_from="2027-02-16")["billing"]
    assert same["text"] == "Оплата считается с 16.02.2027: так выбрал сотрудник"
