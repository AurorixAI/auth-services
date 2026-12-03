"""TEACHER-PAYROLL step 2 (PostgreSQL): «Сообщить о неточности» - the lifecycle and the rules П1-П10 on the world of the mock (``tests/payroll_profile_world.py``: November 2026 of Kamol, today Thu 26.11 12:00).  Every
expectation is written by hand BEFORE the run; the test goes by the roads of the product (the teacher posts, the owner reads and closes, the lessons are held through the journal), it never writes a table.

World by hand (teacher ``A`` = Kamol; the unit of Math 7 is 450 000 x 50 % / 12 = 18 750): Math 7 held 04.11 (9 present = 168 750), 06.11, 09.11, 11.11, 13.11, 18.11; Physics 9 on 10.11 (A replaced Li); «Азизов» 05, 12, 19.11 and
the additional lesson of 24.11.  Not in the pay: Math 16.11 (Li held it: ``replaced``), Fri 20.11 (nobody opened it: ``unmarked``), Mon 23.11 (A cancelled it, the centre has not decided: ``cancel_pending``), Wed 25.11 (moved to
27.11: ``moved``).  Li (``B``) has Math 16.11 in his pay (168 750) and Physics 03, 17, 24.11 unmarked, Physics 10.11 ``replaced``."""
import pytest

from tests.lesson_remarks_helpers import MONEY_168, MONTH, OWNER, REMARKS, TEXT, body_of, free_body, lesson_body, lessons_in_pay, money_view, owner_list, profile, refused, remarkable, resolve, send
from tests.lesson_rules_helpers import set_kind
from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, client
from tests.payroll_profile_world import ORG, build_world, day_lesson

pytestmark = [needs_pg, pytest.mark.time_limit(600)]
EXISTS = "По этому уроку замечание уже отправлено и ждёт ответа."
EXISTS_FREE = "Замечание «Урока нет в списке» за этот месяц уже отправлено и ждёт ответа."
WAITS = "Этот урок уже ждёт решения центра — ответ появится здесь."
OLD = "Сообщить о неточности можно за текущий и предыдущий месяц."
NOT_YOURS = "Этого урока нет среди ваших уроков месяца."
LIMIT = "Сегодня уже отправлено 10 замечаний. Попробуйте завтра."


def math(w, day: str, lesson_id: str):
    return (str(w.math.id), day, lesson_id)


def remark_of(p, remark_id):
    (found,) = [r for r in p["remarks"] if r["id"] == remark_id]
    return found


# ================================================================================================================== проверка 1: the lifecycle
def test_the_lifecycle_create_see_close_and_write_again(pg_session, clock):
    """By hand.  A writes about Math 04.11 (in the pay, 168 750): 201, the snapshot «Математика 7» 17:00-18:00, sent 2026-11-26, 9 left of 10.  The lesson of his profile cannot take a second remark (the phrase of the server).
    The owner: A's list has 1 open card with «сейчас в зарплате» 168 750 сум, the line of A in the month has ``open_remarks`` 1, the months with open remarks are [2026-11: 1].  The owner closes with a reply: the card is
    resolved, A reads «Разобрано» with the reply, the counters are 0, the left today stay 9 (a closed remark does not give a place back).  П4: a NEW remark about the same lesson the same day is allowed (the only limit is
    the 10 a day); the next day too."""
    w = build_world(pg_session, clock, "held")
    key = math(w, "2026-11-04", "lesson-wed")
    sent = send(w, "A", body_of(key))
    assert {k: v for k, v in sent.items() if k != "id"} == {"month": "2026-11", "group_id": str(w.math.id), "date": "2026-11-04", "lesson_id": "lesson-wed", "group_name": "Математика 7", "start": "17:00", "end": "18:00",
                                                           "text": TEXT, "status": "open", "sent_on": "2026-11-26", "reply": None, "resolved_on": None}
    p = profile(w)
    assert p["remarks_left_today"] == 9 and [r["id"] for r in p["remarks"]] == [sent["id"]]
    lesson = next(l for g in p["groups"] for l in g["lessons"] if l["date"] == "2026-11-04")
    assert (lesson["can_remark"], lesson["remark_blocked_text"]) == (False, EXISTS)
    listed = owner_list(w, w.A)
    assert (listed["month"], listed["teacher_name"], listed["open_count"]) == ("2026-11", "Камол Эргашев", 1)
    (card,) = listed["items"]
    assert (card["id"], card["author_name"], card["status"], card["text"], card["group_name"], card["start"], card["end"]) == (sent["id"], "Камол Эргашев", "open", TEXT, "Математика 7", "17:00", "18:00")
    assert card["now_in_pay"] == {"in_pay": True, "text": MONEY_168} and card["lesson_link"] == {"group_id": str(w.math.id), "date": "2026-11-04", "lesson_id": "lesson-wed"}
    month = client(w, "owner").get(f"{API}/org/payroll/months/{MONTH}").json()
    assert {t["teacher_name"]: t["open_remarks"] for t in month["teachers"]} == {"Камол Эргашев": 1, "Сергей Ли": 0}
    assert client(w, "owner").get(f"{API}/org/payroll/remark-months").json() == {"items": [{"month": "2026-11", "open": 1}]}
    closed = resolve(w, sent["id"], "Проверили: урок посчитан верно")
    assert (closed["status"], closed["reply"], closed["resolved_on"], closed["text"]) == ("resolved", "Проверили: урок посчитан верно", "2026-11-26", TEXT)
    p = profile(w)
    mine = remark_of(p, sent["id"])
    assert (mine["status"], mine["reply"], mine["resolved_on"]) == ("resolved", "Проверили: урок посчитан верно", "2026-11-26") and p["remarks_left_today"] == 9
    assert owner_list(w, w.A)["open_count"] == 0 and client(w, "owner").get(f"{API}/org/payroll/remark-months").json() == {"items": []}
    month = client(w, "owner").get(f"{API}/org/payroll/months/{MONTH}").json()
    assert {t["teacher_name"]: t["open_remarks"] for t in month["teachers"]} == {"Камол Эргашев": 0, "Сергей Ли": 0}
    again = send(w, "A", body_of(key, text="Всё равно не сходится: девять человек было"))                  # the same lesson, the same day: allowed (П4)
    assert again["id"] != sent["id"] and again["status"] == "open"
    clock.set("2026-11-27 10:00")
    refused(w, "A", body_of(key), 409, "REMARK_EXISTS")                                                         # the second one is open now
    other = send(w, "A", body_of(math(w, "2026-11-06", "lesson-fri")))
    assert other["sent_on"] == "2026-11-27" and profile(w)["remarks_left_today"] == 9                           # a new day: 10 - 1


# ================================================================================================================== П1: the lesson is one of the lessons of the month of THIS teacher
def test_p1_a_foreign_a_future_and_an_invented_lesson_are_not_accepted(pg_session, clock):
    """By hand: Physics 17.11 is Li's (nobody opened it), Math 04.11 is Kamol's: each teacher gets ``REMARK_LESSON_NOT_YOURS`` for the other's lesson; Math 27.11 has not begun (nowhere in the profile); a lesson id nobody has,
    a group of nobody and a group of no centre are refused the same way; a half-given lesson (no date; a date of another month) is ``REMARK_LESSON_INVALID``.  Nothing is written by a refusal."""
    w = build_world(pg_session, clock, "held")
    detail = refused(w, "A", lesson_body(w.physics, "2026-11-17", "lesson-tue"), 422, "REMARK_LESSON_NOT_YOURS")
    assert detail["message"] == NOT_YOURS
    refused(w, "B", lesson_body(w.math, "2026-11-04", "lesson-wed"), 422, "REMARK_LESSON_NOT_YOURS")
    refused(w, "A", lesson_body(w.math, "2026-11-27", "lesson-fri"), 422, "REMARK_LESSON_NOT_YOURS")
    refused(w, "A", lesson_body(w.math, "2026-11-04", "lesson-nobody"), 422, "REMARK_LESSON_NOT_YOURS")
    refused(w, "A", {**lesson_body(w.math, "2026-11-04", "lesson-wed"), "group_id": "00000000-0000-4000-8000-000000000001"}, 422, "REMARK_LESSON_NOT_YOURS")
    refused(w, "A", {"month": MONTH, "group_id": str(w.math.id), "lesson_id": "lesson-wed", "text": TEXT}, 422, "REMARK_LESSON_INVALID")
    refused(w, "A", lesson_body(w.math, "2026-12-01", "lesson-wed"), 422, "REMARK_LESSON_INVALID")
    refused(w, "A", {"month": MONTH, "group_id": str(w.math.id), "date": "2026-11-04", "lesson_id": "  ", "text": TEXT}, 422, "REMARK_LESSON_INVALID")
    assert profile(w)["remarks"] == [] and owner_list(w, w.A)["items"] == []


def test_p1_the_replaced_and_the_replacing_teacher_both_write_and_each_sees_only_his(pg_session, clock):
    """By hand: Math 16.11 - Kamol asked for a substitute, Li held it.  Kamol has it in «Не вошли» (``replaced``), Li in his pay (168 750).  BOTH may write about it (П4 is per author); the owner reads Li's remark under Li with
    the sum of Li's lesson and nothing under Kamol; Kamol's profile has no remark of Li's and the other way round."""
    w = build_world(pg_session, clock, "held")
    key = math(w, "2026-11-16", "lesson-mon")
    a = send(w, "A", body_of(key, text="Меня заменили, а урок в моём расписании"))
    b = send(w, "B", body_of(key, text="Провёл за коллегу, прошу проверить сумму"))
    assert [r["id"] for r in profile(w, "A")["remarks"]] == [a["id"]] and [r["id"] for r in profile(w, "B")["remarks"]] == [b["id"]]
    (card_b,) = owner_list(w, w.B)["items"]
    assert card_b["id"] == b["id"] and card_b["now_in_pay"] == {"in_pay": True, "text": MONEY_168}
    (card_a,) = owner_list(w, w.A)["items"]
    assert card_a["id"] == a["id"] and card_a["now_in_pay"] == {"in_pay": False, "text": "Провёл Ли С."}
    refused(w, "A", body_of(key), 409, "REMARK_EXISTS")
    refused(w, "B", body_of(key), 409, "REMARK_EXISTS")


@pytest.mark.payroll_basis_unset
def test_p1a_a_remark_without_a_lesson_one_open_per_month_and_a_centre_without_the_basis_refuses_it(pg_session, clock):
    """П1а, by hand.  «Урока нет в списке» is accepted with no group, date or lesson id; the second OPEN one of the same month is ``REMARK_EXISTS`` with its own phrase; after the owner closes the first a new one is accepted;
    another month (the previous: October) has its own place.  In a centre that has NOT chosen what it pays for (the profile answers 409 ``PAYROLL_BASIS_REQUIRED``) NO remark is accepted - neither without a lesson nor
    about one: the same code and the same phrase as the profile, nothing is written (review 02.12; before it the remark without a lesson was accepted and its author never saw it)."""
    w = build_world(pg_session, clock, "held")
    first = send(w, "A", free_body())
    assert (first["group_id"], first["date"], first["lesson_id"], first["group_name"], first["start"], first["end"]) == (None, None, None, None, None, None)
    assert refused(w, "A", free_body(text="Ещё одно, другое"), 409, "REMARK_EXISTS")["message"] == EXISTS_FREE
    send(w, "A", free_body(month="2026-10"))
    resolve(w, first["id"])
    second = send(w, "A", free_body(text="Новое замечание без урока"))
    assert second["id"] != first["id"]
    (card_open, card_done) = owner_list(w, w.A)["items"]
    assert (card_open["id"], card_done["id"]) == (second["id"], first["id"]) and card_open["now_in_pay"] is None and card_open["lesson_link"] is None
    bare = build_world(pg_session, clock, None)
    asked = client(bare, "A").get(f"{API}/org/me/payroll/profile", params={"month": MONTH})
    assert asked.status_code == 409
    for body in (free_body(), lesson_body(bare.math, "2026-11-04", "lesson-wed")):
        detail = refused(bare, "A", body, 409, "PAYROLL_BASIS_REQUIRED")
        assert detail == asked.json()["detail"]


def test_p1_a_teacher_without_a_rate_writes_about_a_lesson_and_about_none(pg_session, clock):
    """The month has no sum for a teacher without a rate (the profile has no blocks), but the lessons he HELD are his: Chemistry of ``C`` (Tue 10.11) is held, C has no rate.  The profile: ``no_total_reason`` ``no_rate``, no
    groups, the remarks ARE there.  C writes about the lesson (accepted) and without one (accepted); the owner reads the card with the words of the server «Сумма появится, когда владелец задаст ставку»."""
    from datetime import datetime

    from tests.ops_helpers import new_group, new_slot, new_student

    w = build_world(pg_session, clock, "held")
    group = new_group(pg_session, w.org, w.ids, "GC", "Химия 8", w.C, [new_slot("lesson-tue", 2, "14:00", "15:00", "2026-11-03")])
    kid = new_student(pg_session, w.org, w.ids, "c1", "Тестов", "Тест", group, joined=datetime(2026, 10, 20, 6, 0))
    pg_session.commit()
    day_lesson(w, group, [kid], "2026-11-10", "lesson-tue", who="C", at="15:30")
    clock.set("2026-11-26 12:00")
    p = profile(w, "C")
    assert (p["total"], p["no_total_reason"], p["groups"], p["remarks"], p["remarks_left_today"]) == (None, "no_rate", [], [], 10)
    on_lesson = send(w, "C", lesson_body(group, "2026-11-10", "lesson-tue"))
    free = send(w, "C", free_body(text="У меня не задана ставка"))
    p = profile(w, "C")
    assert {r["id"] for r in p["remarks"]} == {on_lesson["id"], free["id"]} and p["remarks_left_today"] == 8
    cards = {c["id"]: c for c in owner_list(w, w.C)["items"]}
    assert cards[on_lesson["id"]]["now_in_pay"] == {"in_pay": False, "text": "Сумма появится, когда владелец задаст ставку"} and cards[on_lesson["id"]]["group_name"] == "Химия 8"


# ================================================================================================================== П2: the month
def test_p2_only_the_current_and_the_previous_month(pg_session, clock):
    """By hand.  26.11: November (current) and October (previous) are accepted, September is ``REMARK_MONTH_TOO_OLD``, December has not come (``MONTH_INVALID``), «2026-1» is not a month.  15.12: November is the
    PREVIOUS finished month - accepted even about a lesson (the live calculation of an unsaved month: Math 04.11 is in the pay); 05.01.2027: November is two months back - refused, December is the previous - accepted."""
    w = build_world(pg_session, clock, "held")
    send(w, "A", free_body(month="2026-10"))
    assert refused(w, "A", free_body(month="2026-09"), 422, "REMARK_MONTH_TOO_OLD")["message"] == OLD
    refused(w, "A", free_body(month="2026-12"), 422, "MONTH_INVALID")
    refused(w, "A", free_body(month="2026-1"), 422, "MONTH_INVALID")
    clock.set("2026-12-15 10:00")
    sent = send(w, "A", body_of(math(w, "2026-11-04", "lesson-wed")))
    assert sent["month"] == "2026-11" and sent["group_name"] == "Математика 7"
    clock.set("2027-01-05 10:00")
    refused(w, "A", body_of(math(w, "2026-11-06", "lesson-fri")), 422, "REMARK_MONTH_TOO_OLD")
    refused(w, "A", free_body(month="2026-10"), 422, "REMARK_MONTH_TOO_OLD")
    send(w, "A", free_body(month="2026-12"))
    p = profile(w, month="2026-11")                                                                           # an old month: his own remarks are seen (nothing can be written)
    assert [r["id"] for r in p["remarks"]] == [sent["id"]] and p["groups"] == [] and p["remarks_left_today"] == 9


def test_p2_the_edge_of_the_month_the_last_day_and_the_first_day(pg_session, clock):
    """LESSONS 212, by hand.  Mon 30.11 23:30 (the last day): the current month is November, the previous October - a remark about a November lesson and about none in October are accepted, December has not come
    (``MONTH_INVALID``), September is old.  Tue 01.12 00:10 (the first day): the current month is December, the PREVIOUS is November (a lesson of it is accepted: the live calculation of an unsaved month), October is
    now too old; and the day of the limit turns with the month: ten remarks of 30.11 do not count on 01.12."""
    w = build_world(pg_session, clock, "held")
    clock.set("2026-11-30 23:30")
    keys = remarkable(profile(w))
    send(w, "A", body_of(keys[0]))
    send(w, "A", free_body(month="2026-10"))
    refused(w, "A", free_body(month="2026-12"), 422, "MONTH_INVALID")
    refused(w, "A", free_body(month="2026-09"), 422, "REMARK_MONTH_TOO_OLD")
    for k in keys[1:9]:                                                                                       # 2 sent above + 8 = ten
        send(w, "A", body_of(k))
    refused(w, "A", body_of(keys[9]), 429, "REMARK_LIMIT")
    clock.set("2026-12-01 00:10")
    assert profile(w)["remarks_left_today"] == 10 and profile(w, month="2026-12")["remarks_left_today"] == 10
    assert send(w, "A", body_of(keys[9]))["sent_on"] == "2026-12-01"
    refused(w, "A", free_body(month="2026-10"), 422, "REMARK_MONTH_TOO_OLD")
    send(w, "A", free_body(month="2026-12"))


# ================================================================================================================== П3: the lesson that waits for the centre
def test_p3_a_lesson_that_waits_for_the_centre_is_refused_and_is_free_after_the_decision(pg_session, clock):
    """By hand.  Mon 23.11 (A cancelled it, nobody decided) and the additional lesson of 24.11 (held, its money not decided) stand in «Не вошли» with ``can_remark`` false and the phrase «ждёт решения центра»; a remark about
    them is ``REMARK_WAITS_FOR_CENTRE`` (409).  The owner decides «оплатить» - the additional lesson joins the pay (25 000) and the remark is accepted."""
    w = build_world(pg_session, clock, "held", decide_extra=False)
    p = profile(w)
    waiting = {n["lesson_id"]: n for n in p["not_counted"] if n["reason_code"] in ("cancel_pending", "pay_undecided")}
    assert sorted(n["reason_code"] for n in waiting.values()) == ["cancel_pending", "pay_undecided"]
    assert all((n["can_remark"], n["remark_blocked_text"]) == (False, WAITS) for n in waiting.values())
    cancelled = math(w, "2026-11-23", "lesson-mon")
    assert refused(w, "A", body_of(cancelled), 409, "REMARK_WAITS_FOR_CENTRE")["message"] == WAITS
    extra = (str(w.azizov.id), "2026-11-24", w.extra_id)
    refused(w, "A", body_of(extra), 409, "REMARK_WAITS_FOR_CENTRE")
    decided = client(w, "owner").post(f"{ORG}/one-off-lessons/{w.extra_id}/money-decision", json={"decision": "pay"})
    assert decided.status_code == 200, decided.text
    assert extra in lessons_in_pay(profile(w))
    assert send(w, "A", body_of(extra))["date"] == "2026-11-24"


# ================================================================================================================== П5: ten a day
def test_p5_ten_a_day_of_the_centre_refused_attempts_do_not_count_and_the_next_day_starts_at_midnight(pg_session, clock):
    """By hand.  Kamol has 14 lessons to write about (6 + 1 + 4 in the pay, 3 in «Не вошли»: replaced, unmarked, moved).  12:00 - ten remarks (10 distinct lessons): the eleventh is 429 ``REMARK_LIMIT`` with the phrase of the product, and so is the twelfth (a refused try is not a row:
    the profile still has 10, ``remarks_left_today`` 0); the owner closing three does not give a place back.  Li, another author, is not touched.  23:59 of the same day - still the same day (429); 00:00 of 27.11 - the
    day of Tashkent has turned: the eleventh is accepted and 9 are left."""
    w = build_world(pg_session, clock, "held")
    keys = remarkable(profile(w))
    assert len(keys) == 14
    sent = [send(w, "A", body_of(k)) for k in keys[:10]]
    assert profile(w)["remarks_left_today"] == 0
    assert refused(w, "A", body_of(keys[10]), 429, "REMARK_LIMIT")["message"] == LIMIT
    refused(w, "A", free_body(), 429, "REMARK_LIMIT")
    assert len(profile(w)["remarks"]) == 10
    for r in sent[:3]:
        resolve(w, r["id"])
    refused(w, "A", body_of(keys[10]), 429, "REMARK_LIMIT")
    send(w, "B", body_of(math(w, "2026-11-16", "lesson-mon")))
    clock.set("2026-11-26 23:59")
    refused(w, "A", body_of(keys[10]), 429, "REMARK_LIMIT")
    clock.set("2026-11-27 00:00")
    eleventh = send(w, "A", body_of(keys[10]))
    assert eleventh["sent_on"] == "2026-11-27" and profile(w)["remarks_left_today"] == 9


# ================================================================================================================== П6: idempotency
def test_p6_the_same_key_and_body_is_the_same_remark_another_body_is_a_conflict(pg_session, clock):
    """By hand.  Key K, lesson Math 04.11: 201.  The repeat (a lost answer): 200, the SAME remark, ONE row, 9 left.  The same key with another text, another lesson or another author is 409
    ``IDEMPOTENCY_MISMATCH``.  The repeat after the owner closed it is 200 with the stored state (resolved).  At the limit a repeat is still 200 (it is not a new remark).  No key: allowed (each call is a new remark)."""
    w = build_world(pg_session, clock, "held")
    key = "5e1b8c2a-0000-4000-8000-000000000001"
    first = send(w, "A", body_of(math(w, "2026-11-04", "lesson-wed")), key=key)
    again = send(w, "A", body_of(math(w, "2026-11-04", "lesson-wed")), key=key, expect=200)
    assert again == first and len(profile(w)["remarks"]) == 1 and profile(w)["remarks_left_today"] == 9
    refused(w, "A", body_of(math(w, "2026-11-04", "lesson-wed"), text="Другой текст замечания"), 409, "IDEMPOTENCY_MISMATCH", key=key)
    refused(w, "A", body_of(math(w, "2026-11-06", "lesson-fri")), 409, "IDEMPOTENCY_MISMATCH", key=key)
    refused(w, "B", body_of(math(w, "2026-11-16", "lesson-mon")), 409, "IDEMPOTENCY_MISMATCH", key=key)
    assert len(profile(w)["remarks"]) == 1
    resolve(w, first["id"], "Готово")
    closed = send(w, "A", body_of(math(w, "2026-11-04", "lesson-wed")), key=key, expect=200)
    assert (closed["id"], closed["status"], closed["reply"]) == (first["id"], "resolved", "Готово")
    for k in remarkable(profile(w))[1:10]:
        send(w, "A", body_of(k))
    refused(w, "A", free_body(), 429, "REMARK_LIMIT")
    assert send(w, "A", body_of(math(w, "2026-11-04", "lesson-wed")), key=key, expect=200)["id"] == first["id"]
    assert len({send(w, "B", body_of(math(w, "2026-11-16", "lesson-mon")))["id"]}) == 1


# ================================================================================================================== П7: a closed month
def test_p7_a_saved_and_closed_month_does_not_stand_in_the_way(pg_session, clock):
    """By hand.  02.12: the owner saves the November sheet of Kamol (1 150 000 = the 10 lessons in the pay of this world; the additional lesson is not decided) - the month is closed.  The teacher still writes about a lesson of it (it
    is the previous month) and the owner closes the remark; the profile is built from the saved sheet and says so."""
    w = build_world(pg_session, clock, "held", decide_extra=False)
    set_kind(w, w.math, "centre", day="2026-11-23", lesson="lesson-mon")                                      # the centre decides the waiting cancellation: the sheet cannot be saved before
    clock.set("2026-12-02 10:00")
    owner = client(w, "owner")
    calc = owner.post(f"{API}/org/payroll/months/{MONTH}/calculate", json={"teacher_ids": [str(w.A.id)]}).json()
    saved = owner.post(f"{API}/org/payroll/sheets", json={"month": MONTH, "teacher_id": str(w.A.id), "expected_fingerprint": calc["sheets"][0]["source_fingerprint"]})
    assert saved.status_code == 201, saved.text
    p = profile(w)
    assert p["state"] == "saved"
    sent = send(w, "A", body_of(math(w, "2026-11-04", "lesson-wed")))
    (card,) = owner_list(w, w.A)["items"]
    assert card["id"] == sent["id"] and card["now_in_pay"] == {"in_pay": True, "text": MONEY_168}
    assert resolve(w, sent["id"], "Сохранённая зарплата верна")["status"] == "resolved"
    assert remark_of(profile(w), sent["id"])["reply"] == "Сохранённая зарплата верна"


# ================================================================================================================== П8: the owner closes, once
def test_p8_the_second_close_returns_what_is_stored_in_both_orders(pg_session, clock):
    """By hand: two remarks, each closed twice with different replies; the FIRST reply stays in both orders («Да» then «Нет», «Нет» then «Да»), the second answer is the stored remark with the first reply.  Closing without a
    reply keeps no reply; a reply of blanks is no reply; 500 letters are accepted, 501 are ``REMARK_REPLY_INVALID``; an id of nobody is 404."""
    w = build_world(pg_session, clock, "held")
    one = send(w, "A", body_of(math(w, "2026-11-04", "lesson-wed")))
    two = send(w, "A", body_of(math(w, "2026-11-06", "lesson-fri")))
    first, second = resolve(w, one["id"], "Да"), resolve(w, one["id"], "Нет")
    assert (first["reply"], second["reply"], second["status"]) == ("Да", "Да", "resolved") and second["resolved_on"] == first["resolved_on"]
    first, second = resolve(w, two["id"], "Нет"), resolve(w, two["id"], "Да")
    assert (first["reply"], second["reply"]) == ("Нет", "Нет")
    p = profile(w)
    assert {r["id"]: r["reply"] for r in p["remarks"]} == {one["id"]: "Да", two["id"]: "Нет"}
    bare = send(w, "A", body_of(math(w, "2026-11-09", "lesson-mon")))
    assert resolve(w, bare["id"])["reply"] is None
    blank = send(w, "A", body_of(math(w, "2026-11-11", "lesson-wed")))
    assert resolve(w, blank["id"], "   ")["reply"] is None
    long = send(w, "A", body_of(math(w, "2026-11-13", "lesson-fri")))
    assert client(w, "owner").post(f"{OWNER}/{long['id']}/resolve", json={"reply": "я" * 501}).json()["detail"]["code"] == "REMARK_REPLY_INVALID"
    assert owner_list(w, w.A)["items"][0]["status"] == "open"                                                   # nothing was closed by the refusal
    assert resolve(w, long["id"], "я" * 500)["reply"] == "я" * 500
    resolve(w, "00000000-0000-4000-8000-000000000009", None, expect=404)


# ================================================================================================================== П9 / П10
def test_p9_a_removed_author_cannot_come_in_but_the_owner_sees_and_closes_his_remark(pg_session, clock):
    """By hand: teacher ``D`` (no groups) writes a remark without a lesson, then the owner removes him from the centre.  D is refused at the door (profile and remark); the owner still reads D's remark and closes it."""
    w = build_world(pg_session, clock, "held")
    sent = send(w, "D", free_body(text="Я провёл пробный урок вне расписания"))
    removed = client(w, "owner").delete(f"{API}/org/members/{w.ids('member_D')}")
    assert removed.status_code == 200, removed.text
    from fastapi import HTTPException

    from src.auth.dependencies import get_current_active_user_payload

    with pytest.raises(HTTPException) as door:                                                                  # the real door of every route of the teacher (the test client puts an identity in its place)
        get_current_active_user_payload({"sub": str(w.D.id), "org_id": str(w.org.id), "type": "access"}, pg_session)
    assert door.value.status_code == 401
    (card,) = owner_list(w, w.D)["items"]
    assert card["id"] == sent["id"] and card["status"] == "open"
    assert resolve(w, sent["id"], "Принято")["status"] == "resolved"


def test_p10_the_text_is_a_text_and_its_length_is_three_to_five_hundred(pg_session, clock):
    """By hand: «<script>alert(1)</script> & "q"» comes back as it was written (no markup is cut or turned - the screen draws text); spaces around are trimmed; 2 letters, blanks and 501 letters are
    ``REMARK_TEXT_INVALID``; 3 and 500 are accepted."""
    w = build_world(pg_session, clock, "held")
    keys = remarkable(profile(w))
    raw = '<script>alert(1)</script> & "q"'
    assert send(w, "A", body_of(keys[0], text=f"  {raw}  "))["text"] == raw
    for bad in ("ab", "   ", "  ab  ", "я" * 501):
        assert refused(w, "A", body_of(keys[1], text=bad), 422, "REMARK_TEXT_INVALID")["message"] == "Опишите, что не так: от 3 до 500 символов."
    assert send(w, "A", body_of(keys[1], text="abc"))["text"] == "abc"
    assert len(send(w, "A", body_of(keys[2], text="я" * 500))["text"]) == 500


def test_the_author_of_a_remark_with_no_lesson_and_no_sheet_is_in_the_list_of_the_month(pg_session, clock):
    """By hand: teacher ``D`` has no lesson and no sheet in November; he writes a remark about none.  The month of the owner lists him (a row with no sums, no sheet, no lessons, ``open_remarks`` 1); once the owner closes
    the remark the row is gone again."""
    w = build_world(pg_session, clock, "held")
    before = client(w, "owner").get(f"{API}/org/payroll/months/{MONTH}").json()["teachers"]
    assert "D" not in {t["teacher_id"] for t in before} and len(before) == 2
    sent = send(w, "D", free_body())
    rows = {t["teacher_id"]: t for t in client(w, "owner").get(f"{API}/org/payroll/months/{MONTH}").json()["teachers"]}
    row = rows[str(w.D.id)]
    assert (row["open_remarks"], row["lessons_count"], row["sheet"], row["payout"], row["advance_only"], row["member_active"]) == (1, 0, None, None, False, True)
    resolve(w, sent["id"])
    assert str(w.D.id) not in {t["teacher_id"] for t in client(w, "owner").get(f"{API}/org/payroll/months/{MONTH}").json()["teachers"]}


# ================================================================================================================== пересечения (LESSONS 156, 157)
def test_the_remark_survives_the_lesson_being_marked_by_the_teacher(pg_session, clock):
    """By hand.  Fri 20.11 of Math: nobody opened it (``unmarked``, the teacher may mark it: 6 days, the window is 7).  A writes about it; then marks it (nine present, 9 x 18 750 = 168 750): the lesson moves from «Не вошли»
    into the block of Math 7, the remark stays OPEN and is the same row; the owner reads «сейчас в зарплате» 168 750 сум."""
    w = build_world(pg_session, clock, "held")
    key = math(w, "2026-11-20", "lesson-fri")
    assert key in remarkable(profile(w)) and key not in lessons_in_pay(profile(w))
    sent = send(w, "A", body_of(key))
    (card,) = owner_list(w, w.A)["items"]
    assert card["now_in_pay"] == {"in_pay": False, "text": "Без отметки"}
    day_lesson(w, w.math, w.people, "2026-11-20", "lesson-fri", at="18:30")
    clock.set("2026-11-26 12:00")
    p = profile(w)
    assert key in lessons_in_pay(p) and [r["id"] for r in p["remarks"]] == [sent["id"]] and p["remarks"][0]["status"] == "open"
    lesson = next(l for g in p["groups"] for l in g["lessons"] if l["date"] == "2026-11-20")
    assert (lesson["amount"], lesson["can_remark"], lesson["remark_blocked_text"]) == (168_750, False, EXISTS)
    (card,) = owner_list(w, w.A)["items"]
    assert card["id"] == sent["id"] and card["now_in_pay"] == {"in_pay": True, "text": MONEY_168}


def test_the_remark_stays_when_the_owner_cancels_the_lesson(pg_session, clock):
    """By hand.  A writes about the unmarked Fri 20.11; the owner cancels the lesson («по вине центра»): it stands in «Не вошли» with the new reason, the remark is the same open row, the owner reads the new words."""
    w = build_world(pg_session, clock, "held")
    key = math(w, "2026-11-20", "lesson-fri")
    sent = send(w, "A", body_of(key))
    r = client(w, "owner").post(f"{API}/org/groups/{w.math.id}/attendance/reconcile/cancel", json={"lessonDate": "2026-11-20", "lessonId": "lesson-fri", "cancellationReason": "Центр закрыт", "cancellationKind": "centre"})
    assert r.status_code == 200, r.text
    p = profile(w)
    item = next(n for n in p["not_counted"] if n["date"] == "2026-11-20")
    assert item["reason_code"] != "unmarked" and [x["id"] for x in p["remarks"]] == [sent["id"]] and p["remarks"][0]["status"] == "open"
    (card,) = owner_list(w, w.A)["items"]
    assert card["now_in_pay"] == {"in_pay": False, "text": item["reason_text"]} and card["status"] == "open"


def test_the_remark_stays_when_the_lesson_changes_hands_and_when_it_leaves_the_profile(pg_session, clock):
    """By hand.  A writes about the unmarked Fri 20.11 of Math.  (1) The owner gives THAT lesson to Li: it stays Kamol's by the schedule but another leads it - «Не вошли», ``replaced``, «Урок ведёт Ли С.»; the remark is the
    same open row and the owner reads the new words.  (2) 05.01.2027: November is two months back - the profile has no blocks and no «Не вошли», the lesson is nowhere: his remark stays in ``remarks`` with the snapshot
    (the name of the group, the time), the owner reads it with the words «урока сейчас нет в расчёте месяца» and the link to the journal."""
    w = build_world(pg_session, clock, "held")
    key = math(w, "2026-11-20", "lesson-fri")
    sent = send(w, "A", body_of(key))
    r = client(w, "owner").put(f"{API}/org/groups/{w.math.id}/lesson-teacher", json={"lessonDate": "2026-11-20", "lessonId": "lesson-fri", "teacherId": str(w.B.id), "reason": "Болезнь"})
    assert r.status_code == 200, r.text
    item = next(n for n in profile(w)["not_counted"] if n["date"] == "2026-11-20")
    assert (item["reason_code"], item["reason_text"]) == ("replaced", "Урок ведёт Ли С.")
    (card,) = owner_list(w, w.A)["items"]
    assert (card["id"], card["status"], card["now_in_pay"]) == (sent["id"], "open", {"in_pay": False, "text": "Урок ведёт Ли С."})
    clock.set("2027-01-05 10:00")
    p = profile(w)
    assert (p["groups"], p["not_counted"]) == ([], None)
    assert (p["remarks"][0]["id"], p["remarks"][0]["group_name"], p["remarks"][0]["start"], p["remarks"][0]["end"], p["remarks"][0]["status"]) == (sent["id"], "Математика 7", "17:00", "18:00", "open")
    (card,) = owner_list(w, w.A)["items"]
    assert card["now_in_pay"] == {"in_pay": None, "text": "урока сейчас нет в расчёте месяца"} and card["lesson_link"]["date"] == "2026-11-20" and card["group_name"] == "Математика 7"
    assert resolve(w, sent["id"], "Старый месяц, ответ записан")["status"] == "resolved"


def test_the_snapshot_stays_when_the_group_goes_to_the_archive(pg_session, clock):
    """By hand.  A writes about the held lesson of the individual group «Азизов» (Thu 05.11, 25 000); the group is archived (its held lessons stay held).  The remark names the group as it was, the teacher and the
    owner both read it; nothing of the remark depends on the group being alive."""
    w = build_world(pg_session, clock, "held")
    key = (str(w.azizov.id), "2026-11-05", "lesson-thu")
    sent = send(w, "A", body_of(key))
    from tests.pg_world import leave_group

    clock.set("2026-11-26 12:30")
    leave_group(w.db, w.org.id, w.azizov.id, w.aziz.id, w.owner.id)
    mine = [x for x in client(w, "owner").get(f"{API}/org/students/{w.aziz.id}/memberships").json() if x["group_id"] == str(w.azizov.id)]
    if mine and mine[0]["advance"]:                       # TRANSFER-PRORATION: the lesson of 26.11 16:00 began AFTER the leaving (12:30): he does not pay it, his advance is returned (an advance blocks the archive of the group)
        r = client(w, "owner").post(f"{API}/org/memberships/{mine[0]['membership_id']}/refunds", json={"amount": mine[0]["advance"], "method": "cash", "reason": "ушёл из группы"})
        assert r.status_code == 201, r.text
    r = client(w, "owner").post(f"{API}/org/groups/{w.azizov.id}/archive", json={"missedLessonsAction": "cancel", "reason": "Закрыта"})
    assert r.status_code == 200, r.text
    (mine,) = profile(w)["remarks"]
    assert (mine["id"], mine["group_name"], mine["start"], mine["end"], mine["date"]) == (sent["id"], "Азизов", "16:00", "17:00", "2026-11-05")
    (card,) = owner_list(w, w.A)["items"]
    assert (card["group_name"], card["start"], card["end"], card["status"]) == ("Азизов", "16:00", "17:00", "open")
    assert resolve(w, sent["id"], "Группа закрыта, урок оплачен")["status"] == "resolved"


def test_the_numbers_of_the_money_are_the_same_before_and_after_a_remark_and_its_close(pg_session, clock):
    """Проверка 4, by hand: a remark neither pays nor changes a lesson.  The profile (without the fields of step 2) and the preview of the owner's calculation are the same numbers before the remarks, with
    three open ones, and after the owner closed them: Kamol 1 150 000 (10 lessons), the month of the owner the same."""
    w = build_world(pg_session, clock, "held", decide_extra=False)
    owner = client(w, "owner")

    def numbers():
        calc = owner.post(f"{API}/org/payroll/months/{MONTH}/calculate", json={"teacher_ids": [str(w.A.id), str(w.B.id)]}).json()
        month = owner.get(f"{API}/org/payroll/months/{MONTH}").json()
        return money_view(profile(w)), money_view(profile(w, "B")), [(s.get("teacher_id"), s.get("total_amount")) for s in calc["sheets"]], \
            [(t["teacher_id"], t["lessons_count"], t["sheet"]) for t in month["teachers"]]

    before = numbers()
    assert before[0]["total"] == 1_150_000 and before[1]["total"] == 168_750
    sent = [send(w, "A", body_of(math(w, "2026-11-04", "lesson-wed"))), send(w, "A", body_of(math(w, "2026-11-20", "lesson-fri"))), send(w, "B", body_of(math(w, "2026-11-16", "lesson-mon")))]
    assert numbers() == before
    for r in sent:
        resolve(w, r["id"], "Разобрано")
    assert numbers() == before
