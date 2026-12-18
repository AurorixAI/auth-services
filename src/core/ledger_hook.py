"""READY-1 Б 4.1: ONE hook on every ``Session`` raises the generations of the ledger (``ledger_generation``) after a write that the calculation of the money reads.

Registered by ``src.core.database`` (imports it), so a script with ``Session(engine)`` (``scripts/sweep_exam_releases.py``) has it without importing a service.

* ``after_flush`` / ``do_orm_execute`` collect the centres in ``session.info``: a flush of a model of the list marks the centre of the row (``org_id``; an ``Organization`` is its own centre); a model with no
  ``org_id`` and every statement written past the flush (``insert().from_select``, bulk update / delete) mark the GENERAL counter.
* ``after_commit`` raises the counters - only when the OUTER transaction is committed (it also fires when a SAVEPOINT closes: the data is not saved yet then).
* a rolled back SAVEPOINT keeps the marks (an earlier write of the same transaction is still going to be saved); a rolled back outer transaction clears them and raises nothing.

The list is built lazily (the models import this package).  A guard test scans the sources of the calculation and requires every model it reads to be here."""
from __future__ import annotations

import logging
from typing import Optional, Set, Tuple

from sqlalchemy import event
from sqlalchemy.orm import Session

from src.core import ledger_generation as lg

logger = logging.getLogger(__name__)
_KEY = "ledger_generation_marks"
_NAMES = (
    # the money records, prices, stays, the journal of lessons (the first list of ``payments_service``)
    "GroupPrice", "MembershipPriceOverride", "MembershipOpeningBalance", "MembershipPause", "StudentGroup", "StudentGroupPeriod", "StudentPayment", "StudentWriteoff", "StudentRefund",
    "MembershipTransfer", "GroupAttendance", "AttendanceExcuse", "Student", "Group", "Organization",
    # READY-1 Б 4.1: everything else the calculation and the rows read
    "OrgDayOff", "GroupScheduleOneOffLesson", "LessonSeriesDecision", "GroupAudit", "GroupScheduleAudit", "GroupScheduleOverride", "LessonSubstitutionRequest", "OrgMoneyAudit",
    "OrganizationMember", "User", "StudentPaymentFile", "GroupAttendanceAudit",
)
_USER_NOISE = {"refresh_token_hash", "last_login_at", "login_count", "updated_at"}      # a sign-in changes these; the name of a person does not hide in them
_models: Optional[tuple] = None
# ALGO-79 C3: a bulk UPDATE whose every column is listed here does not move the GENERAL counter: the calculation of the money does not read these columns (a guard test scans its sources).  The list is
# written by hand and is the only door: a statement cannot name itself "harmless", a new column or a new model means a new line here and a new look at the calculation.
_QUIET_COLUMNS = {"GroupAttendance": frozenset({"exam_release_pending", "updated_at"})}


def ledger_models() -> tuple:
    global _models
    if _models is None:
        from src.models import auth

        _models = tuple(getattr(auth, name) for name in _NAMES)
    return _models


def _quiet_update(statement, mapper) -> bool:
    """True when the bulk UPDATE sets ONLY columns of ``_QUIET_COLUMNS`` of its model (anything not understood - several rows of values, no columns, another model - is not quiet)."""
    if mapper is None or not getattr(statement, "is_update", False):
        return False
    allowed = _QUIET_COLUMNS.get(mapper.class_.__name__)
    values = getattr(statement, "_values", None)
    if not allowed or not values or getattr(statement, "_multi_values", None):
        return False
    return all(getattr(key, "name", key) in allowed for key in values)


def _user_matters(user, session: Session) -> bool:
    if user in session.new or user in session.deleted:
        return True
    from sqlalchemy import inspect

    return any(attr.history.has_changes() for attr in inspect(user).attrs if attr.key not in _USER_NOISE)


def writes_of(session: Session) -> Tuple[Set[str], bool]:
    """``(the centres written, the general counter)`` for what the session holds as new / changed / deleted now."""
    from src.models.auth import Organization, User

    models = ledger_models()
    orgs: Set[str] = set()
    general = False
    for group in (session.new, session.dirty, session.deleted):
        for obj in group:
            if not isinstance(obj, models):
                continue
            if isinstance(obj, User) and not _user_matters(obj, session):
                continue
            org = obj.id if isinstance(obj, Organization) else getattr(obj, "org_id", None) if hasattr(type(obj), "org_id") else None
            if org is None:
                general = True
            else:
                orgs.add(str(org))
    return orgs, general


def _mark(session: Session, orgs: Set[str], general: bool) -> None:
    if not orgs and not general:
        return
    marks = session.info.setdefault(_KEY, {"orgs": set(), "general": False})
    marks["orgs"] |= orgs
    marks["general"] = marks["general"] or general


def _mark_general_after_failure(session: Session, where: str) -> None:
    """READY1-FIX-B 12.2: the hook runs INSIDE a write that the person has made: an error here must not lose the write.  The centre is not known any more - the GENERAL counter is marked (every cache
    of every process forgets), the error goes to the journal."""
    logger.exception("ledger generations: the hook failed in %s; the general counter is marked, the write goes on", where)
    try:
        _mark(session, set(), True)
    except Exception:  # noqa: BLE001 - nothing may leave the hook
        logger.exception("ledger generations: the general mark could not be put either (%s)", where)


def on_after_flush(session: Session, flush_context) -> None:
    try:
        _mark(session, *writes_of(session))
    except Exception:  # noqa: BLE001 - see ``_mark_general_after_failure``
        _mark_general_after_failure(session, "after_flush")


def on_orm_execute(state) -> None:
    """A statement past the flush (``session.execute(insert / update / delete)``, ``query.update()``, ``query.delete()``): the general counter."""
    try:
        if state.is_select or not (state.is_insert or state.is_update or state.is_delete):
            return
        mapper = state.bind_arguments.get("mapper") if state.bind_arguments else None
        models = ledger_models()
        if mapper is not None:
            hit = issubclass(mapper.class_, models)
        else:
            table = getattr(state.statement, "table", None)
            hit = table is not None and any(table is m.__table__ for m in models)
        if hit and not _quiet_update(state.statement, mapper):
            _mark(state.session, set(), True)
    except Exception:  # noqa: BLE001 - see ``_mark_general_after_failure``
        _mark_general_after_failure(state.session, "do_orm_execute")


def on_after_commit(session: Session) -> None:
    if session.in_nested_transaction():      # the SAVEPOINT closed - the outer transaction is not written yet
        return
    marks = session.info.pop(_KEY, None)
    if marks:
        lg.local_bump(marks["orgs"], marks["general"])      # ALGO-79 C1b: the counter of THIS process first - a failed raise in Redis below does not hide the write from the stored results of this process
        lg.bump(marks["orgs"], marks["general"])


def on_after_soft_rollback(session: Session, previous_transaction) -> None:
    if getattr(previous_transaction, "nested", False):      # a SAVEPOINT rolled back: the earlier writes of the transaction stay marked
        return
    session.info.pop(_KEY, None)


event.listen(Session, "after_flush", on_after_flush)
event.listen(Session, "do_orm_execute", on_orm_execute)
event.listen(Session, "after_commit", on_after_commit)
event.listen(Session, "after_soft_rollback", on_after_soft_rollback)
