"""Request / response models of the operations package (LOGIC-B, SPEC section 4: the frozen contract).

``schemas.py`` is not edited (mixed CRLF/LF, SPEC 0.5): every changed shape is a subclass here.  The router and the
service import these under the names they used before, so the code reads as before.
All new fields are additive; a dict key spelled in camelCase / snake_case is spelled exactly as in the SPEC.
"""
from __future__ import annotations

from datetime import date
from uuid import UUID
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer

from .import_service import (
    ImportCommitResponse,
    ImportCounts,
    ImportIssue,
    ImportPreviewResponse,
)
from .schemas import (
    CreateLessonRequest,
    CreateOneOffLessonRequest,
    GroupAttendanceResponse,
    EndRecurringLessonResponse,
    GroupResponse,
    InviteMemberRequest,
    OpenAttendanceActionResponse,
    ReviseRecurringLessonRequest,
    ScheduleLessonResponse,
    ScheduleOccurrenceResponse,
    SaveAttendanceRequest,
    StartAttendanceRequest,
    StudentCreateRequest,
    StudentResponse,
    TeacherDashboardSummaryResponse,
    AcceptInviteRequest,
)

# ------------------------------------------------------------------------------------------------ common


class OpsWarning(BaseModel):
    code: str
    message: str


class OpsErrorDetail(BaseModel):
    """``detail`` of every coded refusal; the extra keys depend on the code (``extra="allow"``)."""

    model_config = ConfigDict(extra="allow")
    code: str
    message: str


class OpsErrorResponse(BaseModel):
    detail: OpsErrorDetail


class TeacherConflict(BaseModel):
    """One overlap of a teacher's lessons (``TEACHER_BUSY.conflicts[]``)."""

    date: str
    startTime: str
    endTime: str
    groupId: str
    groupName: str
    withGroupName: str


class TeacherBusyDetail(OpsErrorDetail):
    conflicts: List[TeacherConflict] = Field(default_factory=list)
    total: int = 0


# ------------------------------------------------------------------------------------------- 4.1 schedule


class LessonTeacherInfo(BaseModel):
    teacherId: Optional[str] = None
    teacherName: Optional[str] = None
    isSubstitution: bool = False
    defaultTeacherId: Optional[str] = None
    defaultTeacherName: Optional[str] = None


class CreateLessonRequestB(CreateLessonRequest):
    """``room`` has no default (``null`` = "Кабинет не указан"); ``validFrom`` defaults to the business today."""

    room: Optional[str] = None
    validFrom: Optional[date] = None
    # LEDGER-FREEZE В1: what the centre decides about the NEW lessons of this series (those of a student whose period was agreed before the slot was written down): the owner and an administrator with the right of money choose,
    # the default is ``free`` / ``none``; the others send nothing (403 ``MONEY_RIGHT_REQUIRED`` when they do) and the series waits for the decision.  ``dryRun``: the probe - the block ``newLessons`` of the answer, nothing is written
    studentsDecision: Optional[str] = None        # free | paid
    payrollDecision: Optional[str] = None         # include | none
    dryRun: bool = False


class CreateOneOffLessonRequestB(CreateOneOffLessonRequest):
    room: Optional[str] = None
    # #154: what the lesson is for (checked by ``one_off_purpose.OneOffPurpose.check_request`` - the codes are coded 422s, not the schema's):
    purpose: Optional[str] = None                 # makeup | extra
    money: Optional[str] = None                   # extra: none | wait | paid (the role decides which)
    madeUpLessonId: Optional[str] = None          # makeup: the cancelled lesson it makes up for ...
    madeUpDate: Optional[date] = None             # ... and its date


class SeriesRevision(BaseModel):
    effectiveFrom: str
    reason: Optional[str] = None
    fields: List[str] = Field(default_factory=list)       # what this revision changes against the state before it: dayOfWeek | startTime | endTime | subject | room | format | color | topic


class SeriesRevisionsOut(BaseModel):
    """W1 (F6): what is already planned for a weekly lesson - the revisions dated AFTER ``after`` (default: today) and the date the series stops (null: it does not).  The edit dialog shows
    «С ДД.ММ у этого урока уже есть своё изменение» from this, not from a guess."""

    lessonId: str
    after: str
    revisions: List[SeriesRevision] = Field(default_factory=list)
    endsFrom: Optional[str] = None


class LaterRevision(BaseModel):
    """W1 S8: a revision of the series that was already planned for a LATER date and that the change was applied to as well."""

    effectiveFrom: str
    fields: List[str] = Field(default_factory=list)       # dayOfWeek | startTime | endTime | subject | room | format | color | topic


class ReviseRecurringLessonRequestB(ReviseRecurringLessonRequest):
    # W1 S8: a change of the day / the time takes the exams of the future dates back to drafts - only when the author confirmed it (409 ``EXAMS_NEED_CONFIRMATION`` lists them)
    releaseAffectedExams: bool = False


class NewLessonsBlock(BaseModel):
    """LEDGER-FREEZE В4: the block «новые уроки» of the probe and of the answer of a new weekly lesson: the lessons of the series that fall into the running periods of the students it touches (no block = nobody is touched)."""

    dates: List[str]                                 # ISO dates
    datesText: str                                   # the server's words: «ср 18.11, ср 25.11» / «ср 18.11 и ещё 3»
    students: int                                    # how many students are touched
    canDecide: bool                                  # the role may choose (the owner, an administrator with the right of money)
    unitPrice: Optional[int] = None                  # the price of one new lesson when it is the same for all (``null`` for a role without the money, and when it differs)
    pricePerStudent: bool = False                    # the price differs: «по цене месяца каждого ученика»
    studentsDefault: str = "free"
    payrollDefault: str = "none"
    headline: str = ""                               # Д5: T1: ONE title at any way of the centre: «Этим ученикам месяц уже начислен — новые уроки в него не вошли»
    sameDates: bool = True                           # Д5: the dates are the same for every student (when false the screen shows no list of dates)
    dayLine: str = ""                                # T1: «ср 18.11, ср 25.11 — 6 учеников» (the dates are the same) / «6 учеников — даты у них разные»
    calcText: Optional[str] = None                   # T1: the line of the calculation in the server's words, no introduction («2 урока × 100 000 = 200 000 сум с ученика»); null for a role without the money
    calcTextDay: Optional[str] = None                # T1: the same line with the weekday in front («ср: 2 урока × 100 000 = 200 000 сум с ученика»: the screen prints it when the window has several weekdays); the money roles only
    paidLabel: Optional[str] = None                  # Д16: the label of the tile «Платно — 100 000 за урок» («Платно» when the price differs); absent for a role without the money

    @model_serializer(mode="wrap")
    def _no_empty_money_lines(self, handler):
        """``calcText``, ``calcTextDay`` and ``paidLabel`` are ABSENT for a role without the money (no sum, no field)."""
        out = handler(self)
        for name in ("calcText", "calcTextDay", "paidLabel"):
            if out.get(name) is None:
                out.pop(name, None)
        return out


class ScheduleLessonResponseB(ScheduleLessonResponse):
    room: Optional[str] = None
    validFrom: Optional[str] = None
    warnings: List[OpsWarning] = Field(default_factory=list)
    newLessons: Optional[NewLessonsBlock] = None      # LEDGER-FREEZE В4
    dryRun: bool = False


class ScheduleLessonRevisedB(ScheduleLessonResponseB):
    """The answer of the revision of a weekly lesson (``PUT .../recurrence``) = the lesson as it is from the date + what the revision did besides (W1 S8)."""

    laterRevisions: List[LaterRevision] = Field(default_factory=list)
    releasedExamIds: List[str] = Field(default_factory=list)               # the exams that went back to drafts


class EndRecurringLessonResponseB(EndRecurringLessonResponse):
    # W1 S9: what stopping the series did to what hung on its lessons
    closedRequests: int = 0                  # waiting requests of teachers for lessons that are no more (closed ``LESSON_REMOVED``)
    releasedSubstitutes: int = 0             # substitutes assigned to lessons that are no more (taken off, in the journal «Замены»)
    removedCancellations: int = 0            # cancellations set in advance for dates after the stop (recorded in the schedule audit)


class ScheduleOccurrenceResponseB(ScheduleOccurrenceResponse):
    room: Optional[str] = None
    originalRoom: Optional[str] = None
    validFrom: Optional[str] = None
    warnings: List[OpsWarning] = Field(default_factory=list)
    teacherId: Optional[str] = None
    teacherName: Optional[str] = None
    isSubstitution: bool = False
    defaultTeacherId: Optional[str] = None
    defaultTeacherName: Optional[str] = None
    # LOGIC-B2 (additive): the pending request of the lesson (manager and the requester only) and what happened to a cancelled original (no reasons)
    replacedBy: Optional[Dict[str, Any]] = None            # W1 F10: {id, name} of the teacher who substitutes this lesson - set only in the schedule of its MAIN teacher (he sees «Замена: <имя>»)
    createdBy: Optional[Dict[str, Any]] = None             # W1: {id, name, role} - who added a ONE-OFF lesson (null for a lesson of a series); visibility only
    substitutionRequest: Optional[Dict[str, Any]] = None
    substitutionOutcome: Optional[Dict[str, Any]] = None
    movedFrom: Optional[Dict[str, Any]] = None             # #124: the slot of the original, on the new lesson that a move created
    # #154: what a one-off lesson is for and the state of its money (``one_off_purpose.OneOffPurpose.marks``: the mask is there)
    purpose: Optional[str] = None                          # makeup | extra | moved; null - a lesson of the schedule
    purposeLabel: Optional[str] = None                     # «Отработка за пн 03.11» / «Дополнительный»
    madeUpFor: Optional[Dict[str, Any]] = None             # makeup: {lessonId, date} of the cancelled lesson
    madeUpBy: Optional[Dict[str, Any]] = None              # a cancelled lesson that has a make-up: {lessonId, date, startTime, endTime, label}
    money: Optional[str] = None                            # none | wait | paid (owner / admin; a teacher only for his own lesson; never a student)
    moneyLabel: Optional[str] = None
    # LESSON-RULES С10.1: the window marks of the lesson for the VIEWER (``lesson_window.WindowMarks``: the same function as the refusals of the roads)
    canActSelf: Optional[bool] = None                      # the viewer may act on the lesson himself: a manager always; a teacher - his own lesson inside the window of the centre
    monthClosed: Optional[bool] = None                     # the month of the lesson of its teacher is closed (a saved sheet): nobody acts, the owner reopens it
    windowDays: Optional[int] = None                       # the window of the centre in days
    # C13.4 / C13.6 (``lesson_window.WaitingMarks``): a cancellation of the lesson that WAITS for the owner - who reported it and may the viewer give it back (the rule of the road ``withdraw-cancellation``)
    waiting: Optional[bool] = None
    reportedBy: Optional[str] = None
    reportedByRole: Optional[str] = None                   # ``teacher`` | ``admin``
    canWithdraw: Optional[bool] = None


# -------------------------------------------------------------------------------- 4.2 journal and marks


class AttendanceUpdatedBy(BaseModel):
    id: Optional[str] = None
    name: Optional[str] = None


class GroupAttendanceResponseB(GroupAttendanceResponse):
    # {"<date>_<lessonId>": version}
    versions: Dict[str, int] = Field(default_factory=dict)
    # {"<date>_<lessonId>": who teaches that occurrence}
    lessonTeachers: Dict[str, LessonTeacherInfo] = Field(default_factory=dict)
    # LOGIC-B2 (additive): {"<date>_<lessonId>": {id, status, reasonCode, teacherName}} for the manager / the requester; ``lessonRoster`` only for a substitute
    substitutionRequests: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    lessonRoster: Optional[List[Dict[str, Any]]] = None


class SaveAttendanceRequestB(SaveAttendanceRequest):
    expectedVersion: Optional[int] = Field(None, ge=1)
    acknowledgeLiveExam: bool = False
    confirmNobodyCame: Optional[bool] = None       # Money-1 A6 / R3 #8: absent (an older screen) = the old behaviour; ``false`` = the screen asks: completing a lesson where nobody is «Был» / «Опоздал» is 409 ``NOBODY_CAME`` until it sends ``true``


class ReconcileRequestB(StartAttendanceRequest):
    """Money-1 A6: «Оформить проведённый урок» may name who actually taught it (default: the planned teacher); the money right only."""

    taughtBy: Optional[UUID] = None                # R3 n6: an id, not any text (a text that is not an id is refused by the type; an id that is not a teacher of the centre - 422 ``TARGET_NOT_TEACHER``)


class ExamSyncOut(BaseModel):
    released: List[str] = Field(default_factory=list)
    leftRunning: List[str] = Field(default_factory=list)
    warning: Optional[str] = None


class StartAttendanceOut(BaseModel):
    ok: bool = True
    started: bool = True
    version: int


class ReconcileOut(BaseModel):
    ok: bool = True
    reconciled: bool = True
    version: int


class CancelWarning(BaseModel):
    """W1 S2: what the cancellation did besides cancelling - ``CANCELLED_AS_HOLIDAY`` (the date is under a day off of the centre: no deduction), ``SUBSTITUTE_RELEASED``."""

    code: str
    message: str


class ReconcileCancelOut(BaseModel):
    ok: bool = True
    cancelled: bool = True
    version: int
    warnings: List[CancelWarning] = Field(default_factory=list)
    # Money-1 («Урока не было» with a preview): ``?dry_run=true`` writes nothing and says what the cancellation does to money, ``dryRun`` repeats it; a real call of an owner / an administrator carries the same
    # block after the action.  ``moneyEffects`` = ``{"students", "payroll", "text", "dryRun", "deductions"}`` (``payroll``: the sheets of the teachers «было -> станет» for the owner, the month and its state
    # for an administrator); ``deductions`` = ``[{studentId, name, amount}]`` - who gets a recalculation and how much (the money right only; empty when the setting is off or the kind is «Праздник, выходной»).
    dryRun: bool = False
    deductions: Optional[List[Dict[str, Any]]] = Field(None, exclude_if=lambda v: v is None)
    moneyEffects: Optional[Dict[str, Any]] = Field(None, exclude_if=lambda v: v is None)
    waiting: Optional[bool] = Field(None, exclude_if=lambda v: v is None)           # LESSON-RULES С10: true - the cancellation of a teacher WAITS for the owner (the road said it, the model cut it before); ``consequence`` is then the mock's sentence
    consequence: Optional[str] = Field(None, exclude_if=lambda v: v is None)       # Г-16: «Ученикам зачтётся по 46 000 сум» / «На оплату не влияет» - for everybody, in the preview and after the call


class SaveAttendanceOut(BaseModel):
    ok: bool = True
    saved: bool = True
    version: int
    examSync: Optional[ExamSyncOut] = None
    warnings: List[CancelWarning] = Field(default_factory=list)       # W1 S2: only a cancellation has any
    waiting: Optional[bool] = Field(None, exclude_if=lambda v: v is None)          # C13.2: true - the cancellation WAITS for the owner (a role without the right of money cancelled a past lesson); only a cancellation says it
    consequence: Optional[str] = Field(None, exclude_if=lambda v: v is None)       # the words of it (what the students and the teacher get until it is decided)
    moneyEffects: Optional[Dict[str, Any]] = Field(None, exclude_if=lambda v: v is None)       # Money-1 A3: a correction of a held lesson says what it did to money (``money_effects.build``); absent otherwise


class AttendanceConflictDetail(OpsErrorDetail):
    currentVersion: int
    updatedBy: AttendanceUpdatedBy
    updatedAt: Optional[str] = None
    records: Dict[str, str] = Field(default_factory=dict)


class LessonTeacherChangedDetail(OpsErrorDetail):
    currentTeacherId: Optional[str] = None
    teacher_name: Optional[str] = None


class LiveExamItem(BaseModel):
    examId: str
    title: str
    status: Literal["active", "lobby", "print_ready"]
    remainingSeconds: Optional[int] = None
    waitingCount: int = 0


class LiveExamDetail(OpsErrorDetail):
    exams: List[LiveExamItem] = Field(default_factory=list)


class OpenAttendanceActionResponseB(OpenAttendanceActionResponse):
    version: Optional[int] = None
    requiresAdmin: bool = False
    ageDays: int = 0
    windowDays: int = 7              # LESSON-RULES: the window of the centre in days (the screen says «Урок старше N дн.» with this number, it keeps no copy of it)
    isSubstitution: bool = False
    periodClosed: bool = False       # R3 #2: only where the caller asked for closed months (the payroll sheet): the month of the teacher is saved, the lesson waits for the reopening


class OpenActionsMonth(BaseModel):
    """R3 #2: the unresolved lessons of ONE month (oldest months first on the screen)."""

    month: str                       # YYYY-MM
    title: str                       # «Сентябрь 2026»
    count: int
    missed: int                      # never started
    inProgress: int                  # started and not finished
    items: List[OpenAttendanceActionResponseB]


class OpenActionsByMonth(BaseModel):
    total: int
    since: str                       # the day the list starts from (the accounting start of the centre, never later than the start of last month)
    months: List[OpenActionsMonth]


class GroupResponseB(GroupResponse):
    archivedAt: Optional[str] = None
    archiveReason: Optional[str] = None
    # "My groups" of a teacher: the group is shown only because of a substitution
    substitution: bool = False


class GroupRestoredB(GroupResponseB):
    """The answer of «Вернуть из архива»: the group + what its return met (W1 R3 11): ``DAY_OFF_NOT_APPLIED`` - a live day off of the centre could not be applied to its lessons (the day off is
    marked ``incomplete``: «Продолжить» finishes it); ``DAY_OFF_NOT_CANCELLED`` - a lesson that stays (started, exam)."""

    warnings: List[OpsWarning] = Field(default_factory=list)


class TeacherDashboardSummaryResponseB(TeacherDashboardSummaryResponse):
    groups: List[GroupResponseB] = Field(default_factory=list)
    todayLessons: List[ScheduleOccurrenceResponseB] = Field(default_factory=list)
    scheduleWindow: List[ScheduleOccurrenceResponseB] = Field(default_factory=list)
    openAttendanceActions: List[OpenAttendanceActionResponseB] = Field(default_factory=list)


# -------------------------------------------------------------------------------------- 4.3 lesson teacher


class LessonTeacherPut(BaseModel):
    lessonDate: date
    lessonId: str = Field(..., min_length=1, max_length=100)
    teacherId: Optional[str] = None  # null = take the substitution off
    reason: str = Field(..., min_length=3, max_length=300)
    expectedTeacherId: Optional[str] = None


class LessonTeacherPayrollSheet(BaseModel):
    """LESSONS 45: the owner gets ``sheet_id`` / ``teacher_id`` / ``status`` (the payout state); the administrator only ``month`` - the fields he does not get are absent, not null."""

    sheet_id: Optional[str] = None
    teacher_id: Optional[str] = None
    month: str
    status: Optional[str] = None

    @model_serializer(mode="wrap")
    def _drop_hidden(self, handler):
        return {k: v for k, v in handler(self).items() if v is not None}


class LessonTeacherOut(BaseModel):
    groupId: str
    lessonId: str
    lessonDate: str
    teacherId: Optional[str] = None
    teacherName: Optional[str] = None
    isSubstitution: bool = False
    defaultTeacherId: Optional[str] = None
    defaultTeacherName: Optional[str] = None
    attendanceUpdated: bool = False
    version: Optional[int] = None
    payrollSheetsAffected: List[LessonTeacherPayrollSheet] = Field(default_factory=list)
    requestClosed: Optional[Dict[str, Any]] = None  # LOGIC-B2: the pending substitution request this assignment decided


class BusyWith(BaseModel):
    groupName: str
    startTime: str
    endTime: str


class LessonTeacherCandidate(BaseModel):
    teacherId: str
    name: str
    orgRole: str = "teacher"
    substitutePayEstimate: Optional[int] = None          # W1: an ESTIMATE (UZS) of what this lesson would pay him: the engine of the payroll on the roster of the lesson; null + the reason below
    substitutePayEstimateReason: Optional[str] = None    # ``RATE_MISSING`` | ``NO_STUDENTS`` when there is no estimate
    rateMissing: Optional[bool] = None   # W1 (F5): no payroll rate for the type of this group in the month of the lesson (a yes / no; the owner alone sees the rates)
    busy: bool = False
    busyWith: Optional[BusyWith] = None


class LessonTeacherCandidatesOut(BaseModel):
    lessonId: str
    lessonDate: str
    startTime: str
    endTime: str
    currentTeacherId: Optional[str] = None
    defaultTeacherId: Optional[str] = None
    candidates: List[LessonTeacherCandidate] = Field(default_factory=list)


# ------------------------------------------------------------------------------------------ 4.4 group archive


class ArchiveBlocker(BaseModel):
    code: Literal["ACTIVE_STUDENTS", "OPEN_LESSON", "MISSED_LESSONS", "LIVE_EXAMS", "OPEN_BALANCES"]
    count: int
    students: Optional[List[Dict[str, Any]]] = None
    lessons: Optional[List[Dict[str, Any]]] = None
    exams: Optional[List[Dict[str, Any]]] = None
    balances: Optional[List[Dict[str, Any]]] = None       # Money-2 T12: OPEN_BALANCES - who still has a debt / an advance in the group and what can be done (sums only with the money right)
    texts: Optional[List[str]] = None             # PAY-DUE: OPEN_BALANCES - what the archive does to the unpaid sums (leavers with a debt; students for whom it is the last group), by the facts of the window
    cancelConsequence: Optional[str] = None       # Money-1 A6 (П8): MISSED_LESSONS - what «Отменить их при архивации» does to money (said before the confirmation)


class ArchiveAutoAction(BaseModel):
    code: Literal["RELEASE_EXAMS", "STOP_FUTURE_LESSONS"]
    count: int


class ArchiveImpactOut(BaseModel):
    groupId: str
    groupName: str
    status: str
    canArchive: bool
    examService: Literal["ok", "unavailable"] = "ok"
    blockers: List[ArchiveBlocker] = Field(default_factory=list)
    autoActions: List[ArchiveAutoAction] = Field(default_factory=list)
    warnings: List[Dict[str, Any]] = Field(default_factory=list)
    # Legacy: a group archived before the operation existed that still holds students.
    legacyStudentsLeft: int = 0


class ArchiveGroupRequest(BaseModel):
    reason: Optional[str] = Field(None, max_length=300)
    missedLessonsAction: Optional[Literal["cancel"]] = None

    @field_validator("reason")
    @classmethod
    def _strip(cls, value):
        value = (value or "").strip()
        return value or None


class ArchiveGroupOut(GroupResponseB):
    releasedExamIds: List[str] = Field(default_factory=list)
    cancelledMissedLessons: int = 0
    closedSubstitutionRequests: int = 0  # LOGIC-B2
    # exam-service did not confirm the release at archive time: the group IS archived, the release is retried (durable marker)
    examReleasePending: bool = False


class RestoreGroupRequest(BaseModel):
    teacherId: Optional[str] = None


class GroupArchiveBlockedDetail(OpsErrorDetail):
    blockers: List[ArchiveBlocker] = Field(default_factory=list)


class TeacherInactiveDetail(OpsErrorDetail):
    teacherName: Optional[str] = None


# ------------------------------------------------------------------------------------------- 4.5 staff


class MemberOut(BaseModel):
    """``GET /org/members`` item: the user's own fields (``User.to_dict``) + the membership."""

    model_config = ConfigDict(extra="allow")
    id: str
    email: str
    first_name: str
    last_name: str
    full_name: Optional[str] = None
    role: Optional[str] = None
    org_role: str
    member_id: str
    is_active: bool = True
    removed_at: Optional[str] = None


class RemovalGroup(BaseModel):
    id: str
    name: str
    status: str = "active"          # ``archived`` only in the impact of a change of the role (``?intent=role_change``)
    studentCount: int = 0
    nextLesson: Optional[Dict[str, str]] = None


class RemovalLesson(BaseModel):
    groupId: str
    groupName: str
    lessonDate: str
    lessonId: str


class CountOut(BaseModel):
    count: int = 0


class RemovalPayroll(BaseModel):
    """Money-1 V7 (ЗП-11): the months (of the last 12) in which the teacher taught and his salary is not saved / not paid in full - months and words only, never a sum (an administrator reads this too)."""

    unsaved_months: List[str] = Field(default_factory=list)   # «2026-10»
    unpaid_months: List[str] = Field(default_factory=list)
    text: str = ""


class RemovalImpactOut(BaseModel):
    memberId: str
    userId: str
    name: Optional[str] = None
    orgRole: str
    canRemove: bool
    canChangeRole: bool = True      # W1 round 2: a teacher can become an administrator only without groups (active and archived) and lessons in progress
    groups: List[RemovalGroup] = Field(default_factory=list)
    inProgressLessons: List[RemovalLesson] = Field(default_factory=list)
    futureSubstitutions: CountOut = Field(default_factory=CountOut)
    missedLessons: CountOut = Field(default_factory=CountOut)
    pendingSubstitutionRequests: CountOut = Field(default_factory=CountOut)  # LOGIC-B2
    payroll: "RemovalPayroll" = Field(default_factory=lambda: RemovalPayroll())  # Money-1 V7 (ЗП-11)


class HandoverAssignment(BaseModel):
    groupId: str
    teacherId: Optional[str] = None


class HandoverRequest(BaseModel):
    assignments: List[HandoverAssignment] = Field(default_factory=list)
    confirmUnassigned: bool = False


class HandedOverGroup(BaseModel):
    groupId: str
    groupName: str
    fromTeacherId: Optional[str] = None
    toTeacherId: Optional[str] = None


class HandoverOut(BaseModel):
    handedOver: List[HandedOverGroup] = Field(default_factory=list)
    remainingGroups: List[Dict[str, Any]] = Field(default_factory=list)
    releasedSubstitutions: int = 0
    closedSubstitutionRequests: int = 0  # LOGIC-B2


class RemoveMemberOut(BaseModel):
    message: str
    releasedSubstitutions: int = 0
    closedSubstitutionRequests: int = 0  # LOGIC-B2


class RestoreMemberOut(BaseModel):
    member_id: str
    is_active: bool = True


class MemberHasAssignmentsDetail(OpsErrorDetail):
    removal: Optional[RemovalImpactOut] = None
    # the body of the refusal is "as removal-impact": the fields are repeated at the top level
    memberId: Optional[str] = None
    canRemove: Optional[bool] = None
    groups: List[RemovalGroup] = Field(default_factory=list)
    inProgressLessons: List[RemovalLesson] = Field(default_factory=list)
    futureSubstitutions: Optional[CountOut] = None
    missedLessons: Optional[CountOut] = None


# --------------------------------------------------------------------------------------- 4.6 invitations


class InviteMemberRequestB(InviteMemberRequest):
    """``email`` is mandatory, checked by the service (422 ``EMAIL_REQUIRED``), normalised ``lower().strip()``."""

    email: Optional[str] = Field(None, max_length=255)


class InvitationOut(BaseModel):
    """A row of the list of invitations. K2-1 (A1): NO code and no link - the invitation reaches the person by letter only."""

    id: str
    org_role: str
    email: Optional[str] = None
    expires_at: str
    status: Literal["pending", "accepted", "expired", "cancelled"]
    created_at: Optional[str] = None
    is_returning: bool = False
    mail_status: Literal["pending", "sent", "failed"] = "sent"  # K2-2 (G2): where the letter is; «failed» = «Письмо не ушло — отправьте ещё раз»


class InvitationSentOut(BaseModel):
    """The answer to «Пригласить» and «Отправить ещё раз» (K2-1, A1): no code, no link; the whole address (the centre typed it). K2-2 (G2): the letter goes in the
    background, the answer does not wait for it: ``mail_status`` is ``pending`` (the list shows the outcome: ``sent`` / ``failed``)."""

    id: str
    email: str
    expires_at: str
    mail_status: Literal["pending", "sent", "failed"] = "pending"


class InviteInfoOut(BaseModel):
    """What the page of an invitation may show to anybody holding the link: the centre, the role and a MASKED address (``a***@x.uz``)."""

    org_name: str
    org_role: str
    email_masked: str = ""
    is_returning: bool = False


class AcceptInviteRequestB(AcceptInviteRequest):
    """The e-mail comes from the invitation; a sent one that differs is refused (400 ``INVITE_EMAIL_MISMATCH``)."""

    email: Optional[str] = Field(None, max_length=255)
    # required for a NEW member (checked by the service), optional for a returning one (an existing name is never overwritten)
    first_name: Optional[str] = Field(None, max_length=100)
    last_name: Optional[str] = Field(None, max_length=100)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v):  # type: ignore[override]
        return v.lower().strip() if v else None


# ------------------------------------------------------------------------------------------- 4.7 import


class ImportIssueB(ImportIssue):
    code: Optional[str] = None


class ImportSkipped(BaseModel):
    sheet: str
    row: int
    code: str
    message: str
    student: Optional[str] = None
    group: Optional[str] = None
    kind: Literal["info", "failed", "refused"] = "refused"      # info = already in the group; failed = a fault of the row (repeat the file); refused = a rule said no
    reason: str = ""      # the short words for the line «{group} — {reason} · N» of the screen: no name of the student, none of the row's group (``message`` stays whole, for the CSV report)


class ImportCountsB(ImportCounts):
    """``students_existing`` of the answer of the WRITE is a copy of the plan's (the students of the centre the file named), not a count of what was written."""

    students_total: int = 0      # the rows of the sheet «Ученики» that carry data; with ``ok`` = students_enrolled + students_unchanged + students_skipped, in the preview and in the write
    students_failed: int = 0     # of ``students_skipped``: the rows that failed (ROW_ERROR, ROW_LOCKED); the write counts them, the preview cannot know
    students_enrolled: int = 0
    students_unchanged: int = 0
    students_skipped: int = 0
    students_pending: int = 0      # the rows that wait for a REQUIRED answer; ``students_total`` = enrolled + unchanged + skipped + pending (the counters never include an unanswered question)


class CreatedGroup(BaseModel):
    id: str
    name: str


# The questions of the import («is it the same student?», a second group, a pair in the file) - ALGO-80 step 4, SPEC 16.7 / 20.  EVERY text is the server's (LESSONS 143);
# the screen shows the words and repeats the preview with the answers in ``decisions`` (it adds nothing up).
QuestionKind = Literal["identity", "identity_bulk", "second_group_bulk", "file_pair"]
ISSUE_QUESTIONS_PENDING = "QUESTIONS_PENDING"      # a write without an answer to a REQUIRED question: ``ok = false``, nothing written; the current questions are in the answer
ISSUE_QUESTIONS_CHANGED = "QUESTIONS_CHANGED"      # an answer to an unknown / changed question, another ``plan_token``, an override of a row that is not in the list: the same


class QuestionCompareLine(BaseModel):
    label: str      # «В файле» / «В центре» / «В центре 1» / «Строка 2»
    text: str       # «Математика 7 · +998 90 123 45 67 · 7 класс»


class QuestionOption(BaseModel):
    key: str       # the answer: ``same`` / ``other`` / the id of a candidate (``identity``); ``add`` / ``skip`` (second step); ``all`` / ``none`` / ``by_one`` (bulk); ``same`` / ``different`` (``file_pair``)
    label: str
    hint: str = ""      # the grey line under the label («Создадим для него новую карточку»)
    partition: Optional[List[List[int]]] = None      # ``file_pair`` of two rows: the partition of the rows this option means ([[2, 3]] = one student, [[2], [3]] = two); the screen sends it as ``partition``


class QuestionRowOption(QuestionOption):
    joins_row: Optional[int] = None      # «Тот же, что в строке N» = N; «Другой ученик» = None (a new student of the set)


class QuestionRowChoice(BaseModel):
    """``file_pair`` of THREE rows or more (SPEC 20.5 г): the first row is student 1; every next row says «the same as the row N» (one option per student already defined) or «another student».
    The screen turns the choices into ``partition`` (rows that join each other = one student; the order of the students is the order of their first rows)."""

    row: int
    label: str      # «Строка 5» + what it holds, as the server words it
    options: List[QuestionRowOption]


class QuestionSecondStep(BaseModel):
    """The step after the first answer (the student is in other groups: add him to this one too?).  A list in ``Question.second_steps``: one step per candidate, each names its own groups."""

    after: List[str]      # the keys of ``options`` after which this step is shown
    question: str
    options: List[QuestionOption]


class QuestionItem(BaseModel):
    """One row of a bulk question (``second_group_bulk`` / ``identity_bulk``)."""

    row: int
    full_name: str
    from_groups: List[str]      # the live groups of the student in the centre, by the alphabet
    to_group: str      # the group of the row


class Question(BaseModel):
    """One question of the plan.  The keys of ``result_lines`` / ``note_lines`` / ``summary`` are the ANSWER: the key of the option, and ``{option}:{second step}`` (``same:add``) after a second step.
    ``id`` = a hash of the file, the rows, the key of the name, the candidates (with the archive flag and the sorted live groups), the group of the row, «the leave of today would be undone» and the working day (SPEC 16.8 / 20.4)."""

    id: str
    kind: QuestionKind
    rows: List[int]
    title: str      # «Джамшид Каримов» / «18 учеников из файла уже ходят в другие группы»
    subtitle: str = ""      # «строка 7»
    question: str      # «Это один и тот же ученик?» / «Это кто-то из них?» / «Добавить их и в группы из файла?» / «Это одни и те же ученики?»
    compare: List[QuestionCompareLine] = Field(default_factory=list)
    options: List[QuestionOption]
    second_steps: List[QuestionSecondStep] = Field(default_factory=list)
    row_choices: List[QuestionRowChoice] = Field(default_factory=list)      # ``file_pair`` of three rows or more: a choice per row from the second; empty for two rows (``options`` carry ``partition``)
    result_lines: Dict[str, str] = Field(default_factory=dict)      # the line under the answered card («Добавим его в «Физика 9». Новая карточка не создаётся»)
    note_lines: Dict[str, str] = Field(default_factory=dict)      # the grey notes under it (two students with one name and ID; the payment and debt of the file)
    items: List[QuestionItem] = Field(default_factory=list)      # bulk questions: the rows
    state_text: str = ""      # a bulk question: the words for the CURRENT choice («Выбрано 3 из 18 — трое будут ходить в обе группы и платить за обе»); empty before an answer
    summary: Dict[str, str] = Field(default_factory=dict)      # the folded line of an answered question, per answer; for ``by_one`` it is the line for the CURRENT selection
    answered: bool = False      # the decisions of this request answer it completely (the second step too, when the answer needs one)


class Presumed(BaseModel):
    """A row «counted as the same student» without a question: the student is already in the group of the row and a phone is missing on a side."""

    row: int
    full_name: str
    group: str
    student_id: str
    state_text: str = ""      # «— создадим новую карточку» when the person switched the row to «other student» (``overrides``); empty otherwise


class PresumedTexts(BaseModel):
    title: str      # «Считаем теми же учениками: 297»
    caption: str      # «совпало имя, они уже в этой группе»
    note: str      # «Если это другой ученик — отметьте его, создадим новую карточку. В группе будет два ученика с одинаковым именем; на экзамене они вводят свой ID ученика»


class ImportAnswerIn(BaseModel):
    choice: Optional[str] = None      # the key of an option of the question (not for ``file_pair``: it is answered by ``partition``)
    second_step: Optional[str] = None      # the key of an option of the second step
    selected_rows: Optional[List[int]] = None      # ``by_one`` of a bulk question: the rows the person switched on
    partition: Optional[List[List[int]]] = None      # ``file_pair``: the rows of the question split into students, [[2, 5], [9]]; the write refuses (QUESTIONS_CHANGED) one that does not cover exactly the rows of the question


class ImportDecisions(BaseModel):
    """The form field ``decisions`` of the preview and the write: JSON next to the file (SPEC 20.1).  ``answers``: question id -> answer; ``overrides``: row (as text) -> ``other``."""

    plan_token: str = ""
    answers: Dict[str, ImportAnswerIn] = Field(default_factory=dict)
    overrides: Dict[str, Literal["other"]] = Field(default_factory=dict)


class ImportQuestionsMixin(BaseModel):
    plan_token: str = ""      # a hash of the file and the sorted ids of the questions; the write refuses another one (QUESTIONS_CHANGED)
    questions: List[Question] = Field(default_factory=list)
    presumed: List[Presumed] = Field(default_factory=list)
    presumed_texts: Optional[PresumedTexts] = None      # None when ``presumed`` is empty


class ImportPreviewResponseB(ImportQuestionsMixin, ImportPreviewResponse):
    counts: ImportCountsB
    issues: List[ImportIssueB]
    skipped: List[ImportSkipped] = Field(default_factory=list)


class ImportCommitResponseB(ImportQuestionsMixin, ImportCommitResponse):
    counts: ImportCountsB
    issues: List[ImportIssueB]
    skipped: List[ImportSkipped] = Field(default_factory=list)
    created_groups: List[CreatedGroup] = Field(default_factory=list)


# ----------------------------------------------------------------------------------------- 4.8 students

StudentStatusView = Literal["new", "diagnosed", "active", "no_group", "archived"]


class StudentResponseB(StudentResponse):
    has_group: bool = False
    status_view: StudentStatusView = "new"


class StudentCreateRequestB(StudentCreateRequest):
    """``confirm_other``: «I know the centre has a student with this name - create another one» (17.2); without it a name that matches answers 409 ``STUDENT_NAME_MATCH``."""

    confirm_other: bool = False


class StudentMatchCandidate(BaseModel):
    student_id: str
    full_name: str
    groups: List[str]      # the live groups, by the alphabet
    archived_group: Optional[str] = None      # the last group he was in, when he has no live one and left an archived group
    phone: Optional[str] = None
    class_level: Optional[int] = None
    created_on: str      # YYYY-MM-DD (the screen writes it as a date)
    archived: bool = False      # the student is in the archive
    phone_match: bool = False      # the key of the phone equals the key of the typed one


class PhoneSharedStudent(BaseModel):
    full_name: str
    groups: List[str]


class StudentMatchesOut(BaseModel):
    """``GET /org/students/matches?full_name=&phone=`` (17.1): the candidates by the key of the name; ``exact`` = a candidate whose name AND phone match; ``phone_shared`` = students with ANOTHER name and the same phone."""

    candidates: List[StudentMatchCandidate] = Field(default_factory=list)
    exact: bool = False
    phone_shared: List[PhoneSharedStudent] = Field(default_factory=list)


class StudentNameMatchDetail(OpsErrorDetail):
    """409 ``STUDENT_NAME_MATCH`` of ``POST /org/students`` without ``confirm_other``."""

    candidates: List[StudentMatchCandidate] = Field(default_factory=list)
    exact: bool = False


class OrgStatsOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    total_students: int = 0
    total_groups: int = 0
    total_members: int = 0
    active_diagnostics: int = 0
    completed_diagnostics: int = 0
    new_students: int = 0
    no_group_students: int = 0


# ----------------------------------------------------------------------- 4.9 exam-service / auth (internal)


class ExamCompletionItem(BaseModel):
    examId: str
    title: str
    status: Literal["active", "lobby", "print_ready"]
    deliveryMode: Optional[str] = None
    remainingSeconds: Optional[int] = None
    waitingCount: int = 0
    endsAt: Optional[str] = None


class CompletionCheckOut(BaseModel):
    ok: bool = True
    exams: List[ExamCompletionItem] = Field(default_factory=list)


class CompletedOut(BaseModel):
    ok: bool = True
    released: List[str] = Field(default_factory=list)
    leftRunning: List[str] = Field(default_factory=list)


class GroupArchiveImpactExam(BaseModel):
    examId: str
    title: str
    status: str
    lessonDate: Optional[str] = None
    canRelease: bool = True
    blockerReason: Optional[str] = None


class GroupArchiveImpactOut(BaseModel):
    exams: List[GroupArchiveImpactExam] = Field(default_factory=list)


class GroupArchiveReleaseOut(BaseModel):
    ok: bool = True
    releasedExamIds: List[str] = Field(default_factory=list)


class VerifyStudentAsOfOut(BaseModel):
    """Answer of ``GET /public/groups/{gid}/verify-student?as_of=...`` (same shape as without ``as_of``)."""

    model_config = ConfigDict(extra="allow")
    enrolled: bool
    group_name: str = ""
    message: Optional[str] = None
    student: Optional[Dict[str, Any]] = None


class LessonBindingRequest(BaseModel):
    """Body of ``POST /internal/lesson-bindings/completion-check`` and ``.../completed`` (exam-service)."""

    org_id: str
    group_id: str
    lesson_id: str
    lesson_date: str
    actor_id: Optional[str] = None  # only ``completed``


class GroupBindingRequest(BaseModel):
    """Body of ``POST /internal/group-bindings/archive-impact`` and ``.../archive-release`` (exam-service)."""

    org_id: str
    group_id: str
    actor_id: Optional[str] = None
    reason: Optional[str] = None
