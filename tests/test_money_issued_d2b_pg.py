"""MONEY-ISSUED Д-2б, part A (PostgreSQL, through the routes of the product, the expectation counted by hand BEFORE the call): the form of the block (2.10), the new places of the confirmation (2.7, 2.9),
the day of a refused change of the schedule (``allowedFrom``).

World (LESSONS 137, 144): «Общий месяц» from the 1st, 800 000 a month, Mon + Wed 10:00, November 2026: Mon 2 9 16 23 30, Wed 4 11 18 25 = 9 lessons; the student comes Thu 12.11 -> 16 18 23 25 30 = 5 of 9 = 444 000;
a pause 12-20.11 takes 16 and 18: 23 25 30 = 3 of 9 = 267 000 (the period counts from 21.11).  One lesson = 89 000 (800 000 / 9 = 88 889).  «Свободные деньги» = coverage - charged in the account of waiting.
"""
import json
import uuid
from datetime import date

import pytest

from src.models.auth import GroupPrice, GroupScheduleOneOffLesson, MembershipPriceOverride, OrgMoneyAudit
from tests.money1b_helpers import account
from tests.pg_world import make_client, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, needs_pg, pay, put_pause, refund  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_algo72_b3_pause_refund_chain_pg import code
from tests.test_algo72_b6_issued_rule_pg import LATER_DAY, books, cancel_future, centre_recalc, confirm_of, expect_block, journal, later_world, payment_id, void_payment
from tests.test_ledger_freeze_b_pg import dated_price
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]
D = date
NB = "\u00a0"
DEBT = "debt_confirmed_after_correction"


# ----------------------------------------------------------------------------------------------------------------- 2.10 the form of the block
def test_one_day_for_all_the_sentence_is_in_the_title_and_the_rows_carry_the_split(world, fixed_today):
    """The record of the theory: pause 12-20, refunds 177 000 on 12.11, the payment of 144 000 is cancelled: the debt 144 000 comes when the held period counts - 21.11: «Сейчас — 0, с 21.11, когда кончится пауза, — 144 000 сум».
    The row says the same in numbers (now 0, later 144 000, laterFrom 2026-11-21) and has no sentence of its own (one day: the title carries it)."""
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    block = expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    assert block["title"] == block["text"] == f"Появится долг 144{NB}000{NB}сум: деньги уже возвращены (возврат 12.11). Сейчас — 0, с 21.11, когда кончится пауза, — 144{NB}000{NB}сум", block["title"]
    (row,) = block["lines"]
    assert (row["now"], row["later"], row["laterFrom"], row["periodText"], row["debt"]) == (0, 144_000, "2026-11-21", None, 144_000)
    assert (block["now"], block["later"], block["laterFrom"]) == (0, 144_000, "2026-11-21")


def test_a_debt_that_is_a_debt_today_has_no_later_part_and_the_old_title(world, fixed_today):
    """Pause 12-20, refund 177 000, «today» 13.11, the pause is CUT to 12-15: the held period counts from 16.11 - the debt is 177 000 from 16.11 (later), nothing today.  A no-pause world (``now_world``) owes at once:
    no split in the title (it is the old one: the sum only), now = the whole sum, laterFrom = null."""
    from tests.test_algo72_b6_issued_rule_pg import now_world

    g, s, m = now_world(world, fixed_today)
    pid = payment_id(world, m, 300_000)
    block = void_payment(world, pid, dry=True).json()["issued"]
    assert block["title"] == f"Появится долг 300{NB}000{NB}сум" and (block["now"], block["later"], block["laterFrom"]) == (300_000, 0, None)
    assert all(r["laterFrom"] is None and r["periodText"] is None and r["now"] == r["debt"] and r["later"] == 0 for r in block["lines"])


def test_different_days_each_student_has_the_sentence_in_his_row_and_the_title_has_none(world, fixed_today):
    """Two students, the pauses end on different days (Аля 12-20 -> the debt from 21.11; Боря 12-22 -> from 23.11: the Mon 23.11 is the first day that counts).  One batch of openings (100 000 each): ONE block, the
    days differ: the title says only why («деньги уже возвращены (возврат 12.11)») and the sentence is in the ROW of each student: «Сейчас — 0, с 21.11, когда кончится пауза, — 100 000 сум»."""
    g, s1, m1 = later_world(world, fixed_today, name="Аля")
    fixed_today(D(2026, 11, 12))
    s2 = enrol(world, fixed_today, g, "Боря")
    m2 = membership(world, s2, g)
    pay(world, m2, 300_000, D(2026, 11, 12))
    pay(world, m2, 144_000, D(2026, 11, 12))
    put_pause(world, m2, "2026-11-12", "2026-11-22")
    refund(world, m2, 177_000, expected=177_000, expect=201)
    fixed_today(D(2026, 11, 13))
    c = owner(world)
    rows = c.get(f"{API}/org/opening-balances").json()
    versions = {r["membership_id"]: r["version"] for grp in rows["groups"] for r in grp["memberships"]}
    items = [{"membership_id": str(m.id), "version": versions[str(m.id)], "debt_amount": 100_000, "debt_on": "2026-11-01"} for m in (m1, m2)]
    pre = c.post(f"{API}/org/opening-balances/batch/preview", json={"items": items, "reason": "Долг за прошлый курс"})
    block = pre.json()["issued"]
    assert block["total"] == 200_000 and (block["now"], block["later"], block["laterFrom"]) == (0, 200_000, None), block
    assert block["title"] == f"Появится долг 200{NB}000{NB}сум у 2{NB}учеников: деньги уже возвращены (возврат 12.11)", block["title"]
    by_name = {r["name"].replace("Ученик ", ""): r for r in block["lines"]}
    assert (by_name["Аля"]["laterFrom"], by_name["Боря"]["laterFrom"]) == ("2026-11-21", "2026-11-23")
    assert by_name["Аля"]["periodText"] == f"Сейчас — 0, с 21.11, когда кончится пауза, — 100{NB}000{NB}сум"
    assert by_name["Боря"]["periodText"] == f"Сейчас — 0, с 23.11, когда кончится пауза, — 100{NB}000{NB}сум"


# ----------------------------------------------------------------------------------------------------------------- 2.7 / 2.9 the new places of the confirmation
# THE TABLE of the paths (every cell is a test below):  path x (the right to the money: yes / no) x (the money was handed out: yes / no)
#   make-up (create)            yes + handed out -> the block 89 000, the confirmation, the line     | no right + handed out -> refused without a sum, nothing written | nobody handed out -> 201, no block (both roles)
#   plan of the student (cancel) 67 000 later from 21.11   | the road is the money roads: 403 for a role without the right, nothing written, no sum
#   plan of the group (cancel)   67 000 later from 21.11   | the same
#   a cancelled lesson given back (any kind: a make-up cancelled as «праздник») 89 000 now | no right + handed out -> refused without a sum | nobody handed out -> 200, no block
def sums_hidden(r, *sums):
    """The refusal of a role without the right carries no number and no name of a student (LESSONS 204)."""
    text = json.dumps(r.json(), ensure_ascii=False)
    assert "issued" not in (r.json().get("detail") or {}) if isinstance(r.json().get("detail"), dict) else True
    for value in sums:
        assert str(value) not in text and f"{value:,}".replace(",", NB) not in text, text


def makeup_world(w, fixed_today, *, handed_out=True):
    """Table 5.2 row 14.  Paid 444 000 (12.11); Mon 23.11 is cancelled IN ADVANCE by the centre (the deduction 800 000 / 9 = 88 889 -> 89 000: charged 444 000 - 89 000 = 355 000, free 89 000); the refund 89 000 (``handed_out``);
    «today» 13.11.  A make-up for 23.11 LIFTS the deduction: charged 444 000 - 0, free 444 000 - 355 000 paid = -89 000: the debt 89 000 TODAY (the period has begun)."""
    g = centre(w, fixed_today)
    centre_recalc(w)
    s = enrol(w, fixed_today, g)
    m = membership(w, s, g)
    pay(w, m, 444_000, D(2026, 11, 12))
    cancel_future(w, g, "2026-11-23")
    if handed_out:
        assert account(w, m.id, D(2026, 11, 12)).refundable == 89_000
        refund(w, m, 89_000, expected=89_000, expect=201)
    fixed_today(D(2026, 11, 13))
    return g, s, m


def makeup_call(w, g, who=None, day="2026-11-24", origin="mon", origin_day="2026-11-23"):
    def call(dry=False, confirm=None):
        body = {"groupId": str(g.id), "lessonDate": day, "startTime": "15:00", "endTime": "16:00", "purpose": "makeup", "madeUpLessonId": origin, "madeUpDate": origin_day, **({"confirmDebts": confirm} if confirm is not None else {})}
        return (who or owner(w)).post(f"{API}/org/schedule/occurrences", params={"dry_run": "true"} if dry else None, json=body)
    return call


def one_offs(w, g):
    w.db.expire_all()
    return w.db.query(GroupScheduleOneOffLesson).filter_by(group_id=g.id).count()


def test_makeup_with_the_right_over_money_handed_out_asks_89_000_now_and_writes_the_line(world, fixed_today):
    """Row 14: free 0 -> -89 000, the growth of the debt today 89 000: the probe says 89 000 (now 89 000, later 0), the write without the list is 409 and writes no lesson, with the list - 201 and ONE line of the journal."""
    g, s, m = makeup_world(world, fixed_today)
    call = makeup_call(world, g)
    before = one_offs(world, g)
    probe = call(True)
    assert probe.status_code == 200 and one_offs(world, g) == before, probe.text          # the probe is 200 and writes nothing
    block = expect_block(call, 89_000, 89_000, 0, ok=201)
    assert block["students"] == 1 and one_offs(world, g) == before + 1
    (line,) = journal(world, DEBT)
    assert line.details["total"] == 89_000
    books(world, s, g, m, today=D(2026, 11, 13), debt_today=89_000)


@pytest.mark.parametrize("who", ["admin", "teacher"])
def test_makeup_without_the_right_over_money_handed_out_is_refused_without_a_sum_in_the_probe_and_in_the_write(world, fixed_today, who):
    """An administrator without the right and the teacher of the group: the same refusal at the window and at the write, no number, no block, no lesson, the deduction stays."""
    g, s, m = makeup_world(world, fixed_today)
    client = make_client(world, user=getattr(world, who))
    call = makeup_call(world, g, who=client)
    for dry in (True, False):
        r = call(dry)
        assert r.status_code == 409 and code(r) == "ISSUED_NEEDS_MONEY_RIGHT", r.text
        sums_hidden(r, 89_000, 89)
    assert one_offs(world, g) == 0 and journal(world) == [] and account(world, m.id, D(2026, 11, 13)).recalculated == 89_000


@pytest.mark.parametrize("who", ["owner", "admin", "teacher"])
def test_makeup_over_a_family_that_got_nothing_back_is_created_by_every_role_with_no_block(world, fixed_today, who):
    """Nobody holds money handed out: the check costs no account and asks nothing - 201 for the owner, for the administrator without the right and for the teacher; the answer says ``issued`` null."""
    g, s, m = makeup_world(world, fixed_today, handed_out=False)
    client = owner(world) if who == "owner" else make_client(world, user=getattr(world, who))
    call = makeup_call(world, g, who=client)
    probe = call(True)
    assert probe.status_code == 200 and probe.json()["issued"] is None and one_offs(world, g) == 0, probe.text
    done = call()
    assert done.status_code == 201 and done.json()["issued"] is None and one_offs(world, g) == 1, done.text
    assert journal(world) == [] and account(world, m.id, D(2026, 11, 13)).debt == 0


def plan_world(w, fixed_today, kind, *, handed_out=True):
    """Table 5.2 row 13.  Paid 444 000 (12.11); the pause 12-20.11 (3 lessons 23 25 30 count from 21.11); a price of 600 000 PLANNED from 21.11 (the held period costs 3 / 9 x 600 000 = 200 000): free 444 000 - 200 000 = 244 000,
    the refund 244 000 (12.11) is legal.  The plan is cancelled: the price is 800 000 again, the period costs 267 000: free -> -23 000... the account of waiting: coverage 444 000 - 244 000 = 200 000 against 267 000: owed 67 000
    from 21.11 (nothing today: the period is held), the refund stands 67 000 over: the block 67 000, now 0, later 67 000 from 21.11."""
    g = centre(w, fixed_today)
    dated_price(w, g)
    s = enrol(w, fixed_today, g)
    m = membership(w, s, g)
    pay(w, m, 444_000, D(2026, 11, 12))
    put_pause(w, m, "2026-11-12", "2026-11-20")
    if kind == "group":
        r = owner(w).put(f"{API}/org/groups/{g.id}/price", json={"amount": 600_000, "valid_from": "2026-11-21", "note": "План цены", "confirm_unusual": True})
    else:
        r = owner(w).put(f"{API}/org/memberships/{m.id}/price-override", json={"amount": 600_000, "valid_from": "2026-11-21", "reason": "Договорённость с семьёй", "confirm_unusual": True})
    assert r.status_code == 200, r.text
    if handed_out:
        refund(w, m, 244_000, expected=244_000, expect=201)
    fixed_today(D(2026, 11, 13))
    w.db.expire_all()
    row = (w.db.query(GroupPrice.id).filter_by(group_id=g.id, valid_from=D(2026, 11, 21)).scalar() if kind == "group"
           else w.db.query(MembershipPriceOverride.id).filter_by(membership_id=m.id, valid_from=D(2026, 11, 21)).scalar())
    assert row is not None
    return g, s, m, row


def plan_call(w, kind, g, m, row, who=None):
    url = f"{API}/org/groups/{g.id}/prices/{row}" if kind == "group" else f"{API}/org/memberships/{m.id}/price-override/{row}"

    def call(dry=False, confirm=None):
        return (who or owner(w)).request("DELETE", url, params={"dry_run": "true"} if dry else None, json={"confirmDebts": confirm} if confirm is not None else None)
    return call


def plan_rows(w, kind, g, m):
    w.db.expire_all()
    return (w.db.query(GroupPrice).filter_by(group_id=g.id, valid_from=D(2026, 11, 21)).count() if kind == "group"
            else w.db.query(MembershipPriceOverride).filter_by(membership_id=m.id, valid_from=D(2026, 11, 21)).count())


@pytest.mark.parametrize("kind", ["group", "student"])
def test_the_cancel_of_a_planned_price_over_money_handed_out_asks_67_000_later_from_21_11(world, fixed_today, kind):
    g, s, m, row = plan_world(world, fixed_today, kind)
    call = plan_call(world, kind, g, m, row)
    probe = call(True)
    assert probe.status_code == 200 and plan_rows(world, kind, g, m) == 1 and journal(world) == [], probe.text          # the probe deletes nothing, writes nothing
    block = expect_block(call, 67_000, 0, 67_000, ok=200)
    assert block["laterFrom"] == "2026-11-21" and block["title"].endswith(f"Сейчас — 0, с 21.11, когда кончится пауза, — 67{NB}000{NB}сум")
    assert plan_rows(world, kind, g, m) == 0
    (line,) = journal(world, DEBT)
    assert line.details["total"] == 67_000
    books(world, s, g, m, today=D(2026, 11, 13), debt_today=0, debt_on_day=67_000, day=LATER_DAY)


@pytest.mark.parametrize("kind", ["group", "student"])
def test_the_cancel_of_a_planned_price_by_a_role_without_the_right_is_refused_without_a_sum_and_nothing_is_deleted(world, fixed_today, kind):
    """The roads of the prices are money roads: an administrator without the right and a teacher are refused (403) at the probe and at the write, with no number, the plan stays."""
    g, s, m, row = plan_world(world, fixed_today, kind)
    for who in ("admin", "teacher"):
        call = plan_call(world, kind, g, m, row, who=make_client(world, user=getattr(world, who)))
        for dry in (True, False):
            r = call(dry)
            assert r.status_code == 403, r.text
            sums_hidden(r, 67_000, 67)
    assert plan_rows(world, kind, g, m) == 1 and journal(world) == []


@pytest.mark.parametrize("kind", ["group", "student"])
def test_the_cancel_of_a_planned_price_when_nothing_was_handed_out_is_200_with_no_block(world, fixed_today, kind):
    g, s, m, row = plan_world(world, fixed_today, kind, handed_out=False)
    call = plan_call(world, kind, g, m, row)
    probe = call(True)
    assert probe.status_code == 200 and probe.json()["issued"] is None and plan_rows(world, kind, g, m) == 1, probe.text
    done = call()
    assert done.status_code == 200 and done.json()["issued"] is None and plan_rows(world, kind, g, m) == 0, done.text
    assert journal(world) == []


def restore_world(w, fixed_today, *, handed_out=True):
    """The return of a cancelled lesson of ANY kind.  Paid 444 000; Mon 23.11 is cancelled by the centre (the deduction 89 000); a make-up Tue 24.11 lifts it (charged 444 000); the make-up is cancelled as «праздник» (the deduction of 23.11
    is back: charged 355 000, free 89 000 - the refund 89 000 is legal); now the make-up is GIVEN BACK («Урок был», kind holiday): the deduction goes again - owed 89 000, the debt today 89 000."""
    from tests.payf_helpers import cancel

    g = centre(w, fixed_today)
    centre_recalc(w)
    s = enrol(w, fixed_today, g)
    m = membership(w, s, g)
    pay(w, m, 444_000, D(2026, 11, 12))
    cancel_future(w, g, "2026-11-23")
    fixed_today(D(2026, 11, 13))
    made = makeup_call(w, g)()
    assert made.status_code == 201 and made.json()["issued"] is None, made.text
    lesson = made.json()["id"]
    cancel(w, g, lesson, "2026-11-24", kind="holiday")
    if handed_out:
        assert account(w, m.id, D(2026, 11, 13)).refundable == 89_000
        refund(w, m, 89_000, expected=89_000, expect=201)
    return g, s, m, lesson


def give_back(w, g, lesson, who=None):
    def call(dry=False, confirm=None):
        body = {"lessonDate": "2026-11-24", "lessonId": lesson, "reason": "Урок был", "expectedKind": "holiday", "dryRun": dry, **({"confirmDebts": confirm} if confirm is not None else {})}
        return (who or owner(w)).post(f"{API}/org/groups/{g.id}/lessons/restore", json=body)
    return call


def test_a_make_up_given_back_after_a_holiday_cancellation_over_money_handed_out_asks_89_000_now(world, fixed_today):
    """The kind of the cancellation is NOT «по вине центра» (the make-up was cancelled as «праздник»): the return still makes the deduction go again, so the check runs for any kind."""
    g, s, m, lesson = restore_world(world, fixed_today)
    assert account(world, m.id, D(2026, 11, 13)).recalculated == 89_000
    block = expect_block(give_back(world, g, lesson), 89_000, 89_000, 0, ok=200, needs="RECALC_DEBTS_REQUIRED")
    assert block["students"] == 1
    (line,) = journal(world, DEBT)
    assert (line.details["total"], line.details["lessonId"], line.details["lessonDate"]) == (89_000, lesson, "2026-11-24")
    books(world, s, g, m, today=D(2026, 11, 13), debt_today=89_000)


def test_a_cancelled_lesson_given_back_by_a_role_without_the_right_over_money_handed_out_is_refused_without_a_sum(world, fixed_today):
    g, s, m, lesson = restore_world(world, fixed_today)
    call = give_back(world, g, lesson, who=make_client(world, user=world.admin))
    for dry in (True, False):
        r = call(dry)
        assert r.status_code == 409 and code(r) == "RECALC_ISSUED_NEEDS_MONEY_RIGHT", r.text
        sums_hidden(r, 89_000, 89)
    assert account(world, m.id, D(2026, 11, 13)).recalculated == 89_000 and journal(world) == []


@pytest.mark.parametrize("who", ["owner", "admin"])
def test_a_cancelled_lesson_given_back_when_nothing_was_handed_out_is_200_with_no_block_for_both_roles(world, fixed_today, who):
    g, s, m, lesson = restore_world(world, fixed_today, handed_out=False)
    client = owner(world) if who == "owner" else make_client(world, user=world.admin)
    call = give_back(world, g, lesson, who=client)
    probe = call(True)
    assert probe.status_code == 200 and probe.json().get("issued") is None, probe.text
    done = call()
    assert done.status_code == 200 and done.json().get("issued") is None, done.text
    assert journal(world) == []


# ----------------------------------------------------------------------------------------------------------------- the locks (a substitution of Д-2б: no thread, the call itself is the proof)
def test_the_return_of_a_cancelled_lesson_of_any_kind_takes_the_lock_of_the_memberships_over_money_handed_out(world, fixed_today, monkeypatch):
    """2.7: the lock of the memberships is taken for a lesson of ANY kind (the make-up was cancelled as a holiday - not «по вине центра») not by the probe."""
    from src.auth import recalc_issued

    taken = []
    real = recalc_issued.lock_memberships
    monkeypatch.setattr(recalc_issued, "lock_memberships", lambda db, group_id: (taken.append(str(group_id)), real(db, group_id))[1])
    g, s, m, lesson = restore_world(world, fixed_today)
    call = give_back(world, g, lesson)
    taken.clear()
    block = call(True).json()["issued"]
    assert taken == [], "the probe takes no lock"
    assert call(False, confirm_of(block)).status_code == 200
    assert str(g.id) in taken, ("the lock of the memberships", taken)


def test_the_return_of_a_cancelled_lesson_takes_the_lock_where_nothing_is_handed_out(world, fixed_today, monkeypatch):
    from src.auth import recalc_issued

    taken = []
    real = recalc_issued.lock_memberships
    monkeypatch.setattr(recalc_issued, "lock_memberships", lambda db, group_id: (taken.append(str(group_id)), real(db, group_id))[1])
    g, s, m, lesson = restore_world(world, fixed_today, handed_out=False)
    r = give_back(world, g, lesson)()
    assert r.status_code == 200 and str(g.id) in taken, (r.text, taken)


@pytest.mark.parametrize("kind", ["group", "student"])
def test_a_price_cancel_that_loses_a_race_at_the_final_commit_is_409_price_conflict_not_500(world, fixed_today, monkeypatch, kind):
    """The guard of the price write (``pricing.write_guard``) stands around the commit of the check: an integrity error at the final commit is the 409 ``PRICE_CONFLICT`` to repeat, the plan stays."""
    from sqlalchemy.exc import IntegrityError

    from src.auth import issued_check

    g, s, m, row = plan_world(world, fixed_today, kind)
    call = plan_call(world, kind, g, m, row)
    block = call(True).json()["issued"]

    def lose(self):
        raise IntegrityError("insert", {}, Exception("duplicate key"))

    monkeypatch.setattr(issued_check.IssuedWatch, "settle", lose)
    r = call(False, confirm_of(block))
    assert r.status_code == 409 and code(r) == "PRICE_CONFLICT", r.text
    assert plan_rows(world, kind, g, m) == 1 and journal(world) == []
