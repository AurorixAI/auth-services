"""PAY-TAILS Б7.8 / Б11.8 / Б11.9: the properties of the ledger on random worlds - the mode «personal» without a cancelled lesson.
One of five files that were ONE file (``test_pay_tails_property.py``, 22 minutes): a file = ONE run of the world generator (``tools.run_counts``, 1500 worlds), so that the CI shards stay even and no file
weighs more than ~500 s.  The bodies of the checks are the same as they were; only the layout by file (and the mode as a constant instead of a loop over modes) changed."""
from tests import pay_tails_b7_tools as tools

# The worlds are those that the product ALLOWS (``tests/pay_tails_b7_tools.py``: facts with file:line in its header; every credit entered on a day <= today, a forgiveness not larger than the debt of
# its entry day, a pause entered between the credits or the same day after a credit, a pause that runs past today or covers a whole month, a pause edited, a leaving, a payment dated back before a
# forgiveness).  Without a lesson cancelled by the centre (the deduction is the next step) in the common month, the personal period and the packages: P1 (a payment added now), P2 (a forgiveness added
# now), P3 / P3e (a pause entered or edited now), P4 (the oracle that rebuilds the world known at the moment of the forgiveness), P5 (the probe of the window = the record).  The same tool prints the
# table «credit x period» of a world and shrinks a counterexample:  B7_MODE=personal B7_CANCELS=none python tests/pay_tails_b7_tools.py smallest "P3 debt" 1 20000

MODE = "personal"
WORLDS = tools.SUITE_WORLDS         # per mode in the suite; the full measure is 5 seeds x 20 000 (the tool)

_COUNTS = {}


def _counts(mode):
    if mode not in _COUNTS:
        _COUNTS[mode] = tools.run_counts(1, WORLDS, tools.Cfg(mode, "none"))[0]
    return _COUNTS[mode]


def _zero(keys, modes=(MODE,)):
    for mode in modes:
        counts = _counts(mode)
        assert {k: counts[k] for k in keys} == {k: 0 for k in keys}, (mode, counts)


def test_b7_p1_a_payment_added_now_never_raises_the_debt_nor_the_used_forgiveness_and_the_advance_grows_by_no_more_than_the_payment():
    _zero(("P1 debt", "P1 used", "P1 advance", "P1 advance<=money", "P1 identity", "flags"))


def test_b7_p2_a_forgiveness_added_now_never_raises_the_debt_and_the_advance_only_by_a_backdated_one_and_by_no_more_than_its_sum():
    _zero(("P2 debt", "P2 advance<=money", "P2 advance today", "P2 advance back"))


def test_b7_p3_a_pause_entered_or_edited_now_never_raises_the_debt_nor_the_used_forgiveness_and_the_advance_stays_money():
    # The common month and the personal period: all of P3 / P3e.  «The advance grows by no more than the money the cut freed» is counted period by period BY THE KEY OF THE MODEL (the slot of a period: the cell
    # of a common month, the piece of the stay and the number in the chain of a personal period; Б7.8 п. 1): a pause on the whole first personal period moves the chain one month back and the money
    # that lay on the third period, which has not begun now, is freed (an advance in money, the right one).  The packages (Б7.8 п. 2) are a world like the others: their place is their number.
    keys = ("P3 used", "P3 debt", "P3 advance", "P3 advance<=money", "P3e used", "P3e debt", "P3e advance", "P3e advance<=money", "P3c advance", "P3ec advance")
    _zero(keys)


def test_b7_p4_p5_no_forgiveness_lies_on_a_period_that_had_not_begun_and_the_probe_of_the_window_is_the_record():
    _zero(("P4 early", "P4 today", "P5 probe"))
    assert all(_counts(mode)["P4 nomatch"] == 0 for mode in (MODE,))             # the periods of the older worlds are found by their place in every world (a package: its number)


NEW_KEYS = ("P1c debt", "P1c advance", "P1c used", "P3u advance>=", "P3u advance<=freed", "P3u advance<=money", "P3u debt", "P3u used", "P3u transfer", "P6 same", "P6 amount", "P6b restore", "P7 undo")


def test_b11_8_the_leaving_the_cancel_of_it_the_correction_of_a_payment_and_the_payment_dated_today_keep_the_properties_at_zero():
    # P1c: a payment dated today lowers the debt by min(x, debt), the advance grows by max(0, x - debt), the used forgiveness stays - after a leaving too.  P3u: a leaving entered now never lowers the advance, grows it by no more
    # than the money that lay on the cut / vanished places, never raises the debt or the used forgiveness (a transfer: advance after + carried >= advance before).  P6 / P6b: a correction without a change, a correction of the sum
    # and a cancel + a restoration are the payment of the first record.  P7: a leaving cancelled the same day is the account before it.  The common month, the personal period and the packages, with and without a cancelled lesson.
    for mode in (MODE,):
        counts = _counts(mode)
        assert {k: counts[k] for k in NEW_KEYS} == {k: 0 for k in NEW_KEYS}, (mode, counts)
