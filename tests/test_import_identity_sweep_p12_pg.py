"""The sweep of the answers of the import, PART 12 of 12 (SPEC 51.5): the scenarios of the number 11 (mod 12) of ``tests/import_identity_sweep.py``; one file = one worker under ``--dist loadfile``.  The time of a part on a free machine: at most 8 minutes."""
import pytest

from tests.import_identity_sweep import RULES, check_big_enough, check_rule
from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)

PART = 12
pytestmark = [needs_pg, pytest.mark.time_limit(1500)]


def test_sweep_part_is_big_enough(pg_session, clock):
    check_big_enough(PART, pg_session, clock)


@pytest.mark.parametrize("rule", RULES)
def test_no_path_of_answers_breaks_the_rule(rule, pg_session, clock):
    check_rule(PART, rule, pg_session, clock)
