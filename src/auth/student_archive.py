"""«Ученик ушёл из центра»: archiving a student and bringing him back (N13, ROADMAP 24 / 64).

Archiving closes every active membership, empties the primary group, writes one ``group_audit`` row per
group and stamps the student (``archived_at`` / ``archive_reason``) - all in ONE transaction.  Nothing is
deleted: payments, receipts, lesson marks (``roster_snapshot``), excuses and payroll sheets stay, and the
closed memberships keep their payment history (the payments page lists them without actions).

Invariants (after ``archive`` and until ``restore``):
  * ``students.status == 'archived'``  =>  no active membership, ``students.group_id IS NULL``;
  * the groups' student counts and every "who is in the group" list count active memberships of students
    who are NOT archived (``student_not_archived``), so a stale row can never inflate a group.

Lock order (the one of the payments module: student -> membership -> payment; groups last, in id order):
the student is locked FOR NO KEY UPDATE (it still excludes the FOR UPDATE of ``add_student_to_group`` and
``LeaveService.leave`` and another archiving, but not the FOR KEY SHARE that a payment insert takes
on the student through its foreign key - a plain FOR UPDATE here could deadlock with a payment being
recorded), then the memberships FOR NO KEY UPDATE (as the payments module does), then the groups, then the
diagnostic invites (the UPDATE that cancels them).  The same order holds everywhere that touches a student and
his invites: student -> membership -> group -> invite (``create_diagnostic_invite`` takes the student FOR SHARE,
``complete_diagnostic`` the student before the invite) - so no cycle is possible.

ONE instant per archiving, taken after every lock is held: ``students.archived_at``, the ``left_at`` of the closed
memberships and periods, ``diagnostic_invites.cancelled_at`` and the journal rows.  A session that the engine
creates while this transaction waits for its locks therefore started BEFORE the cancellation (the callbacks of such
a session are still accepted, see ``AuthService._revive_cancelled_invite``); taking the instant first would call
it «after the archiving» and cut a student off who really was in the test.

Membership periods (ROADMAP #59): closing a membership ends its open period (``close_period``); a return to the
same group (``restore`` goes through ``add_student_to_group``) opens a new one on the same membership row, so the
time before the archiving is not lost.

Diagnostic invites (ROADMAP #89): in the same transaction every unfinished link of the student - status
``pending`` or ``confirmed`` - becomes ``cancelled`` (``cancelled_at`` = the archiving instant,
``cancel_reason`` = ``student_archived``), so the code stops working at once.  A ``in_progress`` invite is NOT
cancelled: the student may finish, and the result stays on his card.  ``completed`` / ``expired`` stay as they
are.  Restoring the student does not revive a cancelled invite (a new one is created).

The module imports ``AuthService`` lazily: ``service.py`` imports this module for the guards.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence
from uuid import UUID

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from . import business_clock as bc
from . import lesson_not_marked
from . import payment_status as ps
from .ops_rules import EnrolmentRefused
from .models import DiagnosticInvite, Group, GroupAudit, Student, StudentDiagnosticResult, StudentGroup
from .payments_schemas import RecalcCutOut, SettledOut, SettleItem
from .payments_service import CONCURRENT_EDIT_MESSAGE, is_deadlock
from .schemas import ArchivedGroupOut, StudentResponse

logger = logging.getLogger(__name__)

ARCHIVED = "archived"
STUDENT_ALREADY_ARCHIVED, STUDENT_NOT_ARCHIVED = "STUDENT_ALREADY_ARCHIVED", "STUDENT_NOT_ARCHIVED"      # 409 of «В архив» / «Вернуть из архива»: the card is out of date
ACTION_ARCHIVED = "student_archived"
ACTION_RESTORED = "student_restored"
REASON_MAX = 300
RESTORE_GROUPS_MAX = 50
GENERIC_STATUS_MESSAGE = "Используйте «В архив» / «Вернуть из архива»"
RESTORE_FAILED_MESSAGE = "Не удалось вернуть в группу — повторите позже"
INVITE_CANCEL_REASON = "student_archived"
INVITE_CANCELLED_MESSAGE = "Приглашение отменено"
ARCHIVED_STUDENT_INVITE_MESSAGE = (
    "Ученик в архиве: диагностику создать нельзя. Сначала верните ученика из архива."
)
# Invite states the archiving switches off / leaves alone (the others are over already).
INVITE_CANCELLABLE = ("pending", "confirmed")


# ---------------------------------------------------------------------------------------------- errors


class ArchiveError(ValueError):
    """Base: a refusal with an HTTP status (``ValueError`` so that a caller that only knows 400 still works)."""

    http_status = 400
    code: Optional[str] = None           # UZ-С4: a refusal the screen must tell from the others («already in the archive» / «not in the archive» = the card is out of date) has a code; the screen never reads the words

    def __init__(self, message: str = "", code: Optional[str] = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code

    @property
    def detail(self) -> Any:
        """The ``detail`` of the answer: ``{code, message}`` for a refusal with a code, the plain sentence for the rest (as before)."""
        return {"code": self.code, "message": str(self)} if self.code else str(self)


class StudentNotFound(ArchiveError):
    http_status = 404


class ArchiveConflict(ArchiveError):
    """The student is in the wrong state for the action (already archived / not archived / a lesson is open)."""

    http_status = 409


class ArchiveStatusViolation(ArchiveError):
    """The generic profile edit tried to move a student into or out of the archive."""

    http_status = 422


# ------------------------------------------------------------------------------------- request/response


class ArchiveStudentRequest(BaseModel):
    reason: Optional[str] = Field(None, max_length=REASON_MAX)
    # LOGIC-A (F9): what to do with the money of every membership the archiving closes (absent = ``keep`` everywhere)
    settle: List[SettleItem] = Field(default_factory=list, max_length=200)

    @field_validator("reason")
    @classmethod
    def _blank_is_none(cls, value: Optional[str]) -> Optional[str]:
        value = (value or "").strip()
        return value or None


class RestoreStudentRequest(BaseModel):
    group_ids: Optional[List[UUID]] = Field(None, max_length=RESTORE_GROUPS_MAX)


class ClosedGroupOut(BaseModel):
    group_id: str
    group_name: str


class SkippedGroupOut(BaseModel):
    """A group the return could not enrol the student in: ``reason`` is a machine code
    (``group_full`` / ``group_archived`` / ``not_found`` / ``lesson_in_progress`` / ``refused`` / ``busy``),
    ``message`` the Russian text for the administrator."""

    group_id: str
    group_name: Optional[str] = None
    reason: str
    message: str


class ArchiveStudentResponse(StudentResponse):
    closed_groups: List[ClosedGroupOut] = []
    # ROADMAP #89: unfinished diagnostic links switched off by this archiving, and the ones left running
    # (``in_progress``: the student may finish, the result stays on his card).
    diagnostic_invites_cancelled: int = 0
    diagnostic_invites_in_progress: int = 0
    settled: List[SettledOut] = []  # LOGIC-A (F9): the refunds / write-offs of ``settle``
    effects: List[Dict[str, Any]] = []  # Money-2 T3: per closed group what the archiving ends / leaves behind (``leave_effects.build``); sums only with the right to money
    recalc: Optional[RecalcCutOut] = None  # PAY-TAILS Б1.3 / Б6.5: the lines «что было -> что станет» of all the closed groups, each with the name of its group, as ``{lines, more}``; sums only with the right to money
    others: List[str] = []


class RestoreStudentResponse(StudentResponse):
    restored_groups: List[ClosedGroupOut] = []
    skipped: List[SkippedGroupOut] = []
    warnings: List[Dict[str, str]] = []


# -------------------------------------------------------------------------------------------- helpers


def _utcnow_naive() -> datetime:
    """Naive UTC, the convention of ``student_groups.joined_at`` / ``left_at``."""
    return bc.utc_now()   # MN-03 / DM-005: the one clock (``set_clock`` of the tests freezes it)


def student_not_archived():
    """SQL condition for a query on ``StudentGroup``: the membership's student is not in the archive."""
    return StudentGroup.student.has(Student.status != ARCHIVED)


def student_not_archived_at(instant: datetime):
    """The same question asked of a PAST instant (the roster of a lesson that was held, or is reconciled, later): the student was not in the archive THEN.
    Archiving closes the memberships, so a student archived after the lesson was in the class at it; the condition only removes a student whose stamp says he was
    already archived at ``instant`` (a stale open membership of an old archiving).  No stamp = unknown moment = not removed."""
    return StudentGroup.student.has(or_(Student.status != ARCHIVED, Student.archived_at.is_(None), Student.archived_at > instant))


def skip_code(exc: Exception) -> str:
    """The machine code of a refusal of ``AuthService.add_student_to_group`` for the window of a return (``group_full`` / ``group_archived`` / ``not_found`` /
    ``lesson_in_progress``; anything else is ``refused``).  Wave E DM-043: it comes from the TYPE of the refusal (``ops_rules.EnrolmentRefused.code``), a reworded
    message cannot silently turn a code into ``refused``."""
    code = getattr(exc, "code", None) if isinstance(exc, EnrolmentRefused) else None
    return code or "refused"


def archive_stamp(student: Student) -> Dict[str, Optional[str]]:
    """``archived_at`` / ``archive_reason`` of a ``StudentResponse`` (both null unless archived).

    Students archived before the action existed were stamped by the migration (``archived_at`` = their
    ``updated_at``, converted to naive UTC); a row that still has none (archived by an old image after
    the migration) answers ``None`` - the caller must tolerate it.
    """
    if student.status != ARCHIVED:
        return {"archived_at": None, "archive_reason": None}
    moment = student.archived_at
    return {
        "archived_at": moment.isoformat() if moment else None,
        "archive_reason": student.archive_reason,
    }


def guard_generic_status_update(student: Student, requested_status: Optional[str]) -> None:
    """``PUT /org/students/{id}`` neither archives a student nor brings him back (a status that does not
    change is not a change: an edit form may send the whole record)."""
    if requested_status is None or requested_status == student.status:
        return
    if requested_status == ARCHIVED or student.status == ARCHIVED:
        raise ArchiveStatusViolation(GENERIC_STATUS_MESSAGE)


def actor_role_for_audit(user: dict) -> str:
    """The value ``group_audit.actor_role`` accepts (owner / admin)."""
    org_role = user.get("org_role")
    if org_role in ("owner", "admin"):
        return org_role
    return "admin"


def _group_active_counts(db: Session, group_ids: Sequence[UUID]) -> Dict[UUID, int]:
    if not group_ids:
        return {}
    return {
        group_id: count
        for group_id, count in db.query(StudentGroup.group_id, func.count(StudentGroup.id))
        .filter(
            StudentGroup.group_id.in_(list(group_ids)),
            StudentGroup.is_active.is_(True),
            student_not_archived(),
        )
        .group_by(StudentGroup.group_id)
        .all()
    }


def archived_groups_of(db: Session, org_id: str, student: Student) -> List[ArchivedGroupOut]:
    """The groups the LAST archiving closed, for the return window (primary group first, then by name).

    Read from the audit rows of that very event (same instant as ``students.archived_at``), so a student
    who was archived, returned and archived again offers the groups of the second archiving only; one
    archived before the action existed (no stamp) offers nothing.
    """
    if student.status != ARCHIVED or student.archived_at is None:
        return []
    rows = (
        db.query(GroupAudit)
        .filter(
            GroupAudit.org_id == org_id,
            GroupAudit.action == ACTION_ARCHIVED,
            GroupAudit.snapshot["student_id"].astext == str(student.id),
            GroupAudit.created_at == student.archived_at,
        )
        .all()
    )
    if not rows:
        return []
    primary = {row.group_id for row in rows if (row.snapshot or {}).get("was_primary")}
    groups = {
        g.id: g
        for g in db.query(Group).filter(Group.org_id == org_id, Group.id.in_([r.group_id for r in rows])).all()
    }
    counts = _group_active_counts(db, list(groups))
    out = []
    for group in sorted(groups.values(), key=lambda g: (g.id not in primary, (g.name or "").lower(), str(g.id))):
        out.append(
            ArchivedGroupOut(
                group_id=str(group.id),
                group_name=group.name,
                group_status=group.status or "active",
                is_full=group.max_students is not None and counts.get(group.id, 0) >= group.max_students,
            )
        )
    return out


def archived_groups_payload(db: Session, org_id: str, student: Student) -> Optional[List[Dict[str, Any]]]:
    """Top level of the student profile: the groups of the last archiving (a list, maybe empty) for an
    archived student, ``None`` for everybody else."""
    if student.status != ARCHIVED:
        return None
    return [g.model_dump() for g in archived_groups_of(db, org_id, student)]


def attach_archived_groups(db: Session, org_id: str, student: Student, response: StudentResponse) -> StudentResponse:
    """GET /org/students/{id}: an archived student also lists the groups the return window offers."""
    if student.status == ARCHIVED:
        response.archived_groups = archived_groups_of(db, org_id, student)
    return response


# -------------------------------------------------------------------------------------------- service


class StudentArchiveService:
    def __init__(self, db: Session) -> None:
        self.db = db

    # -- shared -------------------------------------------------------------------------------

    def _lock_student(self, org_id: str, student_id: str) -> Student:
        try:
            student_uuid = UUID(str(student_id))
        except (TypeError, ValueError):
            raise StudentNotFound("Ученик не найден")
        student = (
            self.db.query(Student)
            .filter(Student.id == student_uuid, Student.org_id == org_id)
            .with_for_update(key_share=True)  # FOR NO KEY UPDATE, see the module docstring
            .populate_existing()
            .first()
        )
        if not student:
            raise StudentNotFound("Ученик не найден")
        return student

    def _response(self, student: Student) -> StudentResponse:
        from .service import AuthService  # lazy: service imports this module

        return AuthService(self.db)._build_student_response(student)

    # -- archive ------------------------------------------------------------------------------

    def archive(
        self, org_id: str, student_id: str, *, actor_id: str, actor_role: str, reason: Optional[str] = None,
        settle: Optional[Sequence[SettleItem]] = None, money: bool,
    ) -> ArchiveStudentResponse:
        """LOGIC-A (F9): ``settle`` - what to do with the money of each membership the archiving closes (``keep`` / ``writeoff`` / ``refund``),
        carried out in THIS transaction after the stays are closed; a refused settlement (403 / 422 / 409 ``BALANCE_CHANGED``) archives nobody."""
        from . import leave_effects
        from .leave_service import LeaveService, close_stay
        from .payments_service import PaymentError
        from .service import AuthService  # lazy: service imports this module

        student = self._lock_student(org_id, student_id)
        if student.status == ARCHIVED:
            self.db.rollback()
            raise ArchiveConflict("Ученик уже в архиве", code=STUDENT_ALREADY_ARCHIVED)

        memberships = (
            self.db.query(StudentGroup)
            .filter(StudentGroup.student_id == student.id, StudentGroup.is_active.is_(True))
            .order_by(StudentGroup.id)
            .with_for_update(key_share=True)  # FOR NO KEY UPDATE: an FK insert (a payment) does not wait
            .populate_existing()
            .all()
        )
        group_ids = [m.group_id for m in memberships]
        service = AuthService(self.db)
        try:
            LeaveService(self.db).require_money_right_for_balance(org_id, [m.id for m in memberships], money)      # Money-2 T11: the same rule and the same text as the leaving of one group
            # The groups last, in id order (as a transfer does): archiving and "start the lesson" exclude
            # each other, and a roster never changes under a lesson that is in progress.
            service._lock_groups_for_membership_change(org_id, group_ids)
            service._assert_no_open_attendance_for_groups(org_id, group_ids)
            lesson_not_marked.assert_marked(self.db, org_id, memberships)          # LEDGER-FREEZE Б3: a package is not closed while a lesson of the stay that began waits for its mark
        except ValueError as exc:
            self.db.rollback()
            raise ArchiveConflict(str(exc)) from exc
        except PaymentError:
            self.db.rollback()
            raise
        groups = {
            g.id: g for g in self.db.query(Group).filter(Group.id.in_(group_ids)).all()
        } if group_ids else {}

        # The archiving instant: every lock is held now (see the module docstring).
        now = _utcnow_naive()
        primary_group_id = student.group_id
        before_close = leave_effects.snapshot(self.db, org_id, memberships, ps.business_date(now), moment=now)      # Money-2 T3: read before the stays are closed
        for membership in memberships:
            close_stay(self.db, membership, now, actor_id, "archive")  # the open period ends with the membership (earlier ones stay), the individual price ends, pauses are cut
        settled: List[SettledOut] = []
        if settle:
            try:
                self.db.flush()
                settled = LeaveService(self.db).settle(org_id, memberships, settle, actor_id, actor_role, money=money, at=now)
            except PaymentError:
                self.db.rollback()
                raise
        cancelled_ids, in_progress_ids = self._cancel_open_invites(org_id, student.id, now)
        invites_cancelled, invites_in_progress = len(cancelled_ids), len(in_progress_ids)
        student.status = ARCHIVED
        student.group_id = None
        student.archived_at = now
        student.archive_reason = reason

        ordered = sorted(
            memberships,
            key=lambda m: (m.group_id != primary_group_id, m.joined_at or datetime.min, str(m.id)),
        )
        full_name = f"{student.last_name} {student.first_name}".strip()
        for membership in ordered:
            group = groups.get(membership.group_id)
            self.db.add(
                GroupAudit(
                    org_id=org_id,
                    group_id=membership.group_id,
                    actor_id=UUID(str(actor_id)),
                    actor_role=actor_role,
                    action=ACTION_ARCHIVED,
                    assigned_teacher_id=group.teacher_id if group else None,
                    snapshot={
                        "student_id": str(student.id),
                        "student_name": full_name,
                        "display_id": student.display_id,
                        "membership_id": str(membership.id),
                        "was_primary": membership.group_id == primary_group_id,
                        "joined_at": membership.joined_at.isoformat() if membership.joined_at else None,
                        "archived_at": now.isoformat(),
                        "reason": reason,
                        # the student's diagnostic links this archiving switched off / left running (all groups
                        # of one archiving list the same ids: it is one event)
                        "diagnostic_invites_cancelled": cancelled_ids,
                        "diagnostic_invites_in_progress": in_progress_ids,
                    },
                    created_at=now,
                )
            )
        from . import issued_check

        self.db.flush()
        issued_check.retire(self.db, org_id, [m.id for m in memberships], actor_id=actor_id, what="ученик отправлен в архив", source={"kind": "student_archive", "studentId": str(student.id)})          # Д-2а 2.4: the stays are closed - the records that stood on the money handed out do not act any more
        self.db.commit()
        logger.info(
            "student archived student=%s groups=%d invites_cancelled=%d invites_in_progress=%d actor=%s",
            student.id, len(memberships), invites_cancelled, invites_in_progress, actor_id,
        )
        base = self._response(student)
        return ArchiveStudentResponse(
            **base.model_dump(),
            closed_groups=[
                ClosedGroupOut(
                    group_id=str(m.group_id),
                    group_name=groups[m.group_id].name if m.group_id in groups else "—",
                )
                for m in ordered
            ],
            diagnostic_invites_cancelled=invites_cancelled,
            diagnostic_invites_in_progress=invites_in_progress,
            settled=settled,
            effects=[leave_effects.build([snap], kind="archive", money=money, done=True) for snap in leave_effects.after_settle(before_close, settled)],
            recalc=leave_effects.recalc_of(before_close, done=True) if money else None,
            others=leave_effects.others_of(before_close, money),
        )

    def _cancel_open_invites(self, org_id: str, student_id: UUID, now: datetime) -> tuple:
        """Switch off the student's unfinished diagnostic links; ``(cancelled_ids, left_in_progress_ids)`` (strings).

        One UPDATE with the status in its WHERE clause: an invite that a concurrent ``start`` just moved to
        ``in_progress`` (it holds the row lock; this UPDATE waits and re-reads the row) is left alone, and one
        that a concurrent ``confirm`` moved to ``confirmed`` is cancelled.  Runs in the archiving transaction.
        """
        cancelled = self.db.execute(
            update(DiagnosticInvite)
            .where(
                DiagnosticInvite.org_id == org_id,
                DiagnosticInvite.student_id == student_id,
                DiagnosticInvite.status.in_(INVITE_CANCELLABLE),
            )
            .values(status="cancelled", cancelled_at=now, cancel_reason=INVITE_CANCEL_REASON)
            .returning(DiagnosticInvite.id)
            .execution_options(synchronize_session=False)
        ).scalars().all()
        in_progress = (
            self.db.query(DiagnosticInvite.id)
            .filter(
                DiagnosticInvite.org_id == org_id,
                DiagnosticInvite.student_id == student_id,
                DiagnosticInvite.status == "in_progress",
            )
            .order_by(DiagnosticInvite.id)
            .all()
        )
        return sorted(str(i) for i in cancelled), [str(row[0]) for row in in_progress]

    # -- restore ------------------------------------------------------------------------------

    def _status_after_return(self, org_id: str, student: Student) -> str:
        """``active`` with a public ID (he was enrolled once); without one ``diagnosed`` only if a completed
        diagnostic exists, otherwise ``new`` (he never got further than the lobby)."""
        if student.display_id:
            return "active"
        has_result = (
            self.db.query(StudentDiagnosticResult.id)
            .filter(StudentDiagnosticResult.student_id == student.id, StudentDiagnosticResult.org_id == org_id)
            .first()
        )
        return "diagnosed" if has_result else "new"

    def _write_restored_audit(
        self,
        org_id: str,
        student: Student,
        group_id: str,
        teacher_id: Optional[UUID],
        membership_id: Optional[str],
        actor_id: str,
        actor_role: str,
    ) -> None:
        now = _utcnow_naive()
        self.db.add(
            GroupAudit(
                org_id=org_id,
                group_id=UUID(group_id),
                actor_id=UUID(str(actor_id)),
                actor_role=actor_role,
                action=ACTION_RESTORED,
                assigned_teacher_id=teacher_id,
                snapshot={
                    "student_id": str(student.id),
                    "student_name": f"{student.last_name} {student.first_name}".strip(),
                    "display_id": student.display_id,
                    "membership_id": membership_id,
                    "restored_at": now.isoformat(),
                },
                created_at=now,
            )
        )
        self.db.commit()

    def restore(
        self,
        org_id: str,
        student_id: str,
        *,
        actor_id: str,
        actor_role: str,
        group_ids: Optional[Sequence[UUID]] = None,
    ) -> RestoreStudentResponse:
        from .service import AuthService  # lazy: service imports this module

        student = self._lock_student(org_id, student_id)
        if student.status != ARCHIVED:
            self.db.rollback()
            raise ArchiveConflict("Ученик не в архиве", code=STUDENT_NOT_ARCHIVED)
        student.status = self._status_after_return(org_id, student)
        student.archived_at = None
        student.archive_reason = None
        student.group_id = None  # the invariant of the archive; the first group enrolled below becomes primary
        self.db.commit()  # the student is back; each group below is its own "add to a group" transaction

        service = AuthService(self.db)
        restored: List[ClosedGroupOut] = []
        skipped: List[SkippedGroupOut] = []
        warnings: List[Dict[str, str]] = []
        seen: set = set()
        for raw_group_id in group_ids or ():
            group_id = str(raw_group_id)
            if group_id in seen:
                continue
            seen.add(group_id)
            group = self.db.query(Group).filter(Group.id == group_id, Group.org_id == org_id).first()
            group_name = group.name if group else None
            teacher_id = group.teacher_id if group else None
            try:
                # "add", not "transfer": the groups are independent; the first one becomes primary.
                result = service.add_student_to_group(
                    org_id, group_id, str(student.id), mode="add", actor_id=actor_id, money_right=False       # a restore only adds: it moves no money (rule 123)
                )
            except ValueError as exc:  # full / archived / not found / a lesson is open: the rest goes on
                self.db.rollback()
                skipped.append(
                    SkippedGroupOut(
                        group_id=group_id, group_name=group_name, reason=skip_code(exc), message=str(exc)
                    )
                )
                continue
            except Exception as exc:  # noqa: BLE001  one broken group must not lose the groups already restored
                self.db.rollback()
                if isinstance(exc, OperationalError) and is_deadlock(exc):
                    # a lost lock race with another edit of this student: this group only
                    code, message = "busy", CONCURRENT_EDIT_MESSAGE
                elif getattr(exc, "code", None) == "LEAVE_UNDO_SINGLE_ONLY":          # Д-2а 2.6: archived and restored the same day over money handed out: the single road of the adding is the one that asks
                    code, message = exc.code, exc.message
                else:
                    logger.exception(
                        "restore: enrolling student=%s in group=%s failed actor=%s", student.id, group_id, actor_id
                    )
                    code, message = "refused", RESTORE_FAILED_MESSAGE
                skipped.append(
                    SkippedGroupOut(group_id=group_id, group_name=group_name, reason=code, message=message)
                )
                continue
            restored.append(ClosedGroupOut(group_id=group_id, group_name=group_name or "—"))
            for warning in result.get("warnings", []):
                warnings.append({"group_id": group_id, **warning})
            # The journal row of THIS group, right after its commit: a later group that fails cannot lose it.
            try:
                self._write_restored_audit(
                    org_id, student, group_id, teacher_id, result.get("membership_id"), actor_id, actor_role
                )
            except Exception:  # noqa: BLE001  the student IS in the group; a missing journal row is logged
                self.db.rollback()
                logger.exception(
                    "restore: journal row for student=%s group=%s failed actor=%s", student.id, group_id, actor_id
                )

        logger.info(
            "student restored student=%s groups=%d skipped=%d actor=%s",
            student.id, len(restored), len(skipped), actor_id,
        )
        base = self._response(student)
        return RestoreStudentResponse(
            **base.model_dump(), restored_groups=restored, skipped=skipped, warnings=warnings
        )
