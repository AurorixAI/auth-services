"""LEDGER-FREEZE, правки после проверки кода, П3 (LESSONS 241): the decision about a new series FOR THE STUDENTS moves the money of their periods (a piece «Новые уроки» appears or goes, the money lies on other lessons) - so it is measured like a price:
a saved sheet of a CLOSED month that it moves refuses it (409 ``PERIOD_CLOSED``: month, can_reopen; «Это изменение меняет зарплату за <месяц> (<преподаватель>), а она уже сохранена <дата>. Сначала переоткройте месяц…», review П5), nothing is written; after the reopening the same
decision goes through.

World of ``test_ledger_freeze_v_pg`` (November 2026: Tue 3, 10, 17, 24 · Thu 5, 12, 19, 26 · Wed 4, 11, 18, 25; the group «5А» Tue + Thu 15:00, 800 000, the common month; the pay of the teacher 50 %, the divisor 12).  Alia is written down
Wed 11.11 («Оплата с» 11.11) and pays 500 000 (5 of 8); the Wednesday series «с 18.11» is added 14.11 «платно + включить»: the piece «Новые уроки» 2 x 100 000 = 200 000, she pays it 14.11 (November: 700 000).  December: the price 800 000, she pays
600 000 on 01.12 = 75 % of the 31 days = 23.25 -> the days 1..23 are paid; the lessons Thu 24, Tue 29, Thu 31.12 are held and are NOT paid.
Pay «за оплаченные»: the teacher is paid for the paid lessons only: 0 now.  When the series becomes «бесплатно» the 200 000 of the piece are not charged: 700 000 - 500 000 = 200 000 stay over and lie on December (600 000 + 200 000 = 800 000 = every
day) -> the three lessons are paid: 3 x 800 000 x 50 % / 12 = 100 000.  Pay «за все проведённые»: 3 lessons are counted in both worlds: 100 000 before and after."""
import pytest

from tests.test_ledger_freeze_a_pg import D, THU, TUE, led, no_exams, paid, stand, student  # noqa: F401
from tests.test_ledger_freeze_v_pg import add_series, decide, hold, row_of, series_piece
from tests.test_ledger_freeze_b_pg import journal
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def rate_of_teacher(w):
    """The rate of the teacher: 50 % for the lessons of a group (the owner sets it in «Сотрудники»; the helper of the payroll tests does it the same way)."""
    from tests.test_payroll_pg import pct, seed_rates

    seed_rates(w, [pct(w)])


def sheet_of(w, month):
    return next(s for s in owner(w).get(f"{API}/org/payroll/sheets", params={"month": month}).json() if s["teacher_id"] == str(w.teacher.id))


def total_of(w, month):
    r = owner(w).post(f"{API}/org/payroll/months/{month}/calculate", json={"teacher_ids": [str(w.teacher.id)]})
    assert r.status_code == 200, r.text
    return r.json()["sheets"][0]["total_amount"]


def save_month(w, month):
    r = owner(w).post(f"{API}/org/payroll/months/{month}/calculate", json={"teacher_ids": [str(w.teacher.id)]})
    sheet = r.json()["sheets"][0]
    body = {"month": month, "teacher_id": str(w.teacher.id), "expected_fingerprint": sheet["source_fingerprint"], "confirm_open_lessons": True}
    saved = owner(w).get(f"{API}/org/payroll/sheets", params={"month": month}).json()
    if saved:
        body["revision"] = saved[0]["revision"]
    r = owner(w).post(f"{API}/org/payroll/sheets", json=body)
    assert r.status_code == 201, r.text


def december_world(w, fixed_today, basis):
    """Alia + the series «платно» of 14.11 + November and December money + the three lessons of December held; the sheet of December saved 02.01 (the month is over: CLOSED)."""
    rate_of_teacher(w)
    if basis != "paid":
        from tests.payroll_b1_helpers import basis_body

        fixed_today(D(2026, 10, 20))
        stand_group = stand(w, fixed_today)
        c = owner(w)
        assert c.put(f"{API}/org/payroll/basis", json=basis_body(c, basis)).status_code == 200
        g = stand_group
    else:
        g = stand(w, fixed_today)
    alia = student(w, fixed_today, g, "Аля", D(2026, 11, 11), pay_from="2026-11-11")
    paid(w, fixed_today, alia, g, 500_000, D(2026, 11, 11))
    wed = add_series(w, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")["id"]
    paid(w, fixed_today, alia, g, 200_000, D(2026, 11, 14))
    paid(w, fixed_today, alia, g, 600_000, D(2026, 12, 1))
    for day, lesson in ((D(2026, 12, 24), THU), (D(2026, 12, 29), TUE), (D(2026, 12, 31), THU)):
        hold(w, fixed_today, g, lesson, day, owner(w), [alia])
    fixed_today(D(2027, 1, 2))
    return g, alia, wed


def reopen_december(w, fixed_today):
    fixed_today(D(2027, 1, 6))
    r = owner(w).post(f"{API}/org/payroll-periods/2026-12/reopen", json={"teacher_id": str(w.teacher.id), "reason": "Решение по новым урокам", "sheet_revision": sheet_of(w, "2026-12")["revision"]})
    assert r.status_code == 200, r.text


def test_p3_1_paid_to_free_moves_the_paid_lessons_of_a_closed_december_and_is_refused_until_it_is_reopened(world, fixed_today):
    """Pay «за оплаченные»: the sheet of December saved 02.01 = 0 (the three lessons are not paid).  05.01 «бесплатно»: the piece of 200 000 goes, the money lies on December, the three lessons become paid -> 3 x 800 000 x 50 % / 12 =
    100 000: the saved sheet moves -> 409 ``PERIOD_CLOSED`` of 2026-12 (the window and the write), the decision stays «платно», the account and the journal do not change; after the reopening 200, the sheet of December is 100 000 and «данные изменились»."""
    g, alia, wed = december_world(world, fixed_today, "paid")
    assert total_of(world, "2026-12") == 0
    save_month(world, "2026-12")
    fixed_today(D(2027, 1, 5))
    account = lambda: (led(world, alia, g, D(2027, 1, 5)).charged, led(world, alia, g, D(2027, 1, 5)).debt, led(world, alia, g, D(2027, 1, 5)).advance, series_piece(led(world, alia, g, D(2027, 1, 5))))
    was, lines = account(), len(journal(world))
    assert was[3] == [(200_000, ["18.11", "25.11"], 0)]
    for dry in (True, False):
        r = decide(world, g, wed, students="free", dry=dry, expect=409).json()["detail"]
        assert (r["code"], r["month"], r["can_reopen"]) == ("PERIOD_CLOSED", "2026-12", True) and {"teacherId", "teacherName", "closedOn", "sheetId"} <= set(r), r
        assert r["message"] == (f"Это изменение меняет зарплату за декабрь 2026 ({r['teacherName']}), а она уже сохранена {r['closedOn'][8:]}.{r['closedOn'][5:7]}.{r['closedOn'][:4]}. "
                                "Сначала переоткройте месяц — это делает владелец или администратор с доступом к деньгам."), r
        assert row_of(world, g, wed).students == "paid" and account() == was and len(journal(world)) == lines
    assert total_of(world, "2026-12") == 0 and sheet_of(world, "2026-12")["stale"] is False
    reopen_december(world, fixed_today)
    decide(world, g, wed, students="free")
    assert row_of(world, g, wed).students == "free" and series_piece(led(world, alia, g, D(2027, 1, 6))) == []
    assert total_of(world, "2026-12") == 100_000 and sheet_of(world, "2026-12")["stale"] is True


def test_p3_2_pay_for_all_held_lessons_the_same_decision_does_not_move_the_sheet(world, fixed_today):
    """Pay «за все проведённые»: the three lessons of December are counted whoever has paid: 3 x 800 000 x 50 % / 12 = 100 000 before and after.  05.01 «бесплатно» -> 200, the saved sheet is not «данные изменились», 100 000."""
    g, alia, wed = december_world(world, fixed_today, "held")
    assert total_of(world, "2026-12") == 100_000
    save_month(world, "2026-12")
    fixed_today(D(2027, 1, 5))
    decide(world, g, wed, students="free")
    assert row_of(world, g, wed).students == "free"
    assert total_of(world, "2026-12") == 100_000 and sheet_of(world, "2026-12")["stale"] is False


def test_p3_3_the_first_decision_paid_over_a_closed_november_does_not_move_it(world, fixed_today):
    """The teacher adds the Wednesday 14.11 (it waits); the student of the whole month («Полный», 800 000 paid 03.11) is at the lesson Thu 12.11: 1 x 800 000 x 50 % / 12 = 33 333; the sheet of November is saved 02.12 (CLOSED).  05.12 the owner decides
    «платно» for the first time: the lessons of the series (18.11, 25.11) began before the decision and stay free, December holds the slot -> no piece in November -> 200, the sheet of November is the same 33 333 and not «данные изменились»."""
    rate_of_teacher(world)
    g = stand(world, fixed_today)
    full = student(world, fixed_today, g, "Полный", D(2026, 10, 28))
    paid(world, fixed_today, full, g, 800_000, D(2026, 11, 3))
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=make_client(world, user=world.teacher))["id"]
    assert (row_of(world, g, wed).students, row_of(world, g, wed).payroll) == ("wait", "wait")
    hold(world, fixed_today, g, THU, D(2026, 11, 12), owner(world), [full])
    fixed_today(D(2026, 12, 2))
    assert total_of(world, "2026-11") == 33_333
    save_month(world, "2026-11")
    fixed_today(D(2026, 12, 5))
    decide(world, g, wed, students="paid")
    assert row_of(world, g, wed).students == "paid"
    assert total_of(world, "2026-11") == 33_333 and sheet_of(world, "2026-11")["stale"] is False
