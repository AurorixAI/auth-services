"""TEACHER-PAYROLL В (PostgreSQL): the PROFILE of a month of a teacher, ``GET /auth/org/me/payroll/profile``, on the world of the mock (``tests/payroll_profile_world.py``: the day-by-day November of Kamol,
the numbers by hand are in its docstring).  Every expectation is counted by hand BEFORE the run and written in the test (the unit of the calculation 450 000 x 50 % / 12 = 18 750, and so on).

Not here: the crossings of the packs (``test_my_payroll_profile_cross_pg.py``), the pure functions (``test_my_payroll_profile_units.py``)."""
import json
import re

import pytest

from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, client
from tests.payroll_profile_world import NAMES, PHYSICS, build_world

NBSP = "\u00a0"
pytestmark = [needs_pg, pytest.mark.time_limit(600)]
PROFILE = f"{API}/org/me/payroll/profile"
LIST = f"{API}/org/me/payroll"
MONTH = {"month": "2026-11"}


def profile(w, who="A", month="2026-11", expect=200):
    r = client(w, who).get(PROFILE, params={"month": month})
    assert r.status_code == expect, r.text
    return r.json()


def keys_of(value, found=None):
    found = set() if found is None else found
    if isinstance(value, dict):
        for k, v in value.items():
            found.add(k)
            keys_of(v, found)
    elif isinstance(value, list):
        for v in value:
            keys_of(v, found)
    return found


def lessons_of(p):
    return [(g["name"], l) for g in p["groups"] for l in g["lessons"]]


def check_invariants(p):
    """The invariants of the answer: the lessons of a block add up to its total, the blocks to the total, the lessons of a block are the number in it, and ``present + sum(+) - sum(-) = counted`` of every lesson."""
    assert sum(g["total"] for g in p["groups"]) == p["total"]
    for g in p["groups"]:
        assert sum(l["amount"] for l in g["lessons"]) == g["total"], g["name"]
        assert g["lessons_count"] == len(g["lessons"]) and g["attended"] == sum(l["present"] for l in g["lessons"]) and g["roster"] == sum(l["roster"] for l in g["lessons"])
        for l in g["lessons"]:
            plus = sum(e["count"] for e in l["extra"] if e["kind"] in ("unexcused", "excuse_pending"))
            minus = sum(e["count"] for e in l["extra"] if e["kind"] in ("unpaid", "not_in_calc"))
            assert l["present"] + plus - minus == l["counted"], (g["name"], l)
    assert p["lessons_in_pay"] == sum(g["lessons_count"] for g in p["groups"])


# ================================================================================================================== the world of the mock
def test_the_world_of_the_mock_gives_the_numbers_of_the_mock(pg_session, clock):
    """By hand (the table of the docstring of the world): Math 7 = 52 places x 18 750 = 975 000 (6 lessons, 54 places, 50 present), «Азизов» = 4 x 25 000 = 100 000 (4 places, 3 present),
    «Физика 9» = 5 x 20 000 = 100 000 (5 of 5, Kamol replaced Li); 1 175 000, 11 lessons; four lessons are not in the pay: 16.11 Li held it, 20.11 nobody opened it, 23.11 the cancellation waits,
    25.11 moved to 27.11; the sum can still change by three things (one lesson without a mark, one waiting cancellation, one waiting excuse)."""
    w = build_world(pg_session, clock, "held")
    p = profile(w)
    assert (p["month"], p["title"], p["state"], p["preliminary"], p["pay_basis"]) == ("2026-11", "Ноябрь 2026", "going", True, "held")
    assert p["text"] == "Предварительно: сумма может измениться до сохранения зарплаты"
    assert p["rule_text"] == "В расчёт идут все ученики группы на дату урока, кроме пропусков по уважительной причине, подтверждённых центром."
    assert (p["total"], p["no_total_reason"], p["lessons_held"], p["lessons_in_pay"], p["not_counted_count"]) == (1_175_000, None, 11, 11, 4)
    assert (p["paid"], p["balance"], p["advance_taken"], p["payouts"]) == (None, None, None, [])               # Р4: no sheet, no payout numbers
    assert [(g["name"], g["total"], g["lessons_count"], g["attended"], g["roster"], g["kind"], g["substitution"]) for g in p["groups"]] == [
        ("Математика 7", 975_000, 6, 50, 54, "group", False), ("Азизов", 100_000, 4, 3, 4, "individual", False), ("Физика 9", 100_000, 1, 5, 5, "group", True)]
    assert [{k: v for k, v in g["unit"].items() if k != "hint"} for g in p["groups"]] == [{"label": "За ученика на уроке", "min": 18_750, "max": 18_750}, {"label": "За урок", "min": 25_000, "max": 25_000},
                                                                                        {"label": "За ученика на уроке", "min": 20_000, "max": 20_000}]
    # ALGO-64 С7 / П7: the «?» of the unit (the calendar centre, the price of the student by default: «Цена ученика за месяц ÷ N уроков × ваш процент», N - the lessons of the period of pay, 12 here, or the mixed words)
    assert {g["unit"]["hint"] for g in p["groups"]} <= {f"Цена ученика за месяц ÷ 12{NBSP}уроков × ваш процент", "Цена ученика за месяц ÷ число уроков в периоде оплаты × ваш процент"}
    math = {l["date"]: l for l in p["groups"][0]["lessons"]}
    assert list(math) == ["2026-11-04", "2026-11-06", "2026-11-09", "2026-11-11", "2026-11-13", "2026-11-18"]
    assert math["2026-11-06"] == {"date": "2026-11-06", "start": "17:00", "end": "18:00", "lesson_id": "lesson-fri", "one_off": False, "present": 8, "roster": 9, "counted": 9,
                                   "extra": [{"kind": "unexcused", "count": 1}], "amount": 168_750, "can_remark": True, "remark_blocked_text": None}          # 8 present + 1 absent without a reason = 9 x 18 750
    assert (math["2026-11-09"]["present"], math["2026-11-09"]["counted"], math["2026-11-09"]["extra"], math["2026-11-09"]["amount"]) == (7, 8, [{"kind": "excuse_pending", "count": 1}], 150_000)
    assert (math["2026-11-18"]["present"], math["2026-11-18"]["counted"], math["2026-11-18"]["extra"], math["2026-11-18"]["amount"]) == (8, 8, [], 150_000)        # a confirmed excuse: out of both
    assert (math["2026-11-04"]["present"], math["2026-11-04"]["counted"], math["2026-11-04"]["extra"]) == (9, 9, [])
    azizov = {l["date"]: l for l in p["groups"][1]["lessons"]}
    assert azizov["2026-11-12"]["extra"] == [{"kind": "unexcused", "count": 1}] and azizov["2026-11-12"]["amount"] == 25_000 and azizov["2026-11-12"]["present"] == 0
    assert [(d, l["one_off"]) for d, l in azizov.items()] == [("2026-11-05", False), ("2026-11-12", False), ("2026-11-19", False), ("2026-11-24", True)]       # the additional lesson, paid by the owner
    assert p["groups"][2]["lessons"][0]["date"] == "2026-11-10" and p["groups"][2]["lessons"][0]["amount"] == 100_000
    assert [(i["date"], i["reason_code"], i["reason_text"], i["next_text"], i["can_mark"], i["group_name"]) for i in p["not_counted"]] == [
        ("2026-11-16", "replaced", "Провёл Ли С.", "урок в его зарплате", False, "Математика 7"),
        ("2026-11-20", "unmarked", "Без отметки", None, True, "Математика 7"),
        ("2026-11-23", "cancel_pending", "Отменён: Отключили свет", "ждёт подтверждения центра", False, "Математика 7"),
        ("2026-11-25", "moved", "Перенесён на 27.11", None, False, "Математика 7")]
    assert p["note"] == "Сумма может измениться: 1 урок без отметки, 1 отменённый урок ждёт подтверждения центра, 1 пропуск ждёт решения."
    check_invariants(p)
    # the owner sees the very same sum in «Рассчитать» (LESSONS 104)
    calc = client(w, "owner").post(f"{API}/org/payroll/months/2026-11/calculate", json={"teacher_ids": [str(w.A.id)]}).json()["sheets"][0]
    assert calc["total_amount"] == p["total"] and sorted((g["group_name"], g["total_amount"]) for g in calc["groups"]) == sorted((g["name"], g["total"]) for g in p["groups"])
    # the list of months says the same numbers with the same words (LESSONS 104: one function)
    row = {m["month"]: m for m in client(w, "A").get(f"{LIST}/months").json()["items"]}["2026-11"]
    assert (row["state"], row["preliminary"], row["text"], row["total"], row["lessons_held"], row["lessons_in_pay"]) == (
        p["state"], p["preliminary"], p["text"], p["total"], p["lessons_held"], p["lessons_in_pay"])
    assert "lessons_counted" not in row and "lessons_counted" not in p                                       # C-3: the old name is gone from the list and from the profile


def test_the_same_world_by_paid_lessons_loses_the_lesson_nobody_paid_for(pg_session, clock):
    """By hand: the first student of Math 7 paid 210 000.  The group opened on Wed 04.11, so November is by lessons (ALGO-103): 12 of 13 = 415 000, a lesson 34 583, 210 000 = 6 lessons (04 06 09 11 13 16.11); the lesson of 18.11 is not paid.  Was 255 000 = 17 days of a whole month at 15 000 (a calendar payment covers a PREFIX of
    days: one unpaid lesson of a student is always the last of his lessons - the mock's «неоплаченный 06.11» cannot be made by the roads of the product).  The lesson of 18.11: 8 present, a confirmed
    excuse out, he is not paid: counted 7 = 8 - 1, 7 x 18 750 = 131 250 (before 150 000).  Math 975 000 - 18 750 = 956 250; the month 1 156 250."""
    w = build_world(pg_session, clock, "paid", unpaid_tail=True)
    p = profile(w)
    assert p["pay_basis"] == "paid" and p["total"] == 1_156_250 and p["lessons_in_pay"] == 11
    assert p["rule_text"] == "В расчёт идут все ученики группы на дату урока, кроме пропусков по уважительной причине, подтверждённых центром, и кроме уроков, которые ученик ещё не оплатил."
    assert [(g["name"], g["total"]) for g in p["groups"]] == [("Математика 7", 956_250), ("Азизов", 100_000), ("Физика 9", 100_000)]
    last = p["groups"][0]["lessons"][-1]
    assert (last["date"], last["present"], last["counted"], last["extra"], last["amount"]) == ("2026-11-18", 8, 7, [{"kind": "unpaid", "count": 1}], 131_250)
    assert p["note"] == "Сумма может измениться: 1 урок без отметки, 1 отменённый урок ждёт подтверждения центра, 1 пропуск ждёт решения, зависит от оплат учеников."        # the basis «по оплаченным» ends with its own words
    check_invariants(p)


# ================================================================================================================== every lesson in exactly one place
def keys_in_answer(p):
    placed = [(g["name"], l["date"]) for g in p["groups"] for l in g["lessons"]] + [(i["group_name"], i["date"]) for i in p["not_counted"]]
    assert len(placed) == len(set(placed)), placed                                                                   # no lesson in two places
    return set(placed)


def test_every_lesson_of_the_mock_stands_in_exactly_one_place(pg_session, clock):
    """The lessons of Kamol in November that are over (today Thu 26.11 12:00), counted by hand from the schedules: Math 7 (Mon / Wed / Fri 17:00 from 03.11): Wed 04, Fri 06, Mon 09, Wed 11, Fri 13, Mon 16 (Li),
    Wed 18, Fri 20 (nobody), Mon 23 (cancelled), Wed 25 (moved); «Азизов» (Thu 16:00): 05, 12, 19 and the additional lesson of Tue 24; «Физика 9» of Li: Tue 10.11 (Kamol replaced him).  Not here: Fri 27.11
    (the moved lesson, in the future), Thu 26.11 16:00 (in the future), the Tuesdays of Li's own."""
    w = build_world(pg_session, clock, "held")
    p = profile(w)
    expected = {("Математика 7", d) for d in ("2026-11-04", "2026-11-06", "2026-11-09", "2026-11-11", "2026-11-13", "2026-11-16", "2026-11-18", "2026-11-20", "2026-11-23", "2026-11-25")} | {
        ("Азизов", d) for d in ("2026-11-05", "2026-11-12", "2026-11-19", "2026-11-24")} | {("Физика 9", "2026-11-10")}
    assert keys_in_answer(p) == expected
    assert p["lessons_in_pay"] + p["not_counted_count"] == len(expected) == 15


def test_every_lesson_stands_in_exactly_one_place_with_a_day_off_and_an_archived_group(pg_session, clock):
    """The same world, the centre gives a day off on Fri 20.11 (the lesson that nobody opened becomes «выходной») and the group «Азизов» is archived at the end of the day: 15 lessons, each once, the sum
    unchanged (an archived group keeps the lessons it held)."""
    w = build_world(pg_session, clock, "held", day_off=True, archive=True)
    p = profile(w)
    assert p["total"] == 1_175_000 and p["lessons_in_pay"] == 11
    expected = {("Математика 7", d) for d in ("2026-11-04", "2026-11-06", "2026-11-09", "2026-11-11", "2026-11-13", "2026-11-16", "2026-11-18", "2026-11-20", "2026-11-23", "2026-11-25")} | {
        ("Азизов", d) for d in ("2026-11-05", "2026-11-12", "2026-11-19", "2026-11-24")} | {("Физика 9", "2026-11-10")}
    assert keys_in_answer(p) == expected
    assert [(i["date"], i["reason_code"], i["reason_text"]) for i in p["not_counted"]] == [
        ("2026-11-16", "replaced", "Провёл Ли С."), ("2026-11-20", "day_off", "Урок отменён выходным днём центра"), ("2026-11-23", "cancel_pending", "Отменён: Отключили свет"),
        ("2026-11-25", "moved", "Перенесён на 27.11")]
    assert p["note"] == "Сумма может измениться: 1 отменённый урок ждёт подтверждения центра, 1 пропуск ждёт решения."          # nothing is left without a mark


# ================================================================================================================== the white list
ALLOWED_KEYS = {"month", "title", "state", "preliminary", "text", "summary_line", "pay_basis", "rule_text", "total", "no_total_reason", "lessons_held", "lessons_in_pay", "not_counted_count", "paid", "balance",
                "advance_taken", "note", "groups", "not_counted", "payouts",
                "name", "kind", "kind_label", "substitution", "lessons_count", "attended", "roster", "unit", "lessons", "label", "min", "max",
                "date", "start", "end", "lesson_id", "one_off", "present", "counted", "extra", "amount", "kind", "count",
                "group_id", "group_name", "reason_code", "reason_text", "next_text", "can_mark", "method",
                "can_remark", "remark_blocked_text", "remarks", "remarks_left_today",
                "hint", "waitingOwner", "pairs", "items", "group", "students", "text"}          # ALGO-64 С7 (the hint of the unit) and Д6 (the block «Ждут решения владельца»: names no student, no price) are the spec's new keys; step 2: the right to write a remark and his own remarks (the keys inside a remark: ``test_lesson_remarks_answers_pg``)


def test_the_answer_is_a_white_list_no_students_no_prices_no_other_teachers(pg_session, clock):
    """Every key of the answer, the nested ones too (``unit``, ``extra``, ``payouts``, the lessons), is in the list of the spec; no name or id of a student, no price of a student, no percent, no sum or name of
    another teacher except the surname and initial of the one who replaced / was replaced."""
    w = build_world(pg_session, clock, "held")
    owner = client(w, "owner")
    sheet = owner.post(f"{API}/org/payroll/sheets", json={"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": owner.post(f"{API}/org/payroll/months/2026-11/calculate", json={"teacher_ids": [str(w.A.id)]}).json()["sheets"][0]["source_fingerprint"], "confirm_open_lessons": True})
    assert sheet.status_code == 201, sheet.text
    pay = owner.post(f"{API}/org/payroll/sheets/{sheet.json()['id']}/payouts", json={"amount": 300_000, "paid_on": "2026-11-26", "method": "cash", "note": "ЗАМЕТКА-ВЛАДЕЛЬЦА-НЕ-ДЛЯ-ПРЕПОДАВАТЕЛЯ"})
    assert pay.status_code == 201, pay.text
    p = profile(w)
    unknown = keys_of(p) - ALLOWED_KEYS
    assert not unknown, unknown
    assert p["payouts"] == [{"date": "2026-11-26", "amount": 300_000, "method": "cash"}]                          # only the way, the note of the owner stays with the owner
    text = json.dumps(p, ensure_ascii=False)
    for last, first in (*NAMES, *PHYSICS):
        assert not re.search(rf"(?<!\w)({last}|{first})(?!\w)", text), (last, first)
    assert "Фарход" not in text                                                                                      # «Азизов» is the NAME OF THE GROUP (allowed: an individual group is named by its student), his first name is not
    for student in (*w.people, w.aziz, *w.phys):
        assert str(student.id) not in text
    bare = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "", text)                    # the ids of the lessons and the groups are random hex: the word «fee» may stand inside one (a flaky 1-2 %)
    for word in ("ЗАМЕТКА-ВЛАДЕЛЬЦА", "450000", "480000", "500000", "percent", "price", "fee", "debt", "Валиев", "Каримова", "Сергей", "Эргашев"):
        assert word not in bare, word
    assert "Ли С." in text                                                                                           # the surname and the initial of the teacher who held the lesson - allowed
    assert p["paid"] == 300_000 and p["balance"] == 875_000 and p["advance_taken"] == 0                              # 1 175 000 - 300 000


def test_a_waiting_cancellation_shows_only_the_reason_written_by_the_teacher(pg_session, clock):
    """«Отменён: <причина>» is the text of the TEACHER himself; the cancellation written by another person (the administrator, a substitute) shows only «Отменён» - the words of the administrator are not for the
    teacher (the rule 157 А2).  Here the administrator cancels the lesson of Fri 20.11 for Kamol with his own reason."""
    w = build_world(pg_session, clock, "held")
    mine = profile(w)
    assert [i["reason_text"] for i in mine["not_counted"] if i["reason_code"] == "cancel_pending"] == ["Отменён: Отключили свет"]
    r = client(w, "admin").post(f"{API}/org/groups/{w.math.id}/attendance/reconcile/cancel", json={"lessonDate": "2026-11-20", "lessonId": "lesson-fri", "cancellationReason": "СЕКРЕТ-АДМИНИСТРАТОРА"})
    assert r.status_code == 200, r.text
    p = profile(w)
    cancelled = {i["date"]: i for i in p["not_counted"] if i["reason_code"] == "cancel_pending"}
    assert cancelled["2026-11-20"]["reason_text"] == "Отменён" and cancelled["2026-11-20"]["next_text"] == "ждёт подтверждения центра"
    assert cancelled["2026-11-23"]["reason_text"] == "Отменён: Отключили свет"
    assert "СЕКРЕТ" not in json.dumps(p, ensure_ascii=False)
    assert p["note"] == "Сумма может измениться: 2 отменённых урока ждут подтверждения центра, 1 пропуск ждёт решения."              # the lesson of 20.11 is no more «без отметки»


# ================================================================================================================== rights
def test_the_profile_is_for_the_teacher_himself_only(pg_session, clock):
    """Probe 9: the owner, the administrator, a teacher of another centre and a dismissed teacher are refused; another teacher of the centre gets HIS OWN month (Li: the lesson he held for Kamol on 16.11 =
    9 x 18 750 = 168 750 and the lesson of Physics on 10.11 that Kamol took from him is in his «Не вошли» as «Провёл Эргашев К.»), never the numbers of Kamol."""
    w = build_world(pg_session, clock, "held")
    for who in ("owner", "admin"):
        assert client(w, who).get(PROFILE, params=MONTH).status_code == 403, who
    other = client(w, "A", org="other").get(PROFILE, params=MONTH)                                                  # his token names ANOTHER centre: he gets the month of THAT centre (nothing of this one)
    assert other.status_code != 200 or (other.json()["groups"] == [] and other.json()["total"] in (None, 0) and other.json()["lessons_held"] == 0)
    li = profile(w, "B")
    assert li["total"] == 168_750 and [(g["name"], g["substitution"], g["total"]) for g in li["groups"]] == [("Математика 7", True, 168_750)]
    assert any(i["reason_code"] == "replaced" and i["group_name"] == "Физика 9" and i["reason_text"] == "Провёл Эргашев К." for i in li["not_counted"])
    assert "975000" not in json.dumps(li) and 1_175_000 != li["total"]
    # a dismissed teacher: the test client fixes the identity of the token, so the live membership check of ``get_current_active_user_payload`` is not in this path; the route stands behind the SAME door as the
    # existing «Моя зарплата» (``require_org_member`` -> that check), and a teacher is let in by ``_teacher`` only
    from src.auth import my_payroll_router as module
    from src.auth.dependencies import require_org_member

    doors = {r.path: [d.call for d in r.dependant.dependencies] for r in module.router.routes}
    assert require_org_member in doors[f"/auth/org/me/payroll/profile"] and doors["/auth/org/me/payroll/profile"] == doors["/auth/org/me/payroll"]


# ================================================================================================================== other states of the month
def test_a_month_before_the_accounting_and_a_month_that_has_not_come(pg_session, clock):
    """The accounting of the centre starts 01.11: October has no calculation («Учёт в центре ещё не вёлся», in the list too); December has not come (422)."""
    w = build_world(pg_session, clock, "held")
    p = profile(w, month="2026-10")
    assert (p["state"], p["preliminary"], p["text"], p["total"], p["groups"], p["not_counted"], p["lessons_in_pay"]) == ("before_accounting", False, "Учёт в центре ещё не вёлся", None, [], None, None)
    assert profile(w, month="2026-12", expect=422) is not None
    items = {m["month"]: m for m in client(w, "A").get(f"{LIST}/months").json()["items"]}
    assert "2026-10" not in items or (items["2026-10"]["state"], items["2026-10"]["text"]) == ("before_accounting", "Учёт в центре ещё не вёлся")


def test_a_teacher_without_a_rate_has_no_sum_and_no_groups(pg_session, clock):
    """A missing rate makes the whole month «no sum» (not changed): ``total`` is null, the reason ``no_rate``, no groups, the words of the list; the lessons held are still counted (11)."""
    from src.models.auth import PayrollRate

    w = build_world(pg_session, clock, "held")
    w.db.query(PayrollRate).filter(PayrollRate.teacher_id == w.A.id, PayrollRate.lesson_type == "individual").delete()
    w.db.commit()
    p = profile(w)
    assert (p["state"], p["total"], p["no_total_reason"], p["groups"], p["not_counted"], p["lessons_in_pay"], p["lessons_held"]) == ("going", None, "no_rate", [], None, None, 11)
    assert p["text"] == "Сумма появится, когда владелец задаст ставку"
    mine = {m["month"]: m for m in client(w, "A").get(f"{LIST}/months").json()["items"]}["2026-11"]
    assert (mine["total"], mine["no_total_reason"], mine["text"]) == (None, "no_rate", "Сумма появится, когда владелец задаст ставку")


@pytest.mark.payroll_basis_unset
def test_the_centre_that_has_not_chosen_what_it_pays_for_answers_409(pg_session, clock):
    """The door of the payroll (B1 Б3): the same 409 with the same words as the existing «Моя зарплата»."""
    w = build_world(pg_session, clock, None)
    r, old = client(w, "A").get(PROFILE, params=MONTH), client(w, "A").get(LIST, params=MONTH)
    assert r.status_code == 409 and old.status_code == 409 and r.json() == old.json()
    assert r.json()["detail"]["code"] == "PAYROLL_BASIS_REQUIRED"


# ================================================================================================================== the cost (С7)
def many_groups_world(db, clock, groups, foreign=0):
    """``groups`` groups of teacher A (Mon / Wed / Fri 10:00, one student each, 450 000, 50 %), 8 lessons held in each (02, 04, 06, 09, 11, 13, 16, 18.11) and three never opened (20, 23, 25.11): the
    unmarked lessons grow with the groups too.  By hand: one student at a lesson 450 000 x 50 % / 12 = 18 750; a group 8 x 18 750 = 150 000."""
    from datetime import date, datetime

    from tests.payf_helpers import build_org, centre, lesson_id_on
    from tests.payroll_b1_helpers import choose
    from tests.test_p154_money_pg import hold, rate

    w = build_org(db)
    clock.set("2026-11-01 09:00")
    gs, ss, _ms = centre(w, groups=groups, price=450_000, joined=datetime(2026, 10, 20, 6, 0), accounting_start_date="2026-11-01", period_mode="calendar", billing_anchor="fixed_day", billing_day=1)
    rate(w)
    choose(w, "held")
    from tests.ops_helpers import new_group, new_student
    from tests.payf_helpers import slots
    from tests.pg_world import give_group_price

    for i in range(foreign):                         # groups of ANOTHER teacher (B), nobody marked there: the list of open lessons of the centre grows, mine does not
        other = new_group(db, w.org, w.ids, f"F{i}", f"Чужая {i + 1}", w.B, slots())
        give_group_price(db, other, 450_000, valid_from=date(2026, 1, 1))
        new_student(db, w.org, w.ids, f"f{i}", f"Чужой{i}", "Тест", other, joined=datetime(2026, 10, 20, 6, 0))
    db.commit()
    clock.set("2026-11-26 12:00")
    for g, s in zip(gs, ss):
        for day in (2, 4, 6, 9, 11, 13, 16, 18):
            hold(w, g, lesson_id_on(date(2026, 11, day)), f"2026-11-{day:02d}", {s: "present"}, start="10:00", end="11:00")
    return w


def count_statements(w, fn):
    from sqlalchemy import event

    statements = []

    def before(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    w.db.expire_all()                                # what the world left in the session must not hide a read (a user found by the key is not asked for twice)
    engine = w.db.get_bind()
    event.listen(engine, "before_cursor_execute", before)
    try:
        return fn(), statements
    finally:
        event.remove(engine, "before_cursor_execute", before)


QUERIES = 74                         # the measurement of the profile of a teacher (the number is in the report; +1: the history of the kinds of the groups for «Не вошли»; +1: the own remarks of the month and the count of the day, ONE query, step 2): the same for 5 and 10 groups, with and without the groups of the others;
                                     # FIX3: and for the world that grows every object (``growth_world``).  The ledger of the money (lessons regime, transfers between groups) adds its own reads per hop of a transfer - real data only, see the report
# T5 (09.12): 73 -> 74 (+1: the regimes of the centre - the way it counts a month, by the calendar or by packages - for the words of the «?» of the unit; ONE read of the organisation, the same for any size of the centre).
# LEDGER-FREEZE Г1: 67 -> 73 (+6, the part А-В of the ledger; the number does not depend on the size of the centre: the same for 5 and 10 groups).  The six reads of the page, named:
#   composition of a period (А1: which slots the price of a period stands on): the journal of the group (``lesson_added``) and the journal of the stops of the slots (2 reads, the ledger loader) +
#   the one-off lessons and the overrides of the groups (2 reads: the loader reads its own schedule, the page of the payroll and the list of «Не вошли» read theirs - the facts are not shared between them);
#   the decisions about the new series (В3): ``payroll`` for the pair «student - lesson» (payroll) and ``students`` for the piece «Новые уроки» (ledger) - 2 reads of one table, two columns of it.
# Taken away from the +10 of the first measurement (77): the journal of the confirmed debts (2 reads - the page of the teacher does not read the TERM of a debt: ``LedgerLoader(terms=False)``) and the two reads of
# the origins of a make-up / of a copy of a move (merged into the one read of ``_one_off_origins``).  A world with a MOVED lesson has one read more: the request that moved it (the copy stands for its lesson).
QUERIES_WITH_A_MOVE = QUERIES + 1


def test_the_number_of_queries_does_not_depend_on_the_lessons_and_the_groups(pg_session, clock):
    """С7: the profile is ONE collecting of ONE teacher; the number of SQL statements is the same for «40 lessons, 5 groups» and «80 lessons, 10 groups» and is pinned by a number (the ceiling).  The unmarked
    lessons (15 and 30) and the open-actions list of the centre grow with the groups too: it must not make the number grow."""
    w5 = many_groups_world(pg_session, clock, 5)
    p5, s5 = count_statements(w5, lambda: profile(w5))
    assert (p5["total"], p5["lessons_in_pay"], p5["not_counted_count"]) == (750_000, 40, 15)                       # 5 x 150 000; 5 x 8 lessons; 5 x 3 unmarked
    w10 = many_groups_world(pg_session, clock, 10)
    p10, s10 = count_statements(w10, lambda: profile(w10))
    assert (p10["total"], p10["lessons_in_pay"], p10["not_counted_count"]) == (1_500_000, 80, 30)
    print("SQL_COUNT 40/5:", len(s5), "80/10:", len(s10))
    w5f = many_groups_world(pg_session, clock, 5, foreign=10)
    p5f, s5f = count_statements(w5f, lambda: profile(w5f))
    assert (p5f["total"], p5f["not_counted_count"]) == (750_000, 15)                                              # the groups of the others are none of his business
    assert len(s5) == len(s10) == len(s5f) == QUERIES, (len(s5), len(s10), len(s5f))


# ================================================================================================================== the list of months (С6) and the edge of the month (probe 8)
def listed(w):
    return {m["month"]: m for m in client(w, "A").get(f"{LIST}/months").json()["items"]}


def test_the_list_and_the_profile_say_the_same_and_only_the_previous_finished_month_has_a_sum(pg_session, clock):
    """С6.  The world of the mock; the clock moves.  15.12: November is the PREVIOUS finished month without a sheet - a sum (1 175 000, 11 lessons) and the words «Зарплата за месяц ещё не сохранена»,
    ``preliminary``; the same in the profile.  05.01.2027: November is older - no sum (``total`` null, the reason ``not_saved``), the lessons HELD are still 11, the lessons in the pay are not counted;
    its profile has no groups and no «Не вошли»."""
    w = build_world(pg_session, clock, "held")
    clock.set("2026-12-15 10:00")
    row, p = listed(w)["2026-11"], profile(w)
    assert (row["state"], row["preliminary"], row["text"], row["total"], row["lessons_held"], row["lessons_in_pay"]) == ("ended_unsaved", True, "Зарплата за месяц ещё не сохранена", 1_175_000, 11, 11)
    assert (p["state"], p["preliminary"], p["text"], p["total"], p["lessons_held"], p["lessons_in_pay"]) == (row["state"], row["preliminary"], row["text"], row["total"], row["lessons_held"], row["lessons_in_pay"])
    assert p["not_counted"] is not None and len(p["groups"]) == 3
    assert listed(w)["2026-12"]["state"] == "going" and listed(w)["2026-12"]["total"] == 0
    clock.set("2027-01-05 10:00")
    row, p = listed(w)["2026-11"], profile(w)
    assert (row["state"], row["total"], row["no_total_reason"], row["lessons_held"], row["lessons_in_pay"], row["text"]) == (
        "ended_unsaved", None, "not_saved", 11, None, "Зарплата за месяц ещё не сохранена")
    assert (p["state"], p["total"], p["no_total_reason"], p["groups"], p["not_counted"], p["lessons_held"]) == ("ended_unsaved", None, "not_saved", [], None, 11)
    assert "2026-12" not in listed(w) and listed(w)["2027-01"]["state"] == "going"                                       # December had no lesson and no sheet: not in the list (the list is the current month and the months with something)


def test_the_edge_of_the_month_30_11_to_01_12_31_12_to_01_01_and_29_02_2028(pg_session, clock):
    """Probe 8, the hours of the test: Tashkent.  30.11 23:59 - November is going (preliminary, «Предварительно…»); 01.12 00:01 - it is the finished previous month (the same 1 175 000, «не сохранена»),
    December is going and empty (it is in the list as the current month).  31.12 23:59 - November is still the previous month of December (a sum); 01.01 00:01 - it is older (no sum), January is going.  29.02.2028 12:00 - February is going,
    January the previous (no lessons: not listed), November 2026 out of the 12 months of the list; 01.03 00:01 - February is the previous."""
    w = build_world(pg_session, clock, "held")
    clock.set("2026-11-30 23:59")
    m = listed(w)
    assert (m["2026-11"]["state"], m["2026-11"]["preliminary"], m["2026-11"]["text"], m["2026-11"]["total"]) == ("going", True, "Предварительно: сумма может измениться до сохранения зарплаты", 1_175_000)
    assert profile(w)["state"] == "going"
    clock.set("2026-12-01 00:01")
    m = listed(w)
    assert (m["2026-11"]["state"], m["2026-11"]["text"], m["2026-11"]["total"]) == ("ended_unsaved", "Зарплата за месяц ещё не сохранена", 1_175_000)
    assert (m["2026-12"]["state"], m["2026-12"]["total"], m["2026-12"]["lessons_held"]) == ("going", 0, 0)
    assert profile(w, month="2026-11")["state"] == "ended_unsaved" and profile(w, month="2026-12")["state"] == "going"
    clock.set("2026-12-31 23:59")
    assert (listed(w)["2026-11"]["total"], listed(w)["2026-11"]["state"]) == (1_175_000, "ended_unsaved")
    clock.set("2027-01-01 00:01")
    m = listed(w)
    assert (m["2026-11"]["total"], m["2026-11"]["no_total_reason"]) == (None, "not_saved") and "2026-12" not in m and m["2027-01"]["state"] == "going"
    clock.set("2028-02-29 12:00")
    m = listed(w)
    assert m["2028-02"]["state"] == "going" and "2026-11" not in m                                                    # the list reaches back 12 months only: November 2026 is out of it
    assert profile(w, month="2028-02")["state"] == "going" and profile(w, month="2028-02")["groups"] == []
    assert profile(w, month="2028-03", expect=422) is not None                                                         # the next month has not come
    clock.set("2028-03-01 00:01")
    m = listed(w)
    assert m["2028-03"]["state"] == "going" and profile(w, month="2028-02")["state"] == "ended_unsaved"


def growth_world(db, clock):
    """FIX3 п.2: the world that grows every OBJECT the profile reads one by one (the lessons of «Не вошли» of different reasons, the substitutions both ways, the moves).  ``many_groups_world`` with 10 groups of A
    (Mon / Wed / Fri at ten different hours, 8 lessons held each) and 5 groups of B (Tuesday), then on the same centre: Fri 20.11 of the groups 6-10 is led by B (``replaced``), Mon 23.11 of ALL ten is cancelled by A (``cancel_pending``),
    Wed 25.11 of the groups 1-5 is moved to Fri 27.11 (``moved``), Tue 17.11 of the five groups of B is led by A (a lesson of A in a group outside his universe, in his pay).  The rest stays unopened."""
    from datetime import date

    from tests.lesson_rules_helpers import teacher_cancels
    from tests.payf_helpers import lesson_id_on
    from tests.payroll_profile_world import ORG, _ask_for_substitute
    from tests.test_p154_money_pg import hold

    from datetime import datetime

    from src.models.auth import Group, Student, StudentGroup
    from tests.ops_helpers import new_group, new_slot, new_student
    from tests.pg_world import give_group_price

    w = many_groups_world(db, clock, 10)
    mine = w.db.query(Group).filter_by(org_id=w.org.id, teacher_id=w.A.id).order_by(Group.name).all()
    fri, mon, wed, tue = lesson_id_on(date(2026, 11, 20)), lesson_id_on(date(2026, 11, 23)), lesson_id_on(date(2026, 11, 25)), "lesson-tue"
    others = []
    for i in range(5):                                                  # the groups of B: Tuesday 10:00 (A and B are never busy at the same hour)
        g = new_group(w.db, w.org, w.ids, f"T{i}", f"Чужая {i + 1}", w.B, [new_slot(tue, 2, f"{10 + i}:00", f"{11 + i}:00", "2026-01-01")])
        give_group_price(w.db, g, 450_000, valid_from=date(2026, 1, 1))
        new_student(w.db, w.org, w.ids, f"t{i}", f"Чужой{i}", "Тест", g, joined=datetime(2026, 10, 20, 6, 0))
        others.append(g)
    w.db.commit()
    for i, g in enumerate(mine):                                         # ten hours, 08:00 ... 17:00: one teacher substitutes several groups on one day only at different hours
        g.schedule = [{**slot, "startTime": f"{8 + i:02d}:00", "endTime": f"{9 + i:02d}:00"} for slot in g.schedule]
    w.db.commit()
    assert len(mine) == 10 and len(others) == 5
    clock.set("2026-11-16 09:00")
    for g in others:
        _ask_for_substitute(w, "B", g, tue, "2026-11-17", w.A)
    for g in others:                                                    # A led them: a held lesson of A in a group that is not his
        student = w.db.query(Student).join(StudentGroup, StudentGroup.student_id == Student.id).filter(StudentGroup.group_id == g.id).one()
        hold(w, g, tue, "2026-11-17", {student: "present"}, start=f"{10 + others.index(g)}:00", end=f"{11 + others.index(g)}:00")
    clock.set("2026-11-19 09:00")
    for g in mine[5:]:
        _ask_for_substitute(w, "A", g, fri, "2026-11-20", w.B)
    clock.set("2026-11-23 18:30")                                       # every lesson of Mon 23.11 is over (the last ends at 18:00)
    for g in mine:
        teacher_cancels(w, g, "2026-11-23", mon, who="A", reason="Отключили свет")
    clock.set("2026-11-24 08:00")                                       # Wed 25.11 has not begun: it can be moved
    for i, g in enumerate(mine[:5]):
        moved = client(w, "owner").post(f"{ORG}/groups/{g.id}/lesson-move", json={"lessonId": wed, "lessonDate": "2026-11-25", "newDate": "2026-11-27", "startTime": f"{18 + i}:00", "endTime": f"{19 + i}:00", "reason": "Перенос"})
        assert moved.status_code == 200, moved.text
    clock.set("2026-11-26 20:00")
    return w


def test_the_number_of_queries_does_not_grow_with_the_objects_of_not_counted_the_substitutions_and_the_moves(pg_session, clock):
    """FIX3 п.2: the same ceiling for the world of ``growth_world`` (30 lessons of «Не вошли» of four reasons, 10 substitutions both ways, 5 moves) as for the small one.  By hand: 10 groups x 150 000
    + 5 lessons of A in the groups of B x 18 750 = 1 593 750; 80 + 5 = 85 lessons in the pay; «Не вошли»: 10 cancellations that wait, 5 moved, 5 led by B, 10 unmarked = 30."""
    w = growth_world(pg_session, clock)
    p, statements = count_statements(w, lambda: profile(w))
    reasons = sorted((r, sum(1 for n in p["not_counted"] if n["reason_code"] == r)) for r in {n["reason_code"] for n in p["not_counted"]})
    assert (p["total"], p["lessons_in_pay"], p["not_counted_count"], reasons) == (1_593_750, 85, 30, [("cancel_pending", 10), ("moved", 5), ("replaced", 5), ("unmarked", 10)])
    check_invariants(p)
    print("SQL_COUNT growth:", len(statements))
    assert len(statements) == QUERIES_WITH_A_MOVE, len(statements)          # five moves: + the read of the requests that moved them (Г1)
