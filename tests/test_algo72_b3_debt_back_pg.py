"""ALGO-72 Б3-2 (the pack Б-III): the cancellation of a forgiveness (``debt_back``) through the routes of the product (PostgreSQL).

World (``with_ordinary_debt``, hand-counted): the price 800 000, a stayer pays 1 600 000 on 3.11 (Nov + Dec), takes 800 000 back on 4.11 (the advance of December: legal), the price is corrected to 1 000 000 from 01.11 on 5.11:
November 1 000 000, «можно вернуть» on 4.11 = 1 600 000 - 1 000 000 = 600 000, 800 000 went -> 200 000 stand above: the debt of 200 000 CONFIRMED on 5.11.  On 2.12 December (1 000 000) is charged and unpaid:
the debt is 1 000 000 + 1 000 000 - 800 000 (the money that stayed) = 1 200 000 = 200 000 confirmed + 1 000 000 ordinary.
  Б3-2-1  forgive 50 000 on 3.12 (the debt 1 150 000: the confirmed 200 000 still stand in it - no line is taken back); cancel the forgiveness on 4.12: nothing handed out changed -> NO block (before the fix: a false block
          of 50 000 and, after its confirmation, a NEW line of 4.12 that restarted the term of the debt); the term of the confirmed 200 000 is the line of 5.11.
  Б3-2-2  forgive ALL (1 200 000): the confirmed 200 000 stand no more (the line is taken back: ``debt_confirmed_undone`` 200 000); cancel on 4.12: the 200 000 come back above the money handed out -> the block on 200 000
          (the 1 000 000 of December are not handed-out money: not in the block); confirmed again, its term runs from the ORIGINAL line (5.11), not from 4.12.
"""
import pytest

from tests.money1b_helpers import account
from tests.money_issued_helpers import standing_days_of

from src.auth import recalc_issued as ri
from tests.test_algo72_b5_forgiveness_watch_pg import confirmed, forgive, journal, stands  # noqa: F401
from tests.test_algo72_b5_forgiveness_watch_pg import world, fixed_today, needs_pg, pg_session, clock, no_exams  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import paid, stand, student  # noqa: F401
from tests.test_ledger_freeze_b_pg import API, D, dated_price, debts_of, set_price
from tests.test_pay2_api_pg import membership, owner

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def with_ordinary_debt(world, fixed_today):
    """A stayer: Nov + Dec paid at once (1 600 000 on 3.11), 800 000 refunded on 4.11 (legal: the advance of December), the price corrected to 1 000 000 from 01.11 on 5.11: the refund stands 200 000 above
    («можно вернуть» = 1 600 000 - 1 000 000 - ... judged on 4.11: 800 000 left for November at 1 000 000 -> 600 000 may go, 800 000 went) -> the debt of 200 000 CONFIRMED on 5.11.  On 2.12 December is charged (1 000 000, unpaid):
    the debt is 1 000 000 + 1 000 000 - 800 000 = 1 200 000, the confirmed part 200 000, the ordinary 1 000 000."""
    g = stand(world, fixed_today)
    dated_price(world, g)
    s = student(world, fixed_today, g, "Остался", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 1_600_000, D(2026, 11, 3))
    m = membership(world, s, g)
    fixed_today(D(2026, 11, 4))
    r = owner(world).post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": 800_000, "method": "cash", "reason": "ученик не придёт"})
    assert r.status_code == 201, r.text
    fixed_today(D(2026, 11, 5))
    set_price(world, g, 1_000_000, confirm=debts_of(set_price(world, g, 1_000_000, dry=True).json()["issued"]))
    fixed_today(D(2026, 12, 2))
    return g, s, m


def days_of(world, m):
    world.db.expire_all()
    return standing_days_of(world, m)


def cancel(world, writeoff, *, confirm=None, dry=False):
    body = {"reason": "ошибка в прощении", **({"confirmDebts": confirm} if confirm is not None else {})}
    return owner(world).post(f"{API}/org/writeoffs/{writeoff}/void", params={"dry_run": "true"} if dry else {}, json=body)


def test_b3_2_1_cancelling_a_part_forgiveness_of_a_world_where_nothing_handed_out_changed_has_no_block_and_the_term_stands(world, fixed_today):
    g, s, m = with_ordinary_debt(world, fixed_today)
    assert days_of(world, m) == [(D(2026, 11, 5), 200_000)]
    assert account(world, m.id, D(2026, 12, 3)).debt == 1_200_000
    fixed_today(D(2026, 12, 3))
    writeoff = forgive(world, s, g, 50_000)["writeoff"]["id"]
    assert journal(world, "debt_confirmed_undone") == []          # the confirmed 100 000 stand inside the debt 250 000: nothing taken back
    fixed_today(D(2026, 12, 4))
    probe = cancel(world, writeoff, dry=True)
    assert probe.status_code == 200 and probe.json()["issued"] is None, probe.text
    done = cancel(world, writeoff)
    assert done.status_code == 200 and done.json()["issued"] is None, done.text
    assert len(journal(world, "debt_confirmed_after_correction")) == 1          # the line of 5.11 only: no new one
    assert days_of(world, m) == [(D(2026, 11, 5), 200_000)]          # the term of the 100 000 still runs from 5.11


def test_b3_2_2_cancelling_the_forgiveness_of_the_whole_confirmed_debt_blocks_100_000_and_the_term_runs_from_the_original_line(world, fixed_today):
    g, s, m = with_ordinary_debt(world, fixed_today)
    fixed_today(D(2026, 12, 3))
    writeoff = forgive(world, s, g)["writeoff"]["id"]          # all: 1 200 000
    (undone,) = journal(world, "debt_confirmed_undone")
    assert undone.details["debt"] == 200_000
    assert days_of(world, m) == []
    fixed_today(D(2026, 12, 4))
    probe = cancel(world, writeoff, dry=True)
    assert probe.status_code == 200 and probe.json()["issued"]["total"] == 200_000, probe.text
    refused = cancel(world, writeoff)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "ISSUED_DEBTS_REQUIRED" and refused.json()["detail"]["issued"]["total"] == 200_000
    done = cancel(world, writeoff, confirm=debts_of(probe.json()["issued"]))
    assert done.status_code == 200, done.text
    assert days_of(world, m) == [(D(2026, 11, 5), 200_000)]          # NOT 25.11: the debt that came back keeps its age
    assert [x.details["total"] for x in journal(world, "debt_confirmed_after_correction")][-1] == 200_000          # the line of the journal says who confirmed it again
