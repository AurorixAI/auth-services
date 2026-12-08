"""LEDGER-FREEZE Д (ALGO-70): a write that moves a SAVED sheet of a teacher is measured by the write itself.

The price of a group, the individual price of a student and the kind of lessons of a group reach the pay of a teacher through the account of the student (the price of a lesson is the price of the period / package that
carries it).  A «what if» that replaces the price books cannot see that (a lesson covered by a piece of the account keeps the price of the piece), so the question «which saved sheets does this write touch?» is answered
the only way that cannot disagree with the later reading: the write is made (flushed, in the transaction of the action), the fingerprints of the saved sheets are read again and compared with the ones read before it.

* candidates: every saved sheet of the centre from the month of the change on (a transfer, a substitute, the next month are found without guessing whom the write touched);
* the two fingerprints are both CALCULATED (``PayrollService._collect``, one call per month for the teachers that have a saved sheet - the number of queries does not depend on the number of students), never a saved one against
  a calculated one: a sheet that was stale already does not accuse the new write;
* a sheet whose fingerprint moved in a CLOSED month is a refusal (409 ``PERIOD_CLOSED``, the words of ``closed_period``) - the caller rolls back; the sheets of the open months are the list «изменятся ведомости»;
* a preview (``dry_run``) is the same real write inside a transaction that is rolled back (``money_effects.writes_rolled_back``), so the list it says IS the list that changes after the write.

Reads only; the write and the rollback belong to the caller."""
from __future__ import annotations

import calendar
from datetime import date
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from src.models.auth import PayrollSheet

from .closed_period import ClosedMonth, ClosedPeriods, month_first


class SheetFreeze:
    """``start()`` BEFORE the write, ``measure()`` AFTER it (flushed, not committed) -> the saved sheets whose fingerprint moved (``[{"sheet_id", "month", "teacher_id", "teacher_name"}]``); ``closed()`` - the first of them
    whose month is closed.  ``since`` is the day of the change (``None``: every saved sheet of the centre)."""

    def __init__(self, db: Session, org_id: Any, since: Optional[date]) -> None:
        self.db, self.org_id, self.since = db, str(org_id), since
        self.rows: List[Any] = []
        self.before: Dict[UUID, str] = {}
        self.changed: List[Dict[str, Any]] = []

    def _fingerprints(self) -> Dict[UUID, str]:
        from .payroll_service import PayrollBasisRequired, PayrollService, fingerprint_of

        service = PayrollService(self.db)
        by_month: Dict[date, List[Any]] = {}
        for row in self.rows:
            by_month.setdefault(row.period_month, []).append(row)
        out: Dict[UUID, str] = {}
        for first, items in by_month.items():
            last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
            try:
                seed = service._collect(self.org_id, first, last, teacher_ids={row.teacher_id for row in items})
            except PayrollBasisRequired:                     # no basis: no payroll of that month at all - nothing to measure (as before the change)
                continue
            for row in items:
                teacher = seed.teachers.get(row.teacher_id)
                out[row.id] = teacher.fingerprint if teacher is not None and teacher.fingerprint else fingerprint_of(first, row.teacher_id, [])
        return out

    def start(self) -> "SheetFreeze":
        query = self.db.query(PayrollSheet.id, PayrollSheet.teacher_id, PayrollSheet.period_month).filter(PayrollSheet.org_id == self.org_id)
        if self.since is not None:
            query = query.filter(PayrollSheet.period_month >= month_first(self.since))
        self.rows = query.order_by(PayrollSheet.period_month, PayrollSheet.teacher_id).all()
        self.before = self._fingerprints() if self.rows else {}
        return self

    def measure(self) -> List[Dict[str, Any]]:
        from .payroll_service import PayrollService, month_label

        self.changed = []
        if not self.before:
            return self.changed
        after = self._fingerprints()
        moved = [row for row in self.rows if row.id in self.before and row.id in after and self.before[row.id] != after[row.id]]
        names = PayrollService(self.db)._names(row.teacher_id for row in moved)
        self.changed = [{"sheet_id": str(row.id), "month": month_label(row.period_month), "teacher_id": str(row.teacher_id), "teacher_name": names.get(row.teacher_id)} for row in moved]
        return self.changed

    def closed(self) -> Optional[ClosedMonth]:
        """The CLOSED month (the one rule: ``closed_period``) of the first moved sheet; ``None`` when every moved sheet is of an open month."""
        if not self.changed:
            return None
        periods = ClosedPeriods.of(self.db, self.org_id)
        for sheet in self.changed:
            found = periods.closed_for([sheet["teacher_id"]], date.fromisoformat(f"{sheet['month']}-01"))
            if found is not None:
                return found
        return None
