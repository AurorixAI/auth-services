"""PAY-F, part 2: «Выходной день центра» - a date or a range of up to 14 days with a reason.

The owner / admin gives the day off; every lesson of the range that can still be cancelled is cancelled by THE usual cancellation
(``AuthService.save_group_attendance``, kind ``holiday``): one road, one set of rules (rights, the exam-service check, the audit row).  Lessons that cannot be
cancelled (started, held, an exam of it is running or has attempts) are listed apart and stay as they are.  A cancellation that is already there on a date of the day off is
touched ONLY when it WAITS for the owner's decision (``unconfirmed``) and is not a one-off lesson: it becomes a holiday (audited), «Отменить выходной» makes it wait again.  A cancellation
«по вине центра» that somebody confirmed is never touched (``keptCentre`` of the plan): the students keep the recalculation they were given.  «Отменить выходной» gives back exactly
the lessons that THIS day off cancelled and that nobody has touched since, unless another live day off covers the date; the others are listed and are LET GO (``day_off_id`` = NULL: a
cancelled lesson of a day off that is gone is an ordinary hand cancellation «праздник»).  What was given back
stays on record (``org_days_off.restored`` and one ``group_audit`` row per group): the cancellation rows themselves are deleted.

``org_days_off`` is the journal; the lessons point to their day off by ``group_attendance.day_off_id``.  The apply is idempotent: the same range and reason among the live
days off continues that day off, and ``apply`` finishes a day off whose exam-service was unavailable.  The money of the students does not move: a ``holiday`` cancellation is never
recalculated, a cancellation that waits carries no deduction (so turning it into a holiday changes no account), a confirmed one of the centre's fault is left as it is (DAYOFF-1).

A day off cancels what EXISTS when it is given.  A WEEKLY lesson that appears later (a new slot, a revision that moves a series onto the date) goes through the same step
(``apply_to_lesson``); a one-off lesson or a move onto the date is deliberate (a make-up) and only gets the warning ``DAY_OFF`` (``warnings_for_date``).
"""
from __future__ import annotations

from src.core.text import cap_first
import logging
import random
import time
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Set
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError, OperationalError

from src.models.auth import Group, GroupAttendance, GroupAttendanceAudit, GroupAudit, LessonTeacherAssignment, Organization, OrgDayOff, User

from . import business_clock as bc
from . import exam_release
from .recalc_issued import DebtConfirm
from .closed_period import ClosedPeriods, lesson_teacher_ids
from . import payments_texts as tx
from .ops_rules import conflict, hhmm_to_minutes, not_found, short_name, unprocessable
from .schemas import LessonAttendanceStatus

logger = logging.getLogger(__name__)

MAX_DAYS = 14
MAX_AHEAD_DAYS = 366
HOLIDAY = "holiday"
CENTRE = "centre"
UNCONFIRMED = "unconfirmed"          # LESSON-RULES: a PAST lesson cancelled by a role without the money right waits for the owner (neutral for the money until it is decided)
DAY_OFF_KIND = "day_off"                 # ``trigger`` of the record of the journal «Замены» a day off made when it turned a waiting cancellation into a holiday ...
DAY_OFF_VOID_KIND = "day_off_void"       # ... and when its cancellation gave the kind back


class _ExamDown(str):
    """UZ-P0 С6: the refusal «exam-service did not answer» - ONE object, compared by identity (``why is EXAM_DOWN``): the decision never reads the words, a ``ValueError`` that happens to say the same is not it."""


EXAM_DOWN = _ExamDown("сервис экзаменов недоступен, повторите")
KEPT_WAITING_AGAIN, KEPT_OTHER_DAY_OFF, KEPT_STARTED, KEPT_NOT_RESTORABLE, KEPT_PERIOD_CLOSED, KEPT_CENTRE_BACK, KEPT_HAND = "waiting_again", "other_day_off", "started", "not_restorable", "period_closed", "centre_back", "hand_cancelled"          # LESSON-TAILS S3: ``kept[].code``
HAND_TEXT = "Отменён вручную в день выходного"
EXAMS_NOTE = "Экзамены, снятые с уроков, при отмене выходного не вернутся — назначьте заново"
PAYROLL_TEXT = "В зарплату преподавателей отменённые уроки не войдут."
MONEY_BASE = "Деньги учеников не изменятся: за выходной перерасчёта нет"
MONEY_KEPT = ", уже начисленный перерасчёт за отмены по вине центра сохраняется"
ONE_OFF_WAITING_CODE = "one_off_waiting"
EXAMS_NOTE_VOID = "Если с этих уроков снимались экзамены — назначьте их заново"          # «Отменить выходной»: the server does not know whether the day off took exams off, so the sentence is conditional


# ================================================================================================================
# Models
# ================================================================================================================


class DayOffDates(BaseModel):
    dateFrom: date
    dateTo: date

    @model_validator(mode="after")
    def _range(self):
        if self.dateTo < self.dateFrom:
            raise ValueError("Конец выходного раньше его начала")
        if (self.dateTo - self.dateFrom).days + 1 > MAX_DAYS:
            raise ValueError(f"Выходной — не больше {MAX_DAYS} дней подряд")
        return self


class DayOffRequest(DayOffDates):
    reason: str = Field(..., max_length=200)

    @field_validator("reason")
    @classmethod
    def _reason(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value) < 3:
            raise ValueError("Укажите причину: не короче 3 символов")
        return value


class DayOffLesson(BaseModel):
    groupId: str
    groupName: str
    lessonId: str
    date: date
    startTime: Optional[str] = None
    endTime: Optional[str] = None
    reason: Optional[str] = None      # why it is not cancelled / not given back (blocked and kept lessons only)
    _exam_down: bool = PrivateAttr(default=False)          # UZ-P0 С6: the lesson was refused because exam-service did not answer (not in the answer; the warning of the restore skips it)
    code: Optional[str] = None        # LESSON-TAILS S3: the reason of a KEPT lesson as a code (``KEPT_*``; ``ONE_OFF_WAITING`` of a blocked one), for the screen to group by - the text above is for a person


class DayOffPlan(BaseModel):
    """Dry run of «создать выходной»: what would be cancelled and what would stay."""

    dateFrom: date
    dateTo: date
    cancellable: List[DayOffLesson] = Field(default_factory=list)
    blocked: List[DayOffLesson] = Field(default_factory=list)
    convertible: List[DayOffLesson] = Field(default_factory=list)       # a cancellation that WAITS for the owner's decision (``unconfirmed``): would be turned into a holiday
    keptCentre: List[DayOffLesson] = Field(default_factory=list)        # DAYOFF-1: cancelled «по вине центра» and confirmed: stays as it is, the students keep the recalculation
    keptWaiting: List[DayOffLesson] = Field(default_factory=list)       # DAYOFF-1 FIX1 СФ5: the cancellation of a ONE-OFF lesson that WAITS for the owner: it is already cancelled and stays waiting (not «не будут отменены»)
    alreadyCancelled: int = 0
    groups: int = 0
    examServiceDown: bool = False
    substitutesNote: Optional[str] = None   # LESSON-TAILS S8: «Замены на отменяемых уроках снимутся и при отмене выходного не вернутся: N (…)» - the lessons to cancel that have a live substitution; null when none
    title: str = ""                   # LESSON-TAILS S2: «Будут отменены 5 уроков в 2 группах» - the server says it, the screen shows it as it is
    examsNote: str = EXAMS_NOTE
    moneyText: str = ""               # DAYOFF-1: what the day off does to the money of the students, said by the server (``money_text``)
    payrollText: str = ""             # DAYOFF-1: ... and to the payroll of the teachers; FIX1 СФ4: said only when the day off cancels or converts a lesson (else nothing to say: an empty line)


class DayOffOut(BaseModel):
    id: str
    dateFrom: date
    dateTo: date
    reason: str
    createdAt: Optional[str] = None
    createdByName: Optional[str] = None
    voidedAt: Optional[str] = None
    active: bool = True
    incomplete: bool = False          # W1 S10: the exam-service stopped the apply - some lessons wait for ``apply`` («Продолжить»); kept on the server, not in the tab


FLAG_TRIES = 3


def _flag_pause() -> None:
    """The pause between the tries of the mark (ALGO-72 В11: 0.2-0.5 s); a test replaces it."""
    time.sleep(random.uniform(0.2, 0.5))


class DayOffApplied(BaseModel):
    dayOff: DayOffOut
    cancelled: List[DayOffLesson] = Field(default_factory=list)
    blocked: List[DayOffLesson] = Field(default_factory=list)
    converted: List[DayOffLesson] = Field(default_factory=list)       # «отмена переведена в праздник»: a waiting cancellation
    keptWaiting: List[DayOffLesson] = Field(default_factory=list)     # DAYOFF-1 FIX1 СФ5: a waiting cancellation of a one-off lesson: stayed waiting (the result has no keptCentre / moneyText / payrollText: the preview says them, no screen reads them here - СФ6)
    alreadyCancelled: int = 0
    complete: bool = True                                             # False: the exam-service stopped the loop - ``apply`` finishes it
    summary: str = ""                                                 # LESSON-TAILS S2: the sentence of the result, ready («Выходной назначен: отменено уроков 3, …»)


_Date = date


class DayOffStep(SimpleNamespace):
    """What ``DaysOffService._run`` did over a list of lessons (named lists: no tuple of seven to unpack)."""

    def __init__(self) -> None:
        super().__init__(cancelled=[], blocked=[], converted=[], kept=[], kept_waiting=[], already=0, down=False)          # ``kept`` is read by the checks of the race (СФ7) only


class DayOffWarning(BaseModel):
    code: str
    message: str                               # the line for the journal / the API; the screen builds its own line from the fields below
    groupId: Optional[str] = None
    groupName: Optional[str] = None
    lessonId: Optional[str] = None
    date: Optional[_Date] = None
    startTime: Optional[str] = None            # of the lesson (the same line as in the lists of the lessons)
    endTime: Optional[str] = None
    substituteName: Optional[str] = None


class DayOffVoided(BaseModel):
    dayOff: DayOffOut
    restored: List[DayOffLesson] = Field(default_factory=list)
    kept: List[DayOffLesson] = Field(default_factory=list)
    dryRun: bool = False
    summary: str = ""                 # LESSON-TAILS S3: «Вернём в расписание: …» (the dry run) / «Выходной отменён. В расписание вернулось: …» (the result); a part with a zero is left out
    examsNote: str = EXAMS_NOTE_VOID
    issued: Optional[Dict[str, Any]] = None      # LEDGER-FREEZE Б1: the block «деньги уже выданы — возникнет долг» (the window and a confirmed write): the lessons that come back count again; None - nothing handed out
    warnings: List[DayOffWarning] = Field(default_factory=list)      # W1: ``SUBSTITUTE_NOT_RESTORED`` - a lesson that came back without the substitute the day off took off it


class DayOffForDate(BaseModel):
    dayOff: Optional[DayOffOut] = None


# ================================================================================================================
# Texts (the words of the screen are written here, like the other payment texts)
# ================================================================================================================


def lesson_reason_text(reason: str) -> str:
    """The reason the lessons carry (the students read it): ``Выходной (Хайит)``."""
    return f"Выходной ({reason})"


def _dm(day: date) -> str:
    return day.strftime("%d.%m")


def cancelled_text(day: date, reason: str) -> str:
    return f"{_dm(day)} — выходной день центра ({reason}): урок в этот день отменён автоматически"


def not_cancelled_text(day: date, reason: str, why: Optional[str]) -> str:
    return f"{_dm(day)} — выходной день центра ({reason}): урок в этот день не удалось отменить автоматически ({why}) — отмените его вручную"


def converted_text(day: date, reason: str) -> str:
    """The warning of a lesson that appears after the day off (it goes to roles without the right of money too: no word of money)."""
    return f"{_dm(day)} — выходной день центра ({reason}): ждущая отмена стала «праздник»"


def on_day_off_text(day: date, reason: str) -> str:
    return f"{_dm(day)} — выходной день центра ({reason}): урок в этот день будет проведён, это не отменяется автоматически"


def _one(count: int) -> bool:
    return count % 10 == 1 and count % 100 != 11


def plan_head(cancellable: List[DayOffLesson], convertible: Sequence[DayOffLesson] = (), remaining: Sequence[DayOffLesson] = (), waiting_converted: int = 0) -> str:
    """LESSON-TAILS S2: the title of the dry run - «Будет отменён 1 урок в 1 группе» / «Будут отменены 5 уроков в 2 группах»; no lesson to cancel but a hand cancellation that becomes a holiday:
    «Новых отмен не будет» (the lessons are listed under it); the same when only cancellations that REMAIN are there (``remaining``: confirmed «по вине центра», a waiting one of a one-off lesson - FIX1 СФ4);
    nothing to do at all: «Уроков для отмены нет».  DAYOFF-2А С8а: nothing to cancel but cancellations that WAIT for the owner become a holiday (``waiting_converted``): the head says it, with the number
    and the declension of the server: «Новых отмен не будет: 1 ждущая отмена станет праздником» / «2 ждущие отмены станут праздником» / «5 ждущих отмен станут праздником»."""
    return plan_head_text(len(cancellable), len(dict.fromkeys(l.groupName for l in cancellable)), waiting_converted, bool(convertible or remaining))


def plan_head_text(lessons: int, groups: int, waiting_converted: int, others: bool) -> str:
    """The title of the dry run from plain numbers (``lessons`` to cancel in ``groups`` groups; ``others`` = a hand cancellation that becomes a holiday or one that remains)."""
    if not lessons:
        if waiting_converted:
            n = waiting_converted
            what = f"{n} {tx.plural(n, 'ждущая отмена', 'ждущие отмены', 'ждущих отмен')} {'станет' if _one(n) else 'станут'} праздником"
            return f"Новых отмен не будет: {what}"
        return "Новых отмен не будет" if others else "Уроков для отмены нет"
    n, m = lessons, groups
    verb = "Будет отменён" if _one(n) else "Будут отменены"
    return f"{verb} {n} {tx.lessons_word(n)} в {m} {tx.plural(m, 'группе', 'группах', 'группах')}"


def money_text(kept_centre_recalculated: bool) -> str:
    """DAYOFF-1: THE sentence about the money of the students (the plan and the result say it; the screen shows it as it is).  The second half only when it is true: a cancellation
    «по вине центра» stays on a date of the day off AND the setting of the recalculation was on for the day of it."""
    return MONEY_BASE + (MONEY_KEPT if kept_centre_recalculated else "") + "."


def _lessons_part(count: int) -> str:
    return f"{count} {tx.lessons_word(count)}"


def void_summary(restored: int, waiting: int, kept: int, *, dry_run: bool) -> str:
    """LESSON-TAILS S3: the sentence of «Отменить выходной» - «Выходной отменён. В расписание вернулось: 1 урок; снова ждут решения: 2 урока; остались отменёнными: 1 урок.» and, for the dry run,
    «Вернём в расписание: …; снова будут ждать решения: …; останутся отменёнными: …».  A part with a zero is left out; nothing at all: «В расписание не вернётся ни один урок» / «Выходной отменён.»."""
    labels = ("Вернём в расписание", "снова будут ждать решения", "останутся отменёнными") if dry_run else ("В расписание вернулось", "снова ждут решения", "остались отменёнными")
    parts = [f"{label}: {_lessons_part(count)}" for label, count in zip(labels, (restored, waiting, kept)) if count > 0]
    parts = [cap_first(p) if i == 0 else p for i, p in enumerate(parts)]          # the first part opens the sentence: «Снова ждут решения: …» when nothing came back
    if dry_run:
        return "; ".join(parts) if parts else "В расписание не вернётся ни один урок"
    return "Выходной отменён." + (f" {'; '.join(parts)}." if parts else "")


def applied_summary(cancelled: int, converted: int, blocked: int) -> str:
    """LESSON-TAILS S2: «Выходной назначен: отменено уроков 3, отмена переведена в праздник: 1, не отменены 2.» (the words the panel built itself)."""
    return f"Выходной назначен: отменено уроков {cancelled}" + (f", отмена переведена в праздник: {converted}" if converted else "") + (f", не отменены {blocked}" if blocked else "") + "."


# ================================================================================================================
# Service
# ================================================================================================================


def live_day_off_reasons(db, ids) -> Dict[Any, str]:
    """DAYOFF-2А С7: ``{id: reason}`` of the days off among ``ids`` that are LIVE (not voided) - THE source of «the row is under a live day off» (``DaysOffService.owned_by_live_day_off`` and the label «выходной» of the journal
    and of the sheet of a lesson read it): a row whose day off was voided long ago is an ordinary cancellation, with the ordinary actions."""
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    return {day_off_id: reason for day_off_id, reason in db.query(OrgDayOff.id, OrgDayOff.reason).filter(OrgDayOff.id.in_(wanted), OrgDayOff.voided_at.is_(None)).all()}


class DaysOffService:
    def __init__(self, svc) -> None:
        self.svc = svc
        self.db = svc.db

    # ---------------------------------------------------------------------------------------------- reading

    def _out(self, row: OrgDayOff, names: Optional[Dict[Any, str]] = None) -> DayOffOut:
        names = names if names is not None else self._names([row.created_by])
        return DayOffOut(id=str(row.id), dateFrom=row.date_from, dateTo=row.date_to, reason=row.reason,
                         createdAt=row.created_at.isoformat() if row.created_at else None,
                         createdByName=names.get(row.created_by), voidedAt=row.voided_at.isoformat() if row.voided_at else None,
                         active=row.voided_at is None, incomplete=bool(row.incomplete) and row.voided_at is None)

    def _names(self, ids) -> Dict[Any, str]:
        wanted = {i for i in ids if i}
        if not wanted:
            return {}
        return {u.id: " ".join(x for x in (u.last_name, u.first_name) if x) for u in self.db.query(User).filter(User.id.in_(wanted))}

    def list(self, org_id: str, limit: int = 100) -> List[DayOffOut]:
        rows = (self.db.query(OrgDayOff).filter(OrgDayOff.org_id == org_id)
                .order_by(OrgDayOff.date_from.desc(), OrgDayOff.created_at.desc()).limit(limit).all())
        names = self._names(r.created_by for r in rows)
        return [self._out(r, names) for r in rows]

    def live_for_date(self, org_id: Any, day: date) -> Optional[OrgDayOff]:
        """The live day off that holds ``day`` (the newest one when several do)."""
        return (self.db.query(OrgDayOff).filter(OrgDayOff.org_id == org_id, OrgDayOff.voided_at.is_(None), OrgDayOff.date_from <= day, OrgDayOff.date_to >= day)
                .order_by(OrgDayOff.created_at.desc(), OrgDayOff.id).first())

    def for_date(self, org_id: str, day: date) -> DayOffForDate:
        """The live day off that holds ``day`` (the hint when a lesson is created on that date: a warning, never a block)."""
        row = self.live_for_date(org_id, day)
        return DayOffForDate(dayOff=self._out(row) if row else None)

    # ---------------------------------------------------------------------------------------------- the lessons of a range

    def _lessons(self, org_id: str, date_from: date, date_to: date, group_id: Optional[Any] = None):
        """``[(group, occurrence)]`` of the lessons of the active groups (or of the one ``group_id``) in the range, with the journal rows that already exist."""
        query = self.db.query(Group).filter(Group.org_id == org_id, Group.status == "active")
        if group_id is not None:
            query = query.filter(Group.id == group_id)
        groups = query.order_by(Group.name, Group.id).all()
        preload = self.svc._preload_schedule_data([g.id for g in groups], date_from=date_from, date_to=date_to)
        found = [(g, o) for g in groups for o in self.svc._resolved_occurrences_for_group(g, date_from=date_from, date_to=date_to, preloaded=preload)]
        rows = {}
        if groups:
            for row in self.db.query(GroupAttendance).filter(
                GroupAttendance.org_id == org_id, GroupAttendance.group_id.in_([g.id for g in groups]),
                GroupAttendance.lesson_date >= date_from.isoformat(), GroupAttendance.lesson_date <= date_to.isoformat(),
            ):
                rows[(row.group_id, row.lesson_id, row.lesson_date)] = row
        return found, rows

    @staticmethod
    def _item(group: Group, occurrence: Dict[str, Any], reason: Optional[str] = None) -> DayOffLesson:
        item = DayOffLesson(groupId=str(group.id), groupName=group.name, lessonId=occurrence["id"], date=date.fromisoformat(occurrence["occurrenceDate"]),
                            startTime=occurrence.get("startTime"), endTime=occurrence.get("endTime"), reason=reason)
        item._exam_down = reason is EXAM_DOWN
        return item

    def _occurrence_of(self, group: Optional[Group], att: GroupAttendance, cache: Dict[Any, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """The occurrence of the schedule that the journal row stands for (``None`` when the lesson is gone); ``cache`` = ``{(group_id, date): {lesson_id: occurrence}}``, filled by
        ``_preload_lines`` in one pass, a single day is read on demand for a row it does not know."""
        if group is None:
            return None
        key = (group.id, att.lesson_date)
        if key not in cache:
            day = date.fromisoformat(att.lesson_date)
            cache[key] = {o["id"]: o for o in self.svc._resolved_occurrences_for_group(group, date_from=day, date_to=day)}
        return cache[key].get(att.lesson_id)

    def _preload_lines(self, atts: List[GroupAttendance], groups: Dict[Any, Group]) -> Dict[Any, Dict[str, Any]]:
        """The schedule of ALL the groups of ``atts`` over their days in one preload (as the preview does), not one resolution per row."""
        rows = [a for a in atts if a.group_id in groups]
        cache: Dict[Any, Dict[str, Any]] = {}
        if not rows:
            return cache
        days = sorted({a.lesson_date for a in rows})
        gids = sorted({a.group_id for a in rows}, key=str)
        d_from, d_to = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
        preload = self.svc._preload_schedule_data(gids, date_from=d_from, date_to=d_to)
        wanted = {(a.group_id, a.lesson_date) for a in rows}
        for gid in gids:
            for occ in self.svc._resolved_occurrences_for_group(groups[gid], date_from=d_from, date_to=d_to, preloaded=preload):
                if (gid, occ["occurrenceDate"]) in wanted:
                    cache.setdefault((gid, occ["occurrenceDate"]), {})[occ["id"]] = occ
        for key in wanted:
            cache.setdefault(key, {})
        return cache

    def _att_item(self, att: GroupAttendance, group: Optional[Group], cache: Dict[Any, Dict[str, Any]]) -> DayOffLesson:
        """The line of a lesson that is known by its journal row (the plan of «Отменить выходной», its result and its warnings): the SAME line as the preview builds
        (``_item``), with the time of the lesson in the schedule of the group (a lesson that is no longer there has no time)."""
        occ = self._occurrence_of(group, att, cache)
        shown = SimpleNamespace(id=att.group_id, name=group.name if group is not None else "")
        return self._item(shown, occ or {"id": att.lesson_id or "", "occurrenceDate": att.lesson_date})

    PAST = "past"          # the answer of ``_blocker`` for a lesson of a past day: skipped, never listed
    RACED = "Отмена изменилась, пока назначался выходной: повторите назначение"
    OLD_CONVERT = "Ждущая отмена в закрытом месяце преподавателя: остаётся ждать решения"
    ONE_OFF_WAITING = "Разовый урок: отмена остаётся ждать решения"
    PERIOD_CLOSED_KEPT = "Месяц зарплаты закрыт: отмена остаётся праздником, решения не ждёт"
    CLOSED_LESSON = "Месяц закрыт: урок не меняется, пока месяц не переоткрыт"

    def _period_open(self, org_id: Any, group: Group, lesson_id: str, lesson_date: str, row: Optional[GroupAttendance] = None, end_time: Optional[str] = None) -> bool:
        """Money-1 A1 (was W1 R3 (2): the window of the unclosed lessons): a cancellation of a CLOSED month of its teacher is never turned into a holiday and a lesson of it is not cancelled by a day off
        (a closed or paid month does not change).  One snapshot of the closed months per request (``ClosedPeriods.of``)."""
        periods = ClosedPeriods.of(self.db, org_id)
        if not periods.any_closed(lesson_date):
            return True
        end = hhmm_to_minutes(end_time) if end_time else None
        return periods.closed_for(lesson_teacher_ids(self.db, group, lesson_id, lesson_date, row, end), lesson_date) is None

    # what a day off does to a cancellation that is already on its date (DAYOFF-1: ONE rule for the plan, the apply and the lessons that appear later)
    KEPT, CONVERT, ONE_OFF, ALREADY = "kept", "convert", "one_off", "already"

    @classmethod
    def _stand(cls, row: Optional[GroupAttendance], occurrence: Dict[str, Any]) -> Optional[str]:
        """``None``: no cancellation on the date (the lesson is a matter of the usual cancellation).  Else what the day off does with it: ``KEPT`` - cancelled «по вине центра» and confirmed: left as it is,
        the students keep the recalculation; ``CONVERT`` - it WAITS for the owner's decision (``unconfirmed``): becomes a holiday (a waiting cancellation carries no money); ``ONE_OFF`` - it waits but is a
        cancellation of a one-off lesson (a make-up, an additional lesson, the copy of a move): it stays waiting (a make-up held back by it keeps the deduction of its origin suspended, a holiday would change it);
        ``ALREADY`` - a holiday or a kind-less one: nothing to do."""
        if row is None or row.status != LessonAttendanceStatus.CANCELLED.value:
            return None
        if row.day_off_id is None and row.cancellation_kind == CENTRE:
            return cls.KEPT
        if row.day_off_id is None and row.cancellation_kind == UNCONFIRMED:
            return cls.ONE_OFF if occurrence.get("isOneOff") else cls.CONVERT
        return cls.ALREADY

    def owned_by_live_day_off(self, row: Optional[GroupAttendance]) -> bool:
        """THE predicate «the row belongs to a LIVE day off» (the refusals to change its kind and to give the lesson back ask it; a row of a day off that was voided is an ordinary cancellation)."""
        return row is not None and row.day_off_id is not None and row.day_off_id in live_day_off_reasons(self.db, [row.day_off_id])

    def _blocker(self, org_id: str, group: Group, occurrence: Dict[str, Any], row: Optional[GroupAttendance], *, ask_exams: bool = True, past: bool = False) -> Optional[str]:
        """Why the lesson cannot be cancelled by a day off (``None``: it can; ``EXAM_DOWN``: exam-service did not answer).  The same checks the usual cancellation makes,
        asked before anything is written.  ``ask_exams=False``: leave the exam-service to the cancellation itself (it asks it anyway; the apply must not ask twice)."""
        day = date.fromisoformat(occurrence["occurrenceDate"])
        if day < bc.business_today() and not past:          # ALGO-95: ``past`` - a lesson that APPEARED in the past (the start of the lessons of the group moved back): it was never held, the day off takes it like a future one
            return self.PAST          # DAYOFF-2А С8б: a day off does not touch a lesson of a past day (the rule): such a lesson is not listed among those that «не будут отменены» - it is not a refusal, it is not the day off's business
        if row is not None:
            return "Урок уже начат" if row.status == LessonAttendanceStatus.IN_PROGRESS.value else "Урок уже проведён"
        if not self._period_open(org_id, group, occurrence["id"], occurrence["occurrenceDate"], None, occurrence.get("endTime")):
            return self.CLOSED_LESSON
        try:
            started = bc.lesson_instant_utc(day, hhmm_to_minutes(occurrence["startTime"])) <= bc.utc_now()
        except (KeyError, ValueError, AttributeError):
            started = False
        if started and not past:                       # W1 S10 (Д23 / Д11): a lesson that is past or going on may have been held - the day off only warns, the lesson is closed in the journal
            if day == bc.business_today():
                return "Урок уже начался — отмените вручную, если не состоялся"
            return "Урок уже прошёл или идёт: закройте его в журнале (отметьте посещаемость или «Урока не было»)"
        if occurrence.get("isOneOff"):       # W1 S10+ (Д5): a one-off lesson / a copy of a move is deliberate (a make-up) - in EVERY order of the actions it stays and only warns
            return "Разовый урок или перенос на эту дату назначен осознанно — отмените его вручную, если не нужен"
        if not ask_exams:
            return None
        try:
            self.svc._sync_exam_lesson_cancellation(phase="cancellation-check", org_id=org_id, group_id=str(group.id), lesson_id=occurrence["id"],
                                                    lesson_date=occurrence["occurrenceDate"], reason=None)
        except ValueError as exc:
            return str(exc)
        except RuntimeError:
            return EXAM_DOWN
        return None

    # ---------------------------------------------------------------------------------------------- the plan

    def plan(self, org_id: str, req: DayOffDates) -> DayOffPlan:
        """Dry run.  The first time exam-service does not answer the loop stops asking: the rest is listed as «сервис экзаменов недоступен» at once (not N waits)."""
        self._check_range(req)
        found, rows = self._lessons(org_id, req.dateFrom, req.dateTo)
        cancellable: List[DayOffLesson] = []
        blocked: List[DayOffLesson] = []
        convertible: List[DayOffLesson] = []
        kept: List[DayOffLesson] = []
        waiting: List[DayOffLesson] = []
        already = 0
        waiting_converted = 0          # DAYOFF-2А С8а: the waiting cancellations that become a holiday (the head of the plan says it when nothing is cancelled)
        down = False
        for group, occurrence in found:
            row = rows.get((group.id, occurrence["id"], occurrence["occurrenceDate"]))
            stand = self._stand(row, occurrence)
            if stand is not None:
                if stand == self.KEPT:
                    kept.append(self._item(group, occurrence))
                elif stand == self.ONE_OFF:
                    waiting.append(self._waiting_item(group, occurrence))
                elif stand == self.CONVERT and self._period_open(org_id, group, occurrence["id"], occurrence["occurrenceDate"], row):
                    convertible.append(self._item(group, occurrence))
                    waiting_converted += 1
                elif stand == self.CONVERT:
                    blocked.append(self._item(group, occurrence, self.OLD_CONVERT))
                else:
                    already += 1
                continue
            why = EXAM_DOWN if (down and row is None) else self._blocker(org_id, group, occurrence, row)
            if why == self.PAST:
                continue
            down = down or why is EXAM_DOWN
            (blocked if why else cancellable).append(self._item(group, occurrence, why))
        return DayOffPlan(dateFrom=req.dateFrom, dateTo=req.dateTo, cancellable=cancellable, blocked=blocked, convertible=convertible, keptCentre=kept, keptWaiting=waiting,
                          alreadyCancelled=already, groups=len({l.groupId for l in cancellable}), examServiceDown=down, title=plan_head(cancellable, convertible, kept + waiting, waiting_converted),
                          substitutesNote=self._substitutes_note(cancellable), moneyText=self._money_text(org_id, kept),
                          payrollText=PAYROLL_TEXT if (cancellable or convertible) else "")

    def _waiting_item(self, group: Group, occurrence: Dict[str, Any]) -> DayOffLesson:
        """FIX1 СФ5: the line of a one-off lesson whose cancellation WAITS for the owner (it stays waiting, a day off does not decide it)."""
        return self._item(group, occurrence, self.ONE_OFF_WAITING).model_copy(update={"code": ONE_OFF_WAITING_CODE})

    def _money_text(self, org_id: str, kept: Sequence[DayOffLesson]) -> str:
        """DAYOFF-1 / FIX1 СФ1: «… уже начисленный перерасчёт … сохраняется» only when it is TRUE: the ledger itself has CALCULATED a deduction above zero for at least one of the cancellations that stay.
        An additional lesson, a lesson of the packages, a lesson of a period that is not charged yet carry none; whatever goes wrong while it is read, the short sentence (no claim) is said."""
        return money_text(self._deduction_stands(org_id, kept))

    def _deduction_stands(self, org_id: str, kept: Sequence[DayOffLesson]) -> bool:
        """The calculated deduction (the ``recalcs`` lines of the FULL ledger of the students of the groups of ``kept``: the same ledger the screens read) of one of the lessons ``kept`` is above zero."""
        if not kept:
            return False
        from src.models.auth import StudentGroup

        from . import billing_ledger as bl, ledger_service as ls
        from .payments_service import PaymentService

        try:
            versions = ls.load_settings(self.db, org_id).recalc_versions
            wanted = {(item.groupId, item.date, item.lessonId) for item in kept if bl.recalc_on(versions, item.date)}
            if not wanted:
                return False
            groups = {UUID(gid) for gid, _day, _lesson in wanted}
            of_group = {mid: str(gid) for mid, gid in self.db.query(StudentGroup.id, StudentGroup.group_id).filter(StudentGroup.group_id.in_(groups)).all()}
            ids = list(of_group)
            loader = PaymentService(self.db)._loader(str(org_id), recalc=True)
            for start in range(0, len(ids), 150):
                for entry in loader.run(ids[start:start + 150]):
                    gid = of_group.get(entry.membership.id)
                    if any(line.amount > 0 and (gid, line.day, line.lesson_id) in wanted for line in entry.ledger.recalcs):
                        return True
            return False
        except Exception:
            logger.exception("day off: the deductions of the cancellations that stay could not be read - the short sentence is said")
            self.db.rollback()          # the preview writes nothing: a failed read must not leave the session broken for what follows
            return False

    def _substitutes_note(self, cancellable: List[DayOffLesson]) -> Optional[str]:
        """LESSON-TAILS S8: a day off takes the substitution off the lesson it cancels and «Отменить выходной» does not give it back (``SUBSTITUTE_NOT_RESTORED`` says it after the void) - the dry run of the
        day off says it BEFORE: «… не вернутся: 2 (23.11 · Г · 10:00–11:30 · Рахимов Т.; …)»."""
        if not cancellable:
            return None
        live = (self.db.query(LessonTeacherAssignment).filter(LessonTeacherAssignment.cancelled_at.is_(None),
                                                              LessonTeacherAssignment.group_id.in_({UUID(l.groupId) for l in cancellable}),
                                                              LessonTeacherAssignment.lesson_date.in_({l.date.isoformat() for l in cancellable})).all())
        by_key = {(str(a.group_id), a.lesson_id, a.lesson_date): a for a in live}
        found = [(l, by_key[(l.groupId, l.lessonId, l.date.isoformat())]) for l in cancellable if (l.groupId, l.lessonId, l.date.isoformat()) in by_key]
        if not found:
            return None
        names = {u.id: short_name(u) for u in self.db.query(User).filter(User.id.in_({a.teacher_id for _l, a in found})).all()}
        lines = [f"{_dm(l.date)} · {l.groupName} · {l.startTime}–{l.endTime} · {names.get(a.teacher_id) or 'преподаватель'}" for l, a in found]
        return f"Замены на отменяемых уроках снимутся и при отмене выходного не вернутся: {len(found)} ({'; '.join(lines)})"

    @staticmethod
    def _check_range(req: DayOffDates) -> None:
        if req.dateTo > bc.business_today() + timedelta(days=MAX_AHEAD_DAYS):
            raise unprocessable("DAY_OFF_TOO_FAR", "Выходной можно назначить не дальше чем на год вперёд")

    # ---------------------------------------------------------------------------------------------- create / apply

    def create(self, org_id: str, actor_id: str, req: DayOffRequest) -> DayOffApplied:
        """The day off + the cancellation of every lesson that can be cancelled.  The same range and reason among the LIVE days off is that day off (it is continued, not
        duplicated).  Each lesson is its own (usual) cancellation and commit: a lesson that was started a second ago, or one an exam is attached to, lands in ``blocked``
        and the others go on; when exam-service does not answer the loop stops and the rest waits in ``blocked`` for ``apply``."""
        self._check_range(req)
        from sqlalchemy.exc import OperationalError

        from .payments_service import CONCURRENT_EDIT_MESSAGE, is_deadlock

        try:
            row = self._live_row(org_id, actor_id, req)
        except OperationalError as exc:          # ALGO-72 А15: the lock of the centre met a deadlock (a batch of openings, a change of the settings): 409 «повторите», never 500; any other failure goes on as before
            if not is_deadlock(exc):
                raise
            self.db.rollback()
            raise conflict("CONCURRENT_EDIT", CONCURRENT_EDIT_MESSAGE) from exc
        return self._apply(org_id, actor_id, row.id)

    def _live_row(self, org_id: str, actor_id: str, req: DayOffRequest) -> OrgDayOff:
        """W1 S10 (Д26): the live day off of this range - found or given, under the lock of the centre (two windows / a retry after a dropped connection do not give it twice; the
        partial unique index is the backstop).  The same range with ANOTHER reason is refused: one range, one live day off."""
        def live() -> Optional[OrgDayOff]:
            return (self.db.query(OrgDayOff).filter(OrgDayOff.org_id == org_id, OrgDayOff.voided_at.is_(None), OrgDayOff.date_from == req.dateFrom,
                                                    OrgDayOff.date_to == req.dateTo).order_by(OrgDayOff.created_at, OrgDayOff.id).first())

        def same(found: OrgDayOff) -> OrgDayOff:
            if found.reason != req.reason:
                raise conflict("DAY_OFF_EXISTS", f"На эти даты уже назначен выходной «{found.reason}»: отмените его или назначьте на другие даты")
            return found

        self.db.query(Organization.id).filter(Organization.id == org_id).with_for_update(key_share=True).first()       # FOR NO KEY UPDATE: the foreign key of the new row does not wait for it
        found = live()
        if found is not None:
            self.db.rollback()
            return same(found)
        row = OrgDayOff(org_id=UUID(str(org_id)), date_from=req.dateFrom, date_to=req.dateTo, reason=req.reason, created_by=UUID(str(actor_id)))
        self.db.add(row)
        try:
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            found = live()
            if found is None:
                raise
            return same(found)
        return row

    def apply(self, org_id: str, actor_id: str, day_off_id: UUID) -> DayOffApplied:
        """Finish a day off (idempotent): what is cancelled stays, the rest is tried again."""
        row = self.db.query(OrgDayOff).filter(OrgDayOff.id == day_off_id, OrgDayOff.org_id == org_id).first()
        if row is None:
            raise not_found("DAY_OFF_NOT_FOUND", "Выходной не найден")
        if row.voided_at is not None:
            raise conflict("DAY_OFF_VOIDED", "Этот выходной отменён: назначьте его заново")
        return self._apply(org_id, actor_id, row.id)

    def _apply(self, org_id: str, actor_id: str, day_off_id: UUID) -> DayOffApplied:
        row = self.db.query(OrgDayOff).filter(OrgDayOff.id == day_off_id).one()
        date_from, date_to, reason = row.date_from, row.date_to, row.reason
        found, rows = self._lessons(org_id, date_from, date_to)
        step = self._run(org_id, actor_id, day_off_id, reason, found, rows)
        cancelled, blocked, converted, down = step.cancelled, step.blocked, step.converted, step.down
        logger.info("day off applied org=%s id=%s %s..%s cancelled=%d blocked=%d converted=%d", org_id, day_off_id, date_from, date_to, len(cancelled), len(blocked), len(converted))
        row = self.db.query(OrgDayOff).filter(OrgDayOff.id == day_off_id).one()
        marked = True
        if bool(row.incomplete) != down:                                  # W1 S10 (Д6): «не завершён» lives on the server, a reloaded panel still shows «Продолжить»
            marked = self._set_incomplete(day_off_id, down)               # ALGO-72 А4: written again when the database refuses (three tries); the answer below says ``complete`` by the step itself
            row = self.db.query(OrgDayOff).filter(OrgDayOff.id == day_off_id).one()
        out = self._out(row)
        way_out = ""
        if not marked:                                                    # VI-7 (А4): the mark did not reach the database - the answer tells it by the step (``incomplete`` as the step says) and gives the way out in words
            out = out.model_copy(update={"incomplete": down})
            way_out = " Отметка «не завершён» не сохранилась: обновите страницу и нажмите «Продолжить»." if down else ""          # the way out goes into the sentence the screen already shows (``summary``)
        return DayOffApplied(dayOff=out, cancelled=cancelled, blocked=blocked, converted=converted, keptWaiting=step.kept_waiting, alreadyCancelled=step.already, complete=not down,
                             summary=applied_summary(len(cancelled), len(converted), len(blocked)) + way_out)

    def _run(self, org_id: str, actor_id: str, day_off_id: UUID, reason: str, found, rows, past: bool = False) -> "DayOffStep":
        """THE step of a day off over ``found`` lessons: a cancellation that WAITS (``unconfirmed``) is turned into a holiday, a confirmed one «по вине центра» is left (and counted in ``kept``), a waiting one of a
        one-off lesson is left waiting (``kept_waiting``), a cancelled one is skipped, the others go through the usual cancellation.  The day off itself and ``apply_to_lesson`` (a lesson that appears after the day
        off) both walk through it: one road, no copy.  A row that was read as waiting and changed before the lock is read again (FIX1 СФ7): what it is NOW decides where it is counted."""
        step = DayOffStep()
        row_ids = {key: sa.inspect(row).identity[0] for key, row in rows.items()}          # FIX2 Ф2-1: the ids BEFORE any commit / rollback of this loop: a row that is gone (given back by another session) is never touched through an object that went stale
        for group, occurrence in found:
            row_id = row_ids.get((group.id, occurrence["id"], occurrence["occurrenceDate"]))
            existing = self._reread(row_id)                 # what the row is NOW (a commit of this loop expired the objects; another session may have changed or deleted it)
            stand = self._stand(existing, occurrence)
            raced = False
            if stand == self.CONVERT and self._period_open(org_id, group, occurrence["id"], occurrence["occurrenceDate"], existing):
                if self._convert(row_id, occurrence, group, day_off_id, reason, actor_id):
                    step.converted.append(self._item(group, occurrence))
                    continue
                existing = self._reread(row_id)             # somebody decided it a moment ago: what it is now is not ours to touch
                stand, raced = self._stand(existing, occurrence), True
            if stand == self.KEPT:                          # the students keep the recalculation: the preview said so (the row is confirmed «по вине центра» NOW)
                step.kept.append(self._item(group, occurrence))
            elif stand == self.ONE_OFF:
                step.kept_waiting.append(self._waiting_item(group, occurrence))
            elif stand == self.CONVERT:                     # waiting: in the closed month of its teacher - or it was changed under our hands and waits again (FIX2 Ф2-2: the month is open, the text says what happened)
                closed = not self._period_open(org_id, group, occurrence["id"], occurrence["occurrenceDate"], existing)
                step.blocked.append(self._item(group, occurrence, self.OLD_CONVERT if (closed or not raced) else self.RACED))
            elif stand == self.ALREADY:
                step.already += 1
            else:                                           # no cancellation (any more): the usual road
                why = self._blocker(org_id, group, occurrence, existing, ask_exams=False, past=past)
                if why == self.PAST:
                    continue
                if why is None and step.down:
                    why = EXAM_DOWN
                if why is None:
                    why = self._cancel(org_id, actor_id, group, occurrence, reason, day_off_id)
                    step.down = step.down or why is EXAM_DOWN
                (step.blocked if why else step.cancelled).append(self._item(group, occurrence, why))
        if step.cancelled or step.converted:
            self._retire(org_id, actor_id, day_off_id, reason, {group.id for group, _occurrence in found})
        return step

    def _retire(self, org_id: str, actor_id: str, day_off_id: UUID, reason: str, groups: Set[Any]) -> None:
        """Д-2а 2.4: ONCE after the cycle, in a transaction of its own (every lesson of the cycle committed by itself): the records that stood on money handed out and do not act any more (the cancelled lessons lowered what the
        accounts owe) are taken back.  A failure is logged with its trace and rolled back - the day off stands as it was committed; the next write of the family retires the same records (``IssuedWatch``)."""
        from . import issued_check
        from .payments_service import is_deadlock

        for attempt in (1, 2):          # REL-2 п.5: ONE more try when the locks of the retirement met a deadlock with a write in flight (the same locks, in the same order, the other side has gone on by now)
            try:
                issued_check.retire(self.db, org_id, groups=list(groups), actor_id=actor_id, what=f"выходной «{reason}»", source={"kind": "day_off", "dayOffId": str(day_off_id)}, lock=True)          # Д-4 п.11: under the locks of the groups that hold a live record - a write in flight is waited for
                self.db.commit()
                return
            except Exception as exc:
                self.db.rollback()
                if attempt == 1 and is_deadlock(exc):
                    continue
                logger.exception("day off %s: the records of the money handed out were not retired", day_off_id)
                return

    def _write_incomplete(self, day_off_id: UUID, value: bool) -> None:
        """One try to write the mark «not applied completely» (a test replaces it to make the database refuse)."""
        self.db.query(OrgDayOff).filter(OrgDayOff.id == day_off_id).update({"incomplete": value})
        self.db.commit()

    def _set_incomplete(self, day_off_id: UUID, value: bool) -> bool:
        """ALGO-72 А4: the ONE helper of both roads (``_apply``, ``apply_to_group``): up to ``FLAG_TRIES`` tries, a rollback and a pause of 0.2-0.5 s between them; after the last failure one ERROR line
        (the day off is not marked, the person is told by the caller) - never a 500 for a mark.  Only a database failure (``OperationalError``) is retried."""
        for attempt in range(1, FLAG_TRIES + 1):
            try:
                self._write_incomplete(day_off_id, value)
                return True
            except OperationalError:
                self.db.rollback()
                if attempt < FLAG_TRIES:
                    _flag_pause()
        logger.error("day off %s: the mark incomplete=%s was not written in %d tries (the database refused)", day_off_id, value, FLAG_TRIES)
        return False

    def _reread(self, row_id: Optional[Any]) -> Optional[GroupAttendance]:
        """The journal row by its id as it is now (``None``: no row, or it is gone - the lesson was given back).  By the id, never through an object that may be stale (FIX2 Ф2-1)."""
        if row_id is None:
            return None
        return self.db.query(GroupAttendance).filter(GroupAttendance.id == row_id).populate_existing().first()

    def apply_to_lesson(self, org_id: str, actor_id: str, group_id: Any, lesson_id: str, date_from: date, date_to: Optional[date] = None, *, allow_past: bool = False) -> List[str]:
        """A WEEKLY lesson that appears after a day off was given (a new slot, or a revision that moves a series onto a new day / time): its occurrences from ``date_from`` that fall into a
        LIVE day off of the centre are cancelled by the same step as the day off's own lessons (``_run``: the usual cancellation, kind ``holiday``, ``day_off_id``, «Выходной (…)»);
        what is already cancelled stays.  Returns the warnings of the answer (``DAY_OFF_CANCELLED`` / ``DAY_OFF_NOT_CANCELLED``: «не удалось … отмените вручную»).  A one-off lesson
        never comes here: it is a deliberate lesson (a make-up), only ``warnings_for_date`` tells the author about the day off."""
        live = (self.db.query(OrgDayOff).filter(OrgDayOff.org_id == org_id, OrgDayOff.voided_at.is_(None), OrgDayOff.date_to >= date_from)
                .order_by(OrgDayOff.created_at, OrgDayOff.id).all())
        warnings: List[Dict[str, str]] = []
        for day_off in live:
            first, last = max(day_off.date_from, date_from), day_off.date_to if date_to is None else min(day_off.date_to, date_to)
            if last < first:
                continue
            found, rows = self._lessons(org_id, first, last, group_id)
            found = [(g, o) for g, o in found if o["id"] == lesson_id]
            step = self._run(org_id, actor_id, day_off.id, day_off.reason, found, rows, past=allow_past)
            cancelled, blocked, converted = step.cancelled, step.blocked, step.converted
            warnings += [{"code": "DAY_OFF_CANCELLED", "message": cancelled_text(item.date, day_off.reason)} for item in cancelled]
            warnings += [{"code": "DAY_OFF_CONVERTED", "message": converted_text(item.date, day_off.reason)} for item in converted]
            warnings += [{"code": "DAY_OFF_NOT_CANCELLED", "message": not_cancelled_text(item.date, day_off.reason, item.reason)} for item in blocked]
        return warnings

    def apply_to_group(self, org_id: str, actor_id: str, group_id: Any) -> List[Dict[str, str]]:
        """W1 S10 (Д7): a group that comes back from the archive meets the live days off of the centre from today on: its lessons that fall into them are cancelled by the same
        step (``_run``).  R3 11: nothing fails silently - a day off that could not be applied (an error, the exam-service down) is marked ``incomplete`` («Продолжить» finishes it) and the
        answer carries ``DAY_OFF_NOT_APPLIED``; a lesson that stays comes back as ``DAY_OFF_NOT_CANCELLED``.  Returns the warnings."""
        today = bc.business_today()
        live = (self.db.query(OrgDayOff).filter(OrgDayOff.org_id == org_id, OrgDayOff.voided_at.is_(None), OrgDayOff.date_to >= today)
                .order_by(OrgDayOff.created_at, OrgDayOff.id).all())
        warnings: List[Dict[str, str]] = []
        for day_off in [(d.id, d.reason, d.date_from, d.date_to) for d in live]:
            day_off_id, reason, first_day, last_day = day_off
            unfinished = False
            try:
                found, rows = self._lessons(org_id, max(first_day, today), last_day, group_id)
                step = self._run(org_id, actor_id, day_off_id, reason, found, rows)
                warnings += [{"code": "DAY_OFF_NOT_CANCELLED", "message": not_cancelled_text(item.date, reason, item.reason)} for item in step.blocked if not item._exam_down]
                unfinished = step.down
            except Exception:
                self.db.rollback()
                logger.exception("restore: the day off %s was not applied to group %s", day_off_id, group_id)
                unfinished = True
            if unfinished:
                self._set_incomplete(day_off_id, True)            # ALGO-72 А4: three tries; when all fail - an ERROR line, the person gets the same warning
                warnings.append({"code": "DAY_OFF_NOT_APPLIED", "message": f"Выходной «{reason}» ({_dm(first_day)}–{_dm(last_day)}) не применён к урокам вернувшейся группы полностью: откройте «Выходные дни» и нажмите «Продолжить»"})
        return warnings

    def warnings_for_date(self, org_id: str, day: date) -> List[Dict[str, str]]:
        """A one-off lesson or a MOVE onto a date of a live day off is allowed (a make-up, a deliberate lesson): the author only gets the warning ``DAY_OFF``."""
        found = self.for_date(org_id, day).dayOff
        return [{"code": "DAY_OFF", "message": on_day_off_text(day, found.reason)}] if found else []

    def _convert(self, row_id: Any, occurrence: Dict[str, Any], group: Group, day_off_id: UUID, reason: str, actor_id: str) -> bool:
        """A cancellation that WAITS for the owner's decision on a date of the day off: the day is a holiday whoever cancelled the lesson, and a holiday needs no confirmation (audited; it carries no money
        either way).  The row is locked and read again (a second writer may have confirmed it), ``day_off_id`` is set (the day off owns it now: «Отменить выходной» and the day-off checks see it).
        ``False``: it was not convertible any more."""
        row = self.db.query(GroupAttendance).filter(GroupAttendance.id == row_id).with_for_update().populate_existing().first()
        if self._stand(row, occurrence) != self.CONVERT:
            self.db.rollback()
            return False
        self._convert_row(row, group, day_off_id, reason, actor_id)
        self.db.commit()
        return True

    def _convert_row(self, row: GroupAttendance, group: Group, day_off_id: UUID, reason: str, actor_id: Any) -> None:
        """THE conversion of a waiting cancellation into a holiday (the row is locked and convertible; no commit)."""
        row.converted_from_kind = UNCONFIRMED          # the marker: what it WAS - «Отменить выходной» gives it back
        row.cancellation_kind = HOLIDAY
        row.day_off_id = day_off_id
        row.version = int(row.version or 1) + 1
        self.db.add(GroupAttendanceAudit(
            attendance_id=row.id, org_id=row.org_id, group_id=row.group_id, actor_id=UUID(str(actor_id)), action="corrected", before_status="cancelled",
            after_status="cancelled", before_records={}, after_records={}, correction_reason=lesson_reason_text(reason)[:500],
            cancellation_reason=row.cancellation_reason, details={"cancellation_kind": {"from": UNCONFIRMED, "to": HOLIDAY}, "day_off_id": str(day_off_id)}))
        self._journal_kind(group, row, actor_id, UNCONFIRMED, HOLIDAY, f"Выходной «{reason}»: отмена урока стала «праздник», подтверждать её не нужно", DAY_OFF_KIND, day_off_name=reason)      # #157 A3 (LESSONS 47): the kind moved - the journal says so

    def _journal_kind(self, group: Optional[Group], att: GroupAttendance, actor_id: Any, before: str, after: str, text: str, trigger: str, day_off_name: Optional[str] = None) -> None:
        """#157 A3: a day off turned the kind of a waiting cancellation (or gave it back): one record of the journal «Замены» (``KIND_CHANGED``, author - whoever made / cancelled the day off)."""
        if group is None:
            return
        from .lesson_substitutions import Substitutions  # lazy: it imports this module

        Substitutions(self.svc).record_kind_change(group, att.lesson_id, date.fromisoformat(att.lesson_date), UUID(str(actor_id)), before, after, text[:500], trigger=trigger, day_off_name=day_off_name)

    def _cancel(self, org_id: str, actor_id: str, group: Group, occurrence: Dict[str, Any], reason: str, day_off_id: UUID) -> Optional[str]:
        """The usual cancellation (``Substitutions.cancel_lesson``), kind ``holiday``, of a lesson that has no journal row (a started one is never touched: the row is read again
        under the lock).  ``None`` = done, else the reason it was refused (``EXAM_DOWN``: stop asking)."""
        from .lesson_substitutions import Substitutions  # lazy: it imports this module

        try:
            subs = Substitutions(self.svc)
            subs.exam_preflight(org_id, group.id, occurrence["id"], occurrence["occurrenceDate"], "")       # Wave B P4 (SV-15): before the group is locked
            subs.cancel_lesson(org_id, actor_id, group.id, occurrence["id"], date.fromisoformat(occurrence["occurrenceDate"]),
                               reason=lesson_reason_text(reason), kind=HOLIDAY, day_off_id=day_off_id, money_right=True)      # a day off is the money-right holder's: the kind is ``holiday`` whatever the time
            self.db.commit()
        except RuntimeError:
            self.db.rollback()
            return EXAM_DOWN
        except (ValueError, PermissionError) as exc:
            self.db.rollback()
            return str(exc)
        except HTTPException as exc:
            self.db.rollback()
            detail = exc.detail
            if isinstance(detail, dict) and detail.get("code") == "EXAM_SERVICE_UNAVAILABLE":
                return EXAM_DOWN
            if isinstance(detail, dict) and detail.get("code") == "ALREADY_CANCELLED":     # another apply (a second window) cancelled it a moment ago: it is done
                return None
            return detail.get("message") if isinstance(detail, dict) else str(detail)
        except Exception:     # one lesson must not stop the others
            self.db.rollback()
            logger.exception("day off: lesson %s of group %s was not cancelled", occurrence.get("id"), group.id)
            return "Не удалось отменить урок"
        try:             # R3 11: AFTER the commit and OUTSIDE the try above - whatever happens here never turns a committed cancellation into «Не удалось отменить урок»
            exam_release.release_pending(self.svc, org_id, group.id)        # a failure is retried by the background task / the next write to the group
        except Exception:
            self.db.rollback()
            logger.exception("day off: the release of the exams of lesson %s of group %s is left for the retry", occurrence.get("id"), group.id)
        return None

    # ---------------------------------------------------------------------------------------------- void

    def void(self, org_id: str, actor_id: str, actor_role: str, day_off_id: UUID, *, dry_run: bool = False) -> DayOffVoided:
        """«Отменить выходной»: the lessons THIS day off cancelled come back when they are still in the future and unchanged since (the row is as the cancellation made
        it: version 1, kind ``holiday``) and no other live day off covers the date; every other one is listed with the reason and stays cancelled.  What comes back is
        recorded (``restored`` of the day off + a ``group_audit`` row per group) BEFORE the cancellation rows are deleted."""
        row = self.db.query(OrgDayOff).filter(OrgDayOff.id == day_off_id, OrgDayOff.org_id == org_id).with_for_update().first()
        if row is None:
            raise not_found("DAY_OFF_NOT_FOUND", "Выходной не найден")
        if row.voided_at is not None:
            raise conflict("DAY_OFF_VOIDED", "Этот выходной уже отменён")
        today = bc.business_today()
        others = (self.db.query(OrgDayOff).filter(OrgDayOff.org_id == org_id, OrgDayOff.voided_at.is_(None), OrgDayOff.id != row.id).all())
        groups = {g.id: g for g in self.db.query(Group).filter(Group.org_id == org_id)}
        atts = (self.db.query(GroupAttendance).filter(GroupAttendance.org_id == org_id, GroupAttendance.day_off_id == row.id)
                .order_by(GroupAttendance.lesson_date, GroupAttendance.group_id).with_for_update().all())
        names = self._names(a.marked_by for a in atts)
        restored: List[DayOffLesson] = []
        kept: List[DayOffLesson] = []
        trace: List[Dict[str, Any]] = []
        doomed: List[GroupAttendance] = []
        lines = self._preload_lines(atts, groups)          # the schedule of every (group, day) of the rows read ONCE: the times of the lines
        for att in atts:
            group = groups.get(att.group_id)
            day = date.fromisoformat(att.lesson_date)
            item = self._att_item(att, group, lines)
            if att.converted_from_kind == CENTRE and att.status == LessonAttendanceStatus.CANCELLED.value:
                # FIX1 СФ8 (a row of the OLD rule: a day off once turned a confirmed «по вине центра» into a holiday): voiding gives the kind back - letting it go as a holiday would take the recalculation away for ever; it goes back EVEN in a closed month (decision FIX2 Ф2-4: otherwise the recalculation already given to the students would be lost; the saved sheet does not change)
                item.reason, item.code = "Остаётся отменённым по вине центра", KEPT_CENTRE_BACK
                if not dry_run:
                    self._revert_conversion(att, row, actor_id, group)
                kept.append(item)
                continue
            if att.converted_from_kind == UNCONFIRMED and att.status == LessonAttendanceStatus.CANCELLED.value:
                covering = next((o for o in others if o.date_from <= day <= o.date_to), None)
                if covering is not None:
                    item.reason, item.code = "Дата входит в другой выходной", KEPT_OTHER_DAY_OFF
                    if not dry_run:
                        att.day_off_id = covering.id           # the covering day off wins: holiday under THAT one (the marker stays: voiding it gives the kind back); the reason is the author's own
                elif group is not None and not self._period_open(org_id, group, att.lesson_id, att.lesson_date, att):
                    item.reason, item.code = self.PERIOD_CLOSED_KEPT, KEPT_PERIOD_CLOSED          # the closed month of its teacher is not given a waiting cancellation back (the same check as the conversion, the dry run says what the real run does)
                    if not dry_run:
                        self._release(att, row, actor_id, "ждущая отмена осталась «праздник»: месяц зарплаты закрыт")
                else:
                    item.reason, item.code = "Ручная отмена: вернулась в «Ждут решения»", KEPT_WAITING_AGAIN
                    if not dry_run:
                        self._revert_conversion(att, row, actor_id, group)
                kept.append(item)
                continue
            why = self._not_restorable(att, today, group)
            code = KEPT_NOT_RESTORABLE
            if why is None and day == today and self._started_today(group, att, lines):
                why, code = "Урок сегодня уже начался: остаётся отменённым", KEPT_STARTED          # W1 S10+ (Д17): a lesson of today whose time has passed does not come back as a «пропущенный»
            held = next((o for o in others if o.date_from <= day <= o.date_to), None)
            covering = held if why is None else None
            if covering is not None:
                why, code = "Дата входит в другой выходной", KEPT_OTHER_DAY_OFF
                if not dry_run:
                    att.cancellation_reason = lesson_reason_text(covering.reason)          # the reason the students read is the one of the day off that holds the date now (R3 17)
                    att.day_off_id = covering.id            # W1 S10 (Д4): the lesson stays cancelled and now belongs to the day off that still holds the date (cancelling THAT one gives it back)
            if why:
                item.reason, item.code = why, code
                if covering is None and code in (KEPT_NOT_RESTORABLE, KEPT_STARTED) and att.cancellation_reason != lesson_reason_text(row.reason):
                    item.reason, item.code = HAND_TEXT, KEPT_HAND          # DAYOFF-2А С8в: cancelled BY HAND on the date of the day off (the day off's own lessons carry its reason): it stays because it is the hand's, not because it «начался»
                if not dry_run and covering is None and att.status == LessonAttendanceStatus.CANCELLED.value:
                    if held is not None:
                        att.day_off_id = held.id          # another live day off holds the date: the lesson belongs to it (as a hand cancellation on that date would)
                    else:
                        self._release(att, row, actor_id, "урок остался отменённым как «праздник»")          # DAYOFF-1: a cancelled lesson of a day off that is gone is an ordinary hand cancellation (not «Урок отменён выходным»)
                kept.append(item)
                continue
            restored.append(item)
            doomed.append(att)
            trace.append({"groupId": item.groupId, "groupName": item.groupName, "lessonId": item.lessonId, "date": att.lesson_date,
                          "cancelledBy": names.get(att.marked_by), "cancelledAt": att.created_at.isoformat() if att.created_at else None,
                          "reason": att.cancellation_reason})
        if not dry_run:
            row.restored = trace
            row.voided_at = bc.utc_now()
            row.voided_by = UUID(str(actor_id))
            by_group: Dict[Any, List[Dict[str, Any]]] = {}
            for entry, att in zip(trace, doomed):
                by_group.setdefault(att.group_id, []).append(entry)
            for group_id, entries in by_group.items():
                self.db.add(GroupAudit(
                    org_id=UUID(str(org_id)), group_id=group_id, actor_id=UUID(str(actor_id)),
                    actor_role=actor_role if actor_role in ("owner", "admin", "teacher") else "admin", action="day_off_voided",
                    snapshot={"day_off_id": str(row.id), "reason": row.reason, "dateFrom": row.date_from.isoformat(), "dateTo": row.date_to.isoformat(), "restored": entries}))
            self.db.flush()
            warnings = self._substitutes_not_restored(doomed, groups, lines, by_day_off=True)
            from .lesson_substitutions import mark_substitutions_not_restored, reopen_requests_closed_by_day_off

            reopen_requests_closed_by_day_off(self.svc, row, doomed, UUID(str(actor_id)))          # W1 S10+ (Д28); #157 A4: every request it closed learns the day off is gone
            mark_substitutions_not_restored(self.svc, row, doomed, UUID(str(actor_id)))            # #157 A4: so does every substitution it took off and did not give back
            for att in doomed:
                self.db.delete(att)
            self.db.commit()
            logger.info("day off voided org=%s id=%s restored=%d kept=%d", org_id, row.id, len(restored), len(kept))
            row = self.db.query(OrgDayOff).filter(OrgDayOff.id == day_off_id).one()
        else:
            warnings = self._substitutes_not_restored(doomed, groups, lines, by_day_off=True)
        waiting = sum(1 for k in kept if k.code == KEPT_WAITING_AGAIN)
        return DayOffVoided(dayOff=self._out(row), restored=restored, kept=kept, dryRun=dry_run, warnings=warnings,
                            summary=void_summary(len(restored), waiting, len(kept) - waiting, dry_run=dry_run),
                            examsNote=EXAMS_NOTE_VOID if restored else "")

    def _release(self, att: GroupAttendance, day_off: OrgDayOff, actor_id: str, why: str) -> None:
        """DAYOFF-1: a cancelled lesson of THIS day off that stays cancelled when the day off is voided is let go: no day off, no marker - an ordinary hand cancellation «праздник» (audited)."""
        att.day_off_id, att.converted_from_kind = None, None
        att.version = int(att.version or 1) + 1
        self.db.add(GroupAttendanceAudit(
            attendance_id=att.id, org_id=att.org_id, group_id=att.group_id, actor_id=UUID(str(actor_id)), action="corrected", before_status="cancelled", after_status="cancelled",
            before_records={}, after_records={}, correction_reason=f"Выходной «{day_off.reason}» отменён: {why}"[:500], cancellation_reason=att.cancellation_reason,
            details={"cancellation_kind": {"from": att.cancellation_kind, "to": att.cancellation_kind}, "day_off_released": str(day_off.id)}))

    def _revert_conversion(self, att: GroupAttendance, day_off: OrgDayOff, actor_id: str, group: Optional[Group] = None) -> None:
        """A waiting cancellation that THIS day off turned into a holiday goes back to waiting (``unconfirmed``), without a day off, with its own reason; it stays cancelled (audited)."""
        before = att.cancellation_kind
        was_centre = att.converted_from_kind == CENTRE          # FIX1 СФ8: a row of the old rule, a confirmed «по вине центра» that a day off had turned into a holiday
        att.cancellation_kind, att.day_off_id, att.converted_from_kind = att.converted_from_kind, None, None
        att.version = int(att.version or 1) + 1
        self.db.add(GroupAttendanceAudit(
            attendance_id=att.id, org_id=att.org_id, group_id=att.group_id, actor_id=UUID(str(actor_id)), action="corrected", before_status="cancelled", after_status="cancelled",
            before_records={}, after_records={},
            correction_reason=(f"Выходной «{day_off.reason}» отменён: " + ("отмена снова «по вине центра»" if was_centre else "ждущая отмена снова ждёт решения"))[:500], cancellation_reason=att.cancellation_reason,
            details={"cancellation_kind": {"from": before, "to": att.cancellation_kind}, "day_off_voided": str(day_off.id)}))
        if was_centre:
            return          # the audit row above is the trace: the journal «Замены» has no word for this kind of return
        self._journal_kind(group, att, actor_id, before, att.cancellation_kind, f"Выходной «{day_off.reason}» отменён: отмена урока снова ждёт подтверждения", DAY_OFF_VOID_KIND, day_off_name=day_off.reason)      # #157 A3

    def _started_today(self, group: Optional[Group], att: GroupAttendance, lines: Dict[Any, Dict[str, Any]]) -> bool:
        """The lesson of the row is today and its start has passed (a lesson that is gone from the schedule is not «started»)."""
        if group is None:
            return False
        day = date.fromisoformat(att.lesson_date)
        occ = self._occurrence_of(group, att, lines)
        try:
            return bool(occ) and bc.lesson_instant_utc(day, hhmm_to_minutes(occ["startTime"])) <= bc.utc_now()
        except (KeyError, ValueError, AttributeError):
            return False

    def lost_substitution(self, att: GroupAttendance) -> Optional[LessonTeacherAssignment]:
        """THE condition of «the substitute did not come back» (the warning of the answer and the mark in the journal «Замены» both ask it): the assignment the author of THIS cancellation took off
        the lesson - taken off at the moment of the row of this cancellation or after it (``cancelled_at >= att.created_at``: the row is inserted first, the assignment is taken off right after;
        an assignment taken off BEFORE the row, by hand or by an earlier cancellation of the same author that was given back, belongs to nothing of this one) - and no live assignment on the lesson now
        (somebody was assigned again meanwhile = nothing was lost)."""
        if att.created_at is None:
            return None
        asg = (self.db.query(LessonTeacherAssignment).filter(LessonTeacherAssignment.group_id == att.group_id, LessonTeacherAssignment.lesson_id == att.lesson_id,
                                                              LessonTeacherAssignment.lesson_date == att.lesson_date, LessonTeacherAssignment.cancelled_at.isnot(None),
                                                              LessonTeacherAssignment.cancelled_by == att.marked_by, LessonTeacherAssignment.cancelled_at >= att.created_at).order_by(LessonTeacherAssignment.cancelled_at.desc()).first())
        if asg is None or self.db.query(LessonTeacherAssignment.id).filter(LessonTeacherAssignment.group_id == att.group_id, LessonTeacherAssignment.lesson_id == att.lesson_id,
                                                                           LessonTeacherAssignment.lesson_date == att.lesson_date, LessonTeacherAssignment.cancelled_at.is_(None)).first():
            return None
        return asg

    def _substitutes_not_restored(self, doomed: List[GroupAttendance], groups: Dict[Any, Group], lines: Optional[Dict[Any, Dict[str, Any]]] = None, *, by_day_off: bool) -> List[DayOffWarning]:
        """W1: the lessons that come back WITHOUT the substitute the day off took off them (the author of the cancellation took the assignment off in the same step): the administrator
        assigns them again.  ``by_day_off=False`` (the hand return of a cancelled lesson): the same warning, the cause in the text is «при отмене урока»."""
        out: List[DayOffWarning] = []
        lines = {} if lines is None else lines
        for att in doomed:
            asg = self.lost_substitution(att)
            if asg is None:
                continue
            who = short_name(self.db.query(User).filter(User.id == asg.teacher_id).first())          # “Рахимов Т.” as everywhere (LESSONS 48), not the full name
            group = groups.get(att.group_id)
            day = date.fromisoformat(att.lesson_date)
            line = self._att_item(att, group, lines)
            out.append(DayOffWarning(code="SUBSTITUTE_NOT_RESTORED", groupId=str(att.group_id), groupName=line.groupName or None, lessonId=att.lesson_id, date=day, startTime=line.startTime, endTime=line.endTime,
                                     substituteName=who,
                                     message=f"{_dm(day)}{(' — «' + group.name + '»') if group else ''}: замена ({who or 'преподаватель'}) была снята {'выходным' if by_day_off else 'при отмене урока'} и не вернулась — назначьте её заново"))
        return out

    @staticmethod
    def _not_restorable(att: GroupAttendance, today: date, group: Optional[Group]) -> Optional[str]:
        if att.status != LessonAttendanceStatus.CANCELLED.value or att.cancellation_kind != HOLIDAY:
            return "Урок уже изменён после выходного"
        if int(att.version or 1) != 1:
            return "Урок изменён после выходного"
        if date.fromisoformat(att.lesson_date) < today:
            return "Урок уже в прошлом"
        if group is None or group.status != "active":
            return "Группа закрыта"
        return None


class DayOffVoidIn(BaseModel):
    """The optional body of «Отменить выходной» (LEDGER-FREEZE Б1): the list «membership -> debt» the screen saw in the block ``issued`` of the window."""

    confirmDebts: Optional[List[DebtConfirm]] = None
