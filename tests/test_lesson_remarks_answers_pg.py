"""TEACHER-PAYROLL step 2 (PostgreSQL): the ANSWERS of the remarks - the white list of what the teacher reads, who may call which of the five routes (every role and a foreign centre), a foreign id is a 404, and the cost in
queries (the profile +1, the month of the owner +1, the list of the owner does not grow with the remarks).

By hand.  The routes: ``POST /org/me/payroll/remarks`` and ``GET /org/me/payroll/profile`` - the role «преподаватель» only; ``GET /org/payroll/remarks``, ``POST /org/payroll/remarks/{id}/resolve`` and
``GET /org/payroll/remark-months`` - the OWNER only (an administrator is refused even with the money right, like every payroll page).  Expectation per role: owner / admin on the teacher's routes 403; teacher / admin and a
foreign admin on the owner's routes 403; the owner of ANOTHER centre: the list of a teacher of ours is 404 (not a teacher of his centre), the resolve of our remark is 404 and the remark stays open, the months he sees are his own."""
import json

import pytest

from tests.lesson_remarks_helpers import OWNER, PROFILE, REMARKS, TEXT, body_of, free_body, lesson_body, owner_list, profile, refused, remarkable, resolve, send
from tests.ops_helpers import clock, grant_money_right, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, client
from tests.payroll_profile_world import build_world
from tests.pg_world import make_client
from tests.test_my_payroll_profile_pg import QUERIES_WITH_A_MOVE, count_statements

pytestmark = [needs_pg, pytest.mark.time_limit(600)]
REMARK_KEYS = {"id", "month", "group_id", "date", "lesson_id", "group_name", "start", "end", "text", "status", "sent_on", "reply", "resolved_on"}
MONTH_LIST_QUERIES = 61                              # the list of the month of the owner: 52 before step 2 (measured on 7542c6e, a warm call) + 1 aggregate of the open remarks of the month
# R6 (ALGO-103): 60 -> 61 and the profile 75 -> 76: +1, ONE read of the requests that moved a lesson (``moved_one_off_keys``, the ledger loader: ``_moved_copies``).  Why: the world's group opened on 04.11, so November is the month of the opening - the cell is counted by LESSONS
# (price x the lessons from the first one / the lessons of the month, rule 15.1) and the ledger reads the lessons of the group to count them (it counted nothing before: a whole month).  One read per loader and per page, not per student; the same for 0 and for 6 remarks
# LEDGER-FREEZE Г1: 53 -> 60 (+7; the same with 0 and with 6 remarks, and the same for any size of the centre): the composition of a period (journal of the slots written, journal of the stops, the schedule one-offs and
# overrides of the loader: 4 reads), the decisions of the new series (payroll + students: 2 reads), the requests that moved the lessons of the held world (the copy of a move stands for its lesson: 1 read).


def foreign(w, role: str):
    """The staff member of ANOTHER centre in ``role`` (the claims of the token are what the door of a route reads here)."""
    return make_client(w, user=w.foreign_admin, org="other", org_role=role, role=role)


# ================================================================================================================== the white list
def test_the_answer_to_the_teacher_is_a_white_list_the_reply_is_in_it_the_name_of_the_closer_is_not(pg_session, clock):
    """By hand: the remark of the teacher has exactly the 13 keys of the spec; after the owner (Валиев Рустам, the id of whom is known) closes it with a reply, the profile, the answer of the create and the replay
    carry the REPLY and not a trace of the one who closed it (no name, no id, no ``resolved_by``, no author, no centre, no key of idempotency, no owner's keys)."""
    w = build_world(pg_session, clock, "held")
    key = "5e1b8c2a-0000-4000-8000-000000000042"
    sent = send(w, "A", body_of(remarkable(profile(w))[0]), key=key)
    assert set(sent) == REMARK_KEYS
    resolve(w, sent["id"], "Ответ владельца: проверили, всё верно")
    p = profile(w)
    (mine,) = p["remarks"]
    assert set(mine) == REMARK_KEYS and mine["reply"] == "Ответ владельца: проверили, всё верно" and mine["resolved_on"] == "2026-11-26"
    replay = send(w, "A", body_of(remarkable(profile(w))[0]), key=key, expect=200)
    assert set(replay) == REMARK_KEYS and replay["reply"] == mine["reply"]
    seen = json.dumps([p, replay], ensure_ascii=False)
    for word in ("Валиев", "Рустам", str(w.owner.id), "resolved_by", "author", "org_id", "idempotency", "resolved_name", "closed_by", str(w.org.id), key):
        assert word not in seen, word
    assert set(p["groups"][0]) >= {"group_id", "name", "lessons"} and all("can_remark" in l and "remark_blocked_text" in l for g in p["groups"] for l in g["lessons"])


def test_the_card_of_the_owner_has_the_author_and_the_link_and_no_internal_keys(pg_session, clock):
    w = build_world(pg_session, clock, "held")
    sent = send(w, "A", body_of(remarkable(profile(w))[0]))
    (card,) = owner_list(w, w.A)["items"]
    assert set(card) == REMARK_KEYS | {"author_id", "author_name", "now_in_pay", "lesson_link"}
    assert set(card["now_in_pay"]) == {"in_pay", "text"} and set(card["lesson_link"]) == {"group_id", "date", "lesson_id"} and card["author_id"] == str(w.A.id)
    seen = json.dumps(card, ensure_ascii=False)
    for word in ("org_id", "idempotency", "resolved_by", "created_at"):
        assert word not in seen, word
    assert resolve(w, sent["id"], "ok!")["id"] == sent["id"]


# ================================================================================================================== every role, every route, a foreign centre
def test_the_teacher_routes_are_for_a_teacher_only_and_a_foreign_centre_gets_nothing_of_ours(pg_session, clock):
    """Owner and administrator: 403 on both teacher routes (the profile and the create), with or without the money right.  A teacher of ANOTHER centre posting the id of OUR lesson: 422 ``REMARK_LESSON_NOT_YOURS``
    and no row of ours changes; his profile lists none of our remarks."""
    w = build_world(pg_session, clock, "held")
    mine = send(w, "A", body_of(remarkable(profile(w))[0]))
    grant_money_right(w)
    for who in ("owner", "admin"):
        assert client(w, who).get(PROFILE, params={"month": "2026-11"}).status_code == 403, who
        assert client(w, who).post(REMARKS, json=free_body()).status_code == 403, who
    outsider = foreign(w, "teacher")
    taken = outsider.post(REMARKS, json=lesson_body(w.math, "2026-11-04", "lesson-wed"))
    assert taken.status_code == 422 and taken.json()["detail"]["code"] == "REMARK_LESSON_NOT_YOURS", taken.text
    assert outsider.post(REMARKS, json=free_body(text="Замечание чужого центра")).status_code == 201           # his own centre's remark: it is HIS, not ours
    seen = outsider.get(PROFILE, params={"month": "2026-11"})
    assert seen.status_code in (200, 409) and mine["id"] not in seen.text
    assert [r["id"] for r in profile(w)["remarks"]] == [mine["id"]] and owner_list(w, w.A)["open_count"] == 1


def test_the_owner_routes_are_for_the_owner_only_and_a_foreign_id_is_a_404(pg_session, clock):
    """Teacher (the author too), administrator (with the money right too) and the foreign administrator: 403 on the list, the close and the months.  The owner of another centre: the list of OUR teacher is 404, the
    close of OUR remark is 404 and the remark stays open, the months are his own (none).  An id of nobody is 404 for our owner as well."""
    w = build_world(pg_session, clock, "held")
    mine = send(w, "A", body_of(remarkable(profile(w))[0]))
    grant_money_right(w)
    params = {"month": "2026-11", "teacher_id": str(w.A.id)}
    for who in ("A", "B", "admin"):
        c = client(w, who)
        assert c.get(OWNER, params=params).status_code == 403, who
        assert c.post(f"{OWNER}/{mine['id']}/resolve", json={"reply": "Сам себе"}).status_code == 403, who
        assert c.get(f"{API}/org/payroll/remark-months").status_code == 403, who
    outsider_admin = foreign(w, "admin")
    assert outsider_admin.get(OWNER, params=params).status_code == 403 and outsider_admin.post(f"{OWNER}/{mine['id']}/resolve", json={}).status_code == 403
    boss = foreign(w, "owner")
    assert boss.get(OWNER, params=params).status_code == 404
    assert boss.post(f"{OWNER}/{mine['id']}/resolve", json={"reply": "Чужой"}).status_code == 404
    assert boss.post(f"{OWNER}/00000000-0000-4000-8000-0000000000ff/resolve", json={}).status_code == 404
    assert boss.get(f"{API}/org/payroll/remark-months").json() == {"items": []}
    assert client(w, "owner").get(f"{API}/org/payroll/remark-months").json() == {"items": [{"month": "2026-11", "open": 1}]}
    assert owner_list(w, w.A)["open_count"] == 1 and profile(w)["remarks"][0]["status"] == "open"            # nothing was closed by a refusal
    resolve(w, "00000000-0000-4000-8000-0000000000ff", None, expect=404)
    assert client(w, "owner").get(OWNER, params={"month": "2026-11", "teacher_id": "00000000-0000-4000-8000-0000000000ee"}).status_code == 404   # not a person of the centre
    assert client(w, "owner").get(OWNER, params={"month": "2026-13", "teacher_id": str(w.A.id)}).status_code == 422
    assert client(w, "owner").get(OWNER, params={"month": "2026-11"}).status_code == 422                       # the teacher is required: no N builds of profiles on one request


def test_a_teacher_sees_only_his_own_remarks_and_the_owner_reads_the_one_who_wrote(pg_session, clock):
    """By hand: A and B each write one; A's profile has A's only, B's has B's only; the owner's list of A has A's, of B has B's; the month of the owner counts 1 and 1."""
    w = build_world(pg_session, clock, "held")
    a = send(w, "A", free_body(text="Замечание Камола"))
    b = send(w, "B", free_body(text="Замечание Сергея"))
    assert [r["id"] for r in profile(w, "A")["remarks"]] == [a["id"]] and [r["id"] for r in profile(w, "B")["remarks"]] == [b["id"]]
    assert [c["id"] for c in owner_list(w, w.A)["items"]] == [a["id"]] and [c["id"] for c in owner_list(w, w.B)["items"]] == [b["id"]]
    month = client(w, "owner").get(f"{API}/org/payroll/months/2026-11").json()
    assert {t["teacher_name"]: t["open_remarks"] for t in month["teachers"]} == {"Камол Эргашев": 1, "Сергей Ли": 1}
    assert client(w, "owner").get(f"{API}/org/payroll/remark-months").json() == {"items": [{"month": "2026-11", "open": 2}]}


def test_the_months_with_open_remarks_are_listed_oldest_first_with_their_number(pg_session, clock):
    """By hand: A: two in November (one about a lesson, one about none: they are two open remarks of two kinds) and one in October; B: one in November.  The signal: [2026-10: 1, 2026-11: 3]; the owner closes
    one of November: [2026-10: 1, 2026-11: 2]."""
    w = build_world(pg_session, clock, "held")
    keys = remarkable(profile(w))
    first = send(w, "A", body_of(keys[0]))
    send(w, "A", free_body())
    send(w, "A", free_body(month="2026-10"))
    send(w, "B", free_body(text="Замечание Сергея"))
    assert client(w, "owner").get(f"{API}/org/payroll/remark-months").json() == {"items": [{"month": "2026-10", "open": 1}, {"month": "2026-11", "open": 3}]}
    resolve(w, first["id"])
    assert client(w, "owner").get(f"{API}/org/payroll/remark-months").json() == {"items": [{"month": "2026-10", "open": 1}, {"month": "2026-11", "open": 2}]}
    assert owner_list(w, w.A, month="2026-10")["open_count"] == 1


# ================================================================================================================== the cost in queries (LESSONS 72: bounded)
def test_the_profile_costs_one_query_more_and_not_one_more_with_remarks(pg_session, clock):
    """The profile of step 1 was 66 statements (the pinned number of ``test_my_payroll_profile_pg``); step 2 adds ONE (the own remarks of the month and the count of the day are one query): 67, the same with 0
    and with 6 remarks."""
    w = build_world(pg_session, clock, "held")
    ask = lambda: client(w, "A").get(PROFILE, params={"month": "2026-11"})
    ask()
    none = count_statements(w, ask)[1]
    for k in remarkable(profile(w))[:6]:
        send(w, "A", body_of(k))
    ask()                                                                                                     # a write ends the transaction of the shared session: the first read after it re-reads one cached row of the sheets (not the remarks), so the measure is of the second
    six = count_statements(w, ask)[1]
    assert len(none) == len(six) == QUERIES_WITH_A_MOVE + 1 == 76, (len(none), len(six))          # the world has a moved lesson (the numbers are named in ``test_my_payroll_profile_pg``): 74 + 1 (T5, 09.12: + the way of the centre for the words of the unit)


def test_the_month_of_the_owner_costs_one_aggregate_more_and_not_one_more_with_remarks(pg_session, clock):
    """The list of the month: 52 statements before step 2 (measured on the head of step 1, a warm call), 53 now - the aggregate of the open remarks of the month; the same with remarks of two authors, one of
    them with no lesson and no sheet (a listed row of his own costs nothing more)."""
    w = build_world(pg_session, clock, "held")
    owner = client(w, "owner")
    ask = lambda: owner.get(f"{API}/org/payroll/months/2026-11")
    ask()
    none = count_statements(w, ask)[1]
    for k in remarkable(profile(w))[:4]:
        send(w, "A", body_of(k))
    send(w, "B", free_body(text="Замечание Сергея"))
    send(w, "D", free_body(text="Замечание без урока"))
    ask()                                                                                                     # warm again after the writes (see the profile test)
    many = count_statements(w, ask)[1]
    assert len(none) == len(many) == MONTH_LIST_QUERIES, (len(none), len(many))


def test_the_list_of_one_teacher_for_the_owner_is_bounded(pg_session, clock):
    """The list of a teacher's remarks builds the month of the teacher ONCE, for any number of remarks: 1 remark and 8 remarks (lessons of three groups) cost the same number of statements; without a lesson-bound
    remark no month is built at all (a few statements)."""
    w = build_world(pg_session, clock, "held")
    owner = client(w, "owner")
    params = {"month": "2026-11", "teacher_id": str(w.A.id)}
    ask = lambda: owner.get(OWNER, params=params)
    ask()
    empty = count_statements(w, ask)[1]
    send(w, "A", free_body())
    ask()
    free_only = count_statements(w, ask)[1]
    keys = remarkable(profile(w))
    send(w, "A", body_of(keys[0]))
    ask()
    one = count_statements(w, ask)[1]
    for k in keys[1:8]:
        send(w, "A", body_of(k))
    ask()
    eight = count_statements(w, ask)[1]
    assert len(empty) == len(free_only) <= 6 and len(one) == len(eight) <= 80, (len(empty), len(free_only), len(one), len(eight))       # 2-5 statements while no remark is about a lesson, 66-69 with one (the month of the teacher is built ONCE, for one remark or for eight; the exact number depends on what the session has cached)
    assert len(one) - len(empty) >= 40, (len(empty), len(one))                                                  # the month IS built when a remark is about a lesson (the check is not vacuous)
