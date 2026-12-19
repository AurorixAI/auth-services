"""ALGO-91 (MONEY_OUTFLOW_THEORY, Редакция 2): the PROPERTIES of the outflow rule on generated worlds (three modes: the common month, the personal period, packages; many facts of one day: payments, forgivings, refunds with the limit of the product,
cancels, corrections, voids, restores; and the there-and-back transfer of a day with the DERIVED sum).  The number of worlds of an ordinary run is small (the file stays under a minute); the wide run is the variable ``OUTFLOW_WORLDS`` (worlds per mode).

  И2  a payment that is the LAST by (date, moment) does not reduce the forgiveness that is used and does not move a piece of an earlier record; no refund takes it.
  И3  without forgivings every sum of the account equals the old rule (only who gave the refunded money changes).
  И4  there and back in one day = the trip was not made (the account of A equals the account without it).
  W   the window «Внести оплату» (the probe at the end of time) = the recorded payment (the same pieces, the same account).
  E   a payment is exact for the student: its pieces + what was taken from it = its sum."""
import os
import random
from dataclasses import replace

import pytest

from src.auth import billing_ledger as bl
from tests.outflow_order_tools import AMOUNTS, DAY, dense_world, old_apply_outflows, trip_world
from tests.pay2_ledger_helpers import at

pytestmark = pytest.mark.time_limit(240)

N = int(os.environ.get("OUTFLOW_WORLDS", "120"))
MODES = ("common", "personal", "packages")


def sums(L):
    return (L.debt, L.advance, L.written_off, L.charged, L.refundable, L.paid, L.refunded, L.free, tuple(sorted(L.flags)))


def under_old(fn, *a):
    real = bl.apply_outflows
    bl.apply_outflows = old_apply_outflows
    try:
        return fn(*a)
    finally:
        bl.apply_outflows = real


def pieces(L, skip=()):
    return {(a.credit_id, a.segment_id): a.amount for a in L.allocations if a.credit_id not in skip and a.segment_id != bl.ADVANCE_SEGMENT}


def worlds(mode, **kw):
    for seed in range(N):
        yield seed, dense_world(random.Random(f"{mode}-{seed}-{sorted(kw.items())}"), mode, **kw)


STATS = {}


def _count(name, **kw):
    for k, v in kw.items():
        STATS[(name, k)] = STATS.get((name, k), 0) + v


@pytest.mark.parametrize("mode", MODES)
def test_i2_the_last_payment_does_not_reduce_the_forgiveness_and_does_not_move_pieces(mode):
    bad = []
    with_refund = with_forgiveness = 0
    for seed, inp in worlds(mode):
        L0 = bl.run_ledger(inp)
        if bl.F_OUTFLOW_EXCEEDS in L0.flags:
            continue
        with_refund += bool(inp.outflows)
        with_forgiveness += L0.written_off > 0
        amount = random.Random(seed).choice(AMOUNTS)
        new = bl.Credit("zz", bl.PAYMENT, inp.today, at(inp.today, 1300), amount)
        L1 = bl.run_ledger(replace(inp, credits=(*inp.credits, new)))
        why = []
        if L1.written_off < L0.written_off:
            why.append(f"forgiveness {L0.written_off}->{L1.written_off}")
        if pieces(L1, skip=("zz",)) != pieces(L0):
            why.append("pieces moved")
        if L1.refunded_from.get("zz", 0) or L1.transferred_from.get("zz", 0):
            why.append("an outflow took the new payment")
        if why:
            bad.append((seed, why))
    assert not bad, f"{len(bad)} of {N} worlds: {bad[:3]}"
    assert with_refund > 0 and with_forgiveness > 0 or N < 20, (with_refund, with_forgiveness)      # the property is not empty


@pytest.mark.parametrize("mode", MODES)
def test_i3_without_forgivings_every_sum_equals_the_old_rule(mode):
    bad, refunds = [], 0
    for seed, inp in worlds(mode, forgive=False):
        refunds += bool(inp.outflows)
        new, old = bl.run_ledger(inp), under_old(bl.run_ledger, inp)
        if sums(new) != sums(old):
            bad.append((seed, sums(new), sums(old)))
    assert not bad, f"{len(bad)} of {N}: {bad[:2]}"
    assert refunds > 0 or N < 20


@pytest.mark.parametrize("mode", MODES)
def test_window_equals_record_and_the_payment_is_exact(mode):
    bad = []
    for seed, inp in worlds(mode):
        today = inp.today
        amount = random.Random(seed).choice(AMOUNTS)
        probe = bl.run_ledger(replace(inp, credits=(*inp.credits, bl.Credit("layout", bl.PAYMENT, today, bl.PROBE_MOMENT, amount))))
        rec = bl.run_ledger(replace(inp, credits=(*inp.credits, bl.Credit("rec", bl.PAYMENT, today, at(today, 1300), amount))))
        if sums(probe) != sums(rec) or {k[1]: v for k, v in pieces(probe).items() if k[0] == "layout"} != {k[1]: v for k, v in pieces(rec).items() if k[0] == "rec"}:
            bad.append((seed, "window != record"))
        for L, cid in ((probe, "layout"), (rec, "rec")):
            got = sum(a.amount for a in L.allocations if a.credit_id == cid) + L.refunded_from.get(cid, 0) + L.transferred_from.get(cid, 0)
            if got != amount and bl.F_OUTFLOW_EXCEEDS not in L.flags:
                bad.append((seed, cid, got, amount))
        if rec.refunded_from.get("rec", 0):
            bad.append((seed, "a refund took the new payment"))
    assert not bad, f"{len(bad)} of {N}: {bad[:3]}"


def test_i4_there_and_back_in_one_day_is_not_a_trip_and_the_payment_i2():
    bad, with_trip_pay = [], 0
    for seed in range(N * 10):
        trip, plain = trip_world(random.Random(f"trip-{seed}"))
        a, b = trip.run("A"), plain.run("A")
        if bl.F_OUTFLOW_EXCEEDS in a.flags or bl.F_OUTFLOW_EXCEEDS in b.flags:
            if a.flags != b.flags:
                bad.append((seed, "flags", a.flags, b.flags))
            continue
        with_trip_pay += any(c.on == DAY and bl.entered_at(c) > at(DAY, 660) and c.kind == bl.PAYMENT for c in trip.i["A"].credits)
        if sums(a) != sums(b):
            bad.append((seed, sums(a), sums(b)))
    assert not bad, f"{len(bad)} of {N * 10}: {bad[:2]}"
    assert with_trip_pay > 0 or N < 20
