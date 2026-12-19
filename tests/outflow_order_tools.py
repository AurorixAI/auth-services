"""ALGO-91 (MONEY_OUTFLOW_THEORY, Редакция 2): the tools of the tests of ``billing_ledger.apply_outflows`` - the pure model of a transfer A -> B -> A WITH THE SUM DERIVED the way the loader does it, and a generator of worlds with refunds.

``Net`` = the model of ``x_of``: the sum of a transfer is DERIVED again at every reading as the ``refundable`` of the account of the source SLICED BY THE DAY of the transfer (``sliced_input``) - so a payment of the same day entered after the transfer is in it."""
from __future__ import annotations

import random
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from src.auth import billing_ledger as bl
from tests import pay_tails_b7_tools as T
from tests.pay2_ledger_helpers import D, at

DAY = D(2026, 12, 19)
D1 = D(2026, 12, 10)


def old_apply_outflows(credits, outflows):
    """The rule BEFORE ALGO-91 (the byte-for-byte meaning of the old function): every outflow takes from the newest money dated on or before it, then from the rest."""
    net = {c.id: c.amount for c in credits}
    refunded_from = {c.id: 0 for c in credits}
    transferred_from = {c.id: 0 for c in credits}
    money = sorted((c for c in credits if c.kind not in bl.NOT_CASH), key=bl._credit_key)
    exceeds = False
    for out in sorted(outflows, key=bl._credit_key):
        need = out.amount
        cut = refunded_from if out.kind == bl.REFUND else transferred_from
        for c in reversed([c for c in money if c.on <= out.on]):
            take = min(need, net[c.id])
            net[c.id] -= take
            cut[c.id] += take
            need -= take
            if need == 0:
                break
        if need > 0:
            for c in reversed(money):
                take = min(need, net[c.id])
                net[c.id] -= take
                cut[c.id] += take
                need -= take
                if need == 0:
                    break
            exceeds = True
    return net, refunded_from, transferred_from, exceeds


@dataclass
class Link:
    id: str
    src: str
    dst: str
    on: date
    at: datetime


class Net:
    """``inputs`` = {'A': LedgerInput without links, 'B': ...}; ``links`` in order of entering."""

    def __init__(self, inputs, links):
        self.i, self.l, self.memo = inputs, links, {}

    def build(self, g, before=None):
        inp = self.i[g]
        cr, ou = list(inp.credits), list(inp.outflows)
        for t in self.l:
            if before is not None and t.at >= before.at:
                continue
            a = self.x(t) if t.dst == g or t.src == g else 0
            if a > 0 and t.dst == g:
                cr.append(bl.Credit(f"in:{t.id}", bl.TRANSFER_IN, t.on, t.at, a))
            if a > 0 and t.src == g:
                ou.append(bl.Outflow(f"out:{t.id}", bl.TRANSFER_OUT, t.on, t.at, a))
        out = replace(inp, credits=tuple(cr), outflows=tuple(ou))
        return bl.sliced_input(out, before.on, before.at) if before is not None else out

    def x(self, t):
        if t.id not in self.memo:
            self.memo[t.id] = bl.run_ledger(bl.sliced_input(self.build(t.src, t), t.on)).refundable
        return self.memo[t.id]

    def run(self, g):
        return bl.run_ledger(self.build(g))


def round_trip_world(credits, extra=(), forgiven_min=None, first=D1, price=356_000, trip=True):
    """The student of group A since ``first``; ``trip``: A -> B at 10:00 of DAY and back to A at 11:00 of DAY (B: no stay of its own).  Returns (Net, links)."""
    m1, m2 = at(DAY, 600), at(DAY, 660)
    stays = [bl.Stay(first, DAY, at(first, 0), m1), bl.Stay(DAY, None, m2, chain=(first, at(first, 0)))] if trip else [bl.Stay(first, None, at(first, 0))]
    a = T.make(today=DAY, stays=stays, price_at=T.flat(price), credits=[*credits, *extra], start=D(2026, 9, 1))
    b = T.make(today=DAY, stays=[], price_at=T.flat(price), start=D(2026, 9, 1))
    links = [Link("1", "A", "B", DAY, m1), Link("2", "B", "A", DAY, m2)] if trip else []
    return Net({"A": a, "B": b}, links)


def asof(inp, e):
    """The account as it was on day ``e``: today = e, the stays that ended later are open, only the lessons already held."""
    stays = tuple(s if s.last is None or s.last <= e else replace(s, last=None, left_at=None) for s in inp.stays if s.first <= e)
    return replace(inp, today=e, stays=stays or inp.stays[:1], counted_lessons=tuple(c for c in inp.counted_lessons if c.day <= e))


def _back(rng, e, p):
    return T._any_day(rng, T.EARLIEST, e) if rng.random() < p else e


AMOUNTS = (1000, 50_000, 100_000, 200_000, 420_000, 600_000)


def dense_world(rng, mode, forgive=True, refunds=True, trip=False):
    """Several days with MANY facts each (payments, forgivings, refunds - the limit as the product asks it, centre cancels / un-cancels, corrections of a payment); ``trip``: one transfer there-and-back of the same day is added at the end of a random day.
    Returns (inp, links-or-None); with ``trip`` the account is the pair of ``round_trip_world``-like inputs: use ``Net``."""
    cfg = T.Cfg(mode, "none")
    inp = T.base_world(rng, cfg)
    if rng.random() < 0.6:
        inp = replace(inp, pauses=(), past_pauses=())
    if mode != "packages":
        inp = replace(inp, recalc_versions=(T.mk_version(date.min, True, datetime.min),))
    ds = sorted(T._any_day(rng, D(2026, 10, 8), inp.today) for _ in range(rng.choice([1, 1, 2, 3])))
    if rng.random() < 0.5:
        ds[-1] = inp.today
    days = sorted(rng.choice(ds) for _ in range(rng.randint(4, 9)))
    hist = {}
    for k, e in enumerate(days):
        mn = 20 * k + 10
        m = at(e, mn)
        cur = asof(inp, e)
        L = bl.run_ledger(cur)
        opts = ["pay"]
        if L.debt > 0 and forgive:
            opts += ["forgive"] * 3 + ["pay"]
        if L.refundable > 0 and refunds:
            opts += ["refund"] * 4
        if mode != "packages" and len(inp.centre_cancels) < 3:
            opts += ["cancel"] * 2
        if inp.centre_cancels:
            opts += ["uncancel"] * 3
        live = [c for c in inp.credits if c.kind == bl.PAYMENT]
        if live:
            opts += ["correct", "void"]
        if hist:
            opts += ["restore"]
        a = rng.choice(opts)
        if a == "pay":
            inp = replace(inp, credits=(*inp.credits, bl.Credit(f"p{k}", bl.PAYMENT, _back(rng, e, 0.2), m, rng.choice(AMOUNTS))))
        elif a == "forgive":
            inp = replace(inp, credits=(*inp.credits, bl.Credit(f"w{k}", bl.WRITEOFF, _back(rng, e, 0.15), m, L.debt if rng.random() < 0.7 else rng.randint(1, L.debt))))
        elif a == "refund":
            on = _back(rng, e, 0.1)
            lim = bl.refund_limit(cur, on).amount
            if lim > 0:
                inp = replace(inp, outflows=(*inp.outflows, bl.Outflow(f"r{k}", bl.REFUND, on, m, lim if rng.random() < 0.7 else rng.randint(1, lim))))
        elif a == "cancel":
            c = T.new_cancel(rng, replace(inp, today=e))
            if c:
                inp = replace(inp, centre_cancels=(*inp.centre_cancels, T.mk_cancel(c.day, f"l{c.day}", m)))
        elif a == "uncancel":
            j = rng.randrange(len(inp.centre_cancels))
            inp = replace(inp, centre_cancels=inp.centre_cancels[:j] + inp.centre_cancels[j + 1:])
        elif a in ("correct", "void"):
            c = rng.choice(live)
            amt = rng.choice(AMOUNTS)
            new = replace(inp, credits=tuple(replace(x, amount=amt) if x is c else x for x in inp.credits if a == "correct" or x is not c))
            if bl.F_OUTFLOW_EXCEEDS not in bl.run_ledger(asof(new, e)).flags:
                inp = new
                if a == "void":
                    hist[c.id] = c
        elif a == "restore":
            cid = rng.choice(list(hist))
            inp = replace(inp, credits=(*inp.credits, hist.pop(cid)))
    return inp


def trip_world(rng):
    """A student of group A (the personal period, 356 000) since a day of the last two weeks, TODAY = DAY (19.12); payments and forgivings of the days since the start (also of DAY, around the trip of 10:00 - 11:00 and after it), refunds of the
    days BEFORE the trip (with the limit the product gives).  Returns the ``Net`` WITH the there-and-back transfer of DAY and the same ``Net`` without it."""
    first = DAY - timedelta(days=rng.randint(0, 12))
    stays = lambda trip: [bl.Stay(first, DAY, at(first, 0), at(DAY, 600)), bl.Stay(DAY, None, at(DAY, 660), chain=(first, at(first, 0)))] if trip else [bl.Stay(first, None, at(first, 0))]
    base = T.make(today=DAY, stays=stays(False), price_at=T.flat(356_000), start=D(2026, 9, 1))
    credits, outflows = [], []
    for k in range(rng.randint(1, 6)):
        e = DAY if rng.random() < 0.55 else first + timedelta(days=rng.randint(0, (DAY - first).days))
        m = at(e, rng.choice([5, 300, 590, 610, 630, 650, 670, 700, 780, 900, 1300]))
        cur = replace(base, credits=tuple(credits), outflows=tuple(outflows))
        r = rng.random()
        if r < 0.5 or not credits:
            credits.append(bl.Credit(f"p{k}", bl.PAYMENT, e, m, rng.choice(AMOUNTS)))
        elif r < 0.8:
            d = bl.run_ledger(replace(cur, today=e, stays=stays(False))).debt
            if d > 0:
                credits.append(bl.Credit(f"w{k}", bl.WRITEOFF, e, m, d if rng.random() < 0.6 else rng.randint(1, d)))
        elif e < DAY:
            lim = bl.refund_limit(replace(cur, today=e, stays=stays(False)), e).amount
            if lim > 0:
                outflows.append(bl.Outflow(f"r{k}", bl.REFUND, e, m, lim if rng.random() < 0.6 else rng.randint(1, lim)))
    inputs = lambda trip: {"A": replace(base, stays=tuple(stays(trip)), credits=tuple(credits), outflows=tuple(outflows)),
                           "B": T.make(today=DAY, stays=[], price_at=T.flat(356_000), start=D(2026, 9, 1))}
    links = [Link("1", "A", "B", DAY, at(DAY, 600)), Link("2", "B", "A", DAY, at(DAY, 660))]
    return Net(inputs(True), links), Net(inputs(False), [])
