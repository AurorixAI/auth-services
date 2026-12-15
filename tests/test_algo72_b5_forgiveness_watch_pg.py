"""ALGO-72 Б5 + В5: the forgiveness of a CONFIRMED debt writes the opposite line, and the cancellation of such a forgiveness asks the debt to be confirmed again (PostgreSQL, the routes of the product).

World of ``leaver`` (test_ledger_freeze_b_pg, hand-counted there): November 2026, 800 000 a month, he left 12.11 (4 of 8 lessons = 400 000 charged) and took 400 000 back.  The price corrected to 1 000 000 from 01.11
(the person confirms the debt in the window): 4 of 8 = 500 000, refundable 800 000 - 500 000 = 300 000, 400 000 were given: the debt of 100 000 stands above the money handed out (the line «0 -> 100 000»).

Б5:  forgive 100 000 (all)  -> the debt is 0: the line ``debt_confirmed_undone`` 100 000 («100 000 -> 0»); forgive 40 000 -> the line of 40 000 («100 000 -> 60 000»); a debt that was never confirmed (nobody was refunded) -> no line.
В5:  cancel the forgiveness (the 100 000 are back): the window (``dry_run``) names the debt in the block ``issued`` (the same block as the cancellation of a payment); without the confirmation the cancellation is refused
     (409 ``ISSUED_DEBTS_REQUIRED``, nothing written); with it the debt is confirmed again - the reconciliation of the money handed out has nothing that ``stands`` (``check_issued``); without the watch it would find 100 000.
"""
import pytest

from src.auth import money_reconcile as mr
from src.auth import recalc_issued as ri
from src.auth.payments_service import PaymentService
from tests.test_ledger_freeze_b_pg import API, D, debts_of, journal, leaver, set_price  # noqa: F401
from tests.test_ledger_freeze_b_pg import world, fixed_today, needs_pg, pg_session, clock  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import no_exams, stand, student  # noqa: F401
from tests.test_pay2_api_pg import membership, owner
from tests.test_pay_tails_money_pg import forgive

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
NB = " "


def confirmed(world, fixed_today):
    g, s = leaver(world, fixed_today)
    fixed_today(D(2026, 11, 20))
    set_price(world, g, 1_000_000, confirm=debts_of(set_price(world, g, 1_000_000, dry=True).json()["issued"]))
    return g, s


def undone(world):
    return journal(world, "debt_confirmed_undone")


def stands(world, s, g):
    """What ``check_issued`` of the nightly reconciliation would call «stands» for this membership: the money handed out above «можно вернуть» that no confirmed line covers (the same arithmetic as the night: ``ri.standing``)."""
    world.db.expire_all()
    mid = membership(world, s, g).id
    loader = PaymentService(world.db)._loader(str(world.org.id), recalc=True)
    (entry,) = loader.run([mid])
    lines = ri.confirmed_lines(world.db, world.org.id).get(str(mid), [])
    acting = sum(part for _line, part in ri.standing(world.db, lines, entry.inp, int(entry.ledger.debt), entry.ledger))
    found = mr.check_issued(world.org.id, mid, entry.inp, entry.ledger, acting)
    return sum(f.details.get("stands", 0) for f in found), int(entry.ledger.debt)


def test_b5_the_whole_confirmed_debt_forgiven_writes_the_opposite_line(world, fixed_today):
    g, s = confirmed(world, fixed_today)
    assert undone(world) == [] and stands(world, s, g) == (0, 100_000)
    forgive(world, s, g)                                           # all: 100 000
    (line,) = undone(world)
    assert (line.details["debt"], line.details["before"], line.details["after"]) == (100_000, 100_000, 0)
    assert line.details["text"] == f"Долг после исправления снят: долг прощён, 100{NB}000{NB}сум"
    assert stands(world, s, g) == (0, 0)


def test_b5_a_part_forgiven_writes_the_line_of_that_part(world, fixed_today):
    g, s = confirmed(world, fixed_today)
    forgive(world, s, g, 40_000)
    (line,) = undone(world)
    assert (line.details["debt"], line.details["before"], line.details["after"]) == (40_000, 100_000, 60_000)
    assert stands(world, s, g) == (0, 60_000)           # 60 000 still stand and are still confirmed
    forgive(world, s, g, 60_000)                         # the rest: a second line
    assert sorted(r.details["debt"] for r in undone(world)) == [40_000, 60_000]


def test_b5_a_debt_that_was_never_confirmed_writes_no_line(world, fixed_today):
    # hand: nobody was refunded, the student simply does not pay: the debt of the month (800 000 from 13.11 on the lessons that have begun) is forgiven - there is no confirmed line to take back
    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Должник", D(2026, 10, 28))
    fixed_today(D(2026, 11, 20))
    forgive(world, s, g, 100_000)
    assert undone(world) == []


def test_b5_cancelling_the_forgiveness_asks_the_debt_again_and_with_it_the_reconciliation_is_clean(world, fixed_today):
    g, s = confirmed(world, fixed_today)
    writeoff = forgive(world, s, g)["writeoff"]["id"]
    assert stands(world, s, g) == (0, 0)
    base = f"{API}/org/writeoffs/{writeoff}/void"
    # the window: the block names the debt that comes back (the 100 000 stand above the 400 000 handed out)
    probe = owner(world).post(base, params={"dry_run": "true"}, json={"reason": "ошибка в прощении"})
    assert probe.status_code == 200, probe.text
    block = probe.json()["issued"]
    assert sorted(d["debt"] for d in block["debts"]) == [100_000] and probe.json()["dry_run"] is True
    # without the confirmation: refused with the block, nothing written (the forgiveness is alive)
    refused = owner(world).post(base, json={"reason": "ошибка в прощении"})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "ISSUED_DEBTS_REQUIRED" and refused.json()["detail"]["issued"] == block
    assert stands(world, s, g) == (0, 0)
    # with it: the debt is back and confirmed again - nothing stands for the night
    done = owner(world).post(base, json={"reason": "ошибка в прощении", "confirmDebts": debts_of(block)})
    assert done.status_code == 200, done.text
    assert done.json()["issued"] == block and done.json()["dry_run"] is False
    assert stands(world, s, g) == (0, 100_000)
    last = journal(world, "debt_confirmed_after_correction")[-1]
    assert last.details["what"] == "прощение отменено" and [x["debt"] for x in last.details["students"]] == [100_000]          # the debt is confirmed again: the line of the journal says what and how much


def test_b5_cancelling_a_forgiveness_that_hands_out_nothing_has_no_block(world, fixed_today):
    # a plain debtor (nobody refunded): the cancellation of his forgiveness has no money handed out above it: no block, no confirmation asked
    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Должник", D(2026, 10, 28))
    fixed_today(D(2026, 11, 20))
    writeoff = forgive(world, s, g, 100_000)["writeoff"]["id"]
    r = owner(world).post(f"{API}/org/writeoffs/{writeoff}/void", json={"reason": "ошибка в прощении"})
    assert r.status_code == 200 and r.json()["issued"] is None
