"""Membership periods: every stay of a student in a group (N13, ROADMAP #59).

A membership (``student_groups``) is ONE row per student and group - the payments hang on it.  A student can
leave a group and return to it, so the row alone knows one stay only: ``joined_at`` / ``left_at`` describe the
CURRENT (or last) one, and the earlier ones are kept in ``student_group_periods``.

Invariants - they hold after every operation that goes through ``open_period`` / ``close_period``:

  * a membership has at least one period;
  * at most one period is open (``left_at IS NULL``) - the database enforces it with a partial unique index;
  * an open period exists if and only if the membership is active;
  * the periods of a membership do not overlap, and a period never ends before it starts;
  * the current / last period has the ``joined_at`` / ``left_at`` of the membership row itself, so the code that
    only knows ``student_groups.joined_at`` / ``left_at`` (payments, transfer labels, the card) keeps working.

Every moment is NAIVE UTC, like ``student_groups.joined_at`` / ``left_at``.  A lesson's time is Tashkent wall
time: convert it with ``lesson_start_as_naive_utc`` before asking "was he a member at that instant".

Write points (one helper each, never a bare ``is_active = ...``):
  * ``AuthService.add_student_to_group``  - a new membership, a return (reactivation), a transfer (closes the sources);
  * ``LeaveService.leave``;
  * ``StudentArchiveService.archive``  (``restore`` goes through ``add_student_to_group``);
  * ``StudentGroupRepo.remove_student``, the bulk import (a new membership).
A membership added to the session without a period (a fixture, a script) gets one before the flush - see
``give_new_memberships_a_period`` in ``src/models/auth.py``.  A bulk SQL ``UPDATE student_groups`` bypasses all of
this: whoever writes one must write the period too.

Readers: "was he a member at instant X" asks the PERIODS (``member_at`` / ``group_period_spans``); "is he a
member now" keeps asking ``is_active``.

ALGO-100: "member at X" starts at ``present_from`` - the EARLIER of the moment he was written down and 00:00 (business time) of the
«Оплата с» of the stay (``billing_from``): a student who pays for a lesson is in the roster of that lesson.  The end is not touched.
``present_from`` (Python) and ``present_from_sql`` (SQL) are the ONE place of the rule; ``joined_at`` stays the date of the line «в группе с».
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
from uuid import UUID

from sqlalchemy import DateTime, and_, case, cast, exists, func, or_
from sqlalchemy.orm import Session

from src.models.auth import Student, StudentGroup, StudentGroupPeriod

from . import business_clock as bc

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------------------------- moments


def naive_utc(moment: Optional[datetime]) -> Optional[datetime]:
    """A timezone-aware moment becomes naive UTC; a naive one is taken as UTC already."""
    if moment is None:
        return None
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def utcnow_naive() -> datetime:
    return bc.utc_now()   # DM-005: the one clock


def _billing_midnight(billing_from: date) -> datetime:
    """00:00 of a business day as naive UTC (a lesson of that day that begins after midnight is inside it)."""
    return bc.business_wall_to_utc(datetime.combine(billing_from, time.min))


def present_from(joined_at: Optional[datetime], billing_from: Optional[date]) -> Optional[datetime]:
    """ALGO-100: the moment a stay BEGINS for the roster of a lesson: the earlier of ``joined_at`` and 00:00 of ``billing_from``; an empty one is skipped, both empty = ``None``.
    The SQL twin is ``present_from_sql`` - keep the two in step."""
    moments = [m for m in (naive_utc(joined_at), _billing_midnight(billing_from) if billing_from is not None else None) if m is not None]
    return min(moments) if moments else None


def present_from_sql():
    """SQL twin of ``present_from`` for a query on ``StudentGroupPeriod`` (PostgreSQL: ``AT TIME ZONE`` twice turns the business wall time of 00:00 into naive UTC)."""
    midnight = func.timezone("UTC", func.timezone(str(bc.BUSINESS_TIMEZONE), cast(StudentGroupPeriod.billing_from, DateTime)))
    return case((StudentGroupPeriod.billing_from.is_(None), StudentGroupPeriod.joined_at), else_=func.least(StudentGroupPeriod.joined_at, midnight))


# ------------------------------------------------------------------------------------------ write points


def open_period(membership: StudentGroup, at: Optional[datetime] = None) -> StudentGroupPeriod:
    """The student joins the group (a new membership) or returns to it (a closed one is reactivated).

    Sets ``is_active`` / ``joined_at`` / ``left_at`` of the membership AND opens the period, so the two cannot
    drift.  A period that is already open is returned as it is (a no-op).  A new period never starts before the
    previous one ended: a clock that stepped back is clamped to the previous ``left_at``.
    """
    moment = naive_utc(at) or utcnow_naive()
    periods = list(membership.periods)
    for period in periods:
        if period.left_at is None:
            membership.is_active = True
            membership.left_at = None
            membership.joined_at = period.joined_at
            return period
    previous_end = max((p.left_at for p in periods if p.left_at is not None), default=None)
    if previous_end is not None and moment < previous_end:
        moment = previous_end
    period = StudentGroupPeriod(joined_at=moment)
    membership.periods.append(period)
    membership.is_active = True
    membership.joined_at = moment
    membership.left_at = None
    return period


def close_period(membership: StudentGroup, at: Optional[datetime] = None) -> Optional[StudentGroupPeriod]:
    """The student leaves the group (removed, transferred out, archived): the open period ends at ``at``.

    A membership that is not active and has no open period is already closed: left as it is (returns ``None``).

    A membership that is ACTIVE but has no open period (a hand-made SQL edit, a row written by an older image after
    a rollback) breaks the invariant "an open period exists iff the membership is active".  It is not left that
    way and the caller is not told "done" while ``is_active`` stays true: the membership is closed at ``at`` and
    gets the closed period it should have had - from its own ``joined_at`` (never before the end of an earlier
    period) to ``at`` - and a WARNING names the membership.
    """
    moment = naive_utc(at) or utcnow_naive()
    periods = list(membership.periods)
    open_periods = [p for p in periods if p.left_at is None]
    if not open_periods:
        if not membership.is_active:
            return None
        started = naive_utc(membership.joined_at) or moment
        previous_end = max((p.left_at for p in periods if p.left_at is not None), default=None)
        if previous_end is not None and started < previous_end:
            started = previous_end
        period = StudentGroupPeriod(joined_at=started, left_at=max(moment, started))
        membership.periods.append(period)
        membership.is_active = False
        membership.joined_at = period.joined_at  # the row mirrors its last period
        membership.left_at = period.left_at
        logger.warning(
            "close_period: membership %s is active but has no open period (%d on record); "
            "closed it at %s with the period %s..%s",
            membership.id, len(periods), moment, period.joined_at, period.left_at,
        )
        return period
    closed = None
    for period in open_periods:
        period.left_at = max(moment, period.joined_at)  # never before it started
        closed = period
    membership.is_active = False
    membership.left_at = closed.left_at
    return closed


# ----------------------------------------------------------------------------------------------- readers


def member_at(instant: datetime):
    """SQL condition for a query on ``StudentGroup``: ANY period of the membership covers ``instant``.

    ``present_from <= instant`` and (``left_at`` is open or ``left_at > instant``) - the rule of
    ``membership_covers_instant``, asked of every stay and not of the last one alone (ALGO-100: the start of a stay is ``present_from``).
    """
    return exists().where(
        and_(
            StudentGroupPeriod.membership_id == StudentGroup.id,
            present_from_sql() <= instant,
            or_(StudentGroupPeriod.left_at.is_(None), StudentGroupPeriod.left_at > instant),
        )
    )


def group_period_spans(
    db: Session, group_ids: Sequence[UUID], *, not_before: datetime
) -> Dict[UUID, List[Tuple[datetime, Optional[datetime], Optional[datetime]]]]:
    """``{group_id: [(present_from, left_at, archived_at), ...]}`` (the first moment is ``present_from``, ALGO-100) of every period of the groups that is open or ended after
    ``not_before`` - ONE query for all the groups (the missed-lesson discovery pass).  ``archived_at``: when the student went into the
    archive (``None``: he is not in it, or the moment is unknown) - the same question ``student_archive.student_not_archived_at`` asks in SQL."""
    spans: Dict[UUID, List[Tuple[datetime, Optional[datetime], Optional[datetime]]]] = {}
    if not group_ids:
        return spans
    archived_at = case((Student.status == "archived", Student.archived_at), else_=None)    # "archived" = student_archive.ARCHIVED (that module imports this one)
    rows = (
        db.query(StudentGroup.group_id, present_from_sql(), StudentGroupPeriod.left_at, archived_at)
        .join(StudentGroupPeriod, StudentGroupPeriod.membership_id == StudentGroup.id)
        .join(Student, Student.id == StudentGroup.student_id)
        .filter(
            StudentGroup.group_id.in_(list(group_ids)),
            or_(StudentGroupPeriod.left_at.is_(None), StudentGroupPeriod.left_at > not_before),
        )
        .all()
    )
    for group_id, joined_at, left_at, archived_moment in rows:
        spans.setdefault(group_id, []).append((joined_at, left_at, archived_moment))
    return spans


def periods_by_membership(
    db: Session, membership_ids: Iterable[UUID]
) -> Dict[UUID, List[StudentGroupPeriod]]:
    """The periods of the memberships, oldest first - ONE query for all of them."""
    ids = list(dict.fromkeys(membership_ids))
    result: Dict[UUID, List[StudentGroupPeriod]] = {membership_id: [] for membership_id in ids}
    if not ids:
        return result
    rows = (
        db.query(StudentGroupPeriod)
        .filter(StudentGroupPeriod.membership_id.in_(ids))
        # a closed (zero-length) stay sorts before the open one that starts at the same instant: NULLS LAST is
        # said out loud, because where NULLs sort by default differs between PostgreSQL and SQLite
        .order_by(
            StudentGroupPeriod.membership_id,
            StudentGroupPeriod.joined_at,
            StudentGroupPeriod.left_at.asc().nulls_last(),
            StudentGroupPeriod.id,
        )
        .all()
    )
    for period in rows:
        result[period.membership_id].append(period)
    return result


def periods_payload(periods: Iterable[StudentGroupPeriod]) -> List[Dict[str, Optional[str]]]:
    """The ``periods`` field of an API entry: oldest first, naive-UTC ISO strings, ``left_at`` null while open."""
    return [
        {
            "joined_at": period.joined_at.isoformat() if period.joined_at else None,
            "present_from": (moment.isoformat() if (moment := present_from(period.joined_at, period.billing_from)) else None),      # ALGO-100: the screen draws «ещё не состоял» before it; «в группе с» stays by joined_at
            "left_at": period.left_at.isoformat() if period.left_at else None,
        }
        for period in periods
    ]


# ------------------------------------------------------------------------------------------- invariants


def membership_period_violations(
    db: Session, membership_ids: Optional[Iterable[UUID]] = None
) -> List[str]:
    """Every broken invariant, one readable line each (empty = all good).  Meant for tests and for an operator
    who edited ``student_groups`` by hand."""
    query = db.query(StudentGroup)
    if membership_ids is not None:
        ids = list(membership_ids)
        if not ids:
            return []
        query = query.filter(StudentGroup.id.in_(ids))
    memberships = query.all()
    periods = periods_by_membership(db, [m.id for m in memberships])
    problems: List[str] = []
    for membership in memberships:
        label = f"membership {membership.id}"
        stays = periods.get(membership.id, [])
        if not stays:
            problems.append(f"{label}: no period")
            continue
        opened = [p for p in stays if p.left_at is None]
        if len(opened) > 1:
            problems.append(f"{label}: {len(opened)} open periods")
        if bool(opened) != (membership.is_active is True):
            problems.append(f"{label}: is_active={membership.is_active} but {len(opened)} open period(s)")
        previous: Optional[StudentGroupPeriod] = None
        for stay in stays:
            if stay.left_at is not None and stay.left_at < stay.joined_at:
                problems.append(f"{label}: a period ends before it starts ({stay.joined_at} > {stay.left_at})")
            if previous is not None and (previous.left_at is None or previous.left_at > stay.joined_at):
                problems.append(f"{label}: periods overlap ({previous.joined_at}..{previous.left_at} / {stay.joined_at})")
            previous = stay
        last = stays[-1]
        if membership.joined_at is not None and last.joined_at != membership.joined_at:
            problems.append(f"{label}: last period starts {last.joined_at}, the membership says {membership.joined_at}")
        if not membership.is_active and last.left_at != membership.left_at:
            problems.append(f"{label}: last period ends {last.left_at}, the membership says {membership.left_at}")
    return problems
