"""TEACHER-PAYROLL, сервер, FIX1 (PostgreSQL): the tails of the review of the profile (``artifacts/analysis/TEACHER_PAYROLL_SERVER_FIX1.md``, points 1-10).  The formula of the pay does not change: every number is
counted by hand BEFORE the run and written in the test (one student at a lesson of the small world = 450 000 x 50 % / 12 = 18 750; a lesson of nine = 168 750).

Worlds: the small world of ``payroll_b1_helpers.build`` (the group «Г», Mon / Wed / Fri 10:00-11:30, nine students, 450 000 for November, A 50 %) and ``many_groups_world`` of the profile tests."""
import pytest

from tests.lesson_rules_helpers import teacher_cancels
from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, D, client, pay
from tests.payroll_b1_helpers import MON, WED, build, calc, choose, hold, save_sheet
from tests.test_my_payroll_profile_cross_pg import block, hold_days, small_world
from tests.test_my_payroll_profile_pg import LIST, check_invariants, profile

pytestmark = [needs_pg, pytest.mark.time_limit(600)]
ORG = f"{API}/org"


def listed(w):
    return {m["month"]: m for m in client(w, "A").get(f"{LIST}/months").json()["items"]}


def payout(w, sheet_id, amount, day):
    r = client(w, "owner").post(f"{ORG}/payroll/sheets/{sheet_id}/payouts", json={"amount": amount, "paid_on": day, "method": "cash", "note": "заметка"})
    assert r.status_code == 201, r.text


def balance_needs_total(row):
    """The invariant of point 4: a balance is never given without a total."""
    assert row["balance"] is None or row["total"] is not None, row


# ================================================================================================================== 1. a lesson nobody has paid for
def test_f1_a_held_lesson_that_waits_for_payments_is_not_a_lesson_without_students(pg_session, clock):
    """Point 1.  The basis «по оплаченным», nobody paid November, the lesson of Mon 02.11 is held (nine present), today is Tue 03.11.  Every place of the lesson is out of the sum ONLY because it is unpaid:
    ``unpaid_all`` («Урок ещё не оплачен учениками», «войдёт в зарплату после оплаты»), not ``no_students``; the note counts it («1 урок ждёт оплаты учеников»).  One student pays the shared month: the
    lesson enters the group with one place, 450 000 x 50 % / 12 = 18 750, and its reasons are ``unpaid`` 8 (9 present - 8 unpaid = 1)."""
    w, g, people, members = build(pg_session, clock, payers=[])
    choose(w, "paid")
    clock.set("2026-11-02 12:00")
    hold(w, g, people, "2026-11-02", MON)
    clock.set("2026-11-03 12:00")
    p = profile(w)
    assert (p["total"], p["groups"], p["lessons_held"], p["lessons_in_pay"], p["not_counted_count"]) == (0, [], 1, 0, 1)
    assert [(i["date"], i["reason_code"], i["reason_text"], i["next_text"]) for i in p["not_counted"]] == [("2026-11-02", "unpaid_all", "Урок ещё не оплачен учениками", "войдёт в зарплату после оплаты")]
    assert p["note"] == "Сумма может измениться: 1 урок ждёт оплаты учеников."
    pay(w, members[0], 450_000, D(2026, 11, 1))
    p = profile(w)
    assert (p["total"], p["lessons_in_pay"], p["not_counted"]) == (18_750, 1, [])
    lesson = block(p, "Г")["lessons"][0]
    assert (lesson["present"], lesson["counted"], lesson["extra"], lesson["amount"]) == (9, 1, [{"kind": "unpaid", "count": 8}], 18_750)
    assert p["total"] == calc(w)["total_amount"]
    check_invariants(p)


# ================================================================================================================== 2. only the groups of the teacher
def test_f2_the_open_lessons_are_looked_for_in_the_groups_of_the_teacher_only(pg_session, clock, monkeypatch):
    """Point 2.  Five groups of A and ten groups of the other teacher B.  The schedule is unfolded for the groups of A only: the groups that were parsed are exactly his five (before: all fifteen of the
    centre, the others were cut away afterwards).  The numbers of the profile are the same as without the others: 750 000, 15 unmarked lessons."""
    from src.auth.service import AuthService
    from src.models.auth import Group
    from tests.test_my_payroll_profile_pg import many_groups_world

    w = many_groups_world(pg_session, clock, 5, foreign=10)
    parsed = set()
    original = AuthService._resolved_occurrences_for_group

    def spy(self, group, *args, **kwargs):
        parsed.add(group.id)
        return original(self, group, *args, **kwargs)

    monkeypatch.setattr(AuthService, "_resolved_occurrences_for_group", spy)
    p = profile(w)
    assert (p["total"], p["lessons_in_pay"], p["not_counted_count"]) == (750_000, 40, 15)
    owners = {g.teacher_id for g in w.db.query(Group).filter(Group.id.in_(parsed))}
    assert len(parsed) == 5 and owners == {w.A.id}, (len(parsed), owners)


# ================================================================================================================== 3. a rate is gone, an advance stands
def test_f3_no_rate_with_an_open_sheet_builds_no_blocks_from_its_stale_lines(pg_session, clock):
    """Point 3.  Lessons 02, 04, 06, 09 (4 x 9 x 18 750 = 675 000); the owner saves an advance on 10.11 and pays 100 000; then the rate of A is taken away and the lesson of Wed 11.11 is cancelled by
    the teacher.  Without a rate there is no live calculation: ``groups`` empty, ``not_counted`` null, ``total`` null with the reason ``no_rate`` (the lines of the sheet are old: no block is built from them,
    the cancelled lesson is not placed twice), the payout is given as it is (100 000 paid, no balance: there is no total)."""
    from src.models.auth import PayrollRate

    w, g, people, members = small_world(pg_session, clock)
    clock.set("2026-11-10 12:00")
    hold_days(w, g, people, (2, 4, 6, 9))
    saved = save_sheet(w)
    assert saved.status_code == 201, saved.text
    payout(w, saved.json()["id"], 100_000, "2026-11-10")
    w.db.query(PayrollRate).filter(PayrollRate.teacher_id == w.A.id).delete()
    w.db.commit()
    clock.set("2026-11-11 12:00")
    teacher_cancels(w, g, "2026-11-11", WED, who="A", reason="Отключили свет")
    clock.set("2026-11-12 12:00")
    p = profile(w)
    assert (p["state"], p["total"], p["no_total_reason"], p["groups"], p["not_counted"], p["not_counted_count"], p["note"]) == ("going", None, "no_rate", [], None, 0, None)
    assert (p["paid"], p["balance"], p["lessons_held"], p["lessons_in_pay"]) == (100_000, None, 4, None)
    assert p["payouts"] == [{"date": "2026-11-10", "amount": 100_000, "method": "cash"}]
    row = listed(w)["2026-11"]
    assert (row["total"], row["no_total_reason"], row["paid"], row["balance"]) == (None, "no_rate", 100_000, None)


# ================================================================================================================== 4. the words and the numbers of a month with an advance
def test_f4_a_finished_month_with_an_advance_says_it_is_not_saved_for_good_and_has_a_balance_with_a_total(pg_session, clock):
    """Point 4.  Lessons 02, 04 (nine present): the owner saves an advance on 10.11 = 2 x 9 x 18 750 = 337 500 and pays 300 000; lessons 06, 09 are held after it.  On 02.12 November is the PREVIOUS month: a
    live calculation 4 x 168 750 = 675 000, the words «Зарплата за месяц ещё не сохранена окончательно», paid 300 000, balance 375 000.  On 02.01 it is older: no live calculation (the rule of the price), the
    total is the SAVED sheet 337 500, ``preliminary``, the same words, paid 300 000, balance 37 500, no blocks.  The list says the same.  A balance without a total is never given (every state below)."""
    w, g, people, members = small_world(pg_session, clock)
    clock.set("2026-11-10 12:00")
    hold_days(w, g, people, (2, 4))
    saved = save_sheet(w)
    assert saved.status_code == 201 and saved.json()["total_amount"] == 337_500, saved.text
    payout(w, saved.json()["id"], 300_000, "2026-11-10")
    clock.set("2026-11-26 12:00")
    hold_days(w, g, people, (6, 9))
    words = "Зарплата за месяц ещё не сохранена окончательно"
    seen = []
    for today, total, balance, groups in (("2026-11-26 12:00", 675_000, 375_000, 1), ("2026-12-02 10:00", 675_000, 375_000, 1), ("2027-01-02 10:00", 337_500, 37_500, 1)):
        clock.set(today)
        p, row = profile(w), listed(w)["2026-11"]
        for got in (p, row):
            assert (got["total"], got["paid"], got["balance"], got["preliminary"]) == (total, 300_000, balance, True), (today, got)
            seen.append(got)
        assert len(p["groups"]) == groups, today
        if not today.startswith("2026-11-26"):
            assert p["state"] == row["state"] == "ended_unsaved" and p["text"] == row["text"] == words, today
    assert seen[-1]["no_total_reason"] is None
    # FIX3 п.1: the sum of the older month is the sheet's, and the blocks are built from its FROZEN lines: one block, two lessons (02, 04) of nine at 18 750 = 168 750 -> 2 x 168 750 = 337 500; the list says 2 lessons
    p, row = profile(w), listed(w)["2026-11"]
    assert p["not_counted"] is None and p["not_counted_count"] == 0 and p["lessons_in_pay"] == row["lessons_in_pay"] == 2
    assert [(g["total"], g["lessons_count"], [l["date"] for l in g["lessons"]], [l["amount"] for l in g["lessons"]]) for g in p["groups"]] == [(337_500, 2, ["2026-11-02", "2026-11-04"], [168_750, 168_750])]
    check_invariants(p)
    # the other states of the same invariant: a month nobody saved (older: no total, no balance), the closed month, the month before the accounting
    clock.set("2026-12-02 10:00")
    assert save_sheet(w).status_code == 201
    closed = profile(w)
    assert (closed["state"], closed["total"], closed["paid"], closed["balance"]) == ("saved", 675_000, 300_000, 375_000)
    for row in (closed, *listed(w).values(), profile(w, month="2026-10")):
        balance_needs_total(row)
    clock.set("2027-02-02 10:00")
    assert profile(w, month="2026-12")["balance"] is None and profile(w, month="2027-01")["balance"] is None


# ================================================================================================================== 5. before the accounting
def test_f5_the_month_before_the_accounting_with_a_sheet_and_a_payout_stays_saved(pg_session, clock):
    """Point 5.  Lessons 02, 04 are held (337 500); on 02.12 the owner saves the sheet and pays 300 000; later the start of the accounting is moved to 01.12.  The month has a sheet and a payout: it stays
    «saved» with its total 337 500 and its payout (balance 37 500); a month with neither is still «Учёт в центре ещё не вёлся» (October)."""
    from tests.payf_helpers import set_payments

    w, g, people, members = small_world(pg_session, clock)
    hold_days(w, g, people, (2, 4))
    clock.set("2026-12-02 10:00")
    saved = save_sheet(w)
    assert saved.status_code == 201, saved.text
    payout(w, saved.json()["id"], 300_000, "2026-12-02")
    set_payments(w, accounting_start_date="2026-12-01", period_mode="calendar", billing_anchor="fixed_day", billing_day=1)
    p, row = profile(w), listed(w)["2026-11"]
    for got in (p, row):
        assert (got["state"], got["total"], got["paid"], got["balance"]) == ("saved", 337_500, 300_000, 37_500), got
    assert p["payouts"] == [{"date": "2026-12-02", "amount": 300_000, "method": "cash"}]
    assert profile(w, month="2026-10")["state"] == "before_accounting"


# ================================================================================================================== 7. one pass over the lessons, one warning
def test_f7_the_list_does_not_unfold_the_lessons_the_profile_does_it_once(pg_session, clock, monkeypatch):
    """Point 7.  ``line_lesson_amounts`` (it writes the warning of a frozen line) is called by the LIST of months never and by the profile once for every line (before: the list for every month, the
    profile three times).  Lessons 02, 04; nine lines (nine students)."""
    from src.auth import payroll_engine as engine

    w, g, people, members = small_world(pg_session, clock)
    hold_days(w, g, people, (2, 4))
    clock.set("2026-12-02 10:00")
    assert save_sheet(w).status_code == 201
    calls = []
    original = engine.line_lesson_amounts
    monkeypatch.setattr(engine, "line_lesson_amounts", lambda line, *a, **k: calls.append(line.get("line_key")) or original(line, *a, **k))
    assert listed(w)["2026-11"]["total"] == 337_500 and calls == []
    assert profile(w)["total"] == 337_500 and len(calls) == 9, len(calls)


# ================================================================================================================== 10. the tests that were missing
def test_f10_a_closed_month_with_an_old_manual_price_gives_its_sheet_and_does_not_fall(pg_session, clock):
    """Point 10.  An OLD sheet (the code of today cannot make one: the manual price of a line, ``fee_overridden``): the student 1 had the price 300 000 written in by hand.  November is closed.  By hand:
    his place 300 000 x 50 % / 12 = 12 500, the others 18 750; two lessons of nine: 2 x (8 x 18 750 + 12 500) = 325 000 = the sheet.  The profile is the saved sheet (total 325 000, the state ``saved``), the
    lessons of the block add up to it, no fall; the OPEN month with such a sheet (a recalculation would drop the price) has no live blocks (point 3): total null, ``no_rate``."""
    from decimal import Decimal

    from sqlalchemy.orm.attributes import flag_modified

    from src.auth import payroll_engine as engine
    from src.models.auth import PayrollSheet

    w, g, people, members = small_world(pg_session, clock)
    hold_days(w, g, people, (2, 4))
    clock.set("2026-12-02 10:00")
    saved = save_sheet(w)
    assert saved.status_code == 201, saved.text
    row = w.db.query(PayrollSheet).filter_by(id=saved.json()["id"]).one()
    lines = [engine.recompute_line(line, percent=Decimal("50"), fee_override=300_000) if line["student_id"] == str(people[0].id) else line for line in row.lines]
    row.lines, row.total_amount = lines, engine.sheet_total(lines)
    flag_modified(row, "lines")
    w.db.commit()
    p = profile(w)
    assert (p["state"], p["total"], p["lessons_in_pay"], p["no_total_reason"]) == ("saved", 325_000, 2, None)
    assert [(l["date"], l["amount"]) for l in block(p, "Г")["lessons"]] == [("2026-11-02", 162_500), ("2026-11-04", 162_500)]
    check_invariants(p)
    # the same old sheet in a month that is not closed (reopened): no live blocks from the old lines
    from tests.money1_helpers import reopen_now

    clock.set("2026-12-04 11:00")
    reopen_now(w.db, w.org.id, w.A.id, "2026-11", w.owner.id, "Исправление")
    q = profile(w)
    assert (q["state"], q["total"], q["no_total_reason"], q["groups"], q["not_counted"]) == ("ended_unsaved", None, "no_rate", [], None)


def live_door_client(w, user, org, monkeypatch):
    """A client that goes through the REAL door of the product (``get_current_active_user_payload``: the live membership and the organisation are read from the database); only the signature of the
    token and the live session are given (the session is alive).  The ordinary test client fixes the identity and skips this door, so it cannot show a refusal."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import src.api.internal_router  # noqa: F401  (import order)
    from src.auth import user_sessions
    from src.auth.dependencies import get_current_user_payload
    from src.auth.my_payroll_router import router
    from src.core.database import get_db

    monkeypatch.setattr(user_sessions, "is_alive", lambda *a, **k: True)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: w.db
    app.dependency_overrides[get_current_user_payload] = lambda: {"sub": str(user.id), "role": "teacher", "org_id": str(org.id), "org_role": "teacher", "sid": str(w.ids("sid")), "type": "access"}
    return TestClient(app)


def test_f10_a_teacher_of_another_centre_and_a_dismissed_teacher_are_refused_with_the_code_of_the_door(pg_session, clock, monkeypatch):
    """Point 10.  Through the REAL door: the token of A names ANOTHER centre in which he is not a member - 403 «Доступ к организации отозван», not a 200 with an empty month; the same for A after the owner has
    dismissed him from his own centre (the membership is not active), for the profile and for the list; while a member of the centre is let in (200)."""
    w, g, people, members = small_world(pg_session, clock)
    url = f"{API}/org/me/payroll/profile"
    assert live_door_client(w, w.A, w.org, monkeypatch).get(url, params={"month": "2026-11"}).status_code == 200
    stranger = live_door_client(w, w.A, w.other_org, monkeypatch)
    for path, params in ((url, {"month": "2026-11"}), (f"{LIST}/months", None)):
        r = stranger.get(path, params=params)
        assert (r.status_code, r.json()["detail"]) == (403, "Доступ к организации отозван"), (path, r.text)
    w.member("A").is_active = False
    w.db.commit()
    r = live_door_client(w, w.A, w.org, monkeypatch).get(url, params={"month": "2026-11"})
    assert (r.status_code, r.json()["detail"]) == (403, "Доступ к организации отозван"), r.text
