"""Helpers of the tests of the money handed out (MONEY-ISSUED Д-4 п.7): the days the confirmed debts of a participation stand from - what the term of the debt reads (``recalc_issued.standing_days``)."""
from src.auth import recalc_issued as ri


def standing_days_of(w, m):
    """``[(the day a confirmation counts from, the sum of it that STANDS)]`` of the membership ``m`` in the world as it is now (empty when it holds no live record)."""
    w.db.expire_all()
    (world_of,) = ri.worlds_of(w.db, w.org.id, [m.id], transfers=True).values()
    lines = ri.confirmed_lines(w.db, w.org.id).get(str(m.id), [])
    return sorted(ri.standing_days(w.db, lines, world_of.inp, world_of.ledger)) if lines else []
