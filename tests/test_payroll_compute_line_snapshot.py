"""TEACHER-PAYROLL A / C1: the behaviour of ``compute_line`` is pinned BEFORE the shared helper is carved out of it.

The golden file is the output of the code before the refactor: for each of 200 seeded cases the amount and the
sha256 of the whole JSON line.  The same test after the refactor must stay green - the numbers do not move."""
import hashlib
import json
from pathlib import Path

import pytest

from src.auth import payroll_engine as pe
from tests.payroll_line_worlds import IDENT, random_cases

GOLDEN = Path(__file__).parent / "fixtures" / "payroll_compute_line_snapshot.json"


def _digest(case):
    line = pe.compute_line(IDENT, case["marks"], **{k: v for k, v in case.items() if k != "marks"})
    return [line["amount"], hashlib.sha256(json.dumps(line, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()]


def test_compute_line_snapshot():
    got = [_digest(case) for case in random_cases()]
    if not GOLDEN.exists():
        GOLDEN.write_text(json.dumps(got))
        pytest.fail("golden file written - rerun")
    assert got == json.loads(GOLDEN.read_text())
    assert len({amount for amount, _ in got}) > 20 and sum(1 for amount, _ in got if amount) > 60   # the world is not trivial
