"""ALGO-95 / ALGO-102, the fixes after the review of the code (ALGO95_R3_SPEC): every item is a world with numbers worked out by hand, red on 35b9aa8b.  January 2027 (1.01 is a Friday), price 800 000."""
from datetime import date

import pytest

from tests.money1b_helpers import clock_at
from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import led, leave, no_exams, paid, part, stand, stopped  # noqa: F401  (fixtures)
from tests.test_lessons_start_pg import SLOTS, card, cancelled_rows, day_off, late_group, lines, put, schedule_of, student_from, summary  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date


def refund_world(world, fixed_today):
    """Mon / Fri from 04.01, a student paid 800 000, left on 12.01 and a refund of 100 000 stands in the group (so the money check holds its transaction); 20.01 (Wednesday) is a day off given earlier."""
    g = late_group(world, fixed_today, start_day=D(2027, 1, 4), written=D(2026, 12, 28), weekdays=(1, 5), hours=(15, 17))
    s = student_from(world, fixed_today, g, "Ученик", today=D(2026, 12, 28), pay_from="2027-01-04")
    paid(world, fixed_today, s, g, 800_000, D(2027, 1, 5))
    day_off(world, fixed_today, D(2027, 1, 20), on=D(2027, 1, 6))
    leave(world, fixed_today, g, s, D(2027, 1, 12), hhmm="10:00", refund=None)
    fixed_today(D(2027, 1, 12))
    with clock_at("11:00"):
        assert owner(world).post(f"{API}/org/memberships/{membership(world, s, g).id}/refunds", json={"amount": 100_000, "method": "cash", "reason": "Ушёл"}).status_code == 201
    return g, s


def test_k1_a_new_day_over_a_day_off_of_the_centre_is_written_when_the_group_holds_a_refund(world, fixed_today):
    """Wednesday 13.01 is added; Wednesday 20.01 is a day off given before: the day is written (201, 3 days in the schedule) and the lesson of 20.01 is cancelled as a holiday (it was a 500 and nothing written)."""
    g, _ = refund_world(world, fixed_today)
    fixed_today(D(2027, 1, 13))
    with clock_at("09:00"):
        r = owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": 3, "startTime": "18:00", "endTime": "19:00", "validFrom": "2027-01-13", "format": "offline"})
    assert r.status_code == 201, r.text
    assert len(schedule_of(world, g)) == 3 and cancelled_rows(world, g) == [("2027-01-20", "holiday")]
    assert [w["code"] for w in r.json()["warnings"]] == ["DAY_OFF_CANCELLED"]          # the sentence of the cancellation is still in the answer


def test_k1_stopping_a_day_is_written_when_the_group_holds_a_refund(world, fixed_today):
    """Friday is stopped from 20.01 (the usual road of the stop): 200 and the stop stands - the same group, the same check."""
    g, _ = refund_world(world, fixed_today)
    fixed_today(D(2027, 1, 13))
    with clock_at("09:00"):
        r = owner(world).post(f"{API}/org/schedule/lessons/{SLOTS[5]}/recurrence/end", json={"effectiveFrom": "2027-01-20", "reason": "Курс закончен", "groupId": str(g.id)})
    assert r.status_code == 200, r.text


# ================================================================================================ p.6 (В5): a stopped day
def stopped_world(world, fixed_today, stop_lesson=5, stop_from="2027-01-13", stop_day=D(2027, 1, 12)):
    """Mon / Wed / Fri written on 28.12 «from 04.01» (the start is Mon 04.01); the student pays from 04.01; the day ``stop_lesson`` is stopped from ``stop_from``.  January by the template of the original days: Mon 4 11 18 25, Wed 6 13 20 27,
    Fri 1 8 15 22 29 = 13 (a stop written later does not change it); the real lessons of the student: Mon 4, Wed 4, Fri 08.01 only = 9."""
    g = late_group(world, fixed_today, start_day=D(2027, 1, 4), written=D(2026, 12, 28))
    s = student_from(world, fixed_today, g, "Ученик", today=D(2026, 12, 28), pay_from="2027-01-04")
    stopped(world, fixed_today, g, stop_day, stop_from, lesson=SLOTS[stop_lesson])
    fixed_today(D(2027, 1, 13))
    return g, s


def test_b5_forward_past_the_last_lesson_of_a_stopped_day_is_refused_and_the_last_date_that_keeps_it_is_named(world, fixed_today):
    """Friday is stopped from 13.01 (one Friday lesson, 08.01).  Start 04.01 -> 18.01 would leave Friday with no lesson at all: refused for the probe and the write, nothing written; 08.01 keeps it (Mon 04.01 and Wed 06.01 go), and
    11.01 does not.  By hand, January 800 000: 9 of 13 = 553 846 -> 554 000 before; from 08.01: Mon 11 18 25 + Wed 13 20 27 + Fri 8 = 7 of 13 = 430 769 -> 431 000; the way back is 554 000 and the days as they were."""
    from tests.test_lessons_start_pg import january

    g, s = stopped_world(world, fixed_today)
    assert january(world, s, g) == (554_000, "lessons", 9, 13)
    before = schedule_of(world, g)
    for typed in ("2027-01-18", "2027-01-11", "2027-01-09"):
        for dry in (True, False):
            r = put(world, g, typed, "2027-01-04", dry=dry)
            d = r.json()["detail"]
            assert r.status_code == 409 and d["code"] == "LESSONS_START_STOPPED_DAY" and d["message"] == "Дальше 08.01 нельзя: пятницу убрали из расписания с 13.01", r.text
    assert schedule_of(world, g) == before and lines(world, g, "lessons_start_set") == []
    r = put(world, g, "2027-01-08", "2027-01-04")
    assert r.status_code == 200 and r.json()["date"] == "2027-01-08", r.text
    assert january(world, s, g) == (431_000, "lessons", 7, 13)
    assert card(world, g)["date"] == "2027-01-08"
    r = put(world, g, "2027-01-04", "2027-01-08")
    assert r.status_code == 200 and r.json()["date"] == "2027-01-04", r.text
    assert january(world, s, g) == (554_000, "lessons", 9, 13) and schedule_of(world, g) == before


def test_b5_a_day_stopped_after_its_only_lesson_does_not_hold_a_phantom_lesson(world, fixed_today):
    """Monday is stopped from 06.01 (its only lesson is 04.01, not marked).  Any start after 04.01 would leave Monday no lesson: refused without a date («Сдвинуть вперёд нельзя»); the old code moved the start to a Monday 18.01 that
    the schedule does not have."""
    g, s = stopped_world(world, fixed_today, stop_lesson=1, stop_from="2027-01-06", stop_day=D(2027, 1, 5))
    before = schedule_of(world, g)
    r = put(world, g, "2027-01-18", "2027-01-04")
    d = r.json()["detail"]
    assert r.status_code == 409 and d["code"] == "LESSONS_START_STOPPED_DAY" and d["message"] == "Сдвинуть вперёд нельзя: понедельник убрали из расписания с 06.01", r.text
    assert schedule_of(world, g) == before and card(world, g)["date"] == "2027-01-04"


# ================================================================================================ p.4 (В3): the day off is written WITH the move
def test_b3_the_lessons_that_appear_on_a_day_off_cost_nothing_in_the_sums_the_move_names(world, fixed_today):
    """Mon / Wed / Fri from 15.01 (the first lesson Fri 15.01), 08.01 (Fri) is a day off; the student pays from 01.01: 7 of 13 = 431 000.  Start 15.01 -> 06.01: Wed 06.01, Mon 11.01 and Wed 13.01 appear and Fri 08.01
    appears AS A HOLIDAY (the family does not lose it): 11 of 13 = 677 000; the probe and the write name the same sum, and it is what the book says afterwards."""
    from tests.test_lessons_start_pg import january

    g = late_group(world, fixed_today)
    s = student_from(world, fixed_today, g, "Ученик")
    day_off(world, fixed_today, D(2027, 1, 8), on=D(2027, 1, 7))
    fixed_today(D(2027, 1, 14))
    probe = put(world, g, "2027-01-06", "2027-01-15", dry=True).json()
    assert cancelled_rows(world, g) == []
    r = put(world, g, "2027-01-06", "2027-01-15")
    assert r.status_code == 200 and cancelled_rows(world, g) == [("2027-01-08", "holiday")]
    assert january(world, s, g) == (677_000, "lessons", 11, 13)          # Wed 6, Fri 8 (a holiday: the family does not lose it), Mon 11, Wed 13, Fri 15, Mon 18, Wed 20, Fri 22, Mon 25, Wed 27, Fri 29 = 11 of 13
    assert probe["money"] == [{"title": "Сумма за январь:", "rows": [{"label": "Ученик Ученик", "was": 431_000, "will": 677_000}], "notes": []}]
    assert {k: v for k, v in r.json().items() if k != "dryRun"} == {k: v for k, v in probe.items() if k != "dryRun"}


# ================================================================================================ p.2 (В1): a day written later is in the window of the comparison
def two_evenings(world, fixed_today):
    """Mon / Wed written on 11.01 in the morning «from 11.01» (the start is Mon 11.01); Tuesday written on 12.01 at 20:00 «from 13.01» (its first lesson is 19.01).  The start goes to 04.01: Tuesday takes the start too and
    gets Tue 05.01 and Tue 12.01 (the day before its old first lesson) - the old window stopped at 11.01 and did not see the second one."""
    g = late_group(world, fixed_today, start_day=D(2027, 1, 11), written=D(2027, 1, 11), weekdays=(1, 3))
    student_from(world, fixed_today, g, "Ученик", today=D(2027, 1, 11))
    return g


def tuesday(world, fixed_today, g):
    fixed_today(D(2027, 1, 12))
    with clock_at("20:00"):
        r = owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": 2, "startTime": "17:00", "endTime": "18:00", "validFrom": "2027-01-13", "format": "offline"})
    assert r.status_code == 201, r.text


def test_b1_the_lesson_that_appears_a_week_after_the_old_start_is_named_and_a_day_off_on_it_is_taken_off(world, fixed_today):
    """12.01 (Tue) is a day off given on 11.01: the move 11.01 -> 04.01 names Tue 05.01 and Tue 12.01 (12.01 on the day off: a holiday row, 05.01 an ordinary lesson)."""
    g = two_evenings(world, fixed_today)
    day_off(world, fixed_today, D(2027, 1, 12), on=D(2027, 1, 11))
    tuesday(world, fixed_today, g)
    fixed_today(D(2027, 1, 12))
    probe = put(world, g, "2027-01-04", "2027-01-11", dry=True).json()
    assert probe["datesText"] == ("В журнале появятся прошедшие уроки: пн 04.01, вт 05.01, ср 06.01. Отметить их можно после сохранения. В расписании появятся уроки: вт 12.01. "
                                  "Кого добавили позже этих уроков, в них не входят. На выходной приходится: вт 12.01 — эти уроки снимутся сами.")
    assert put(world, g, "2027-01-04", "2027-01-11").status_code == 200
    assert cancelled_rows(world, g) == [("2027-01-12", "holiday")]


def test_b1_an_extra_lesson_of_the_group_on_the_second_tuesday_stops_the_move(world, fixed_today):
    """An extra lesson Tue 12.01 17:00-18:00 stands (a make-up or an extra one, the same time as the new Tuesday): the move 11.01 -> 04.01 is refused naming 12.01, nothing is written (the old window never looked at it)."""
    g = two_evenings(world, fixed_today)
    fixed_today(D(2027, 1, 11))
    with clock_at("10:00"):
        r = owner(world).post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": "2027-01-12", "startTime": "17:00", "endTime": "18:00", "purpose": "extra", "money": "none"})
    assert r.status_code == 201, r.text
    tuesday(world, fixed_today, g)
    before = schedule_of(world, g)
    for dry in (True, False):
        r = put(world, g, "2027-01-04", "2027-01-11", dry=dry)
        d = r.json()["detail"]
        assert r.status_code == 409 and d["code"] == "LESSONS_START_OVERLAP" and d["message"] == "Урок вт 12.01 17:00 совпал бы по времени с разовым уроком группы (17:00–18:00). Отмените или перенесите разовый урок", r.text
    assert schedule_of(world, g) == before and lines(world, g, "lessons_start_set") == []


def test_b1_a_forward_move_that_makes_a_lesson_appear_is_checked_too(world, fixed_today):
    """Only Mon from 11.01 (written 11.01 in the morning), Tuesday 17:00 written on 12.01 at 20:00 «from 13.01», an extra lesson Tue 12.01 17:00 stands.  The start goes FORWARD 11.01 -> 12.01 (Monday 11.01 was not held): the
    first lesson is Tue 12.01 (Tuesday took the start with the original days) - the lesson that appears covers the extra one: refused (before: written, two lessons at one time)."""
    g = late_group(world, fixed_today, start_day=D(2027, 1, 11), written=D(2027, 1, 11), weekdays=(1,), hours=(15,))
    student_from(world, fixed_today, g, "Ученик", today=D(2027, 1, 11))
    fixed_today(D(2027, 1, 12))
    with clock_at("10:00"):
        assert owner(world).post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": "2027-01-12", "startTime": "17:00", "endTime": "18:00", "purpose": "extra", "money": "none"}).status_code == 201
    tuesday(world, fixed_today, g)
    before = schedule_of(world, g)
    r = put(world, g, "2027-01-12", "2027-01-11")
    d = r.json()["detail"]
    assert r.status_code == 409 and d["code"] == "LESSONS_START_OVERLAP" and d["message"].startswith("Урок вт 12.01 17:00 совпал бы"), r.text
    assert schedule_of(world, g) == before


# ================================================================================================ p.3 (В2): a date before the accounting does not move the start away from the lessons
def early_group(world, fixed_today):
    """The schedule acts from 14.12.2026 (Mon / Wed / Fri), the accounting of the centre starts on 01.01.2027 (the launch of a real centre): the start is Mon 14.12."""
    g = stand(world, fixed_today, name="5А", price=800_000, slots=[], start="2027-01-01", day=D(2026, 12, 10))
    fixed_today(D(2026, 12, 12))
    with clock_at("09:00"):
        for hour, weekday in ((15, 1), (16, 3), (17, 5)):
            r = owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": weekday, "startTime": f"{hour}:00", "endTime": f"{hour + 1}:00", "validFrom": "2026-12-14", "format": "offline"})
            assert r.status_code == 201, r.text
    student_from(world, fixed_today, g, "Ученик", today=D(2026, 12, 12))
    fixed_today(D(2026, 12, 21))
    return g


@pytest.mark.parametrize("typed", ["2026-12-14", "2026-12-07"])
def test_b2_a_date_that_is_the_current_start_or_before_it_moves_nothing(world, fixed_today, typed):
    """Start 14.12, accounting 01.01.  Typed 14.12 (the start itself) or 07.12 (before the lessons): the start stays 14.12 - it did go to Mon 04.01 (the first lesson from the accounting): lessons 14.12-31.12 were taken
    out of the journal.  Probe and write say the same, nothing is written, the schedule is what it was."""
    g = early_group(world, fixed_today)
    before = schedule_of(world, g)
    for dry in (True, False):
        r = put(world, g, typed, "2026-12-14", dry=dry)
        assert r.status_code == 200 and r.json()["date"] == "2026-12-14" and r.json()["money"] == [] and r.json()["datesText"] is None, r.text
        assert r.json()["savedText"] == "Уроки считаются с 14.12", r.text
    assert r.json()["limitText"] == (None if typed == "2026-12-14" else "Раньше 14.12 уроков нет: группа начала с этого дня")
    assert schedule_of(world, g) == before and lines(world, g, "lessons_start_set") == [] and card(world, g)["date"] == "2026-12-14"


def test_b2_the_answer_no_on_the_same_date_is_the_answer_not_a_move(world, fixed_today):
    """The same start 14.12 typed with the answer «no»: written once as the answer (a line of the journal), nothing moves."""
    g = early_group(world, fixed_today)
    before = schedule_of(world, g)
    for _ in range(2):
        r = put(world, g, "2026-12-14", "2026-12-14", answer="no")
        assert r.status_code == 200 and r.json()["date"] == "2026-12-14" and r.json()["savedText"] == "Записано: до 14.12 группа не занималась", r.text
    assert len(lines(world, g, "lessons_start_confirmed")) == 1 and lines(world, g, "lessons_start_set") == [] and schedule_of(world, g) == before


def test_b2_the_exams_are_asked_by_the_date_the_plan_reads(world, fixed_today, monkeypatch):
    """A date before the accounting is read as the accounting (or the start when that is later): exam-service is asked by THAT date - a typed date that is not later than the start asked nothing before, while the plan moved the
    start forward.  Now typed 07.12 asks nothing because nothing moves; typed 02.01 (a move forward to Mon 04.01) asks."""
    from src.auth.lessons_start import LessonsStartService

    g = early_group(world, fixed_today)
    asked = []
    monkeypatch.setattr("src.auth.service.AuthService._fetch_exam_recurring_end_impact", lambda self, **kw: asked.append(kw["lesson_id"]) or {"exams": []})
    service = LessonsStartService(world.db)
    assert service.exam_records(world.org.id, g.id, D(2026, 12, 7), D(2026, 12, 14)) == [] and asked == []
    service.exam_records(world.org.id, g.id, D(2027, 1, 2), D(2026, 12, 14))
    assert len(asked) == 3          # one question for each of the three days


# ================================================================================================ p.5 (В4): a one-off lesson at the same time
def one_off_world(world, fixed_today, how):
    """Mon / Wed / Fri written on 05.01 «from 15.01» (the lessons begin on Fri 15.01); the owner gave an extra lesson Mon 11.01 15:30-16:30 on 05.01.  By 14.01 it is ``how``: stays ahead of its time / is cancelled / is held."""
    from tests.ops_helpers import seen_version

    g = late_group(world, fixed_today, start_day=D(2027, 1, 15), written=D(2027, 1, 5))
    s = student_from(world, fixed_today, g, "Ученик", today=D(2027, 1, 5))
    fixed_today(D(2027, 1, 5))
    with clock_at("10:00"):
        r = owner(world).post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": "2027-01-11", "startTime": "15:30", "endTime": "16:30", "purpose": "extra", "money": "none"})
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    fixed_today(D(2027, 1, 14))
    if how != "waits":
        with clock_at("20:00"):
            assert owner(world).post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": "2027-01-11", "lessonId": oid}).status_code in (200, 201)
            body = {"lessonDate": "2027-01-11", "lessonId": oid, **seen_version(world, g, "2027-01-11", oid)}
            body.update({"status": "cancelled", "cancellationReason": "Не нужен", "cancellationKind": "holiday"} if how == "cancelled" else {"status": "completed", "records": {str(s.id): "present"}})
            r = owner(world).post(f"{API}/org/groups/{g.id}/attendance", json=body)
            assert r.status_code == 200, r.text
    return g


def test_b4_a_one_off_lesson_that_waits_stops_the_move_as_before(world, fixed_today):
    g = one_off_world(world, fixed_today, "waits")
    r = put(world, g, "2027-01-11", "2027-01-15")
    assert r.status_code == 409 and r.json()["detail"]["message"] == "Урок пн 11.01 15:00 совпал бы по времени с разовым уроком группы (15:30–16:30). Отмените или перенесите разовый урок", r.text


def test_b4_a_cancelled_one_off_lesson_does_not_stand_in_the_way(world, fixed_today):
    """The refusal says «отмените разовый урок»: after the cancellation the way must be open (it was a dead end)."""
    g = one_off_world(world, fixed_today, "cancelled")
    r = put(world, g, "2027-01-11", "2027-01-15")
    assert r.status_code == 200 and r.json()["date"] == "2027-01-11", r.text


def test_b4_a_held_one_off_lesson_refuses_with_the_way_out_the_nearest_start_that_does_not_cover_it(world, fixed_today):
    """The extra lesson of Mon 11.01 15:30-16:30 was HELD: it cannot be taken off.  Start 15.01 -> 11.01 would put Mon 11.01 15:00 over it: refused, and the answer says «Начните с 13.01» (Wed 13.01 appears and nothing covers it);
    the start 13.01 is accepted."""
    g = one_off_world(world, fixed_today, "held")
    before = schedule_of(world, g)
    for dry in (True, False):
        r = put(world, g, "2027-01-11", "2027-01-15", dry=dry)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "LESSONS_START_OVERLAP" and r.json()["detail"]["message"] == "Урок пн 11.01 15:30 уже проведён разовым. Начните с 13.01", r.text
    assert schedule_of(world, g) == before
    r = put(world, g, "2027-01-13", "2027-01-15")
    assert r.status_code == 200 and r.json()["date"] == "2027-01-13", r.text


# ================================================================================================ p.7 (В6): the night after a move of the start of the group the money came from
def url_of(g):
    return f"{API}/org/groups/{g.id}/lessons-start"


def transfer_world(world, fixed_today):
    """A (start 15.01, the student pays from 01.01, paid 800 000 on 14.01) -> B on Wed 20.01.  By hand, A's January up to the transfer: Fri 15, Mon 18, Wed 20 = 3 of 13 = 185 000 (184 615); what stays is 615 000, B charges
    300 000 and the advance is 315 000.  The owner says «A worked from 11.01»: A = Mon 11, Wed 13 more = 5 of 13 = 308 000 (307 692); B's advance is 800 000 - 308 000 - 300 000 = 192 000."""
    from tests.money1b_helpers import account, transfer

    a = late_group(world, fixed_today, name="А")
    s = student_from(world, fixed_today, a, "Ученик")
    b = stand(world, fixed_today, name="Б", price=800_000, slots=[], start="2027-01-01", day=D(2027, 1, 14))
    fixed_today(D(2027, 1, 14))
    with clock_at("09:00"):
        for hour, weekday in ((8, 2), (9, 4)):
            assert owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(b.id), "dayOfWeek": weekday, "startTime": f"{hour:02d}:00", "endTime": f"{hour + 1:02d}:00", "validFrom": "2027-01-15", "format": "offline"}).status_code == 201
    paid(world, fixed_today, s, a, 800_000, D(2027, 1, 14))
    fixed_today(D(2027, 1, 20))
    with clock_at("21:00"):
        transfer(world, s, b)
    fixed_today(D(2027, 1, 21))

    def books():
        return [(x.charged, x.debt, x.advance) for x in (account(world, membership(world, s, a).id, D(2027, 1, 21)), account(world, membership(world, s, b).id, D(2027, 1, 21)))]

    return a, b, s, books


def test_b6_the_night_explains_the_money_of_the_receiving_group_by_the_move_of_the_start_of_the_group_it_came_from(world, fixed_today):
    from src.auth import money_reconcile as mr

    a, b, s, books = transfer_world(world, fixed_today)
    assert books() == [(185_000, 0, 0), (300_000, 0, 315_000)]
    mr.run(world.db, apply=True, only=[world.org.id])
    with clock_at("14:30"):          # after the night of the day (the clock of the world stands at noon)
        assert owner(world).put(url_of(a), json={"date": "2027-01-11", "expected": "2027-01-15"}).status_code == 200
    assert books() == [(308_000, 0, 0), (300_000, 0, 192_000)]
    fixed_today(D(2027, 1, 22))
    out = mr.run(world.db, apply=True, only=[world.org.id])
    assert out["items"] == [], [(i["invariant"], i["key"], i.get("expected"), i.get("actual")) for i in out["items"]]


def test_b6_a_move_in_another_group_still_explains_nothing_here(world, fixed_today):
    """The same transfer, but the owner moves the start of ANOTHER group (С, nobody of the family there): the receiving membership B is not explained by it."""
    from src.auth import money_reconcile as mr
    from src.models.auth import StudentGroup

    a, b, s, books = transfer_world(world, fixed_today)
    c = late_group(world, fixed_today, name="В", weekdays=(6, 7), hours=(12, 13), start_day=D(2027, 1, 16), written=D(2027, 1, 14))
    student_from(world, fixed_today, c, "Другой", today=D(2027, 1, 14))
    fixed_today(D(2027, 1, 21))
    member_b = membership(world, s, b).id
    since = {member_b: D(2027, 1, 21)}
    from datetime import datetime

    since = {member_b: datetime(2027, 1, 21, 4, 0)}          # 09:00 of the business day, after the transfer, before any move
    assert put(world, c, "2027-01-09", "2027-01-16").status_code == 200
    assert member_b not in mr._explaining_events(world.db, world.org.id, since)[1]
    assert put(world, a, "2027-01-11", "2027-01-15").status_code == 200
    assert member_b in mr._explaining_events(world.db, world.org.id, since)[1]


# ================================================================================================ p.9 (В7): «Оплаты» - the number of queries does not grow with the groups
class Counted:
    """The statements the database gets inside the block."""

    def __init__(self, world):
        self.bind, self.n = world.db.get_bind(), 0

    def __enter__(self):
        from sqlalchemy import event

        event.listen(self.bind, "before_cursor_execute", self.hit)
        return self

    def hit(self, *args):
        self.n += 1

    def __exit__(self, *exc):
        from sqlalchemy import event

        event.remove(self.bind, "before_cursor_execute", self.hit)


def add_group(world, fixed_today, i, early=False):
    """Group ``i`` with one student; only the first one pays earlier than its group begins (from 01.01 when it begins 15.01): one open question, the others are quiet (the student pays from the start)."""
    g = late_group(world, fixed_today, name=f"Г{i}", weekdays=((i % 7) + 1,), hours=(8 + i,), start_day=D(2027, 1, 15))
    student_from(world, fixed_today, g, f"Ученик {i}", pay_from="2027-01-01" if i == 0 or early else "2027-01-15")


def queries_of_the_page(world, fixed_today):
    from src.auth.payments_service import PaymentService

    fixed_today(D(2027, 1, 14))
    world.db.expire_all()
    with clock_at("11:00"), Counted(world) as counted:
        out = PaymentService(world.db).summary(str(world.org.id))
    return counted.n, getattr(out, "lessonsStartOpen", None)


def test_b7_two_groups_and_eight_groups_cost_the_same_number_of_queries(world, fixed_today):
    """The page of the payments asks the start of a group only where somebody has a day moved to its opening, and the leavers of all such groups in one query: 2 groups and 8 groups (one of them with a question) = the
    same number of statements (it grew by several for every group)."""
    for i in range(2):
        add_group(world, fixed_today, i)
    n2, open2 = queries_of_the_page(world, fixed_today)
    for i in range(2, 8):
        add_group(world, fixed_today, i)
    n8, open8 = queries_of_the_page(world, fixed_today)
    print("QUERIES", n2, n8)
    assert open2 == open8 and open2 is not None and n2 == n8, (n2, n8)


def test_b7_the_same_when_every_group_has_a_question_the_leavers_are_one_query(world, fixed_today):
    """Every group has a student who pays earlier (all 2 and all 8 ask): the rows of the leavers are ONE query for all of them, not one per group."""
    for i in range(2):
        add_group(world, fixed_today, i, early=True)
    n2, open2 = queries_of_the_page(world, fixed_today)
    for i in range(2, 8):
        add_group(world, fixed_today, i, early=True)
    n8, open8 = queries_of_the_page(world, fixed_today)
    print("QUERIES-ALL", n2, n8)
    assert open2 is not None and open8 is not None and open2.count == 2 and open8.count == 8
    assert n8 == n2, (n2, n8)


# ================================================================================================ p.8 (В8): a «personal month» - the period moves, the sum does not
def personal_world(world, fixed_today, people):
    """The centre counts the month from the day of the payment («личный месяц»): Mon / Wed / Fri written «from 15.01», the students pay from 01.01 - the period of each is 15.01-14.02 (800 000).  The start 15.01 -> 11.01
    moves the period to 11.01-10.02: the sum stays 800 000."""
    from tests.test_ledger_freeze_a_pg import settings_block

    g = stand(world, fixed_today, name="5А", price=800_000, slots=[], start="2027-01-01", day=D(2027, 1, 5))
    settings_block(world, accounting_start_date="2027-01-01", billing_anchor="payment_date")
    fixed_today(D(2027, 1, 14))
    with clock_at("09:00"):
        for hour, weekday in ((15, 1), (16, 3), (17, 5)):
            assert owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": weekday, "startTime": f"{hour}:00", "endTime": f"{hour + 1}:00", "validFrom": "2027-01-15", "format": "offline"}).status_code == 201
    for i in range(people):
        student_from(world, fixed_today, g, f"Ученик {i}")
    fixed_today(D(2027, 1, 20))
    return g


def test_b8_the_period_that_moves_while_its_sum_does_not_is_said_with_the_names_up_to_three_then_with_the_number(world, fixed_today):
    g = personal_world(world, fixed_today, 2)
    probe = put(world, g, "2027-01-11", "2027-01-15", dry=True).json()
    assert probe["money"] == [{"title": "Сумма за январь:", "rows": [], "notes": ["Период: 15.01–14.02 → 11.01–10.02 (Ученик Ученик 0, Ученик Ученик 1)"]}], probe["money"]


def test_b8_more_than_three_students_are_one_number(world, fixed_today):
    g = personal_world(world, fixed_today, 4)
    probe = put(world, g, "2027-01-11", "2027-01-15", dry=True).json()
    assert probe["money"] == [{"title": "Сумма за январь:", "rows": [], "notes": ["Период: 15.01–14.02 → 11.01–10.02 (у 4 учеников)"]}], probe["money"]


def test_b8_the_answer_no_does_not_write_zero_lessons_of_zero(world, fixed_today):
    """A period by days has no lessons to count: «У 3 учеников январь — 800 000», not «, 0 уроков из 0»."""
    g = personal_world(world, fixed_today, 3)
    probe = put(world, g, "2027-01-15", "2027-01-15", dry=True, answer="no").json()
    assert probe["money"] == [{"title": "Сумма за январь:", "rows": [], "notes": ["У 3 учеников январь — 800\u00a0000"]}], probe["money"]


# ================================================================================================ p.11: the answer «Нет» is a money action
def early_intake(world, fixed_today):
    """No schedule yet; three students are written down on 28.11, 10.12 and 03.01 (the accounting of the centre starts 01.12); on 05.01 the days Mon / Wed / Fri are written «from 11.01» (the first lesson Mon 11.01)."""
    from tests.test_ledger_freeze_a_pg import student

    g = stand(world, fixed_today, name="5А", price=800_000, slots=[], start="2026-12-01", day=D(2026, 11, 28))
    people = [student(world, fixed_today, g, name, day) for name, day in (("Первый", D(2026, 11, 28)), ("Второй", D(2026, 12, 10)), ("Третий", D(2027, 1, 3)))]
    fixed_today(D(2027, 1, 5))
    with clock_at("09:00"):
        for hour, weekday in ((15, 1), (16, 3), (17, 5)):
            r = owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": weekday, "startTime": f"{hour}:00", "endTime": f"{hour + 1}:00", "validFrom": "2027-01-11", "format": "offline"})
            assert r.status_code == 201, r.text
            SLOTS[weekday] = r.json()["id"]
    fixed_today(D(2027, 1, 14))
    return g, people


def charged(world, people, g, day=D(2027, 1, 31)):
    from tests.money1b_helpers import account

    return [account(world, membership(world, s, g).id, day).charged for s in people]


def test_b11_the_answer_no_is_one_road_with_the_move_the_probe_names_the_sums_and_the_write_does_the_same(world, fixed_today):
    """By hand (price 800 000, the common month from the 1st; the accounting starts 01.12): before the answer the first one is charged December and January in full (800 000 + 800 000), the second January in full (the
    first lesson of the group is 11.01, he came on 10.12), the third 9 of 13 lessons of January = 553 846 -> 554 000.  The answer «Нет» (the group did not work before 11.01): everybody pays January by the lessons - 554 000;
    December of the first one is 0.  Probe = write, one line of the journal of the group and one of the money, a repeat writes nothing and names nothing."""
    g, people = early_intake(world, fixed_today)
    assert charged(world, people, g) == [1_600_000, 800_000, 554_000]
    before = schedule_of(world, g)
    probe = put(world, g, "2027-01-11", "2027-01-11", dry=True, answer="no").json()
    assert probe["money"] == [{"title": "Сумма за декабрь:", "rows": [{"label": "Ученик Первый", "was": 800_000, "will": 0}], "notes": []},
                              {"title": "Сумма за январь:", "rows": [{"label": "у 2 учеников", "was": 800_000, "will": 554_000}], "notes": []}], probe["money"]
    assert charged(world, people, g) == [1_600_000, 800_000, 554_000] and lines(world, g, "lessons_start_confirmed") == [] and money_of_start(world) == []          # the probe writes nothing
    r = put(world, g, "2027-01-11", "2027-01-11", answer="no")
    assert r.status_code == 200 and {k: v for k, v in r.json().items() if k != "dryRun"} == {k: v for k, v in probe.items() if k != "dryRun"}, r.text
    assert charged(world, people, g) == [554_000, 554_000, 554_000] and schedule_of(world, g) == before
    assert len(lines(world, g, "lessons_start_confirmed")) == 1 and len(money_of_start(world)) == 1 and money_of_start(world)[0].details["answer"] == "no"
    again = put(world, g, "2027-01-11", "2027-01-11", answer="no").json()
    assert again["money"] == [{"title": "Сумма за декабрь:", "rows": [], "notes": ["У 2 учеников декабрь — 0"]},
                              {"title": "Сумма за январь:", "rows": [], "notes": ["У 3 учеников январь — 554\u00a0000, 9 уроков из 13"]}], again["money"]          # nothing changes any more: the words, no rows
    assert len(lines(world, g, "lessons_start_confirmed")) == 1 and len(money_of_start(world)) == 1
    assert card(world, g)["question"] is None


def money_of_start(world):
    from src.models.auth import OrgMoneyAudit

    world.db.expire_all()
    return world.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == world.org.id, OrgMoneyAudit.action == "lessons_start_changed").all()


def test_b11_the_answer_yes_counts_december_and_january_by_the_schedule(world, fixed_today):
    """«Да, с 01.12»: the days begin on Tue 01.12?  The first lesson on or after it is Wed 02.12.  By hand, December 2026: Mon 7 14 21 28 (4), Wed 2 9 16 23 30 (5), Fri 4 11 18 25 (4) = 13 lessons; January: 13.  The first
    (came 28.11): 13/13 + 13/13 = 1 600 000; the second (came 10.12; Fri 11, Mon 14, Wed 16, Fri 18, Mon 21, Wed 23, Fri 25, Mon 28, Wed 30 = 9 of 13 = 553 846 -> 554 000) + January 800 000 = 1 354 000; the third (03.01: January
    from Sun 03.01 - Mon 4 .. = 12 of 13 = 738 462 -> 738 000)."""
    g, people = early_intake(world, fixed_today)
    r = put(world, g, "2026-12-01", "2027-01-11", answer="yes")
    assert r.status_code == 200 and r.json()["date"] == "2026-12-02", r.text
    assert charged(world, people, g) == [1_600_000, 1_354_000, 738_000]


def test_b11_the_money_handed_out_does_not_break_the_answer_and_the_advance_is_what_is_left(world, fixed_today):
    """The first one paid 1 700 000 (1 600 000 charged, 100 000 over) and took the 100 000 back (the group holds money handed out: the answer goes through the check, no 500).  By hand: he is charged 554 000 after the answer;
    he holds 1 700 000 - 100 000 = 1 600 000; the advance is 1 600 000 - 554 000 = 1 046 000."""
    from tests.money1b_helpers import account

    g, people = early_intake(world, fixed_today)
    first = people[0]
    fixed_today(D(2027, 1, 14))
    with clock_at("10:00"):
        paid(world, fixed_today, first, g, 1_700_000, D(2027, 1, 14))
    with clock_at("11:00"):
        r = owner(world).post(f"{API}/org/memberships/{membership(world, first, g).id}/refunds", json={"amount": 100_000, "refunded_on": "2027-01-14", "method": "cash", "reason": "Возврат"})
    assert r.status_code == 201, r.text
    r = put(world, g, "2027-01-11", "2027-01-11", answer="no")
    assert r.status_code == 200 and r.json().get("issued") is None, r.text
    ledger = account(world, membership(world, first, g).id, D(2027, 1, 31))
    assert (ledger.charged, ledger.advance) == (554_000, 1_046_000)


def test_b11_a_saved_sheet_that_the_answer_would_change_is_a_refusal_with_the_way_to_it(world, fixed_today):
    """The first one paid 1 000 000 (December in full, 200 000 of January by the old charge: the held lessons of 27.01 and 29.01 stay uncovered); after the answer January costs him 554 000 and 1 000 000 covers it, so the saved
    sheet of January would move: 409 LESSONS_START_SHEET, nothing written, the probe the same."""
    from types import SimpleNamespace

    from tests.ops_helpers import closed_sheet
    from tests.test_payroll_pg import calc, lesson

    g, people = early_intake(world, fixed_today)
    first = people[0]
    paid(world, fixed_today, first, g, 1_000_000, D(2027, 1, 14))
    lesson(world, D(2027, 1, 27), {first: "present"}, group=g, lesson_id=SLOTS[3])
    lesson(world, D(2027, 1, 29), {first: "present"}, group=g, lesson_id=SLOTS[5])
    fixed_today(D(2027, 2, 5))
    calc(world, SimpleNamespace(label="2027-01"), teacher_ids=[str(world.teacher.id)])
    closed_sheet(world, world.teacher, D(2027, 1, 1))
    for dry in (True, False):
        r = put(world, g, "2027-01-11", "2027-01-11", dry=dry, answer="no")
        d = r.json()["detail"]
        assert r.status_code == 409 and d["code"] == "LESSONS_START_SHEET" and d["link"] == {"text": "Открыть ведомость", "href": "/owner/payroll?month=2027-01"}, r.text
    assert lines(world, g, "lessons_start_confirmed") == [] and money_of_start(world) == []


def test_b11_a_start_that_was_changed_after_the_answer_asks_again(world, fixed_today):
    """The answer is for the start that was asked about.  After it the first day of the group moves by the schedule itself (Monday becomes Tuesday from 11.01: the first lesson is Tue 12.01): the answer of 11.01 does not stand,
    the question is on the card again and the first one is charged as before the answer (1 600 000)."""
    g, people = early_intake(world, fixed_today)
    fixed_today(D(2027, 1, 6))
    assert put(world, g, "2027-01-11", "2027-01-11", answer="no").status_code == 200
    assert charged(world, people, g)[0] == 554_000 and card(world, g)["question"] is None
    with clock_at("10:00"):
        r = owner(world).put(f"{API}/org/schedule/lessons/{SLOTS[1]}/recurrence", json={"effectiveFrom": "2027-01-11", "dayOfWeek": 2, "startTime": "15:00", "endTime": "16:00", "reason": "Перенос дня", "groupId": str(g.id)})
    assert r.status_code == 200, r.text
    c = card(world, g)
    assert c["date"] == "2027-01-12" and c["confirmed"] is False and c["question"] is not None
    assert charged(world, people, g)[0] == 1_600_000
