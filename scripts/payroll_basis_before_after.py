#!/usr/bin/env python3
"""PAYROLL-MONTH B1: «было -> станет» of the salaries for the release of the basis of the payroll (READ ONLY: ``SET TRANSACTION READ ONLY``, rollback at the end; ids, counters and sums only).

    python -m scripts.payroll_basis_before_after dump FILE [--org ID ...]   # every centre x the 13 months (12 back + the current) x every teacher of ``month_overview``
    python -m scripts.payroll_basis_before_after diff BEFORE AFTER          # only the differences and one summary line

Order (``artifacts/money1-stage/.cache/pb-ba/ba_pb.sh``): the OLD tree (the head of the lessons) and the NEW tree dump the SAME copy of a database, then ``diff``.  The old code has no basis: its
file says ``legacy`` and the diff reads it as ``paid``.  The new code adds, for the months of a ``paid`` centre, ``held_total``: the fresh total of the teacher as if the centre paid «за все проведённые»
(the basis is replaced in memory for the call only, nothing is written).

``diff`` line: ``centres=N history=H required=R same=S changed=C held_crash=K held_less=L`` - ``S`` / ``C`` count the keys «центр · месяц · преподаватель» that are equal / differ (a month of a centre
that is missing on one side counts as one changed key); a centre has «history» when it has a sheet or a payout.  Defects (the release stops): any ``CHANGED``, any ``HELD-CRASH``, any ``HELD-LESS``.
``REQUIRED`` is expected: a centre without history is asked to choose the basis."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

MONTHS_BACK = 12
LEGACY = "legacy"            # the code before the basis: nothing to ask, the lessons are paid for «за оплаченные»
REQUIRED = "basis_required"


def _months(today: date) -> List[date]:
    first = today.replace(day=1)
    out = []
    for back in range(MONTHS_BACK, -1, -1):
        index = first.year * 12 + first.month - 1 - back
        out.append(date(index // 12, index % 12 + 1, 1))
    return out


def dump(db, org_ids: Optional[List[str]] = None, today: Optional[date] = None) -> Dict[str, Any]:
    from sqlalchemy import text

    from src.auth import payment_status as ps
    from src.auth import payroll_service as psvc
    from src.models.auth import Organization, PayrollPayout, PayrollSheet

    db.execute(text("SET TRANSACTION READ ONLY"))
    required_cls = getattr(psvc, "PayrollBasisRequired", None)           # the old code has no such class
    service_cls = psvc.PayrollService
    today = today or ps.business_today()
    wanted = [str(o) for o in org_ids] if org_ids else [str(o) for (o,) in db.query(Organization.id).order_by(Organization.id).all()]
    out: Dict[str, Any] = {"as_of": today.isoformat(), "orgs": {}, "rows": {}, "bases": {}, "held_crash": {}}

    def held_total(service, org: str, first: date, teacher_id) -> Optional[int]:
        original = service_cls.basis_at
        service_cls.basis_at = lambda self, org_id, month, policy=None: "held"      # in memory, for this call only
        try:
            return service.fresh_month_total(org, first, teacher_id)
        finally:
            service_cls.basis_at = original

    try:
        for org in wanted:
            sheets = db.query(PayrollSheet.id).filter(PayrollSheet.org_id == org).count()
            payouts = db.query(PayrollPayout.id).filter(PayrollPayout.org_id == org).count()
            out["orgs"][org] = {"sheets": sheets, "payouts": payouts, "history": bool(sheets or payouts)}
            paid_out: Dict[tuple, int] = {}
            for teacher_id, month, amount in db.query(PayrollPayout.teacher_id, PayrollPayout.period_month, PayrollPayout.amount).filter(PayrollPayout.org_id == org, PayrollPayout.voided_at.is_(None)):
                paid_out[(str(teacher_id), month)] = paid_out.get((str(teacher_id), month), 0) + int(amount)
            for first in _months(today):
                label = f"{first.year:04d}-{first.month:02d}"
                service = service_cls(db)
                try:
                    overview = service.month_overview(org, label)
                except Exception as exc:                          # noqa: BLE001 - the one expected class is told by name below
                    if required_cls is not None and isinstance(exc, required_cls):
                        out["bases"][f"{org}|{label}"] = REQUIRED
                        db.rollback()
                        db.execute(text("SET TRANSACTION READ ONLY"))
                        continue
                    raise
                basis = getattr(overview, "pay_basis", None) or LEGACY
                out["bases"][f"{org}|{label}"] = basis
                for t in overview.teachers:
                    if getattr(t, "advance_only", False):
                        continue
                    teacher_id = t.teacher_id
                    key = f"{org}|{label}|{teacher_id}"
                    fresh = service.fresh_month_total(org, first, _uuid(teacher_id))
                    row = {"lessons": int(t.lessons_count), "fresh": fresh, "sheet": None if t.sheet is None else int(t.sheet.total_amount),
                           "status": None if t.payout is None else str(t.payout.state), "paid_out": paid_out.get((teacher_id, first), 0), "held": None}
                    if required_cls is not None and basis == "paid":
                        try:
                            row["held"] = held_total(service, org, first, _uuid(teacher_id))
                        except Exception as exc:                  # noqa: BLE001 - every kind of failure is a line of the report
                            out["held_crash"][key] = type(exc).__name__
                            db.rollback()
                            db.execute(text("SET TRANSACTION READ ONLY"))
                    out["rows"][key] = row
    finally:
        db.rollback()
    return out


def _uuid(value):
    from uuid import UUID

    return UUID(str(value))


def _effective(basis: Optional[str]) -> Optional[str]:
    return "paid" if basis == LEGACY else basis


def diff(before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    centres = sorted(set(before["orgs"]) | set(after["orgs"]))
    history = [c for c in centres if before["orgs"].get(c, {}).get("history") or after["orgs"].get(c, {}).get("history")]
    required = 0
    same = changed = 0
    for org in centres:
        months = sorted({k.split("|")[1] for k in list(before["bases"]) + list(after["bases"]) if k.startswith(org + "|")})
        if org in history:
            for label in months:
                b, a = _effective(before["bases"].get(f"{org}|{label}")), _effective(after["bases"].get(f"{org}|{label}"))
                if b != a or a != "paid":
                    changed += 1
                    lines.append(f"CHANGED {org} {label} basis: {b} -> {a} (a centre with history must stay «paid»)")
            keys = sorted(k for k in set(before["rows"]) | set(after["rows"]) if k.startswith(org + "|"))
            for key in keys:
                old, new = before["rows"].get(key), after["rows"].get(key)
                _, label, teacher = key.split("|")
                if old is None or new is None:
                    changed += 1
                    lines.append(f"CHANGED {org} {label} {teacher} row: {'missing' if old is None else 'present'} -> {'missing' if new is None else 'present'}")
                    continue
                diffs = [f"{f}: {old.get(f)} -> {new.get(f)}" for f in ("lessons", "fresh", "sheet", "status", "paid_out") if old.get(f) != new.get(f)]
                if diffs:
                    changed += 1
                    lines.append(f"CHANGED {org} {label} {teacher} " + "; ".join(diffs))
                else:
                    same += 1
        else:
            if months and all(after["bases"].get(f"{org}|{label}") == REQUIRED for label in months):
                required += 1
                rows = [v for k, v in before["rows"].items() if k.startswith(org + "|")]
                lines.append(f"REQUIRED {org} (преподавателей с ненулевой суммой «было»: {sum(1 for r in rows if (r.get('fresh') or 0) > 0)}, уроков: {sum(int(r.get('lessons') or 0) for r in rows)})")
            else:
                changed += 1
                lines.append(f"CHANGED {org} a centre without history must be asked for the basis in every month: " + ",".join(f"{label}={after['bases'].get(f'{org}|{label}')}" for label in months if after["bases"].get(f"{org}|{label}") != REQUIRED))
    crash = after.get("held_crash", {})
    for key, kind in sorted(crash.items()):
        org, label, teacher = key.split("|")
        lines.append(f"HELD-CRASH {org} · {label} · {teacher} · {kind}")
    less = 0
    for key, row in sorted(after["rows"].items()):
        held, fresh = row.get("held"), row.get("fresh")
        if held is not None and fresh is not None and held < fresh:
            less += 1
            org, label, teacher = key.split("|")
            lines.append(f"HELD-LESS {org} · {label} · {teacher} · held {held} < paid {fresh}")
    lines.append(f"centres={len(centres)} history={len(history)} required={required} same={same} changed={changed} held_crash={len(crash)} held_less={less}")
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dump")
    d.add_argument("file")
    d.add_argument("--org", action="append", default=None)
    f = sub.add_parser("diff")
    f.add_argument("before")
    f.add_argument("after")
    args = parser.parse_args(argv)

    if args.cmd == "diff":
        before, after = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (args.before, args.after))
        print("\n".join(diff(before, after)))
        return 0
    from sqlalchemy.orm import Session

    from src.core.database import make_engine
    engine = make_engine(limits=False)  # READY-1 A-5: a one-off script has no limits of a request

    with Session(engine) as db:
        data = dump(db, args.org)
    Path(args.file).write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=1), encoding="utf-8")
    print(f"orgs={len(data['orgs'])} rows={len(data['rows'])} months={len(data['bases'])} held_crash={len(data['held_crash'])} file={args.file}")
    for key, kind in sorted(data["held_crash"].items()):
        org, label, teacher = key.split("|")
        print(f"HELD-CRASH {org} · {label} · {teacher} · {kind}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
