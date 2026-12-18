"""TRANSFER-PRORATION правка 2 (04.12.2026, PostgreSQL): the exact sums of the chains the check found weak.  The world is the one of ``test_transfer_proration_pg``
(A Mon / Wed / Fri 18:00, B Tue / Thu / Sat 18:00, 700 000 a month, the student in A since Wed 11.11, paid 700 000 on 01.12; the personal period of A is 11.11 - 10.12 = 13 lessons)."""
import pytest

from tests.lesson_rules_helpers import marks_of, reconcile, save
from tests.ops_helpers import clock, needs_pg, new_group, new_slot, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, D, build_org, client
from tests.test_transfer_proration_pg import TTS, book, leave, member, slots, transfer, world3

pytestmark = needs_pg
NB = "\u00a0"

B_WED_9 = TTS + [new_slot("b3", 3, "09:00", "10:00", "2026-09-01")]          # B: Tue / Thu / Sat 18:00 + Wed 09:00


@pytest.mark.parametrize("marked", ["after", "before"])
def test_x3_there_and_back_with_the_mark_b_charges_exactly_one_lesson_of_its_share_and_a_does_not_pay_the_same_hours_twice(pg_session, clock, marked):
    # В4 (fix 4): BOTH orders of the mark - «after»: the lesson of B is marked AFTER the way back (as before); «before»: marked at 10:00, the way back at 15:00 - the window of the way back (the preview AND the answer of the saving) says
    # the carry net of the lesson of B (215 000 - 39 000 = 176 000) and is the book after the saving.
    # Wed 02.12 08:43 A -> B; the lesson of B at 09:00 is held and the student is marked «был»; 15:00 B -> A (the leaving of A is cancelled: the same stay of A).
    # A at the transfer: 9 of 13 lessons (11 13 16 18 20 23 25 27 30 Nov) = 485 000, carried 215 000.
    # B: its period 02.12 - 01.01 has 18 lessons (Wed 2 9 16 23 30, Thu 3 10 17 24 31, Sat 5 12 19 26, Tue 8 15 22 29); the stay 08:43 - 15:00 holds ONE (Wed 02.12 09:00): 700 000 x 1 / 18 = 38 889 -> 39 000.
    # Back: B gives 215 000 - 39 000 = 176 000 to A.  A: the period is whole again (700 000: the lessons of A on 02.12 are at 18:00, after the return - no hour is charged twice); money 700 000 - 215 000 + 176 000 = 661 000 -> 39 000 are not covered yet:
    # the family owes 700 000 + 39 000 = 739 000 for 700 000 paid, the 39 000 stand on the account the student is in now (A).
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, b=B_WED_9)
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    if marked == "before":
        clock.set("2026-12-02 10:00")
        reconcile(w, b, "2026-12-02", "b3", who="owner")
        save(w, b, [s], "2026-12-02", "b3", who="owner", marks=marks_of([s], first_present=1))
    clock.set("2026-12-02 15:00")
    if marked == "before":
        dry = transfer(w, s, b, a, dry=True)
        window = [x["message"] for x in dry["warnings"] if x["code"] == "transfer_balance_after"]
        assert dry["issued"]["total"] == 39_000, dry["issued"]          # Д-2а 2.6: the way back (the cancel of the leaving) is under the check of the money handed out: the 39 000 that stand on A are asked
        confirm = [{"membershipId": d["membershipId"], "debt": d["debt"]} for d in dry["issued"]["debts"]]
    done = transfer(w, s, b, a, **({"confirmDebts": confirm} if marked == "before" else {}))
    assert done["leave_undo"] is not None and done["leave_undo"]["undone"] is True
    if marked == "before":
        assert [x["message"] for x in done["warnings"] if x["code"] == "transfer_balance_after"] == window and len(window) == 1
        assert window[0].startswith(f"Деньги ученика — 176{NB}000{NB}сум — переходят") and window[0].endswith(f"неоплачено останется 39{NB}000{NB}сум"), window          # the window: the carry net of the lesson of B (215 000 - 39 000), "сразу 215 000" = the rest of the period of A charged at once, 39 000 stay unpaid ...
    else:
        reconcile(w, b, "2026-12-02", "b3", who="owner")
        save(w, b, [s], "2026-12-02", "b3", who="owner", marks=marks_of([s], first_present=1))
    mid, seg = book(w, clock, s, b)
    assert (seg.period_start, seg.period_end, seg.amount, seg.lessons_in_part, seg.lessons_in_period, seg.basis) == (D(2026, 12, 2), D(2026, 12, 2), 39_000, 1, 18, "lessons")
    assert (mid.charged, mid.transferred_in, mid.transferred_out, mid.debt, mid.advance) == (39_000, 215_000, 176_000, 0, 0)
    mother, mseg = book(w, clock, s, a)
    assert (mseg.amount, mseg.period_start, mseg.period_end) == (700_000, D(2026, 11, 11), D(2026, 12, 10)) and member(w, s, a).is_active
    assert (mother.charged, mother.transferred_out, mother.transferred_in, mother.advance, mother.debt) == (700_000, 215_000, 176_000, 0, 39_000)
    assert (mother.charged, mother.debt) == (700_000, 39_000)          # ... and the book after the saving says the same (the window 39 000 unpaid = the debt of A)
    assert mid.charged + mother.charged == 739_000 and mid.charged + mother.charged - 700_000 == mother.debt          # the family: 700 000 paid, 739 000 owed = the cycle of the moves lost nothing and added nothing


@pytest.mark.parametrize("slow", [0, 2], ids=["fast", "slow_by_2_seconds"])
def test_v1_the_sign_there_and_back_does_not_depend_on_the_speed_of_the_request(pg_session, clock, monkeypatch, slow):
    # В1 (fix 4): the line ``leave_undone`` of the journal is written WITH the moment of the action (``at=now``), so it equals the closing of the stay of B at any speed.  The journal is made slow by 2 s (the default stamp of a line is +2 s later than the
    # moment of the action): the one-day stay of B (Wed 02.12 08:43 - 12:00, its lesson of 09:00 has NO mark) charges NOTHING - the rule «a stay of one day is charged only by a mark» holds - and A is whole: 700 000 charged, carry 215 000 out and back, no debt.
    from datetime import timedelta

    from src.auth import payments_service as payments_module
    from src.auth import business_clock as bc

    if slow:
        monkeypatch.setattr(payments_module, "_utcnow", lambda: bc.utc_now() + timedelta(seconds=slow))
    w = build_org(pg_session, salt=f"tpf2-v1-{slow}")
    a, b, s, ma = world3(w, clock, b=B_WED_9)
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    clock.set("2026-12-02 12:00")
    done = transfer(w, s, b, a)
    assert done["leave_undo"] is not None and done["leave_undo"]["undone"] is True
    mid, _ = book(w, clock, s, b)
    mother, mseg = book(w, clock, s, a)
    assert (mid.charged, mid.transferred_in, mid.transferred_out) == (0, 215_000, 215_000)
    assert (mseg.amount, mother.charged, mother.transferred_out, mother.transferred_in, mother.debt, mother.advance) == (700_000, 700_000, 215_000, 215_000, 0, 0)


# ============================================================================================================ Х4: a student comes after the lesson of today

from tests.money1b_helpers import fresh_student
from tests.test_transfer_proration_pg import MWF_WED_10, period_of


def add_at(w, a, student, **body):
    r = client(w, "owner").post(f"{API}/org/groups/{a.id}/students/{student.id}", params={"mode": "add"}, json=body)
    assert r.status_code == 200, r.text
    return r.json()


COMMON = dict(period_mode="calendar", billing_anchor="fixed_day", billing_day=1)


@pytest.mark.parametrize("label, block, whole, share", [("common", COMMON, (700_000, 13, 13), (646_000, 12, 13)), ("own", {}, (700_000, None, None), (700_000, None, None))])
def test_x4_a_day_chosen_on_purpose_includes_the_lesson_of_today_the_default_begins_with_the_next_lesson(pg_session, clock, label, block, whole, share):
    # A = Mon / Fri 18:00 + Wed 10:00: December has 13 lessons (2 4 7 9 11 14 16 18 21 23 25 28 30) = 700 000 (the month 1.12 - 31.12; the personal period 02.12 - 01.01 has 13 too).  A child comes after the lesson of 10:00 of Wed 02.12 (written down at 12:00).
    # Default: the first lesson is Fri 04.12 -> the common month 12 of 13 = 646 154 -> 646 000; the personal period begins 04.12.  «Оплата с» = 02.12 chosen on purpose (it differs from the default 04.12): today's lesson is charged -> the month 13 of 13 = 700 000 / the period begins 02.12.
    for want_today, body in ((True, {"pay_from": "2026-12-02"}), (False, {})):
        w = build_org(pg_session, salt=f"tpf2-{label}{want_today}")
        a, b, s, ma = world3(w, clock, a=MWF_WED_10, paid=0, **block)
        clock.set("2026-12-02 12:00")
        new = fresh_student(w, "Новичок")
        got = add_at(w, a, new, **body)
        led, seg = book(w, clock, new, a)
        if want_today:
            assert got["billing"]["pay_from"] == "2026-12-02" and got["billing"]["explicit"] is True and led.first_billable == D(2026, 12, 2)
            assert led.charged == 700_000
            assert ((seg.amount, seg.lessons_in_part, seg.lessons_in_period) if label == "common" else (seg.amount, None, None)) == whole
            if label == "own":
                assert (seg.period_start, seg.period_end) == (D(2026, 12, 2), D(2027, 1, 1))
        else:
            assert got["billing"]["pay_from"] == "2026-12-04" and got["billing"]["explicit"] is False and led.first_billable == D(2026, 12, 4) and led.charged == 0
            if label == "common":
                assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == share


def test_x4_a_student_added_after_the_start_of_the_lesson_cannot_be_marked_at_it_the_journal_refuses(pg_session, clock):
    # the teacher cannot mark «был» a student who joined after the lesson began (12:00 > 10:00): the roster of a started lesson is frozen; so «charged from the next lesson AND marked at today's» cannot exist by the default
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=MWF_WED_10, paid=0, **COMMON)
    clock.set("2026-12-02 12:00")
    new = fresh_student(w, "Новичок")
    add_at(w, a, new)
    reconcile(w, a, "2026-12-02", "a3", who="owner")
    from tests.ops_helpers import seen_version

    body = {"lessonDate": "2026-12-02", "lessonId": "a3", "status": "completed", "records": marks_of([s, new], first_present=2), **seen_version(w, a, "2026-12-02", "a3")}
    r = client(w, "owner").post(f"{API}/org/groups/{a.id}/attendance", json=body)
    assert r.status_code == 400 and "не было в составе начатого урока" in r.text, (r.status_code, r.text)


def test_x4_marked_at_the_lesson_of_today_and_charged_from_a_later_day_the_mark_stays_and_the_lesson_is_free_for_the_payroll(pg_session, clock):
    # written down at 09:00 (before the lesson of 10:00), «Оплата с» 04.12 chosen on purpose (the 02.12 lesson is a free one): the mark «был» stays in the journal, the charge is the month from 04.12 (12 of 13 = 646 000),
    # and the payroll «по оплаченным» sees that lesson as PAID without a price (``before_start``: the day before the first charged day is a grace day, the centre carries it: the teacher is paid, the student is not charged)
    from src.models.auth import GroupAttendance

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=MWF_WED_10, paid=0, **COMMON)
    clock.set("2026-12-02 09:00")
    new = fresh_student(w, "Новичок")
    assert add_at(w, a, new, pay_from="2026-12-04")["billing"]["pay_from"] == "2026-12-04"
    clock.set("2026-12-02 12:00")
    reconcile(w, a, "2026-12-02", "a3", who="owner")
    save(w, a, [s, new], "2026-12-02", "a3", who="owner", marks=marks_of([s, new], first_present=2))
    w.db.expire_all()
    row = w.db.query(GroupAttendance).filter_by(group_id=a.id, lesson_date="2026-12-02", lesson_id="a3").one()
    assert row.records[str(new.id)] == "present"
    led, seg = book(w, clock, new, a)
    assert (led.charged, led.first_billable, seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (0, D(2026, 12, 4), 646_000, 12, 13)
    cover = led.lesson_cover(D(2026, 12, 2))
    assert (cover.paid, cover.source, cover.price) == (True, "before_start", None) and led.lesson_paid(D(2026, 12, 4)) is False


def test_x4_left_another_group_today_and_written_down_with_a_chosen_day_of_today_after_the_lesson_the_lesson_of_today_is_charged(pg_session, clock):
    # П8: the student leaves A at 12:00 and is written down in C (Wed 10:00 + Mon / Fri 18:00, 700 000, the common month) with «Оплата с» 02.12 chosen on purpose: the lesson of 10:00 of C is charged (13 of 13 = 700 000), not handed over by the moment of the leaving (it was 12 of 13 = 646 000)
    from tests.test_transfer_proration_pg import give_group_price

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=MWF_WED_10, paid=0, **COMMON)
    c = new_group(w.db, w.org, w.ids, "C", "Лицей-В", w.B, [new_slot("c1", 1, "18:00", "19:00", "2026-09-01"), new_slot("c3", 3, "10:00", "11:00", "2026-09-01"), new_slot("c5", 5, "18:00", "19:00", "2026-09-01")])
    give_group_price(w.db, c, 700_000, valid_from=D(2026, 1, 1))
    w.db.commit()
    clock.set("2026-12-02 12:00")
    leave(w, s, a)
    got = add_at(w, c, s, pay_from="2026-12-02")
    led, seg = book(w, clock, s, c)
    assert got["billing"]["pay_from"] == "2026-12-02" and got["billing"]["explicit"] is True
    assert (led.charged, seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (700_000, 700_000, 13, 13)


def test_x4_left_a_group_with_no_schedule_today_and_written_down_with_a_chosen_day_of_today_the_new_group_charges_from_today_not_from_tomorrow(pg_session, clock):
    # the way «by days» (``LedgerLoader._stays_for``, ``elsewhere``): A has NO schedule, so it charges the day he left BY THE DAY (it keeps today) and a plain adding to C would begin the day after (the old rule of the day); with «Оплата с» 02.12 chosen
    # on purpose the window says «с сегодня» - and the book agrees: C (Wed 10:00 + Mon / Fri 18:00, the common month December, 13 lessons, 700 000) charges 13 of 13 = 700 000 from 02.12, not 12 of 13 = 646 000 from 03.12 (without the day: 03.12).
    from tests.test_transfer_proration_pg import give_group_price

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=[], paid=0, **COMMON)
    c = new_group(w.db, w.org, w.ids, "C", "Лицей-В", w.B, [new_slot("c1", 1, "18:00", "19:00", "2026-09-01"), new_slot("c3", 3, "10:00", "11:00", "2026-09-01"), new_slot("c5", 5, "18:00", "19:00", "2026-09-01")])
    give_group_price(w.db, c, 700_000, valid_from=D(2026, 1, 1))
    w.db.commit()
    clock.set("2026-12-02 12:00")
    leave(w, s, a)
    got = add_at(w, c, s, pay_from="2026-12-02")
    led, seg = book(w, clock, s, c)
    assert got["billing"]["pay_from"] == "2026-12-02" and got["billing"]["explicit"] is True
    assert (seg.period_start, led.charged, seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (D(2026, 12, 1), 700_000, 700_000, 13, 13)
    assert led.first_billable == D(2026, 12, 2)


def test_x4_the_same_without_a_chosen_day_the_lesson_of_today_is_not_charged(pg_session, clock):
    from tests.test_transfer_proration_pg import give_group_price

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=MWF_WED_10, paid=0, **COMMON)
    c = new_group(w.db, w.org, w.ids, "C", "Лицей-В", w.B, [new_slot("c1", 1, "18:00", "19:00", "2026-09-01"), new_slot("c3", 3, "10:00", "11:00", "2026-09-01"), new_slot("c5", 5, "18:00", "19:00", "2026-09-01")])
    give_group_price(w.db, c, 700_000, valid_from=D(2026, 1, 1))
    w.db.commit()
    clock.set("2026-12-02 12:00")
    leave(w, s, a)
    got = add_at(w, c, s)
    led, seg = book(w, clock, s, c)
    assert got["billing"]["explicit"] is False and (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (646_000, 12, 13)


# ============================================================================================================ П2: the window is the record


def test_p2_the_day_the_window_showed_is_the_day_that_is_written_even_when_the_lesson_began_between_them(pg_session, clock):
    # A = Mon / Wed / Fri 18:00, the common month (December 13 lessons, 700 000).  17:55 Wed 02.12: the window shows «Оплата с 02.12» (the lesson of 18:00 is ahead).  18:05: the lesson began; the save sends the day the window showed:
    # it is written as it is (02.12, 13 of 13 = 700 000) - the window is the record.  A call without a day at 18:05 takes the default of THAT moment: 04.12, 12 of 13 = 646 000.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, paid=0, **COMMON)
    clock.set("2026-12-02 17:55")
    assert client(w, "owner").get(f"{API}/org/groups/{a.id}/pay-from-default").json()["default_pay_from"] == "2026-12-02"
    clock.set("2026-12-02 18:05")
    shown, bare = fresh_student(w, "Окно"), fresh_student(w, "Без даты")
    assert add_at(w, a, shown, pay_from="2026-12-02")["billing"]["pay_from"] == "2026-12-02"
    assert add_at(w, a, bare)["billing"]["pay_from"] == "2026-12-04"
    _, seg = book(w, clock, shown, a)
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (700_000, 13, 13)
    _, seg = book(w, clock, bare, a)
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (646_000, 12, 13)


# ============================================================================================================ П1: the Excel statement says what the page says


def excel_rows(w, m):
    import io

    from openpyxl import load_workbook

    r = client(w, "owner").get(f"{API}/org/memberships/{m.id}/statement/export", params={"format": "xlsx"})
    assert r.status_code == 200, r.text[:200]
    ws = load_workbook(io.BytesIO(r.content)).active
    head = next(i for i in range(1, 40) if ws.cell(i, 1).value == "Дата")
    details = next(c for c in range(1, 12) if ws.cell(head, c).value == "Подробности")          # the column moves with the money columns of the statement
    return [(ws.cell(i, 2).value, ws.cell(i, details).value or "") for i in range(head + 1, ws.max_row + 1) if ws.cell(i, 2).value]


def page_rows(w, m):
    r = client(w, "owner").get(f"{API}/org/memberships/{m.id}/statement")
    assert r.status_code == 200, r.text
    return r.json()["rows"]


def flat(text):
    return (text or "").replace(NB, " ")          # a spreadsheet cell keeps plain spaces; the words are the same


def same_words(w, m, kinds=("charge", "transfer_in", "transfer_out")):
    """Every row of the page of the given types is a row of the Excel with the same title and the same first line of the details."""
    excel = excel_rows(w, m)
    wanted = [(row["type"], row["title"], row["sub"]) for row in page_rows(w, m) if row["type"] in kinds and (row["sub"] or row["type"] != "charge")]          # an ordinary (uncut) charge is told by the words of the page's own builder (``charge_words``), not by the line of the server
    for kind, title, sub in wanted:
        assert any(t == title and d.split("\n")[0] == flat(sub) for t, d in excel), (kind, title, sub, excel)
    return wanted


def test_p1_the_excel_of_a_period_cut_by_lessons_says_what_the_page_says(pg_session, clock):
    # A leaves Wed 02.12 08:43: 9 of 13 lessons = 485 000: the page says «Стоимость 11.11–02.12» / «за 9 уроков из 13 · цена периода 700 000»; the Excel says the same words (it used to say «Период 11.11–02.12 (…)»)
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock)
    clock.set("2026-12-02 08:43")
    leave(w, s, a)
    wanted = same_words(w, ma)
    (charge,) = [x for x in wanted if x[0] == "charge"]
    assert charge[1] == "Стоимость 11.11–02.12" and charge[2] == f"за 9 уроков из 13 · цена периода 700{NB}000"


def test_p1_the_excel_of_a_cut_piece_of_the_common_month_says_what_the_page_says(pg_session, clock):
    # the common month December of A (Mon / Wed / Fri 18:00, 13 lessons), A is left on Fri 04.12 08:00: the lesson of 02.12 is held, that of 04.12 (18:00) is not: 1 of 13 = 700 000 x 1 / 13 = 53 846 -> 54 000.  A piece of a COMMON month is a
    # cell of the calendar, not a stay-cut period: the server sends NO ``sub`` for it (``sub`` = the cut of a stay, ``seg.until``), the page and the Excel both tell it by the words of the segment (``charge_words``: «Декабрь 2026 — неполный месяц
    # (с 01.12, 1 урок из 13)»).  Where the server DID send ``sub`` (the own month, the tests above) the Excel says it; here the Excel's row is exactly the segment of the page row: the same share (1 of 13) and the same 54 000.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, **COMMON)
    clock.set("2026-12-04 08:00")
    leave(w, s, a)
    december = next(row for row in page_rows(w, ma) if row["type"] == "charge" and row["title"] == "Стоимость 01.12–31.12")
    assert december["sub"] is None and december["debit"] == 54_000
    seg = december["details"]["segment"]
    assert (seg["lessons"]["in_part"], seg["lessons"]["in_period"]) == (1, 13)
    excel = excel_rows(w, ma)
    assert any(t == "Декабрь 2026 — неполный месяц (с 01.12, 1 урок из 13)" for t, _ in excel), excel
    same_words(w, ma)                                              # every row of the page that carries ``sub`` is in the Excel with the same words (here none does, the rows are by the segment)


def test_p1_a_package_sends_no_sub_of_the_charge_and_the_excel_has_its_row_all_the_same(pg_session, clock):
    # a package (10 lessons for 700 000): the rows of the charge are told by the page's own words - the server sends NO ``sub`` for them (the page and the Excel cannot differ by a line the server never wrote)
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, period_mode="lessons", lessons_per_payment=10)
    clock.set("2026-12-02 19:00")
    reconcile(w, a, "2026-12-02", "a3", who="owner")
    save(w, a, [s], "2026-12-02", "a3", who="owner", marks=marks_of([s], first_present=1))          # one lesson counted (Wed 02.12 18:00): the package has a charge to show
    clock.set("2026-12-04 08:00")
    leave(w, s, a)
    charges = [row for row in page_rows(w, ma) if row["type"] == "charge"]
    assert charges and all(not row["sub"] for row in charges), [(row["title"], row["sub"]) for row in charges]
    excel = excel_rows(w, ma)
    assert any(t == "Пакет уроков 02.12–02.12 (1 из 10 уроков)" for t, _ in excel), excel          # the Excel tells the package by its own words (the page: «Стоимость: пакет №1 (02.12)» + the words of the page's builder)


def test_p1_the_excel_of_a_period_cut_by_days_says_what_the_page_says(pg_session, clock):
    # a group with no schedule: 11.11 - 25.11 = 15 days of 30 = 350 000
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=[], pay_on="2026-11-12")
    clock.set("2026-11-25 08:00")
    leave(w, s, a)
    (charge,) = [x for x in same_words(w, ma) if x[0] == "charge"]
    assert charge[2] and "15 дней из 30" in charge[2]


def test_p1_the_excel_of_the_receiving_group_of_a_transfer_says_what_the_page_says(pg_session, clock):
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock)
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    clock.set("2026-12-04 12:00")
    wanted = same_words(w, member(w, s, b))
    assert [x[0] for x in wanted].count("transfer_in") == 1
    same_words(w, ma)                                  # the old group: the cut period and the line of the money that went


# ============================================================================================================ П4 (Ф10): a transfer BACK into a group the student already had


@pytest.mark.parametrize("label, block, paid, line", [
    # the common month: the new stay of A is charged from its first lesson from the moment (Fri 04.12): December of A = 13 lessons, 12 of them from 04.12 = 700 000 x 12 / 13 = 646 154 -> 646 000; the money that comes back: 269 000 - 50 000 (B charged one lesson of its 14) = 219 000
    ("common-with-money", COMMON, 700_000, f"В «Лицей-А» с 04.12: 646{NB}000, к оплате 427{NB}000"),
    ("common-no-money", COMMON, 0, f"В «Лицей-А» с 04.12: 646{NB}000, к оплате 646{NB}000"),
    # the personal month: the return is INSIDE the period of A (11.11 - 10.12, 13 lessons): a BRIDGE - the line names the dates of THAT period (it is in the account already: not «с 04.12»); the rest of it (700 000 - 431 000 = 269 000) is charged at once; with money: 219 000 come back, 50 000 stay unpaid (the lesson of B)
    ("own-with-money", {}, 700_000, f"Деньги ученика — 219{NB}000{NB}сум — переходят в группу «Лицей-А»: сразу 269{NB}000{NB}сум пойдут на остаток месяца; неоплачено останется 50{NB}000{NB}сум"),
    ("own-no-money", {}, 0, f"В «Лицей-А» остаток периода 11.11–13.12: 269{NB}000, к оплате 269{NB}000"),      # no money at all: the personal period has no payment date, its end is the ledger's own (13.12), the line names it as the statement does
])
def test_p4_a_transfer_back_after_the_lesson_keeps_the_line_of_the_window_and_names_the_day_of_the_new_stay(pg_session, clock, label, block, paid, line):
    # A (Mon / Wed / Fri 18:00, 700 000) -> B (Tue / Thu / Sat 18:00) on Mon 30.11 08:43: A keeps 8 of 13 lessons (11 13 16 18 20 23 25 27 Nov) = 431 000; B -> A on Wed 02.12 20:00 (the lesson of A of 18:00 began before the moment)
    w = build_org(pg_session, salt=f"tpf2-{label}")
    a, b, s, ma = world3(w, clock, paid=paid, pay_on="2026-11-12", **block)
    clock.set("2026-11-30 08:43")
    transfer(w, s, a, b)
    clock.set("2026-12-02 20:00")
    dry = transfer(w, s, b, a, dry=True)
    real = transfer(w, s, b, a)
    for answer in (dry, real):
        assert [x["message"] for x in answer["warnings"] if x["code"] == "transfer_balance_after"] == [line]
    assert member(w, s, a).periods[-1].billing_from == D(2026, 12, 4)


# ============================================================================================================ П8 (Ф6): a «Оплата с» chosen by the owner goes on, a day written by a transfer of TODAY does not


def test_p8_a_day_chosen_for_a_return_goes_on_to_the_next_group_though_the_stay_was_opened_by_a_transfer_long_ago(pg_session, clock):
    # 16.11 A -> B (a transfer, two weeks ago); 01.12 he leaves B; 02.12 09:30 comes back to B with «Оплата с 15.12» chosen by the owner, 10:00 B -> C: the day 15.12 is the owner's decision and goes on to C
    # (before: any stay opened by ANY transfer and reopened today dropped the day, C was charged from its own first lesson)
    from tests.test_transfer_proration_pg import give_group_price

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, paid=0)
    c = new_group(w.db, w.org, w.ids, "C", "Лицей-В", w.B, [new_slot("c1", 1, "18:00", "19:00", "2026-09-01"), new_slot("c3", 3, "18:00", "19:00", "2026-09-01"), new_slot("c5", 5, "18:00", "19:00", "2026-09-01")])
    give_group_price(w.db, c, 700_000, valid_from=D(2026, 1, 1))
    w.db.commit()
    clock.set("2026-11-16 12:00")
    transfer(w, s, a, b)
    clock.set("2026-12-01 09:00")
    leave(w, s, b)
    clock.set("2026-12-02 09:30")
    add_at(w, b, s, pay_from="2026-12-15")          # a return on ANOTHER day (the same day it would be the cancel of the leaving, which takes no new day: LEAVE_UNDO_NO_START)
    clock.set("2026-12-02 10:00")
    transfer(w, s, b, c)
    assert member(w, s, c).periods[-1].billing_from == D(2026, 12, 15)


def test_p8_a_day_written_by_a_transfer_of_today_does_not_go_on_a_chain_a_b_c_of_one_day(pg_session, clock):
    # A -> B 08:43 (B charges from its first lesson Thu 03.12 18:00: written by the transfer itself), B -> C 10:00 the same day: that day is not a choice of the owner - C begins with ITS first lesson from the moment (Thu 03.12 for Tue / Thu / Sat... here Mon / Wed / Fri 18:00: Wed 02.12 18:00)
    from tests.test_transfer_proration_pg import give_group_price

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, paid=0)
    c = new_group(w.db, w.org, w.ids, "C", "Лицей-В", w.B, [new_slot("c1", 1, "18:00", "19:00", "2026-09-01"), new_slot("c3", 3, "18:00", "19:00", "2026-09-01"), new_slot("c5", 5, "18:00", "19:00", "2026-09-01")])
    give_group_price(w.db, c, 700_000, valid_from=D(2026, 1, 1))
    w.db.commit()
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    assert member(w, s, b).periods[-1].billing_from == D(2026, 12, 3)
    clock.set("2026-12-02 10:00")
    transfer(w, s, b, c)
    assert member(w, s, c).periods[-1].billing_from is None          # C: its first lesson from the moment is TODAY's 18:00 - nothing is written, the stay is charged from its own day


def test_p8_the_second_stay_in_a_group_after_a_cancelled_transfer_is_charged_by_the_schedule_between_its_own_moments(pg_session, clock):
    # B = Tue / Thu / Sat 18:00 + Wed 16:00.  Wed 02.12: A -> B 08:43; B -> A 12:00 (the leaving of A is cancelled: the first stay of B is a stay of no lesson, it charges nothing); A -> B 13:00 (the second stay);
    # B -> C 17:00.  The lesson of B at 16:00 lies in the SECOND stay (13:00 - 17:00): B charges ONE lesson of its period 02.12 - 01.01 (18 lessons: Wed 2 9 16 23 30, Thu 3 10 17 24 31, Sat 5 12 19 26, Tue 8 15 22 29): 700 000 x 1 / 18 = 38 889 -> 39 000.
    # The moment of the cancelled leaving (12:00) is not the end of the second stay: B does not lose the lesson, nor charges the first stay.
    from tests.test_transfer_proration_pg import give_group_price

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, b=TTS + [new_slot("b3", 3, "16:00", "17:00", "2026-09-01")], paid=0)
    c = new_group(w.db, w.org, w.ids, "C", "Лицей-В", w.B, slots((1, 3, 5), prefix="c"))
    give_group_price(w.db, c, 700_000, valid_from=D(2026, 1, 1))
    w.db.commit()
    for hhmm, source, target in (("08:43", a, b), ("12:00", b, a), ("13:00", a, b), ("17:00", b, c)):
        clock.set(f"2026-12-02 {hhmm}")
        transfer(w, s, source, target)
    led, seg = book(w, clock, s, b)
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period, led.charged) == (39_000, 1, 18, 39_000)


# ============================================================================================================ П7 (А7 through the API and the clock): written down at 09:00, the lesson of 10:00 is not marked, taken out at 12:00


@pytest.mark.parametrize("label, block, share, lessons", [("common", COMMON, 54_000, 13), ("own", {}, 50_000, 14)])
def test_p7_written_down_before_the_lesson_taken_out_after_it_with_no_mark_pays_one_lesson_the_window_is_the_record_the_refund_is_the_rest(pg_session, clock, label, block, share, lessons):
    # A = Mon / Fri 18:00 + Wed 10:00, 700 000.  Wed 02.12: the student is written down at 09:00 (the lesson of 10:00 is the first one), pays 700 000 at 09:10, the lesson is held by nobody's mark, he is taken out at 12:00.
    # The common month December: 13 lessons (2 4 7 9 11 14 16 18 21 23 25 28 30) -> 700 000 x 1 / 13 = 53 846 -> 54 000; the personal period 02.12 - 01.01: 14 lessons (the same and Fri 01.01) -> 700 000 x 1 / 14 = 50 000.
    # The window of the leaving says the same share and the advance 700 000 - share; the record equals the window; the refund of the advance is allowed up to it, a rouble more is refused.
    w = build_org(pg_session, salt=f"tpf2-{label}")
    a, b, s, ma = world3(w, clock, a=MWF_WED_10, paid=0, **block)
    new = fresh_student(w, "Один урок")
    clock.set("2026-12-02 09:00")
    add_at(w, a, new, pay_from="2026-12-02")
    mn = member(w, new, a)
    clock.set("2026-12-02 09:10")
    r = client(w, "owner").post(f"{API}/org/memberships/{mn.id}/payments", json={"amount": 700_000, "paid_on": "2026-12-02", "method": "cash"})
    assert r.status_code == 201, r.text
    clock.set("2026-12-02 12:00")
    r = client(w, "owner").get(f"{API}/org/groups/{a.id}/students/{new.id}/leave-preview")
    assert r.status_code == 200, r.text
    (item,) = r.json()["memberships"]
    window = item["money"]
    assert (window["charged_after_leave"], window["advance"]) == (share, 700_000 - share)
    leave(w, new, a, expected_advance=window["advance"], expected_unpaid=window["unpaid"], expected_as_of="2026-12-02")
    led, seg = book(w, clock, new, a)
    assert (led.charged, led.advance, led.debt) == (share, 700_000 - share, 0)
    assert (seg.lessons_in_part, seg.lessons_in_period, seg.amount) == (1, lessons, share)
    over = client(w, "owner").post(f"{API}/org/memberships/{mn.id}/refunds", json={"amount": 700_000 - share + 1, "method": "cash", "reason": "ученик ушёл"})
    assert over.status_code == 422 and over.json()["detail"]["refundable"] == 700_000 - share
    ok = client(w, "owner").post(f"{API}/org/memberships/{mn.id}/refunds", json={"amount": 700_000 - share, "method": "cash", "reason": "ученик ушёл"})
    assert ok.status_code == 201, ok.text


# ============================================================================================================ П2: the screen always sends the day it SHOWED - both routes (one student, a bulk adding)


def add_bulk(w, a, students, **body):
    r = client(w, "owner").post(f"{API}/org/groups/{a.id}/students/bulk", json={"student_ids": [str(x.id) for x in students], **body})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("route", ["one", "bulk"])
def test_p2_a_day_equal_to_the_default_of_the_save_behaves_as_the_default_and_a_different_one_is_applied_as_is(pg_session, clock, route):
    # A = Mon / Fri 18:00 + Wed 10:00, the common month December (13 lessons, 700 000), Wed 02.12 12:00: the lesson of 10:00 began, the default is Fri 04.12 (12 of 13 = 646 000).
    # sent = 04.12 (what the window showed, = the default): NOT a decision of the staff - billing_from is the default one, nothing extra is charged (646 000), «explicit» is false (so it is not «chosen on purpose» for the transfer that follows);
    # sent = 02.12 (differs): applied as it is - 13 of 13 = 700 000, explicit true.
    w = build_org(pg_session, salt=f"tpf2-{route}")
    a, b, s, ma = world3(w, clock, a=MWF_WED_10, paid=0, **COMMON)
    clock.set("2026-12-02 12:00")
    same, other, bare = fresh_student(w, "Как окно"), fresh_student(w, "Другая дата"), fresh_student(w, "Без даты")
    for student, body in ((same, {"pay_from": "2026-12-04"}), (other, {"pay_from": "2026-12-02"}), (bare, {})):
        if route == "one":
            billing = add_at(w, a, student, **body)["billing"]
            assert billing["explicit"] is (student is other) and billing["pay_from"] == body.get("pay_from", "2026-12-04")
        else:
            add_bulk(w, a, [student], **body)
    for student, amount, part, day in ((same, 646_000, 12, D(2026, 12, 4)), (bare, 646_000, 12, D(2026, 12, 4)), (other, 700_000, 13, D(2026, 12, 2))):
        _, seg = book(w, clock, student, a)
        assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (amount, part, 13)
        assert member(w, student, a).periods[-1].billing_from == day


# ============================================================================================================ В2 (fix 4): the day the window showed is not refused by the checks of an EXPLICIT day


@pytest.mark.parametrize("route", ["one", "bulk"])
def test_v2_a_return_on_the_day_of_the_leaving_without_the_cancel_takes_the_default_day_the_server_itself_offered(pg_session, clock, route):
    # A = Mon / Wed / Fri 18:00, 700 000 paid on 01.12.  Wed 02.12 12:00 he is taken out (his stay is charged: 9 lessons of 13 before the moment ... the money stays an advance), then a refund of the advance (1 000) is written: after it the leaving is NOT cancelled
    # (``LEAVE_UNDO``: «вернули аванс»), the return is the ordinary adding.  The default «Оплата с» is TODAY 02.12 (the lesson of 18:00 begins after the moment) - the very day the window shows and the screen sends.
    # An explicit day that differs and is not after the earlier stay (01.12) is refused as before (PAY_FROM_RANGE), a day that is NOT the default and is later (04.12) is applied as chosen; the default day itself is accepted (it was refused: «не раньше 03.12»).
    w = build_org(pg_session, salt=f"tpf2-v2-{route}")
    a, b, s, ma = world3(w, clock)
    clock.set("2026-12-02 12:00")
    leave(w, s, a)
    refund = client(w, "owner").post(f"{API}/org/memberships/{member(w, s, a).id}/refunds", json={"amount": 1_000, "method": "cash", "reason": "ученик ушёл"})
    assert refund.status_code == 201, refund.text
    if route == "one":
        bad = client(w, "owner").post(f"{API}/org/groups/{a.id}/students/{s.id}", params={"mode": "add"}, json={"pay_from": "2026-12-01"})
        assert bad.status_code == 422 and bad.json()["detail"]["code"] == "PAY_FROM_RANGE", bad.text          # a day that is not the default: the check works as before
        assert not member(w, s, a).is_active
        billing = add_at(w, a, s, pay_from="2026-12-02")["billing"]
        assert billing["pay_from"] == "2026-12-02" and billing["explicit"] is False and billing["default_pay_from"] == "2026-12-02"
    else:
        add_bulk(w, a, [s], pay_from="2026-12-02")
    assert member(w, s, a).is_active and member(w, s, a).periods[-1].billing_from is None          # the default day: nothing is written
