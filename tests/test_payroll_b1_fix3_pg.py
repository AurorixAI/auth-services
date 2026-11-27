"""PAYROLL-MONTH B1 / pack 3 (small points after the check of Б10).  Hand: the world of fix2 (today Thu 26.11.2026 12:00 Tashkent, nothing chosen)."""
import pytest

from tests.ops_helpers import build_org, client, clock, grant_money_right, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.test_payroll_b1_fix2_pg import URL, put, seen, w, wl  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]


def test_a_value_the_setting_cannot_have_in_expected_basis_is_422_and_nothing_is_written(w):
    """Hand: ``expected.basis`` is «paid» | «held» | null; «junk» (or a number) is a body error 422, exactly as a wrong ``pending_from`` - not a 409 «changed»; the setting stays unchosen."""
    c = client(w, "owner")
    for junk in ("junk", "", 7):
        r = c.put(URL, json={"basis": "held", "expected": {"basis": junk, "pending_from": None, "change_immediate": True}})
        assert r.status_code == 422, (junk, r.text)
    assert c.get(URL).json()["chosen"] is False
    assert c.put(URL, json={"basis": "held", "expected": {"basis": None, "pending_from": None, "change_immediate": True}}).status_code == 200


def test_the_reading_has_no_text_fields_the_row_phrases_are_the_lines(wl):
    """Hand: ``text`` (of the answer and of ``pending``) doubled ``since_line`` / ``pending_line`` and nobody read it: the answer has neither; the lines stay."""
    w = wl
    c = client(w, "owner")
    d = c.get(URL).json()
    assert "text" not in d and d["since_line"] == "Не выбрано"
    d = put(w, c, "held", seen(c)).json()
    assert "text" not in d and d["since_line"] == "За все проведённые уроки · действует с самого начала"
    w.written()
    d = put(w, c, "paid", seen(c)).json()
    assert "text" not in d and "text" not in d["pending"] and d["pending"]["from_text"] == "декабря 2026"
    assert d["pending_line"] == "С декабря 2026: за оплаченные уроки" and "text" not in c.get(URL).json()["pending"]
