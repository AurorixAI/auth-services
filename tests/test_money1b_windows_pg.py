"""Money-1 pack B3 / B9 (PostgreSQL): the windows of a change - price, billing mode, day of the shared month - say «было → станет» for EVERY student in sums and lessons; the journal of the money settings; the second payment.

* ДЫРА-01 (Q1/Q2): a package paid in advance and not begun: the price announced for a later day makes 12 lessons 10 - the window says it BEFORE the confirmation (it said «ничего не меняется»);
* ДЫРА-02 (D1): the mode «месяц» -> «пакет 12 уроков» keeps the number of the price and changes its meaning: 300 000 a month = 23 077 a lesson of 13, 25 000 a lesson of 12;
* ДЫРА-06 (H1): the day of the shared month 1 -> 10: the transitional cell 01.11-09.11 (4 of 13 lessons = 92 000) is told before;
* B4 of the devil: the students with an individual price are listed apart, with the difference from the new group price;
* ДЫРА-12 (M1): two operators, two keys, one sum - the second sees «Такая же оплата внесена N минут назад»; a warning, not a ban."""
from datetime import date, datetime, timedelta

from src.models.auth import OrgMoneyAudit, StudentPayment

from src.auth import billing_ledger as bl
from tests.money1b_helpers import account, hold_lessons, set_schedule, slot
from tests.pay2_ledger_helpers import credit, flat, make
from tests.pg_world import give_group_price, give_price, make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, seed_payment, settings_block, stay  # noqa: F401  (fixtures)

pytestmark = needs_pg
D = date
MWF = [slot("mon", 1, "2026-09-01"), slot("wed", 3, "2026-09-01"), slot("fri", 5, "2026-09-01")]


def put_price(w, amount, *, valid_from=None, dry_run=True, expect=200):
    body = {"amount": amount, **({"valid_from": valid_from.isoformat()} if valid_from else {})}
    r = owner(w).put(f"{API}/org/groups/{w.group.id}/price", params={"dry_run": 1} if dry_run else {}, json=body)
    assert r.status_code == expect, r.text
    return r.json()


def put_settings(w, *, dry_run=True, expect=200, **body):
    r = owner(w).put(f"{API}/org/settings/payments", params={"dry_run": 1} if dry_run else {}, json=body)
    assert r.status_code == expect, r.text
    return r.json()


# ---- ДЫРА-01: a package paid in advance ----------------------------------------------------------------------------------------------------------


def package_world(w, fixed_today, held=0):
    fixed_today(D(2026, 11, 20))
    settings_block(w, period_mode="lessons", lessons_per_payment=12, accounting_start_date="2026-09-01", billing_history=[{"from": "min", "period_mode": "lessons", "lessons_per_payment": 12}])
    give_group_price(w.db, w.group, 600_000)
    for student in w.students[1:]:                      # only the first student is the subject
        stay(w, membership(w, student), D(2026, 11, 20))
    m = membership(w)
    stay(w, m, D(2026, 11, 20))
    seed_payment(w, m, 600_000, D(2026, 11, 20))         # paid 12 lessons, nothing held yet
    if held:
        hold_lessons(w, w.students[0], [D(2026, 11, 20)][:held])
    return m


def test_b3_q1_a_package_paid_in_advance_loses_two_lessons_when_the_price_rises_on_01_12_and_the_window_says_so(world, fixed_today):
    w = world
    m = package_world(w, fixed_today)
    assert account(w, m.id).lessons.covered == 12
    dry = put_price(w, 700_000, valid_from=D(2026, 12, 1))
    money = dry["impact"]["money"]
    assert money["as_of"] == "2026-12-01" and money["items_total"] >= 1
    item = next(i for i in money["items"] if i["membership_id"] == str(m.id))
    assert (item["lessons_before"]["covered"], item["lessons_after"]["covered"]) == (12, 10)        # before: changed=False, the student was not even in the list
    assert (item["lessons_before"]["left"], item["lessons_after"]["left"]) == (12, 10)
    assert "оплачено уроков 12 → 10; осталось уроков 12 → 10" in item["text"]                   # the paid lessons (no forecast) ...
    assert (item["next_period"]["amount_before"], item["next_period"]["amount_after"]) == (600_000, 700_000) and "следующий пакет: 600\u00a0000 → 700\u00a0000\u00a0сум (≈ с " in item["text"]      # ... and (REGIME-PREVIEW А5) the NEXT package costs more: the window was silent about it
    assert "изменится" in money["text"].lower()


def test_b3_q2_one_lesson_held_before_the_rise_freezes_the_package_and_only_the_next_package_is_dearer(world, fixed_today):
    w = world
    m = package_world(w, fixed_today, held=1)
    money = put_price(w, 700_000, valid_from=D(2026, 12, 1))["impact"]["money"]
    (item,) = [i for i in money["items"] if i["membership_id"] == str(m.id)]
    # Q2: the price of a package is the price of its first lesson: the package that has begun keeps its 12 paid lessons (before the pack the student was not listed at all) ...
    assert (item["lessons_before"]["covered"], item["lessons_after"]["covered"]) == (12, 12) and (item["debt_before"], item["debt_after"]) == (0, 0)
    # ... and (REGIME-PREVIEW А5, П-8) the NEXT package, whose first lesson is after the rise, costs 600 000 -> 700 000: said, not silent
    assert (item["next_period"]["amount_before"], item["next_period"]["amount_after"], item["next_period"]["difference"]) == (600_000, 700_000, 100_000) and "следующий пакет" in item["text"]


def test_b3_the_calendar_a5_advance_loses_days_and_a_backdated_price_is_read_today(world, fixed_today):
    w = world
    fixed_today(D(2026, 10, 20))
    settings_block(w, accounting_start_date="2026-09-01")
    give_group_price(w.db, w.group, 300_000, valid_from=D(2026, 1, 1))
    for student in w.students:
        stay(w, membership(w, student), D(2026, 10, 5))
    m = membership(w)
    seed_payment(w, m, 600_000, D(2026, 10, 5))                                                      # two months by 300 000
    far = put_price(w, 350_000, valid_from=D(2026, 11, 1))["impact"]["money"]
    item = next(i for i in far["items"] if i["membership_id"] == str(m.id))
    assert (item["paid_until_before"], item["paid_until_after"]) == ("2026-12-04", "2026-11-29")      # A5 of the analyst: the advance buys 5 days less, at once
    near = put_price(w, 350_000, valid_from=D(2026, 10, 15))                                          # a past day: the account is read TODAY and the money of the student blocks it
    assert near["impact"]["money"]["as_of"] == "2026-10-20" and near["impact"]["money"]["backdated"] is True


def test_b3_the_students_with_an_individual_price_are_listed_apart_with_the_difference(world, fixed_today):
    w = world
    fixed_today(D(2026, 11, 20))
    settings_block(w, accounting_start_date="2026-09-01")
    give_group_price(w.db, w.group, 300_000, valid_from=D(2026, 1, 1))
    s0, s1 = w.students[0], w.students[1]
    give_price(w.db, membership(w, s0), 250_000, reason="скидка")
    money = put_price(w, 400_000, valid_from=D(2026, 12, 1))["impact"]["money"]
    (only,) = money["override_students"]
    assert (only["membership_id"], only["price"], only["group_price_before"], only["group_price_after"], only["difference_after"]) == (str(membership(w, s0).id), 250_000, 300_000, 400_000, -150_000)
    assert s1 is not None


# ---- ДЫРА-02: the same number, another meaning -------------------------------------------------------------------------------------------------


def mode_world(w, fixed_today):
    fixed_today(D(2026, 10, 21))
    settings_block(w, accounting_start_date="2026-09-01")
    give_group_price(w.db, w.group, 300_000, valid_from=D(2026, 1, 1))
    set_schedule(w, MWF)
    for student in w.students:
        stay(w, membership(w, student), D(2026, 9, 25))
    seed_payment(w, membership(w), 600_000, D(2026, 9, 25))                                          # the first student: two months


def test_b3_d1_month_to_package_every_student_is_listed_with_the_price_per_lesson(world, fixed_today):
    # REGIME-PREVIEW: the three students switch on 25.10 (the periods of 25.09), all with ONE outcome - one row; the price of a lesson of a month of 13 lessons = 300 000 / 13 = 23 077 (half up), of a package of 12 = 25 000
    w = world
    mode_world(w, fixed_today)
    impact = put_settings(w, period_mode="lessons", lessons_per_payment=12)["regime_impact"]
    # FIX1 п. 4: the first student PAID AHEAD (600 000 = two months: «оплачено до» 24.11 is after the switch 25.10) - a package keeps that too: he is a line of his own, «prepaid».  The old month 300 000 is charged as it was;
    # the package of 12 costs 300 000: (600 000 - 300 000) / 300 000 = 1 package = 12 lessons paid, nothing left over.  The other two are ONE row
    assert impact["students_affected"] == 3 and [(sp["reason"], sp["paid_until_before"], sp["paid_until_after"], sp["lessons_paid_after"], sp["advance_after"]) for sp in impact["special"]] == [("prepaid", "2026-11-24", None, 12, 0)]
    assert [(sec["switch_on"], sec["students"], len(sec["rows"])) for sec in impact["sections"]] == [("2026-10-25", 2, 1)]
    (row,) = impact["sections"][0]["rows"]
    assert (row["per_lesson_before"], row["per_lesson_after"]) == ((2 * 300_000 + 13) // 26, 25_000) == (23_077, 25_000) and row["students"] == 2 and len(row["student_names"]) == 2
    assert row["without"] is None and row["after_first"] is None and row["after_next"] is None and row["package_from"] == "с первого урока после 24.10"       # a package has no dates of periods
    assert impact["per_lesson_changes"] is True and impact["computed_on"] == "2026-10-21" and impact["text"] == "Смена коснётся 3 учеников, с 25.10."


def test_b3_d1_a_student_with_an_individual_price_is_told_apart(world, fixed_today):
    w = world
    mode_world(w, fixed_today)
    give_price(w.db, membership(w, w.students[1]), 220_000, reason="скидка")
    impact = put_settings(w, period_mode="lessons", lessons_per_payment=12)["regime_impact"]
    # the first student is paid ahead (FIX1 п. 4: «prepaid» comes before «override_price» only for HIM); the second has the individual price
    assert [sp["reason"] for sp in impact["special"]] == ["prepaid", "override_price"]
    only = impact["special"][1]
    assert only["reason"] == "override_price" and (only["per_lesson_before"], only["per_lesson_after"]) == (16_923, 18_333)           # the number 220 000 is the same, its meaning is another: 220 000 / 13 and 220 000 / 12
    assert impact["special_total"] == 2 and impact["sections"][0]["students"] == 1


def test_b3_h1_the_day_of_the_shared_month_1_to_10_tells_the_transitional_cell(world, fixed_today):
    w = world
    fixed_today(D(2026, 10, 15))
    settings_block(w, accounting_start_date="2026-09-01", billing_anchor="fixed_day", billing_day=1)
    give_group_price(w.db, w.group, 300_000, valid_from=D(2026, 1, 1))
    set_schedule(w, MWF)
    for student in w.students:
        stay(w, membership(w, student), D(2026, 9, 1))
    impact = put_settings(w, billing_day=10)["regime_impact"]
    # the switch is 01.11 (the start of the next cell).  Old book: the cell 01.11-30.11 = 300 000, the next charge 01.12.  New: the cell 10.10-09.11 from 01.11 = Mon/Wed/Fri 2, 4, 6, 9 = 4 of 13 lessons = 92 308 -> 92 000;
    # then the cell from 10.11 = 300 000
    assert impact["students_affected"] == 3 and impact["special"] == [] and len(impact["sections"]) == 1
    (row,) = impact["sections"][0]["rows"]
    assert impact["sections"][0]["switch_on"] == "2026-11-01" and row["students"] == 3
    assert row["without"] == {"from": "2026-11-01", "to": "2026-11-30", "amount": 300_000, "next_charge_on": "2026-12-01"}
    assert row["after_first"] == {"from": "2026-11-01", "to": "2026-11-09", "amount": 92_000, "part_text": "4 урока из 13"}
    assert row["after_next"] == {"from": "2026-11-10", "amount": 300_000, "unit_text": "за общий месяц с 10-го числа"}
    assert impact["text"] == "Смена коснётся 3 учеников, с 01.11. С 10.11.2026 все платят 10-го числа." and impact["partial_basis"] == "lessons"


def test_b3_a_change_that_moves_nobody_has_an_empty_list(world, fixed_today):
    w = world
    mode_world(w, fixed_today)
    before = w.org.settings["payments"].get("billing_history")
    impact = put_settings(w, lessons_per_payment=10)["regime_impact"]                   # the package size of a centre that counts by months moves nothing (FIX1 п. 2: it MEANS the same way - no window at all)
    assert impact is None                                                                # the same periods and sums for everybody: nothing to tell
    put_settings(w, lessons_per_payment=10, dry_run=False)
    w.db.expire_all()
    assert w.org.settings["payments"].get("billing_history") == before                  # and no twin entry is written


# ---- B9: the journal of the money settings ----------------------------------------------------------------------------------------------------


def test_b9_a_change_of_the_mode_the_day_and_the_recalculation_go_to_the_journal_with_the_sums(world, fixed_today):
    w = world
    mode_world(w, fixed_today)
    assert put_settings(w, period_mode="lessons", lessons_per_payment=12)["dry_run"] is True
    assert w.db.query(OrgMoneyAudit).filter_by(org_id=w.org.id).count() == 0                  # a dry run leaves nothing
    put_settings(w, dry_run=False, period_mode="lessons", lessons_per_payment=12)
    put_settings(w, dry_run=False, centre_cancel_recalc=True)
    w.db.expire_all()
    rows = w.db.query(OrgMoneyAudit).filter_by(org_id=w.org.id).order_by(OrgMoneyAudit.occurred_at).all()
    assert [r.action for r in rows] == ["billing_regime_changed", "centre_cancel_recalc_changed"]
    first = rows[0].details
    assert first["students_affected"] == 3 and first["before"]["period_mode"] == "calendar" and first["after"]["period_mode"] == "lessons"
    assert first["text"].startswith("Способ оплаты: «Свой месяц у каждого ученика» → «Пакет уроков». Смена коснётся 3 учеников, с 25.10.")
    assert "Смена коснётся 3 учеников, с 25.10." in first["text"] and rows[0].actor_id == w.owner.id
    (sec,) = first["sections"]                                                                    # REGIME-PREVIEW А4: the SAME answer as the window: sections by the day, the price of a lesson (23 077 -> 25 000), no sums of a 30-day line
    assert sec["switch_on"] == "2026-10-25" and sec["students"] == 2 and (sec["rows"][0]["per_lesson_before"], sec["rows"][0]["per_lesson_after"]) == (23_077, 25_000) and len(sec["rows"][0]["student_names"]) == 2
    assert [sp["reason"] for sp in first["special"]] == ["prepaid"] and first["special_by_reason"] == {"prepaid": 1}                # the first student is paid ahead (FIX1 п. 4): his line is apart, the journal keeps it
    assert "charged_before_total" not in first and "horizon_days" not in first and "sums_available" not in first and "items" not in first
    assert rows[1].details["text"].startswith("Перерасчёт за уроки, отменённые центром: выключен → включён; действует на уроки с 21.10.2026")
    shown = owner(w).get(f"{API}/org/settings/payments/history").json()["items"]
    assert [i["action"] for i in shown] == ["centre_cancel_recalc_changed", "billing_regime_changed"] and shown[1]["details"]["sections"][0]["rows"][0]["student_names"]
    from tests.ops_helpers import grant_money_right

    grant_money_right(w)                                                                                       # even an administrator WITH the money right does not read it
    assert make_client(w, user=w.admin).get(f"{API}/org/settings/payments/history").status_code == 403         # the journal is the owner's, like the settings


def test_b9_the_day_of_the_shared_month_is_in_the_journal(world, fixed_today):
    w = world
    fixed_today(D(2026, 10, 15))
    settings_block(w, accounting_start_date="2026-09-01", billing_anchor="fixed_day", billing_day=1)
    give_group_price(w.db, w.group, 300_000, valid_from=D(2026, 1, 1))
    put_settings(w, dry_run=False, billing_day=10)
    (row,) = w.db.query(OrgMoneyAudit).filter_by(org_id=w.org.id).all()
    assert "день общего месяца 1-е → 10-е" in row.details["text"]


# ---- ДЫРА-12 (M1): the second payment ----------------------------------------------------------------------------------------------------------


def paid_before(w, minutes_ago, amount=300_000):
    from src.auth import business_clock as bc

    fixed_now = bc.utc_now()                                  # the frozen clock itself (R3 code №14: not a literal «12:00 Ташкента»: the load run sets ALGO_TEST_CLOCK)
    p = seed_payment(w, membership(w), amount, D(2026, 10, 21))
    p.created_at = fixed_now - timedelta(minutes=minutes_ago)
    w.db.commit()
    return p


def fixed_now_utc():
    from src.auth import business_clock as bc

    return bc.utc_now()


def repeat_world(w, fixed_today):
    fixed_today(D(2026, 10, 21))
    settings_block(w, accounting_start_date="2026-09-01")
    give_group_price(w.db, w.group, 300_000, valid_from=D(2026, 1, 1))
    for student in w.students:
        stay(w, membership(w, student), D(2026, 10, 5))


def codes(response):
    return [x["code"] for x in response["warnings"]]


def test_b9_m1_the_same_sum_for_the_same_student_a_few_minutes_later_is_a_warning_in_the_window_and_in_the_answer_not_a_ban(world, fixed_today):
    w = world
    repeat_world(w, fixed_today)
    m = membership(w)
    paid_before(w, 5)
    preview = owner(w).get(f"{API}/org/memberships/{m.id}/payments/preview", params={"amount": 300_000}).json()
    (warning,) = [x for x in preview["warnings"] if x["code"] == "payment_repeated"]
    assert warning["message"] == "Такая же оплата уже внесена сегодня в 11:55 — внести ещё одну?"          # 12:00 of Tashkent minus 5 minutes (the clock of the tests)
    made = owner(w).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 300_000, "paid_on": "2026-10-21", "method": "cash"}, headers={"Idempotency-Key": "3f2504e0-4f89-41d3-9a0c-0305e82c3301"})
    assert made.status_code == 201 and "payment_repeated" in codes(made.json())                  # never a ban: the payment is made
    assert w.db.query(StudentPayment).filter_by(membership_id=m.id, voided_at=None).count() == 2


def test_b9_another_sum_or_an_old_payment_or_a_voided_one_is_not_a_repeat(world, fixed_today):
    w = world
    repeat_world(w, fixed_today)
    m = membership(w)
    p = paid_before(w, 5)
    other = owner(w).get(f"{API}/org/memberships/{m.id}/payments/preview", params={"amount": 250_000}).json()
    assert "payment_repeated" not in [x["code"] for x in other["warnings"]]
    p.created_at = fixed_now_utc() - timedelta(hours=25)                                          # 25 hours ago
    w.db.commit()
    old = owner(w).get(f"{API}/org/memberships/{m.id}/payments/preview", params={"amount": 300_000}).json()
    assert "payment_repeated" not in [x["code"] for x in old["warnings"]]
    p.created_at = fixed_now_utc() - timedelta(minutes=5)
    p.voided_at = fixed_now_utc() - timedelta(minutes=4)
    p.voided_by, p.void_reason = w.owner.id, "ошибка"
    w.db.commit()
    voided = owner(w).get(f"{API}/org/memberships/{m.id}/payments/preview", params={"amount": 300_000}).json()
    assert "payment_repeated" not in [x["code"] for x in voided["warnings"]]


def _repeat_message(w, p, created_at_utc):
    m = membership(w)
    p.created_at = created_at_utc
    w.db.commit()
    got = owner(w).get(f"{API}/org/memberships/{m.id}/payments/preview", params={"amount": 300_000}).json()
    return [x["message"] for x in got["warnings"] if x["code"] == "payment_repeated"]


def test_b9_the_time_of_the_repeat_is_absolute_in_the_business_timezone_today_or_yesterday(world, fixed_today):
    from datetime import datetime

    w = world
    repeat_world(w, fixed_today)
    tashkent = lambda d, h, mi: datetime(d.year, d.month, d.day, h, mi) - timedelta(hours=5)                 # the wall time of Tashkent as naive UTC
    p = paid_before(w, 5)
    assert _repeat_message(w, p, tashkent(D(2026, 10, 21), 10, 15)) == ["Такая же оплата уже внесена сегодня в 10:15 — внести ещё одну?"]
    assert _repeat_message(w, p, tashkent(D(2026, 10, 20), 18, 40)) == ["Такая же оплата уже внесена вчера в 18:40 — внести ещё одну?"]
    assert _repeat_message(w, p, tashkent(D(2026, 10, 21), 3, 5)) == ["Такая же оплата уже внесена сегодня в 03:05 — внести ещё одну?"]         # UTC would say 22:05 of yesterday
    assert _repeat_message(w, p, tashkent(D(2026, 10, 20), 12, 0) - timedelta(minutes=1)) == []                       # older than 24 hours: not a repeat


def test_b9_the_phrase_of_the_repeat_is_in_the_dictionary_and_has_no_relative_words():
    from datetime import datetime

    from src.auth import payments_texts as tx

    now = datetime(2026, 10, 21, 7, 0)
    for moment in (datetime(2026, 10, 21, 6, 55), datetime(2026, 10, 20, 13, 40), datetime(2026, 10, 21, 0, 0)):
        text = tx.repeated_payment_text(moment, now)
        assert "назад" not in text and "минут" not in text and text.endswith("— внести ещё одну?")


# ---- the walk of 06.11 (Д2, З2, З3) ----------------------------------------------------------------------------------------------------------


def _mwf_between(first, last):
    return sum(1 for k in range((last - first).days + 1) if (first + timedelta(days=k)).weekday() in (0, 2, 4))


def test_walk_d2_month_to_package_the_price_of_a_lesson_is_by_the_lessons_of_the_old_period_and_the_package_has_no_date(world, fixed_today):
    # REGIME-PREVIEW: the old window compared the charges of 30 days (900 000 -> 975 000); the new one tells the PRICE OF A LESSON: the old period 25.10-24.11 has 13 lessons (Mon/Wed/Fri) = 300 000 / 13 = 23 077,
    # a package of 12 = 25 000, a package of 10 = 30 000.  A package has no dates of periods
    w = world
    mode_world(w, fixed_today)
    impact = put_settings(w, period_mode="lessons", lessons_per_payment=12)["regime_impact"]
    assert _mwf_between(D(2026, 10, 25), D(2026, 11, 24)) == 13
    (row,) = impact["sections"][0]["rows"]
    assert (row["per_lesson_before"], row["per_lesson_after"]) == (23_077, 25_000) and row["after_first"] is None and "30 дней" not in str(impact)
    smaller = put_settings(w, period_mode="lessons", lessons_per_payment=10)["regime_impact"]
    assert (smaller["sections"][0]["rows"][0]["per_lesson_after"]) == 30_000


def test_walk_d2_a_group_without_a_schedule_has_the_price_of_a_lesson_after_only(world, fixed_today):
    # no schedule: the lessons of the old period are unknown -> the price of a lesson BEFORE is null (never a zero), after = 300 000 / 12 = 25 000; the answer for the others is not lost
    w = world
    mode_world(w, fixed_today)
    set_schedule(w, [])
    impact = put_settings(w, period_mode="lessons", lessons_per_payment=12)["regime_impact"]
    (row,) = impact["sections"][0]["rows"]
    assert (row["per_lesson_before"], row["per_lesson_after"]) == (None, 25_000) and impact["students_affected"] == 3 and impact["per_lesson_changes"] is False
    put_settings(w, dry_run=False, period_mode="lessons", lessons_per_payment=12)
    (jrow,) = w.db.query(OrgMoneyAudit).filter_by(org_id=w.org.id, action="billing_regime_changed").all()
    assert jrow.details["sections"][0]["rows"][0]["per_lesson_before"] is None and "sums_available" not in jrow.details          # the journal says «no number» too, never a zero


def test_walk_z2_a_package_gives_whole_lessons_only_the_package_in_progress_keeps_its_price_and_the_rest_is_an_advance():
    """ONE rule in the ledger (the window of the price, the window of the mode and the account all read it): lessons = the whole lessons the money pays, the lessons of the package in progress at its own price,
    the lessons of the next packages at the new one; what does not pay a lesson stays an advance, it never becomes a lesson.  The walk of 06.11 counted «550 000 / 62 500 = 8,8 -> 9»
    (wrong arithmetic: the 20th lesson is of the package in progress at the OLD 50 000): 1 500 000 = 19 held + the 20th (50 000) + 8 x 62 500 = 9 left, nothing over."""
    def run(paid, held, today):
        days = [D(2026, 9, 1) + timedelta(days=i) for i in range(held)]
        inp = make(today=today, stays=[bl.Stay(D(2026, 9, 1))], price_at=flat(500_000, D(2026, 1, 1), {D(2026, 12, 1): 625_000}), credits=[credit("p", D(2026, 9, 1), paid)],
                   regimes=[bl.Regime(mode=bl.LESSONS, package_size=10)], counted=[bl.CountedLesson(d, f"l{i}") for i, d in enumerate(days)])
        led = bl.run_ledger(inp)
        return led.lessons.covered, led.lessons.used, led.lessons.left, led.advance, led.debt

    assert run(1_500_000, 19, D(2026, 11, 30)) == (30, 19, 11, 550_000, 0)
    assert run(1_500_000, 19, D(2026, 12, 2)) == (28, 19, 9, 550_000, 0)                          # 11 -> 9, exact: 50 000 + 8 x 62 500 = 550 000
    assert run(1_530_000, 19, D(2026, 12, 2))[:3] == (28, 19, 9)                                  # 30 000 more do not pay a lesson: still 9 left (an advance, not a lesson)
    assert run(1_562_500, 19, D(2026, 12, 2))[:3] == (29, 19, 10)                                 # 62 500 more pay exactly one (G-7b: 625 000 / 10 is an even price of a lesson - exact, no rounding)
    nothing = make(today=D(2026, 12, 2), stays=[bl.Stay(D(2026, 9, 1))], price_at=flat(500_000, D(2026, 1, 1), {D(2026, 12, 1): 700_000}), credits=[credit("p", D(2026, 9, 1), 600_000)],
                   regimes=[bl.Regime(mode=bl.LESSONS, package_size=12)])
    assert bl.run_ledger(nothing).lessons.covered == 10                                           # nothing held: the whole package is at the new price, 600 000 / 58 333 = 10,29 -> 10 (down)


def test_walk_z3_the_price_per_lesson_of_a_month_is_the_lessons_of_THAT_month_by_the_schedule(world, fixed_today):
    # Monday + Thursday: the cell that begins on 01.12 has Mon 7, 14, 21, 28 and Thu 3, 10, 17, 24, 31 = 9 lessons (not 8): 500 000 / 9 = 55 556; the cell of 01.01 has Mon 4, 11, 18, 25 and Thu 7, 14, 21, 28 = 8: 62 500
    w = world
    for today, expect in ((D(2026, 11, 20), 55_556), (D(2026, 12, 2), 62_500)):
        fixed_today(today)
        settings_block(w, accounting_start_date="2026-09-01", period_mode="calendar", billing_anchor="fixed_day", billing_day=1)
        give_group_price(w.db, w.group, 500_000)
        set_schedule(w, [slot("mon", 1, "2026-09-01"), slot("thu", 4, "2026-09-01")])
        for student in w.students:
            stay(w, membership(w, student), D(2026, 9, 1))
        (row,) = put_settings(w, period_mode="lessons", lessons_per_payment=12)["regime_impact"]["sections"][0]["rows"]
        assert row["per_lesson_before"] == expect and row["per_lesson_after"] == 41_667
