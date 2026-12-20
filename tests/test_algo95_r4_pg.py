"""«Начало занятий» - the fixes after the final review of the code (ALGO95_R4_SPEC): worlds with numbers worked out by hand, red before the fix.  January 2027 (1.01 is a Friday), Mon / Wed / Fri 15:00 / 16:00 / 17:00, price 800 000."""
from datetime import date

import pytest

from tests.money1b_helpers import clock_at
from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo95_r3_pg import charged, early_intake, money_of_start  # noqa: F401
from tests.test_ledger_freeze_a_pg import led, no_exams, paid, part, stand  # noqa: F401  (fixtures)
from tests.test_lessons_start_pg import SLOTS, card, lines, put, schedule_of, summary  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date


def revise(world, g, lesson, weekday, at="10:00"):
    """Monday <-> Tuesday from 11.01 (the day of the first lesson of the group is corrected before it is held)."""
    with clock_at(at):
        r = owner(world).put(f"{API}/org/schedule/lessons/{lesson}/recurrence", json={"effectiveFrom": "2027-01-11", "dayOfWeek": weekday, "startTime": "15:00", "endTime": "16:00", "reason": "Перенос дня", "groupId": str(g.id)})
    assert r.status_code == 200, r.text


# ================================================================================================ p.1: one rule of the confirmation
def test_r4_1_yes_from_a_day_confirms_that_day_and_everybody_pays_from_it(world, fixed_today):
    """Added 28.11, 10.12, 03.01, the days from 11.01.  «Да, с 08.01» (Fri): 10 lessons of 13 (Fri 8 15 22 29, Mon 11 18 25, Wed 13 20 27) = 615 385 -> 615 000 for each, December 0, no question: two lines, the move and the
    confirmation of 08.01."""
    g, people = early_intake(world, fixed_today)
    r = put(world, g, "2027-01-08", "2027-01-11", answer="yes")
    assert r.status_code == 200 and r.json()["date"] == "2027-01-08", r.text
    assert charged(world, people, g) == [615_000, 615_000, 615_000]
    c = card(world, g)
    assert c["date"] == "2027-01-08" and c["confirmed"] is True and c["question"] is None
    assert len(lines(world, g, "lessons_start_set")) == 1 and [x.snapshot["date"] for x in lines(world, g, "lessons_start_confirmed")] == ["2027-01-08"]
    assert "lessonsStartOpen" not in summary(world)


def test_r4_1_a_plain_change_confirms_nothing_the_question_stands_and_the_answer_counts_from_the_new_start(world, fixed_today):
    """«Нет» on 11.01, then «Изменить» (no answer) to 13.01: the confirmation of 11.01 is not the start now - the question is on the card and in the list of the payments; «Нет» on 13.01: Wed 13 20 27, Fri 15 22 29, Mon 18 25
    = 8 of 13 = 492 308 -> 492 000 for each."""
    g, people = early_intake(world, fixed_today)
    assert put(world, g, "2027-01-11", "2027-01-11", answer="no").status_code == 200
    assert card(world, g)["confirmed"] is True and charged(world, people, g) == [554_000] * 3
    with clock_at("12:00"):
        r = put(world, g, "2027-01-13", "2027-01-11")
    assert r.status_code == 200, r.text
    c = card(world, g)
    assert c["date"] == "2027-01-13" and c["confirmed"] is False and c["question"] is not None and summary(world)["lessonsStartOpen"]["count"] == 1
    with clock_at("13:00"):
        assert put(world, g, "2027-01-13", "2027-01-13", answer="no").status_code == 200
    assert charged(world, people, g) == [492_000] * 3 and card(world, g)["confirmed"] is True and "lessonsStartOpen" not in summary(world)


def test_r4_1_there_and_back_the_last_confirmation_is_not_the_start_any_more(world, fixed_today):
    """«Нет» on 11.01; Monday becomes Tuesday (the start is Tue 12.01); «Нет» on 12.01; Tuesday becomes Monday again (the start is Mon 11.01): the LAST confirmation is 12.01, so 11.01 is not confirmed - the question again (it was
    «confirmed» by the older line of 11.01)."""
    g, people = early_intake(world, fixed_today)
    fixed_today(D(2027, 1, 6))
    with clock_at("09:00"):
        assert put(world, g, "2027-01-11", "2027-01-11", answer="no").status_code == 200
    revise(world, g, SLOTS[1], 2, "10:00")
    assert card(world, g)["date"] == "2027-01-12"
    with clock_at("11:00"):
        assert owner(world).put(f"{API}/org/groups/{g.id}/lessons-start", json={"date": "2027-01-12", "expected": "2027-01-12", "answer": "no"}).status_code == 200
    assert card(world, g)["confirmed"] is True
    revise(world, g, SLOTS[1], 1, "12:00")
    c = card(world, g)
    assert c["date"] == "2027-01-11" and c["confirmed"] is False and c["question"] is not None and summary(world)["lessonsStartOpen"]["count"] == 1


# ================================================================================================ p.2: a forgiveness does not become money
def forgive(world, fixed_today, s, g, amount, day):
    fixed_today(day)
    with clock_at("11:00"):
        r = owner(world).post(f"{API}/org/memberships/{membership(world, s, g).id}/writeoffs", json={"amount": amount, "reason": "Договорённость с родителем", "effective_on": day.isoformat()})
    assert r.status_code == 201, r.text


def forgiven_world(world, fixed_today, names=("Лола",)):
    """The days Mon / Wed / Fri written on 05.01 «from 11.01» (the first lesson 11.01); the students are written down on 12.01 and pay from 11.01: January 9 of 13 = 554 000."""
    from tests.test_pay_from_edit_pg import enrol

    g = stand(world, fixed_today, name="5А", price=800_000, slots=[], start="2027-01-01", day=D(2027, 1, 5))
    with clock_at("09:00"):
        for hour, weekday in ((15, 1), (16, 3), (17, 5)):
            r = owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": weekday, "startTime": f"{hour}:00", "endTime": f"{hour + 1}:00", "validFrom": "2027-01-11", "format": "offline"})
            assert r.status_code == 201, r.text
            SLOTS[weekday] = r.json()["id"]
    return g, [enrol(world, fixed_today, g, name, pay_from="2027-01-11", added=D(2027, 1, 12)) for name in names]


def test_r4_2_a_forward_move_that_turns_the_forgiven_debt_into_money_is_refused_with_the_name_and_the_day(world, fixed_today):
    """Charged 554 000 (9 of 13 from 11.01), forgiven 200 000 (14.01), paid 354 000 (15.01): the debt is 0.  The start 11.01 -> 18.01: January = Mon 18 25, Wed 20 27, Fri 22 29 = 6 of 13 = 369 231 -> 369 000; 354 000 + 200 000
    forgiven would be 554 000 > 369 000: the forgiveness would no longer be what it was - 409 LESSONS_START_FORGIVEN, nothing written (the probe the same)."""
    g, (s,) = forgiven_world(world, fixed_today)
    forgive(world, fixed_today, s, g, 200_000, D(2027, 1, 14))
    paid(world, fixed_today, s, g, 354_000, D(2027, 1, 15))
    before = schedule_of(world, g)
    for dry in (True, False):
        r = put(world, g, "2027-01-18", "2027-01-11", dry=dry)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "LESSONS_START_FORGIVEN", r.text
        assert r.json()["detail"]["message"] == "Ученик Лола: 14.01 простили 200\u00a0000\u00a0сум. Сначала отмените прощение", r.json()
    assert schedule_of(world, g) == before and lines(world, g, "lessons_start_set") == [] and money_of_start(world) == []


def test_r4_2_the_answer_no_over_a_forgiveness_is_refused_the_same_way(world, fixed_today):
    """Charged 1 600 000 (December + January), forgiven 600 000 and paid 1 000 000 on 14.01: the debt is 0.  «Нет» takes the charge to 554 000: 1 000 000 + 600 000 > 554 000 - the forgiveness would turn into money: 409."""
    g, people = early_intake(world, fixed_today)
    forgive(world, fixed_today, people[0], g, 600_000, D(2027, 1, 14))
    paid(world, fixed_today, people[0], g, 1_000_000, D(2027, 1, 14))
    fixed_today(D(2027, 1, 15))
    for dry in (True, False):
        r = put(world, g, "2027-01-11", "2027-01-11", dry=dry, answer="no")
        assert r.status_code == 409 and r.json()["detail"]["code"] == "LESSONS_START_FORGIVEN", r.text
        assert r.json()["detail"]["message"] == "Ученик Первый: 14.01 простили 600\u00a0000\u00a0сум. Сначала отмените прощение", r.json()
    assert lines(world, g, "lessons_start_confirmed") == [] and money_of_start(world) == []


def test_r4_2_a_forgiveness_of_the_whole_debt_is_no_loss_and_several_students_are_counted(world, fixed_today):
    """Forgiven 554 000 (the whole month): forward 11.01 -> 18.01 the month is 369 000, the forgiveness covers it, the debt is 0 before and after - allowed.  Two students with a 200 000 forgiveness and 354 000 paid: the first by the
    name is told, «и ещё 1»."""
    g, (s,) = forgiven_world(world, fixed_today)
    forgive(world, fixed_today, s, g, 554_000, D(2027, 1, 14))
    fixed_today(D(2027, 1, 15))
    assert put(world, g, "2027-01-18", "2027-01-11").status_code == 200


def test_r4_2_two_students_the_first_by_the_name_and_the_number_of_the_others(world, fixed_today):
    g, (b, a) = forgiven_world(world, fixed_today, names=("Бетта", "Алла"))
    for s in (b, a):
        forgive(world, fixed_today, s, g, 200_000, D(2027, 1, 14))
        paid(world, fixed_today, s, g, 354_000, D(2027, 1, 15))
    fixed_today(D(2027, 1, 15))
    r = put(world, g, "2027-01-18", "2027-01-11")
    assert r.status_code == 409 and r.json()["detail"]["message"] == "Ученик Алла: 14.01 простили 200\u00a0000\u00a0сум. Сначала отмените прощение (и ещё 1)", r.text


def test_r4_2_pay_from_forgiveness_before_the_payment_is_refused_too(world, fixed_today):
    """«Оплата с»: forgiven 200 000 on 14.01, then paid 354 000 on 15.01 (the order of the review), 11.01 -> 14.01: the same refusal as the other order."""
    from tests.test_pay_from_edit_pg import enrol, jan_group, put as put_pay

    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-11", added=D(2027, 1, 12))
    forgive(world, fixed_today, s, g, 200_000, D(2027, 1, 14))
    paid(world, fixed_today, s, g, 354_000, D(2027, 1, 15))
    fixed_today(D(2027, 1, 15))
    r = put_pay(world, s, g, "2027-01-14", "2027-01-11")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "PAY_FROM_FORGIVEN" and r.json()["detail"]["message"] == "14.01 простили 200\u00a0000\u00a0сум. Сначала отмените прощение", r.text


# ================================================================================================ p.3: the seven days of an administrator
def administrator(world):
    from tests.ops_helpers import grant_money_right
    from tests.pg_world import make_client

    grant_money_right(world)
    return make_client(world, user=world.admin, org_role="admin")


OLD_TEXT = "Начало занятий с датой старше 7 дней указывает владелец"


def test_r4_3_an_administrator_corrects_only_what_is_not_older_than_seven_days_the_owner_everything(world, fixed_today):
    """The days from 15.01 (written 05.01), the student pays from 11.01 (Mon 11.01 lies before the start): 15.01 -> 11.01.  On 14.01 the earliest date is 11.01, three days: the administrator with the money right writes it.  On
    20.01 it is nine days: 403 for the administrator (the probe too), the owner writes."""
    from tests.test_lessons_start_pg import late_group, student_from

    g = late_group(world, fixed_today, start_day=D(2027, 1, 15), written=D(2027, 1, 5))
    student_from(world, fixed_today, g, "Ученик", today=D(2027, 1, 5), pay_from="2027-01-11")
    admin = administrator(world)
    fixed_today(D(2027, 1, 20))
    for dry in (True, False):
        r = put(world, g, "2027-01-11", "2027-01-15", dry=dry, client=admin)
        assert r.status_code == 403 and r.json()["detail"]["code"] == "BACKDATE_OWNER_ONLY" and r.json()["detail"]["message"] == OLD_TEXT, r.text
    assert lines(world, g, "lessons_start_set") == []
    fixed_today(D(2027, 1, 14))
    assert put(world, g, "2027-01-11", "2027-01-15", client=admin).status_code == 200
    fixed_today(D(2027, 1, 20))
    assert put(world, g, "2027-01-13", "2027-01-11").status_code == 200          # the owner: any age


def test_r4_3_the_answer_no_over_old_sums_is_the_owners(world, fixed_today):
    """Students pay from 28.11 and 10.12: the first paid day of those whose sums change is 01.12 - far older than seven days: «Нет» by the administrator is 403, by the owner 200."""
    g, people = early_intake(world, fixed_today)
    admin = administrator(world)
    for dry in (True, False):
        r = put(world, g, "2027-01-11", "2027-01-11", dry=dry, client=admin, answer="no")
        assert r.status_code == 403 and r.json()["detail"]["message"] == OLD_TEXT, r.text
    assert lines(world, g, "lessons_start_confirmed") == []
    assert put(world, g, "2027-01-11", "2027-01-11", answer="no").status_code == 200


def test_r4_3_the_answer_no_that_moves_no_sum_is_not_held_by_the_seven_days(world, fixed_today):
    """Written down on 05.01 after the days «с 11.01», pays from 01.01: the book counts him from 11.01 already (554 000), «Нет» changes nothing.  On 25.01 (fourteen days) the administrator with the money right still answers: 200, one line."""
    from tests.test_lessons_start_pg import late_group, student_from

    g = late_group(world, fixed_today, start_day=D(2027, 1, 11), written=D(2027, 1, 5))
    student_from(world, fixed_today, g, "Ученик", today=D(2027, 1, 5), pay_from="2027-01-01")
    admin = administrator(world)
    fixed_today(D(2027, 1, 25))
    r = put(world, g, "2027-01-11", "2027-01-11", client=admin, answer="no")
    assert r.status_code == 200, r.text
    assert len(lines(world, g, "lessons_start_confirmed")) == 1


# ================================================================================================ p.4 / p.5 (the words)
def test_r4_5_a_student_who_pays_from_an_earlier_day_is_in_the_roster_of_the_new_lessons_no_phrase_about_the_late_ones(world, fixed_today):
    """The student was written down on 14.01 «с 11.01» (his stay begins 11.01 in the roster), the start 15.01 -> 11.01: the lessons that appear (11.01, 13.01) have him - no «Кого добавили позже этих уроков»; a student written down
    on 14.01 «с 15.01» is not in them: the phrase stands."""
    from tests.test_lessons_start_pg import late_group, student_from

    g = late_group(world, fixed_today, written=D(2027, 1, 5), start_day=D(2027, 1, 15))
    student_from(world, fixed_today, g, "Ранний", today=D(2027, 1, 14), pay_from="2027-01-11")
    fixed_today(D(2027, 1, 14))
    text = put(world, g, "2027-01-11", "2027-01-15", dry=True).json()["datesText"]
    assert text == "В журнале появятся прошедшие уроки: пн 11.01, ср 13.01. Отметить их можно после сохранения.", text
    student_from(world, fixed_today, g, "Поздний", today=D(2027, 1, 14), pay_from="2027-01-15")
    fixed_today(D(2027, 1, 14))
    text = put(world, g, "2027-01-11", "2027-01-15", dry=True).json()["datesText"]
    assert text.endswith("Кого добавили позже этих уроков, в них не входят."), text


def test_r4_5_the_sums_of_a_move_do_not_show_the_money_laid_on_a_month_that_has_not_begun(world, fixed_today):
    """The start 11.01 -> 18.01 (the whole month forgiven, so it is allowed): the sums say January only; before the reading on the day of the charge, «февраль 0 → 800 000» was told (the advance on February).  And a group that
    begins 15.02 (today 20.01) still shows February: its period is the one that begins on the day the start is charged from."""
    from tests.test_lessons_start_pg import late_group, student_from

    g, (s,) = forgiven_world(world, fixed_today)
    forgive(world, fixed_today, s, g, 554_000, D(2027, 1, 14))
    fixed_today(D(2027, 1, 15))
    r = put(world, g, "2027-01-18", "2027-01-11", dry=True)
    assert r.status_code == 200 and [b["title"] for b in r.json()["money"]] == ["Сумма за январь:"], r.json()["money"]


def test_r4_5_a_group_that_begins_in_february_still_shows_february(world, fixed_today):
    from tests.test_lessons_start_pg import late_group, student_from

    g = late_group(world, fixed_today, start_day=D(2027, 2, 15), written=D(2027, 1, 14))
    student_from(world, fixed_today, g, "Ученик", today=D(2027, 1, 14), pay_from="2027-02-01")
    fixed_today(D(2027, 1, 20))
    r = put(world, g, "2027-02-08", "2027-02-15", dry=True)
    assert r.status_code == 200 and [b["title"] for b in r.json()["money"]] == ["Сумма за февраль:"], r.text


def test_r4_5_pay_from_says_nothing_about_the_teacher_when_nothing_was_marked(world, fixed_today):
    """«Оплата с» 11.01 -> 18.01: the lessons 11, 13, 15.01 are free; with two marks «был» the teacher is paid for them (the old test t02); with NO mark the payroll has nothing to count - the sentence is not told."""
    from tests.test_pay_from_edit_pg import enrol, jan_group, put as put_pay

    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-11", added=D(2027, 1, 10), pay=800_000)
    fixed_today(D(2027, 1, 14))
    text = put_pay(world, s, g, "2027-01-18", "2027-01-11", dry=True).json()["datesText"]
    assert text == "Не оплачиваются уроки: пн 11.01, ср 13.01, пт 15.01.", text
