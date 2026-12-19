"""ALGO-72 А10 (п.57): the probe «Оплатить» of an additional lesson in a month WITHOUT a saved sheet has nothing to compare (``moneyEffects.payroll == []``, no text, for everybody); the ESTIMATE (125 000) is in the list of the decisions
- the owner sees it, the administrator without the right to money does not (LESSONS 45, 151): the screen puts it from the row of the list (``decisionPayLines`` / ``decisionNoSheetText``).  World of #154: 5 paid x 25 000."""
import pytest

from tests.no_sum import without_ids
from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, client
from tests.test_money1_extra_decision_pg import build_org, extra_world, one_off, sheet  # noqa: F401
from tests.test_money1_extra_decision_pg import _call

pytestmark = [needs_pg, pytest.mark.time_limit(120)]


def test_the_probe_without_a_sheet_is_empty_for_both_and_the_estimate_is_the_owners_in_the_list(pg_session, clock):
    w = build_org(pg_session)
    g, st, ms, made = extra_world(w, clock, "wait", "A")                                     # October, no sheet is saved
    for who in ("owner", "admin"):
        seen = _call(w, who, made, "pay", dry_run=True, expect=200).json()
        assert seen["dryRun"] is True and seen["moneyEffects"]["payroll"] == [] and seen["moneyEffects"]["text"] == "", (who, seen["moneyEffects"])
        assert "125" not in without_ids(seen).replace(" ", "")                                       # the sum is in the answer of neither
    assert one_off(w, made).money == "wait"                                                  # the probe wrote nothing
    (owner_item,) = client(w, "owner").get(f"{API}/org/one-off-decisions").json()["items"]
    (admin_item,) = client(w, "admin").get(f"{API}/org/one-off-decisions").json()["items"]
    assert owner_item["moneyEstimate"]["amount"] == 125_000                                   # the owner: the estimate, 5 x 25 000
    assert admin_item["moneyEstimate"] is None and "125" not in without_ids(admin_item).replace(" ", "")          # the administrator without the right: nothing
