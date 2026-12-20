"""ALGO-100, part 1 (PostgreSQL): a student who PAYS for a lesson is in the roster of that lesson - the start of his stay for the roster is the EARLIER of the moment he was written down and
00:00 (Tashkent) of his «Оплата с» (``membership_periods.present_from``); the end is not touched, the money does not move.

World: January 2027, the centre counts the common month from the 1st, price 800 000, the group meets Mon / Wed / Fri 15:00 from 11.01 (the original schedule: 13 lessons in the month, Mon 4 + Wed 4 + Fri 5).
The sums are counted by hand: ``(amount, basis, lessons of the student, lessons of the month)``: from 11.01 - 9 of 13 = 554 000; from 13.01 - 8 of 13 = 492 000; from 15.01 - 7 of 13 = 431 000; from 18.01 - 6 of 13 = 369 000.
"""
from datetime import date, datetime

import pytest

from src.auth import membership_periods as mp
from src.models.auth import StudentGroup, StudentGroupPeriod
from tests.money1b_helpers import add, clock_at, fresh_student
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import led, no_exams, part, stand, written_down  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_b_pg import mark_present, package_world, try_leave
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date
JAN = D(2027, 1, 1)


def J(day: int) -> date:
    return D(2027, 1, day)


def jan_group(w, fixed_today, *, first_student=True):
    """Mon / Wed / Fri 15:00 from 11.01 (written 11.01 09:00); the first student is written down 11.01 09:30 (the group has a roster from the first lesson)."""
    g = stand(w, fixed_today, price=800_000, slots=[], start="2027-01-01", day=J(5))
    with clock_at("09:00"):
        ids = {wd: written_down(w, fixed_today, g, J(11), "2027-01-11", wd) for wd in (1, 3, 5)}
    base = None
    if first_student:
        fixed_today(J(11))
        base = fresh_student(w, "Первый")
        with clock_at("09:30"):
            add(w, base, group=g, mode="add", pay_from="2027-01-11")
    return g, ids, base


def roster_of(w, fixed_today, g, ids, day: date):
    """The roster the journal shows for the lesson of ``day`` (a lesson that was never started is «Оформить»-ed the next day first): the ids of the students of the frozen roster."""
    weekday = day.isoweekday()
    lesson = ids[weekday]
    fixed_today(day + (D(2027, 1, 2) - D(2027, 1, 1)))
    from src.models.auth import GroupAttendance

    w.db.expire_all()
    if w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=day.isoformat(), lesson_id=lesson).first() is None:
        with clock_at("18:00"):
            r = owner(w).post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": day.isoformat(), "lessonId": lesson})
        assert r.status_code == 200, r.text
    r = owner(w).get(f"{API}/org/groups/{g.id}/attendance", params={"month": "2027-01"})
    assert r.status_code == 200, r.text
    return set(r.json()["rosterStudentIds"][f"{day.isoformat()}_{lesson}"])


# ------------------------------------------------------------------------------------------------ the function and its SQL twin


def test_present_from_is_the_earlier_of_the_moment_of_adding_and_midnight_of_pay_from():
    wrote = datetime(2027, 1, 14, 5, 0)              # 14.01 10:00 Tashkent
    assert mp.present_from(wrote, D(2027, 1, 11)) == datetime(2027, 1, 10, 19, 0)          # 11.01 00:00 Tashkent = 10.01 19:00 UTC
    assert mp.present_from(wrote, D(2027, 1, 14)) == datetime(2027, 1, 13, 19, 0)          # the day of adding: 00:00 of that day, before the moment he was written
    assert mp.present_from(wrote, D(2027, 1, 18)) == wrote                                # a later «Оплата с» is not an earlier start
    assert mp.present_from(wrote, None) == wrote                                         # no date: as it was
    assert mp.present_from(None, D(2027, 1, 11)) == datetime(2027, 1, 10, 19, 0)         # an empty moment is skipped
    assert mp.present_from(None, None) is None
    from datetime import timezone

    assert mp.present_from(datetime(2027, 1, 14, 10, 0, tzinfo=timezone.utc), None) == datetime(2027, 1, 14, 10, 0)       # aware -> naive UTC like everywhere


def test_the_sql_twin_gives_the_same_moment_for_every_kind_of_stay(world):
    db = world.db
    cases = [(datetime(2027, 1, 14, 5, 0), D(2027, 1, 11)), (datetime(2027, 1, 14, 5, 0), D(2027, 1, 18)), (datetime(2027, 1, 14, 5, 0), None), (datetime(2027, 1, 14, 5, 0), D(2027, 1, 14)),
             (datetime(2027, 1, 14, 19, 30), D(2027, 1, 15))]          # 15.01 00:00 Tashkent is 14.01 19:00 UTC: BEFORE 19:30 (the stay of 15.01 00:30 local starts at midnight)
    for i, (joined, billing_from) in enumerate(cases):
        student = fresh_student(world, f"Двойник{i}")
        m = StudentGroup(student_id=student.id, group_id=world.group.id, is_active=True, joined_at=joined)
        db.add(m)
        db.flush()
        (period,) = db.query(StudentGroupPeriod).filter_by(membership_id=m.id).all()
        period.joined_at, period.billing_from = joined, billing_from
        db.flush()
        in_sql = db.query(mp.present_from_sql()).filter(StudentGroupPeriod.id == period.id).scalar()
        assert in_sql == mp.present_from(joined, billing_from), (joined, billing_from, in_sql)
    db.rollback()


def test_the_payload_of_a_period_carries_present_from_and_keeps_joined_at():
    class P:
        joined_at, left_at, billing_from = datetime(2027, 1, 14, 5, 0), None, D(2027, 1, 11)

    assert mp.periods_payload([P()]) == [{"joined_at": "2027-01-14T05:00:00", "present_from": "2027-01-10T19:00:00", "left_at": None}]


# ------------------------------------------------------------------------------------------------ the roster of a lesson through the journal


def test_a_student_written_down_after_the_lesson_on_the_suggested_day_is_not_in_it_and_pays_431(world, fixed_today):
    """Mon 11 .. : written down Wed 13.01 20:00 (the lesson of 15:00 is over), the day by default is the next lesson Fri 15.01: Fri 15, 22, 29 + Mon 18, 25 + Wed 20, 27 = 7 of 13 = 431 000 and he is NOT in the roster of 13.01."""
    g, ids, base = jan_group(world, fixed_today)
    fixed_today(J(13))
    n = fresh_student(world, "Поздний")
    with clock_at("20:00"):
        add(world, n, group=g, mode="add")
    assert membership(world, n, g).periods[-1].billing_from == J(15)
    assert part(led(world, n, g, J(20)), JAN) == (431_000, "lessons", 7, 13)
    assert roster_of(world, fixed_today, g, ids, J(13)) == {str(base.id)}


def test_the_same_student_with_the_day_chosen_by_hand_13_01_is_in_the_roster_and_pays_492(world, fixed_today):
    g, ids, base = jan_group(world, fixed_today)
    fixed_today(J(13))
    n = fresh_student(world, "Поздний")
    with clock_at("20:00"):
        add(world, n, group=g, mode="add", pay_from="2027-01-13")
    assert part(led(world, n, g, J(20)), JAN) == (492_000, "lessons", 8, 13)
    assert roster_of(world, fixed_today, g, ids, J(13)) == {str(base.id), str(n.id)}


def test_written_down_14_01_from_11_01_he_is_in_the_rosters_of_11_and_13_01_and_the_sum_is_554(world, fixed_today):
    """The most frequent case: he came 11.01, the others were marked, he was written down 14.01 «с 11.01» (Mon 11, 18, 25 + Wed 13, 20, 27 + Fri 15, 22, 29 = 9 of 13 = 554 000)."""
    g, ids, base = jan_group(world, fixed_today)
    fixed_today(J(14))
    n = fresh_student(world, "Пришёл 11")
    with clock_at("10:00"):
        add(world, n, group=g, mode="add", pay_from="2027-01-11")
    assert part(led(world, n, g, J(20)), JAN) == (554_000, "lessons", 9, 13)
    assert roster_of(world, fixed_today, g, ids, J(11)) == {str(base.id), str(n.id)}
    assert roster_of(world, fixed_today, g, ids, J(13)) == {str(base.id), str(n.id)}


def test_a_trial_stay_written_down_14_01_with_pay_from_18_01_is_not_in_the_earlier_lessons(world, fixed_today):
    """A LATER «Оплата с» is not an earlier start: written 14.01 «с 18.01» (6 of 13 = 369 000), the lessons of 11 and 13.01 are not his."""
    g, ids, base = jan_group(world, fixed_today)
    fixed_today(J(14))
    n = fresh_student(world, "Пробный")
    with clock_at("10:00"):
        add(world, n, group=g, mode="add", pay_from="2027-01-18")
    assert part(led(world, n, g, J(20)), JAN) == (369_000, "lessons", 6, 13)
    assert roster_of(world, fixed_today, g, ids, J(13)) == {str(base.id)}


def test_a_transfer_does_not_write_a_day_before_its_own_so_the_lesson_of_the_morning_of_the_new_group_is_not_his(world, fixed_today):
    """Transferred Fri 15.01 12:00 into a group that meets Mon / Fri 10:00: the Friday lesson of 10:00 began before the transfer - he is not in its roster (the new stay is charged from Mon 18.01)."""
    a, _ids_a, _ = jan_group(world, fixed_today, first_student=False)
    b = stand(world, fixed_today, name="Б", price=800_000, slots=[], start="2027-01-01", day=J(5))
    ids_b = {}
    with clock_at("09:00"):
        for wd in (1, 5):
            fixed_today(J(11))
            r = owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(b.id), "dayOfWeek": wd, "startTime": "10:00", "endTime": "11:00", "validFrom": "2027-01-11", "format": "offline"})
            assert r.status_code == 201, r.text
            ids_b[wd] = r.json()["id"]
    first = fresh_student(world, "Старый в Б")
    fixed_today(J(11))
    with clock_at("09:30"):
        add(world, first, group=b, mode="add", pay_from="2027-01-11")
    mover = fresh_student(world, "Переводной")
    fixed_today(J(11))
    with clock_at("09:40"):
        add(world, mover, group=a, mode="add", pay_from="2027-01-11")
    fixed_today(J(15))
    add(world, mover, group=b, mode="transfer", at="12:00", from_group_id=str(a.id))
    assert roster_of(world, fixed_today, b, ids_b, J(15)) == {str(first.id)}


# ------------------------------------------------------------------------------------------------ the readers: the list «Без отметки», the leaving


def test_the_lessons_the_student_pays_for_are_in_the_list_without_marks_for_a_group_that_had_nobody_before(world, fixed_today):
    """The only student of the group is written down 14.01 «с 11.01»: the lessons 11 and 13.01 are his (554 000 pays for them), so they wait for a mark; before the rule the group 'had nobody' on those days and the list did not know them."""
    g, ids, _ = jan_group(world, fixed_today, first_student=False)
    fixed_today(J(14))
    n = fresh_student(world, "Единственный")
    with clock_at("10:00"):
        add(world, n, group=g, mode="add", pay_from="2027-01-11")
    with clock_at("18:00"):
        r = owner(world).get(f"{API}/org/attendance/open-actions")
    assert r.status_code == 200, r.text
    missed = sorted(a["lessonDate"] for a in r.json() if a["actionType"] == "missed" and a["groupId"] == str(g.id))
    assert missed == ["2027-01-11", "2027-01-13"]


def test_a_leaving_asks_for_the_mark_of_a_lesson_the_student_pays_for_though_he_was_written_down_after_it(world, fixed_today):
    """A package of 8 (Tue / Thu 15:00, November): three lessons are marked; a student is written down Thu 12.11 18:00 «с 10.11» (the lesson of Thu 12.11 15:00 began and is not marked).
    He is in its roster (he pays for it), so taking him out on 12.11 19:00 is refused LESSON_NOT_MARKED for Thu 12.11."""
    g, s = package_world(world, fixed_today)
    fixed_today(D(2026, 11, 12))
    n = fresh_student(world, "Пакетный")
    with clock_at("18:00"):
        add(world, n, group=g, mode="add", pay_from="2026-11-10")
    detail = try_leave(world, g, n, D(2026, 11, 12), "19:00", expect=409).json()["detail"]
    assert detail["code"] == "LESSON_NOT_MARKED" and detail["lesson"]["lessonDate"] == "2026-11-12" and detail["more"] == 0
