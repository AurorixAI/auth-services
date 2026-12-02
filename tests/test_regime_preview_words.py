"""The header of the preview «Смена коснётся N …» governs the genitive (1 ученика, 2–4 учеников)."""
import pytest

from src.auth import regime_preview as rp

pytestmark = pytest.mark.time_limit(30)

CASES = [(1, "1 ученика"), (2, "2 учеников"), (3, "3 учеников"), (4, "4 учеников"), (5, "5 учеников"), (11, "11 учеников"), (21, "21 ученика"), (22, "22 учеников"), (25, "25 учеников"), (101, "101 ученика")]


@pytest.mark.parametrize("n,words", CASES)
def test_students_after_touch_is_genitive(n, words):
    assert f"{n} {rp._students_after_touch(n)}" == words
