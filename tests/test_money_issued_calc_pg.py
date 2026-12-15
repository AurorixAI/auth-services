"""MONEY-ISSUED Д-1 through the routes of the product (PostgreSQL): the judge of the day of a refund and the limit of a refund (С1), the cancelled leaving that is not a second participation, the record of a debt (1.4-1.6).

World (hand-counted, LESSONS 137, 144): «Общий месяц» from the 1st (or the personal period), 800 000 a month, Mon + Wed 10:00, November 2026: Mon 2 9 16 23 30, Wed 4 11 18 25 = 9 lessons; the student comes Thu 12.11:
16 18 23 25 30 = 5 of 9 = 444 000; with a pause 12-20.11 the lessons 23 25 30 = 3 of 9 = 267 000, so 177 000 of 444 000 is returnable.
"""
from datetime import date

import pytest

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from tests.money1b_helpers import add, fresh_student
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, no_exams, pay, put_pause  # noqa: F401  (autouse fixture)
from tests.test_money2_fix_r3_pg import leave
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, settings_block  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]
D = date


def inp_of(w, m, day):
    w.db.expire_all()
    loader = ls.LedgerLoader(w.db, str(w.org.id), day)
    loader.load_facts([m.id])
    return loader.build_input(m.id)


def over_of(w, m, day):
    return sum(x.over for x in bl.outflows_over_limit(inp_of(w, m, day)))


def allowed_on(w, m, on):
    """What the product allows for a refund DATED ``on`` (a refund of a huge sum is refused with the number)."""
    r = owner(w).post(f"{API}/org/memberships/{m.id}/refunds", params={"dry_run": "true"}, json={"amount": 10_000_000, "method": "cash", "reason": "ученик не придёт", "effective_on": on.isoformat()})
    assert r.status_code == 422, r.text
    return r.json()["detail"]["refundable"]


def refund_on(w, m, amount, on):
    r = owner(w).post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": amount, "method": "cash", "reason": "ученик не придёт", "effective_on": on.isoformat()})
    assert r.status_code == 201, r.text


def test_the_judge_answers_are_equal_in_the_world_with_a_cancelled_leaving_and_without_it(world, fixed_today):
    """Two students of one group, the same money and the same pause 12-20.11; the second one was written down, left by mistake and came back the SAME day (the cancel of the leaving opens a new piece: the pieces are NOT merged,
    the loader gives the new piece the ``chain`` of the first).  Every answer of the judge and of the limit is the same for both."""
    g = centre(world, fixed_today)
    pairs = []
    for name in ("Аля", "Бек"):
        st = enrol(world, fixed_today, g, name)
        m = membership(world, st, g)
        pay(world, m, 444_000, D(2026, 11, 12))
        put_pause(world, m, "2026-11-12", "2026-11-20")
        pairs.append((st, m))
    leave(world, g, pairs[1][0])
    add(world, pairs[1][0], group=g, mode="add")
    fixed_today(D(2026, 11, 13))
    for _st, m in pairs:
        refund_on(world, m, 177_000, D(2026, 11, 13))
    fixed_today(D(2026, 11, 16))
    answers = []
    for _st, m in pairs:
        inp = inp_of(world, m, D(2026, 11, 16))
        answers.append((bl.run_ledger(inp).free, over_of(world, m, D(2026, 11, 16)), [bl.refund_limit(inp, D(2026, 11, d)).amount for d in (12, 13, 14, 16)]))
    assert answers[0] == answers[1] and answers[0][1] == 0, answers


def _centre_of(kind, world, fixed_today):
    if kind == "package":
        settings_block(world, period_mode="lessons", lessons_per_payment=8)
    return centre(world, fixed_today, personal=kind == "personal")


@pytest.mark.parametrize("kind", ["month", "personal"])
def test_c1_every_accepted_refund_has_no_excess_right_after_it_is_written(world, fixed_today, kind):
    """С1 by routes.  Pause 12-20.11, 444 000 paid 12.11, today 18.11.  Refunds are asked for the date (today, -1, -5 days) and for every one the product accepts the sum it allows: right after the record the excess of
    EVERY refund of the account is 0 (the judge and the limit are one calculation).  Counted: dates accepted (a limit > 0)."""
    g = _centre_of(kind, world, fixed_today)
    st = enrol(world, fixed_today, g)
    m = membership(world, st, g)
    for _ in range(2 if kind == "personal" else 1):          # the personal period costs 800 000 whole: two payments, one of them is returnable (800 000 - held 800 000 ... 800 000 free)
        pay(world, m, 800_000 if kind == "personal" else 444_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-20")
    fixed_today(D(2026, 11, 18))
    accepted = []
    for on in (D(2026, 11, 18), D(2026, 11, 17), D(2026, 11, 13)):
        room = allowed_on(world, m, on)
        if room > 0:
            refund_on(world, m, min(room, 100_000), on)
            accepted.append(on)
        assert over_of(world, m, D(2026, 11, 18)) == 0, (kind, on)
    assert len(accepted) == (3 if kind == "personal" else 2), accepted          # by hand: month 177 000 returnable: 18.11 takes 100 000, 17.11 the 77 000 left (min of today 77 000 and the judge 177 000 less the later 100 000), 13.11 has 0: 2 accepted; personal 1 600 000 paid - held 800 000: 800 000 free, three asks of 100 000 are all inside: 3
