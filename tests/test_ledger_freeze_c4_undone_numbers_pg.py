"""С4: the line «Долг после исправления снят» carries the part of the confirmed line that stood BEFORE and AFTER the action (``before`` / ``after``), not only what was taken in this action.

World of ``leaver`` (test_ledger_freeze_b_pg): 800 000 a month, he left 12.11 (4 of 8 = 400 000 charged, 400 000 refunded).  The price corrected to 1 000 000 from 01.11: 4 of 8 = 500 000, refundable
800 000 - 500 000 = 300 000, 400 000 were given: the debt of 100 000 is confirmed (the line «0 → 100 000»).
"""
import pytest
from sqlalchemy.orm.attributes import flag_modified

from src.models.auth import OrgMoneyAudit
from tests.test_ledger_freeze_b_pg import API, D, debts_of, journal, leaver, set_price  # noqa: F401
from tests.test_ledger_freeze_b_pg import world, fixed_today, needs_pg, pg_session, clock  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import paid
from tests.test_pay2_api_pg import owner
from tests.test_pay_tails_money_pg import forgive

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def confirmed(world, fixed_today):
    g, s = leaver(world, fixed_today)
    fixed_today(D(2026, 11, 20))
    set_price(world, g, 1_000_000, confirm=debts_of(set_price(world, g, 1_000_000, dry=True).json()["issued"]))
    return g, s


def lines(world):
    page = owner(world).get(f"{API}/org/payments/decisions", params={"from": "2026-11-01", "to": "2026-11-30"}).json()
    return [r for r in page["rows"] if r["kind"] == "debt_confirmed_undone"]


def pair(r):
    return (r["debt_before"], r["debt_after"], r["amount"])


def test_c4_a_partly_paid_debt_shows_what_stood_before_and_after_then_the_taking_back_shows_the_rest(world, fixed_today):
    # hand: 100 000 confirmed; he pays 40 000 on 21.11 -> 100 000 - 40 000 = 60 000 stand: the line «100 000 → 60 000» (a) with the words «оплата внесена, 40 000 сум».
    # 25.11 the price goes back to 800 000: the 60 000 that stand are taken back: «60 000 → 0» (b).
    g, s = confirmed(world, fixed_today)
    paid(world, fixed_today, s, g, 40_000, D(2026, 11, 21))
    (part_line,) = lines(world)
    assert pair(part_line) == (100_000, 60_000, 0) and part_line["line"] == "оплата внесена"
    (audit,) = world.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == world.org.id, OrgMoneyAudit.action == "debt_confirmed_undone").all()
    assert audit.details["text"] == "Долг после исправления снят: оплата внесена, 40\u00a0000\u00a0сум" and audit.details["debt"] == 40_000          # the taken part stays in the text
    fixed_today(D(2026, 11, 25))
    set_price(world, g, 800_000)
    rows = lines(world)
    assert sorted(pair(r) for r in rows) == [(60_000, 0, 0), (100_000, 60_000, 0)]


def test_c4_taken_back_with_no_payment_is_the_whole_sum(world, fixed_today):
    # hand: 100 000 confirmed, the price goes back: 100 000 → 0 (the test of С3).
    g, s = confirmed(world, fixed_today)
    fixed_today(D(2026, 11, 25))
    set_price(world, g, 800_000)
    (r,) = lines(world)
    assert pair(r) == (100_000, 0, 0)


def test_c4_forgiven_part_then_taken_back(world, fixed_today):
    # hand: 100 000 confirmed; the owner forgives 40 000 -> 60 000 stand; ALGO-72 Б5: the forgiveness writes its own opposite line - what stood before and after it, «100 000 → 60 000» (the words «долг прощён», 40 000);
    # the price goes back: the line shows what stood after the forgiveness, «60 000 → 0».  (Before Б5 the forgiveness wrote no line: ``before == []``.)
    g, s = confirmed(world, fixed_today)
    forgive(world, s, g, 40_000)
    before = sorted((pair(r), r["line"]) for r in lines(world))
    fixed_today(D(2026, 11, 25))
    set_price(world, g, 800_000)
    got = sorted(pair(r) for r in lines(world))
    assert (before, got) == ([((100_000, 60_000, 0), "долг прощён")], [(60_000, 0, 0), (100_000, 60_000, 0)])
    assert (60_000, 0, 0) in got


def test_c4_an_old_record_without_before_and_after_shows_the_taken_sum(world, fixed_today):
    # hand: a record written before С4 has only ``debt`` = 100 000: «100 000 → 0».  (The legacy record is made by removing the two fields from a real one - there is no other way to get one.)
    g, s = confirmed(world, fixed_today)
    fixed_today(D(2026, 11, 25))
    set_price(world, g, 800_000)
    (row,) = world.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == world.org.id, OrgMoneyAudit.action == "debt_confirmed_undone").all()
    assert (row.details["before"], row.details["after"], row.details["debt"]) == (100_000, 0, 100_000)
    row.details = {k: v for k, v in row.details.items() if k not in ("before", "after")}
    flag_modified(row, "details")
    world.db.commit()
    (r,) = lines(world)
    assert pair(r) == (100_000, 0, 0)
