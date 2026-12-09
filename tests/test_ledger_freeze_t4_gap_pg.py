"""LEDGER-FREEZE, Т4 (09.12): the first price AFTER A GAP in the prices of a student moves the closed sheet past the measure.

The gap (packages of 8; in «свой месяц» the same leave-and-return keeps the period price of the FIRST day of the personal period - see the report, scenario not reproducible): the student has an individual price 400 000 (a package) since 01.09 (the group has NO price of its own); 20.11 (the last day of his personal period 21.10-20.11) he leaves the group and comes back 25.11 - the mark of the leaving (a row with no price from 21.11) leaves him NO price,
and the stays do not touch (23-24.11 are out) -> a NEW period 25.11-24.12 that has none.  The old measure asked «is there an EARLIER row with a price» (yes: 01.09) and measured from the month of the new row only; the calculation asks «is there a price on the day
before» (no) and gives the lessons of the gap the price that comes after it.  The new rule: no price on the day before the row (``old_books.price(.., valid_from - 1).amount is None``) -> the WHOLE book of saved sheets is measured.

World (the clock is the clock of the test, every write goes through the routes of the product, the owner saves the sheets): the centre counts «свой месяц» (the calendar + the payment date), the basis «за проведённые», the pay «от цены
ученика», the rate 50 %, the divisor 12; the student comes 21.10 (packages: 19.11); the lessons held after the return: Wed 25.11, Fri 27.11, Mon 30.11 = 3 lessons; the sheet of November is saved on 02.12 (the month is over: CLOSED).
By hand one lesson at the price 600 000 = 600 000 x 50 % / 12 = 25 000 -> 3 lessons = 75 000; without a price 0.  Packages of 8: the price of the student 400 000 is the price of a package -> one lesson 400 000 x 50 % / 8 = 25 000 -> 75 000 too."""
from datetime import datetime

import pytest
from sqlalchemy import event

from src.models.auth import StudentGroup
from tests.ops_helpers import new_student
from tests.payroll_b1_helpers import FRI, MON, WED, ORG, build, calc, choose, client, clock, hold, needs_pg, pg_session, save_sheet  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_closed_sheets_pg import API, detail, named, override_put, sheets
from tests.test_ledger_freeze_review_fix_p1_pg import PACKAGES, refused, reopen

pytestmark = [needs_pg, pytest.mark.time_limit(300)]

OWN_MONTH = {"period_mode": "calendar", "billing_anchor": "payment_date"}


def gap_world(pg_session, clock, block, price, *, gap=True, close=True, price_on=None, joined=datetime(2026, 10, 21, 6, 0)):
    """The centre of ``block``, the student of 21.10 (packages: 19.11) with the individual price ``price`` since 01.09; ``gap``: 20.11 he leaves (09:00) and comes back 25.11 (09:00) - NO price from 21.11; 25.11, 27.11 and 30.11 are held;
    ``price_on``: a second individual price (the amount, «с 10.12») written 01.12, BEFORE the closing; ``close``: the sheet of November is saved 02.12."""
    w, g, people, members = build(pg_session, clock, students=0, price=None, payers=[], block=block)
    student = new_student(pg_session, w.org, w.ids, "gap", "Ученик", "Разрывный", g, joined=joined)
    pg_session.commit()
    member = pg_session.query(StudentGroup).filter_by(group_id=g.id, student_id=student.id).one()
    clock.set("2026-11-20 08:00")
    choose(w, "held")
    assert override_put(w, member, price, valid_from="2026-09-01").status_code == 200
    owner, base = client(w, "owner"), f"{API}/org/groups/{g.id}/students/{student.id}"
    if gap:
        clock.set("2026-11-20 09:00")          # the last day of his first personal period, before the lesson of 10:00
        left = owner.post(f"{base}/leave", json={"settle": [{"membership_id": str(member.id), "action": "keep"}]})
        assert left.status_code == 200, left.text
        clock.set("2026-11-25 09:00")          # not the day of the leaving (that return undoes it); the stays do not touch and the new period begins on the return: its first day has NO price
        back = owner.post(base, params={"mode": "add"}, json={})
        assert back.status_code == 200, back.text
    clock.set("2026-11-30 18:00")
    hold(w, g, [student], "2026-11-25", WED)
    hold(w, g, [student], "2026-11-27", FRI)
    hold(w, g, [student], "2026-11-30", MON)
    if price_on:
        clock.set("2026-12-01 10:00")
        assert override_put(w, member, price_on, valid_from="2026-12-10").status_code == 200
    if close:
        clock.set("2026-12-02 10:00")
        assert calc(w)["total_amount"] == (75_000 if (price_on or not gap) else 0)
        assert save_sheet(w, "2026-11").status_code == 201
    return w, g, student, member


def history(w, member):
    return client(w, "owner").get(f"{API}/org/memberships/{member.id}/price-override").json()


def test_t4_1_packages_a_price_after_the_gap_moves_the_closed_november_and_is_refused(pg_session, clock):
    """Сценарии 1 и 3 (пакеты по 8: ученик с ценой 400 000 за пакет).  Hand BEFORE the request: 02.12 November = 3 lessons x 0 = 0 (the lessons of the gap find no price) (no price from 21.11), the sheet saved = CLOSED.  05.12 the price 400 000 «с 05.12»: the price on 04.12 is none -> the whole
    book is measured; the period 25.11-24.12 gets the first price that comes after the gap -> November = 3 x 400 000 x 50 % / 8 = 75 000 (0 -> 75 000: the sheet moves) -> 409 PERIOD_CLOSED 2026-11 in the window
    and in the write, the history of the student unchanged.  After the reopening: the window names the sheet, the write is 200, November 75 000, the sheet «данные изменились»."""
    w, g, student, member = gap_world(pg_session, clock, PACKAGES, 400_000, joined=datetime(2026, 11, 19, 6, 0))
    clock.set("2026-12-05 10:00")
    was = history(w, member)
    for dry in (True, False):
        refused(override_put(w, member, 400_000, valid_from="2026-12-05", dry=dry), "2026-11", "ноябр")
        assert history(w, member) == was
    assert calc(w)["total_amount"] == 0
    reopen(w, clock, "2026-11", "2026-12-04 09:00")
    clock.set("2026-12-05 10:00")
    sheet_id = sheets(w)[0]["id"]
    window = override_put(w, member, 400_000, valid_from="2026-12-05", dry=True)
    assert window.status_code == 200 and named(window) == {sheet_id}, window.text
    assert override_put(w, member, 400_000, valid_from="2026-12-05").status_code == 200
    assert calc(w)["total_amount"] == 75_000 and sheets(w)[0]["stale"] is True


def test_t4_2_taking_back_a_price_that_stands_after_the_gap_is_refused(pg_session, clock):
    """Сценарий 2.  The price 400 000 «с 10.12» written 01.12 (before the closing): the price on 09.12 is none, the period 25.11-24.12 takes it -> November 3 x 25 000 (400 000 x 50 % / 8 each) = 75 000, the sheet saved 02.12 with 75 000
    (CLOSED).  05.12 the price is taken back: November = 0 -> 409 PERIOD_CLOSED 2026-11, the row stays; after the reopening 200, November 0, the sheet «данные изменились»."""
    w, g, student, member = gap_world(pg_session, clock, PACKAGES, 400_000, joined=datetime(2026, 11, 19, 6, 0), price_on=400_000)
    clock.set("2026-12-05 10:00")
    row = next(x for x in history(w, member)["history"] if x["valid_from"] == "2026-12-10")
    url = f"{API}/org/memberships/{member.id}/price-override/{row['id']}"
    refused(client(w, "owner").delete(url), "2026-11", "ноябр")
    assert row["id"] in [x["id"] for x in history(w, member)["history"]] and calc(w)["total_amount"] == 75_000
    reopen(w, clock, "2026-11", "2026-12-04 09:00")
    clock.set("2026-12-05 10:00")
    assert client(w, "owner").delete(url).status_code == 200
    assert calc(w)["total_amount"] == 0 and sheets(w)[0]["stale"] is True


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


def test_t4_4_an_ordinary_change_of_the_price_is_measured_from_its_month_only(pg_session, clock):
    """Сценарий 4.  No gap: the student keeps 600 000 since 01.09 (the price exists on every day), November = 3 x 25 000 = 75 000, the sheet closed 02.12.  05.12 the NEW price 700 000 «с 10.12»: the price on 09.12
    exists -> the measure runs from December (no sheet) -> 200, the window names no sheet, November stays 75 000 and the sheet is not «данные изменились»; the write makes as many queries as the same write in the
    same centre with no saved sheet at all (the whole book is NOT read)."""
    w, g, student, member = gap_world(pg_session, clock, OWN_MONTH, 600_000, gap=False)
    clock.set("2026-12-05 10:00")
    assert calc(w)["total_amount"] == 75_000
    window = override_put(w, member, 700_000, valid_from="2026-12-10", dry=True)
    assert window.status_code == 200 and named(window) == set(), window.text
    pg_session.expire_all()
    with_sheet = _statements(pg_session, lambda: override_put(w, member, 700_000, valid_from="2026-12-10").status_code == 200 or pytest.fail("write"))
    assert calc(w)["total_amount"] == 75_000 and sheets(w)[0]["stale"] is False
    bare, bg, bstudent, bmember = gap_world(pg_session, clock, OWN_MONTH, 600_000, gap=False, close=False)
    clock.set("2026-12-05 10:00")
    pg_session.expire_all()
    without = _statements(pg_session, lambda: override_put(bare, bmember, 700_000, valid_from="2026-12-10").status_code == 200 or pytest.fail("write"))
    assert len(with_sheet) == len(without), (len(with_sheet), len(without))


def transfer_same_group(w, g, student, price):
    return client(w, "owner").post(f"{API}/org/groups/{g.id}/students/{student.id}", params={"mode": "transfer"}, json={"price_override": {"amount": price, "reason": "По договорённости"}})


def test_t4_5_a_transfer_into_the_same_group_with_a_price_after_the_gap_is_refused_without_the_gap_it_is_written(pg_session, clock):
    """Сценарий 5.  With the gap and November closed: «перевод в ту же группу» with the price 400 000 «с сегодня» (05.12): the price on 04.12 is none -> measured whole -> November 0 -> 75 000 -> 409 PERIOD_CLOSED
    2026-11, nothing written; after the reopening 200 (status «unchanged», the price written) and November 75 000.  Without the gap (the student keeps 400 000 since 01.09): the price «с сегодня» 700 000 is written
    as before (200), November stays 75 000, the sheet is not «данные изменились»."""
    w, g, student, member = gap_world(pg_session, clock, PACKAGES, 400_000, joined=datetime(2026, 11, 19, 6, 0))
    clock.set("2026-12-05 10:00")
    was = history(w, member)
    refused(transfer_same_group(w, g, student, 400_000), "2026-11", "ноябр")
    assert history(w, member) == was
    reopen(w, clock, "2026-11", "2026-12-04 09:00")
    clock.set("2026-12-05 10:00")
    r = transfer_same_group(w, g, student, 400_000)
    assert r.status_code == 200 and r.json()["status"] == "unchanged", r.text
    assert calc(w)["total_amount"] == 75_000 and sheets(w)[0]["stale"] is True
    plain, pg, pstudent, pmember = gap_world(pg_session, clock, OWN_MONTH, 600_000, gap=False)
    clock.set("2026-12-05 10:00")
    r = transfer_same_group(plain, pg, pstudent, 700_000)
    assert r.status_code == 200 and r.json()["status"] == "unchanged", r.text
    assert calc(plain)["total_amount"] == 75_000 and sheets(plain)[0]["stale"] is False
