"""LEDGER-FREEZE, пачка Г2 (деньги части В, тупики и цена списка, доработки части Б): the scenarios by the way of a person (the routes of the product); the expectation is counted by hand from the calendar.

World = that of the part В (``test_ledger_freeze_v_pg``): November 2026 (1.11 is a Sunday), «5А» Tue + Thu 15:00, 800 000, the common month, 8 lessons, the lesson of the month = 800 000 / 8 = 100 000.  Alia is written down Wed 11.11:
5 of 8 = 500 000.  The Wednesday written down 14.11 «with 18.11» (18, 25.11) is the series; «платно» = 2 x 100 000 = 200 000 for Alia."""
import pytest

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from src.auth import money_reconcile as mr
from src.auth import pay_tails_report as report
from tests.money1b_helpers import add, clock_at, set_schedule
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import D, THU, TUE, led, leave, no_exams, paid, stand, student  # noqa: F401
from tests.test_ledger_freeze_b_pg import due_of  # noqa: F401
from tests.test_ledger_freeze_v_pg import add_series, decide, hold, pair_states, row_of, series_piece
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, settings_block  # noqa: F401  (fixture)
from tests.test_pay_tails_money_pg import forgive

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def alia_only(w, fixed_today, pay=500_000):
    g = stand(w, fixed_today)
    alia = student(w, fixed_today, g, "Аля", D(2026, 11, 11), pay_from="2026-11-11")
    paid(w, fixed_today, alia, g, pay, D(2026, 11, 11))
    return g, alia


def decided_paid(w, fixed_today, g, entry, hhmm="15:00", day=D(2026, 11, 14)):
    """The series is made «платно» on ``day`` at ``hhmm`` by one of the two ways: the window of adding (``add``) or the decision after a free adding (``decide``)."""
    if entry == "add":
        with clock_at(hhmm):
            return add_series(w, fixed_today, g, day, "2026-11-18", students="paid", payroll="include")["id"]
    lesson = add_series(w, fixed_today, g, day, "2026-11-18")["id"]
    with clock_at(hhmm):
        out = decide(w, g, lesson, students="paid", payroll="include")
    assert "issued" not in out
    return lesson


# ---------------------------------------------------------------------------------------------------------------- п. 6: прощение до первого урока
def test_g2_6_a_forgiveness_after_the_decision_lies_on_the_new_lessons_before_the_first_lesson(world, fixed_today):
    # hand: decision 14.11 15:00 «платно»: the piece 2 x 100 000 = 200 000 is a debt from the decision (first lesson 18.11).  The forgiveness of 15.11 on 200 000 lies on it: debt 0, forgiven 200 000.  100 000 -> debt 100 000.
    g, alia = alia_only(world, fixed_today)
    decided_paid(world, fixed_today, g, "add")
    fixed_today(D(2026, 11, 15))
    forgive(world, alia, g, 200_000)
    after = led(world, alia, g, D(2026, 11, 15))
    assert (after.debt, after.written_off) == (0, 200_000) and series_piece(after) == [(200_000, ["18.11", "25.11"], 0)]


def test_g2_6_a_smaller_forgiveness_leaves_the_rest_of_the_debt(world, fixed_today):
    g, alia = alia_only(world, fixed_today)
    decided_paid(world, fixed_today, g, "add")
    fixed_today(D(2026, 11, 15))
    forgive(world, alia, g, 100_000)
    after = led(world, alia, g, D(2026, 11, 15))
    assert (after.debt, after.written_off) == (100_000, 100_000)


def test_g2_6_a_forgiveness_of_the_period_entered_before_the_decision_does_not_lie_on_the_piece(world, fixed_today):
    # hand: Alia pays 300 000 of 500 000 (debt 200 000); the forgiveness of 200 000 on 14.11 10:00 covers the PERIOD; the decision at 15:00 of the same day: the piece 200 000 stays a debt, nothing of the forgiveness is moved to it.
    g, alia = alia_only(world, fixed_today, pay=300_000)
    fixed_today(D(2026, 11, 14))
    with clock_at("10:00"):
        forgive(world, alia, g, 200_000)
    decided_paid(world, fixed_today, g, "add")
    after = led(world, alia, g, D(2026, 11, 14))
    assert (after.debt, after.written_off) == (200_000, 200_000) and series_piece(after) == [(200_000, ["18.11", "25.11"], 200_000)]


def test_g2_6_paid_free_paid_before_the_first_lesson_a_forgiveness_between_does_not_lie_on_the_new_piece(world, fixed_today):
    # hand: «платно» 14.11, forgiveness 15.11 on 200 000 (debt 0), «бесплатно» 16.11, «платно» 17.11: the forgiveness is older than the new charge -> it lies nowhere: debt 200 000, forgiven 0, the term from 17.11 (+4 = 21.11)
    g, alia = alia_only(world, fixed_today)
    lesson = decided_paid(world, fixed_today, g, "add")
    fixed_today(D(2026, 11, 15))
    forgive(world, alia, g, 200_000)
    fixed_today(D(2026, 11, 16))
    decide(world, g, lesson, students="free")
    mid = led(world, alia, g, D(2026, 11, 16))
    assert (mid.debt, series_piece(mid)) == (0, [])
    fixed_today(D(2026, 11, 17))
    decide(world, g, lesson, students="paid")
    after = led(world, alia, g, D(2026, 11, 17))
    assert (after.debt, after.written_off, after.advance) == (200_000, 0, 0)
    assert due_of(world, alia, g, D(2026, 11, 17)) == ("due", 200_000, 0, D(2026, 11, 21), 0)


# ---------------------------------------------------------------------------------------------------------------- п. 7: возврат до решения
def refund_at(w, fixed_today, alia, g, amount, day, hhmm, *, effective_on=None, expect=201):
    fixed_today(day)
    body = {"amount": amount, "method": "cash", "reason": "ученик просит"}
    if effective_on:
        body["effective_on"] = effective_on.isoformat()
    with clock_at(hhmm):
        r = owner(w).post(f"{API}/org/memberships/{membership(w, alia, g).id}/refunds", json=body)
    assert r.status_code == expect, r.text
    return r


def nothing_over(w, alia, g, day):
    w.db.expire_all()
    (entry,) = ls.LedgerLoader(w.db, str(w.org.id), day).run([membership(w, alia, g).id])
    assert bl.outflows_over_limit(entry.inp) == ()
    assert report.dump(w.db, [w.org.id], day)["refunds_over_limit"] == []
    out = mr.run(w.db, apply=True, only=[w.org.id])
    assert [i for i in out["items"] if i["invariant"] in ("I-2", "I-7")] == [], out["items"]


@pytest.mark.parametrize("entry", ["add", "decide"])
def test_g2_7_case1_a_refund_before_the_day_of_the_decision_is_not_spoiled_by_it(world, fixed_today, entry):
    # hand: Alia pays 700 000 (period 500 000 + advance 200 000); refund 200 000 Fri 13.11; «платно» Sat 14.11 15:00: the world of 13.11 has NO piece -> over 0; she owes 200 000 from 14.11, the term 18.11; the night and the report are silent
    g, alia = alia_only(world, fixed_today, pay=700_000)
    refund_at(world, fixed_today, alia, g, 200_000, D(2026, 11, 13), "12:00")
    decided_paid(world, fixed_today, g, entry)
    fixed_today(D(2026, 11, 14))
    after = led(world, alia, g, D(2026, 11, 14))
    assert after.debt == 200_000 and series_piece(after) == [(200_000, ["18.11", "25.11"], 200_000)]
    assert due_of(world, alia, g, D(2026, 11, 14)) == ("due", 200_000, 0, D(2026, 11, 18), 0)
    nothing_over(world, alia, g, D(2026, 11, 14))


@pytest.mark.parametrize("entry", ["add", "decide"])
def test_g2_7_case2_a_refund_of_the_same_day_before_the_moment_of_the_decision(world, fixed_today, entry):
    # hand: refund 200 000 on 14.11 at 10:00, «платно» the same day at 15:00: by MOMENTS the refund is earlier -> over 0, no block, debt 200 000
    g, alia = alia_only(world, fixed_today, pay=700_000)
    refund_at(world, fixed_today, alia, g, 200_000, D(2026, 11, 14), "10:00")
    decided_paid(world, fixed_today, g, entry)
    fixed_today(D(2026, 11, 14))
    assert led(world, alia, g, D(2026, 11, 14)).debt == 200_000
    nothing_over(world, alia, g, D(2026, 11, 14))


def test_g2_7_case3_a_refund_after_the_decision_is_judged_with_the_piece(world, fixed_today):
    # hand: «платно» 14.11 15:00, Alia 700 000 paid = 500 000 + 200 000 of the piece: can be returned 700 000 - 700 000 = 0 -> the refund 14.11 16:00 is refused
    g, alia = alia_only(world, fixed_today, pay=700_000)
    decided_paid(world, fixed_today, g, "add")
    r = refund_at(world, fixed_today, alia, g, 200_000, D(2026, 11, 14), "16:00", expect=422)
    assert r.json()["detail"]["code"] == "REFUND_EXCEEDS_ADVANCE" and r.json()["detail"]["refundable"] == 0


def test_g2_7_case4_a_refund_dated_before_the_decision_but_entered_after_it_is_refused(world, fixed_today):
    # hand: «платно» 14.11; a refund dated 12.11 entered 16.11: what can be returned at the entry = 700 000 - 700 000 = 0 -> refused
    g, alia = alia_only(world, fixed_today, pay=700_000)
    decided_paid(world, fixed_today, g, "add")
    r = refund_at(world, fixed_today, alia, g, 200_000, D(2026, 11, 16), "12:00", effective_on=D(2026, 11, 12), expect=422)
    assert r.json()["detail"]["code"] == "REFUND_EXCEEDS_ADVANCE" and r.json()["detail"]["refundable"] == 0


# ---------------------------------------------------------------------------------------------------------------- п. 8: выходной во входе книги
def test_g2_8_a_day_off_written_beforehand_is_not_in_the_block_nor_in_the_account(world, fixed_today):
    # hand: the day off of 25.11 is written first; the Wednesday 14.11 «платно»: the block names 18.11 only (1 lesson), the account after the writing has 1 x 100 000 - one number in both
    g, alia = alia_only(world, fixed_today)
    fixed_today(D(2026, 11, 13))
    r = owner(world).post(f"{API}/org/days-off", json={"dateFrom": "2026-11-25", "dateTo": "2026-11-25", "reason": "Хайит"})
    assert r.status_code == 201, r.text
    probe = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include", dry=True)
    assert probe["newLessons"]["dates"] == ["2026-11-18"] and probe["newLessons"]["datesText"] == "ср 18.11"
    made = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")
    assert made["newLessons"]["dates"] == ["2026-11-18"]
    after = led(world, alia, g, D(2026, 11, 14))
    assert series_piece(after) == [(100_000, ["18.11"], 100_000)]


# ---------------------------------------------------------------------------------------------------------------- пп. 9-11: тупики и цена списка
def waiting_series(w):
    r = owner(w).get(f"{API}/org/one-off-decisions")
    assert r.status_code == 200, r.text
    return [i for i in r.json()["items"] if i["kind"] == "series"]


def sheet_body(w, month="2026-11"):
    from tests.test_ledger_freeze_v_pg import pair_states

    _, sheet = pair_states(w, day_from=month)
    return {"month": month, "teacher_id": str(w.teacher.id), "expected_fingerprint": sheet["source_fingerprint"]}


def test_g2_9_a_waiting_series_of_an_archived_group_is_in_the_list_decided_and_the_sheet_is_saved(world, fixed_today):
    # hand: the teacher added the Wednesday 14.11 (wait); 18.11 is held (Alia, Полный: 2 pairs); both leave 20.11; the group goes to the archive.  The series is in the list (1 lesson date 18.11, 2 students), the sheet of November is refused
    # (SERIES_NOT_DECIDED, 1 lesson waits); the owner decides «бесплатно / включить» -> the sheet is saved.
    from tests.test_pay_tails_archive_pg import archive
    from tests.test_ledger_freeze_v_pg import alia_world

    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=make_client(world, user=world.teacher))["id"]
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia, full])
    leave(world, fixed_today, g, alia, D(2026, 11, 20), refund=200_000)            # 3 of 8 = 300 000 charged of 500 000
    leave(world, fixed_today, g, full, D(2026, 11, 20), refund=200_000)            # 6 of 8 = 600 000 charged of 800 000
    archive(world, g)
    fixed_today(D(2026, 11, 27))
    (item,) = waiting_series(world)
    assert (item["groupId"], item["lessonId"], item["studentsTotal"], item["dates"]) == (str(g.id), wed, 2, ["2026-11-18"])
    r = owner(world).post(f"{API}/org/payroll/sheets", json=sheet_body(world))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "SERIES_NOT_DECIDED" and r.json()["detail"]["count"] == 1, r.text
    decide(world, g, wed, students="free", payroll="include")
    assert waiting_series(world) == []
    r = owner(world).post(f"{API}/org/payroll/sheets", json=sheet_body(world))
    assert r.status_code in (200, 201), r.text


def test_g2_9_a_slot_stopped_after_a_held_lesson_is_in_the_list_and_decided(world, fixed_today):
    # hand: the Wednesday added 14.11 by the teacher, 18.11 held, the slot stopped from 25.11: the lesson 18.11 has a pair (Alia), the series waits, the decision goes through and the sheet is saved
    from tests.test_ledger_freeze_a_pg import stopped
    from tests.test_ledger_freeze_v_pg import alia_world

    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=make_client(world, user=world.teacher))["id"]
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia, full])
    stopped(world, fixed_today, g, D(2026, 11, 19), "2026-11-25", lesson=wed)
    fixed_today(D(2026, 11, 27))
    (item,) = waiting_series(world)
    assert item["lessonId"] == wed and item["dates"] == ["2026-11-18"] and item["studentsTotal"] == 2
    r = owner(world).post(f"{API}/org/payroll/sheets", json=sheet_body(world))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "SERIES_NOT_DECIDED", r.text
    decide(world, g, wed, students="free", payroll="include")
    r = owner(world).post(f"{API}/org/payroll/sheets", json=sheet_body(world))
    assert r.status_code in (200, 201), r.text


def run_counter(monkeypatch):
    """The passes of the book (``LedgerLoader.run``) of a call."""
    calls = []
    real = ls.LedgerLoader.run

    def counted(self, ids, *a, **kw):
        calls.append(1)
        return real(self, ids, *a, **kw)

    monkeypatch.setattr(ls.LedgerLoader, "run", counted)
    return calls


def test_g2_10_records_without_a_pair_cost_nothing_the_book_is_read_once_per_group_for_the_rest(world, fixed_today, monkeypatch):
    # hand: the list of a centre with no record: N0 queries and 0 passes of the book.  30 records in a group with no student (a record is made by every added slot): the same N0 and 0 passes.  Then 3 slots of the group of Alia
    # (3 records, each has a pair) = ONE pass of the book for the three, not three.
    from src.auth.series_decisions import SeriesDecisions
    from src.auth.service import AuthService
    from tests.pg_world import count_queries, make_group

    g, alia = alia_only(world, fixed_today)
    calls = run_counter(monkeypatch)

    def listed():
        world.db.expire_all()
        return SeriesDecisions(AuthService(world.db)).pending(world.org.id, owner=True)

    fixed_today(D(2026, 11, 14))
    zero, items = count_queries(world.db, listed)
    assert items == [] and calls == []
    empty = make_group(world.db, world.org, world.teacher, "Пустая")
    set_schedule(world, [], empty)          # the group of the world meets every day (and all day): it would block the teacher
    teacher = make_client(world, user=world.teacher)
    made = 0
    for dow in range(1, 8):
        for hour in (12, 13, 14, 18, 19):
            if made == 30:
                break
            r = owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(empty.id), "dayOfWeek": dow, "startTime": f"{hour}:00", "endTime": f"{hour}:50", "validFrom": "2026-11-16", "format": "offline"})
            assert r.status_code == 201, r.text
            made += 1
    assert made == 30
    calls.clear()
    many, items = count_queries(world.db, listed)
    assert items == [] and calls == [] and many == zero, (many, zero)
    for dow in (3, 5, 6):
        r = teacher.post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": dow, "startTime": "20:00", "endTime": "21:00", "validFrom": "2026-11-18", "format": "offline"})
        assert r.status_code == 201, r.text
    calls.clear()
    count, items = count_queries(world.db, listed)
    assert len(items) == 3 and len(calls) == 1, (len(items), calls)
    assert all(i["studentsTotal"] == 1 for i in items)


def test_g2_10_pair_1_an_ordinary_series_is_found(world, fixed_today):
    g, alia = alia_only(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=make_client(world, user=world.teacher))["id"]
    (item,) = waiting_series(world)
    assert (item["lessonId"], item["dates"], item["studentsTotal"]) == (wed, ["2026-11-18", "2026-11-25"], 1)


def test_g2_10_pair_2_a_personal_month_with_a_long_pause_has_the_pairs_in_january_and_the_sheet_of_january_leads_to_the_series(world, fixed_today):
    # hand: «свой месяц» 900 000, the student is written down 01.11, the period starts at his first lesson Tue 03.11 (its agreement is BEFORE the slot), the slot (Wed, from 11.11) is added 04.11, the pause 12.11-31.12 pushes the end of the
    # period (30 days of lessons, 03.11-11.11 = 9 days + 21 in January) into January: the lessons of the slot in January are pairs; the lesson 13.01 is held -> the sheet of January is refused and the list names the series.
    g = stand(world, fixed_today, price=900_000, start="2026-10-01", day=D(2026, 10, 1))
    settings_block(world, billing_anchor="payment_date")
    s = student(world, fixed_today, g, "Свой", D(2026, 11, 1))
    wed = add_series(world, fixed_today, g, D(2026, 11, 4), "2026-11-11", who=make_client(world, user=world.teacher))["id"]
    r = owner(world).post(f"{API}/org/memberships/{membership(world, s, g).id}/pauses", json={"first_day": "2026-11-12", "last_day": "2026-12-31", "reason": "Болезнь"})
    assert r.status_code == 201, r.text
    hold(world, fixed_today, g, wed, D(2027, 1, 13), owner(world), [s])
    fixed_today(D(2027, 1, 20))
    (item,) = waiting_series(world)
    assert item["lessonId"] == wed and "2027-01-13" in item["dates"] and item["studentsTotal"] == 1, item
    r = owner(world).post(f"{API}/org/payroll/sheets", json=sheet_body(world, "2027-01"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "SERIES_NOT_DECIDED", r.text


def test_g2_10_pair_3_a_student_who_came_back_has_the_contract_of_his_earliest_stay(world, fixed_today):
    # hand: Alia is written down 28.10, leaves 05.11, comes back 16.11 (after the slot of 14.11): the period of November is agreed by the EARLIEST stay (28.10) -> the Wednesday is outside it: the pair 18.11 / 25.11 exists
    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Аля", D(2026, 10, 28))
    leave(world, fixed_today, g, s, D(2026, 11, 5))
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=make_client(world, user=world.teacher))["id"]
    fixed_today(D(2026, 11, 16))
    add(world, s, group=g, mode="add")
    (item,) = waiting_series(world)
    assert item["lessonId"] == wed and item["dates"] == ["2026-11-18", "2026-11-25"] and item["studentsTotal"] == 1


def test_g2_10_pair_4_a_closed_stay_with_a_held_lesson_is_a_pair(world, fixed_today):
    # hand: the series 14.11 (wait), 18.11 held with Alia, she leaves 20.11: the stay is closed, the lesson 18.11 is inside it -> the series waits (1 student, 18.11 only: 25.11 is after her stay)
    g, alia = alia_only(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=make_client(world, user=world.teacher))["id"]
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia])
    leave(world, fixed_today, g, alia, D(2026, 11, 20))
    (item,) = waiting_series(world)
    assert (item["dates"], item["studentsTotal"]) == (["2026-11-18"], 1)


def test_g2_11_a_sheet_of_a_reopened_month_is_not_recalculated_while_a_series_waits(world, fixed_today):
    # hand: the sheet of November is saved (the Thursday 12.11 held); the month is reopened; the lesson 18.11 of the series that waits is marked; «пересчитать» -> 409 SERIES_NOT_DECIDED (1 lesson); the owner decides -> it goes through
    from types import SimpleNamespace

    from tests.money1_helpers import reopen_now
    from tests.test_ledger_freeze_v_pg import alia_world
    from tests.test_payroll_pg import patch, save

    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=make_client(world, user=world.teacher))["id"]
    hold(world, fixed_today, g, THU, D(2026, 11, 12), owner(world), [alia, full])
    fixed_today(D(2026, 11, 27))
    m = SimpleNamespace(label="2026-11")
    sheet = save(world, m)
    reopen_now(world.db, world.org.id, world.teacher.id, "2026-11", world.owner.id, "Урок серии")
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia, full])
    fixed_today(D(2026, 11, 27))
    sheet = owner(world).get(f"{API}/org/payroll/sheets/{sheet['id']}").json()
    r = patch(world, sheet, expect=409, recalculate=True)
    assert r["detail"]["code"] == "SERIES_NOT_DECIDED" and r["detail"]["count"] == 1, r
    decide(world, g, wed, students="free", payroll="include")
    patch(world, sheet, recalculate=True)
