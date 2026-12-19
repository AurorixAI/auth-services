"""CI-1: the keys of the single-read worlds (М6) are dealt between the six files EXACTLY once - a key that stands in no file is a measurement that is not made; a key in two files is a minute lost (no PostgreSQL)."""
from tests.money_theory_single_read import BINS, KEYS, key_id, keys_of

import pytest

pytestmark = pytest.mark.time_limit(60)


def test_every_key_of_the_worlds_stands_in_exactly_one_of_the_six_files():
    ids = [key_id(k) for k in KEYS]
    dealt = [i for part in BINS for i in part]
    assert sorted(dealt) == sorted(ids) and len(set(dealt)) == len(dealt), (sorted(set(ids) ^ set(dealt)))
    assert sum(len(keys_of(n)) for n in range(6)) == len(KEYS) == 19
