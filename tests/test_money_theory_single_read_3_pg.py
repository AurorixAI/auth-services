"""CI-1: the single-read worlds of М6 (С1), part 3 of 6 - the keys of ``tests/money_theory_single_read.BINS[2]``; the instruments and the body are in ``tests/money_theory_single_read.py``.
The test, its parameters and its assertions are those of ``test_money_theory_facts_pg.py`` before the split (the names are equal)."""
import pytest

from tests.money_theory_single_read import VARIANTS, key_id, keys_of, run_single_read
from tests.pg_world import pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import needs_pg
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_pay2_api_pg import fixed_today  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]


@pytest.mark.slow
@pytest.mark.time_limit(1500)
@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("key", keys_of(2), ids=key_id)
def test_m6_fact_3b532d9_single_read_worlds_excess_right_after_every_accepted_refund(world, fixed_today, key, variant):
    """М6 (С1) over the worlds of ``single_read_world``: see ``run_single_read`` (the docstring of the test before the split is there)."""
    run_single_read(world, fixed_today, key, variant)
