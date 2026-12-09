"""LEDGER-FREEZE Д (ALGO-70, LESSONS 241): a write of a price of a group / an individual price / a kind of lessons that MOVES a saved sheet of a CLOSED month of a teacher is a 409 ``PERIOD_CLOSED`` on every road
(a correction or not, the window ``dry_run`` and the write) - and the sheets the window names are the ones that change after the real write.

World of ``test_payroll_price_base_pg``: the group «Г» Mon / Wed / Fri 10:00, November 2026 (12 lessons), 450 000, the rate 50 %, the divisor 12: one student at one lesson = 450 000 x 50 % / 12 = 18 750; the
individual price 360 000 from 01.11 gives 360 000 x 50 % / 12 = 15 000 a lesson, 300 000 gives 12 500.  The sheet of November is saved on 27.11 (inside the month: not closed) and on 03.12 (the month is CLOSED).
Everything goes through the routes of the product; every expectation is worked out by hand in the comment BEFORE the request and is never adjusted to the answer."""
import pytest

from tests.payf_helpers import D, pay
from tests.payroll_b1_helpers import FRI, MON, WED, build, calc, choose, hold, save_sheet, clock, pg_session, needs_pg, client, ORG  # noqa: F401  (fixtures)
from tests.test_payroll_price_base_pg import NOVEMBER_LESSONS, DAY_OF, choose_base, held_november, override

pytestmark = [needs_pg, pytest.mark.time_limit(300)]

API = "/api/v1/auth"


# ------------------------------------------------------------------------------------------------ the world and the way of a person
def make(pg_session, clock, *, basis="held", base="student", students=1, payers=(), price=450_000, override_amount=None, paid=None, block=None, days=NOVEMBER_LESSONS, close=True, closed_at="2026-12-03 10:00"):
    """The centre; ``override_amount`` / ``paid`` - the individual price of ``people[0]`` from 01.11 and what he paid on 01.11; the lessons ``days`` are held; the sheet is saved on 27.11 and (``close``) on 03.12."""
    w, g, people, members = build(pg_session, clock, students=students, price=price, payers=list(payers), block=block)
    if override_amount is not None:
        override(w, members[0], override_amount)
    if paid:
        pay(w, members[0], paid, D(2026, 11, 1))
    choose(w, basis)
    if base != "student":
        choose_base(w, clock, base)
    clock.set("2026-11-27 18:00")
    held_november(w, g, people, days)
    assert save_sheet(w).status_code == 201
    if close:
        clock.set(closed_at)
        assert save_sheet(w).status_code == 201                      # saved after the month is over: the month is CLOSED
    return w, g, people, members


def override_put(w, member, amount, *, valid_from="2026-11-01", dry=False, correction=False, reason="Исправление договорённости"):
    body = {"amount": amount, "valid_from": valid_from, "reason": reason, "confirm_unusual": True}
    if correction:
        body.update({"correction": True, "correction_reason": "Опечатка в сумме"})
    return client(w, "owner").put(f"{API}/org/memberships/{member.id}/price-override", params={"dry_run": "true"} if dry else None, json=body)


def group_put(w, group, amount, *, valid_from="2026-01-01", dry=False, correction=True):
    body = {"amount": amount, "valid_from": valid_from, "note": "Исправление цены", "confirm_unusual": True}
    if correction:
        body.update({"correction": True, "correction_reason": "Опечатка в цене"})
    return client(w, "owner").put(f"{API}/org/groups/{group.id}/price", params={"dry_run": "true"} if dry else None, json=body)


def lesson_type_put(w, group, lesson_type, *, valid_from="2026-11-01", dry=False):
    return client(w, "owner").put(f"{API}/org/groups/{group.id}/lesson-type", params={"dry_run": "true"} if dry else None, json={"lesson_type": lesson_type, "valid_from": valid_from})


def sheets(w, month="2026-11"):
    return client(w, "owner").get(f"{ORG}/payroll/sheets", params={"month": month}).json()


def stale_map(w, months=("2026-11", "2026-12")):
    """``{sheet id: stale}`` of the saved sheets of the centre - the reading of the product that says «данные изменились»."""
    return {s["id"]: s["stale"] for month in months for s in sheets(w, month)}


def snapshot(w, members, groups):
    """What a refusal must leave as it was: the prices (individual and of the groups), the account of the students, the sheets (revision, total, stale) and the calculation."""
    c = client(w, "owner")
    return {
        "override": [c.get(f"{API}/org/memberships/{m.id}/price-override").json() for m in members],
        "group_prices": [c.get(f"{API}/org/groups/{g.id}/prices").json() for g in groups],
        "accounts": [c.get(f"{API}/org/students/{m.student_id}/memberships").json() for m in members],
        "sheets": [[(s["id"], s["revision"], s["total_amount"], s["stale"]) for s in sheets(w, month)] for month in ("2026-11", "2026-12")],
        "calc": (calc(w)["source_fingerprint"], calc(w)["total_amount"]),
    }


def detail(r):
    d = r.json()["detail"]
    return d if isinstance(d, dict) else {"message": d}


CLOSED_FIELDS = {"code", "message", "month", "can_reopen", "teacherId", "teacherName", "closedOn", "sheetId"}
CLOSED_TAIL = "Сначала переоткройте месяц — это делает владелец или администратор с доступом к деньгам."


def refused_as_closed(r, month="2026-11", title="ноябрь 2026"):
    """409 ``PERIOD_CLOSED`` of the month, ONE form for a price, a kind of lessons and a decision on a series (review П5): the fields and the text; the owner may reopen (``can_reopen``)."""
    assert r.status_code == 409, r.text
    d = detail(r)
    assert CLOSED_FIELDS <= set(d), d
    assert (d["code"], d["month"], d["can_reopen"]) == ("PERIOD_CLOSED", month, True), d
    assert d["message"] == f"Это изменение меняет зарплату за {title} ({d['teacherName']}), а она уже сохранена {d['closedOn'][8:]}.{d['closedOn'][5:7]}.{d['closedOn'][:4]}. {CLOSED_TAIL}", d
    return d


def save_of(w, teacher, month="2026-11"):
    """The owner saves the sheet of ONE teacher (``save_sheet`` takes the revision of the first sheet of the month: wrong for the second teacher)."""
    shown = calc(w, month, teacher)
    mine = next((x for x in sheets(w, month) if x["teacher_id"] == str(teacher.id)), None)
    body = {"month": month, "teacher_id": str(teacher.id), "expected_fingerprint": shown["source_fingerprint"], "confirm_open_lessons": True, **({"revision": mine["revision"]} if mine else {})}
    return client(w, "owner").post(f"{ORG}/payroll/sheets", json=body)


def reopen_november(w, clock, teacher=None):
    owner, teacher = client(w, "owner"), teacher or w.A
    mine = next(s for s in sheets(w) if s["teacher_id"] == str(teacher.id))
    clock.set("2026-12-04 09:00")
    r = owner.post(f"{API}/org/payroll-periods/2026-11/reopen", json={"teacher_id": str(teacher.id), "reason": "Исправление цены", "sheet_revision": mine["revision"]})
    assert r.status_code == 200, r.text


def named(r):
    """The sheets a window (or a write) NAMES: ``impact.stale_sheets`` (the owner sees the list), as a set of ids; its count must agree."""
    impact = r.json()["impact"]
    ids = {s["sheet_id"] for s in impact["stale_sheets"]}
    assert impact["stale_payroll_sheets"] == len(ids), impact
    return ids


def moved(before, after):
    """The sheets that were fresh and are stale now - what a write really moved."""
    return {sid for sid, stale in after.items() if stale and not before.get(sid, True)}


def invariant(w, clock, put, *, closed_months=("2026-11",)):
    """Every scenario ends with the same check (LESSONS 241 б): the window names the sheets that are stale after the real write.  A closed month refuses the window and the write alike (nothing changed);
    the month is reopened and the window and the write are made again - the set of the window is the set of the sheets that moved.  Returns the set."""
    before = stale_map(w)
    window = put(True)
    if window.status_code == 409:
        refused_as_closed(window)
        assert stale_map(w) == before
        refused_as_closed(put(False))
        assert stale_map(w) == before                          # a refusal writes nothing
        reopen_november(w, clock)
        before = stale_map(w)
        window = put(True)
    assert window.status_code == 200, window.text
    ids = named(window)
    assert stale_map(w) == before                              # the window wrote nothing
    done = put(False)
    assert done.status_code == 200, done.text
    after = stale_map(w)
    assert named(done) == ids == moved(before, after), (ids, moved(before, after))
    return ids


# ------------------------------------------------------------------------------------------------ 1-3, 5-7: the closed month refuses every kind of write
def test_s1_student_price_corrected_in_a_closed_month_window_and_write_are_refused_and_nothing_changes(pg_session, clock):
    """№ 1: от цены ученика, за все проведённые.  Student with 360 000 from 01.11, paid 360 000; 12 lessons held; the sheet of November saved 03.12 (closed).  Hand: 12 x 15 000 = 180 000 now;
    the correction 360 000 -> 300 000 from 01.11 would make it 12 x 12 500 = 150 000: the sheet moves -> 409 ``PERIOD_CLOSED`` of 2026-11 with the way to reopen, in the window and in the write; the price,
    the account, the sheets and the calculation stay exactly as they were."""
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000)
    assert calc(w)["total_amount"] == 180_000
    was = snapshot(w, members, [g])
    for dry in (True, False):
        refused_as_closed(override_put(w, members[0], 300_000, dry=dry, correction=True))
        assert snapshot(w, members, [g]) == was
    reopen_november(w, clock)                                                          # the same write in the reopened month goes through and moves the sheet
    r = override_put(w, members[0], 300_000, correction=True)
    assert r.status_code == 200, r.text
    assert calc(w)["total_amount"] == 150_000 and stale_map(w)[sheets(w)[0]["id"]] is True


def test_s2_a_debtor_without_payments_an_ordinary_backdated_price_is_refused(pg_session, clock):
    """№ 2: от цены ученика, за все проведённые.  The student has NO payments and no individual price (450 000 of the group, 12 x 18 750 = 225 000).  On 02.12 an ORDINARY write (no ``correction``: the old guard
    looked at the correction only, so it passed silently) of the individual price 300 000 from 01.11: the period of November is charged by the price of its first day, so the 12 lessons are priced 300 000 ->
    12 x 12 500 = 150 000; the sheet moves -> 409 ``PERIOD_CLOSED`` in the window and in the write, nothing changes."""
    w, g, people, members = make(pg_session, clock, closed_at="2026-12-02 10:00")
    assert calc(w)["total_amount"] == 225_000
    was = snapshot(w, members, [g])
    for dry in (True, False):
        refused_as_closed(override_put(w, members[0], 300_000, dry=dry))
        assert snapshot(w, members, [g]) == was


def test_s2b_a_price_from_the_last_lesson_of_the_period_reaches_the_next_period_only(pg_session, clock):
    """№ 2 (the date of the spec): the same student, the price 300 000 from Fri 27.11 (the last lesson of November).  A running period keeps the price of its first day (the money window says: «следующий период
    дешевле»): November stays 12 x 18 750 = 225 000, no saved sheet moves -> 200, the list is empty, the sheet is fresh (a refusal here would be a false alarm)."""
    w, g, people, members = make(pg_session, clock, closed_at="2026-12-02 10:00")
    r = override_put(w, members[0], 300_000, valid_from="2026-11-27", dry=True)
    assert r.status_code == 200 and named(r) == set(), r.text
    assert override_put(w, members[0], 300_000, valid_from="2026-11-27").status_code == 200
    assert calc(w)["total_amount"] == 225_000 and sheets(w)[0]["stale"] is False


@pytest.mark.parametrize("base, stale", [("student", True), ("group", False)])
def test_s3_group_rule_a_price_of_the_student_does_not_move_the_sheet_and_is_not_refused(pg_session, clock, base, stale):
    """№ 3: от цены группы, за все проведённые: the student's price is not in the pay (12 x 18 750 = 225 000 before and after) and not in the fingerprint -> 200, the sheet is not «данные изменились»; the same
    correction in the rule «от цены ученика» moves the sheet (180 000 -> 150 000) -> 409 (№ 1)."""
    w, g, people, members = make(pg_session, clock, base=base, override_amount=360_000, paid=360_000)
    r = override_put(w, members[0], 300_000, correction=True)
    if stale:
        refused_as_closed(r)
    else:
        assert r.status_code == 200, r.text
        assert calc(w)["total_amount"] == 225_000 and sheets(w)[0]["stale"] is False


def test_s4_group_rule_paid_basis_a_correction_that_makes_more_lessons_paid_is_refused(pg_session, clock):
    """№ 4: от цены группы, за оплаченные.  The centre pays by CALENDAR MONTHS, so the money covers DAYS, not lessons (the spec's «10 of 12» was by lessons): 360 000 a month = 12 000 a day, paid 300 000 ->
    25 days -> paid through 25.11 -> the lessons of 2, 4, 6, 9, 11, 13, 16, 18, 20, 23, 25 = 11 of 12 -> the teacher 11 x 18 750 = 206 250.  The correction to 300 000 (10 000 a day): 300 000 -> 30 days = the whole
    month, 12 lessons x 18 750 = 225 000 (+ 18 750, the lesson of 27.11): the sheet moves -> 409."""
    w, g, people, members = make(pg_session, clock, basis="paid", base="group", override_amount=360_000, paid=300_000)
    assert calc(w)["total_amount"] == 206_250
    was = snapshot(w, members, [g])
    for dry in (True, False):
        refused_as_closed(override_put(w, members[0], 300_000, dry=dry, correction=True))
        assert snapshot(w, members, [g]) == was
    reopen_november(w, clock)
    assert override_put(w, members[0], 300_000, correction=True).status_code == 200
    assert calc(w)["total_amount"] == 225_000


@pytest.mark.parametrize("base", ["student", "group"])
def test_s5_the_price_of_the_group_corrected_in_a_closed_month_is_refused_in_both_rules(pg_session, clock, base):
    """№ 5: the student pays the price of the group (no individual price).  450 000 -> 480 000 from the day of the row (01.01): 12 lessons x 480 000 x 50 % / 12 = 12 x 20 000 = 240 000 against 225 000 - the
    sheet moves in the rule «от цены ученика» AND «от цены группы» (the price of the group is in both) -> 409 in both, nothing changes."""
    w, g, people, members = make(pg_session, clock, base=base, payers=[0])
    assert calc(w)["total_amount"] == 225_000
    was = snapshot(w, members, [g])
    for dry in (True, False):
        refused_as_closed(group_put(w, g, 480_000, dry=dry))
        assert snapshot(w, members, [g]) == was


def test_s6_lessons_not_paid_the_sum_is_the_same_but_the_line_moved_the_fingerprint_decides(pg_session, clock):
    """№ 6: от цены ученика, за оплаченные: the lessons of the student are NOT paid (no money) - the sheet pays 0 and will pay 0 (the sum is the same), but the price of the line (360 000 -> 300 000) is in
    the fingerprint -> the sheet is «данные изменились» after the write -> 409 (the measure is the fingerprint, not the total)."""
    w, g, people, members = make(pg_session, clock, basis="paid", override_amount=360_000)
    assert calc(w)["total_amount"] == 0
    was = snapshot(w, members, [g])
    for dry in (True, False):
        refused_as_closed(override_put(w, members[0], 300_000, dry=dry))
        assert snapshot(w, members, [g]) == was


def test_s7_a_free_student_made_paying_in_a_closed_month(pg_session, clock):
    """№ 7: от цены группы, за все проведённые, a FREE student (0 from 01.11).  Hand: the teacher is paid the price of the group for a free student too (12 x 18 750 = 225 000), the lessons are
    «held» whatever the price: 0 -> 300 000 moves neither the pay nor the state of a lesson (the money is still 0: no lesson becomes «paid here») -> the fingerprint of the group rule stays -> 200, not stale."""
    w, g, people, members = make(pg_session, clock, base="group", override_amount=0)
    assert calc(w)["total_amount"] == 225_000
    r = override_put(w, members[0], 300_000, correction=True)
    assert r.status_code == 200, r.text
    assert calc(w)["total_amount"] == 225_000 and sheets(w)[0]["stale"] is False


# ------------------------------------------------------------------------------------------------ 9, 10: open and reopened months, the list
def test_s9_open_months_are_not_refused_the_window_names_the_sheets_and_they_are_stale_after(pg_session, clock):
    """№ 9: от цены ученика, за все проведённые.  The sheet of November saved 27.11 (INSIDE the month: not closed) and the sheet of December (two lessons, 02.12 and 04.12, saved 04.12).  The student has
    360 000 from 01.11 (no later row), so the correction 300 000 reaches December as well: both sheets move.  Hand: November 12 x 15 000 = 180 000 -> 150 000; December 2 x 15 000 = 30 000 -> 25 000.
    200; the window names exactly these two sheets; after the write both are ``stale``."""
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000, close=False)
    for day, lesson in (("2026-12-02", WED), ("2026-12-04", FRI)):
        clock.set(f"{day} 20:30")
        hold(w, g, people, day, lesson)
    clock.set("2026-12-04 21:00")
    assert save_sheet(w, "2026-12").status_code == 201
    november, december = sheets(w, "2026-11")[0], sheets(w, "2026-12")[0]
    assert (november["stale"], december["stale"]) == (False, False)
    ids = invariant(w, clock, lambda dry: override_put(w, members[0], 300_000, dry=dry, correction=True))
    assert ids == {november["id"], december["id"]}
    assert calc(w, "2026-11")["total_amount"] == 150_000 and calc(w, "2026-12")["total_amount"] == 25_000


def test_s10_the_same_write_in_a_reopened_month_goes_through_and_the_sheet_is_stale(pg_session, clock):
    """№ 10: as № 1, the owner reopened the month first: 200 and the sheet is «данные изменились» (the window named it)."""
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000)
    reopen_november(w, clock)
    ids = invariant(w, clock, lambda dry: override_put(w, members[0], 300_000, dry=dry, correction=True))
    assert ids == {sheets(w)[0]["id"]} and sheets(w)[0]["stale"] is True


# ------------------------------------------------------------------------------------------------ 11: packages
def test_s11_a_package_bought_before_the_date_of_the_price_keeps_its_price(pg_session, clock):
    """№ 11: packages of 8 lessons, the group 400 000 (a lesson 50 000), the individual 320 000 from 01.11 (a lesson 40 000), the package bought on 01.11 (320 000), 8 lessons held: 8 x 320 000 x 50 % / 8 = 160 000.
    A new individual price 280 000 from Tue 10.11 (a LATER day, not a correction): the package began on 02.11 and carries its price of 320 000 to its last lesson - nothing of it is priced by the new row, so the
    sheet does not move: 200, the window names nothing, 160 000 after."""
    w, g, people, members = make(pg_session, clock, price=400_000, override_amount=320_000, paid=320_000, block={"period_mode": "lessons", "lessons_per_payment": 8}, days=NOVEMBER_LESSONS[:8])
    assert calc(w)["total_amount"] == 160_000
    clock.set("2026-12-04 10:00")
    assert invariant(w, clock, lambda dry: override_put(w, members[0], 280_000, valid_from="2026-11-10", dry=dry)) == set()
    assert calc(w)["total_amount"] == 160_000


# ------------------------------------------------------------------------------------------------ 12: the kind of lessons
def test_s12_the_kind_of_lessons_changed_back_in_a_closed_month_is_refused_in_an_open_month_it_is_listed(pg_session, clock):
    """№ 12: the kind of lessons of the group from 01.11 (``group`` -> ``individual``).  In the CLOSED month: 409 ``PERIOD_CLOSED`` (window and write), nothing changes (the kind in the history stays ``group``).
    In an OPEN month (the sheet saved on 27.11 only): 200, the window names the sheet of November and after the write it is ``stale``."""
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000)
    c = client(w, "owner")
    was = c.get(f"{API}/org/groups/{g.id}/lesson-types").json()
    for dry in (True, False):
        r = lesson_type_put(w, g, "individual", dry=dry)          # the words and the fields of the closed month of the route (``closed_period``): the month and the teacher
        assert refused_as_closed(r)["teacherId"] == str(w.A.id)          # the one refusal of the closed month (the same fields and text as the price); the old words «Чтобы изменить вид занятий» are gone
        assert c.get(f"{API}/org/groups/{g.id}/lesson-types").json() == was
    w2, g2, people2, members2 = make(pg_session, clock, override_amount=360_000, paid=360_000, close=False)
    clock.set("2026-12-04 10:00")
    before = stale_map(w2)
    window = lesson_type_put(w2, g2, "individual", dry=True)
    assert window.status_code == 200, window.text
    ids = {s["sheet_id"] for s in window.json()["impact"]["stale_sheets"]}
    assert ids == {sheets(w2)[0]["id"]} and stale_map(w2) == before
    assert lesson_type_put(w2, g2, "individual").status_code == 200
    assert moved(before, stale_map(w2)) == ids


# ------------------------------------------------------------------------------------------------ 13: nothing to move
def test_s13_a_price_from_a_future_day_and_a_student_on_a_pause_the_whole_month_move_nothing(pg_session, clock):
    """№ 13: (а) an individual price from 01.01.2027 (a future day): no lesson of the closed November is priced by it -> 200, the list is empty, the sheet is fresh.  (б) the student is on a pause for the whole
    of November: no lesson of his is counted (12 lessons of the group, none for him) - a correction of his price from 01.11 moves no line -> 200, the list is empty."""
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000)
    clock.set("2026-12-04 10:00")
    r = override_put(w, members[0], 300_000, valid_from="2027-01-01")
    assert r.status_code == 200 and named(r) == set() and sheets(w)[0]["stale"] is False
    w2, g2, people2, members2 = build(pg_session, clock, students=2, payers=[1])
    from tests.payf_helpers import pause
    pause(w2, members2[0], D(2026, 11, 1), D(2026, 11, 30))
    choose(w2, "held")
    clock.set("2026-11-27 18:00")
    for day in NOVEMBER_LESSONS:
        hold(w2, g2, people2[1:], day, DAY_OF[day])
    assert save_sheet(w2).status_code == 201
    clock.set("2026-12-03 10:00")
    assert save_sheet(w2).status_code == 201
    calc_before = calc(w2)
    r = override_put(w2, members2[0], 300_000, dry=True, reason="Исправление договорённости")
    assert r.status_code == 200 and named(r) == set(), r.text
    assert override_put(w2, members2[0], 300_000).status_code == 200
    assert calc(w2)["source_fingerprint"] == calc_before["source_fingerprint"] and sheets(w2)[0]["stale"] is False


# ------------------------------------------------------------------------------------------------ 8: a transfer - the sheet of ANOTHER teacher
def test_s8_a_price_corrected_in_group_a_moves_the_sheet_of_the_teacher_of_group_b_the_money_carried_by_the_transfer(pg_session, clock):
    """№ 8: от цены ученика, за оплаченные.  World of ``test_transfer_proration_pg``: A (Mon / Wed / Fri 18:00, teacher 1, 450 000), B (Tue / Thu / Sat 18:00, teacher 2, 600 000); the student came to A on 11.11 (a personal
    period 11.11 - 10.12, 13 lessons), his individual price in A is 360 000 from 11.11; paid 260 000 on 11.11; transferred to B on 19.11 12:00; lessons held: A 11 13 16 18 (4 began before the transfer), B 19 21 24 26 (4).
    Hand: the share of A = 360 000 x 4/13 = 110 769 -> 111 000; carried to B 260 000 - 111 000 = 149 000.  B charges its month 600 000 over 30 days = 20 000 a day: 149 000 pays 7 days (19.11 - 25.11): the lessons of
    19, 21, 24 are paid, the one of 26 is not -> B pays the teacher 3 x 600 000 x 50 % / 12 = 75 000; A: 4 lessons paid x 15 000 = 60 000.  The correction of the price in A to 300 000 from 11.11: the share of A =
    300 000 x 4/13 = 92 308 -> 92 000, carried 168 000 = 8 days (19.11 - 26.11): the lesson of 26 is paid -> B 4 x 25 000 = 100 000 (+ 25 000); A 4 x 12 500 = 50 000 (- 10 000).  BOTH sheets move - the sheet of
    teacher 2 has no line of the membership in A (the old list missed it) -> 409, and after the reopening the window names both."""
    from decimal import Decimal

    from src.models.auth import PayrollRate
    from tests.payf_helpers import build_org
    from tests.test_transfer_proration_pg import MWF as MWF18, TTS as TTS18, member, transfer, world3

    w = build_org(pg_session)
    a, b, s, m = world3(w, clock, a=MWF18, b=TTS18, price=450_000, paid=0)
    from tests.pg_world import give_group_price
    give_group_price(pg_session, b, 600_000, valid_from=D(2026, 11, 1))
    for teacher in (w.A, w.B):
        pg_session.add(PayrollRate(org_id=w.org.id, teacher_id=teacher.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=w.owner.id))
    pg_session.commit()
    override(w, m, 360_000, "2026-11-11")
    pay(w, m, 260_000, D(2026, 11, 11))
    choose(w, "paid")
    for day, lesson in (("2026-11-11", "a3"), ("2026-11-13", "a5"), ("2026-11-16", "a1"), ("2026-11-18", "a3")):
        clock.set(f"{day} 20:30")
        hold(w, a, [s], day, lesson)
    clock.set("2026-11-19 12:00")
    transfer(w, s, a, b)
    for day, lesson in (("2026-11-19", "b4"), ("2026-11-21", "b6"), ("2026-11-24", "b2"), ("2026-11-26", "b4")):
        clock.set(f"{day} 20:30")
        hold(w, b, [s], day, lesson)
    clock.set("2026-11-27 18:00")
    assert (calc(w, teacher=w.A)["total_amount"], calc(w, teacher=w.B)["total_amount"]) == (60_000, 75_000)
    for teacher in (w.A, w.B):
        assert save_of(w, teacher).status_code == 201
    clock.set("2026-12-03 10:00")
    for teacher in (w.A, w.B):
        assert save_of(w, teacher).status_code == 201
    member_a = member(w, s, a)
    refused_as_closed(override_put(w, member_a, 300_000, valid_from="2026-11-11", dry=True, correction=True))
    refused_as_closed(override_put(w, member_a, 300_000, valid_from="2026-11-11", correction=True))
    for teacher in (w.A, w.B):                                                           # the money is not moved by a refusal
        reopen_november(w, clock, teacher)
    ids = invariant(w, clock, lambda dry: override_put(w, member_a, 300_000, valid_from="2026-11-11", dry=dry, correction=True))
    both = {x["id"] for x in sheets(w)}
    assert len(both) == 2 and ids == both
    assert (calc(w, teacher=w.A)["total_amount"], calc(w, teacher=w.B)["total_amount"]) == (50_000, 100_000)


# ------------------------------------------------------------------------------------------------ 14: the window names what the write changes - for every action above
CASES = {
    # name: (the world, the action) - the closed ones (the window and the write are refused, the month is reopened and the window is compared with what the write moved) and the open ones (200, the same comparison at once)
    "s1_student_correction": (dict(override_amount=360_000, paid=360_000), lambda w, g, m: lambda dry: override_put(w, m[0], 300_000, dry=dry, correction=True), 1),
    "s2_debtor_ordinary_backdated": (dict(), lambda w, g, m: lambda dry: override_put(w, m[0], 300_000, dry=dry), 1),
    "s3_group_rule_student_price": (dict(base="group", override_amount=360_000, paid=360_000), lambda w, g, m: lambda dry: override_put(w, m[0], 300_000, dry=dry, correction=True), 0),
    "s4_paid_basis_group_rule": (dict(basis="paid", base="group", override_amount=360_000, paid=300_000), lambda w, g, m: lambda dry: override_put(w, m[0], 300_000, dry=dry, correction=True), 1),
    "s5_group_price_student_rule": (dict(payers=[0]), lambda w, g, m: lambda dry: group_put(w, g, 480_000, dry=dry), 1),
    "s5_group_price_group_rule": (dict(base="group", payers=[0]), lambda w, g, m: lambda dry: group_put(w, g, 480_000, dry=dry), 1),
    "s6_not_paid_lessons": (dict(basis="paid", override_amount=360_000), lambda w, g, m: lambda dry: override_put(w, m[0], 300_000, dry=dry), 1),
    "s7_free_student": (dict(base="group", override_amount=0), lambda w, g, m: lambda dry: override_put(w, m[0], 300_000, dry=dry, correction=True), 0),
    "s12_kind_of_lessons": (dict(override_amount=360_000, paid=360_000), lambda w, g, m: lambda dry: lesson_type_put(w, g, "individual", dry=dry), 1),
}


@pytest.mark.parametrize("name", list(CASES))
def test_s14_the_sheets_of_the_window_are_the_sheets_that_changed_after_the_write(pg_session, clock, name):
    """№ 14: for every action of the table above: the set of the sheets the window names (after the reopening of a closed month) = the set of the sheets that were fresh and are ``stale`` after the real write;
    the number of them is the one worked out above (1 = the sheet of November, 0 = none)."""
    world, action, count = CASES[name]
    w, g, people, members = make(pg_session, clock, **world)
    ids = invariant(w, clock, action(w, g, members))
    assert len(ids) == count, (name, ids)


# ------------------------------------------------------------------------------------------------ 15: the order of the refusals
def test_s15_closed_month_first_then_the_debt_over_money_handed_out(pg_session, clock):
    """№ 15: both conditions are true.  Two students, each paid 450 000 on 01.11; the second LEFT on Wed 11.11 after the lesson (lessons of 2, 4, 6, 9, 11 = 5 of the 13 of the month) and took the refundable sum back (450 000 - 173 000 = 277 000).
    The correction of the price of the group 450 000 -> 480 000 (from the date of its row) moves the sheet of the CLOSED November AND makes the refund too big (the share of 5 lessons grows 173 000 -> 185 000 = 480 000 x 5/13,
    the refundable 277 000 -> 265 000: 12 000 of debt).  The window and the write answer ``PERIOD_CLOSED`` (not ``ISSUED_DEBTS_REQUIRED``); after the reopening the same write is ``ISSUED_DEBTS_REQUIRED`` -
    the second condition is real - and with the confirmation it goes through."""
    w, g, people, members = make(pg_session, clock, students=2, payers=[0, 1], days=[d for d in NOVEMBER_LESSONS], close=False)
    clock.set("2026-11-12 09:00")
    base = f"{API}/org/groups/{g.id}/students/{people[1].id}"
    owner = client(w, "owner")
    window = owner.get(f"{base}/leave-preview")
    assert window.status_code == 200, window.text
    money = window.json()["memberships"][0]["money"]
    assert money["refundable"] == 277_000, money          # by hand: the month has 13 lessons (Mon / Wed / Fri: 2 4 6 9 11 13 16 18 20 23 25 27 30), 5 began before: 450 000 x 5/13 = 173 077 -> 173 000 kept, refundable 450 000 - 173 000 = 277 000
    r = owner.post(f"{base}/leave", json={"settle": [{"membership_id": str(members[1].id), "action": "refund", "expected_refundable": money["refundable"], "method": "cash"}]})
    assert r.status_code == 200, r.text
    clock.set("2026-12-03 10:00")
    assert save_sheet(w).status_code == 201                      # the month is closed
    was = snapshot(w, members, [g])
    for dry in (True, False):
        refused_as_closed(group_put(w, g, 480_000, dry=dry))
        assert snapshot(w, members, [g]) == was
    reopen_november(w, clock)
    r = group_put(w, g, 480_000)
    assert r.status_code == 409 and detail(r)["code"] == "ISSUED_DEBTS_REQUIRED" and detail(r)["issued"]["total"] == 12_000, r.text


# ------------------------------------------------------------------------------------------------ the budget and the time
def _queries_of_the_measure(pg_session, clock, students: int) -> int:
    """The number of queries ``SheetFreeze`` makes (before and after a write) in a centre of ``students`` students with a saved sheet."""
    from sqlalchemy import event

    from src.auth.sheet_freeze import SheetFreeze

    w, g, people, members = make(pg_session, clock, students=students, payers=[], override_amount=360_000, days=NOVEMBER_LESSONS[:3])
    seen = []
    engine = pg_session.get_bind()
    spy = lambda conn, cursor, statement, params, context, executemany: seen.append(statement)
    pg_session.expire_all()
    event.listen(engine, "before_cursor_execute", spy)
    try:
        freeze = SheetFreeze(pg_session, w.org.id, D(2026, 11, 1)).start()
        changed = freeze.measure()
    finally:
        event.remove(engine, "before_cursor_execute", spy)
        pg_session.rollback()
    assert changed == []                                      # nothing was written between the two readings
    return len(seen)


def test_the_number_of_queries_of_the_measure_does_not_depend_on_the_number_of_students(pg_session, clock):
    """Two centres, 2 and 12 students, one saved sheet each: the same number of queries (the month is read once before and once after, whoever is in it)."""
    small = _queries_of_the_measure(pg_session, clock, 2)
    large = _queries_of_the_measure(pg_session, clock, 12)
    assert small == large and small > 0, (small, large)


@pytest.mark.load          # an ABSOLUTE bound of time: out of the general run (rule 206); run alone: scripts/test_fast.sh -m load tests/test_ledger_freeze_closed_sheets_pg.py
def test_the_window_of_a_price_in_a_centre_of_300_students_answers_within_two_seconds(pg_session, clock):
    """The window (``dry_run``) of a price of the group is the real write inside a rolled-back transaction: in a centre of 300 students with a saved (open) sheet it answers within 2 seconds (best of three); the number
    is written to ``artifacts/money1-stage/.cache/ledger-freeze/window_300.txt`` for the report."""
    import time

    w, g, people, members = make(pg_session, clock, students=300, payers=[], days=NOVEMBER_LESSONS[:3], close=False)
    for m in members[:60]:
        override(w, m, 360_000)
    clock.set("2026-12-02 10:00")
    owner, best = client(w, "owner"), None
    for _ in range(3):
        pg_session.expire_all()
        started = time.perf_counter()
        r = owner.put(f"{API}/org/groups/{g.id}/price", params={"dry_run": "true"}, json={"amount": 480_000, "valid_from": "2026-11-01", "note": "Цена", "confirm_unusual": True})
        spent = time.perf_counter() - started
        assert r.status_code == 200, r.text[:300]
        best = spent if best is None else min(best, spent)
    open("/Users/arslan/Desktop/ALGO/artifacts/money1-stage/.cache/ledger-freeze/window_300.txt", "w").write(f"{best:.2f} s best of 3; named sheets: {r.json()['impact']['stale_payroll_sheets']}\n")
    assert best < 2.0, best
