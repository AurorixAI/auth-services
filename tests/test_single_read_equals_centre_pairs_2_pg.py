"""CI-1: the second half of the pairs of ``test_single_read_equals_centre_pg.py`` (one file of 585 s held them all and the anchors): the worlds of ``PAIRS_IN_THE_SECOND_FILE``; the body is ``run_pairs`` there.
The test, its parameters and its assertions are the same (the names are equal)."""
import pytest

from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_pay2_api_pg import fixed_today  # noqa: F401  (fixture)
from tests.test_single_read_equals_centre_pg import PAIRS_IN_THE_SECOND_FILE, WORLDS, key_id, run_pairs

pytestmark = [needs_pg, pytest.mark.time_limit(600)]


@pytest.mark.slow
@pytest.mark.parametrize("key", sorted(k for k in WORLDS if key_id(k) in PAIRS_IN_THE_SECOND_FILE), ids=key_id)
def test_pairs_every_single_read_equals_the_row_of_the_centre(world, fixed_today, monkeypatch, key):
    run_pairs(world, fixed_today, monkeypatch, key)
