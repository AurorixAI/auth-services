"""LEDGER-FREEZE А4 (lesson 234): the gate of the release for the CLOSED memberships - ``pay_tails_report.closed_gate`` and the command ``scripts/pay_tails_before_after.py diff --allow``.  Pure: two dumps in, lines and an exit code out."""
import json

from scripts import pay_tails_before_after as cmd
from src.auth import pay_tails_report as report

ROW = {"org": "o1", "charged": 800_000, "debt": 0, "advance": 0, "refundable": 0, "written_off": 0, "covered_through": None, "lessons_left": None, "transferred_out": 0, "transferred_in": 0}


def dump(**rows):
    """``{membership: (closed, {field: value})}`` -> a dump file of the report."""
    return {"as_of": "2026-12-08", "memberships": {k: {**ROW, "closed": closed, **fields} for k, (closed, fields) in rows.items()}, "refunds_over_limit": [], "crossing_archive": [], "om_pause_forgiven": []}


def test_nothing_closed_changed_prints_ok_with_the_head_and_the_totals():
    before = dump(a=(True, {}), b=(True, {"charged": 400_000}), open=(False, {}))
    after = dump(a=(True, {}), b=(True, {"charged": 400_000}), open=(False, {"charged": 123}))                          # an OPEN membership may move: it is not the gate's
    ok, lines = report.closed_gate(before, after, head="abc1234")
    assert ok and lines[-1] == "CLOSED-UNCHANGED OK abc1234"
    assert lines[0] == "CLOSED totals closed=2 changed=0 charged 1200000 -> 1200000 debt 0 -> 0 advance 0 -> 0 transferred_out 0 -> 0 transferred_in 0 -> 0"


def test_a_closed_membership_that_moved_fails_the_gate_and_is_listed_with_was_and_now():
    ok, lines = report.closed_gate(dump(a=(True, {}), b=(True, {})), dump(a=(True, {"charged": 761_000, "debt": 39_000}), b=(True, {})), head="abc1234")
    assert not ok and lines[-1] == "CLOSED-UNCHANGED FAILED not_allowed=1 broken=0"
    assert "CLOSED a org=o1 charged: 800000 -> 761000; debt: 0 -> 39000 | NOT ALLOWED" in lines
    assert not any(ln.startswith("CLOSED-UNCHANGED OK") for ln in lines)                                                  # the OK line is printed only by a green gate
    assert lines[0].startswith("CLOSED totals closed=2 changed=1 charged 1600000 -> 1561000 debt 0 -> 39000")


def test_a_decision_of_the_release_lets_exactly_its_membership_through():
    allow, broken = report.parse_allow(["# the decisions of release 2", "", "a | долг возник из-за смены правила 04.12 | владелец | 2026-12-08"])
    assert broken == [] and allow == {"a": ("долг возник из-за смены правила 04.12", "владелец", "2026-12-08")}
    after = dump(a=(True, {"debt": 39_000}), b=(True, {"charged": 1}))
    ok, lines = report.closed_gate(dump(a=(True, {}), b=(True, {})), after, allow, "abc1234")
    assert not ok and "CLOSED a org=o1 debt: 0 -> 39000 | ALLOWED: долг возник из-за смены правила 04.12 (владелец, 2026-12-08)" in lines and lines[-1] == "CLOSED-UNCHANGED FAILED not_allowed=1 broken=0"      # b is not decided
    ok, lines = report.closed_gate(dump(a=(True, {}), b=(True, {})), dump(a=(True, {"debt": 39_000}), b=(True, {})), allow, "abc1234")
    assert ok and lines[-1] == "CLOSED-UNCHANGED OK abc1234"


def test_a_decision_with_an_empty_field_allows_nothing_and_is_named():
    allow, broken = report.parse_allow(["a | причина | | 2026-12-08", "b | причина | владелец"])
    assert allow == {} and len(broken) == 2 and broken[0].startswith("line 1")
    ok, lines = report.closed_gate(dump(a=(True, {})), dump(a=(True, {"debt": 1})), allow, "abc1234", broken)
    assert not ok and lines[-1] == "CLOSED-UNCHANGED FAILED not_allowed=1 broken=2" and sum(ln.startswith("BROKEN DECISION") for ln in lines) == 2


def test_a_membership_that_is_new_or_gone_in_the_second_file_is_a_change_of_a_closed_one():
    ok, lines = report.closed_gate(dump(a=(True, {})), dump(b=(True, {})), head="abc1234")
    assert not ok and "CLOSED a GONE in the second file" in lines and "CLOSED b NEW in the second file" in lines


def test_the_command_prints_the_gate_and_exits_non_zero_unless_it_is_green(tmp_path, capsys):
    (tmp_path / "before.json").write_text(json.dumps(dump(a=(True, {}))), encoding="utf-8")
    (tmp_path / "same.json").write_text(json.dumps(dump(a=(True, {}))), encoding="utf-8")
    (tmp_path / "moved.json").write_text(json.dumps(dump(a=(True, {"debt": 39_000}))), encoding="utf-8")
    (tmp_path / "allow.txt").write_text("a | смена правила 04.12 | владелец | 2026-12-08\n", encoding="utf-8")
    assert cmd.main(["diff", str(tmp_path / "before.json"), str(tmp_path / "same.json"), "--head", "abc1234"]) == 0
    assert "CLOSED-UNCHANGED OK abc1234" in capsys.readouterr().out
    assert cmd.main(["diff", str(tmp_path / "before.json"), str(tmp_path / "moved.json"), "--head", "abc1234"]) == 1
    out = capsys.readouterr().out
    assert "CLOSED-UNCHANGED FAILED" in out and "CLOSED-UNCHANGED OK" not in out
    assert cmd.main(["diff", str(tmp_path / "before.json"), str(tmp_path / "moved.json"), "--allow", str(tmp_path / "allow.txt"), "--head", "abc1234"]) == 0
    assert "CLOSED-UNCHANGED OK abc1234" in capsys.readouterr().out
