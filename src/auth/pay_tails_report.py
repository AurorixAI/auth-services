"""PAY-TAILS А6.9: the release check «было -> станет» (READ ONLY, nothing is written).

The calculation of the money changed (a forgiveness is not money; an archive of a group does not change a closed stay).  Run ``dump`` with the image that is on the server, then with the NEW image on a copy
of the same database (``scripts/pay_tails_before_after.py dump FILE``) and compare the two files (``scripts/pay_tails_before_after.py diff BEFORE AFTER``): every membership whose ``{charged, debt, advance,
refundable, written_off, covered_through, lessons_left, transferred_out}`` changed is a line «было -> станет».

Order of the release (А7.9): these two files (``src/auth/pay_tails_report.py``, ``scripts/pay_tails_before_after.py``) do not exist in the image that runs on the server: put them into the container of the
OLD image (they only read; ``written_off_granted`` is read with ``getattr``), make ``before.json`` there, then ``after.json`` with the NEW image on a copy of the database, then ``diff``.

Four more lists are made by the NEW image alone (they are the cases that the rule changes in a way a person must look at):
* ``refunds_over_limit`` - a refund that is larger than the limit of its own day under the new rule (it was allowed because a forgiveness stood as an advance);
* ``om_pause_forgiven`` - a membership of the common month with a live pause and a forgiveness (the account that the fix of the capacity per credit, А7.1, may change);
* ``crossing_archive`` - a stay of a membership that overlaps an archive interval of its group (the denominator of a closed stay no longer depends on it; expected: none);
* the transfers that carried an «advance of a forgiveness» are the memberships whose ``transferred_out`` changed (the carried sum is derived, never stored); the receiving membership shows it in ``transferred_in``.

LEDGER-FREEZE А4 (the release does not change what is closed - lesson 234): ``dump`` marks every membership that has NO open stay (``closed``); ``closed_gate(before, after, allow, head)`` prints the CLOSED totals (charged, debt,
advance, carried: «было -> станет») and ``CLOSED-UNCHANGED OK <head>`` ONLY when no closed membership changed or each one that changed stands in the file of the decisions of the release (``--allow``: ``membership | reason | whose
decision | date``, one per line, ``#`` for a comment); else the list of the changed closed memberships and the exit code of the script is not 0.

Only counters, ids and sums - no names."""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from src.models.auth import Group, Organization, StudentGroup

from . import billing_ledger as bl
from . import business_clock as bc
from . import ledger_service as ls
from . import payment_status as ps
from . import schedule_rules

CLOSED_FIELDS = ("charged", "debt", "advance", "transferred_out", "transferred_in")      # the closed totals of the gate: what the family owes, holds and carried
FIELDS = ("charged", "debt", "advance", "refundable", "written_off", "covered_through", "lessons_left", "transferred_out", "transferred_in")
CHUNK = 150


def _row(ledger) -> Dict[str, Any]:
    return {
        "charged": int(ledger.charged), "debt": int(ledger.debt), "advance": int(ledger.advance), "refundable": int(ledger.refundable), "written_off": int(ledger.written_off),
        "written_off_granted": int(getattr(ledger, "written_off_granted", ledger.written_off)),
        "covered_through": ledger.covered_through.isoformat() if ledger.covered_through else None,
        "lessons_left": ledger.lessons.left if ledger.lessons else None, "transferred_out": int(ledger.transferred_out), "transferred_in": int(ledger.transferred_in)}


def _closed(entry) -> bool:
    """LEDGER-FREEZE А4: the membership has NO open stay (every stay of its ledger ended) - a closed calculation: the release must not move it."""
    stays = entry.inp.stays if entry.inp is not None else ()
    return bool(stays) and all(s.last is not None for s in stays)


def _crossing(entry) -> List[str]:
    """The stays of the membership that overlap an archive interval of its group (business days)."""
    intervals = schedule_rules.parse_intervals(entry.group)
    if not intervals:
        return []
    out = []
    for stay in entry.inp.stays:
        first, last = stay.first, stay.last or date.max
        for lo, hi in intervals:
            lo_day = bc.utc_to_business_date(lo)
            hi_day = bc.utc_to_business_date(hi) if hi else date.max
            if first <= hi_day and lo_day <= last:
                out.append(f"{first.isoformat()}..{(stay.last.isoformat() if stay.last else '')}")
                break
    return out


def _om_pause_forgiven(entry) -> Optional[Dict[str, Any]]:
    """A membership of the common month (billing day) with a pause and a forgiveness: the ids and the sums only."""
    inp = entry.inp
    if inp is None or not inp.pauses or not any(r.anchor == ps.FIXED_DAY for r in inp.regimes):
        return None
    granted = int(getattr(entry.ledger, "written_off_granted", entry.ledger.written_off))
    return {"membership": str(entry.membership.id), "pauses": len(inp.pauses), "granted": granted} if granted > 0 else None


def _refunds_over_limit(loader, entry) -> List[Dict[str, Any]]:
    """The refunds that stand above «можно вернуть» in the world of the account as it is - judged by the SAME judge as the night (``bl.outflows_over_limit``: every refund by the account as it stood at the moment it was made).  A judge of its own
    (the live ``refund_limit`` of a world without the refund) would call a refund «over» when a LATER fact (a new series that is charged ahead) took the money, which the night does not."""
    mid = entry.membership.id
    inp = loader.build_input(mid)
    if inp is None:
        return []
    refunds = {str(r.id): r for r in loader.refunds.get(mid, [])}
    found = []
    for item in bl.outflows_over_limit(inp):
        refund = refunds.get(item.outflow.id)
        if refund is None:
            continue
        found.append({"membership": str(mid), "refund": str(refund.id), "receipt": f"В-{refund.receipt_no}" if refund.receipt_no else None, "amount": int(refund.amount), "limit": int(refund.amount) - int(item.over),
                      "on": refund.effective_on.isoformat()})
    return found


def dump(db: Session, org_ids: Optional[Iterable[Any]] = None, today: Optional[date] = None) -> Dict[str, Any]:
    """One snapshot of every membership of the chosen centres (all active ones by default)."""
    db.execute(text("SET TRANSACTION READ ONLY"))
    today = today or ps.business_today()
    wanted = [UUID(str(o)) for o in org_ids] if org_ids else [o for (o,) in db.query(Organization.id).all()]
    out: Dict[str, Any] = {"as_of": today.isoformat(), "memberships": {}, "refunds_over_limit": [], "crossing_archive": [], "om_pause_forgiven": []}
    for org_id in wanted:
        ids = [m for (m,) in db.query(StudentGroup.id).join(Group, Group.id == StudentGroup.group_id).filter(Group.org_id == org_id).all()]
        for start in range(0, len(ids), CHUNK):
            loader = ls.LedgerLoader(db, str(org_id), today)
            for entry in loader.run(ids[start:start + CHUNK]):
                key = str(entry.membership.id)
                out["memberships"][key] = {"org": str(org_id), **_row(entry.ledger), "closed": _closed(entry)}
                out["refunds_over_limit"].extend(_refunds_over_limit(loader, entry))
                paused = _om_pause_forgiven(entry)
                if paused:
                    out["om_pause_forgiven"].append(paused)
                crossing = _crossing(entry)
                if crossing:
                    out["crossing_archive"].append({"membership": key, "stays": crossing})
    db.rollback()
    return out


def diff(before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    """The lines «было -> станет» of every membership that changed (ids and sums only), then the three lists."""
    lines: List[str] = []
    for key, new in sorted(after["memberships"].items()):
        old = before["memberships"].get(key)
        if old is None:
            lines.append(f"{key} NEW in the second file")
            continue
        changes = [f"{f}: {old.get(f)} -> {new.get(f)}" for f in FIELDS if old.get(f) != new.get(f)]
        if changes:
            lines.append(f"{key} org={new['org']} " + "; ".join(changes))
    lines.extend(f"{key} GONE from the second file" for key in sorted(set(before["memberships"]) - set(after["memberships"])))
    changed = len([ln for ln in lines if " -> " in ln])
    summary = [f"memberships={len(after['memberships'])} changed={changed} refunds_over_limit={len(after['refunds_over_limit'])} "
               f"transfers_changed={sum(1 for ln in lines if 'transferred_out:' in ln)} crossing_archive={len(after['crossing_archive'])} om_pause_forgiven={len(after.get('om_pause_forgiven', []))}"]
    summary.extend(f"REFUND OVER LIMIT membership={r['membership']} refund={r['refund']} receipt={r.get('receipt')} amount={r['amount']} limit={r['limit']} on={r['on']}" for r in after["refunds_over_limit"])
    summary.extend(f"OM PAUSE + FORGIVENESS membership={c['membership']} pauses={c['pauses']} granted={c['granted']}" for c in after.get("om_pause_forgiven", []))
    summary.extend(f"CROSSES ARCHIVE membership={c['membership']} stays={','.join(c['stays'])}" for c in after["crossing_archive"])
    return summary + lines


def parse_allow(lines: Iterable[str]) -> Tuple[Dict[str, Tuple[str, str, str]], List[str]]:
    """The file of the decisions of the release: ``membership | reason | whose decision | date`` per line (``#`` starts a comment).  ``({membership: (reason, who, date)}, the lines that are not whole)`` - a line with an empty
    field allows nothing and is named."""
    allowed: Dict[str, Tuple[str, str, str]] = {}
    broken: List[str] = []
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 4 or not all(parts):
            broken.append(f"line {number}: a decision needs «membership | reason | whose decision | date»")
            continue
        allowed[parts[0]] = (parts[1], parts[2], parts[3])
    return allowed, broken


def closed_gate(before: Dict[str, Any], after: Dict[str, Any], allow: Optional[Dict[str, Tuple[str, str, str]]] = None, head: str = "", broken: Sequence[str] = ()) -> Tuple[bool, List[str]]:
    """LEDGER-FREEZE А4 (lesson 234): the gate of the release for the CLOSED memberships (the ones that have no open stay in either file).  Returns ``(ok, lines)``: the totals of the closed, one line per closed membership that
    changed (with the decision that allows it, or ``NOT ALLOWED``), and the last line - ``CLOSED-UNCHANGED OK <head>`` when no closed membership changed or every changed one stands in ``allow``; else ``CLOSED-UNCHANGED FAILED``."""
    allow = allow or {}
    keys = sorted(k for k in set(before["memberships"]) | set(after["memberships"]) if (before["memberships"].get(k) or {}).get("closed") or (after["memberships"].get(k) or {}).get("closed"))
    lines: List[str] = []
    totals = {f: [0, 0] for f in CLOSED_FIELDS}
    changed: List[str] = []
    for key in keys:
        old, new = before["memberships"].get(key), after["memberships"].get(key)
        for f in CLOSED_FIELDS:
            totals[f][0] += int((old or {}).get(f) or 0)
            totals[f][1] += int((new or {}).get(f) or 0)
        if old is None or new is None:
            changed.append(key)
            lines.append(f"CLOSED {key} {'NEW' if old is None else 'GONE'} in the second file")
            continue
        moves = [f"{f}: {old.get(f)} -> {new.get(f)}" for f in CLOSED_FIELDS if old.get(f) != new.get(f)]
        if moves:
            changed.append(key)
            reason = allow.get(key)
            lines.append(f"CLOSED {key} org={new.get('org')} " + "; ".join(moves) + (f" | ALLOWED: {reason[0]} ({reason[1]}, {reason[2]})" if reason else " | NOT ALLOWED"))
    head_line = "CLOSED totals closed=%d changed=%d " % (len(keys), len(changed)) + " ".join(f"{f} {a} -> {b}" for f, (a, b) in totals.items())
    open_ones = [k for k in changed if k not in allow]
    ok = not open_ones and not broken
    lines = [head_line, *lines, *(f"BROKEN DECISION {b}" for b in broken)]
    lines.append(f"CLOSED-UNCHANGED OK {head}".rstrip() if ok else f"CLOSED-UNCHANGED FAILED not_allowed={len(open_ones)} broken={len(broken)}")
    return ok, lines


def save(path: str, data: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, sort_keys=True, indent=1)
