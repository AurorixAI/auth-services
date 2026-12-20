"""ALGO-95 «Начало занятий группы» by the way of a person (PostgreSQL), ALGO95_SPEC_R2 and the contract 3a-3v.  January 2027 (1.01 is a Friday), Mon / Wed / Fri 15:00, price 800 000, the common month from the 1st: 13 lessons
(Mon 4 11 18 25, Wed 6 13 20 27, Fri 1 8 15 22 29).  The schedule is written on 14.01 «from 15.01» (the first lesson is Friday 15.01); a student with «Оплата с 01.01» pays 7/13 = 431 000 until the owner says the group
worked from 11.01 (9/13 = 554 000).  The sums are counted by hand."""
from datetime import date

import pytest

from tests.money1b_helpers import add, clock_at, fresh_student
from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import led, no_exams, paid, part, stand  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date
JAN = D(2027, 1, 1)
SLOTS = {}


def late_group(w, fixed_today, name="5А", start_day=D(2027, 1, 15), written=D(2027, 1, 14), weekdays=(1, 3, 5), hours=(15, 16, 17), before=None, accounting="2027-01-01"):
    """Mon / Wed / Fri written on ``written`` «from ``start_day``»; ``before(g)``: what happens to the group before the schedule is written."""
    g = stand(w, fixed_today, name=name, price=800_000, slots=[], start=accounting, day=D(2027, 1, 5))
    if before is not None:
        before(g)
    fixed_today(written)
    with clock_at("09:00"):
        for hour, weekday in zip(hours, weekdays):
            r = owner(w).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": weekday, "startTime": f"{hour:02d}:00", "endTime": f"{hour + 1:02d}:00", "validFrom": start_day.isoformat(), "format": "offline"})
            assert r.status_code == 201, r.text
            SLOTS[weekday] = r.json()["id"]
    return g


def student_from(w, fixed_today, g, name, pay_from="2027-01-01", today=D(2027, 1, 14)):
    fixed_today(today)
    s = fresh_student(w, name)
    with clock_at("10:00"):
        add(w, s, group=g, mode="add", pay_from=pay_from)
    return s


def url(g):
    return f"{API}/org/groups/{g.id}/lessons-start"


def put(w, g, date_, expected, dry=False, client=None, **extra):
    with clock_at("11:00"):
        return (client or owner(w)).put(url(g) + ("?dry_run=true" if dry else ""), json={"date": date_, "expected": expected, **extra})


def january(w, s, g):
    return part(led(w, s, g, D(2027, 1, 31)), JAN)


def test_the_start_is_the_first_lesson_of_the_original_days_and_the_question_stands(world, fixed_today):
    g = late_group(world, fixed_today)
    people = [student_from(world, fixed_today, g, f"Ученик {i}") for i in range(3)]
    fixed_today(D(2027, 1, 14))
    with clock_at("11:00"):
        r = owner(world).get(url(g))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["date"] == "2027-01-15" and body["lineText"] == "Уроки считаются с 15.01.2027" and body["confirmed"] is False and body["canEdit"] is True and body["setText"] is None
    q = body["question"]
    assert q["cardText"] == "По расписанию группа начинает 15.01, а 3 ученика платят раньше. Занималась ли она до 15.01?" and q["askText"] == "Группа занималась до 15.01?" and q["suggested"] == "2027-01-01"
    assert [january(world, s, g) for s in people] == [(431_000, "lessons", 7, 13)] * 3


def lines(w, g, action):
    from src.models.auth import GroupAudit

    w.db.expire_all()
    return w.db.query(GroupAudit).filter(GroupAudit.group_id == g.id, GroupAudit.action == action).all()


def money_lines(w):
    from src.models.auth import OrgMoneyAudit

    w.db.expire_all()
    return w.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == w.org.id, OrgMoneyAudit.action == "lessons_start_changed").all()


def test_the_probe_names_the_money_and_writes_nothing_then_the_write_does_the_same_thing(world, fixed_today):
    """11.01 (Mon) is a lesson: the 11 students and Aliev... here three students «with 01.01»: 431 000 -> 554 000 (9 of 13); the dates 11.01 and 13.01 appear in the journal; the probe leaves no line."""
    g = late_group(world, fixed_today)
    people = [student_from(world, fixed_today, g, f"Ученик {i}") for i in range(3)]
    fixed_today(D(2027, 1, 14))
    r = put(world, g, "2027-01-11", "2027-01-15", dry=True)
    assert r.status_code == 200, r.text
    probe = r.json()
    assert probe["dryRun"] is True and probe["date"] == "2027-01-11" and probe["limitText"] is None and probe["issued"] is None
    assert probe["money"] == [{"title": "Сумма за январь:", "rows": [{"label": "у 3 учеников", "was": 431_000, "will": 554_000}], "notes": []}]
    assert probe["datesText"] == "В журнале появятся прошедшие уроки: пн 11.01, ср 13.01. Отметить их можно после сохранения. Кого добавили позже этих уроков, в них не входят." and probe["savedText"] == "Уроки считаются с 11.01"
    assert [january(world, s, g) for s in people] == [(431_000, "lessons", 7, 13)] * 3 and lines(world, g, "lessons_start_set") == [] and money_lines(world) == []
    r = put(world, g, "2027-01-11", "2027-01-15")
    assert r.status_code == 200, r.text
    done = r.json()
    assert {k: v for k, v in done.items() if k != "dryRun"} == {k: v for k, v in probe.items() if k != "dryRun"} and done["dryRun"] is False          # the probe IS the write
    assert [january(world, s, g) for s in people] == [(554_000, "lessons", 9, 13)] * 3
    (line,) = lines(world, g, "lessons_start_set")
    assert line.snapshot["from"] == "2027-01-15" and line.snapshot["to"] == "2027-01-11" and len(money_lines(world)) == 1
    fixed_today(D(2027, 1, 14))
    with clock_at("11:00"):
        card = owner(world).get(url(g)).json()
    assert card["date"] == "2027-01-11" and card["confirmed"] is False and card["question"] is not None and card["setText"].startswith("указал ")          # a move alone confirms nothing: they pay from 01.01 and Mon 04.01 lies between


def hold(w, g, day, weekday, people):
    """A past lesson is opened and held through the routes of the journal (what the owner does by hand)."""
    from tests.ops_helpers import seen_version

    day_s = day.isoformat()
    lesson_id = SLOTS[weekday]
    with clock_at("20:00"):
        r = owner(w).post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": day_s, "lessonId": lesson_id})
        assert r.status_code in (200, 201), r.text
        r = owner(w).post(f"{API}/org/groups/{g.id}/attendance", json={"lessonDate": day_s, "lessonId": lesson_id, "status": "completed", "records": {str(s.id): "present" for s in people},
                                                                    **seen_version(w, g, day_s, lesson_id)})
        assert r.status_code == 200, r.text


def moved_back_world(w, fixed_today, n=3):
    g = late_group(w, fixed_today)
    people = [student_from(w, fixed_today, g, f"Ученик {i}") for i in range(n)]
    fixed_today(D(2027, 1, 14))
    assert put(w, g, "2027-01-11", "2027-01-15").status_code == 200
    return g, people


def schedule_of(w, g):
    w.db.expire_all()
    from src.models.auth import Group

    return [dict(x) for x in w.db.get(Group, g.id).schedule]


def test_forward_again_gives_the_sums_and_the_schedule_back(world, fixed_today):
    """The way back is the same operation: 11.01 -> 15.01 (nothing is held yet): 554 000 -> 431 000, the days are what they were; two lines of the journal."""
    g = late_group(world, fixed_today)
    people = [student_from(world, fixed_today, g, f"Ученик {i}") for i in range(2)]
    fixed_today(D(2027, 1, 14))
    before = schedule_of(world, g)
    assert put(world, g, "2027-01-11", "2027-01-15").status_code == 200
    probe = put(world, g, "2027-01-15", "2027-01-11", dry=True).json()
    assert probe["money"] == [{"title": "Сумма за январь:", "rows": [{"label": "у 2 учеников", "was": 554_000, "will": 431_000}], "notes": []}]
    assert probe["datesText"] == "Из журнала уйдут неотмеченные уроки: 2 (" + (lambda t: f"{t.last_name} {t.first_name[0]}.")(world.teacher) + ")."
    assert put(world, g, "2027-01-15", "2027-01-11").status_code == 200
    assert [january(world, s, g) for s in people] == [(431_000, "lessons", 7, 13)] * 2 and schedule_of(world, g) == before          # sums and days: back-and-forth is the identity
    assert len(lines(world, g, "lessons_start_set")) == 2 and len(money_lines(world)) == 2


def test_the_answer_no_is_written_once_moves_nothing_and_names_the_month_of_those_who_pay_earlier(world, fixed_today):
    g = late_group(world, fixed_today)
    people = [student_from(world, fixed_today, g, f"Ученик {i}") for i in range(3)]
    fixed_today(D(2027, 1, 14))
    before = schedule_of(world, g)
    probe = put(world, g, "2027-01-15", "2027-01-15", dry=True, answer="no").json()
    assert probe["savedText"] == "Записано: до 15.01 группа не занималась" and probe["date"] == "2027-01-15" and probe["issued"] is None
    assert probe["money"] == [{"title": "Сумма за январь:", "rows": [], "notes": ["У 3 учеников январь — 431\u00a0000, 7 уроков из 13"]}]
    assert lines(world, g, "lessons_start_confirmed") == []
    for _ in range(2):
        r = put(world, g, "2027-01-15", "2027-01-15", answer="no")
        assert r.status_code == 200 and r.json()["savedText"] == "Записано: до 15.01 группа не занималась", r.text
    assert len(lines(world, g, "lessons_start_confirmed")) == 1 and lines(world, g, "lessons_start_set") == [] and schedule_of(world, g) == before          # a repeat writes no second line
    with clock_at("11:00"):
        card = owner(world).get(url(g)).json()
    assert card["confirmed"] is True and card["question"] is None and card["date"] == "2027-01-15"
    assert [january(world, s, g) for s in people] == [(431_000, "lessons", 7, 13)] * 3
    assert put(world, g, "2027-01-11", "2027-01-15", answer="no").status_code == 422          # the answer «no» is the same date, or nothing


def test_yes_must_name_an_earlier_day_the_old_start_is_a_refusal_with_its_own_code(world, fixed_today):
    g = late_group(world, fixed_today)
    student_from(world, fixed_today, g, "Ученик")
    fixed_today(D(2027, 1, 14))
    for typed in ("2027-01-14", "2027-01-15", "2027-01-20"):
        r = put(world, g, typed, "2027-01-15", answer="yes")
        assert r.status_code == 409 and r.json()["detail"] == {"code": "LESSONS_START_NOT_EARLIER", "message": "Уроки уже считаются с 15.01. Укажите день раньше или ответьте «Нет»", "link": None}, r.text
    r = put(world, g, "2027-01-14", "2027-01-15", dry=True)          # «Изменить» without a question: the same day is no change, and the shift of the date is said
    assert r.status_code == 200 and r.json()["limitText"] == "14.01 урока нет, ближайший — 15.01" and r.json()["date"] == "2027-01-15" and r.json()["money"] == []
    assert lines(world, g, "lessons_start_set") == []


def test_a_start_that_somebody_else_moved_is_a_refusal_in_the_probe_and_in_the_write(world, fixed_today):
    g, _ = moved_back_world(world, fixed_today)
    for dry in (True, False):
        r = put(world, g, "2027-01-04", "2027-01-15", dry=dry)          # the screen still saw 15.01
        assert r.status_code == 409 and r.json()["detail"]["code"] == "LESSONS_START_CHANGED" and "11.01.2027" in r.json()["detail"]["message"], r.text


def test_the_date_before_the_accounting_is_the_start_of_the_accounting_and_a_day_without_a_lesson_is_the_next_lesson(world, fixed_today):
    g = late_group(world, fixed_today)
    student_from(world, fixed_today, g, "Ученик")
    fixed_today(D(2027, 1, 14))
    r = put(world, g, "2026-12-20", "2027-01-15", dry=True).json()
    assert r["date"] == "2027-01-01" and r["limitText"] == "Раньше 01.01 не нужно: с этого дня центр ведёт учёт оплат"
    r = put(world, g, "2027-01-12", "2027-01-15", dry=True).json()          # Tuesday: the nearest lesson after it is Wednesday 13.01
    assert r["date"] == "2027-01-13" and r["limitText"] == "12.01 урока нет, ближайший — 13.01"


def test_the_roles(world, fixed_today):
    """The owner and an administrator with the money right write; an administrator without it and a teacher get 403 and no number; the card says what each of them may."""
    from tests.pg_world import make_client

    g = late_group(world, fixed_today)
    student_from(world, fixed_today, g, "Ученик")
    fixed_today(D(2027, 1, 14))
    for who in (world.admin, world.teacher):
        for dry in (True, False):
            r = put(world, g, "2027-01-11", "2027-01-15", dry=dry, client=make_client(world, user=who))
            assert r.status_code == 403 and "431" not in r.text and "554" not in r.text and "money" not in r.text, r.text
    assert schedule_of(world, g)[0]["validFrom"] == "2027-01-15"
    with clock_at("11:00"):
        admin = make_client(world, user=world.admin).get(url(g)).json()
        teacher = make_client(world, user=world.teacher).get(url(g)).json()
    assert admin["canEdit"] is False and admin["question"]["askText"] is None and admin["question"]["suggested"] is None and admin["question"]["cardText"].endswith("укажет владелец") and admin["lineText"] == "Уроки считаются с 15.01.2027"
    assert teacher["canEdit"] is False and teacher["question"] == {"cardText": "Начало занятий группы пока не подтверждено", "askText": None, "suggested": None}
    assert "платят" not in str(teacher["question"])
    from tests.ops_helpers import grant_money_right

    grant_money_right(world)
    r = put(world, g, "2027-01-11", "2027-01-15", client=make_client(world, user=world.admin, org_role="admin"))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "BACKDATE_OWNER_ONLY", r.text          # with the right, but the student pays from 01.01: older than seven days is the owner's (the writing of an administrator: test_algo95_r4_pg)
    assert put(world, g, "2027-01-11", "2027-01-15").status_code == 200


def future_world(w, fixed_today, n=2, start=D(2027, 1, 11), written=D(2027, 1, 5)):
    """Written on 05.01 «from 11.01»: the first lessons are still ahead (a day off and a held lesson can be told apart)."""
    g = late_group(w, fixed_today, start_day=start, written=written)
    people = [student_from(w, fixed_today, g, f"Ученик {i}", today=written) for i in range(n)]
    return g, people


def day_off(w, fixed_today, day, on=D(2027, 1, 5), name="Праздник"):
    fixed_today(on)
    with clock_at("09:30"):
        r = owner(w).post(f"{API}/org/days-off", json={"dateFrom": day.isoformat(), "dateTo": day.isoformat(), "reason": name})
    assert r.status_code == 201, r.text


def cancelled_rows(w, g):
    from src.models.auth import GroupAttendance

    w.db.expire_all()
    return sorted((r.lesson_date, r.cancellation_kind) for r in w.db.query(GroupAttendance).filter(GroupAttendance.group_id == g.id, GroupAttendance.status == "cancelled").all())


def test_forward_over_a_lesson_that_a_day_off_cancelled_takes_the_holiday_row_off_with_a_trace(world, fixed_today):
    """The rows of a holiday do not hold the start: 11.01 is a day off (a holiday row of the lesson), the start goes 11.01 -> 13.01 - the row is deleted, the line of the journal names it."""
    g, people = future_world(world, fixed_today)
    day_off(world, fixed_today, D(2027, 1, 11))
    assert cancelled_rows(world, g) == [("2027-01-11", "holiday")]
    fixed_today(D(2027, 1, 5))
    r = put(world, g, "2027-01-13", "2027-01-11")
    assert r.status_code == 200 and r.json()["date"] == "2027-01-13", r.text
    assert cancelled_rows(world, g) == []
    (line,) = lines(world, g, "lessons_start_set")
    assert line.snapshot["removedHolidays"] == [{"lessonId": SLOTS[1], "date": "2027-01-11", "reason": line.snapshot["removedHolidays"][0]["reason"]}]


def test_a_lesson_that_appears_on_a_day_off_is_taken_off_like_the_day_offs_own_even_in_the_past(world, fixed_today):
    """08.01 (Fri) is a day off given on 05.01 when the group had no lesson on it; on 14.01 the start moves back 15.01 -> 06.01: the appeared Friday 08.01 is a holiday row at once (past date, no «Отметьте»)."""
    g = late_group(world, fixed_today)
    student_from(world, fixed_today, g, "Ученик")
    day_off(world, fixed_today, D(2027, 1, 8), on=D(2027, 1, 7))
    fixed_today(D(2027, 1, 14))
    probe = put(world, g, "2027-01-06", "2027-01-15", dry=True).json()
    assert "На выходной приходится: пт 08.01" in probe["datesText"] and cancelled_rows(world, g) == []
    r = put(world, g, "2027-01-06", "2027-01-15")
    assert r.status_code == 200, r.text
    assert cancelled_rows(world, g) == [("2027-01-08", "holiday")]


@pytest.mark.parametrize("what", ["held", "started", "centre", "unconfirmed"])
def test_forward_over_a_lesson_with_a_record_is_refused(world, fixed_today, what):
    """11.01 is held / started / cancelled by the centre: the start cannot go over it (409 with the lesson named, nothing written); an unmarked 13.01 would not stop it."""
    g, people = future_world(world, fixed_today)
    fixed_today(D(2027, 1, 14))
    if what == "held":
        hold(world, g, D(2027, 1, 11), 1, people)
    else:
        from tests.ops_helpers import seen_version

        with clock_at("20:00"):
            assert owner(world).post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": "2027-01-11", "lessonId": SLOTS[1]}).status_code in (200, 201)
            if what != "started":
                from tests.pg_world import make_client

                body = {"lessonDate": "2027-01-11", "lessonId": SLOTS[1], "status": "cancelled", "cancellationReason": "Преподаватель заболел", **({"cancellationKind": "centre"} if what == "centre" else {}),
                        **seen_version(world, g, "2027-01-11", SLOTS[1])}
                r = (owner(world) if what == "centre" else make_client(world, user=world.admin)).post(f"{API}/org/groups/{g.id}/attendance", json=body)
                assert r.status_code == 200, r.text
    before = schedule_of(world, g)
    for dry in (True, False):
        r = put(world, g, "2027-01-15", "2027-01-11", dry=dry)
        d = r.json()["detail"]
        assert r.status_code == 409 and d["code"] == "LESSONS_START_HAS_RECORDS" and d["link"] is None and d["message"].startswith("Начало нельзя сдвинуть на 15.01: пн 11.01 — " + {
            "held": "урок проведён", "started": "урок начат", "centre": "урок отменён по вине центра", "unconfirmed": "отмена урока ждёт подтверждения"}[what]), r.text
    assert schedule_of(world, g) == before and lines(world, g, "lessons_start_set") == []


def test_a_day_written_later_that_would_become_an_original_one_stops_the_move_and_the_last_date_is_named(world, fixed_today):
    """Mon / Wed from 11.01 (written 05.01), Friday written on 08.01 from 15.01 (a day added later).  Start -> 18.01 would make Friday the earliest day (an original one): 409, the last date is Wed 13.01 - which is accepted."""
    from tests.test_ledger_freeze_a_pg import written_down

    g = late_group(world, fixed_today, start_day=D(2027, 1, 11), written=D(2027, 1, 5), weekdays=(1, 3))
    student_from(world, fixed_today, g, "Ученик", today=D(2027, 1, 5))
    written_down(world, fixed_today, g, D(2027, 1, 8), "2027-01-15", weekday=5)
    fixed_today(D(2027, 1, 8))
    before = schedule_of(world, g)
    r = put(world, g, "2027-01-18", "2027-01-11")
    d = r.json()["detail"]
    assert r.status_code == 409 and d["code"] == "LESSONS_START_LATER_DAY" and d["message"] == "Дальше 13.01 нельзя: пятницу добавили в расписание позже", r.text
    assert schedule_of(world, g) == before
    r = put(world, g, "2027-01-13", "2027-01-11")
    assert r.status_code == 200, r.text
    assert [x["validFrom"] for x in schedule_of(world, g)] == ["2027-01-13", "2027-01-13", "2027-01-15"]          # the day written later is not touched


def test_no_schedule_an_archive_and_a_year_ahead_are_range_refusals(world, fixed_today):
    g = late_group(world, fixed_today)
    fixed_today(D(2027, 1, 14))
    r = put(world, g, "2028-02-01", "2027-01-15")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "LESSONS_START_RANGE"
    empty = stand(world, fixed_today, name="Пустая", price=800_000, slots=[], start="2027-01-01", day=D(2027, 1, 5))
    with clock_at("11:00"):
        assert owner(world).get(url(empty)).json() == {"date": None, "lineText": None, "setText": None, "confirmed": None, "canEdit": False, "question": None}
    r = put(world, empty, "2027-01-11", "2027-01-15")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "LESSONS_START_RANGE"
    fixed_today(D(2027, 1, 14))
    with clock_at("11:00"):
        assert owner(world).post(f"{API}/org/groups/{g.id}/archive", json={}).status_code == 200
        card = owner(world).get(url(g)).json()
    assert card["canEdit"] is False and card["question"] is None
    r = put(world, g, "2027-01-11", "2027-01-15")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "LESSONS_START_RANGE" and "архив" in r.json()["detail"]["message"]


def test_an_appearing_lesson_over_a_one_off_lesson_of_the_group_is_an_overlap_and_over_another_group_of_the_teacher_it_is_teacher_busy(world, fixed_today):
    """Written on 05.01 «from 15.01»; an extra lesson Mon 11.01 15:00 of the group stands.  Start -> 11.01 would put the Monday slot (15:00) over it: LESSONS_START_OVERLAP; over a lesson of another group of the
    same teacher (Mon 15:00 from 11.01): the usual TEACHER_BUSY.  Nothing is written in both."""
    g = late_group(world, fixed_today, start_day=D(2027, 1, 15), written=D(2027, 1, 5))
    student_from(world, fixed_today, g, "Ученик", today=D(2027, 1, 5))
    fixed_today(D(2027, 1, 5))
    with clock_at("10:00"):
        r = owner(world).post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": "2027-01-11", "startTime": "15:30", "endTime": "16:30", "purpose": "extra", "money": "none"})
        assert r.status_code == 201, r.text
    before = schedule_of(world, g)
    r = put(world, g, "2027-01-11", "2027-01-15")
    d = r.json()["detail"]
    assert r.status_code == 409 and d["code"] == "LESSONS_START_OVERLAP" and "пн 11.01" in d["message"] and schedule_of(world, g) == before, r.text
    other = stand(world, fixed_today, name="Соседи", price=800_000, slots=[], start="2027-01-01", day=D(2027, 1, 5))
    with clock_at("10:00"):
        assert owner(world).post(f"{API}/org/schedule/occurrences", json={"groupId": str(other.id), "lessonDate": "2027-01-13", "startTime": "16:00", "endTime": "17:00", "purpose": "extra", "money": "none"}).status_code == 201
    r = put(world, g, "2027-01-13", "2027-01-15")          # Wed 13.01 16:00 appears over the lesson of the neighbour group of the same teacher
    assert r.status_code == 409 and r.json()["detail"]["code"] == "TEACHER_BUSY" and schedule_of(world, g) == before, r.text


def test_the_exams_of_the_lessons_that_go_are_a_record_and_a_silent_exam_service_is_503_with_nothing_written(world, fixed_today, monkeypatch):
    from src.auth.service import AuthService

    g, people = future_world(world, fixed_today)
    fixed_today(D(2027, 1, 5))
    before = schedule_of(world, g)
    asked = []

    def impact(self, **kw):
        asked.append(kw)
        exams = [{"exam_id": "e1", "title": "Контрольная", "lesson_date": "2027-01-13", "status": "lobby"}] if kw["lesson_id"] == SLOTS[3] else []
        return {"can_end": True, "affected_exam_count": len(exams), "releasable_exam_count": len(exams), "blocked_exam_count": 0, "exams": exams}

    monkeypatch.setattr(AuthService, "_fetch_exam_recurring_end_impact", impact)
    r = put(world, g, "2027-01-15", "2027-01-11")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "LESSONS_START_HAS_RECORDS" and "ср 13.01 — назначен экзамен" in r.json()["detail"]["message"], r.text
    assert {k["lesson_id"] for k in asked} == {SLOTS[1], SLOTS[3], SLOTS[5]} and all(k["effective_from"] == "2027-01-11" for k in asked)
    assert put(world, g, "2027-01-04", "2027-01-11").status_code == 200          # backward: exam-service is not asked
    n = len(asked)
    assert len(asked) == n

    def down(self, **kw):
        raise RuntimeError("down")

    monkeypatch.setattr(AuthService, "_fetch_exam_recurring_end_impact", down)
    before = schedule_of(world, g)
    for dry in (True, False):
        r = put(world, g, "2027-01-15", "2027-01-04", dry=dry)
        assert r.status_code == 503 and r.json()["detail"]["code"] == "EXAM_SERVICE_UNAVAILABLE", r.text
    assert schedule_of(world, g) == before


def test_a_saved_sheet_of_a_closed_month_that_the_move_would_change_is_a_refusal_with_the_way_to_it(world, fixed_today):
    """The held lessons of 27.01 and 29.01 stop being covered by the payment of 431 000 (the two lessons that appear, 11.01 and 13.01, take its first part): the saved sheet of January would move.  January is closed (the sheet saved on 02.02):
    409 LESSONS_START_SHEET with the link to the sheet, nothing written; the probe refuses the same."""
    from types import SimpleNamespace

    from tests.ops_helpers import closed_sheet
    from tests.test_payroll_pg import calc, lesson

    g = late_group(world, fixed_today)
    s = student_from(world, fixed_today, g, "Ученик")
    paid(world, fixed_today, s, g, 431_000, D(2027, 1, 14))          # 431 000 pay the 7 lessons 15 .. 29.01; after the move the first two paid lessons are 11.01 and 13.01 and the last two (27, 29.01) are not covered any more: the sheet moves
    lesson(world, D(2027, 1, 27), {s: "present"}, group=g, lesson_id=SLOTS[3])
    lesson(world, D(2027, 1, 29), {s: "present"}, group=g, lesson_id=SLOTS[5])
    fixed_today(D(2027, 2, 5))
    calc(world, SimpleNamespace(label="2027-01"), teacher_ids=[str(world.teacher.id)])
    closed_sheet(world, world.teacher, JAN)
    before = schedule_of(world, g)
    for dry in (True, False):
        r = put(world, g, "2027-01-11", "2027-01-15", dry=dry)
        d = r.json()["detail"]
        assert r.status_code == 409 and d["code"] == "LESSONS_START_SHEET" and "январь" in d["message"] and d["link"] == {"text": "Открыть ведомость", "href": "/owner/payroll?month=2027-01"}, r.text
    assert schedule_of(world, g) == before and lines(world, g, "lessons_start_set") == [] and january(world, s, g) == (431_000, "lessons", 7, 13)


def decisions(w, g):
    from src.models.auth import LessonSeriesDecision

    w.db.expire_all()
    return {r.lesson_id: (r.students, r.payroll) for r in w.db.query(LessonSeriesDecision).filter(LessonSeriesDecision.group_id == g.id).all()}


def test_the_days_that_wait_for_a_decision_become_free_and_included_and_the_decision_of_the_owner_is_not_touched(world, fixed_today):
    g = late_group(world, fixed_today)
    student_from(world, fixed_today, g, "Ученик")
    fixed_today(D(2027, 1, 14))
    assert decisions(world, g) == {SLOTS[1]: ("wait", "wait"), SLOTS[3]: ("wait", "wait"), SLOTS[5]: ("wait", "wait")}
    with clock_at("11:00"):
        r = owner(world).post(f"{API}/org/groups/{g.id}/series/{SLOTS[1]}/decision", json={"students": "paid", "payroll": "none"})
        assert r.status_code == 200, r.text
    assert put(world, g, "2027-01-11", "2027-01-15").status_code == 200
    assert decisions(world, g) == {SLOTS[1]: ("paid", "none"), SLOTS[3]: ("free", "include"), SLOTS[5]: ("free", "include")}
    (line,) = lines(world, g, "lessons_start_set")          # what the move decided for the owner is in his line of the journal (the days of the owner's own decision are not there)
    assert sorted(line.snapshot["decided"], key=lambda x: (x["lessonId"], sorted(x))) == sorted(
        [{"lessonId": SLOTS[w], "students": {"was": "wait", "now": "free"}} for w in (3, 5)] + [{"lessonId": SLOTS[w], "payroll": {"was": "wait", "now": "include"}} for w in (3, 5)], key=lambda x: (x["lessonId"], sorted(x)))


def user_of(w):
    return {"org_id": str(w.org.id), "user_id": str(w.owner.id), "org_role": "owner"}


def body(date_, expected, **extra):
    from src.auth.lessons_start_router import LessonsStartPut

    return LessonsStartPut(date=date_, expected=expected, **extra)


def test_two_moves_at_one_moment_one_wins_the_other_is_told_the_start_changed(world, fixed_today):
    """Two owners at once, both saw 15.01: one moves it to 11.01 and the other to 13.01 - exactly one is written (the group is locked, the second reads the start under the lock): the other is 409 LESSONS_START_CHANGED."""
    from src.auth.lessons_start_router import apply_start
    from tests.ops_helpers import code_of, run_parallel

    g = late_group(world, fixed_today)
    student_from(world, fixed_today, g, "Ученик")
    fixed_today(D(2027, 1, 14))
    user = user_of(world)
    with clock_at("11:00"):
        results = run_parallel(world, lambda svc: apply_start(svc.db, user, str(g.id), body(D(2027, 1, 11), D(2027, 1, 15)), dry_run=False),
                               lambda svc: apply_start(svc.db, user, str(g.id), body(D(2027, 1, 13), D(2027, 1, 15)), dry_run=False))
    ok = [r for r, e in results if e is None]
    bad = [e for r, e in results if e is not None]
    assert len(ok) == 1 and len(bad) == 1 and code_of(bad[0]) == "LESSONS_START_CHANGED", results
    assert len(lines(world, g, "lessons_start_set")) == 1 and schedule_of(world, g)[0]["validFrom"] == ok[0]["date"]


def test_a_move_and_a_payment_at_one_moment_both_are_written_and_the_book_is_the_one_of_the_two_orders(world, fixed_today):
    """The move and a payment of the student at once (the payment on its own session, through the service of the route): no lost write, no deadlock; the account says 554 000 charged and the payment of 100 000 is in it."""
    from src.auth.lessons_start_router import apply_start
    from src.auth.payments_schemas import PaymentCreate
    from src.auth.payments_service import PaymentService
    from tests.ops_helpers import run_parallel

    g = late_group(world, fixed_today)
    s = student_from(world, fixed_today, g, "Ученик")
    fixed_today(D(2027, 1, 14))
    user = user_of(world)
    m = membership(world, s, g).id
    with clock_at("11:00"):
        results = run_parallel(world, lambda svc: apply_start(svc.db, user, str(g.id), body(D(2027, 1, 11), D(2027, 1, 15)), dry_run=False),
                               lambda svc: PaymentService(svc.db).create_payment(str(world.org.id), m, str(world.owner.id), PaymentCreate(amount=100_000, paid_on=D(2027, 1, 14), method="cash"), actor_role="owner"))
    assert [e for _, e in results] == [None, None], results
    ledger = led(world, s, g, D(2027, 1, 31))
    assert part(ledger, JAN) == (554_000, "lessons", 9, 13) and ledger.paid == 100_000, (part(ledger, JAN), ledger.paid)


def test_a_move_forward_and_the_start_of_the_lesson_it_takes_away_at_one_moment_never_leave_a_started_lesson_outside_the_schedule(world, fixed_today):
    """11.01 -> 15.01 and the opening of the journal of Monday 11.01 at once: either the lesson is opened first (the move is 409 HAS_RECORDS, the start stays 11.01) or the move comes first (the opening finds no lesson,
    nothing is written for it, the start is 15.01).  Never a row of the journal for a lesson the schedule does not have."""
    from src.auth.lessons_start_router import apply_start
    from src.auth.schemas import StartAttendanceRequest
    from src.models.auth import GroupAttendance
    from tests.ops_helpers import code_of, run_parallel

    g, people = future_world(world, fixed_today)
    fixed_today(D(2027, 1, 14))
    user = user_of(world)
    with clock_at("20:00"):
        results = run_parallel(world, lambda svc: apply_start(svc.db, user, str(g.id), body(D(2027, 1, 15), D(2027, 1, 11)), dry_run=False),
                               lambda svc: svc.reconcile_missed_group_attendance(str(world.org.id), str(g.id), StartAttendanceRequest(lessonDate=D(2027, 1, 11), lessonId=SLOTS[1]), reconciled_by=str(world.owner.id), is_org_admin=True, money_right=True))
    world.db.expire_all()
    rows = world.db.query(GroupAttendance).filter(GroupAttendance.group_id == g.id, GroupAttendance.lesson_date == "2027-01-11").count()
    start = schedule_of(world, g)[0]["validFrom"]
    (move, move_err), (mark, mark_err) = results
    assert (move_err is None and start == "2027-01-15" and rows == 0 and mark_err is not None) or (code_of(move_err) == "LESSONS_START_HAS_RECORDS" and start == "2027-01-11" and rows == 1 and mark_err is None), results


def summary(w, client=None):
    with clock_at("11:00"):
        r = (client or owner(w)).get(f"{API}/org/payments/summary")
    assert r.status_code == 200, r.text
    return r.json()


def test_the_page_of_the_payments_says_how_many_groups_have_not_told_when_they_began_and_the_answer_clears_it(world, fixed_today):
    """No field at zero; one group with a student who pays earlier: «Не указано начало занятий: 1 группа. Суммы могут измениться» with the group; after the answer «Нет» (or the move) the field is gone.  Three groups: the first
    three by name, the count of all; an archived group is never named."""
    fixed_today(D(2027, 1, 14))
    assert "lessonsStartOpen" not in summary(world)
    a = late_group(world, fixed_today, name="Б-группа")
    student_from(world, fixed_today, a, "Ученик А")
    fixed_today(D(2027, 1, 14))
    assert summary(world)["lessonsStartOpen"] == {"count": 1, "text": "Не указано начало занятий: 1 группа. Суммы могут измениться", "groups": [{"id": str(a.id), "name": "Б-группа"}]}
    assert put(world, a, "2027-01-15", "2027-01-15", answer="no").status_code == 200
    assert "lessonsStartOpen" not in summary(world)
    groups = [late_group(world, fixed_today, name=n, hours=(8 + 3 * i, 9 + 3 * i, 10 + 3 * i)) for i, n in enumerate(("Г-группа", "В-группа", "А-группа", "Д-группа"))]
    kids = [student_from(world, fixed_today, g, "Ученик " + g.name) for g in groups]
    fixed_today(D(2027, 1, 14))
    s = summary(world)["lessonsStartOpen"]
    assert s["count"] == 4 and s["text"] == "Не указано начало занятий: 4 группы. Суммы могут измениться" and [x["name"] for x in s["groups"]] == ["А-группа", "В-группа", "Г-группа"]
    with clock_at("11:00"):
        assert owner(world).request("DELETE", f"{API}/org/groups/{groups[2].id}/students/{kids[2].id}").status_code in (200, 204)
        r = owner(world).post(f"{API}/org/groups/{groups[2].id}/archive", json={})
        assert r.status_code == 200, r.text          # А-группа goes to the archive
    s = summary(world)["lessonsStartOpen"]
    assert s["count"] == 3 and [x["name"] for x in s["groups"]] == ["В-группа", "Г-группа", "Д-группа"]
    assert put(world, groups[1], "2027-01-11", "2027-01-15").status_code == 200          # the move alone is no answer: the student pays from 01.01 and a lesson (04.01) lies before the new start
    assert summary(world)["lessonsStartOpen"]["count"] == 3
    assert put(world, groups[1], "2027-01-08", "2027-01-11", answer="yes").status_code == 200          # «Да, с 08.01» is
    assert summary(world)["lessonsStartOpen"]["count"] == 2


def test_the_question_is_by_dates_not_by_sums_a_student_without_a_lesson_before_the_start_does_not_ask(world, fixed_today):
    """The start is Fri 15.01.  Pays from Thu 14.01 (no lesson of Mon / Wed / Fri between), from 15.01 and from Mon 18.01: no question.  One who pays from Mon 11.01 (a Monday lesson lies between): the question, suggested 11.01.
    A student who left before the schedule was written does not ask (his stay is over before the first line of it)."""
    g = late_group(world, fixed_today)
    for i, day in enumerate(("2027-01-14", "2027-01-15", "2027-01-18")):
        student_from(world, fixed_today, g, f"Ранний {i}", pay_from=day)
    fixed_today(D(2027, 1, 14))
    with clock_at("11:00"):
        assert owner(world).get(url(g)).json()["question"] is None
    asker = student_from(world, fixed_today, g, "Спрашивающий", pay_from="2027-01-11")
    fixed_today(D(2027, 1, 14))
    with clock_at("11:00"):
        q = owner(world).get(url(g)).json()["question"]
    assert q["cardText"] == "По расписанию группа начинает 15.01, а 1 ученик платит раньше. Занималась ли она до 15.01?" and q["suggested"] == "2027-01-11"


def test_a_student_who_left_before_the_schedule_was_written_does_not_ask_and_one_who_left_after_it_does(world, fixed_today):
    from tests.test_ledger_freeze_a_pg import leave

    gone = {}

    def early(g):
        gone["s"] = student_from(world, fixed_today, g, "Ушёл рано", today=D(2027, 1, 6))
        leave(world, fixed_today, g, gone["s"], D(2027, 1, 9))

    g = late_group(world, fixed_today, before=early)
    fixed_today(D(2027, 1, 14))
    with clock_at("11:00"):
        assert owner(world).get(url(g)).json()["question"] is None
    late = student_from(world, fixed_today, g, "Ушёл после", today=D(2027, 1, 14))
    leave(world, fixed_today, g, late, D(2027, 1, 18), hhmm="18:00")
    fixed_today(D(2027, 1, 19))
    with clock_at("19:00"):
        assert owner(world).get(url(g)).json()["question"]["cardText"].startswith("По расписанию группа начинает 15.01, а 1 ученик платит раньше")


def card(w, g, at="11:00"):
    with clock_at(at):
        return owner(w).get(url(g)).json()


def test_r6_the_group_opens_in_a_month_with_no_period_yet_the_question_is_asked_then(world, fixed_today):
    """The group starts Mon 15.02, today is 20.01, the student pays from 01.01: the book has no period of his yet (January has no lesson) and the sums are zero - the question stands exactly now (``own_first`` is there with no period)."""
    g = late_group(world, fixed_today, start_day=D(2027, 2, 15), written=D(2027, 1, 18))
    student_from(world, fixed_today, g, "Ученик", today=D(2027, 1, 20))
    fixed_today(D(2027, 1, 20))
    q = card(world, g)["question"]
    assert q["cardText"] == "По расписанию группа начинает 15.02, а 1 ученик платит раньше. Занималась ли она до 15.02?" and q["suggested"] == "2027-01-01"
    assert summary(world)["lessonsStartOpen"]["count"] == 1


def test_r6_a_student_of_the_autumn_gives_the_autumn_not_the_first_of_the_month_of_the_opening(world, fixed_today):
    """The accounting starts 01.10.2026, the group opens Mon 15.02.2027, the student pays from 01.10 (Thu): the suggestion is the first lesson of the template from HIS day (Fri 02.10), not 01.02 (his February cell is cut by the month)."""
    g = late_group(world, fixed_today, start_day=D(2027, 2, 15), written=D(2027, 2, 14), accounting="2026-10-01")
    student_from(world, fixed_today, g, "Осенний", pay_from="2026-10-01", today=D(2027, 2, 14))
    fixed_today(D(2027, 2, 14))
    assert card(world, g)["question"]["suggested"] == "2026-10-02"


def test_r6_a_pause_from_the_first_lesson_does_not_take_the_student_out_of_the_question(world, fixed_today):
    g = late_group(world, fixed_today)
    s = student_from(world, fixed_today, g, "На паузе")
    fixed_today(D(2027, 1, 14))
    with clock_at("11:00"):
        r = owner(world).post(f"{API}/org/memberships/{membership(world, s, g).id}/pauses", json={"first_day": "2027-01-15", "last_day": "2027-01-31"})
    assert r.status_code in (200, 201), r.text
    assert card(world, g)["question"]["cardText"].startswith("По расписанию группа начинает 15.01, а 1 ученик платит раньше")


def test_the_students_who_pay_later_are_told_their_sum_does_not_change_in_words(world, fixed_today):
    """Start 15.01 -> 18.01 (forward, nothing held): the student from 01.01 pays 431 000 -> 369 000 (6 of 13: 18, 20, 22, 25, 27, 29); two students pay from 25.01 (3 of 13 = 185 000 both before and after): the sum does not change
    and the block says it with the day they pay from."""
    g = late_group(world, fixed_today)
    early = student_from(world, fixed_today, g, "Ранний")
    for i in range(2):
        student_from(world, fixed_today, g, f"Поздний {i}", pay_from="2027-01-25")
    fixed_today(D(2027, 1, 14))
    r = put(world, g, "2027-01-18", "2027-01-15", dry=True)
    assert r.status_code == 200, r.text
    assert r.json()["money"] == [{"title": "Сумма за январь:", "rows": [{"label": "Ученик Ранний", "was": 431_000, "will": 369_000}], "notes": ["У 2 учеников сумма не изменится: они платят с 25.01"]}]


def test_the_answer_no_names_every_month_the_early_payer_has_even_where_the_book_has_no_period_yet(world, fixed_today):
    """The student pays from 01.12, the group starts 15.01: «декабрь — 0» and «январь — 431 000, 7 уроков из 13» (own first day 01.12 is not cut by the month).  The group that starts Mon 15.02 and today 20.01 (no period
    in the book yet): «январь — 0» and «февраль — 400 000, 6 уроков из 12»."""
    g = late_group(world, fixed_today, accounting="2026-12-01")
    student_from(world, fixed_today, g, "Ученик", pay_from="2026-12-01")
    fixed_today(D(2027, 1, 14))
    r = put(world, g, "2027-01-15", "2027-01-15", dry=True, answer="no")
    assert r.json()["money"] == [{"title": "Сумма за декабрь:", "rows": [], "notes": ["У 1 ученика декабрь — 0"]},
                                 {"title": "Сумма за январь:", "rows": [], "notes": ["У 1 ученика январь — 431\u00a0000, 7 уроков из 13"]}]
    h = late_group(world, fixed_today, name="Февральская", start_day=D(2027, 2, 15), written=D(2027, 1, 18), hours=(8, 9, 10))
    student_from(world, fixed_today, h, "Зимний", today=D(2027, 1, 20))
    fixed_today(D(2027, 1, 20))
    r = put(world, h, "2027-02-15", "2027-02-15", dry=True, answer="no")
    assert [(b["title"], b["notes"]) for b in r.json()["money"]] == [("Сумма за январь:", ["У 1 ученика январь — 0"]), ("Сумма за февраль:", ["У 1 ученика февраль — 400\u00a0000, 6 уроков из 12"])]


def test_the_lesson_that_appears_on_a_day_off_is_written_with_the_move_whatever_exam_service_does_and_there_is_nothing_to_finish_by_a_second_save(world, fixed_today, monkeypatch):
    """The Friday 08.01 is a day off; the start goes back 15.01 -> 06.01 while exam-service is down and the usual step of a day off is broken: the row of the holiday is in the SAME transaction (no exam or substitute can stand on a lesson
    that did not exist a moment ago), the answer is the plain one - no «сохраните ещё раз» - and the same save again writes nothing more (the old road took the lesson off after the commit and left half of the work on a failure)."""
    from src.auth.days_off import DaysOffService
    from src.auth.service import AuthService

    g = late_group(world, fixed_today)
    student_from(world, fixed_today, g, "Ученик")
    day_off(world, fixed_today, D(2027, 1, 8), on=D(2027, 1, 7))
    fixed_today(D(2027, 1, 14))
    calls = []

    def broken(self, *a, **kw):
        calls.append(1)
        raise RuntimeError("exam-service is down")

    monkeypatch.setattr(DaysOffService, "apply_to_lesson", broken)
    monkeypatch.setattr(AuthService, "_sync_exam_lesson_cancellation", broken)
    r = put(world, g, "2027-01-06", "2027-01-15")
    assert r.status_code == 200 and r.json()["savedText"] == "Уроки считаются с 06.01", r.text
    assert schedule_of(world, g)[0]["validFrom"] == "2027-01-06" and cancelled_rows(world, g) == [("2027-01-08", "holiday")] and calls == []
    assert "dayOffsApplied" not in lines(world, g, "lessons_start_set")[0].snapshot
    assert put(world, g, "2027-01-06", "2027-01-06").status_code == 200
    assert cancelled_rows(world, g) == [("2027-01-08", "holiday")] and len(lines(world, g, "lessons_start_set")) == 1 and calls == []
