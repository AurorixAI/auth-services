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
        return SeriesDecisions(AuthService(world.db)).pending(world.org.id)          # LEDGER-FREEZE Д1: the unused ``owner`` is gone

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
    assert len(items) == 3 and len(calls) == 2, (len(items), calls)          # Д4: ONE pass of the book of the group for the pairs + ONE for the calculation of the three cards («если платно сейчас»), not one per card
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


# ---------------------------------------------------------------------------------------------------------------- приёмка Б, п. 1: выходной не меняет счёт
def snapshot(w, pairs, day):
    """The whole account of every membership as numbers: what a day off must not move."""
    out = {}
    for name, s, g in pairs:
        ledger = led(w, s, g, day)
        out[name] = (ledger.charged, ledger.debt, ledger.advance, ledger.written_off, ledger.recalculated, ledger.paid, ledger.refundable, ledger.covered_through, tuple(x.amount for x in ledger.segments))
    return out


def mark_group(w, g, day, lesson, students, hhmm="17:00"):
    """The lesson of ``day`` is held with all ``students`` «был» (the package spends a lesson for each of them)."""
    from src.models.auth import GroupAttendance

    fixed = {}
    with clock_at(hhmm):
        r = owner(w).post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": day.isoformat(), "lessonId": lesson})
        assert r.status_code == 200, r.text
        w.db.expire_all()
        row = w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=day.isoformat(), lesson_id=lesson).first()
        r = owner(w).post(f"{API}/org/groups/{g.id}/attendance", json={"lessonDate": day.isoformat(), "lessonId": lesson, "status": "completed", "records": {str(s.id): "present" for s in students}, "expectedVersion": int(row.version or 1)})
        assert r.status_code == 200, r.text
    return fixed


def leave_with_refund(w, fixed_today, g, s, day, hhmm="16:30"):
    """The student leaves ``g`` and takes back the whole refundable sum (what the window shows)."""
    fixed_today(day)
    base = f"{API}/org/groups/{g.id}/students/{s.id}"
    with clock_at(hhmm):
        mem = owner(w).get(f"{base}/leave-preview").json()["memberships"][0]
        assert mem["money"]["refundable"] > 0, mem["money"]
        action = {"membership_id": str(membership(w, s, g).id), "action": "refund", "expected_refundable": mem["money"]["refundable"], "method": "cash"}
        r = owner(w).post(f"{base}/leave", json={"settle": [action]})
    assert r.status_code == 200, r.text
    return mem["money"]["refundable"]


def transfer_to(w, fixed_today, s, a, b, day, hhmm="16:30"):
    fixed_today(day)
    with clock_at(hhmm):
        r = owner(w).post(f"{API}/org/groups/{b.id}/students/{s.id}", params={"mode": "transfer"}, json={"from_group_id": str(a.id)})
    assert r.status_code == 200, r.text


def day_off_at(w, first, last=None):
    r = owner(w).post(f"{API}/org/days-off", json={"dateFrom": first.isoformat(), "dateTo": (last or first).isoformat(), "reason": "Хайит"})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.parametrize("mode", ["common_month", "personal_month", "package"])
def test_g2_b1_a_day_off_on_past_and_future_dates_changes_no_account_of_a_group_with_a_leaver_a_transfer_and_a_package(world, fixed_today, mode):
    # hand: the group has a student who left with a refund (12.11), one who was transferred with what he carried (12.11) and one who stays; the day off is written on a PAST Tuesday 17.11 (the lesson began, nobody marked it), on a held
    # Tuesday 10.11 (package) and on a FUTURE Tuesday 24.11 and Thursday 26.11: the account (charged, debt, advance, forgiven, deductions, paid, refundable, paid until, the sums of the periods) of EVERY membership - of the old and of the
    # new group of the transferred - is the same before and after.
    from src.auth.ledger_service import LedgerLoader  # noqa: F401
    from tests.pg_world import ensure_billing, give_group_price, make_group
    from tests.money1b_helpers import set_schedule as put_schedule
    from tests.test_ledger_freeze_a_pg import TT

    block = {"period_mode": "lessons", "lessons_per_payment": 8} if mode == "package" else {}
    g = stand(world, fixed_today, **block)
    if mode == "personal_month":
        settings_block(world, billing_anchor="payment_date")
    g2 = make_group(world.db, world.org, world.teacher, "6Б")
    give_group_price(world.db, g2, 800_000)
    put_schedule(world, [dict(x, id=f"b{x['id']}", startTime="17:00", endTime="18:00") for x in TT], g2)
    ensure_billing(world, g2, price=None)
    stays = student(world, fixed_today, g, "Остаётся", D(2026, 11, 2))
    left = student(world, fixed_today, g, "Ушёл", D(2026, 11, 2))
    moved = student(world, fixed_today, g, "Перенесён", D(2026, 11, 2))
    people = (stays, left, moved)
    for s in people:
        paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    if mode == "package":
        for day, lesson in ((D(2026, 11, 3), TUE), (D(2026, 11, 5), THU), (D(2026, 11, 10), TUE), (D(2026, 11, 12), THU)):
            fixed_today(day)
            mark_group(world, g, day, lesson, people)
    back = leave_with_refund(world, fixed_today, g, left, D(2026, 11, 12))
    assert back > 0
    transfer_to(world, fixed_today, moved, g, g2, D(2026, 11, 12))
    today = D(2026, 11, 20)
    fixed_today(today)
    pairs = [("stays", stays, g), ("left", left, g), ("moved_from", moved, g), ("moved_to", moved, g2)]
    before = snapshot(world, pairs, today)
    for first, last in ((D(2026, 11, 17), None), (D(2026, 11, 10), None), (D(2026, 11, 24), D(2026, 11, 26))):
        day_off_at(world, first, last)
        assert snapshot(world, pairs, today) == before, (mode, first, {k: (v, before[k]) for k, v in snapshot(world, pairs, today).items() if v != before[k]})


# ---------------------------------------------------------------------------------------------------------------- приёмка Б, п. 2: Б3 и закрытый месяц зарплаты
def test_g2_b3_a_lesson_of_a_closed_payroll_month_does_not_stop_a_leaving_a_reopened_month_does_again(world, fixed_today):
    # hand: a package of 8 lessons (800 000); two students, the lessons 3, 5, 10.11 are marked, 12, 17, 19, 24, 26.11 are not.  The sheet of November of the teacher is saved on 02.12 (the owner confirms the open lessons): the month is
    # CLOSED, the unmarked lessons of it are nobody's to mark -> the first student leaves (200).  The month is reopened: the lessons are open again -> the second student is refused (409 LESSON_NOT_MARKED, the lesson 12.11 is named);
    # the lesson Tue 01.12 is marked in both worlds (December is open all along).
    from types import SimpleNamespace

    from tests.money1_helpers import reopen_now
    from tests.test_ledger_freeze_b_pg import try_leave
    from tests.test_payroll_pg import save

    g = stand(world, fixed_today, period_mode="lessons", lessons_per_payment=8)
    first = student(world, fixed_today, g, "Первый", D(2026, 11, 2))
    second = student(world, fixed_today, g, "Второй", D(2026, 11, 2))
    for s in (first, second):
        paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    for day, lesson in ((D(2026, 11, 3), TUE), (D(2026, 11, 5), THU), (D(2026, 11, 10), TUE), (D(2026, 12, 1), TUE)):
        fixed_today(day)
        mark_group(world, g, day, lesson, (first, second))
    fixed_today(D(2026, 12, 2))
    save(world, SimpleNamespace(label="2026-11"), confirm_open_lessons=True)
    try_leave(world, g, first, D(2026, 12, 2), "17:00")
    assert membership(world, first, g).is_active is False
    reopen_now(world.db, world.org.id, world.teacher.id, "2026-11", world.owner.id, "Урок не отмечен")
    detail = try_leave(world, g, second, D(2026, 12, 2), "17:00", expect=409).json()["detail"]
    assert detail["code"] == "LESSON_NOT_MARKED" and detail["lesson"]["lessonDate"] == "2026-11-12" and membership(world, second, g).is_active is True


# ---------------------------------------------------------------------------------------------------------------- приёмка Б, п. 3: срок подтверждённого долга у пакетной части
def test_g2_b2_the_debt_after_a_mark_of_a_closed_package_stay_is_overdue_from_the_day_of_the_line(world, fixed_today):
    # hand: the world of ``excused_world`` (X left on 12.11 with 3 lessons spent, 500 000 refunded); Thu 12.11 18:00 the mark of the lesson 10.11 «excused» -> «absent»: 4 lessons = 400 000, the debt 100 000 is written AS A FACT.
    # The term counts from the DAY OF THE LINE (12.11, not from the lesson 10.11 + 15 = 25.11): 12.11 - overdue 0; 16.11 - 4 days; 14.12 - 32 days (12.11 -> 14.12).
    from tests.test_ledger_freeze_b_pg import excused_world, save_marks

    g, x, y, excuse = excused_world(world, fixed_today)
    save_marks(world, g, D(2026, 11, 10), TUE, {x: "absent", y: "present"}, who=owner(world), hhmm="18:00", reason="Справка не подтвердилась")
    assert led(world, x, g, D(2026, 11, 12)).debt == 100_000
    assert due_of(world, x, g, D(2026, 11, 12)) == ("debt", 0, 100_000, None, 0)
    assert due_of(world, x, g, D(2026, 11, 16)) == ("debt", 0, 100_000, None, 4)
    assert due_of(world, x, g, D(2026, 12, 14)) == ("debt", 0, 100_000, None, 32)


# ---------------------------------------------------------------------------------------------------------------- ALGO-46
def test_algo46_taking_the_previous_way_back_restores_all_the_fields_of_the_settings(world, fixed_today):
    # hand: the centre counts «свой месяц» with the day of the shared month 15 and a package of 12 recorded in the settings (they do not act in a personal month).  The owner switches to a package of 8 and the same day takes the
    # previous way back (a personal month only): today's version is deleted, the settings are as BEFORE the change in all four fields (12, not the 8 of the version that was taken back; the day 15 kept)
    from tests.test_regime_preview_pg import PERSONAL, centre, put

    centre(world, fixed_today, **PERSONAL, billing_day=15, lessons_per_payment=12)
    fields = ("period_mode", "billing_anchor", "billing_day", "lessons_per_payment")
    got = lambda: {k: owner(world).get(f"{API}/org/settings/payments").json()[k] for k in fields}          # noqa: E731
    before = got()
    assert before == {"period_mode": "calendar", "billing_anchor": "payment_date", "billing_day": 15, "lessons_per_payment": 12}
    put(world, {"period_mode": "lessons", "lessons_per_payment": 8}, dry=False)
    assert got()["period_mode"] == "lessons" and got()["lessons_per_payment"] == 8
    put(world, {"period_mode": "calendar", "billing_anchor": "payment_date"}, dry=False)
    assert got() == before


# ---------------------------------------------------------------------------------------------------------------- ALGO-50
def test_algo50_the_file_of_a_student_who_left_says_the_remainder_like_the_site_and_a_student_who_stays_says_the_advance(world, fixed_today):
    # hand: the student pays 800 000 on 03.11 and leaves on 12.11 (3, 5, 10, 12 = 4 of 8 = 400 000 charged): 400 000 of the payment are left.  The site says «остаток 400 000» (the front reads ``membership.is_active = false``); the file
    # says the same, never «аванс на следующие уроки».  A student who stays and has paid 1 200 000 ahead: «аванс …» in the file, as before.
    import io

    from openpyxl import load_workbook

    g = stand(world, fixed_today)
    gone = student(world, fixed_today, g, "Ушёл", D(2026, 10, 28))
    stays = student(world, fixed_today, g, "Остаётся", D(2026, 10, 28))
    paid(world, fixed_today, gone, g, 800_000, D(2026, 11, 3))
    paid(world, fixed_today, stays, g, 1_200_000, D(2026, 11, 3))
    leave(world, fixed_today, g, gone, D(2026, 11, 12))

    def words(s):
        r = owner(world).get(f"{API}/org/memberships/{membership(world, s, g).id}/statement/export", params={"format": "xlsx"})
        assert r.status_code == 200, r.text
        sheet = load_workbook(io.BytesIO(r.content)).active
        return " | ".join(str(c.value) for row in sheet.iter_rows() for c in row if c.value is not None)

    left_file = words(gone)
    assert "остаток 400 000" in left_file or "остаток 400 000" in left_file, left_file[-600:]
    assert "аванс на следующие уроки" not in left_file
    assert "аванс на" in words(stays) and "остаток 4" not in words(stays)


# ---------------------------------------------------------------------------------------------------------------- ALGO-58
KINDS = {
    "student": "/org/students/{}/profile",
    "student_attendance": "/org/students/{}/attendance",
    "group": "/org/groups/{}",
    "membership_statement": "/org/memberships/{}/statement",
    "membership_payments": "/org/memberships/{}/payments",
    "payroll_sheet": "/org/payroll/sheets/{}",
}


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_algo58_a_code_that_is_not_a_code_is_a_404_not_found_never_a_500(world, kind):
    # hand: the address of every kind (a student, a group, a membership, a sheet) with «undefined» in place of the code: «не найдено» (404), the same for a code that is only malformed
    for bad in ("undefined", "not-a-uuid", "123"):
        r = owner(world).get(f"{API}{KINDS[kind].format(bad)}")
        assert r.status_code in (404, 422), (kind, bad, r.status_code, r.text[:200])
        if r.status_code == 404 and isinstance(r.json().get("detail"), dict):
            assert r.json()["detail"]["code"] or r.json()["detail"]["message"]


def test_algo58_no_address_of_the_application_with_a_bad_code_answers_500(world):
    # the sweep: EVERY route with a code in the address that can be asked with GET (the methods that write need a body: the way of the code is the same, one handler for all), one code at a time bad, the others a real code of nobody
    import re

    ZERO_CODE = "00000000-0000-0000-0000-000000000000"
    client = owner(world)
    seen = 0
    broken = []
    for path, methods in client.app.openapi()["paths"].items():
        if "get" not in methods or "/org/" not in path:
            continue
        names = [n for n in re.findall(r"\{(\w+)\}", path) if n.endswith("_id") and n != "lesson_id"]
        for bad in names:
            url = re.sub(r"\{(\w+)\}", lambda m: "undefined" if m.group(1) == bad else (ZERO_CODE if m.group(1).endswith("_id") else "2026-11"), path)
            seen += 1
            try:
                r = client.get(url)
            except Exception as exc:          # the client raises what the server did not answer: a 500 in production
                broken.append((url, type(exc).__name__))
                continue
            if r.status_code >= 500:
                broken.append((url, r.status_code))
    assert seen >= 20 and broken == [], broken


# ---------------------------------------------------------------------------------------------------------------- п. 13: Excel выписки со строкой «Новые уроки»
def test_g2_13_the_file_of_the_statement_has_the_new_lessons_row_in_the_words_of_the_site(world, fixed_today):
    # hand: «платно»: 2 x 100 000 = 200 000.  The statement of the site (JSON) has the row «Новые уроки» with the sub-line «ср 18.11, ср 25.11 · 2 × 100 000»; the file says the same words in its cells (a file has plain spaces for the no-break ones of the site: ``xlsx_style.plain``; the cost 200 000 in the row).
    import io

    from openpyxl import load_workbook

    g, alia = alia_only(world, fixed_today)
    decided_paid(world, fixed_today, g, "add")
    fixed_today(D(2026, 11, 14))
    base = f"{API}/org/memberships/{membership(world, alia, g).id}/statement"
    site = owner(world).get(base).json()
    (row,) = [r for r in site["rows"] if r["type"] == "charge" and r["title"] == "Новые уроки"]
    r = owner(world).get(f"{base}/export", params={"format": "xlsx"})
    assert r.status_code == 200, r.text[:200]
    cells = [(c.value) for sheet_row in load_workbook(io.BytesIO(r.content)).active.iter_rows() for c in sheet_row if c.value is not None]
    assert any(isinstance(c, str) and row["sub"].replace("\u00a0", " ") in c for c in cells) and any(isinstance(c, str) and c.startswith("Новые уроки") for c in cells) and 200_000 in cells, ([repr(c) for c in cells if isinstance(c, str) and "18.11" in c], repr(row["sub"]))


# ---------------------------------------------------------------------------------------------------------------- Г1-г: у каждого слота есть запись решения
def test_g1g_a_slot_added_in_a_package_centre_has_the_record_free_and_include_with_nobody_deciding(world, fixed_today):
    # hand: the centre counts by packages: the Wednesday added through the route has a record at once - students «free», payroll «include» - like the slots of before (the migration): nobody decided (no author of the decision), no
    # line of the journal «решение по новым урокам», no block in the answer.  Nothing waits for a decision.
    from src.models.auth import OrgMoneyAudit

    g = stand(world, fixed_today, period_mode="lessons", lessons_per_payment=8)
    made = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18")
    assert made["newLessons"] is None
    row = row_of(world, g, made["id"])
    assert (row.students, row.payroll) == ("free", "include") and row.students_by is None and row.payroll_by is None and row.added_by == world.owner.id
    assert row.students_at is not None and row.payroll_at is not None
    assert world.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == world.org.id, OrgMoneyAudit.action == "series_decided").count() == 0
    assert waiting_series(world) == []


def test_g1g_a_slot_of_the_package_era_in_a_centre_that_went_over_to_the_month_the_same_day_is_paid_and_the_sheet_is_saved(world, fixed_today):
    # hand (the chain of ONE day c = Wed 18.11): 10:00 the Wednesday 16:00 is added in a package centre; 14:00 the centre goes over to the personal month; the lesson of 18.11 is held (16:00, marked at 18:00).  The record
    # «free / include» was written at 10:00: the pair of the student is paid to the teacher, nothing waits, the sheet of November is saved (no SERIES_NOT_DECIDED), the student pays nothing for the lesson separately (a lesson of a
    # slot with the decision «free» is no «new lesson» of the piece).
    from types import SimpleNamespace

    from tests.test_payroll_pg import save
    from tests.test_regime_preview_pg import put

    g = stand(world, fixed_today, period_mode="lessons", lessons_per_payment=8)
    s = student(world, fixed_today, g, "Аля", D(2026, 11, 2))
    paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    fixed_today(D(2026, 11, 18))
    with clock_at("10:00"):
        r = owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": 3, "startTime": "16:00", "endTime": "17:00", "validFrom": "2026-11-18", "format": "offline"})
    assert r.status_code == 201, r.text
    wed = r.json()["id"]
    with clock_at("14:00"):
        put(world, {"period_mode": "calendar", "billing_anchor": "payment_date"}, dry=False)
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [s], hhmm="18:00")
    assert (row_of(world, g, wed).students, row_of(world, g, wed).payroll) == ("free", "include")
    fixed_today(D(2026, 12, 2))
    assert waiting_series(world) == []
    states, _ = pair_states(world)
    assert states[("Аля", "2026-11-18")][0] == "counted", states
    save(world, SimpleNamespace(label="2026-11"))          # 201: the sheet is saved, nothing waits
    assert series_piece(led(world, s, g, D(2026, 12, 2))) == []


# ---------------------------------------------------------------------------------------------------------------- Г1-в: сеть под удержанной записью
def test_g1v_net_a_full_rollback_inside_a_held_action_that_comes_back_normally_is_an_error_with_the_place(world, caplog):
    from src.auth import money_effects as me

    db = world.db
    with caplog.at_level("ERROR"):
        with pytest.raises(me.HeldRollback) as caught:
            with me.commits_held(db):
                db.rollback()                        # the action loses what was written and answers «done»
    assert not isinstance(caught.value, (RuntimeError, ValueError))          # NOT a 503 / 400 of the roads of a mark and of an adding
    assert "test_g1v_net_a_full_rollback_inside" in caplog.text                # the stack of the place is in the journal
    assert "rollback" not in db.__dict__ and "commit" not in db.__dict__ and "rollback_stacks" not in db.info


def test_g1v_net_a_flying_exception_is_never_replaced_a_savepoint_and_a_rollback_after_the_block_are_not_counted(world):
    from src.auth import money_effects as me

    db = world.db
    with pytest.raises(KeyError):
        with me.commits_held(db):
            db.rollback()
            raise KeyError("the action's own error")
    with me.commits_held(db):
        with db.begin_nested() as savepoint:
            savepoint.rollback()                  # a savepoint is how a failed read takes back only itself
    db.rollback()                                 # a rollback after the block is the caller's
    # the nesting: the inner block remembers where the list stood - ONE rollback is ONE entry, whichever block counts it
    with pytest.raises(me.HeldRollback):
        with me.commits_held(db):
            with me.writes_rolled_back(db):
                pass                              # the preview ends with ITS rollback, inside the held action: it is the full rollback of the session all the same
    original = db.rollback
    db.rollback = lambda: original()              # something (a test, a wrapper) put its own ``rollback`` on the session: it comes back
    try:
        with me.commits_held(db):
            pass
        assert "rollback" in db.__dict__
    finally:
        db.__dict__.pop("rollback", None)


def test_g1v_net_a_preview_that_rolls_back_inside_itself_only_warns(world, caplog):
    from src.auth import money_effects as me

    with caplog.at_level("WARNING"):
        with me.writes_rolled_back(world.db):
            world.db.rollback()
    assert "a preview action rolled the whole session back" in caplog.text


def refunded_world(world, fixed_today):
    """``excused_world`` of the part Б (X left with 500 000 refunded) and the student Y who stays also has money handed out: a refund of 100 000 (Y paid 800 000, 4 lessons = 400 000 spent).  The check of the money handed out
    is on for the memberships of the group (a refund exists); Y is the participant the actions below touch."""
    from tests.test_ledger_freeze_b_pg import excused_world

    g, x, y, excuse = excused_world(world, fixed_today)
    fixed_today(D(2026, 11, 13))
    r = owner(world).post(f"{API}/org/memberships/{membership(world, y, g).id}/refunds", json={"amount": 100_000, "method": "cash", "reason": "Вернули лишнее"})
    assert r.status_code == 201, r.text
    return g, x, y, excuse


def test_g1v_site_a_repeat_of_a_returned_lesson_gives_the_old_answer_not_a_500(world, fixed_today):
    # place: lesson_return.py (the lesson is not held any more: a repeat, nothing is written).  The first return passes, the same request again is 200 ``changed: false`` - under the check, with money handed out
    from src.models.auth import GroupAttendance

    g, x, y, excuse = refunded_world(world, fixed_today)
    fixed_today(D(2026, 11, 13))
    world.db.expire_all()
    row = world.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date="2026-11-12", lesson_id="s4").one()
    body = {"lessonDate": "2026-11-12", "lessonId": "s4", "reason": "Урока не было", "expectedVersion": int(row.version or 1)}
    first = owner(world).post(f"{API}/org/groups/{g.id}/attendance/return", json=body)
    assert first.status_code == 200 and first.json()["changed"] is not False, first.text
    again = owner(world).post(f"{API}/org/groups/{g.id}/attendance/return", json=body)
    assert again.status_code == 200 and again.json()["changed"] is False, again.text


def test_g1v_site_the_same_pause_again_gives_the_old_answer_not_a_500(world, fixed_today):
    # place: logica_service.py (the same range again: a double click).  The first pause 201, the same again 200/201 with the same pause - under the check, with money handed out
    g, x, y, excuse = refunded_world(world, fixed_today)
    fixed_today(D(2026, 11, 14))
    url = f"{API}/org/memberships/{membership(world, y, g).id}/pauses"
    body = {"first_day": "2026-11-16", "last_day": "2026-11-18", "reason": "Болезнь"}
    first = owner(world).post(url, json=body)
    assert first.status_code == 201, first.text
    again = owner(world).post(url, json=body)
    assert again.status_code in (200, 201) and again.json()["pause"]["id"] == first.json()["pause"]["id"], again.text
    world.db.expire_all()
    from src.models.auth import MembershipPause

    assert world.db.query(MembershipPause).filter_by(membership_id=membership(world, y, g).id, voided_at=None).count() == 1


def test_g1v_site_a_replayed_batch_of_openings_gives_the_old_answer_not_a_500(world, fixed_today):
    # place: openings_service.py (the key of a saved batch again: the network broke after the answer).  The first batch is saved, the same key and body again: «replayed» - under the check, with money handed out
    import uuid

    g, x, y, excuse = refunded_world(world, fixed_today)
    fixed_today(D(2026, 11, 20))
    c = owner(world)
    rows = c.get(f"{API}/org/opening-balances").json()
    version = next(r["version"] for grp in rows["groups"] for r in grp["memberships"] if r["membership_id"] == str(membership(world, y, g).id))
    items = [{"membership_id": str(membership(world, y, g).id), "version": version, "debt_amount": 50_000, "debt_on": "2026-10-31"}]
    pre = c.post(f"{API}/org/opening-balances/batch/preview", json={"items": items, "reason": "Долг на начало учёта"})
    assert pre.status_code == 200, pre.text
    body = {"items": items, "reason": "Долг на начало учёта", "digest": pre.json()["digest"], "idempotency_key": str(uuid.uuid4())}
    if pre.json()["issued"] is not None:
        from tests.test_ledger_freeze_b_pg import debts_of

        body["confirmDebts"] = debts_of(pre.json()["issued"])
    first = c.post(f"{API}/org/opening-balances/batch", json=body)
    assert first.status_code == 200, first.text
    again = c.post(f"{API}/org/opening-balances/batch", json=body)
    assert again.status_code == 200 and again.json().get("replayed") is True, again.text


def test_g1v_site_an_empty_return_to_the_group_price_gives_the_old_answer_not_a_500(world, fixed_today):
    # place: pricing.py (an EMPTY «back to the group price» for a student with no individual price: nothing is written) - found by the net, not in the list of the brief.  Under the check, with money handed out
    g, x, y, excuse = refunded_world(world, fixed_today)
    fixed_today(D(2026, 11, 14))
    r = owner(world).put(f"{API}/org/memberships/{membership(world, y, g).id}/price-override", json={"amount": None, "valid_from": "2026-11-14"})
    assert r.status_code == 200 and r.json()["dry_run"] is False, r.text


def test_g1v_site_a_failed_payment_read_after_the_decision_of_an_excuse_does_not_erase_the_decision(world, fixed_today, monkeypatch):
    # place: attendance_excuses.py ``_payment_context`` (a read that fails inside the answer of a decision: ``except Exception: rollback`` took the decision itself away while the answer said 200).  The read is made to FAIL; the
    # answer is 200 and the decision is WRITTEN (status «confirmed» in a fresh read).  The decision of Y: an excuse is made pending on 17.11 and confirmed - with money handed out in the group.
    from src.auth import attendance_excuses as ae
    from src.auth import billing_ledger as bl
    from src.models.auth import AttendanceExcuse
    from tests.test_ledger_freeze_b_pg import save_marks

    g, x, y, excuse = refunded_world(world, fixed_today)
    boss = owner(world)
    fixed_today(D(2026, 11, 17))
    save_marks(world, g, D(2026, 11, 17), TUE, {y: "excused"}, who=boss, hhmm="17:00", excuseReasons={str(y.id): "Болел, написал в Telegram"})
    world.db.expire_all()
    mine = world.db.query(AttendanceExcuse).filter_by(student_id=y.id).one()
    calls = []

    def failing(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("the read fails on purpose")

    monkeypatch.setattr(bl, "coverage_records", failing)
    r = boss.post(f"{API}/org/attendance/excuses/{mine.id}/review", json={"decision": "confirmed"})
    assert r.status_code == 200 and calls, (r.text, calls)
    world.db.expire_all()
    assert world.db.get(AttendanceExcuse, mine.id).status == "confirmed"


@pytest.mark.parametrize("read", ["_payment_context", "_deadlines", "_open_lessons_count"])
def test_g1v_site_each_failing_read_of_the_excuses_takes_back_only_itself(world, fixed_today, monkeypatch, read):
    # the three readers (``_payment_context``, ``_deadlines``, ``_open_lessons_count``) answer a failure with «nothing»: inside a HELD transaction the write that stands in it (a flushed row) stays - no full rollback (HeldRollback),
    # the row is still in the session.  (``_deadlines`` and ``_open_lessons_count`` are asked only by the list and the badge, which no watched action calls: the unit is the proof, not a road.)
    from types import SimpleNamespace

    from src.auth import attendance_excuses as ae
    from src.auth import money_effects as me
    from src.auth.service import AuthService
    from src.models.auth import OrgMoneyAudit

    db = world.db
    svc = ae.AttendanceExcuseService(db)

    def failing(*args, **kwargs):
        raise RuntimeError("the read fails on purpose")

    monkeypatch.setattr(ae.AttendanceExcuseService, "_pending_deadlines", failing)
    monkeypatch.setattr(AuthService, "get_open_attendance_actions", failing)
    monkeypatch.setattr(ae.ls.LedgerLoader if hasattr(ae, "ls") else __import__("src.auth.ledger_service", fromlist=["x"]).LedgerLoader, "run", failing)
    with me.commits_held(db):
        row = OrgMoneyAudit(org_id=world.org.id, actor_id=world.owner.id, action="g1v_probe", details={"total": 0})
        db.add(row)
        db.flush()
        if read == "_payment_context":
            assert svc._payment_context(world.org.id, {(world.students[0].id, world.group.id)}) is None
        elif read == "_deadlines":
            pending = [(SimpleNamespace(status="pending"), None, None, None)]
            assert svc._deadlines(pending, SimpleNamespace()) == {}
        else:
            assert svc._open_lessons_count(str(world.org.id)) is None
        assert row in db and row.id is not None        # still there: a full rollback would have expunged it
    db.rollback()
