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
