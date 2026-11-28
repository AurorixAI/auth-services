"""PAY-TAILS Б7.8 / Б11.8 / Б11.9: the properties of the ledger on random worlds - the mode «personal» WITH a lesson cancelled by the centre.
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
        _COUNTS[mode] = tools.run_counts(1, WORLDS, tools.Cfg(mode, "with"))[0]
    return _COUNTS[mode]



ALL_KEYS = ("P1 debt", "P1 used", "P1 advance", "P1 advance<=money", "P1 identity", "P2 debt", "P2 advance<=money", "P2 advance today", "P2 advance back", "P3 used", "P3 debt", "P3 advance",
            "P3 advance<=money", "P3k used", "P3k debt", "P3k advance", "P3k advance<=money", "P3e used", "P3e debt", "P3e advance", "P3e advance<=money", "P4 early", "P4 today", "P5 probe", "flags")

NEW_KEYS = ("P1c debt", "P1c advance", "P1c used", "P3u advance>=", "P3u advance<=freed", "P3u advance<=money", "P3u debt", "P3u used", "P3u transfer", "P6 same", "P6 amount", "P6b restore", "P7 undo")


def test_b7_r4_the_personal_period_with_cancelled_lessons_has_no_counterexample_of_any_property_b11_9():
    # The deductions DO exist in a personal period (PAY-F: the setting is for the calendar modes; only the packages have none).  Б11.9 п. 2: the growth of the debt and of the used forgiveness after a pause (a pause shifts the
    # borders of the personal periods, a deduction goes to another place) is bounded by the sum over PLACES of max(0, N after - N before); the exception of step 7.3 for «P3 » / «P3e » is gone - every key is zero.
    counts = _counts(MODE)
    assert {k: counts[k] for k in ALL_KEYS} == {k: 0 for k in ALL_KEYS}, counts


def test_b11_8_personal_with_cancels_the_leaving_the_cancel_of_it_the_correction_of_a_payment_and_the_payment_dated_today_keep_the_properties_at_zero():
    # the second half of the test of the same name of the plain files: the same P1c / P3u / P6 / P7 on the worlds WITH a cancelled lesson
    counts = _counts(MODE)
    assert {k: counts[k] for k in NEW_KEYS} == {k: 0 for k in NEW_KEYS}, (MODE, "with cancels", counts)
