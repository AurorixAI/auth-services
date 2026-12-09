"""LEDGER-FREEZE, правки после проверки кода, П1 (LESSONS 241): the FIRST price of a book (a group or a student) and the taking back of such a row move the PAST (the first price acts from the start of the period that
carries it, for a package on every lesson without a price), so the measure of the saved sheets of the centre runs over ALL of them, not from the month of ``valid_from`` - and a CLOSED month refuses (409 ``PERIOD_CLOSED``).

Worlds (the clock is the clock of the test, the writes go through the routes of the product, the sheets are saved by the owner):
* «свой месяц»: the centre counts a personal month (calendar + payment date); the student comes 20.12 (the period 20.12-19.01), the group Mon / Wed / Fri has NO price, the basis «за проведённые», the pay «от цены ученика»,
  the rate 50 %, the divisor 12.  Held in December: Mon 21, Wed 23, Fri 25, Mon 28 = 4 lessons.  One lesson at the price 600 000 = 600 000 x 50 % / 12 = 25 000 -> 4 x 25 000 = 100 000; without a price 0.
* packages of 8: the group has NO price, one student (no individual price), 8 lessons of November held (02.11 ... 13.11), the sheet of November saved 27.11 and again 03.12 (CLOSED).  A package of 400 000 is 8 lessons:
  one lesson at 400 000 = 400 000 x 50 % / 8 = 25 000 -> 8 x 25 000 = 200 000; without a price 0."""
import pytest
from sqlalchemy import event

from tests.payf_helpers import D
from tests.payroll_b1_helpers import ORG, build, calc, choose, client, clock, hold, needs_pg, pg_session, save_sheet  # noqa: F401  (fixtures)
from tests.ops_helpers import new_student
from tests.test_ledger_freeze_closed_sheets_pg import API, detail, group_put, make, named, override_put, reopen_november, sheets
from tests.test_payroll_price_base_pg import NOVEMBER_LESSONS, DAY_OF, held_november
from datetime import datetime
from src.models.auth import StudentGroup

pytestmark = [needs_pg, pytest.mark.time_limit(300)]

DECEMBER_LESSONS = [("2026-12-21", "lesson-mon"), ("2026-12-23", "lesson-wed"), ("2026-12-25", "lesson-fri"), ("2026-12-28", "lesson-mon")]
PACKAGES = {"period_mode": "lessons", "lessons_per_payment": 8}


def refused(r, month, name):
    """409 ``PERIOD_CLOSED`` of ``month`` with the way back."""
    assert r.status_code == 409, r.text
    d = detail(r)
    assert name in d["message"] and "переоткройте месяц" in d["message"], d
    assert (d.get("code"), d.get("month"), d.get("can_reopen")) == ("PERIOD_CLOSED", month, True), d
    assert {"teacherId", "teacherName", "closedOn", "sheetId"} <= set(d) and d["message"].endswith("Сначала переоткройте месяц — это делает владелец или администратор с доступом к деньгам."), d          # review П5: the one form


def reopen(w, clock, month, now):
    owner = client(w, "owner")
    mine = next(s for s in sheets(w, month) if s["teacher_id"] == str(w.A.id))
    clock.set(now)
    r = owner.post(f"{API}/org/payroll-periods/{month}/reopen", json={"teacher_id": str(w.A.id), "reason": "Исправление цены", "sheet_revision": mine["revision"]})
    assert r.status_code == 200, r.text


def december_world(pg_session, clock, *, price_on=None):
    """The personal-month centre, the student of 20.12, four lessons of December held, (``price_on``: the first price 600 000 «с 10.01» written that day BEFORE the closing), the sheet of December saved 02.01 (closed)."""
    w, g, people, members = build(pg_session, clock, students=0, price=None, payers=[], block={"period_mode": "calendar", "billing_anchor": "payment_date"})
    student = new_student(pg_session, w.org, w.ids, "dec", "Ученик", "Декабрьский", g, joined=datetime(2026, 12, 20, 6, 0))
    pg_session.commit()
    member = pg_session.query(StudentGroup).filter_by(group_id=g.id, student_id=student.id).one()
    clock.set("2026-12-01 09:00")
    choose(w, "held")
    clock.set("2026-12-29 18:00")
    for day, lesson in DECEMBER_LESSONS:
        hold(w, g, [student], day, lesson)
    if price_on:
        clock.set(price_on)
        assert group_put(w, g, 600_000, valid_from="2027-01-10", correction=False).status_code == 200
    clock.set("2027-01-02 10:00")
    assert calc(w, "2026-12")["total_amount"] == (100_000 if price_on else 0)
    assert save_sheet(w, "2026-12").status_code == 201
    return w, g, member


def prices_of(w, g):
    return client(w, "owner").get(f"{API}/org/groups/{g.id}/prices").json()


def test_p1_1_the_first_price_of_a_group_from_a_future_day_moves_the_closed_december_and_is_refused(pg_session, clock):
    """№ 1: the personal month 20.12-19.01, no price, 4 lessons of December held, the sheet of December saved 02.01 (closed): 0 (4 x 0).  05.01 the FIRST price 600 000 «с 10.01» (a day after the today: the
    old measure looked at January on): the period 20.12-19.01 gets the price 600 000 -> December 4 x 600 000 x 50 % / 12 = 100 000.  The sheet moves -> 409 of 2026-12 in the window and in the write; nothing is
    written; after the reopening the write is 200, the window named the sheet, December is 100 000 and the sheet is «данные изменились»."""
    w, g, member = december_world(pg_session, clock)
    clock.set("2027-01-05 10:00")
    was = prices_of(w, g)
    for dry in (True, False):
        refused(group_put(w, g, 600_000, valid_from="2027-01-10", dry=dry, correction=False), "2026-12", "декабр")
        assert prices_of(w, g) == was and calc(w, "2026-12")["total_amount"] == 0
    reopen(w, clock, "2026-12", "2027-01-06 09:00")
    sheet_id = sheets(w, "2026-12")[0]["id"]
    window = group_put(w, g, 600_000, valid_from="2027-01-10", dry=True, correction=False)
    assert window.status_code == 200 and named(window) == {sheet_id}, window.text
    assert group_put(w, g, 600_000, valid_from="2027-01-10", correction=False).status_code == 200
    assert calc(w, "2026-12")["total_amount"] == 100_000 and sheets(w, "2026-12")[0]["stale"] is True


def test_p1_2_taking_back_the_first_future_price_moves_the_closed_december_and_is_refused(pg_session, clock):
    """№ 2: the same world, the first price 600 000 «с 10.01» written on 29.12 BEFORE the closing: the sheet of December is saved 02.01 WITH the price (4 x 25 000 = 100 000).  05.01 the owner takes the future price
    back: the periods are without a price again, December would be 0 -> 409 of 2026-12, the row stays; after the reopening 200, December 0, the sheet is «данные изменились»."""
    w, g, member = december_world(pg_session, clock, price_on="2026-12-29 19:00")
    clock.set("2027-01-05 10:00")
    row = prices_of(w, g)["history"][0]
    assert row["is_future"] is True and row["amount"] == 600_000
    r = client(w, "owner").delete(f"{API}/org/groups/{g.id}/prices/{row['id']}")
    refused(r, "2026-12", "декабр")
    assert [x["id"] for x in prices_of(w, g)["history"]] == [row["id"]]
    reopen(w, clock, "2026-12", "2027-01-06 09:00")
    assert client(w, "owner").delete(f"{API}/org/groups/{g.id}/prices/{row['id']}").status_code == 200
    assert prices_of(w, g)["history"] == [] and calc(w, "2026-12")["total_amount"] == 0 and sheets(w, "2026-12")[0]["stale"] is True


def test_p1_3_packages_the_first_price_of_a_group_moves_every_lesson_of_the_closed_november(pg_session, clock):
    """№ 3: packages of 8, no price, 8 lessons of November held, the sheet of November closed 03.12 (0).  05.12 the first price 400 000 «с 10.12»: the package finds the first price without an upper bound -> every
    lesson 25 000 -> 8 x 25 000 = 200 000.  409 of 2026-11 (window and write); after the reopening 200 and 200 000, the sheet is «данные изменились»."""
    w, g, people, members = make(pg_session, clock, price=None, block=PACKAGES, days=NOVEMBER_LESSONS[:8])
    assert calc(w)["total_amount"] == 0
    clock.set("2026-12-05 10:00")
    was = prices_of(w, g)
    for dry in (True, False):
        refused(group_put(w, g, 400_000, valid_from="2026-12-10", dry=dry, correction=False), "2026-11", "ноябр")
        assert prices_of(w, g) == was
    reopen(w, clock, "2026-11", "2026-12-04 09:00")
    clock.set("2026-12-05 10:00")
    assert group_put(w, g, 400_000, valid_from="2026-12-10", correction=False).status_code == 200
    assert calc(w)["total_amount"] == 200_000 and sheets(w)[0]["stale"] is True


def test_p1_4_packages_the_first_individual_price_of_a_student_without_any_price_is_refused(pg_session, clock):
    """№ 4: the same world (no price of the group, none of the student).  05.12 the individual price 400 000 «с 10.12»: it is the only price the student has -> as № 3: 8 x 25 000 = 200 000 from 0 -> 409 of
    2026-11 in the window and the write, nothing written; after the reopening 200 and 200 000."""
    w, g, people, members = make(pg_session, clock, price=None, block=PACKAGES, days=NOVEMBER_LESSONS[:8])
    clock.set("2026-12-05 10:00")
    was = client(w, "owner").get(f"{API}/org/memberships/{members[0].id}/price-override").json()
    for dry in (True, False):
        refused(override_put(w, members[0], 400_000, valid_from="2026-12-10", dry=dry), "2026-11", "ноябр")
        assert client(w, "owner").get(f"{API}/org/memberships/{members[0].id}/price-override").json() == was
    reopen(w, clock, "2026-11", "2026-12-04 09:00")
    clock.set("2026-12-05 10:00")
    assert override_put(w, members[0], 400_000, valid_from="2026-12-10").status_code == 200
    assert calc(w)["total_amount"] == 200_000 and sheets(w)[0]["stale"] is True


def test_p1_4b_taking_back_the_first_individual_price_is_refused(pg_session, clock):
    """№ 4б: packages of 8, no price of the group; the individual price 400 000 «с 10.12» is written 27.11 and the sheet of November is saved with it on 03.12 (200 000, closed).  05.12 the price is taken back:
    the student has no price again -> 0 -> 409 of 2026-11, the row stays; after the reopening 200 and 0."""
    w, g, people, members = make(pg_session, clock, price=None, block=PACKAGES, days=NOVEMBER_LESSONS[:8], close=False)
    clock.set("2026-11-27 19:00")
    assert override_put(w, members[0], 400_000, valid_from="2026-12-10").status_code == 200
    clock.set("2026-12-03 10:00")
    assert calc(w)["total_amount"] == 200_000 and save_sheet(w).status_code == 201
    clock.set("2026-12-05 10:00")
    c = client(w, "owner")
    row = c.get(f"{API}/org/memberships/{members[0].id}/price-override").json()["history"][0]
    refused(c.delete(f"{API}/org/memberships/{members[0].id}/price-override/{row['id']}"), "2026-11", "ноябр")
    assert [x["id"] for x in c.get(f"{API}/org/memberships/{members[0].id}/price-override").json()["history"]] == [row["id"]]
    reopen(w, clock, "2026-11", "2026-12-04 09:00")
    clock.set("2026-12-05 10:00")
    assert c.delete(f"{API}/org/memberships/{members[0].id}/price-override/{row['id']}").status_code == 200
    assert calc(w)["total_amount"] == 0


def _statements(pg_session, call):
    seen = []
    engine = pg_session.get_bind()
    spy = lambda conn, cursor, statement, params, context, executemany: seen.append(statement)
    event.listen(engine, "before_cursor_execute", spy)
    try:
        call()
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    return seen


def test_p1_5_a_price_that_is_not_the_first_is_measured_from_its_month_only(pg_session, clock):
    """№ 5: the group has the price 450 000 since 01.01 (12 lessons of November held, the sheet of November closed 03.12).  05.12 the NEW price 500 000 «с 10.12» is not the first of the book: the lessons of
    November keep 450 000 (12 x 18 750 = 225 000 before and after) -> 200, the window names no sheet, the sheet is not «данные изменились»; the candidates are the sheets from December on - NONE - so the
    write makes the same number of queries as in the same centre with no saved sheet at all (nothing was calculated for the sheet of November)."""
    w, g, people, members = make(pg_session, clock, payers=[0])
    clock.set("2026-12-05 10:00")
    assert calc(w)["total_amount"] == 225_000
    window = group_put(w, g, 500_000, valid_from="2026-12-10", dry=True, correction=False)
    assert window.status_code == 200 and named(window) == set(), window.text
    pg_session.expire_all()
    with_sheet = _statements(pg_session, lambda: group_put(w, g, 500_000, valid_from="2026-12-10", correction=False).status_code == 200 or pytest.fail("write"))
    assert calc(w)["total_amount"] == 225_000 and sheets(w)[0]["stale"] is False
    bare, bg, bpeople, bmembers = build(pg_session, clock, students=1, payers=[0])
    choose(bare, "held")
    clock.set("2026-11-27 18:00")
    held_november(bare, bg, bpeople)
    clock.set("2026-12-05 10:00")
    pg_session.expire_all()
    without = _statements(pg_session, lambda: group_put(bare, bg, 500_000, valid_from="2026-12-10", correction=False).status_code == 200 or pytest.fail("write"))
    assert len(with_sheet) == len(without), (len(with_sheet), len(without))


def test_p1_6_taking_back_a_future_price_that_is_not_the_first_is_not_measured(pg_session, clock):
    """№ 6: the price 450 000 since 01.01, a second price 500 000 «с 10.12» written 05.12 (200); taken back the same day: the book keeps its first row -> nothing of the past moves -> 200 and the sheet of November
    (closed) is not «данные изменились», 225 000 as before."""
    w, g, people, members = make(pg_session, clock, payers=[0])
    clock.set("2026-12-05 10:00")
    assert group_put(w, g, 500_000, valid_from="2026-12-10", correction=False).status_code == 200
    row = next(x for x in prices_of(w, g)["history"] if x["is_future"])
    r = client(w, "owner").delete(f"{API}/org/groups/{g.id}/prices/{row['id']}")
    assert r.status_code == 200, r.text
    assert calc(w)["total_amount"] == 225_000 and sheets(w)[0]["stale"] is False
