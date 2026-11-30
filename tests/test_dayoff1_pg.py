"""DAYOFF-1 (PostgreSQL): a day off does not change the money of the students (the spec ``DAYOFF1_SPEC.md`` С1-С9 + the edition 2 R2-1..R2-8; the analysis ``dayoff-recalc.md``).  The property «the account
before = after» in many worlds is ``test_dayoff1_money_pg.py``; here the rules one by one, every one through the roads of the product (LESSONS 135).

World: ``lesson_rules_helpers.world`` (the group «Г» of the teacher A, Mon / Wed 10:00-11:30, nine students who paid 450 000 each for November on 01.11, the setting of the recalculation on from 01.11;
today Thu 26.11.2026 12:00).  A lesson cancelled «по вине центра» costs 450 000 / 9 lessons = 50 000 from every student (450 000 in all)."""
from __future__ import annotations

import json
import os
from datetime import date, datetime
from pathlib import Path

import pytest

from src.models.auth import GroupAttendance, GroupAttendanceAudit
from tests.lesson_rules_helpers import MON, PAST_MON, WED, account, accounts, give_rate, kind_in_db, marks_of, reconcile, save, save_sheet, set_kind, teacher_cancels, world, clock, pg_session, needs_pg, client, API  # noqa: F401
from tests.ops_helpers import new_group, new_slot, new_student
from tests.payf_helpers import D, cancel
from tests.pg_world import give_group_price

pytestmark = needs_pg
DAYS = f"{API}/org/days-off"
FUTURE_MON = "2026-11-30"
MONEY_BASE = "Деньги учеников не изменятся: за выходной перерасчёта нет"
MONEY_KEPT = ", уже начисленный перерасчёт за отмены по вине центра сохраняется"
PAYROLL = "В зарплату преподавателей отменённые уроки не войдут."


def export_answer(name: str, body) -> None:
    """With ``DAYOFF1_ANSWERS_DIR`` set the REAL answer is written as a file for the screens (rule 178); otherwise nothing."""
    target = os.environ.get("DAYOFF1_ANSWERS_DIR")
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        (Path(target) / f"{name}.json").write_text(json.dumps(body, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def day_off(w, first, last=None, *, reason="Хайит", dry=False, expect=None):
    r = client(w, "owner").post(DAYS + ("/preview" if dry else ""), json={"dateFrom": first, "dateTo": last or first, "reason": reason})
    assert r.status_code == (expect or (200 if dry else 201)), r.text
    return r.json()


def void(w, made, *, dry=False):
    r = client(w, "owner").post(f"{DAYS}/{made['dayOff']['id']}/void", params={"dry_run": "true"} if dry else None)
    assert r.status_code == 200, r.text
    return r.json()


def row(w, group, day=PAST_MON, lesson=MON):
    w.db.expire_all()
    return w.db.query(GroupAttendance).filter_by(group_id=group.id, lesson_date=day, lesson_id=lesson).first()


def state(r):
    return (r.status, r.cancellation_kind, str(r.day_off_id), str(r.converted_from_kind), r.version)


def second_group(db, w, lesson="lesson-mon2"):
    """«Г2» of the teacher A: Mon 14:00-15:30, one student."""
    g2 = new_group(db, w.org, w.ids, "GL2", "Г2", w.A, [new_slot(lesson, 1, "14:00", "15:30", "2026-01-01")])
    give_group_price(db, g2, 450_000, valid_from=D(2026, 1, 1))
    new_student(db, w.org, w.ids, "m1", "Второй", "Тест", g2, joined=datetime(2026, 10, 20, 6, 0))
    db.commit()
    return g2


# ===================================================================================== С1: every road leaves the confirmed cancellation as it is
def test_c1_a_day_off_on_the_day_and_on_a_range_leaves_the_cancellation_and_every_account_as_it_was(pg_session, clock):
    """Hand: Mon 23.11 cancelled «по вине центра»: 50 000 off each of the nine (account (advance, unpaid, recalculated) = (50 000, 0, 50 000)).  The day off on the day, then (after its cancellation) on the range
    23.11-30.11: the row is ``centre`` / version 1 / no day off before, during and after; the accounts are (50 000, 0, 50 000) all the time (the old code turned the row into a holiday: (0, 0, 0))."""
    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    assert accounts(w, members) == [(50_000, 0, 50_000)] * 9 and state(row(w, g)) == ("cancelled", "centre", "None", "None", 1)
    for first, last in ((PAST_MON, PAST_MON), (PAST_MON, FUTURE_MON)):
        assert [x["lessonId"] for x in day_off(w, first, last, dry=True)["keptCentre"]] == [MON]          # the preview names it (FIX1 СФ6: the result of the day off has no ``keptCentre``)
        made = day_off(w, first, last)
        assert made["converted"] == [] and "keptCentre" not in made
        assert state(row(w, g)) == ("cancelled", "centre", "None", "None", 1) and accounts(w, members) == [(50_000, 0, 50_000)] * 9
        void(w, made)
        assert state(row(w, g)) == ("cancelled", "centre", "None", "None", 1) and accounts(w, members) == [(50_000, 0, 50_000)] * 9
    assert w.db.query(GroupAttendanceAudit).filter_by(attendance_id=row(w, g).id, action="corrected").count() == 0           # not one record of a change of the kind


def test_c1_the_continuation_of_an_unfinished_day_off_leaves_it_too(pg_session, clock, monkeypatch):
    """Hand: the exam-service does not answer while the day off 23.11-30.11 is given: the future lesson of 30.11 waits (``incomplete``), the row of 23.11 is named in ``keptCentre`` and stays.  «Продолжить» (``apply``)
    finishes the day off: still ``centre`` / version 1, the accounts (50 000, 0, 50 000)."""
    from src.auth.service import AuthService

    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")

    def exam_down(self, *, phase, **kw):
        raise RuntimeError("down")

    assert [x["lessonId"] for x in day_off(w, PAST_MON, FUTURE_MON, dry=True)["keptCentre"]] == [MON]          # the preview names it (FIX1 СФ6: the result has no ``keptCentre``)
    with monkeypatch.context() as m:
        m.setattr(AuthService, "_sync_exam_lesson_cancellation", exam_down)
        made = day_off(w, PAST_MON, FUTURE_MON)
    assert made["complete"] is False and "keptCentre" not in made
    assert state(row(w, g)) == ("cancelled", "centre", "None", "None", 1)
    done = client(w, "owner").post(f"{DAYS}/{made['dayOff']['id']}/apply")
    assert done.status_code == 200 and done.json()["complete"] is True and "keptCentre" not in done.json()
    assert state(row(w, g)) == ("cancelled", "centre", "None", "None", 1) and accounts(w, members) == [(50_000, 0, 50_000)] * 9


def test_c1_a_group_back_from_the_archive_meets_the_live_day_off_and_leaves_the_confirmed_cancellation(pg_session, clock):
    """Hand: a group without students (an archive is refused while students are in it) has the lesson of Mon 30.11 cancelled «по вине центра» by the owner; the group goes to the archive; the owner gives the day off
    30.11 (the archived group is not in its plan); the group comes back (``apply_to_group`` meets the live day off): the row stays ``centre`` / version 1, no ``DAY_OFF_CONVERTED`` warning."""
    w, g, people, members = world(pg_session, clock)
    empty = new_group(pg_session, w.org, w.ids, "E", "Пустая", w.A, [new_slot("lesson-e", 1, "12:00", "13:00", "2026-01-01")])
    pg_session.commit()
    cancel(w, empty, "lesson-e", FUTURE_MON, kind="centre")
    archived = client(w, "owner").post(f"{API}/org/groups/{empty.id}/archive", json={"reason": "Пауза"})
    assert archived.status_code == 200, archived.text
    day_off(w, FUTURE_MON)
    restored = client(w, "owner").post(f"{API}/org/groups/{empty.id}/restore", json={})
    assert restored.status_code == 200, restored.text
    assert [x for x in restored.json().get("warnings", []) if x["code"].startswith("DAY_OFF")] == []
    assert state(row(w, empty, FUTURE_MON, "lesson-e")) == ("cancelled", "centre", "None", "None", 1)


# ===================================================================================== С2 / С3 / Р2-2: the plan and the words of the money
def test_c2_c3_the_plan_names_the_cancellations_that_stay_and_the_server_says_what_happens_to_the_money(pg_session, clock):
    """Hand: Mon 23.11 «Г» WAITS (A reported), «Г2» was cancelled «по вине центра» by the owner, Mon 30.11 is free (two lessons to cancel).  The plan of 23.11-30.11: ``convertible`` «Г», ``keptCentre`` «Г2» (the
    same fields as the other lists), ``alreadyCancelled`` 0 (the kept one is not counted there), the title of the lessons to cancel only («Будут отменены 2 урока в 2 группах»); the money text with the
    second half (the setting is on for 23.11), the payroll text apart.  The result says the same.  Without a kept cancellation (30.11 alone) the money text is the short one."""
    w, g, people, members = world(pg_session, clock)
    g2 = second_group(pg_session, w)
    teacher_cancels(w, g)
    teacher_cancels(w, g2, lesson="lesson-mon2", who="owner", cancellationKind="centre")
    plan = day_off(w, PAST_MON, FUTURE_MON, dry=True)
    assert [x["groupName"] for x in plan["convertible"]] == ["Г"] and [x["groupName"] for x in plan["keptCentre"]] == ["Г2"]
    kept = plan["keptCentre"][0]
    assert (kept["lessonId"], kept["date"], kept["startTime"], kept["endTime"], kept["reason"]) == ("lesson-mon2", PAST_MON, "14:00", "15:30", None) and kept["groupId"] == str(g2.id)
    assert plan["alreadyCancelled"] == 0 and [x for x in plan["blocked"] if x["date"] == PAST_MON] == [] and plan["title"] == "Будут отменены 2 урока в 2 группах"
    assert plan["moneyText"] == MONEY_BASE + MONEY_KEPT + "." and plan["payrollText"] == PAYROLL          # the deduction of «Г2» is CALCULATED above zero (FIX1 СФ1: not «the setting is on»)
    made = day_off(w, PAST_MON, FUTURE_MON)
    assert not {"keptCentre", "moneyText", "payrollText"} & made.keys() and len(made["converted"]) == 1 and len(made["cancelled"]) == 2          # FIX1 СФ6: the words and the kept list live in the preview only
    short = day_off(w, "2026-12-07", dry=True)
    assert short["keptCentre"] == [] and short["moneyText"] == MONEY_BASE + "." and short["payrollText"] == PAYROLL


def test_r2_2_the_second_half_of_the_money_text_only_when_the_setting_was_on_for_the_day_of_the_cancellation(pg_session, clock):
    """Hand: the centre with the recalculation OFF: a cancellation «по вине центра» of 23.11 stays on the day off, but no recalculation was ever given for it - the text does not say «уже начисленный перерасчёт
    сохраняется» (it would be a lie): only «Деньги учеников не изменятся: за выходной перерасчёта нет.»."""
    w, g, people, members = world(pg_session, clock, recalc=False)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    plan = day_off(w, PAST_MON, dry=True)
    assert [x["lessonId"] for x in plan["keptCentre"]] == [MON] and plan["moneyText"] == MONEY_BASE + "."
    day_off(w, PAST_MON)
    assert accounts(w, members) == [(0, 0, 0)] * 9


# ===================================================================================== Р2-1: one-off lessons are not converted
def waiting_makeup(w, g, clock) -> str:
    """Mon 23.11 «Г» cancelled «по вине центра»; the make-up is today 10:00-11:00 (made at 09:00) and A reports «Урока не было» after its start: the cancellation of the make-up WAITS (``unconfirmed``)."""
    clock.set("2026-11-23 12:00")
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    clock.set("2026-11-26 09:00")
    made_up = client(w, "admin").post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": "2026-11-26", "startTime": "10:00", "endTime": "11:00", "purpose": "makeup",
                                                                              "madeUpLessonId": MON, "madeUpDate": PAST_MON})
    assert made_up.status_code == 201, made_up.text
    makeup_id = made_up.json()["id"]
    clock.set("2026-11-26 12:00")
    teacher_cancels(w, g, day="2026-11-26", lesson=makeup_id, who="A")
    assert state(row(w, g, "2026-11-26", makeup_id))[:2] == ("cancelled", "unconfirmed")
    return makeup_id


def test_r2_1_the_waiting_cancellation_of_a_one_off_lesson_stays_waiting_and_the_plan_says_why(pg_session, clock):
    """Hand: Mon 23.11 «Г» cancelled «по вине центра»; the make-up is today 10:00-11:00 (made at 09:00) and A reports «Урока не было» after its start: the cancellation of the make-up WAITS and holds the deduction of the
    origin suspended.  The day off on 26.11: the plan lists it under ``blocked`` with the reason and the code ``one_off_waiting`` (not under ``convertible``), the day off leaves it ``unconfirmed`` / version 1, the
    accounts do not move (the deduction stays suspended).  The full property of the money is ``test_dayoff1_money_pg::test_w10``."""
    w, g, people, members = world(pg_session, clock)
    makeup_id = waiting_makeup(w, g, clock)
    before = accounts(w, members)
    plan = day_off(w, "2026-11-26", dry=True)
    assert plan["convertible"] == [] and [(x["lessonId"], x["code"], x["reason"]) for x in plan["keptWaiting"]] == [(makeup_id, "one_off_waiting", "Разовый урок: отмена остаётся ждать решения")]
    assert [len(plan[k]) for k in ("cancellable", "blocked", "convertible", "keptCentre", "keptWaiting")] == [0, 0, 0, 0, 1]          # FIX1 СФ5: it is already cancelled and waits - not among «не будут отменены»; the number of the lines of each list
    assert plan["title"] == "Новых отмен не будет" and plan["payrollText"] == "" and plan["moneyText"] == MONEY_BASE + "."
    made = day_off(w, "2026-11-26")
    assert [len(made[k]) for k in ("cancelled", "blocked", "converted", "keptWaiting")] == [0, 0, 0, 1] and made["keptWaiting"][0]["lessonId"] == makeup_id
    assert state(row(w, g, "2026-11-26", makeup_id)) == ("cancelled", "unconfirmed", "None", "None", 1) and accounts(w, members) == before


# ===================================================================================== С4 (R2-7 в): the closed month
def test_c4_the_void_of_a_day_off_does_not_give_a_waiting_cancellation_back_into_a_closed_month(pg_session, clock):
    """Hand: A reports Mon 23.11 (waits); the owner gives the day off 23.11 (it becomes a holiday: nothing waits, so the sheet of November can close); on 02.12 the sheet of A for November is saved (the month
    is closed); «Отменить выходной»: the dry run and the real run say the SAME - ``period_closed`` «Месяц зарплаты закрыт: отмена остаётся праздником, решения не ждёт»; the row stays ``holiday`` with NO day off and no marker
    (an ordinary manual holiday, audited); the night reconciliation has no finding I-4 «closed-unconfirmed» (the old code gave the lesson back to waiting inside the closed month: finding)."""
    from src.auth import money_reconcile as mr

    w, g, people, members = world(pg_session, clock)
    give_rate(w)
    teacher_cancels(w, g)
    made = day_off(w, PAST_MON)
    assert [x["lessonId"] for x in made["converted"]] == [MON]
    clock.set("2026-12-02 12:00")
    save_sheet(w)
    dry = void(w, made, dry=True)
    assert [(x["code"], x["reason"]) for x in dry["kept"]] == [("period_closed", "Месяц зарплаты закрыт: отмена остаётся праздником, решения не ждёт")] and dry["restored"] == []
    assert state(row(w, g))[1] == "holiday" and str(row(w, g).day_off_id) != "None"                    # the dry run wrote nothing
    done = void(w, made)
    assert [(x["code"], x["reason"]) for x in done["kept"]] == [(x["code"], x["reason"]) for x in dry["kept"]] and done["summary"] == "Выходной отменён. Остались отменёнными: 1 урок."
    assert state(row(w, g)) == ("cancelled", "holiday", "None", "None", 3)
    assert [f for f in mr.reconcile_org(w.db, w.org.id, today=date(2026, 12, 5), snapshots=[]) if f.invariant == "I-4" and f.subject_key.startswith("closed-unconfirmed")] == []
    assert w.db.query(GroupAttendanceAudit).filter_by(attendance_id=row(w, g).id, action="corrected").count() == 2        # the conversion and the release


# ===================================================================================== С5 (R2-3): the voided day off lets its lessons go
def test_c5_a_lesson_a_day_off_cancelled_and_kept_by_its_void_becomes_an_ordinary_cancellation(pg_session, clock):
    """Hand: the day off 30.11 cancels the lessons of Mon 30.11; on 01.12 (the date has passed) it is voided: the lesson does not come back (``not_restorable`` «Урок уже в прошлом»), it is LET GO: no day off, an
    ordinary holiday cancellation (audited).  Then (a) the kind can be changed «праздник -> по вине центра» - the window names the sum (9 x 50 000 = 450 000) (the old code: 409 «измените или отмените сам выходной»
    for ever), (b) the lesson can be returned to the mark («Вернуть урок»)."""
    w, g, people, members = world(pg_session, clock)
    made = day_off(w, FUTURE_MON)
    assert [x["lessonId"] for x in made["cancelled"]] == [MON]
    assert str(row(w, g, FUTURE_MON).day_off_id) == made["dayOff"]["id"]
    clock.set("2026-12-01 12:00")
    dry = void(w, made, dry=True)
    assert [(x["code"], x["reason"]) for x in dry["kept"]] == [("not_restorable", "Урок уже в прошлом")]
    done = void(w, made)
    assert [x["code"] for x in done["kept"]] == ["not_restorable"] and done["restored"] == []
    released = row(w, g, FUTURE_MON)
    assert (released.status, released.cancellation_kind, released.day_off_id, released.converted_from_kind, released.version) == ("cancelled", "holiday", None, None, 2)
    audit = w.db.query(GroupAttendanceAudit).filter_by(attendance_id=released.id, action="corrected").all()
    assert len(audit) == 1 and audit[0].details["day_off_released"] == made["dayOff"]["id"]
    preview = set_kind(w, g, "centre", day=FUTURE_MON, expected="holiday", reason="Это была вина центра", dry_run=True).json()
    assert (preview["added"]["students"], {x["amount"] for x in preview["added"]["lines"]}, preview["added"]["total"]) == (9, {50_000}, 450_000)
    restored = client(w, "owner").post(f"{API}/org/groups/{g.id}/lessons/restore", json={"lessonDate": FUTURE_MON, "lessonId": MON, "reason": "Урок был", "expectedKind": "holiday"})
    assert restored.status_code == 200 and restored.json()["returnedToReview"] is True, restored.text
    assert row(w, g, FUTURE_MON) is None


def test_c5_a_lesson_that_another_live_day_off_holds_goes_to_that_day_off_not_to_nobody(pg_session, clock):
    """Hand: two live days off hold 30.11 (the first 30.11-01.12... one range each); the first cancels the lesson and is voided AFTER the date has passed: the second still holds the date, so the cancellation
    belongs to the second (it is not let go); the second voided: now let go."""
    w, g, people, members = world(pg_session, clock)
    first = day_off(w, FUTURE_MON, FUTURE_MON, reason="Первый")
    second = day_off(w, FUTURE_MON, "2026-12-01", reason="Второй")
    clock.set("2026-12-01 12:00")
    assert void(w, first)["kept"][0]["code"] == "not_restorable"                                  # the lesson is past; the date is still held by the second day off
    assert str(row(w, g, FUTURE_MON).day_off_id) == second["dayOff"]["id"]
    void(w, second)
    assert row(w, g, FUTURE_MON).day_off_id is None


def test_c5_the_old_row_of_a_voided_day_off_is_an_ordinary_cancellation_for_the_refusals(pg_session, clock):
    """The row that the OLD code left with the mark of a voided day off (stage: «P1 Stage Тест»; not reachable by the new product, so the state is set the way the old void left it: the day off voided, the
    row kept with its id) is not «the day off's own» any more: its kind changes and the lesson returns.  The mark itself stays in the base (no migration): the journal still labels the lesson «day_off»."""
    from src.models.auth import OrgDayOff

    w, g, people, members = world(pg_session, clock)
    made = day_off(w, FUTURE_MON)
    clock.set("2026-12-01 12:00")
    void(w, made)
    w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=FUTURE_MON).update({"day_off_id": made["dayOff"]["id"]})          # the state of the old void
    w.db.commit()
    assert w.db.query(OrgDayOff).filter_by(id=made["dayOff"]["id"]).one().voided_at is not None
    set_kind(w, g, "centre", day=FUTURE_MON, expected="holiday", reason="Это была вина центра")
    assert row(w, g, FUTURE_MON).cancellation_kind == "centre"


# ===================================================================================== С6 (R2-4): one rule for the kind on a date of a live day off
def test_c6_the_kind_changes_in_both_directions_for_every_row_that_is_not_the_day_offs_own(pg_session, clock):
    """Hand (Mon 23.11 has «Г» and «Г2»; two additional lessons today wait for A's decision, A reported both after their start): the day off 23.11-26.11 is live.  (1) a confirmed «по вине центра» «Г» ->
    праздник: 200 (the window answers); (2) a manual holiday «Г2» (no day off) -> по вине центра: 200; (3) a waiting extra lesson -> по вине центра: 200; (4) another waiting one -> праздник: 200;
    (5) a lesson that the day off cancelled itself (Mon 30.11 in the same day off) -> 409 with ONE text «Урок отменён выходным днём центра: чтобы изменить причину, отмените сам выходной»."""
    w, g, people, members = world(pg_session, clock)
    g2 = second_group(pg_session, w)
    clock.set("2026-11-23 16:00")
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    teacher_cancels(w, g2, lesson="lesson-mon2", who="owner", cancellationKind="holiday")
    clock.set("2026-11-26 09:00")
    extras = []
    for start, end in (("10:00", "10:40"), ("10:45", "11:30")):
        r = client(w, "admin").post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": "2026-11-26", "startTime": start, "endTime": end, "purpose": "extra", "money": "none"})
        assert r.status_code == 201, r.text
        extras.append(r.json()["id"])
    clock.set("2026-11-26 12:00")
    for extra in extras:
        teacher_cancels(w, g, day="2026-11-26", lesson=extra, who="A")
    assert [x["lessonId"] for x in day_off(w, PAST_MON, FUTURE_MON, dry=True)["keptCentre"]] == [MON]
    made = day_off(w, PAST_MON, FUTURE_MON)
    assert made["converted"] == []
    window = set_kind(w, g, "holiday", expected="centre", reason="Это был праздник", dry_run=True).json()
    assert window["to"] == "holiday" and window["added"]["total"] == 0 and window["removed"]["total"] == 450_000 and len(window["removed"]["lines"]) == 9 and kind_in_db(w, g) == ("cancelled", "centre")          # the window names the deduction that is lost (DAYOFF-2А С1: nine students, 50 000 each)
    set_kind(w, g, "holiday", expected="centre", reason="Это был праздник")
    assert kind_in_db(w, g) == ("cancelled", "holiday")
    set_kind(w, g2, "centre", lesson="lesson-mon2", expected="holiday", reason="Это вина центра")
    assert kind_in_db(w, g2, lesson="lesson-mon2") == ("cancelled", "centre")
    set_kind(w, g, "centre", day="2026-11-26", lesson=extras[0], reason="Центр виноват")
    assert kind_in_db(w, g, "2026-11-26", extras[0]) == ("cancelled", "centre")
    set_kind(w, g, "holiday", day="2026-11-26", lesson=extras[1], reason="Праздник")
    assert kind_in_db(w, g, "2026-11-26", extras[1]) == ("cancelled", "holiday")
    own = set_kind(w, g, "centre", day=FUTURE_MON, expected="holiday", reason="Попытка", expect=409).json()["detail"]
    assert own["code"] == "CANCELLED_BY_DAY_OFF" and own["message"] == "Урок отменён выходным днём центра: чтобы изменить причину, отмените сам выходной"
    assert "причина отмены — праздник" not in json.dumps(own, ensure_ascii=False)


def test_r2_4_a_refund_after_the_deduction_then_the_change_to_a_holiday_leaves_the_family_a_debt_that_is_confirmed(pg_session, clock):
    """The hole Ц4а is CLOSED by DAYOFF-2А (before: the change passed in silence): the window names the debt, the change needs it confirmed (``test_dayoff2a_pg``).  Mon 23.11 «по вине центра» gives the first student an advance of 50 000; the centre
    refunds it (advance 0, recalculated 50 000); the day off 23.11 leaves the cancellation; the owner changes it «по вине центра -> праздник» (allowed on a date of a live day off now): the deduction goes, the refund
    stays - the student owes 50 000: account (advance, unpaid, recalculated) (0, 0, 50 000) -> (0, 50 000, 0).  The window of the change does NOT name the 50 000 that the deduction loses (that is the missing guard)."""
    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    assert account(w, members[0]) == (50_000, 0, 50_000)
    r = client(w, "owner").post(f"{API}/org/memberships/{members[0].id}/refunds", json={"amount": 50_000, "method": "cash", "reason": "Вернули"})
    assert r.status_code in (200, 201), r.text
    assert account(w, members[0]) == (0, 0, 50_000)
    day_off(w, PAST_MON)
    assert account(w, members[0]) == (0, 0, 50_000)
    block = set_kind(w, g, "holiday", expected="centre", reason="Это был праздник", dry_run=True).json()["issued"]
    assert block["total"] == 50_000
    set_kind(w, g, "holiday", expected="centre", reason="Это был праздник", expect=409)
    set_kind(w, g, "holiday", expected="centre", reason="Это был праздник", confirmDebts=[{"membershipId": d["membershipId"], "debt": d["debt"]} for d in block["debts"]])
    assert account(w, members[0]) == (0, 50_000, 0)


# ===================================================================================== С7 (R2-5): returning a lesson on a date of a live day off
def test_c7_a_past_lesson_cancelled_by_the_centre_can_be_returned_to_the_mark_after_a_day_off_on_its_date(pg_session, clock):
    """Hand: Mon 23.11 cancelled «по вине центра» (50 000 off each), the day off 23.11 leaves it; «Вернуть на отметку» (the past lesson, the owner): 200, ``returnedToReview``, the window of the money names the
    deduction that goes away (450 000) - the old code said «чтобы вернуть урок, отмените сам выходной» (the row was a holiday of the day off by then)."""
    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    day_off(w, PAST_MON)
    r = client(w, "owner").post(f"{API}/org/groups/{g.id}/lessons/restore", json={"lessonDate": PAST_MON, "lessonId": MON, "reason": "Урок был", "expectedKind": "centre"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["returnedToReview"] is True and sum(int(d["amount"]) for d in body["deductions"]) == 450_000 and row(w, g) is None


def test_c7_a_future_lesson_cancelled_by_the_centre_is_not_put_back_into_a_day_off_and_comes_back_after_its_cancellation(pg_session, clock):
    """Hand: Mon 30.11 (future) is cancelled «по вине центра» by the owner, the day off 30.11 leaves it; «Вернуть урок»: 409 ``RESTORE_DAY_OFF`` «Дата — выходной день центра (Хайит): вернуть урок можно после
    отмены выходного»; the day off is cancelled (the row is not its own: it is not in its lists) and the same return passes.  The lesson that the day off cancelled ITSELF keeps the other text."""
    w, g, people, members = world(pg_session, clock)
    cancel(w, g, MON, FUTURE_MON, kind="centre")
    assert [x["lessonId"] for x in day_off(w, FUTURE_MON, dry=True)["keptCentre"]] == [MON]
    made = day_off(w, FUTURE_MON)
    assert made["cancelled"] == [] and made["converted"] == []
    body = {"lessonDate": FUTURE_MON, "lessonId": MON, "reason": "Урок нужен", "expectedKind": "centre"}
    r = client(w, "owner").post(f"{API}/org/groups/{g.id}/lessons/restore", json=body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "RESTORE_DAY_OFF"
    assert r.json()["detail"]["message"] == "Дата — выходной день центра (Хайит): вернуть урок можно после отмены выходного"
    done = void(w, made)
    assert [x for x in done["kept"] + done["restored"] if x["lessonId"] == MON] == []
    assert client(w, "owner").post(f"{API}/org/groups/{g.id}/lessons/restore", json=body).status_code == 200


# ===================================================================================== С8 (R2-7): the dead road ``convert_released`` is gone
def test_c8_cancelling_a_make_up_on_a_date_of_a_live_day_off_leaves_the_origin_cancelled_by_the_centre_with_its_deduction(pg_session, clock):
    """Hand: Mon 23.11 cancelled «по вине центра»; the make-up is made for Fri 27.11; the day off 23.11 leaves the origin (the make-up holds its deduction suspended: accounts (0, 0, 0)).  The make-up is removed
    (cancelled by the owner): the origin is free again and costs 50 000 from every student ((50 000, 0, 50 000)); it stays ``centre`` / no day off / no marker, no record of «Замены» about a change of its kind
    (the old code turned it into a holiday at this moment: the accounts stayed (0, 0, 0) - the family lost the recalculation silently)."""
    w, g, people, members = world(pg_session, clock)
    clock.set("2026-11-23 12:00")
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    clock.set("2026-11-26 12:00")
    r = client(w, "admin").post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": "2026-11-27", "startTime": "12:00", "endTime": "13:30", "purpose": "makeup",
                                                                         "madeUpLessonId": MON, "madeUpDate": PAST_MON})
    assert r.status_code == 201, r.text
    makeup_id = r.json()["id"]
    assert accounts(w, members) == [(0, 0, 0)] * 9
    day_off(w, PAST_MON)
    assert state(row(w, g)) == ("cancelled", "centre", "None", "None", 1)
    cancel(w, g, makeup_id, "2026-11-27", kind="centre")
    assert row(w, g).made_up_by is None and state(row(w, g)) == ("cancelled", "centre", "None", "None", 1)
    assert accounts(w, members) == [(50_000, 0, 50_000)] * 9
    assert w.db.query(GroupAttendanceAudit).filter_by(attendance_id=row(w, g).id, action="corrected").count() == 0


# ===================================================================================== Р2-7 (д, е): the race and the words for the roles without the right of money
def _race(pg_session, clock, decide):
    """The step of the day off reads the row as WAITING; ``decide(w, g)`` lands between the read and the lock; ``_run`` is called DIRECTLY with the rows read before it (that is the race: the date of the day
    off, 14.12, does not match the lesson, 23.11, on purpose - the step takes the lessons it is given, the range is not asked).  Returns ``(w, g, step)``."""
    from uuid import UUID

    from src.auth.days_off import DaysOffService
    from src.auth.service import AuthService

    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g)
    svc = DaysOffService(AuthService(w.db))
    found, rows = svc._lessons(str(w.org.id), date(2026, 11, 23), date(2026, 11, 23), g.id)
    assert next(iter(rows.values())).cancellation_kind == "unconfirmed"
    decide(w, g)
    day_off_row = client(w, "owner").post(DAYS, json={"dateFrom": "2026-12-14", "dateTo": "2026-12-14", "reason": "Хайит"}).json()["dayOff"]["id"]
    return w, g, svc._run(str(w.org.id), str(w.owner.id), UUID(day_off_row), "Хайит", found, rows)


def test_r2_7_a_cancellation_confirmed_a_moment_ago_is_counted_among_the_kept(pg_session, clock):
    """Hand (FIX1 СФ7, the first outcome): the step read the row as WAITING; before it locked it the owner confirmed it «по вине центра».  The step re-reads the row under the lock: it is not converted and it is in ``kept`` (it
    is confirmed NOW).  ``_run`` is called directly, the dates of the day off and of the lesson differ on purpose."""
    w, g, step = _race(pg_session, clock, lambda w, g: set_kind(w, g, "centre"))
    assert (step.cancelled, step.converted, step.already, step.down, step.kept_waiting) == ([], [], 0, False, []) and [x.lessonId for x in step.kept] == [MON]
    assert state(row(w, g)) == ("cancelled", "centre", "None", "None", 2)


def test_r2_7_a_cancellation_that_became_a_holiday_a_moment_ago_is_counted_as_already_cancelled_not_as_kept(pg_session, clock):
    """Hand (FIX1 СФ7, the second outcome): between the read and the lock the owner turned the waiting cancellation into a holiday by hand: the row is NOT confirmed «по вине центра», it is «уже отменено», never in
    ``kept`` (``keptCentre`` says the students keep a recalculation - here there is none).  Same direct call of ``_run`` (the dates differ on purpose)."""
    w, g, step = _race(pg_session, clock, lambda w, g: set_kind(w, g, "holiday"))
    assert (step.kept, step.converted, step.cancelled, step.kept_waiting, step.down, step.already) == ([], [], [], [], False, 1)
    assert state(row(w, g))[:2] == ("cancelled", "holiday")


def test_r2_7_a_row_that_was_given_back_a_moment_ago_goes_the_usual_road_not_into_kept(pg_session, clock):
    """Hand (FIX1 СФ7, the third outcome): between the read and the lock the cancellation was returned to the mark (its row is gone): the lesson is a lesson without a cancellation again and takes the usual road (a
    lesson of the past: DAYOFF-2А С8б - a past lesson is not listed in ``blocked`` any more, it is skipped); nothing in ``kept``.  Same direct call of ``_run``."""
    w, g, step = _race(pg_session, clock, lambda w, g: client(w, "owner").post(f"{API}/org/groups/{g.id}/lessons/restore", json={"lessonDate": PAST_MON, "lessonId": MON, "reason": "Урок был", "expectedKind": "unconfirmed"}))
    assert row(w, g) is None
    assert step.kept == [] and step.converted == [] and step.already == 0 and step.blocked == [] and step.cancelled == []          # the usual road of a PAST lesson ends in the skip (DAYOFF-2А С8б; before: listed with «Урок уже прошёл…»): it is in no list


# ----- FIX2 Ф2-1: the race with ANOTHER session (a person of his own, his own connection and commit); until now the third outcome was green only because the client worked in the SAME session
def _other(w):
    """The same world seen by another person: his own session (own connection), his own commits."""
    import copy

    from sqlalchemy.orm import sessionmaker

    other = copy.copy(w)
    other.db = sessionmaker(w.db.get_bind(), autoflush=False)()
    return other


def give_back(other, g, day, lesson=MON):
    r = client(other, "owner").post(f"{API}/org/groups/{g.id}/lessons/restore", json={"lessonDate": day, "lessonId": lesson, "reason": "Урок был", "expectedKind": "unconfirmed"})
    assert r.status_code == 200, r.text


def _step(w, g, found, rows):
    from uuid import UUID

    from src.auth.days_off import DaysOffService
    from src.auth.service import AuthService

    made = client(w, "owner").post(DAYS, json={"dateFrom": "2026-12-14", "dateTo": "2026-12-14", "reason": "Хайит"}).json()["dayOff"]["id"]
    return DaysOffService(AuthService(w.db))._run(str(w.org.id), str(w.owner.id), UUID(made), "Хайит", found, rows)


def test_f2_1_the_lesson_given_back_by_another_session_goes_the_usual_road_and_the_rest_of_the_list_is_done(pg_session, clock):
    """Hand (FIX2 Ф2-1): Mon 23.11 and Wed 25.11 both WAIT (the teacher A cancelled them).  The step has read both rows; ANOTHER person in HIS OWN session gives back the lesson of 23.11 (the row is deleted,
    committed).  The step must not fail on the stale object: 23.11 is a lesson of the past without a cancellation - the usual road («Урок уже прошёл…» in ``blocked``), 25.11 is turned into a holiday
    (the second lesson of the list: the first one took the usual road); no exception, ``down`` is false."""
    from src.auth.days_off import DaysOffService
    from src.auth.service import AuthService

    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g)
    teacher_cancels(w, g, day="2026-11-25", lesson=WED)
    found, rows = DaysOffService(AuthService(w.db))._lessons(str(w.org.id), date(2026, 11, 23), date(2026, 11, 25), g.id)
    assert len(rows) == 2 and [o["id"] for _g, o in found] == [MON, WED]
    give_back(_other(w), g, PAST_MON)
    step = _step(w, g, found, rows)
    assert step.blocked == [] and step.cancelled == []          # the usual road of a PAST lesson ends in the skip (DAYOFF-2А С8б; before: listed with «Урок уже прошёл…»): it is in no list
    assert [x.lessonId for x in step.converted] == [WED] and step.cancelled == [] and step.kept == [] and step.down is False
    assert row(w, g) is None and state(row(w, g, "2026-11-25", WED))[1] == "holiday"


def test_f2_1_the_lesson_that_is_not_first_in_the_list_is_given_back_after_the_first_one_committed(pg_session, clock):
    """Hand (FIX2 Ф2-1): the same two waiting lessons; ANOTHER session gives back the SECOND (25.11) - its row is gone while the step was busy with the first (a commit expired every object).  The first (23.11)
    is turned into a holiday, the second (a lesson of the past without a cancellation) takes the usual road into ``blocked``; no exception."""
    from src.auth.days_off import DaysOffService
    from src.auth.service import AuthService

    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g)
    teacher_cancels(w, g, day="2026-11-25", lesson=WED)
    found, rows = DaysOffService(AuthService(w.db))._lessons(str(w.org.id), date(2026, 11, 23), date(2026, 11, 25), g.id)
    give_back(_other(w), g, "2026-11-25", WED)
    step = _step(w, g, found, rows)
    assert [x.lessonId for x in step.converted] == [MON] and step.blocked == [] and step.cancelled == [] and step.kept == [] and step.down is False          # the returned past lesson takes the usual road and is skipped (DAYOFF-2А С8б)
    assert state(row(w, g))[1] == "holiday" and row(w, g, "2026-11-25", WED) is None


def test_f2_1_the_row_is_given_back_between_the_read_and_the_lock_by_another_session(pg_session, clock, monkeypatch):
    """Hand (FIX2 Ф2-1): the step has read the row as waiting and is just before the lock (the check of the month of the teacher is the last thing it does); ANOTHER session gives the lesson back at that moment.  The lock
    finds no row, the conversion is refused, the step goes the usual road with what the row is NOW (nothing): ``blocked`` with the word of the server, no exception."""
    from src.auth.days_off import DaysOffService
    from src.auth.service import AuthService

    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g)

    found, rows = DaysOffService(AuthService(w.db))._lessons(str(w.org.id), date(2026, 11, 23), date(2026, 11, 23), g.id)
    real, fired = DaysOffService._period_open, []

    def period_open(self, *args, **kwargs):
        answer = real(self, *args, **kwargs)
        if not fired:
            fired.append(1)
            give_back(_other(w), g, PAST_MON)
        return answer

    monkeypatch.setattr(DaysOffService, "_period_open", period_open)
    step = _step(w, g, found, rows)
    assert fired and step.converted == [] and step.kept == [] and step.blocked == [] and step.cancelled == [] and step.down is False and row(w, g) is None          # skipped as a past lesson (DAYOFF-2А С8б)


def test_f2_1_the_row_confirmed_by_the_centre_in_another_session_is_kept_and_the_kind_is_not_touched(pg_session, clock):
    """Hand (FIX2 Ф2-1): the step has read the row as waiting; ANOTHER session confirms it «по вине центра» (own commit).  The lesson is in ``kept``, the kind stays ``centre`` / version 1 / no day off, the
    accounts keep the recalculation (50 000 off each of the nine)."""
    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g)
    from src.auth.days_off import DaysOffService
    from src.auth.service import AuthService

    found, rows = DaysOffService(AuthService(w.db))._lessons(str(w.org.id), date(2026, 11, 23), date(2026, 11, 23), g.id)
    set_kind(_other(w), g, "centre")
    step = _step(w, g, found, rows)
    assert [x.lessonId for x in step.kept] == [MON] and step.converted == [] and step.blocked == [] and step.cancelled == []
    assert state(row(w, g)) == ("cancelled", "centre", "None", "None", 2) and accounts(w, members) == [(50_000, 0, 50_000)] * 9


def test_f2_2_a_row_that_waits_again_after_a_failed_conversion_is_blocked_with_the_word_of_the_race_not_of_the_closed_month(pg_session, clock, monkeypatch):
    """Hand (FIX2 Ф2-2): the month of the teacher is OPEN; the conversion is refused under the lock (somebody changed the row) and the row, read again, WAITS again.  It is in ``blocked`` with «Отмена изменилась,
    пока назначался выходной: повторите назначение», not with the text of the closed month; the row is as it was (waiting, version 1)."""
    from src.auth.days_off import DaysOffService
    from src.auth.service import AuthService

    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g)
    found, rows = DaysOffService(AuthService(w.db))._lessons(str(w.org.id), date(2026, 11, 23), date(2026, 11, 23), g.id)
    monkeypatch.setattr(DaysOffService, "_convert", lambda self, *a, **k: False)
    step = _step(w, g, found, rows)
    assert [(x.lessonId, x.reason) for x in step.blocked] == [(MON, "Отмена изменилась, пока назначался выходной: повторите назначение")] and step.converted == []
    assert state(row(w, g)) == ("cancelled", "unconfirmed", "None", "None", 1)


def test_r2_7_the_warning_for_a_lesson_that_appears_later_says_nothing_about_money():
    from src.auth.days_off import converted_text

    text = converted_text(date(2026, 11, 23), "Хайит")
    assert text == "23.11 — выходной день центра (Хайит): ждущая отмена стала «праздник»" and "перерасч" not in text and "деньг" not in text


# ===================================================================================== FIX1 СФ1: the second half of the money text is said only when the ledger CALCULATED a deduction
def test_sf1_the_second_half_is_said_only_for_a_deduction_the_ledger_calculated(pg_session, clock, monkeypatch):
    """Hand (the setting of the recalculation is ON): (1) Mon 23.11 «по вине центра», a regular lesson of the charged November: 50 000 off each of nine - the FULL sentence; (2) an ADDITIONAL lesson of 30.11 cancelled
    by the centre: the ledger deducts nothing for it - the SHORT sentence; (3) a regular lesson of December (the period is not charged yet) - SHORT; (4) the ledger cannot be read (the loader raises) - SHORT, no claim."""
    from src.auth import ledger_service as ls

    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    assert accounts(w, members) == [(50_000, 0, 50_000)] * 9
    full = day_off(w, PAST_MON, dry=True)
    assert [x["lessonId"] for x in full["keptCentre"]] == [MON] and full["moneyText"] == MONEY_BASE + MONEY_KEPT + "."
    extra = client(w, "admin").post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": FUTURE_MON, "startTime": "12:00", "endTime": "13:00", "purpose": "extra", "money": "none"})
    assert extra.status_code == 201, extra.text
    cancel(w, g, extra.json()["id"], FUTURE_MON, kind="centre")
    short = day_off(w, FUTURE_MON, dry=True)
    assert [x["lessonId"] for x in short["keptCentre"]] == [extra.json()["id"]] and short["moneyText"] == MONEY_BASE + "."
    cancel(w, g, MON, "2026-12-14", kind="centre")
    december = day_off(w, "2026-12-14", dry=True)
    assert [x["lessonId"] for x in december["keptCentre"]] == [MON] and december["moneyText"] == MONEY_BASE + "."
    with monkeypatch.context() as m:
        def broken(self, *args, **kwargs):
            raise RuntimeError("the ledger cannot be read")
        m.setattr(ls.LedgerLoader, "run", broken)
        assert day_off(w, PAST_MON, dry=True)["moneyText"] == MONEY_BASE + "."
    assert day_off(w, PAST_MON, dry=True)["moneyText"] == MONEY_BASE + MONEY_KEPT + "."          # the loader is back: the full sentence again


def test_sf1_a_lesson_of_the_packages_has_no_deduction_and_the_sentence_is_short(pg_session, clock):
    """Hand: the packages of 12 lessons: a cancellation «по вине центра» of Mon 23.11 is not recalculated by the rule of the product (the accounts do not move: (0, 0, 0)); the setting is on, the cancellation stays
    on the day off, the sentence is SHORT (the old code said «уже начисленный перерасчёт сохраняется» whenever the setting was on)."""
    w, g, people, members = world(pg_session, clock, period_mode="lessons", lessons_per_payment=12)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    assert accounts(w, members) == [(0, 0, 0)] * 9 or all(a[2] == 0 for a in accounts(w, members))
    plan = day_off(w, PAST_MON, dry=True)
    assert [x["lessonId"] for x in plan["keptCentre"]] == [MON] and plan["moneyText"] == MONEY_BASE + "."


# ===================================================================================== FIX1 СФ4: the payroll sentence and the title
def test_sf4_the_payroll_sentence_only_when_the_day_off_cancels_or_converts_and_the_title_of_the_remaining(pg_session, clock):
    """Hand: (1) a lesson to cancel (Mon 30.11) - the sentence about the payroll is said; (2) only a confirmed cancellation stays (23.11) - the title is «Новых отмен не будет» (not «Уроков для отмены нет»: a
    cancellation IS there), the sentence about the payroll is an empty line; (3) a waiting cancellation to convert (Wed 25.11 reported by A) - the sentence is said; (4) a day without lessons - «Уроков для отмены нет»,
    an empty line."""
    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    teacher_cancels(w, g, day="2026-11-25", lesson=WED, who="A")
    one = day_off(w, FUTURE_MON, dry=True)
    assert len(one["cancellable"]) == 1 and one["payrollText"] == PAYROLL and one["title"] == "Будет отменён 1 урок в 1 группе"
    only_kept = day_off(w, PAST_MON, dry=True)
    assert [len(only_kept[k]) for k in ("cancellable", "convertible", "keptCentre")] == [0, 0, 1] and only_kept["title"] == "Новых отмен не будет" and only_kept["payrollText"] == ""
    converted = day_off(w, "2026-11-25", dry=True)
    assert len(converted["convertible"]) == 1 and converted["title"] == "Новых отмен не будет: 1 ждущая отмена станет праздником" and converted["payrollText"] == PAYROLL          # DAYOFF-2А С8а: the head says what becomes a holiday
    nothing = day_off(w, "2026-11-29", dry=True)          # a Sunday
    assert [len(nothing[k]) for k in ("cancellable", "convertible", "keptCentre", "keptWaiting", "blocked")] == [0] * 5 and nothing["title"] == "Уроков для отмены нет" and nothing["payrollText"] == ""


# ===================================================================================== FIX1 СФ8: a row of the old rule goes back to «по вине центра»
def test_sf8_a_row_a_day_off_of_the_old_rule_turned_into_a_holiday_goes_back_to_the_centres_fault_when_the_day_off_is_voided(pg_session, clock):
    """Hand: Mon 30.11 (future) is cancelled «по вине центра» (450 000 in all: (50 000, 0, 50 000) each).  THE STATE OF OLD DATA is set by hand (the new product cannot make it: the old rule once turned such a row into
    a holiday of the day off): the row of the day off 30.11 is ``holiday`` with ``converted_from_kind = 'centre'`` and the day off of it (accounts (0, 0, 0) - the recalculation is lost while it stays so).  «Отменить
    выходной» (the dry run first): the row is ``centre`` again, no day off, no marker (audited), the recalculation is back ((50 000, 0, 50 000)); the old code let it go as a holiday - the recalculation was lost for ever.  The return of the kind is stronger than a closed month (decision FIX2 Ф2-4: the recalculation already given to the students would be lost for ever)."""
    w, g, people, members = world(pg_session, clock)
    cancel(w, g, MON, FUTURE_MON, kind="centre")
    made = day_off(w, FUTURE_MON)
    assert state(row(w, g, FUTURE_MON)) == ("cancelled", "centre", "None", "None", 1)
    w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=FUTURE_MON, lesson_id=MON).update({"cancellation_kind": "holiday", "converted_from_kind": "centre", "day_off_id": made["dayOff"]["id"], "version": 2})          # OLD DATA, set by hand
    w.db.commit()
    assert accounts(w, members) == [(0, 0, 0)] * 9
    dry = void(w, made, dry=True)
    assert [(x["lessonId"], x["code"]) for x in dry["kept"]] == [(MON, "centre_back")] and dry["restored"] == []
    assert state(row(w, g, FUTURE_MON))[1:4] == ("holiday", made["dayOff"]["id"], "centre")          # the dry run wrote nothing
    done = void(w, made)
    assert [(x["lessonId"], x["code"]) for x in done["kept"]] == [(MON, "centre_back")] and done["summary"] == "Выходной отменён. Остались отменёнными: 1 урок."
    export_answer("day_off_void_old_centre_row_back", done)
    assert state(row(w, g, FUTURE_MON)) == ("cancelled", "centre", "None", "None", 3)
    assert accounts(w, members) == [(50_000, 0, 50_000)] * 9
    assert w.db.query(GroupAttendanceAudit).filter_by(attendance_id=row(w, g, FUTURE_MON).id, action="corrected").count() == 1


# ===================================================================================== FIX1 СФ6 / СФ5: the result of the day off
def test_sf6_the_result_of_the_day_off_has_no_fields_without_a_reader(pg_session, clock):
    """Hand: the result of «Назначить» carries what the screen reads (``cancelled``, ``blocked``, ``converted``, ``keptWaiting``, ``alreadyCancelled``, ``complete``, ``summary``); ``keptCentre``, ``moneyText`` and
    ``payrollText`` stay in the preview."""
    w, g, people, members = world(pg_session, clock)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    made = day_off(w, PAST_MON, FUTURE_MON)
    assert set(made) == {"dayOff", "cancelled", "blocked", "converted", "keptWaiting", "alreadyCancelled", "complete", "summary"}
    assert {"keptCentre", "moneyText", "payrollText", "keptWaiting"} <= set(day_off(w, PAST_MON, FUTURE_MON, dry=True))


# ===================================================================================== the answers for the screens
def test_export_of_the_real_answers_for_the_screens_of_dayoff1(pg_session, clock):
    """The REAL answers for the screens (rule 178): with ``DAYOFF1_ANSWERS_DIR`` set the test writes a file per answer; always it checks that the answers say what the screens show: the plan with ``keptCentre``,
    the waiting cancellations that become holidays and the lessons that are not converted (a one-off), the two variants of ``moneyText``, the result (without ``keptCentre`` / ``moneyText`` / ``payrollText``), the preview with a waiting cancellation of a one-off lesson (``keptWaiting``), the preview with only the remaining ones (an empty
    ``payrollText``), the dry run and the result of the cancellation with the reason «месяц зарплаты закрыт» (and a lesson that is let go)."""
    out = {}

    def dump(name, body):
        out[name] = body
        return body

    w, g, people, members = world(pg_session, clock)
    give_rate(w)
    g2 = second_group(pg_session, w)
    teacher_cancels(w, g)                                                                           # «Г» waits
    teacher_cancels(w, g2, lesson="lesson-mon2", who="owner", cancellationKind="centre")           # «Г2» confirmed
    body = {"dateFrom": PAST_MON, "dateTo": FUTURE_MON, "reason": "Хайит"}
    plan = dump("day_off_preview_kept_converted_cancel_with_money_text", client(w, "owner").post(f"{DAYS}/preview", json=body).json())
    assert [x["groupName"] for x in plan["keptCentre"]] == ["Г2"] and [x["groupName"] for x in plan["convertible"]] == ["Г"] and len(plan["cancellable"]) == 2
    assert plan["moneyText"] == MONEY_BASE + MONEY_KEPT + "."
    dump("day_off_preview_short_money_text", day_off(w, "2026-12-07", dry=True))
    made = dump("day_off_applied", client(w, "owner").post(DAYS, json=body).json())
    assert not {"keptCentre", "moneyText", "payrollText"} & made.keys() and len(made["converted"]) == 1 and made["keptWaiting"] == []
    clock.set("2026-12-02 12:00")
    save_sheet(w)                                                                                   # the month of November of A is closed
    dry = dump("day_off_void_dry_run_period_closed", client(w, "owner").post(f"{DAYS}/{made['dayOff']['id']}/void", params={"dry_run": "true"}).json())
    assert {x["code"] for x in dry["kept"]} == {"period_closed", "not_restorable"}
    done = dump("day_off_void_period_closed", client(w, "owner").post(f"{DAYS}/{made['dayOff']['id']}/void").json())
    assert done["summary"] == "Выходной отменён. Остались отменёнными: 3 урока." and {x["code"] for x in done["kept"]} == {"period_closed", "not_restorable"}
    w2, h, people2, members2 = world(pg_session, clock, recalc=False)
    teacher_cancels(w2, h, who="owner", cancellationKind="centre")
    only = dump("day_off_preview_kept_without_recalculation", day_off(w2, PAST_MON, dry=True))
    assert len(only["keptCentre"]) == 1 and only["title"] == "Новых отмен не будет" and only["payrollText"] == "" and only["moneyText"] == MONEY_BASE + "."
    w3, h3, people3, members3 = world(pg_session, clock)
    makeup3 = waiting_makeup(w3, h3, clock)
    waiting = dump("day_off_preview_kept_waiting_only_remaining", day_off(w3, "2026-11-26", dry=True))
    assert [(x["lessonId"], x["code"]) for x in waiting["keptWaiting"]] == [(makeup3, "one_off_waiting")] and waiting["blocked"] == [] and waiting["payrollText"] == "" and waiting["title"] == "Новых отмен не будет"
    target = os.environ.get("DAYOFF1_ANSWERS_DIR")
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        for name, payload in out.items():
            (Path(target) / f"{name}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
