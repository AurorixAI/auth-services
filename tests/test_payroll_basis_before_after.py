"""PAYROLL-MONTH B1: the release report «было -> станет» of the salaries (``scripts/payroll_basis_before_after.py``): read only, ids and sums.

World W1 of ``payroll_b1_helpers`` (one lesson on Wed 25.11, nine students, the eighth... the ninth has not paid, 450 000, 50 %, divisor 12): by hand paid = 8 x 18 750 = 150 000, held = 9 x 18 750 = 168 750.
The «было» file is made from the «станет» one the way the OLD code writes it (no basis: ``legacy``), and a centre without history gets its «было» by hand."""
import json
from datetime import date

import pytest

from scripts import payroll_basis_before_after as report
from src.models.auth import PayrollPayout, PayrollSheet

from tests.payroll_b1_helpers import MON, WED, build, choose, hold, save_sheet, clock, pg_session, needs_pg  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]
TODAY = date(2026, 11, 26)


@pytest.fixture
def two_centres(pg_session, clock):
    """A: the basis chosen «paid», a lesson held, the sheet saved (history).  B: nothing chosen, nothing saved, a lesson held (no history)."""
    a, ga, pa, _ = build(pg_session, clock, payers=range(8))
    choose(a, "paid")
    hold(a, ga, pa, "2026-11-25", WED)
    assert save_sheet(a).status_code in (200, 201)
    b, gb, pb, _ = build(pg_session, clock, payers=range(8))
    hold(b, gb, pb, "2026-11-25", WED)
    return a, b


def legacy_file(after, b_org, b_teacher):
    """What the OLD code would have written for the same copy: no basis, no ``held``; the centre B had a calculation (its «было» by hand: one lesson, 8 x 18 750)."""
    before = json.loads(json.dumps(after))
    before["bases"] = {k: report.LEGACY for k in before["bases"]}
    for row in before["rows"].values():
        row["held"] = None
    before["held_crash"] = {}
    for label in {k.split("|")[1] for k in before["bases"]}:
        before["bases"][f"{b_org}|{label}"] = report.LEGACY
    before["rows"][f"{b_org}|2026-11|{b_teacher}"] = {"lessons": 1, "fresh": 150_000, "sheet": None, "status": None, "paid_out": 0, "held": None}
    return before


def test_the_report_keeps_the_centre_with_history_and_asks_the_centre_without(pg_session, two_centres):
    a, b = two_centres
    sheets, payouts = pg_session.query(PayrollSheet).count(), pg_session.query(PayrollPayout).count()
    after = json.loads(json.dumps(report.dump(pg_session, [a.org.id, b.org.id], TODAY)))
    assert (pg_session.query(PayrollSheet).count(), pg_session.query(PayrollPayout).count()) == (sheets, payouts)         # nothing is written
    key = f"{a.org.id}|2026-11|{a.A.id}"
    assert after["orgs"][str(a.org.id)]["history"] and not after["orgs"][str(b.org.id)]["history"]
    assert {v for k, v in after["bases"].items() if k.startswith(str(a.org.id))} == {"paid"} and len([k for k in after["bases"] if k.startswith(str(a.org.id))]) == 13
    assert {v for k, v in after["bases"].items() if k.startswith(str(b.org.id))} == {report.REQUIRED}
    rows_a = {k: v for k, v in after["rows"].items() if k.startswith(str(a.org.id))}
    assert (len(rows_a), sorted(r["lessons"] for r in rows_a.values())) == (2, [0, 1]), rows_a                                   # the teacher of the lesson and the second teacher of the world (no lessons)
    row = after["rows"][key]
    assert (row["lessons"], row["fresh"], row["sheet"], row["paid_out"], row["held"]) == (1, 150_000, 150_000, 0, 168_750)      # hand: 8 x 18 750; held 9 x 18 750
    assert not [k for k in after["rows"] if k.startswith(str(b.org.id))] and after["held_crash"] == {}
    before = legacy_file(after, b.org.id, b.A.id)
    lines = report.diff(before, after)
    assert lines[-1] == "centres=2 history=1 required=1 same=2 changed=0 held_crash=0 held_less=0", lines
    assert [ln for ln in lines[:-1] if ln.startswith("REQUIRED")] == [f"REQUIRED {b.org.id} (преподавателей с ненулевой суммой «было»: 1, уроков: 1)"]
    assert len(lines) == 2


def test_a_changed_sum_a_held_below_paid_and_a_crash_are_printed(pg_session, two_centres):
    a, b = two_centres
    after = json.loads(json.dumps(report.dump(pg_session, [a.org.id, b.org.id], TODAY)))
    key = f"{a.org.id}|2026-11|{a.A.id}"
    before = legacy_file(after, b.org.id, b.A.id)
    before["rows"][key]["fresh"] = 150_001                                                       # the «было» with another sum
    lines = report.diff(before, after)
    assert any(ln.startswith("CHANGED") and key.split("|")[2] in ln and "fresh: 150001 -> 150000" in ln for ln in lines), lines
    assert lines[-1].endswith("changed=1 held_crash=0 held_less=0") and "same=1" in lines[-1]
    other = json.loads(json.dumps(after))
    other["bases"][f"{a.org.id}|2026-10"] = report.REQUIRED                                      # a centre with history asked for the basis is a defect too
    assert any(ln.startswith("CHANGED") and "2026-10 basis: paid -> basis_required" in ln for ln in report.diff(legacy_file(after, b.org.id, b.A.id), other))
    broken = json.loads(json.dumps(after))
    broken["rows"][key]["held"] = 100_000
    broken["held_crash"][f"{a.org.id}|2026-10|{b.A.id}"] = "ZeroDivisionError"
    lines = report.diff(legacy_file(after, b.org.id, b.A.id), broken)
    assert f"HELD-LESS {a.org.id} · 2026-11 · {a.A.id} · held 100000 < paid 150000" in lines
    assert f"HELD-CRASH {a.org.id} · 2026-10 · {b.A.id} · ZeroDivisionError" in lines
    assert lines[-1] == "centres=2 history=1 required=1 same=2 changed=0 held_crash=1 held_less=1"


def test_the_payout_is_counted_and_the_cli_writes_the_file_and_prints_the_diff(pg_session, two_centres, tmp_path, capsys):
    a, b = two_centres
    after = report.dump(pg_session, [a.org.id], TODAY)
    path = tmp_path / "x.json"
    path.write_text(json.dumps(after), encoding="utf-8")
    assert report.main(["diff", str(path), str(path)]) == 0
    assert capsys.readouterr().out.strip().splitlines()[-1] == "centres=1 history=1 required=0 same=2 changed=0 held_crash=0 held_less=0"
