"""W1 (27.10): THE cancellation of one lesson - one road for the lesson sheet, «Урока не было», the decision of a request, the bulk decision and a day off - and its undo.

Before this module four roads cancelled a lesson with four different traces (SPEC W1 S2).  Now every one of them ends in ``cancel_lesson``:

* the rules of the row: a lesson that is already cancelled / moved is refused (``ALREADY_CANCELLED`` / ``ALREADY_MOVED``, never a silent overwrite of the reason), a started
  lesson with marks or excuses is refused (``LESSON_HAS_MARKS``), the group is locked first (the same lock as the move: two cancels / a move and a cancel serialise,
  a lost race is a 409 ``LESSON_CHANGED``, never a 500);
* the kind: a lesson on a date that a LIVE day off of the centre holds is cancelled as ``holiday`` with ``day_off_id`` whoever cancels it and whatever the author chose (the
  day is a holiday: no deduction from the next payment); the answer carries the warning ``CANCELLED_AS_HOLIDAY``;
* the trace: the card of the student gets the note (a ``cancelled`` record of the journal «Замены», like a move: origin ``system``, the trigger says who - ``manager_cancel`` /
  ``teacher_cancel``), a request of a teacher that is waiting is decided by this very cancellation, a substitute set on the lesson is taken off (``assignment_cleared``,
  trigger ``cancel``).  A lesson cancelled by a DAY OFF has no record of its own: the day off is its journal and the note of the student (and «Отменить выходной» gives it back);
* the exams: checked BEFORE the locks (``Substitutions.exam_preflight``, fail-closed), released AFTER the commit and outside the locks (``exam_release``: this module only marks the
  cancelled row, the road asks exam-service once it has committed; a failure is retried by the next write to the group).

``restore_lesson`` is the undo (W1 S5): a future lesson that was cancelled comes back (the cancelled row is deleted - what it was is recorded first), the deduction of the
recalculation disappears by itself because it is a function of the cancelled rows.

The mixin lives in ``Substitutions`` (``lesson_substitutions.py``): it uses its locks, its exam saga, its system records.  Nothing here commits - the caller does."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence

from src.models.auth import GroupAudit

from . import business_clock as bc
from . import exam_release
from . import issued_check
from . import money_effects
from . import recalc_issued
from .closed_period import ClosedPeriods, lesson_teacher_ids, open_lessons_since
from .centre_policy import CentrePolicy
from .days_off import DaysOffService, HOLIDAY, UNCONFIRMED, lesson_reason_text
from .lesson_teachers import TeacherBook, _uuid, effective_teacher
from .models import AttendanceExcuse, Group, GroupAttendance, GroupAttendanceAudit, LessonSubstitutionRequest as Req, LessonTeacherAssignment, User
from .one_off_purpose import MAKEUP_EXISTS_TEXT, OneOffPurpose
from .ops_rules import OpsError, conflict, group_archived, hhmm_to_minutes, not_found, short_name
from .schemas import DEFAULT_CANCELLATION_KIND

MANAGER_CANCEL = "manager_cancel"                # ``trigger`` of the record a cancellation by an owner / admin made
TEACHER_CANCEL = "teacher_cancel"                # ... by a teacher («Урока не было» of a lesson that was never started)
MANAGER_RESTORE = "manager_restore"              # ... a lesson given back
TEACHER_WITHDRAW = "teacher_withdraw"            # ... a waiting cancellation taken back by the teacher who made it (LESSON-RULES С3)
RESTORED = "LESSON_RESTORED"                     # ``closed_reason`` of the record of a restore
KIND_CHANGED = "KIND_CHANGED"                    # ... of the record of a change of the kind of a cancellation (S17)
MANAGER_REASON_CHANGE = "manager_reason_change"        # ``trigger`` of the event
REASON_CHANGE_VIA = "reason_change"                      # ``decided_via`` of the record (the column is 20 characters)
EXAMS_NOT_RESTORED = "Экзамены, снятые с урока при его отмене, не вернутся — назначьте их заново"


def _dm(day: date) -> str:
    return day.strftime("%d.%m")


class LessonCancelMixin:
    """``cancel_lesson`` / ``restore_lesson`` of ``Substitutions``."""

    # ------------------------------------------------------------------------------------------------ cancel
    def cancel_lesson(self, org_id: Any, actor_id: Any, group_id: Any, lesson_id: str, day: date, *, reason: str, kind: str = DEFAULT_CANCELLATION_KIND,
                      by_manager: bool = True, allow_started: bool = False, day_off_id: Any = None, request: Optional[Req] = None, via: str = "request",
                      archived_ok: bool = False, archive: bool = False, money_right: bool) -> Dict[str, Any]:
        """Cancel the lesson of ``group_id`` on ``day``.  ``kind``: what the author chose (``centre`` | ``holiday``); a date of a live day off turns it into ``holiday``.
        ``archive``: the cancellation of a missed lesson by the ARCHIVING of the group (W1 R3 10): the same road (row, audit, substitute released) with the kind it always had (none: neutral for the
        money), no record of «Замены», no exam call (the archive releases the exams of the group itself).  ``archived_ok``: the missed lessons of an archived group are resolved (the group refuses every new row otherwise).  ``allow_started``: a lesson that was started (an administrator's cancellation from the lesson sheet) may be cancelled when nothing is marked on it.  ``day_off_id``: the day
        off that cancels (its own lessons only: never a started one).  ``request``: the request that this cancellation decides (the decision of the «Замены» page); without one a
        request of the lesson that is waiting is decided by it, and without any a ``cancelled`` record is made.  Caller commits; any refusal rolls everything back.
        ``money_right``: does the AUTHOR hold the money right (no default: a road that forgets it does not compile) - a PAST lesson (its start is behind the business clock, whether it has a journal row or not)
        cancelled by a role without it is written ``unconfirmed`` (LESSON-RULES: it waits for the owner and moves no account), unless the centre switched the confirmation off
        (``past_cancel_needs_confirmation``) or a live day off holds the date (a holiday wins).
        Returns ``{"version", "kind", "dayOffId", "warnings", "request"}``."""
        try:
            return self._cancel_locked(org_id, _uuid(actor_id), group_id, lesson_id, day, reason=reason, kind=kind, by_manager=by_manager, allow_started=allow_started,
                                       day_off_id=day_off_id, request=request, via=via, archived_ok=archived_ok, archive=archive, money_right=money_right)
        except BaseException:
            self.db.rollback()
            raise

    def _cancel_locked(self, org_id: Any, actor: Optional[Any], group_id: Any, lesson_id: str, day: date, *, reason: str, kind: str, by_manager: bool, allow_started: bool,
                       day_off_id: Any, request: Optional[Req], via: str, archived_ok: bool, archive: bool, money_right: bool) -> Dict[str, Any]:
        iso = day.isoformat()
        by_day_off = day_off_id is not None             # a DAY OFF cancels this lesson (not a hand cancellation on a date a day off holds): the substitute it takes off is marked with it (#157 A4)
        group = self._group_locked(org_id, _uuid(group_id))
        if group is None:
            raise not_found("GROUP_NOT_FOUND", "Группа не найдена")
        row = (self.db.query(GroupAttendance).filter(GroupAttendance.group_id == group.id, GroupAttendance.lesson_id == lesson_id, GroupAttendance.lesson_date == iso)
               .with_for_update().first())
        if row is None and group.status != "active" and not archived_ok:
            raise group_archived()
        self._refuse_cancel(group, row, day, allow_started=allow_started, day_off_id=day_off_id)
        ref, occ = self._lesson_ref(group, lesson_id, day)
        warnings: List[Dict[str, str]] = []
        kind, day_off_id, converted = (None, None, None) if archive else self._kind_for(org_id, day, kind, day_off_id)
        nobody = row is not None and not row.roster_snapshot and not row.records          # a started lesson with NOBODY in its roster (O6): no student, no money - nothing to confirm
        if kind != HOLIDAY and not archive and not money_right and not nobody and ref.starts_at <= self.now() and CentrePolicy.of(self.db, org_id).past_cancel_needs_confirmation:
            kind = UNCONFIRMED                  # LESSON-RULES: whoever has no right to the money does not decide it for a lesson that has begun - the owner confirms («по вине центра» / «праздник») or gives the lesson back
        if converted is not None:
            warnings.append({"code": "CANCELLED_AS_HOLIDAY", "message": (f"{_dm(day)} — выходной день центра ({converted}): урок отменён как «выходной», ученикам перерасчёта не будет" if money_right
                                                                          else f"{_dm(day)} — выходной день центра ({converted})")})          # DAYOFF-2А С6: the words about the money of the students only for a role that holds the right to it
        record = None if archive else self._record_of(group, ref, request, reason, MANAGER_CANCEL if by_manager else TEACHER_CANCEL, actor, journal=day_off_id is None, row=row)
        if request is None and day_off_id is not None:       # a request that waits for a lesson of a DAY OFF is closed by it, with the day off in the event: «Отменить выходной» opens it again (Д28)
            waiting = next((r for r in self._lesson_requests(group, lesson_id, iso) if r.status == "pending"), None)
            if waiting is not None:
                self.close(self.db.query(Req).filter(Req.id == waiting.id).with_for_update().populate_existing().first(), "LESSON_CANCELLED", actor_id=actor,
                           trigger="day_off", group=group, extra={"dayOffId": str(day_off_id)})
            record = None
        if not archive:
            self._exam_check(ref, reason)
        if row is None:
            row = self._cancelled_row(group, ref, actor, reason, {"cancellation_kind": kind}, kind=kind, day_off_id=day_off_id, request=request)
        else:
            self._cancel_started_row(group, ref, row, actor, reason, kind)
        if kind != UNCONFIRMED:          # #154: a cancelled make-up frees the lesson it made up for (the deduction comes back by itself); a WAITING cancellation moves nothing - it frees it when the kind is confirmed (C12.1)
            OneOffPurpose(self.svc).release(group, lesson_id)
        # LESSON-RULES FIX4 А2: the lesson whose start has come was TAUGHT by whoever stands on it (a substitute included) - a mistaken «урока не было» does not take it from him (the return of the lesson goes
        # back to him: ``_restore_locked`` reads the assignment); the cancelled lesson pays nobody either way.  The lesson that is still to come loses its substitute, as the lesson is gone; one rule, no exception (the archive of a group included - FIX5 В2)
        released = None if ref.starts_at <= self.now() else self._release_substitute(group, ref, actor, "cancel", {"dayOffId": str(day_off_id)} if by_day_off else None)
        if released:
            warnings.append({"code": "SUBSTITUTE_RELEASED", "message": f"Замена снята: {released}"})
        if not archive:
            exam_release.mark(row)          # Wave B P4 (SV-15): exam-service is asked AFTER the commit and outside the lock (``exam_release.release_pending`` of the road)
        if record is None and day_off_id is None and not archive:        # a group without a teacher: no record of «Замены» (nobody to attribute it to) - the author stays in the history of the group
            self.db.add(GroupAudit(org_id=group.org_id, group_id=group.id, actor_id=actor, actor_role="admin" if by_manager else "teacher", action="lesson_cancelled",
                                   assigned_teacher_id=None, created_at=bc.utc_now(),
                                   snapshot={"lessonId": lesson_id, "lessonDate": iso, "cancellationKind": kind, "reason": reason, "version": row.version}))
        if record is not None:
            self._finish(record, "cancelled", actor, reason, via)
            self.event(record, "cancelled", actor, {"reason": reason, "version": row.version, "cancellationKind": kind})
        if kind != UNCONFIRMED and day_off_id is None and not archive:          # Д-2а 2.4: a cancelled lesson lowers what the account owes - the records that stood on it do not act any more (a day off does it once after its cycle)
            self.db.flush()
            issued_check.retire(self.db, org_id, groups=[group.id], actor_id=actor, what=f"урок {day.strftime('%d.%m')} отменён", source={"kind": "lesson_cancel", "groupId": str(group.id), "lessonId": lesson_id, "lessonDate": iso})
        return {"version": row.version, "kind": kind, "dayOffId": day_off_id, "warnings": warnings, "request": record}

    def day_off_row_of_new_lesson(self, group: Group, lesson_id: str, day: date, actor_id: Any, day_off: Any) -> GroupAttendance:
        """The row ``holiday`` of a lesson that has JUST appeared in the schedule (the move of the start of the lessons) on a live day off of the centre - written in the transaction of the move, the way ``cancel_lesson``
        writes the day off's own lessons.  The lesson did not exist a moment ago: it has no exam, no substitute, no request, so nothing is asked of anybody and nothing is released."""
        ref, _occ = self._lesson_ref(group, lesson_id, day)
        return self._cancelled_row(group, ref, _uuid(actor_id), lesson_reason_text(day_off.reason), {"cancellation_kind": HOLIDAY, "day_off_id": str(day_off.id)}, kind=HOLIDAY, day_off_id=day_off.id)

    def _refuse_cancel(self, group: Group, row: Optional[GroupAttendance], day: date, *, allow_started: bool, day_off_id: Any) -> None:
        """What the journal row of the lesson says against a cancellation (the one place of these refusals)."""
        if row is None:
            return
        if row.status == "cancelled":
            moved = (self.db.query(Req).filter(Req.group_id == group.id, Req.lesson_id == row.lesson_id, Req.lesson_date == row.lesson_date, Req.status == "rescheduled")
                     .order_by(Req.created_at.desc()).first())
            if moved is not None:
                where = f" на {_dm(date.fromisoformat(moved.moved_to_date))}" if moved.moved_to_date else ""
                raise conflict("ALREADY_MOVED", f"Урок уже перенесён{where}: отменить его нельзя. Отмените урок на новой дате")
            raise conflict("ALREADY_CANCELLED", "Урок уже отменён")
        if row.status == "completed" or not allow_started or day_off_id is not None:
            raise conflict("LESSON_ALREADY_STARTED", "Урок уже начат или проведён: отменить его нельзя" if row.status != "completed" else "Урок уже проведён: отменить его нельзя")
        if row.records or self.db.query(AttendanceExcuse.id).filter(AttendanceExcuse.attendance_id == row.id).first() is not None:
            raise conflict("LESSON_HAS_MARKS", "У урока есть отметки посещаемости или справки. Сначала снимите отметки")

    def _kind_for(self, org_id: Any, day: date, kind: str, day_off_id: Any):
        """``(kind, day_off_id, reason of the day off when the author's kind was changed)``: the day off that holds the date wins over what the author chose."""
        if day_off_id is not None:
            return HOLIDAY, day_off_id, None
        live = DaysOffService(self.svc).live_for_date(org_id, day)
        if live is None:
            return kind, None, None
        return HOLIDAY, live.id, (live.reason if kind != HOLIDAY else None)

    def _record_of(self, group: Group, ref: Any, request: Optional[Req], reason: str, trigger: str, actor: Any, *, journal: bool, row: Optional[GroupAttendance] = None) -> Optional[Req]:
        """The record of the journal that this cancellation decides: the request it was asked for, a request of the lesson that is waiting, else a new system record of the
        main teacher of the lesson - none when the group has no teacher (nobody to attribute it to) or ``journal`` is false (a DAY OFF is the journal of its own lessons and the
        note of the student; a request that waits for such a lesson is closed by the day off itself, ``_cancel_locked``)."""
        if request is not None:
            return request
        reqs = self._lesson_requests(group, ref.lesson_id, ref.lesson_date)
        pending = next((r for r in reqs if r.status == "pending"), None)
        if pending is not None and journal:
            return self.db.query(Req).filter(Req.id == pending.id).with_for_update().populate_existing().first()
        main = self._author_of(group, ref, row)
        if main is None or not journal:
            return None
        return self._system_request(group, ref, main, None, trigger, actor, reqs[0] if reqs else None)

    def _author_of(self, group: Group, ref: Any, row: Optional[GroupAttendance] = None) -> Optional[Any]:
        """LESSON-RULES FIX5 В1: whose record of «Замены» a cancellation / a return / a change of kind is: of the teacher who LEADS the lesson - for a lesson whose start has come, the one who stands on it
        (a substitute included, he taught it) by the common rule ``effective_teacher``: the teacher frozen in its journal row first (an administrator who wrote «провёл Б» put him there), else the assignment; for a lesson that is still to come, the teacher of the group (the substitute is released with the cancellation)."""
        book = TeacherBook(self.db)
        end = hhmm_to_minutes(ref.end_time)
        if ref.starts_at <= self.now():
            return effective_teacher(row, book.resolve(group, ref.lesson_id, ref.lesson_date, end))
        return book.default_teacher(group, ref.lesson_date, end)

    def _cancel_started_row(self, group: Group, ref: Any, row: GroupAttendance, actor: Any, reason: str, kind: str) -> None:
        """A lesson that was started and has no marks: the row becomes ``cancelled`` (the lesson sheet of an administrator)."""
        before = row.status
        reconciled = (self.db.query(GroupAttendanceAudit.id).filter(GroupAttendanceAudit.attendance_id == row.id, GroupAttendanceAudit.action == "reconciliation_started").first()
                      is not None)
        row.status, row.records, row.completed_at = "cancelled", {}, None
        row.cancellation_reason, row.cancellation_kind, row.marked_by = reason, kind, actor
        row.version = int(row.version or 1) + 1
        self.db.add(GroupAttendanceAudit(attendance_id=row.id, org_id=group.org_id, group_id=group.id, actor_id=actor, action="reconciliation_cancelled" if reconciled else "cancelled",
                                         before_status=before, after_status="cancelled", before_records={}, after_records={}, cancellation_reason=reason,
                                         details={"cancellation_kind": kind}))
        self.db.flush()

    def _release_substitute(self, group: Group, ref: Any, actor: Any, trigger: str, extra: Optional[Dict[str, Any]] = None) -> Optional[str]:
        """The lesson is gone (cancelled / moved): the substitute assigned to it is released (no «Замена» for a lesson that will not happen).  Returns his name."""
        asg = (self.db.query(LessonTeacherAssignment).filter(LessonTeacherAssignment.group_id == group.id, LessonTeacherAssignment.lesson_id == ref.lesson_id,
                                                              LessonTeacherAssignment.lesson_date == ref.lesson_date, LessonTeacherAssignment.cancelled_at.is_(None)).first())
        if asg is None:
            return None
        who = short_name(self.db.query(User).filter(User.id == asg.teacher_id).first())
        self.teachers.cancel_assignment(asg, actor, group=group, reason="Урок отменён или перенесён: замена снята", trigger=trigger, extra=extra)
        return who or "преподаватель"

    # ------------------------------------------------------------------------------------------------ restore
    def restore_lesson(self, org_id: Any, actor_id: Any, actor_role: str, group_id: Any, lesson_id: str, day: date, reason: str, *, money_right: bool = False, dry_run: bool = False,
                       expected_kind: Optional[str] = None, as_teacher: bool = False, confirm_debts: Optional[Sequence[Any]] = None) -> Dict[str, Any]:
        """W1 S5: «Вернуть отменённый урок» (owner / admin, a lesson that has not started, with a reason).  Refused: a lesson that is not cancelled, a MOVED original (cancel the
        copy instead), a lesson that has started, a date that a live day off holds (cancel the day off), a lesson the schedule no longer has, a teacher who is busy meanwhile.
        What was cancelled is recorded (the group audit + the record of the journal «Замены») BEFORE the row is deleted; the deduction of the recalculation is gone with the row.
        Money-1 A2: a lesson that has ALREADY begun (a mistaken «Урока не было») goes back to «Требует разбора» the same way - for the owner / an administrator with the payments right (``money_right``),
        in an open month of the lesson's teacher; the answer says ``returnedToReview`` and carries ``moneyEffects``."""
        actor = _uuid(actor_id)
        try:
            with recalc_issued.deadlock_as_409(self.db):
                out = self._restore_locked(org_id, actor, actor_role, group_id, lesson_id, day, reason, money_right, dry_run, expected_kind, as_teacher, confirm_debts)
            if dry_run:                                      # R3 #23: the confirmation before the return - everything above is thrown away, the answer says what it WOULD do
                self.db.rollback()
                out["dryRun"] = True
                return out
            self.db.commit()
            return out
        except BaseException:
            self.db.rollback()
            raise

    def _restore_locked(self, org_id: Any, actor: Any, actor_role: str, group_id: Any, lesson_id: str, day: date, reason: str, money_right: bool = False, dry_run: bool = False,
                        expected_kind: Optional[str] = None, as_teacher: bool = False, confirm_debts: Optional[Sequence[Any]] = None) -> Dict[str, Any]:
        """The return of a cancelled lesson.  ``moneyEffects.text`` is ONE phrase (``money_effects.deduction_text``): the screen hides it when it shows the student rows, so no second sentence is appended here."""
        iso = day.isoformat()
        group = self._group_locked(org_id, _uuid(group_id))
        if group is None:
            raise not_found("GROUP_NOT_FOUND", "Группа не найдена")
        if group.status != "active":
            raise group_archived()
        row = (self.db.query(GroupAttendance).filter(GroupAttendance.group_id == group.id, GroupAttendance.lesson_id == lesson_id, GroupAttendance.lesson_date == iso)
               .with_for_update().first())
        if expected_kind is not None and (row is None or row.status != "cancelled" or row.cancellation_kind != expected_kind):
            from .cancellation_kind import already_decided          # LESSON-RULES: two owners - the second sees what the first did instead of undoing it silently

            raise already_decided(self.db, group, row, lesson_id, day)
        if row is None or row.status != "cancelled":
            raise conflict("RESTORE_NOT_CANCELLED", "Урок не отменён: возвращать нечего")
        if row.made_up_by:                                                            # #154: a make-up is appointed - the lesson would be held twice
            raise conflict("MAKEUP_EXISTS", MAKEUP_EXISTS_TEXT)
        moved = (self.db.query(Req).filter(Req.group_id == group.id, Req.lesson_id == lesson_id, Req.lesson_date == iso, Req.status == "rescheduled")
                 .order_by(Req.created_at.desc()).first())
        if moved is not None:
            where = f" на {_dm(date.fromisoformat(moved.moved_to_date))}" if moved.moved_to_date else ""
            raise conflict("RESTORE_MOVED", f"Урок перенесён{where}: чтобы вернуть его, отмените урок на новой дате и перенесите его обратно")
        try:
            ref, occ = self._lesson_ref(group, lesson_id, day)
        except OpsError as exc:                                   # the series was stopped / changed after the cancellation
            raise conflict("RESTORE_LESSON_GONE", "Этого урока уже нет в расписании группы: вернуть его нельзя") from exc
        past = ref.starts_at <= self.now()
        if past and not money_right and not as_teacher:
            raise conflict("RESTORE_PAST", "Урок уже должен был начаться, поэтому в расписание его не вернуть. Вернуть его на отметку («Вернуть на отметку») может владелец или администратор с доступом к деньгам")
        if past:        # Money-1 A2: a month the sheet of the teacher has closed is reopened first
            ClosedPeriods.of(self.db, group.org_id).assert_open(lesson_teacher_ids(self.db, group, lesson_id, iso, row), iso)
            if day < open_lessons_since(self.db, group.org_id, bc.business_today()):         # R3 #2: the lesson would come back to a list that does not reach so far
                raise conflict("RESTORE_BEFORE_START", "Этот урок был раньше начала учёта центра: вернуть его на отметку нельзя")
        removing = row.cancellation_kind == "centre"          # the deduction of this lesson goes with the row: money may have been handed out against it (DAYOFF-2А), whoever returns the lesson; the group-wide words about the deductions are this kind's only
        if not dry_run:
            recalc_issued.lock_memberships(self.db, group.id)          # Р2-1 / Д-2б 2.7: after the group and the row, before the world is measured, for a lesson of ANY kind (a make-up cancelled as a holiday, a lesson of a paid series: its return charges again); a refund of the family takes no lock this one would meet
        was = recalc_issued.centre_worlds(self.db, org_id, group.id, transfers=True) if removing else {}
        watch = issued_check.IssuedWatch(self.db, org_id, actor_id=actor, money_right=money_right, groups=[group.id], actor_role=actor_role, confirm=confirm_debts, words=recalc_issued.LESSON_WORDS,
                                         what=f"урок {day.strftime('%d.%m')}, урок возвращён", source={"kind": "lesson_restore", "groupId": str(group.id), "lessonId": lesson_id, "lessonDate": iso})          # Д-2а: ONE function of the lines for every road
        watch = watch.start(lock=False) if removing or watch.holds_money() else None          # Д-2б 2.7: any kind is watched, but only a group where somebody holds money handed out pays for it (two cheap queries, no account)
        days_off = DaysOffService(self.svc)
        held = days_off.live_for_date(org_id, day)
        why = f" ({held.reason})" if held is not None else ""
        if days_off.owned_by_live_day_off(row) and not past:          # DAYOFF-1: the cancellation is the LIVE day off's own - a lesson of the FUTURE goes back with the day off; FIX1 СФ13: a lesson that has begun goes back to the mark by the usual rules of a past return (its row is deleted below: no day off holds it, the day off stands for the rest)
            raise conflict("RESTORE_DAY_OFF", f"Дата — выходной день центра{why}: чтобы вернуть урок, отмените сам выходной")
        if held is not None and not past:                           # a cancellation of the centre's fault on a date of a day off: the lesson of the future is not put back into a day off; the past one goes to the mark by the usual rules
            raise conflict("RESTORE_DAY_OFF", f"Дата — выходной день центра{why}: вернуть урок можно после отмены выходного")
        slot_warnings = OneOffPurpose(self.svc).restore_slot(group, lesson_id, day, occ) if not past else []          # #154: the slot of a make-up / an additional lesson may be taken meanwhile: GROUP_BUSY / TEACHER_BUSY / STUDENT_BUSY (a lesson of the past takes no slot)
        if slot_warnings is None:
            self.svc._assert_teacher_time_is_available(group=group, lesson_id=lesson_id, occurrence_date=day, payload=occ)
        OneOffPurpose(self.svc).relink(group, lesson_id)             # #154: a cancelled make-up makes up for the same lesson again (409 ``RESTORE_MAKEUP_TARGET`` when that lesson changed meanwhile)
        names = {u.id: short_name(u) for u in self.db.query(User).filter(User.id.in_([i for i in (row.marked_by,) if i]))} if row.marked_by else {}
        trace = {"lessonId": lesson_id, "lessonDate": iso, "reason": reason, "cancellationKind": row.cancellation_kind, "cancellationReason": row.cancellation_reason,
                 "version": int(row.version or 1), "cancelledBy": names.get(row.marked_by), "cancelledAt": row.created_at.isoformat() if row.created_at else None}
        self.db.add(GroupAudit(org_id=group.org_id, group_id=group.id, actor_id=actor, actor_role=actor_role if actor_role in ("owner", "admin", "teacher") else "admin", action="lesson_restored",
                               assigned_teacher_id=group.teacher_id, snapshot=trace, created_at=bc.utc_now()))
        main = self._author_of(group, ref, row)
        reqs = self._lesson_requests(group, lesson_id, iso)
        cancelled = lesson_outcomes(list(reversed(reqs)), row.status)             # #157 A10: the record of THIS cancellation learns that the lesson is back (its chip stops being «Урок отменён»)
        if cancelled is not None and cancelled.status == "cancelled":
            self.event(cancelled, "lesson_restored", actor, {"reason": reason})
        if main is not None:
            trigger = TEACHER_WITHDRAW if as_teacher else MANAGER_RESTORE
            record = self._system_request(group, ref, main, reason, trigger, actor, reqs[0] if reqs else None)
            self._close_restored(record, actor, trace, trigger)
        self.db.flush()
        lost = DaysOffService(self.svc)._substitutes_not_restored([row], {group.id: group}, by_day_off=False)          # the substitute the cancellation took off does not come back (R3 12)
        self.db.delete(row)
        self.db.flush()
        now = recalc_issued.centre_worlds(self.db, org_id, group.id, transfers=True) if removing else {}
        gone = money_effects.by_name(money_effects.with_names(self.db, [{"studentId": sid, "amount": amount} for sid, amount in recalc_issued.changes(was, now, group.id)[1].items()]))
        issued = watch.measure() if watch is not None else None
        if issued is not None and dry_run and not money_right:
            watch.refuse_without_right()          # a role without the right is refused at the window too, without a number (Р2-2)
        if watch is not None and not dry_run:
            watch.settle()          # 409 with the fresh block when the list was not confirmed as it is NOW (the caller rolls everything back); the line of the journal; the records that do not act any more are taken back
        out = {"ok": True, "restored": True, "lessonId": lesson_id, "lessonDate": iso, "previousKind": trace["cancellationKind"], "examsNote": EXAMS_NOT_RESTORED,
               "warnings": [{"code": w.code, "message": w.message} for w in lost] + (slot_warnings or [])}
        if money_right and removing:
            out["deductions"] = gone                          # R3 #23: whose deduction for this cancelled lesson disappears and by how much (the money right only)
        if issued is not None and money_right:
            out["issued"] = issued                            # DAYOFF-2А С3: the block «выдано» (the money right only: a role without it was refused above)
        if past or dry_run:
            if past:
                out["returnedToReview"] = True
            out["moneyEffects"] = money_effects.lesson_block(self.db, org_id, students=[], probe=None, owner=actor_role == "owner", done=not dry_run)       # a lesson nobody held pays nobody: the sheets do not move
            if trace["cancellationKind"] == "centre" and (past or money_right):
                out["moneyEffects"]["text"] = money_effects.deduction_text(gone, done=not dry_run, past=bool(past))
        return out

    def withdraw_cancellation(self, org_id: Any, actor_id: Any, group_id: Any, lesson_id: str, day: date, expected_kind: Optional[str] = None, org_role: str = "teacher") -> Dict[str, Any]:
        """LESSON-RULES С3 / С11: the AUTHOR gives back HIS OWN cancellation while it WAITS (``unconfirmed``): the same return to the mark as the owner's «Урок был» (the right is this one case only), written as
        his (the group audit says his role, the trigger is ``teacher_withdraw``).  A teacher - inside the window of the centre; an administrator without the right of money - as long as it is not confirmed
        (``cancellation_kind.withdraw_refusal`` is the one rule, the flag ``canWithdraw`` reads the same).  After the decision, in an archived group, in a closed month, for a cancellation of somebody else:
        a refusal.  The answer carries no money."""
        from .cancellation_kind import already_decided, withdraw_refusal
        from .ops_rules import forbidden, is_too_old_for_teacher, lesson_too_old_text

        actor = _uuid(actor_id)
        try:
            group = self._group_locked(org_id, _uuid(group_id))
            if group is None:
                raise not_found("GROUP_NOT_FOUND", "Группа не найдена")
            if group.status != "active":
                raise group_archived()
            row = (self.db.query(GroupAttendance).filter(GroupAttendance.group_id == group.id, GroupAttendance.lesson_id == lesson_id, GroupAttendance.lesson_date == day.isoformat())
                   .with_for_update().first())
            if row is None or row.status != "cancelled" or row.cancellation_kind != "unconfirmed":
                raise already_decided(self.db, group, row, lesson_id, day)
            role = org_role if org_role in ("owner", "admin", "teacher") else "teacher"
            window = CentrePolicy.of(self.db, org_id).lesson_window_days
            refusal = withdraw_refusal(author=row.marked_by == actor, role=role, in_window=not is_too_old_for_teacher(day, bc.business_today(), window))
            if refusal == "NOT_YOUR_CANCELLATION":
                raise forbidden("NOT_YOUR_CANCELLATION", "Эту отмену оформили не вы: вернуть урок на отметку может владелец или администратор")
            if refusal == "LESSON_TOO_OLD":
                raise forbidden("LESSON_TOO_OLD", lesson_too_old_text(window), windowDays=window)
            out = self._restore_locked(org_id, actor, role, group_id, lesson_id, day, "Преподаватель отозвал отмену" if role == "teacher" else "Автор отмены отозвал её", False, False, expected_kind, True)
            self.db.commit()
            return {k: out[k] for k in ("ok", "restored", "lessonId", "lessonDate", "previousKind", "returnedToReview") if k in out}
        except BaseException:
            self.db.rollback()
            raise

    def record_kind_change(self, group: Group, lesson_id: str, day: date, actor: Any, before: str, after: str, reason: str, trigger: str = MANAGER_REASON_CHANGE, day_off_name: Optional[str] = None) -> None:
        """W1 S17 (Д10): «Изменить причину отмены» leaves a record in the journal «Замены» (``closed`` / ``KIND_CHANGED``, trigger ``manager_reason_change``: who, when, from what to what, why) -
        the deduction of the recalculation moves with it, so it must not be a silent edit.  A lesson that is no longer in the schedule or a group without a teacher: no record (the audit row of the
        cancellation has it).  The caller commits."""
        try:
            ref, _occ = self._lesson_ref(group, lesson_id, day)
        except OpsError:
            return
        row = (self.db.query(GroupAttendance).filter(GroupAttendance.group_id == group.id, GroupAttendance.lesson_id == lesson_id, GroupAttendance.lesson_date == ref.lesson_date).first())
        main = self._author_of(group, ref, row)
        if main is None:
            return
        reqs = self._lesson_requests(group, lesson_id, ref.lesson_date)
        record = self._system_request(group, ref, main, reason, trigger, actor, reqs[0] if reqs else None)
        now = self.now()
        record.status, record.closed_reason, record.decided_at, record.decided_via, record.decided_by, record.decision_note, record.updated_at = (
            "closed", KIND_CHANGED, now, REASON_CHANGE_VIA, actor, None, now)
        self.event(record, "closed", actor, {"closedReason": KIND_CHANGED, "trigger": trigger, "reason": reason, "cancellationKind": {"from": before, "to": after}, **({"dayOffName": day_off_name} if day_off_name else {})})

    def _close_restored(self, record: Req, actor: Any, trace: Dict[str, Any], trigger: str = MANAGER_RESTORE) -> None:
        """The record of a restore: ``closed`` / ``LESSON_RESTORED`` decided by the administrator (or by the teacher who withdraws his own cancellation), one ``closed`` event that carries what was cancelled."""
        now = self.now()
        record.status, record.closed_reason, record.decided_at, record.decided_via, record.decided_by, record.decision_note, record.updated_at = (
            "closed", RESTORED, now, trigger, actor, None, now)
        self.event(record, "closed", actor, {"closedReason": RESTORED, "trigger": trigger, "reason": trace["reason"], "previous": {k: trace[k] for k in (
            "cancellationKind", "cancellationReason", "version", "cancelledBy", "cancelledAt")}})


ROW_UNKNOWN = object()


def lesson_outcomes(reqs: List[Req], row_status: Any = ROW_UNKNOWN) -> Optional[Req]:
    """THE place that chooses «the last event of a lesson» (the journal, the schedule, the card of a student, the confirmation and the return read it): the record that says what became of the lesson - the
    newest of its ``rescheduled`` / ``cancelled`` records and its restore (a restore ends it: ``None``).  «Newest» is by the moment the record BECAME what it is (``decided_at``, else ``created_at``) and, at
    one instant, by the order the records were written (``reqs`` oldest first).  ``row_status``: the state of the journal row of the lesson NOW (``cancelled`` / ``completed`` / ``in_progress`` / ``None`` for
    no row) when the caller has it - the truth for a tie of the instants: a lesson whose row is cancelled is cancelled (the newest cancellation counts even when a restore carries the same instant), a lesson
    whose row is not cancelled has been given back (a ``cancelled`` record is no outcome)."""
    ordered = [r for _, r in sorted(enumerate(reqs), key=lambda p: (p[1].decided_at or p[1].created_at or datetime.min, p[0]))]
    last, newest_cancel = None, None
    for r in ordered:
        if r.status in ("rescheduled", "cancelled") or (r.status == "closed" and r.closed_reason == RESTORED):
            last = r
            if r.status != "closed":
                newest_cancel = r
    out = None if last is None or last.status == "closed" else last
    if row_status is ROW_UNKNOWN:
        return out
    if row_status == "cancelled":
        return out or newest_cancel
    return None if out is not None and out.status == "cancelled" else out
