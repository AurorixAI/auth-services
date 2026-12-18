"""MONEY-ISSUED Д-1 (pure ledger): the account of waiting (``Ledger.free`` / ``owed`` / ``held_from``), the judge of the day of a refund, the limit of a refund, the standing sum of a record, the term of a part.

The world of the theory (``MONEY_ISSUED_THEORY.md`` §5.2; thousands of sum, LESSONS 137: two days a week): the common month from the 1st, 800 000 a month, Mon + Wed; November 2026 has 9 lessons (Mon 2 9 16 23 30,
Wed 4 11 18 25); the student comes Thu 12.11: 16 18 23 25 30 = 5 of 9 = 444 000; three lessons (23 25 30) = 267 000; two = 178 000; one = 89 000.  «free» = coverage - charged in the account of waiting (a period that
a pause alone keeps from beginning is counted as begun); a plus is «можно вернуть», a minus is «ожидаемый долг».
"""
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest

from src.auth import billing_ledger as bl
from src.auth import pay_due, recalc_issued as ri
from tests import pay_tails_b7_tools as tools
from tests.pay2_ledger_helpers import D, at, credit, edit_pause, flat, make, pause, weekly

PAY, WO, REFUND = bl.PAYMENT, bl.WRITEOFF, bl.REFUND
MON_WED = weekly((0, 2))
COMMON = tools.FIXED1
PERSONAL = bl.Regime()
ON = (bl.RecalcVersion(date.min, True),)


def world(today, *, credits=(), pauses=(), outflows=(), stays=None, price=None, lessons=MON_WED, cancels=(), regime=COMMON, start=D(2026, 9, 1)):
    inp = make(today=today, stays=stays or [bl.Stay(D(2026, 11, 12))], price_at=price or flat(800_000), regimes=[regime], start=start, lesson_days=lessons, credits=credits, outflows=outflows)
    return replace(inp, pauses=tuple(pauses), centre_cancels=tuple(bl.CentreCancel(d, f"l{d.day}") for d in cancels), recalc_versions=ON if cancels else ())


def free(inp):
    return bl.run_ledger(inp).free


def pay(on, amount, cid="p"):
    return credit(cid, on, amount)


def refund(on, amount, minutes=20, oid="r"):
    return bl.Outflow(oid, REFUND, on, at(on, minutes), amount)


P12_20 = pause(D(2026, 11, 12), D(2026, 11, 20), D(2026, 11, 12))
T13 = D(2026, 11, 13)


# ---------------------------------------------------------------------------------------------------- table 5.2 of the theory: «free» before -> after, row by row
def _rows():
    rows = []
    # 1  pause 12-30, refund 444, then the pause 12-12: 0 -> -444 (the period begins on the 13th: a debt now)
    rows.append(("1", world(T13, credits=[pay(D(2026, 11, 12), 444_000)], pauses=[pause(D(2026, 11, 12), D(2026, 11, 30), D(2026, 11, 12))], outflows=[refund(T13, 444_000)]),
                 world(T13, credits=[pay(D(2026, 11, 12), 444_000)], pauses=[pause(D(2026, 11, 12), D(2026, 11, 12), D(2026, 11, 12))], outflows=[refund(T13, 444_000)]), 0, -444_000))
    # 2  pause 12-20, refund 177, then the pause 12-15: 0 -> -177 (the lessons 16 18 come back: 444 instead of 267)
    rows.append(("2", world(T13, credits=[pay(D(2026, 11, 12), 444_000)], pauses=[P12_20], outflows=[refund(T13, 177_000)]),
                 world(T13, credits=[pay(D(2026, 11, 12), 444_000)], pauses=[pause(D(2026, 11, 12), D(2026, 11, 15), D(2026, 11, 12))], outflows=[refund(T13, 177_000)]), 0, -177_000))
    p300, p144 = pay(D(2026, 11, 12), 300_000, "a"), pay(D(2026, 11, 12), 144_000, "b")
    r177 = [refund(T13, 177_000)]
    # 3  payments 300 + 144, pause 12-20, refund 177, the payment 144 cancelled: 0 -> -144
    rows.append(("3", world(T13, credits=[p300, p144], pauses=[P12_20], outflows=r177), world(T13, credits=[p300], pauses=[P12_20], outflows=r177), 0, -144_000))
    p800 = pay(T13, 800_000, "c")
    # 4  ... the family paid 800 -> the payment 144 cancelled: 800 -> 656 (an advance, no debt)
    rows.append(("4", world(T13, credits=[p300, p144, p800], pauses=[P12_20], outflows=r177), world(T13, credits=[p300, p800], pauses=[P12_20], outflows=r177), 800_000, 656_000))
    # 5  ... then the 800 cancelled: 656 -> -144
    rows.append(("5", world(T13, credits=[p300, p800], pauses=[P12_20], outflows=r177), world(T13, credits=[p300], pauses=[P12_20], outflows=r177), 656_000, -144_000))
    # 6  a record 144, the family paid 144, the payment cancelled: 0 -> -144 (the same numbers as the row 3: the state «paid 144 again» is the state before)
    rows.append(("6", world(T13, credits=[p300, p144], pauses=[P12_20], outflows=r177), world(T13, credits=[p300], pauses=[P12_20], outflows=r177), 0, -144_000))
    # 7  the family paid 89 more after the refund, an action on 89: 89 -> 0
    p89 = pay(T13, 89_000, "d")
    rows.append(("7", world(T13, credits=[pay(D(2026, 11, 12), 444_000), p89], pauses=[P12_20], outflows=r177), world(T13, credits=[pay(D(2026, 11, 12), 444_000)], pauses=[P12_20], outflows=r177), 89_000, 0))
    # 8  pause 12-20, refund 177, a leaving and its cancel 13.11 (the same participation), pause 12-15: 0 -> -177
    rows.append(("8", rows[1][1], rows[1][2], 0, -177_000))
    # 9  a pause AHEAD 20-30, refund 266, the pause taken off: 0 -> -266 (now)
    ahead = world(T13, credits=[pay(D(2026, 11, 12), 444_000)], pauses=[pause(D(2026, 11, 20), D(2026, 11, 30), D(2026, 11, 12))], outflows=[refund(T13, 266_000)])
    rows.append(("9", ahead, replace(ahead, pauses=()), 0, -266_000))
    # 10 the same, the pause 20-25: 0 -> -89
    rows.append(("10", ahead, replace(ahead, pauses=(pause(D(2026, 11, 20), D(2026, 11, 25), D(2026, 11, 12)),)), 0, -89_000))
    # 11 pauses 12-15 and 16-30, refund 444, the second taken off: 0 -> -444
    two = world(T13, credits=[pay(D(2026, 11, 12), 444_000)], pauses=[pause(D(2026, 11, 12), D(2026, 11, 15), D(2026, 11, 12)), pause(D(2026, 11, 16), D(2026, 11, 30), D(2026, 11, 12))], outflows=[refund(T13, 444_000)])
    rows.append(("11", two, replace(two, pauses=two.pauses[:1]), 0, -444_000))
    # 12 pause 12-20, refund 177, the price 900 from the start of the month: 0 -> -33
    base = world(T13, credits=[pay(D(2026, 11, 12), 444_000)], pauses=[P12_20], outflows=r177)
    rows.append(("12", base, replace(base, price_at=flat(900_000)), 0, -33_000))
    # 13 a price 600 planned from 21.11, pause 12-20, refund 244, the plan cancelled: 0 -> -67
    planned = world(T13, credits=[pay(D(2026, 11, 12), 444_000)], pauses=[P12_20], outflows=[refund(T13, 244_000)], price=flat(800_000, changes={D(2026, 11, 21): 600_000}))
    rows.append(("13", planned, replace(planned, price_at=flat(800_000)), 0, -67_000))
    # 14 the lesson 23.11 cancelled by the centre (a deduction 89), refund 89, then the deduction goes (a make-up lesson): 0 -> -89
    t20 = D(2026, 11, 20)
    ded = world(t20, credits=[pay(D(2026, 11, 12), 444_000)], outflows=[refund(t20, 89_000)], cancels=[D(2026, 11, 23)])
    rows.append(("14", ded, replace(ded, centre_cancels=()), 0, -89_000))
    # 15 paid 444 + 800, refund 800, Wed changed to Fri (6 lessons of 9 instead of 5): 0 -> -89
    wed = world(t20, credits=[pay(D(2026, 11, 12), 444_000), pay(D(2026, 11, 24), 800_000, "n")], outflows=[refund(t20 + timedelta(days=5), 800_000)])
    wed = replace(wed, today=D(2026, 11, 25))
    rows.append(("15", wed, replace(wed, lesson_days=weekly((0, 4))), 0, -89_000))
    # 16 the full month 800 (from the 1st), the Wed 25.11 cancelled (89), refund 89, then the Wednesdays are ended and the cancel row goes with the deduction: 0 -> -89
    full = world(D(2026, 11, 26), stays=[bl.Stay(D(2026, 11, 1))], credits=[pay(D(2026, 11, 1), 800_000)], outflows=[refund(D(2026, 11, 26), 89_000)], cancels=[D(2026, 11, 25)])
    rows.append(("16", full, replace(full, centre_cancels=(), lesson_days=weekly((0,))), 0, -89_000))
    # 17 a personal period 800 + 800, a pause from the first day, refund 800, the payment 800 cancelled: 0 -> -800 (the first period is held: 800 charged in the account of waiting)
    per = world(T13, credits=[pay(D(2026, 11, 12), 800_000, "x"), pay(D(2026, 11, 12), 800_000, "y")], pauses=[P12_20], outflows=[refund(T13, 800_000)], regime=PERSONAL)
    rows.append(("17", per, replace(per, credits=per.credits[:1]), 0, -800_000))
    # 18 the pause moved to days with no lessons / lengthened: 0 -> 0 / more
    rows.append(("18a", base, replace(base, pauses=(pause(D(2026, 11, 12), D(2026, 11, 22), D(2026, 11, 12)),)), 0, 0))
    rows.append(("18b", base, replace(base, pauses=(pause(D(2026, 11, 12), D(2026, 11, 24), D(2026, 11, 12)),)), 0, 89_000))
    # 19 pause 12-30, refund 444, a leaving 17.11, a return in December: 0 -> 0
    gone = world(D(2026, 11, 18), stays=[bl.Stay(D(2026, 11, 12), D(2026, 11, 17))], credits=[pay(D(2026, 11, 12), 444_000)], pauses=[pause(D(2026, 11, 12), D(2026, 11, 30), D(2026, 11, 12))], outflows=[refund(D(2026, 11, 14), 444_000)])
    rows.append(("19", gone, replace(gone, stays=(bl.Stay(D(2026, 11, 12), D(2026, 11, 17)), bl.Stay(D(2026, 12, 5)))), 0, 0))
    return rows


ROWS = _rows()


@pytest.mark.parametrize("name,before,after,was,now", ROWS, ids=[r[0] for r in ROWS])
def test_table_5_2_free_before_and_after(name, before, after, was, now):
    assert (free(before), free(after)) == (was, now)


def test_the_ordinary_account_does_not_move_the_account_of_waiting_changes_only_refundable():
    """``charged`` / ``debt`` / ``advance`` of the account on a day of a pause are the old numbers (a held period is NOT charged); ``refundable = max(0, free)``, ``owed = max(0, -free)``."""
    led = bl.run_ledger(world(T13, credits=[pay(D(2026, 11, 12), 444_000)], pauses=[P12_20]))
    assert (led.charged, led.debt, led.advance) == (0, 0, 444_000)
    assert (led.free, led.refundable, led.owed, led.held_from) == (177_000, 177_000, 0, D(2026, 11, 12))
    led = bl.run_ledger(world(T13, pauses=[P12_20]))          # no money at all: a held period is counted all the same
    assert (led.charged, led.debt, led.advance, led.free, led.refundable, led.owed) == (0, 0, 0, -267_000, 0, 267_000)
    ordinary = bl.run_ledger(world(D(2026, 11, 21), credits=[pay(D(2026, 11, 12), 444_000)], pauses=[P12_20]))
    assert (ordinary.held_from, ordinary.free, ordinary.charged, ordinary.advance) == (None, 177_000, 267_000, 177_000)


# ---------------------------------------------------------------------------------------------------- С2: the evening of the last day of a pause and the morning after it
def _continuity_worlds():
    paid = [pay(D(2026, 11, 12), 444_000)]
    yield "plain", dict(credits=paid, pauses=[P12_20])
    yield "cancel ahead", dict(credits=paid, pauses=[P12_20], cancels=[D(2026, 11, 23)])
    yield "price", dict(credits=paid, pauses=[P12_20], price=flat(900_000))
    yield "two pauses", dict(credits=paid, pauses=[pause(D(2026, 11, 12), D(2026, 11, 14), D(2026, 11, 12)), pause(D(2026, 11, 17), D(2026, 11, 20), D(2026, 11, 12))])
    yield "personal with money", dict(credits=[pay(D(2026, 11, 12), 800_000)], pauses=[P12_20], regime=PERSONAL)
    yield "personal without money", dict(credits=[], pauses=[P12_20], regime=PERSONAL)
    yield "forgiveness", dict(credits=[*paid, credit("w", D(2026, 11, 22), 100_000, WO)], pauses=[P12_20])
    yield "debt left over", dict(credits=[pay(D(2026, 11, 12), 100_000)], pauses=[P12_20])
    # REL-2 п.4: the ORDER «a forgiveness, THEN a payment» on one day (08:30, 08:40), with the lesson of 23.11 cancelled by the centre (known 13.11): the worlds of the replay need the account of waiting too
    yield "forgiveness then payment", dict(credits=[credit("w", T13, 100_000, WO, 30), credit("p", T13, 100_000, PAY, 40)], pauses=[P12_20], cancels=[D(2026, 11, 23)])
    yield "bigger forgiveness then smaller payment", dict(credits=[credit("w", T13, 200_000, WO, 30), credit("p", T13, 155_000, PAY, 40)], pauses=[P12_20], cancels=[D(2026, 11, 23)])


@pytest.mark.parametrize("name,kw", list(_continuity_worlds()), ids=[n for n, _ in _continuity_worlds()])
def test_c2_free_is_the_same_on_the_evening_of_the_last_pause_day_and_the_morning_after(name, kw):
    last, after = D(2026, 11, 20), D(2026, 11, 21)
    assert free(world(last, **kw)) == free(world(after, **kw)), name


# ---------------------------------------------------------------------------------------------------- REL-2 п.4: the replay of the worlds (``_worlds``) is generated in the account of waiting too
def _replay_world(forgiven, paid):
    """800 000 a month, Mon + Wed, the common month, the student comes Thu 12.11, a pause 12.11 - 12.11.  13.11: the lesson of 23.11 is cancelled by the centre (a deduction 89 000), a forgiveness (08:30), THEN a payment
    (08:40).  14.11 the pause is lengthened to 12 - 20.11."""
    credits = [credit("w", T13, forgiven, WO, 30), credit("p", T13, paid, PAY, 40)]
    first = pause(D(2026, 11, 12), D(2026, 11, 12), D(2026, 11, 12))
    inp = world(D(2026, 11, 14), credits=credits, pauses=[edit_pause(first, D(2026, 11, 12), D(2026, 11, 20), D(2026, 11, 14))], cancels=[D(2026, 11, 23)])
    return replace(inp, centre_cancels=(bl.CentreCancel(D(2026, 11, 23), "l23", at(T13)),))


def test_replay_of_the_worlds_keeps_the_account_of_waiting_forgiveness_100_then_payment_100():
    """By hand (the leader's count, 19.12): free = 100 + 89 + 78 - 267 = 0 (the three lessons 23 25 30 = 267 asked by the held period; the rest is the money that covers them).  Without the account of waiting in the replay of the
    worlds (the tape of an older world generated as an ordinary account) the same world says 22 000: the forgiveness is tied to a period that is not held there."""
    assert free(_replay_world(100_000, 100_000)) == 0


def test_replay_of_the_worlds_keeps_the_account_of_waiting_forgiveness_200_then_payment_155():
    """The second world: a forgiveness 200 000, a payment 155 000 (the same day, the forgiveness first): free 0; without the account of waiting in the replay 89 000."""
    assert free(_replay_world(200_000, 155_000)) == 0


# ---------------------------------------------------------------------------------------------------- the judge (П7)
def test_judge_transfers_both_ways_count_by_day_and_moment():
    """Refund 177 on 13.11 at 10:00; A -> B at 12:00 (100), B -> A at 15:00 (100); the pause was shortened to 12-15 AFTER.  The judge of 10:00 sees none of the two transfers: 444 - 444 (the held period) = 0, the whole refund
    177 is the excess.  (The old judge counted the transfer IN of 15:00 as money and said 77.)"""
    day = D(2026, 11, 13)
    out = bl.Outflow("t-out", bl.TRANSFER_OUT, day, at(day, 240), 100_000)
    back = bl.Credit("t-in", bl.TRANSFER_IN, day, at(day, 420), 100_000)
    inp = world(day, credits=[pay(D(2026, 11, 12), 444_000), back], pauses=[pause(D(2026, 11, 12), D(2026, 11, 15), D(2026, 11, 13), 30)], outflows=[bl.Outflow("r", REFUND, day, at(day, 120), 177_000), out])
    over = {x.outflow.id: x.over for x in bl.outflows_over_limit(inp)}
    assert over == {"r": 177_000, "t-out": 100_000}
    # the transfer out of 12:00 is judged with the refund of 10:00 behind it and the transfer in of 15:00 not there yet
    stood = bl.stood_input(inp, day, [inp.outflows[0]], at(day, 240))
    assert [c.id for c in stood.credits] == ["p"]


def test_judge_does_not_reopen_a_participation_that_ended_after_the_refund():
    """Left 20.11, refund on 13.11 (a pause 12-20 is current): the stay stays closed on 20.11 (nothing is charged after it): the judge of 13.11 says 0 held-over days - no false excess."""
    inp = world(D(2026, 11, 25), stays=[bl.Stay(D(2026, 11, 12), D(2026, 11, 20), at(D(2026, 11, 12)), at(D(2026, 11, 20)))], credits=[pay(D(2026, 11, 12), 444_000)], pauses=[P12_20],
                outflows=[refund(T13, 177_000)])
    assert bl.outflows_over_limit(inp) == ()
    assert bl.stood_input(inp, T13, [], at(T13)).stays[0].last == D(2026, 11, 20)


def test_judge_sees_the_stay_that_a_cancelled_leaving_opened_by_its_chain():
    """Joined 12.11 08:00 (chain of the first stay), refund 444 at 10:00 the same day, a mistaken leaving at 11:00 and its cancel at 11:30 (a NEW piece, ``chain`` = the first piece).  The judge of 10:00 takes the new
    piece by the chain, the account charges 444 (no pause): free 0, the whole refund 444 is the excess.  A piece with no chain that came later the same day is NOT taken: the old judge would say no excess."""
    day = D(2026, 11, 12)
    joined = at(day, 0)
    refunded = bl.Outflow("r", REFUND, day, at(day, 120), 444_000)
    piece = bl.Stay(day, None, at(day, 210), None, chain=(day, joined))
    inp = world(day, stays=[piece], credits=[pay(day, 444_000)], outflows=[refunded])
    assert [x.over for x in bl.outflows_over_limit(inp)] == [444_000]
    ordinary_return = replace(piece, chain=None)
    assert bl.outflows_over_limit(replace(inp, stays=(ordinary_return,))) == ()
    third = bl.Stay(day, None, at(day, 240), None, chain=(day, joined))          # two cancels in a row: the chain of the first piece is carried
    assert [x.over for x in bl.outflows_over_limit(replace(inp, stays=(third,)))] == [444_000]


# ---------------------------------------------------------------------------------------------------- 1.3: the limit of a refund
def test_refund_limit_is_the_least_of_today_the_judge_of_the_date_and_the_room_of_each_later_outflow():
    paid = [pay(D(2026, 11, 12), 444_000), pay(D(2026, 11, 13), 800_000, "n")]
    inp = world(D(2026, 11, 25), credits=paid)
    assert bl.refund_limit(inp, D(2026, 11, 14)).amount == 800_000          # today 800 000 (an advance), the judge of 14.11: 1 244 - 444 = 800
    # the product used to cut the stay on the date (178 charged, 266 returnable); the judge does NOT close the stay: dated 20.11 on the payment of 24.11 that is not there yet it says 0
    late_pay = world(D(2026, 11, 25), credits=[pay(D(2026, 11, 12), 444_000), pay(D(2026, 11, 24), 800_000, "n")])
    assert bl.refund_limit(late_pay, D(2026, 11, 20)).amount == 0
    # a LATER refund 700 on 20.11 (made when the account held 800) and a payment 500 on 22.11: a refund dated 14.11 must leave it its money: the judge of 20.11 without it is 800, less 700 = room 100
    later = refund(D(2026, 11, 20), 700_000, 600, "late")
    limited = bl.refund_limit(replace(world(D(2026, 11, 25), credits=[*paid, pay(D(2026, 11, 22), 500_000, "q")], outflows=[later])), D(2026, 11, 14))
    assert limited.amount == 100_000 and limited.blocked_by is not None and limited.blocked_by.id == "late"


# ---------------------------------------------------------------------------------------------------- 1.4: the standing sum of a record
def _line(entry, day, debt, outflow="r1", transfer=False):
    return ri.StandingItem(key=f"{entry}|{outflow}|", day=day, debt=debt, outflow_id=outflow, transfer=transfer, alive=True)


def test_standing_decem_example_the_record_of_28_11_is_seen_on_144_on_1_12_and_on_11_12():
    """A record 144 of 28.11 over the refund r1 (over 144); the pause 1-10.12 holds December (533 not yet a debt).  1.12: debt 144, owed 677, held_from 1.12: the record of 28.11 is BEFORE it - seen whole 144;
    11.12: no pause, debt 677, no waiting: 144."""
    items = [_line("e1", D(2026, 11, 28), 144_000)]
    assert [p for _i, p in ri.standing_parts(items, {"r1": 144_000}, owed=677_000, debt=144_000, held_from=D(2026, 12, 1))] == [144_000]
    assert [p for _i, p in ri.standing_parts(items, {"r1": 144_000}, owed=677_000, debt=677_000, held_from=None)] == [144_000]


def test_standing_not_yet_come_part_is_taken_once_from_the_newest_record_only():
    """Two records 100 + 100 (two refunds, over 100 each), debt today 100, owed 200 (100 not come yet), both days >= held_from: the not-yet-come 100 comes off the NEWEST record once: 100 + 0.  (Taken from each: 0 + 0.)"""
    items = [_line("e1", D(2026, 12, 1), 100_000, "r1"), _line("e2", D(2026, 12, 1), 100_000, "r2")]
    got = ri.standing_parts(items, {"r1": 100_000, "r2": 100_000}, owed=200_000, debt=100_000, held_from=D(2026, 12, 1))
    assert [p for _i, p in got] == [100_000, 0]
    seen = ri.standing_parts(items, {"r1": 100_000, "r2": 100_000}, owed=200_000, debt=100_000, held_from=None)       # no waiting: whole, but never more than the debt
    assert [p for _i, p in seen] == [100_000, 0]


def test_standing_is_the_least_of_the_sum_the_excess_and_owed_a_transfer_the_least_of_the_sum_and_owed():
    got = ri.standing_parts([_line("e1", D(2026, 11, 28), 144_000, "r1"), ri.StandingItem("e2|tr:x|", D(2026, 11, 28), 50_000, "tr:x", True, True)], {"r1": 100_000}, owed=120_000, debt=500_000, held_from=None)
    assert [p for _i, p in got] == [100_000, 50_000]
    dead = ri.standing_parts([ri.StandingItem("e2|tr:x|", D(2026, 11, 28), 50_000, "tr:x", True, False)], {}, owed=120_000, debt=500_000, held_from=None)
    assert [p for _i, p in dead] == [0]


# ---------------------------------------------------------------------------------------------------- 1.5: the term
def test_the_term_of_a_record_runs_from_the_first_lesson_after_the_pause_not_from_the_day_of_the_record():
    """Pause 12-20.11, the period of November begins 21.11 (the first lesson 23.11), a record of 13.11, a term of 5 days: «к оплате до 27.11» (23 24 25 26 27 counted from ``first`` = the first lesson after the pause),
    NOT 25.11 (counted from 21.11).  ``opens`` (12.11) only selects the periods a record may lie on."""
    led = bl.run_ledger(world(D(2026, 11, 21), pauses=[P12_20]))
    plain = pay_due.classify(led, D(2026, 11, 21), 5, 2, True)
    assert [(p.opens, p.first) for p in plain.parts] == [(D(2026, 11, 12), D(2026, 11, 23))]
    named = pay_due.classify(led, D(2026, 11, 21), 5, 2, True, confirmed=[(D(2026, 11, 13), 100_000)])
    renewed = [p for p in named.parts if p.confirmed_on is not None]
    assert [(p.term, p.due_until) for p in renewed] == [(D(2026, 11, 27), D(2026, 11, 27))]
    later = pay_due.classify(led, D(2026, 11, 21), 5, 2, True, confirmed=[(D(2026, 11, 25), 100_000)])
    assert [p.term for p in later.parts if p.confirmed_on is not None] == [D(2026, 11, 29)]          # a record of a day AFTER the first lesson moves the term to its own day
    early = pay_due.classify(led, D(2026, 11, 21), 5, 2, True, confirmed=[(D(2026, 11, 11), 100_000)])
    assert [p.confirmed_on for p in early.parts] == [None]          # the record of 11.11 is before ``opens`` (12.11): it does not lie on the period


# ---------------------------------------------------------------------------------------------------- С1 over the worlds (pure)
def _c1_worlds():
    pkg_reg = bl.Regime(mode=bl.LESSONS, package_size=10)
    held = [bl.CountedLesson(d, f"l{i}") for i, d in enumerate([D(2026, 11, 3), D(2026, 11, 5), D(2026, 11, 6)])]
    month = world(D(2026, 11, 18), credits=[pay(D(2026, 11, 12), 444_000)], pauses=[P12_20])
    personal = world(D(2026, 11, 18), credits=[pay(D(2026, 11, 12), 800_000, "x"), pay(D(2026, 11, 12), 800_000, "y")], pauses=[P12_20], regime=PERSONAL)
    package = replace(make(today=D(2026, 11, 10), stays=[bl.Stay(D(2026, 11, 1))], price_at=flat(500_000), regimes=[pkg_reg], start=D(2026, 10, 1), credits=[pay(D(2026, 11, 1), 500_000, "x"), pay(D(2026, 11, 1), 500_000, "y")],
                           counted=held))
    left = world(D(2026, 11, 18), stays=[bl.Stay(D(2026, 11, 12), D(2026, 11, 16))], credits=[pay(D(2026, 11, 12), 444_000)], pauses=[P12_20])          # the stay was left on 16.11: a date before the leaving
    return [("month", month, 2), ("personal", personal, 4), ("package", package, 4), ("left", left, 4)]


@pytest.mark.parametrize("kind,inp,expected", _c1_worlds(), ids=[w[0] for w in _c1_worlds()])
def test_c1_every_accepted_refund_has_no_excess_pure_and_the_counts_are_exact(kind, inp, expected):
    """Asked in turn: today, a day back, 5 days back, today again (the second refund of the day); 100 000 each, accepted when the limit allows it.  After EVERY accepted one the excess of all the refunds is 0.
    By hand: month 177 000 returnable -> 100 000 + 77 000 + 0 + 0 = 2 accepted; personal 1 600 000 - held 800 000 = 800 000 -> all four; package 1 000 000 - 150 000 (three lessons; 100 000 on 5.11) -> all four; left: the stay
    12-16 lies wholly in the pause: nothing is charged, 444 000 returnable -> all four."""
    today = inp.today
    taken = 0
    for k, back in enumerate((0, 1, 5, 0)):
        on = today - timedelta(days=back)
        limit = bl.refund_limit(inp, on).amount
        if limit <= 0:
            continue
        inp = replace(inp, outflows=(*inp.outflows, bl.Outflow(f"r{k}", REFUND, on, at(today, 120 + k), min(limit, 100_000))))
        taken += 1
        assert bl.outflows_over_limit(inp) == (), (kind, on)
    assert taken == expected, (kind, taken)


def test_c2_two_forms_of_a_pause_a_forgiveness_and_a_cancel_ahead_free_is_the_same_on_both_sides_of_the_last_pause_day():
    """The pause was entered 12.11 as 12-30 and EDITED 13.11 to 12-20 (two forms); a forgiveness 100 000 entered 14.11 (on the period that is going to begin); the lesson 23.11 is cancelled by the centre AHEAD (a deduction 89 000
    for a period that has not begun).  The evening of 20.11 (waiting) and the morning of 21.11 (the period has begun) say the same ``free``: by hand 444 000 paid; the period 23 25 30 = 267 000; the deduction of one lesson 800 000 / 9
    -> 89 000; the forgiveness lies on the period only by the world in which the period was going when it was entered (12-30 then: it was NOT) - so it burns; free = 444 000 + 89 000 - 267 000 = 266 000 on both days."""
    two_forms = bl.Pause(D(2026, 11, 12), D(2026, 11, 20), forms=((at(D(2026, 11, 12)), D(2026, 11, 12), D(2026, 11, 30)), (at(D(2026, 11, 13)), D(2026, 11, 12), D(2026, 11, 20))))
    kw = dict(credits=[pay(D(2026, 11, 12), 444_000), credit("w", D(2026, 11, 14), 100_000, WO, 5)], pauses=[two_forms], cancels=[D(2026, 11, 23)])
    evening, morning = bl.run_ledger(world(D(2026, 11, 20), **kw)), bl.run_ledger(world(D(2026, 11, 21), **kw))
    assert (evening.free, morning.free) == (266_000, 266_000), (evening.free, morning.free)


def test_judge_sees_a_cancel_of_the_centre_of_a_lesson_after_the_day_of_the_refund():
    """444 000 paid 12.11; 20.11 the centre cancels the lesson 23.11 (a deduction 89 000 on the running period); the refund 89 000 of 20.11 is legal today (free 89 000) and the judge of 20.11 sees the same cancel (it is
    known NOW whatever the day of the lesson): excess 0.  The old judge dropped the cancels after the day: excess 89 000 at once."""
    day = D(2026, 11, 20)
    inp = world(day, credits=[pay(D(2026, 11, 12), 444_000)], cancels=[D(2026, 11, 23)])
    assert free(inp) == 89_000 and bl.refund_limit(inp, day).amount == 89_000
    done = replace(inp, outflows=(refund(day, 89_000),))
    assert free(done) == 0 and bl.outflows_over_limit(done) == ()
