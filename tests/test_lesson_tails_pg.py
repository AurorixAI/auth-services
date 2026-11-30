"""LESSON-TAILS (PostgreSQL): the tails of the words and of the minute after the walks of the lesson package.  S1 the chain «Вид отмены изменён» is ONE line of the teacher; S2 the title of the dry run of a
day off and the sentence of its result; S3 «Отменить выходной» tells «снова ждут решения» from «остались отменёнными»; S4 a lesson is over FROM the minute it ends; S5 no second dot; S6 the field
``kindChange`` of the history; S7 the dashboard of the teacher says that a cancellation waits.

World: ``lesson_rules_helpers.world`` (group «Г» of the teacher A: Mon / Wed 10:00-11:30, nine students, today Thu 26.11.2026 12:00, Mon 23.11 is three days ago).  The clock is FROZEN: a test moves it
by a minute between two changes of one lesson (two records of the same instant would have no order)."""
from __future__ import annotations

from datetime import datetime

from src.models.auth import GroupAttendance
from tests.lesson_rules_helpers import MON, PAST_MON, WED, give_group_price, marks_of, reconcile, set_kind, teacher_cancels, world, clock, pg_session, needs_pg, client, API  # noqa: F401
from tests.ops_helpers import new_group, new_slot, new_student
from tests.payf_helpers import D

pytestmark = needs_pg
SUB = f"{API}/org/substitutions"
DAYS = f"{API}/org/days-off"


def mine(w, who="A"):
    r = client(w, who).get(f"{SUB}/mine", params={"status": "all"})
    assert r.status_code == 200, r.text
    return r.json()["items"]


def kind_rows(items, day=PAST_MON, lesson=MON, group=None):
    return [i for i in items if i["decision"] and i["decision"]["closedReason"] == "KIND_CHANGED" and i["lesson"]["date"] == day and i["lesson"]["lessonId"] == lesson
            and (group is None or i["group"]["id"] == str(group.id))]


def history(w):
    r = client(w, "owner").get(SUB, params={"status": "decided"})
    assert r.status_code == 200, r.text
    return r.json()["items"]


def at(clock, hhmm):
    clock.set(f"2026-11-26 {hhmm}")


def second_group(db, w):
    """«Г2» of the teacher A: Mon 14:00-15:30, one student - the second lesson of Monday."""
    g2 = new_group(db, w.org, w.ids, "GL2", "Г2", w.A, [new_slot("lesson-mon2", 1, "14:00", "15:30", "2026-01-01")])
    give_group_price(db, g2, 450_000, valid_from=D(2026, 1, 1))
    new_student(db, w.org, w.ids, "m1", "Второй", "Тест", g2, joined=datetime(2026, 10, 20, 6, 0))
    db.commit()
    return g2


# ============================================================================================ S1 + S5 + S6
def test_s1_a_day_off_given_and_voided_leaves_no_line_of_the_kind_to_the_teacher_the_owner_keeps_both(pg_session, clock):
    """Hand: A reports Mon 23.11 (waits).  The owner gives the day off 23.11: record 1 «ждёт подтверждения → праздник»; voids it: record 2 «праздник → ждёт подтверждения».  The chain started at
    «ждёт подтверждения» and ended there: the teacher reads 0 lines of the kind; the owner's history keeps 2 (each with its ``kindChange``)."""
    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g)
    at(clock, "12:05")
    r = client(w, "owner").post(DAYS, json={"dateFrom": PAST_MON, "dateTo": PAST_MON, "reason": "Хайит"})
    assert r.status_code == 201, r.text
    import json

    lines = kind_rows(mine(w))                         # (was in the day-off test of the journal of the package #157) the teacher reads ONE line while the chain differs from its start, without the kind and the words of the money
    assert len(lines) == 1 and lines[0]["comment"] is None
    shown = json.dumps([client(w, "A").get(f"{SUB}/{i['id']}").json() for i in lines], ensure_ascii=False)
    assert "по вине центра" not in shown and "перерасч" not in shown and "kindChange" not in shown.replace('"kindChange": null', "")          # the teacher's line says only that the kind changed (his own chip is a holiday now)
    at(clock, "12:10")
    assert client(w, "owner").post(f"{DAYS}/{r.json()['dayOff']['id']}/void").status_code == 200
    assert kind_rows(mine(w)) == []
    owner = kind_rows(history(w))
    assert sorted(i["kindChange"] for i in owner) == sorted(["ждёт подтверждения → праздник", "праздник → ждёт подтверждения"])


def test_s1_b_one_change_by_hand_is_one_line_with_the_field_kindchange_for_the_owner_only(pg_session, clock):
    """Hand: A reports, the owner confirms «по вине центра», then changes it to «праздник»: one record «по вине центра → праздник»; chain start «центр», end «праздник» - differ: the teacher reads 1 line
    (and no ``kindChange``: the field is the manager's eyes only, S6), the owner reads 1 with ``kindChange`` = «по вине центра → праздник»."""
    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g)
    at(clock, "12:05")
    set_kind(w, g, "centre")
    at(clock, "12:10")
    set_kind(w, g, "holiday", expected="centre", reason="Это был праздник")
    teacher = kind_rows(mine(w))
    assert len(teacher) == 1 and teacher[0]["kindChange"] is None
    assert (teacher[0]["lesson"]["startTime"], teacher[0]["lesson"]["endTime"]) == ("10:00", "11:30")          # the time of the lesson is in every row (already so: only the test)
    owner = kind_rows(history(w))
    assert [i["kindChange"] for i in owner] == ["по вине центра → праздник"]


def test_s1_c_a_chain_centre_holiday_centre_holiday_shows_the_last_record_and_a_chain_that_returned_shows_nothing(pg_session, clock):
    """Hand: A reports, the owner confirms «центр».  12:10 центр→праздник (1 record: shown, 1 line); 12:20 праздник→центр (chain: from центр, to центр - came back: 0 lines); 12:30 центр→праздник
    (chain: from центр, to праздник: 1 line, and it is the LAST record: its decision time is 12:30 Tashkent = 07:30 UTC).  The owner reads all three."""
    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g)
    at(clock, "12:05")
    set_kind(w, g, "centre")
    at(clock, "12:10")
    set_kind(w, g, "holiday", expected="centre", reason="Праздник 1")
    assert len(kind_rows(mine(w))) == 1
    at(clock, "12:20")
    set_kind(w, g, "centre", expected="holiday", reason="Ошибка")
    assert kind_rows(mine(w)) == []
    at(clock, "12:30")
    set_kind(w, g, "holiday", expected="centre", reason="Праздник 2")
    shown = kind_rows(mine(w))
    assert len(shown) == 1 and shown[0]["decision"]["at"].startswith("2026-11-26T07:30")
    assert len(kind_rows(history(w))) == 3


def test_s1_d_two_lessons_of_one_day_are_not_glued_and_a_return_and_a_kind_change_of_one_lesson_both_fold(pg_session, clock):
    """Hand: Mon 23.11 has two lessons: «Г» 10:00 and «Г2» 14:00 (another group of A).  Each is cancelled, confirmed «центр», then changed центр→праздник, праздник→центр, центр→праздник (3 records per lesson, 6 in all): 2 lines (one per lesson: from центр to праздник), not 6 and not 1.
    Then «Г» is given back (the owner restores it): its rows are the cancellation (outcome «урок возвращён») and the kind line - the record of the return folds (LESSONS 139) AND the chain stays
    one line: 2 rows of «Г» in all, 1 of «Г2» in the kind lines."""
    w, g, people, members = world(pg_session, clock)
    g2 = second_group(pg_session, w)
    for k, (grp, lesson) in enumerate(((g, MON), (g2, "lesson-mon2"))):
        at(clock, f"12:0{k}")
        teacher_cancels(w, grp, lesson=lesson)
        at(clock, f"12:1{k}")
        set_kind(w, grp, "centre", lesson=lesson)
        at(clock, f"12:2{k}")
        set_kind(w, grp, "holiday", lesson=lesson, expected="centre", reason="Праздник")
        at(clock, f"12:3{k}")
        set_kind(w, grp, "centre", lesson=lesson, expected="holiday", reason="Ошибка")
        at(clock, f"12:4{k}")
        set_kind(w, grp, "holiday", lesson=lesson, expected="centre", reason="Всё же праздник")
    items = mine(w)
    assert len(kind_rows(items, group=g)) == 1 and len(kind_rows(items, group=g2, lesson="lesson-mon2")) == 1
    at(clock, "12:50")
    r = client(w, "owner").post(f"{API}/org/groups/{g.id}/lessons/restore", json={"lessonDate": PAST_MON, "lessonId": MON, "reason": "Урок был", "expectedKind": "holiday"})
    assert r.status_code == 200, r.text
    rows = [(i["status"], i["outcome"]) for i in mine(w) if i["group"]["id"] == str(g.id) and i["lesson"]["date"] == PAST_MON]
    assert sorted(rows) == [("cancelled", "lesson_restored"), ("closed", "kind_changed")]


def test_s5_the_line_of_a_changed_kind_has_no_second_dot_after_the_name_of_the_author(pg_session, clock):
    """Hand: the author is the owner «Фамилия И.» (it ends with a dot): «… Изменил: Фамилия И.» - ONE dot at the end, whoever the author is; a reason that ends with a dot («Ошибка.») gets no second one."""
    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g)
    at(clock, "12:05")
    set_kind(w, g, "centre")
    at(clock, "12:10")
    set_kind(w, g, "holiday", expected="centre", reason="Ошибка.")
    owner = f"{w.owner.last_name} {w.owner.first_name[0]}."
    lines = [i["decision"]["closedReasonText"] for i in kind_rows(history(w))]
    assert lines == [f"Вид отмены изменён: Г, 23.11 10:00–11:30: по вине центра → праздник. Причина: Ошибка. Изменил: {owner}"]
    assert ".." not in lines[0]


# ============================================================================================ S2 + S3
def day_off(w, g, reason="Хайит", day=PAST_MON, dry=False):
    r = client(w, "owner").post(DAYS + ("/preview" if dry else ""), json={"dateFrom": day, "dateTo": day, "reason": reason})
    return r


def test_s2_the_title_of_the_dry_run_has_three_states_and_the_result_has_its_sentence(pg_session, clock):
    """Hand (today Thu 26.11 12:00; Mon 23.11 / Wed 25.11 are past, Mon 30.11 ahead): (1) on 23.11 «Г» WAITS (A reported) and «Г2» was cancelled «по вине центра» by the owner: nothing is cancelled, one waiting
    cancellation is converted, one confirmed is left (``keptCentre`` 1): «Новых отмен не будет»; (1b) on 16.11 only a confirmed «по вине центра» (``keptCentre`` 1, nothing converted): «Новых отмен не будет»
    (DAYOFF-1: the confirmed one is not a new cancellation; DAYOFF-1 FIX1 СФ4: a cancellation IS there, so not «Уроков для отмены нет»); (2) a day with only a held lesson (Wed 25.11 completed) -> «Уроков для отмены нет»; (3) the lessons ahead (Mon 30.11, «Г» and «Г2») -> «Будут отменены 2 урока в 2 группах» (the second group is new in this test).
    The applied day off 30.11 says its sentence: «Выходной назначен: отменено уроков 2.»"""
    w, g, people, members = world(pg_session, clock)
    g2 = second_group(pg_session, w)
    teacher_cancels(w, g)
    teacher_cancels(w, g2, lesson="lesson-mon2", who="owner", cancellationKind="centre")
    p = client(w, "owner").post(f"{DAYS}/preview", json={"dateFrom": PAST_MON, "dateTo": PAST_MON, "reason": "Хайит"})
    assert p.status_code == 200, p.text
    plan = p.json()
    assert (len(plan["cancellable"]), len(plan["convertible"]), len(plan["keptCentre"]), plan["title"]) == (0, 1, 1, "Новых отмен не будет: 1 ждущая отмена станет праздником") and "text" not in plan          # DAYOFF-2А С8а: the head names the waiting cancellation that becomes a holiday
    teacher_cancels(w, g2, day="2026-11-16", lesson="lesson-mon2", who="owner", cancellationKind="centre")
    only_kept = client(w, "owner").post(f"{DAYS}/preview", json={"dateFrom": "2026-11-16", "dateTo": "2026-11-16", "reason": "Хайит"}).json()
    assert (len(only_kept["cancellable"]), len(only_kept["convertible"]), len(only_kept["keptCentre"]), only_kept["title"]) == (0, 0, 1, "Новых отмен не будет")
    reconcile(w, g, "2026-11-25")
    from tests.lesson_rules_helpers import save
    save(w, g, people, "2026-11-25", marks=marks_of(people, first_present=2))
    held = client(w, "owner").post(f"{DAYS}/preview", json={"dateFrom": "2026-11-25", "dateTo": "2026-11-25", "reason": "Хайит"}).json()
    assert (len(held["cancellable"]), len(held["convertible"]), held["title"]) == (0, 0, "Уроков для отмены нет")
    ahead = client(w, "owner").post(f"{DAYS}/preview", json={"dateFrom": "2026-11-30", "dateTo": "2026-11-30", "reason": "Хайит"}).json()
    assert ahead["title"] == "Будут отменены 2 урока в 2 группах" and "text" not in ahead and [l["groupName"] for l in ahead["cancellable"]] == ["Г", "Г2"]
    done = client(w, "owner").post(DAYS, json={"dateFrom": "2026-11-30", "dateTo": "2026-11-30", "reason": "Хайит"})
    assert done.status_code == 201 and done.json()["summary"] == "Выходной назначен: отменено уроков 2."


def test_s3_the_void_of_a_day_off_tells_waiting_again_from_still_cancelled(pg_session, clock):
    """Hand: the day off 23.11 (past Monday) over TWO lessons of that day: «Г» 10:00 waits (teacher A reported) -> becomes a holiday under the day off; «Г2» 14:00 was cancelled by the owner «по вине центра» by hand
    -> NOT touched (DAYOFF-1: it is not in the void at all; its kind, version and the absence of a day off stay).  Void: «Г» goes back to «ждёт решения» (code ``waiting_again``): 0 restored, 1 waits again.
    Result: «Выходной отменён. Снова ждут решения: 1 урок.» - the zero parts are left out; the dry run: «Снова будут ждать решения: 1 урок»; the lesson that stays cancelled for another reason (``not_restorable``)
    is in the test of the day off of a day that has passed (``test_dayoff1_pg``).  Was: останутся отменёнными: 1 урок»."""
    w, g, people, members = world(pg_session, clock)
    g2 = second_group(pg_session, w)
    teacher_cancels(w, g)
    teacher_cancels(w, g2, lesson="lesson-mon2", who="owner", cancellationKind="centre")
    made = day_off(w, g)
    assert made.status_code == 201, made.text
    did = made.json()["dayOff"]["id"]
    dry = client(w, "owner").post(f"{DAYS}/{did}/void", params={"dry_run": "true"}).json()
    assert sorted(k["code"] for k in dry["kept"]) == ["waiting_again"] and dry["restored"] == []
    assert dry["summary"] == "Снова будут ждать решения: 1 урок"
    done = client(w, "owner").post(f"{DAYS}/{did}/void")
    assert done.status_code == 200, done.text
    assert done.json()["summary"] == "Выходной отменён. Снова ждут решения: 1 урок."
    w.db.expire_all()
    row = w.db.query(GroupAttendance).filter_by(group_id=g2.id, lesson_date=PAST_MON, lesson_id="lesson-mon2").one()
    assert (row.cancellation_kind, row.day_off_id, row.converted_from_kind, row.version) == ("centre", None, None, 1)


def test_s3_two_waiting_cancellations_say_waiting_again_not_returned_zero(pg_session, clock):
    """Hand: both lessons of Mon 23.11 were reported by A (2 waiting).  The day off converts both; the void puts both back to «ждёт решения»: 0 restored, 2 wait again, 0 stay cancelled:
    «Выходной отменён. Снова ждут решения: 2 урока.» - no «вернулось 0 уроков», no «остались отменёнными»."""
    w, g, people, members = world(pg_session, clock)
    g2 = second_group(pg_session, w)
    teacher_cancels(w, g)
    teacher_cancels(w, g2, lesson="lesson-mon2")
    did = day_off(w, g).json()["dayOff"]["id"]
    done = client(w, "owner").post(f"{DAYS}/{did}/void")
    assert done.status_code == 200, done.text
    assert [k["code"] for k in done.json()["kept"]] == ["waiting_again"] * 2
    assert done.json()["summary"] == "Выходной отменён. Снова ждут решения: 2 урока."


def test_s3_a_mixed_void_names_returned_waiting_and_still_cancelled(pg_session, clock):
    """Hand: the day off 23.11-30.11.  Mon 23.11: «Г» waits (A reported) -> converted; «Г2» was cancelled by the owner «по вине центра» by hand -> left alone (``keptCentre``).  Mon 30.11 (ahead): «Г» and «Г2» are
    cancelled by the day off itself.  Wed 25.11 has no row and is past: not touched.  Void: 2 lessons of 30.11 come back, 1 waits again (the confirmed one is not in the void):
    «Выходной отменён. В расписание вернулось: 2 урока; снова ждут решения: 1 урок.»"""
    w, g, people, members = world(pg_session, clock)
    g2 = second_group(pg_session, w)
    teacher_cancels(w, g)
    teacher_cancels(w, g2, lesson="lesson-mon2", who="owner", cancellationKind="centre")
    plan = client(w, "owner").post(f"{DAYS}/preview", json={"dateFrom": PAST_MON, "dateTo": "2026-11-30", "reason": "Хайит"}).json()
    assert [x["groupName"] for x in plan["keptCentre"]] == ["Г2"]          # the preview names the confirmed one (FIX1 СФ6: the result has no ``keptCentre``)
    made = client(w, "owner").post(DAYS, json={"dateFrom": PAST_MON, "dateTo": "2026-11-30", "reason": "Хайит"})
    assert made.status_code == 201, made.text
    did = made.json()["dayOff"]["id"]
    done = client(w, "owner").post(f"{DAYS}/{did}/void")
    assert done.status_code == 200, done.text
    assert [k["code"] for k in done.json()["kept"]] == ["waiting_again"] and len(done.json()["restored"]) == 2
    assert "keptCentre" not in made.json() and len(made.json()["converted"]) == 1          # FIX1 СФ6; «Г2» (confirmed) is named by the preview above
    assert done.json()["summary"] == "Выходной отменён. В расписание вернулось: 2 урока; снова ждут решения: 1 урок."


# ============================================================================================ S4 (the minute a lesson is over) + S7
def open_missed(w, who, group, day, lesson):
    r = client(w, who).get(f"{API}/org/attendance/open-actions")
    assert r.status_code == 200, r.text
    return [i for i in r.json() if i["actionType"] == "missed" and i["groupId"] == str(group.id) and i["lessonDate"] == day and i["lessonId"] == lesson]


def impact_counts(w, g):
    """(the lessons of «Г» that block its archive as missed, the missed lessons of A in the impact of his removal)."""
    blockers = client(w, "owner").get(f"{API}/org/groups/{g.id}/archive-impact").json()["blockers"]
    missed = [(x["lessonDate"], x["lessonId"]) for b in blockers if b["code"] == "MISSED_LESSONS" for x in b["lessons"]]
    removal = client(w, "owner").get(f"{API}/org/members/{w.ids('member_A')}/removal-impact").json()["missedLessons"]["count"]
    return missed, removal


def test_s4_a_lesson_is_over_from_the_minute_it_ends_for_the_reconcile_and_for_every_reader_of_the_missed_list(pg_session, clock):
    """Hand: «Г» Wed 25.11 10:00-11:30, never started.  11:29 (a minute before the end): the lesson is NOT over - not in the missed list of A, not in the blockers of the archive of «Г», not in the
    impact of the removal of A, and the explicit reconcile is refused with the text «Разобрать можно только урок, время которого уже закончилось».  11:30 (the minute it ends): over - it is in all of
    them (removal count +1: Mon 23.11, which is past, is counted at both moments) and the reconcile passes.  On the old code ``<=`` / ``>`` made 11:30 still «идёт»."""
    w, g, people, members = world(pg_session, clock)
    key = ("2026-11-25", WED)
    at_(clock, "2026-11-25 11:29")
    assert open_missed(w, "A", g, *key) == []
    missed, removal0 = impact_counts(w, g)
    assert key not in missed
    r = reconcile(w, g, "2026-11-25", WED, expect=400)
    assert r.json()["detail"] == "Разобрать можно только урок, время которого уже закончилось"
    at_(clock, "2026-11-25 11:30")
    assert len(open_missed(w, "A", g, *key)) == 1
    missed, removal1 = impact_counts(w, g)
    assert key in missed and removal1 == removal0 + 1
    reconcile(w, g, "2026-11-25", WED)
    assert open_missed(w, "A", g, *key) == []                      # reconciled: it is an open (started) lesson now, not a missed one


def test_s4_in_the_minute_a_lesson_ends_the_missed_lesson_of_a_substitute_is_the_substitutes_not_the_main_teachers(pg_session, clock):
    """Crossing S4 x substitute (LESSONS 156): B is the substitute of Wed 25.11 (set at 09:00).  11:29: nobody has the lesson as missed.  11:30: B has it, A does not (the substitution is by the START of
    the lesson and has long come into force; the minute of the end only turns the lesson into a missed one - for whoever leads it)."""
    w, g, people, members = world(pg_session, clock)
    at_(clock, "2026-11-25 09:00")
    r = client(w, "admin").put(f"{API}/org/groups/{g.id}/lesson-teacher", json={"lessonDate": "2026-11-25", "lessonId": WED, "teacherId": str(w.B.id), "reason": "Болезнь"})
    assert r.status_code == 200, r.text
    key = ("2026-11-25", WED)
    at_(clock, "2026-11-25 11:29")
    assert open_missed(w, "A", g, *key) == [] and open_missed(w, "B", g, *key) == []
    at_(clock, "2026-11-25 11:30")
    assert open_missed(w, "A", g, *key) == [] and len(open_missed(w, "B", g, *key)) == 1


def test_s7_the_dashboard_state_of_a_lesson_says_that_the_cancellation_waits(pg_session, clock):
    """Hand: Wed 25.11, 12:00 (the lesson ended 11:30): A reports it - it WAITS: the state of the lesson in the dashboard of A is ``cancelled`` / kind ``unconfirmed`` with the label
    «Отмена ждёт подтверждения».  The owner confirms «праздник»: kind ``holiday``, no label (a decided cancellation says «Отменён», as before).  A lesson without a row: kind null, no label."""
    w, g, people, members = world(pg_session, clock)
    at_(clock, "2026-11-25 12:00")
    teacher_cancels(w, g, day="2026-11-25", lesson=WED)

    def state(lesson):
        r = client(w, "A").get(f"{API}/org/teacher/dashboard/summary")
        assert r.status_code == 200, r.text
        return next(s for s in r.json()["attendanceStates"] if s["lessonId"] == lesson)

    s = state(WED)
    assert (s["status"], s["cancellationKind"], s["stateLabel"]) == ("cancelled", "unconfirmed", "Отмена ждёт подтверждения")
    set_kind(w, g, "holiday", day="2026-11-25", lesson=WED)
    s = state(WED)
    assert (s["status"], s["cancellationKind"], s["stateLabel"]) == ("cancelled", "holiday", None)


def at_(clock, moment):
    clock.set(moment)


# ============================================================================================ the real answers for the screens
def test_export_of_the_real_answers_for_the_screens_of_the_tails(pg_session, clock):
    """The REAL answers of the new fields for the screens (rule 178): with ``LESSON_RULES_ANSWERS_DIR`` set the test writes a file per answer; always it checks that the answers say what the screens show:
    the title of the dry run of a day off (three states) and the sentence of its apply, the void with «снова ждут решения» (the dry run and the result), the kind lines in the list of the teacher (folded)
    and of the owner (with ``kindChange``), the dashboard state of a lesson whose cancellation waits."""
    import json
    import os
    from pathlib import Path

    out = {}

    def dump(name, r, code=200):
        assert r.status_code == code, (name, r.status_code, r.text)
        out[name] = r.json()
        return r.json()

    # scene 1: the day off 23.11-30.11 over a waiting «Г», a hand «центр» «Г2» (left alone) and the lessons of 30.11 (cancelled by the day off): a mixed void
    w, g, people, members = world(pg_session, clock)
    g2 = second_group(pg_session, w)
    teacher_cancels(w, g)
    teacher_cancels(w, g2, lesson="lesson-mon2", who="owner", cancellationKind="centre")
    body = {"dateFrom": PAST_MON, "dateTo": "2026-11-30", "reason": "Хайит"}
    dump("day_off_preview_cancel_and_convert", client(w, "owner").post(f"{DAYS}/preview", json=body))
    made = dump("day_off_applied", client(w, "owner").post(DAYS, json=body), 201)
    did = made["dayOff"]["id"]
    dump("day_off_void_dry_run_mixed", client(w, "owner").post(f"{DAYS}/{did}/void", params={"dry_run": "true"}))
    done = dump("day_off_void_mixed", client(w, "owner").post(f"{DAYS}/{did}/void"))
    assert done["summary"] == "Выходной отменён. В расписание вернулось: 2 урока; снова ждут решения: 1 урок."
    # scene 2: a waiting cancellation only -> «Новых отмен не будет»; a day with a held lesson only -> «Уроков для отмены нет»
    w2, h, people2, _ = world(pg_session, clock)
    teacher_cancels(w2, h)
    only = dump("day_off_preview_convert_only", client(w2, "owner").post(f"{DAYS}/preview", json={"dateFrom": PAST_MON, "dateTo": PAST_MON, "reason": "Хайит"}))
    assert only["title"] == "Новых отмен не будет: 1 ждущая отмена станет праздником"          # DAYOFF-2А С8а
    from tests.lesson_rules_helpers import save
    reconcile(w2, h, "2026-11-25")
    save(w2, h, people2, "2026-11-25", marks=marks_of(people2, first_present=2))
    none = dump("day_off_preview_nothing", client(w2, "owner").post(f"{DAYS}/preview", json={"dateFrom": "2026-11-25", "dateTo": "2026-11-25", "reason": "Хайит"}))
    assert none["title"] == "Уроков для отмены нет"
    # scene 3: the chain of kind changes (центр -> праздник -> центр -> праздник): the teacher reads the last, the owner all three
    w3, k, _, _ = world(pg_session, clock)
    teacher_cancels(w3, k)
    for moment, kind, expected in (("12:05", "centre", "unconfirmed"), ("12:10", "holiday", "centre"), ("12:20", "centre", "holiday"), ("12:30", "holiday", "centre")):
        at(clock, moment)
        set_kind(w3, k, kind, expected=expected, **({} if kind == "centre" and expected == "unconfirmed" else {"reason": "Праздник"}))
    dump("mine_teacher_kind_chain_folded", client(w3, "A").get(f"{SUB}/mine", params={"status": "all"}))
    dump("history_owner_kind_chain", client(w3, "owner").get(SUB, params={"status": "decided"}))
    # scene 4: the dashboard of the teacher on Wed 25.11 12:00 with a waiting cancellation
    w4, d, _, _ = world(pg_session, clock)
    at_(clock, "2026-11-25 12:00")
    teacher_cancels(w4, d, day="2026-11-25", lesson=WED)
    dump("teacher_dashboard_waiting_cancellation", client(w4, "A").get(f"{API}/org/teacher/dashboard/summary"))
    # scene 5: the dry run of a day off over a lesson with a substitute (S8)
    w5, e, _, _ = world(pg_session, clock)
    assert client(w5, "admin").put(f"{API}/org/groups/{e.id}/lesson-teacher", json={"lessonDate": "2026-11-30", "lessonId": MON, "teacherId": str(w5.B.id), "reason": "Болезнь"}).status_code == 200
    sub = dump("day_off_preview_with_substitute", client(w5, "owner").post(f"{DAYS}/preview", json={"dateFrom": "2026-11-30", "dateTo": "2026-11-30", "reason": "Хайит"}))
    assert sub["substitutesNote"].startswith("Замены на отменяемых уроках снимутся")
    # scene 6: the outcome «Урок был» with a substitute who leads the lesson (S9)
    w6, f6, _, _ = world(pg_session, clock)
    at_(clock, "2026-11-20 12:00")
    assert client(w6, "admin").put(f"{API}/org/groups/{f6.id}/lesson-teacher", json={"lessonDate": PAST_MON, "lessonId": MON, "teacherId": str(w6.B.id), "reason": "Болезнь"}).status_code == 200
    at_(clock, "2026-11-26 12:00")
    teacher_cancels(w6, f6, who="B")
    dump("dry_run_confirm_substitute_leads", set_kind(w6, f6, "centre", dry_run=True))
    target = os.environ.get("LESSON_RULES_ANSWERS_DIR")
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        for name, content in out.items():
            Path(target, f"{name}.json").write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")


# ============================================================================================ S8 + S9
def short(user):
    return f"{user.last_name} {user.first_name[0]}."


def test_s8_the_dry_run_of_a_day_off_warns_about_the_substitutions_it_takes_off(pg_session, clock):
    """Hand (today Thu 26.11): Mon 30.11 «Г» 10:00-11:30 is ahead; the administrator puts B as its substitute.  The dry run of the day off 30.11 cancels 1 lesson and takes 1 substitution off:
    «Замены на отменяемых уроках снимутся и при отмене выходного не вернутся: 1 (30.11 · Г · 10:00–11:30 · <B>)».  The day off 07.12 (a lesson without a substitute): no line (null)."""
    w, g, people, members = world(pg_session, clock)
    r = client(w, "admin").put(f"{API}/org/groups/{g.id}/lesson-teacher", json={"lessonDate": "2026-11-30", "lessonId": MON, "teacherId": str(w.B.id), "reason": "Болезнь"})
    assert r.status_code == 200, r.text
    plan = client(w, "owner").post(f"{DAYS}/preview", json={"dateFrom": "2026-11-30", "dateTo": "2026-11-30", "reason": "Хайит"}).json()
    assert plan["substitutesNote"] == f"Замены на отменяемых уроках снимутся и при отмене выходного не вернутся: 1 (30.11 · Г · 10:00–11:30 · {short(w.B)})"
    free = client(w, "owner").post(f"{DAYS}/preview", json={"dateFrom": "2026-12-07", "dateTo": "2026-12-07", "reason": "Хайит"}).json()
    assert len(free["cancellable"]) == 1 and free["substitutesNote"] is None


def test_s9_the_outcome_held_names_who_will_mark_the_lesson(pg_session, clock):
    """Hand: A cancels Mon 23.11 (waits), the group teacher is A: «Отмена снимается, урок отметит <A> Деньги считаются как за обычный урок.».  A second world: B is the substitute of Mon 23.11 (assigned
    on 20.11) and B reports it: the one who leads the lesson is B: «… урок отметит <B> Деньги …» (the short name already ends with the dot: no second one)."""
    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g)
    assert set_kind(w, g, "centre", dry_run=True).json()["held_text"] == f"Отмена снимается, урок отметит {short(w.A)} Деньги считаются как за обычный урок."
    w2, g2, people2, members2 = world(pg_session, clock)
    at_(clock, "2026-11-20 12:00")
    r = client(w2, "admin").put(f"{API}/org/groups/{g2.id}/lesson-teacher", json={"lessonDate": PAST_MON, "lessonId": MON, "teacherId": str(w2.B.id), "reason": "Болезнь"})
    assert r.status_code == 200, r.text
    at_(clock, "2026-11-26 12:00")
    teacher_cancels(w2, g2, who="B")
    assert set_kind(w2, g2, "centre", dry_run=True).json()["held_text"] == f"Отмена снимается, урок отметит {short(w2.B)} Деньги считаются как за обычный урок."
