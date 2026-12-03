"""REGIME-PREVIEW правка 3, хвост 4 (03.12.2026): the lessons that «wait for a mark» are asked from the day the package of the student BEGAN (the window of the old history that acts for the piece of his stay, ``regime_preview._old_begin``),
not from the first version «пакет» of the history.  A student who left and came back has a piece of his own: the lessons of the earlier stay are not asked."""
from datetime import date, datetime

from src.auth import billing_ledger as bl
from src.auth import payment_status as ps
from src.auth import regime_preview as rp

from tests.pay2_ledger_helpers import flat

D = date
PACK10 = bl.Regime(mode=bl.LESSONS, package_size=10)
AT = datetime(2026, 12, 7, 5, 0)
NEW = (PACK10, bl.Regime(effective_from=D(2026, 12, 7), defer=True, at=AT, anchor=ps.FIXED_DAY, billing_day=1))


def begin_of(inp: bl.LedgerInput) -> date:
    sw = rp._switch_of(inp, NEW, D(2026, 12, 7), True)
    return rp._old_begin(sw, bl.regime_windows(inp.regimes), D(2026, 12, 6))


def world(stays):
    return bl.LedgerInput(today=D(2026, 12, 7), accounting_start=D(2026, 9, 1), stays=tuple(stays), regimes=(PACK10,), price_at=flat(650_000), counted_lessons=())


def test_a_student_who_returned_asks_only_the_lessons_of_his_present_stay():
    # the first stay 10.09 - 20.10, the return on 20.11: his package of today began on 20.11 (the lessons of the first stay are of a package that was left)
    assert begin_of(world([bl.Stay(D(2026, 9, 10), D(2026, 10, 20)), bl.Stay(D(2026, 11, 20))])) == D(2026, 11, 20)


def test_a_student_with_one_stay_asks_from_the_start_of_it_not_before_the_accounting_start():
    assert begin_of(world([bl.Stay(D(2026, 10, 12))])) == D(2026, 10, 12)
    assert begin_of(world([bl.Stay(D(2026, 8, 1))])) == D(2026, 9, 1)
