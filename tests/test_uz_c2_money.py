"""UZ-С2 part A: the twins of the student money (and the month words that the payroll shares).  Every expected Uzbek text is written by hand from
``artifacts/uz-translate/server/edit/twins_s1a.md`` / ``twins_s1b.md`` (the rows are named); the Russian text is what the function returned before this commit.
The Russian functions are processed here as copies (no hook, no database), so the file runs in both suites."""
import datetime as dt
import pathlib

import pytest

from src.core.uz import phrases
from src.core.uz.registry import TWINS
from tests.test_uz_c1_core import uz  # noqa: F401  (fixture)

pytestmark = pytest.mark.time_limit(240)
NB = "\u00a0"
SRC = pathlib.Path(__file__).resolve().parent.parent / "src"
D = dt.date


def load(uz, rel, package="src.auth"):
    return uz.load(rel, (SRC / rel).read_text(encoding="utf-8"), [], package=package)


def both(uz, fn, *a, **k):
    with uz.request() as reg:
        ru = fn(*a, **k)
        return ru, reg.get(ru, "NO PAIR")


def test_the_months_and_the_day_words_that_both_parts_use(uz):
    cp = load(uz, "auth/centre_policy.py")
    assert both(uz, cp.month_words, D(2026, 12, 1)) == ("декабря 2026", "2026-yil dekabr oyi")
    assert both(uz, cp.month_words, D(2027, 1, 1)) == ("января 2027", "2027-yil yanvar oyi")           # twins_s2 row 174 («2027-yil yanvar oyidan» = this + «dan boshlab» of the dictionary)
    assert both(uz, cp.month_words, D(2026, 3, 1)) == ("марта 2026", "2026-yil mart oyi")
    closed = load(uz, "auth/closed_period.py")
    assert both(uz, closed.month_title, D(2026, 11, 1)) == ("ноябрь 2026", "2026-yil noyabr")           # twins_s2 row 173
    assert both(uz, closed.month_title, D(2025, 5, 1)) == ("май 2025", "2025-yil may")
    xs = load(uz, "auth/xlsx_style.py")
    assert both(uz, xs.month_title, "2026-10") == ("Октябрь 2026", "2026-yil oktabr")                    # twins_s2 row 172
    assert both(uz, xs.month_title, "2026-01") == ("Январь 2026", "2026-yil yanvar")
    pb = load(uz, "auth/payroll_price_base.py")
    assert both(uz, pb._day_words, D(2027, 1, 1)) == (f"1{NB}января", "1-yanvar")                       # twins_s2 row 175 (the «с» is the dictionary's)
    assert both(uz, pb._day_words, D(2026, 12, 1)) == (f"1{NB}декабря", "1-dekabr")


def test_the_four_twins_are_registered_with_a_fingerprint():
    for name in ("centre_policy.month_words", "closed_period.month_title", "xlsx_style.month_title", "payroll_price_base._day_words"):
        assert name in TWINS and phrases.fingerprint_of(name) == TWINS[name].fp
