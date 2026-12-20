"""Rules of the recurring schedule that the operations package adds (LOGIC-B O1 "valid from", O4 inactive intervals, O11 no invented data).

Pure helpers used by ``AuthService._resolved_occurrences_for_group`` plus the creation of a slot / one-off lesson.  The rules:

* a slot has ``validFrom`` (``YYYY-MM-DD``, business date); a day earlier than it has no lesson (INV-O1-1).  A legacy slot without it follows the
  business day of the group's creation and is logged (``schedule_slot_without_valid_from``);
* a lesson whose planned start lies inside an inactive interval of the group (``groups.inactive_intervals``: archived) does not exist;
* a slot without a time is not a lesson (``schedule_slot_without_time``), a room nobody typed stays ``null`` (no "Кабинет 204").
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple
from uuid import uuid4

from sqlalchemy.orm.attributes import flag_modified

from . import business_clock as bc
from .lesson_teachers import BusyItem, LessonTeachers, TeacherBook
from .models import Group
from .ops_rules import (
    conflict,
    group_archived,
    hhmm_to_minutes,
    minutes_overlap,
    normalize_room,
    room_key,
    unprocessable,
)

logger = logging.getLogger(__name__)

VALID_FROM_MAX_AHEAD_DAYS = 365
CHECK_HORIZON_DAYS = 56
ROOM_WARNING_LIMIT = 3
ISO = "%Y-%m-%dT%H:%M:%S"


# ----------------------------------------------------------------------------------------------- validFrom


def legacy_valid_from(group: Group) -> str:
    """A slot without ``validFrom`` (an old writer / a rolled-back image): the business day the group was created."""
    created = getattr(group, "created_at", None)
    if created is None:
        return "0001-01-01"
    return bc.utc_to_business_date(created).isoformat()


_PATTERN_ONLY: contextvars.ContextVar[bool] = contextvars.ContextVar("schedule_pattern_only", default=False)


@contextlib.contextmanager
def ignoring_valid_from():
    """Inside the block every slot is valid from the beginning of time: the group's FULL weekly pattern, as the old code generated it.  Used for the
    denominator of the proration of a partial period («lessons of a full month by the schedule»): ``validFrom`` only says from when a slot
    produces REAL lessons (the numerator), it never shrinks the month."""
    token = _PATTERN_ONLY.set(True)
    try:
        yield
    finally:
        _PATTERN_ONLY.reset(token)


def pattern_only() -> bool:
    """True inside ``ignoring_valid_from``: the FULL pattern of the group (the denominator of a partial period).  Archive intervals do not shrink it (PAY-TAILS R7)."""
    return _PATTERN_ONLY.get()


def _own_valid_from(group: Group, slot: Dict[str, Any], *, warn: bool = True) -> str:
    value = slot.get("validFrom")
    if isinstance(value, str) and len(value) == 10:
        return value
    if warn:
        logger.warning("schedule_slot_without_valid_from group=%s slot=%s", group.id, slot.get("id"))
    return legacy_valid_from(group)


ORIGINAL_SCHEDULE_DAYS = 1          # slots written within a day of the earliest one are the ORIGINAL schedule of the group (an administrator types the days of a new group over a day or two)


class SlotFact(NamedTuple):
    """What ``original_slots`` knows of one weekly slot: its id, ISO weekday, ``validFrom`` (ISO), and the moment (naive UTC) the line ``lesson_added`` of the journal was written (``None`` = no line)."""

    lesson_id: str
    weekday: int
    valid_from: str
    recorded_at: Optional[datetime]


def original_slots(slots: Iterable[SlotFact], stops: Iterable[datetime]) -> Set[str]:
    """ALGO-94 (FIRST_MONTH_THEORY section 8, edition 2): the ids of the weekdays that are the ORIGINAL schedule of the group - the first schedule, written once, that describes the work the group already does.  An agreement
    calls it over the days IT sees (``schedule_composition._seen_slots``, section 13), with the weekday each day had at its first lesson.  ``stops`` = the moments
    the lines ``recurring_end`` of the group were written (a stop with no line is ``datetime.min``: written always).  A day is original when ONE of two holds:

    1. as before: its ``validFrom`` is not later than the earliest ``validFrom`` of the group plus ``ORIGINAL_SCHEDULE_DAYS``;
    2. all at once: it has a line of the journal; it was written (Tashkent calendar day, not 24 hours) not later than the day of the first record of the group plus a day (the first record is the earliest of ALL the days; a day with no
       line counts at 00:00 of its ``validFrom``); no stop of a day of the group was written before it; and its ``validFrom`` is not later than the first date of its weekday from the later of «the day of the record + 1» and the
       earliest ``validFrom`` of the group - the day starts at its first lesson that can still be held."""
    slots = list(slots)
    if not slots:
        return set()
    one = timedelta(days=ORIGINAL_SCHEDULE_DAYS)
    earliest = min(date.fromisoformat(s.valid_from) for s in slots)
    first_record = min(bc.utc_to_business_date(s.recorded_at) if s.recorded_at else date.fromisoformat(s.valid_from) for s in slots)
    stops = list(stops)
    out = {s.lesson_id for s in slots if date.fromisoformat(s.valid_from) <= earliest + one}
    for s in slots:
        if s.lesson_id in out or s.recorded_at is None:
            continue
        written = bc.utc_to_business_date(s.recorded_at)
        if written > first_record + one or any(moment <= s.recorded_at for moment in stops):
            continue
        begin = max(written + one, earliest)
        if date.fromisoformat(s.valid_from) <= begin + timedelta(days=(s.weekday - begin.isoweekday()) % 7):
            out.add(s.lesson_id)
    return out


def slot_valid_from(group: Group, slot: Dict[str, Any]) -> str:
    """From when the slot gives lessons.  (The ORIGINAL schedule of ``schedule_composition`` is NOT this pattern rule any more: it is ``original_slots``.)  In the PATTERN mode (the denominator of a partial month, ``ignoring_valid_from``) the slots of the ORIGINAL schedule - those whose ``validFrom`` is not later than
    the earliest ``validFrom`` of the group plus ``ORIGINAL_SCHEDULE_DAYS`` - count from the beginning of time, as before: a group that opens in the middle of a month still has the whole month by its schedule
    (R3 code №11: Monday typed on 15.10 and Wednesday on 16.10 are one schedule, not a Wednesday «added later»).  A slot added LATER (a new day of the week, Money-1 B4 / ДЫРА-13) counts from its real date:
    adding Tuesday from 01.12 no longer makes the cell of October cheaper (115 000 -> 88 000 after the fact).  The warning about a slot without ``validFrom`` is written for the real schedule only
    (R3 code №18: the denominator is worked out at every run - it was a line in the log each time)."""
    pattern = _PATTERN_ONLY.get()
    own = _own_valid_from(group, slot, warn=not pattern)
    if pattern:
        first = min((_own_valid_from(group, s, warn=False) for s in (getattr(group, "schedule", None) or []) if isinstance(s, dict)), default=own)
        original_until = (date.fromisoformat(first) + timedelta(days=ORIGINAL_SCHEDULE_DAYS)).isoformat()
        return "0001-01-01" if own <= original_until else own
    return own


def slot_has_time(payload: Dict[str, Any]) -> bool:
    ok = bool(payload.get("startTime")) and bool(payload.get("endTime"))
    if not ok:
        logger.info("schedule_slot_without_time payload=%s", {k: payload.get(k) for k in ("dayOfWeek", "startTime", "endTime")})
    return ok


def revised_payload(payload: Dict[str, Any], revisions: Sequence[Any], iso_day: str) -> Dict[str, Any]:
    """The configuration of a weekly slot on ``iso_day``: ``payload`` with every revision that is already in force (``effective_date <= iso_day``, ISO strings compare
    as dates) laid over it in order; a revision without a payload changes nothing."""
    for revision in revisions:
        if revision.effective_date <= iso_day:
            payload = dict(revision.payload or payload)
    return payload


# ------------------------------------------------------------------------------------------ inactive intervals


def parse_intervals(group: Group) -> List[Tuple[datetime, Optional[datetime]]]:
    """The intervals of the group.  An OPEN interval on a group that is ``active`` is a leftover of a restore done by an older image (rollback safety): it is
    treated as closed (at the last update of the row, never before its start)."""
    out: List[Tuple[datetime, Optional[datetime]]] = []
    live = (getattr(group, "status", None) or "active") == "active"
    for item in getattr(group, "inactive_intervals", None) or []:
        if not isinstance(item, dict) or not item.get("from"):
            continue
        try:
            start = datetime.strptime(item["from"], ISO)
            end = datetime.strptime(item["to"], ISO) if item.get("to") else None
        except (TypeError, ValueError):
            continue
        if end is None and live:
            updated = getattr(group, "updated_at", None)
            end = updated if isinstance(updated, datetime) and updated > start else start
        out.append((start, end))
    return out


def lesson_is_inactive(intervals: Sequence[Tuple[datetime, Optional[datetime]]], day: str, start_time: Optional[str]) -> bool:
    """INV-O4-2: the planned START of the lesson lies in an interval [from, to) in which the group is archived."""
    if not intervals:
        return False
    start = hhmm_to_minutes(start_time) if start_time else 0
    instant = bc.lesson_instant_utc(date.fromisoformat(day), start)
    return any(frm <= instant and (to is None or instant < to) for frm, to in intervals)


def archived_at(group: Group) -> Optional[str]:
    """The instant (naive UTC ISO) an archived group was archived: the start of its open interval; ``None`` for a live group."""
    if (group.status or "active") != "archived":
        return None
    for frm, to in reversed(parse_intervals(group)):
        if to is None:
            return frm.strftime(ISO)
    updated = getattr(group, "updated_at", None)  # an archived group without an interval (a row written by an old image)
    return updated.strftime(ISO) if updated else None


def close_open_interval(group: Group, at: datetime, fallback_from: Optional[str] = None) -> bool:
    """Restore: the open interval ends at ``at``.  Returns whether there was one.  A group archived by an older image has no interval: with ``fallback_from``
    (``archived_at()`` read BEFORE the status changed) the interval ``[fallback_from, at)`` is written, so the archived time stays closed for lessons."""
    items = [dict(i) for i in (group.inactive_intervals or [])]
    for item in reversed(items):
        if item.get("to") is None:
            item["to"] = at.strftime(ISO)
            group.inactive_intervals = items
            flag_modified(group, "inactive_intervals")
            return True
    if fallback_from and fallback_from < at.strftime(ISO):
        items.append({"from": fallback_from, "to": at.strftime(ISO)})
        group.inactive_intervals = items
        flag_modified(group, "inactive_intervals")
    return False


def open_interval(group: Group, at: datetime) -> None:
    items = [dict(i) for i in (group.inactive_intervals or [])]
    if not any(i.get("to") is None for i in items):
        items.append({"from": at.strftime(ISO), "to": None})
    group.inactive_intervals = items
    flag_modified(group, "inactive_intervals")


# ================================================================================================== the service


class ScheduleRules:
    """Creation of slots / one-off lessons with the O1 / O11 rules; ``svc`` is the ``AuthService``."""

    def __init__(self, svc) -> None:
        self.svc = svc
        self.db = svc.db

    # ---------------------------------------------------------------------------------------- helpers
    def _lock_group(self, group: Group) -> Group:
        locked = (
            self.db.query(Group).filter(Group.id == group.id, Group.org_id == group.org_id).with_for_update().populate_existing().first()
        )
        if locked is None:
            raise ValueError("Группа не найдена")
        return locked

    @staticmethod
    def archived_error():
        return group_archived()

    def _candidate_dates(self, day_of_week: int, first: date, count: int = 8) -> List[date]:
        offset = (day_of_week - first.isoweekday()) % 7
        start = first + timedelta(days=offset)
        return [start + timedelta(days=7 * i) for i in range(count) if (start + timedelta(days=7 * i)) <= first + timedelta(days=CHECK_HORIZON_DAYS - 1)]

    def _items(self, group: Group, lesson_id: str, dates: Sequence[date], start: str, end: str) -> List[BusyItem]:
        s, e = hhmm_to_minutes(start), hhmm_to_minutes(end)
        return [BusyItem(d.isoformat(), s, e, start, end, str(group.id), group.name, lesson_id) for d in dates]

    # ------------------------------------------------------------------------------------ room warnings
    def room_warnings(self, group: Group, lesson_id: str, items: Sequence[BusyItem], room: Optional[str], fmt: Optional[str]) -> List[Dict[str, str]]:
        """``ROOM_BUSY`` (a warning, never a refusal): the same non-empty room (case / spaces ignored) is busy at an overlapping time.
        Only ``offline`` lessons."""
        key = room_key(room)
        if not key or (fmt or "offline") != "offline" or not items:
            return []
        d_from = date.fromisoformat(min(i.date for i in items))
        d_to = date.fromisoformat(max(i.date for i in items))
        others = self.db.query(Group).filter(Group.org_id == group.org_id, Group.status == "active", Group.id != group.id).all()
        if not others:
            return []
        preload = self.svc._preload_schedule_data([g.id for g in others], date_from=d_from, date_to=d_to)
        wanted = {i.date: i for i in items}
        seen: List[str] = []
        for other in others:
            for occ in self.svc._resolved_occurrences_for_group(other, date_from=d_from, date_to=d_to, preloaded=preload):
                mine = wanted.get(occ["occurrenceDate"])
                if mine is None or (occ.get("format") or "offline") != "offline" or room_key(occ.get("room")) != key:
                    continue
                try:
                    if minutes_overlap(mine.start, mine.end, hhmm_to_minutes(occ["startTime"]), hhmm_to_minutes(occ["endTime"])):
                        if other.name not in seen:
                            seen.append(other.name)
                except (KeyError, ValueError, AttributeError):
                    continue
        shown = normalize_room(room)
        return [{"code": "ROOM_BUSY", "message": f"Кабинет «{shown}» в это время занят группой «{name}»"} for name in seen[:ROOM_WARNING_LIMIT]]

    def warnings_for(self, group: Group, lesson_id: str, dates: Sequence[date], payload: Dict[str, Any]) -> List[Dict[str, str]]:
        """``ROOM_BUSY`` warnings of a transfer / a new version of the schedule for the given dates of one lesson."""
        if not dates or not payload.get("startTime") or not payload.get("endTime"):
            return []
        items = self._items(group, lesson_id, list(dates), payload["startTime"], payload["endTime"])
        return self.room_warnings(group, lesson_id, items, payload.get("room"), payload.get("format"))

    # ----------------------------------------------------------------------------------- recurring slot
    def create_lesson(self, org_id: str, req, *, actor_id: str, is_org_admin: bool):
        """``POST /org/schedule/lessons`` (SPEC 4.1, O1 / O11)."""
        from .ops_schemas import ScheduleLessonResponseB
        from .days_off import DaysOffService

        group = self.svc._require_group_access(org_id, req.groupId, actor_id=actor_id, is_org_admin=is_org_admin)
        group = self._lock_group(group)  # the JSON slot list is written under the lock: no lost slot (O1.R4)
        if group.status != "active":
            raise self.archived_error()
        start_minutes, _ = self.svc._validate_lesson_time_range(req.startTime, req.endTime)
        now = bc.business_now()
        today = now.date()
        valid_from = getattr(req, "validFrom", None) or today
        if valid_from < today:
            raise unprocessable("VALID_FROM_PAST", "Дата начала не может быть в прошлом")
        if valid_from > today + timedelta(days=VALID_FROM_MAX_AHEAD_DAYS):
            raise unprocessable("VALID_FROM_RANGE", "Дата начала не может быть позже чем через 365 дней")
        if valid_from == today and req.dayOfWeek == today.isoweekday() and start_minutes < now.hour * 60 + now.minute:
            raise ValueError(
                "Нельзя запланировать урок на прошедшее время сегодняшнего дня "
                f"(текущее время: {now.strftime('%H:%M')})"
            )
        fmt = req.format or "offline"
        if fmt not in {"offline", "online"}:
            raise ValueError("Формат урока должен быть offline или online")
        room = normalize_room(req.room)
        from .series_decisions import SeriesDecisions

        series = SeriesDecisions(self.svc)
        monthly = series.is_monthly(org_id, valid_from)          # LEDGER-FREEZE В1: a weekly slot of a centre that counts by the month has a record of the decisions about its new lessons with the choice of whoever adds it; Г1-г: a slot of ANY other way has one too (see below)
        decides, role = series.check_request(org_id, actor_id, getattr(req, "studentsDecision", None), getattr(req, "payrollDecision", None)) if monthly else (False, "")

        # an equal slot (day + start + end) that is still running is a double click, whatever the teacher
        for slot in group.schedule or []:
            if not isinstance(slot, dict):
                continue
            lesson_id = self.svc._lesson_id_for_slot(group, slot)
            ended = self.svc._recurring_end_override(group, lesson_id)
            if ended and ended.effective_date <= valid_from.isoformat():
                continue
            config = self.svc._configured_schedule_payload_as_of(group, lesson_id, valid_from)
            if (config.get("dayOfWeek"), config.get("startTime"), config.get("endTime")) == (req.dayOfWeek, req.startTime, req.endTime):
                raise conflict("DUPLICATE_SLOT", "Такой урок уже есть в расписании группы")

        new_id = f"lesson-{uuid4().hex[:10]}"
        new_slot = {
            "id": new_id,
            "dayOfWeek": req.dayOfWeek,
            "startTime": req.startTime,
            "endTime": req.endTime,
            "subject": req.subject or "Математика",
            "room": room,
            "format": fmt,
            "color": req.color or "blue",
            "topic": req.topic,
            "validFrom": valid_from.isoformat(),
        }
        dates = self._candidate_dates(req.dayOfWeek, valid_from)
        # today's lesson is checked too (its time has not passed: checked above)
        items = self._items(group, new_id, dates, req.startTime, req.endTime)
        teachers = LessonTeachers(self.svc)
        if group.teacher_id and items:
            teachers.raise_if_busy(teachers.teacher_conflicts(org_id, group.teacher_id, items, ignore={i.key for i in items}),
                                   None)
        warnings = self.room_warnings(group, new_id, items, room, fmt)
        group.schedule = [*(group.schedule or []), new_slot]
        flag_modified(group, "schedule")
        # LESSON-RULES С7: one line of the journal of the group - the owner reads «добавил урок в расписание» in the history (a teacher's own lines only are shown there); the author is always there (Г1-г)
        from .models import GroupAudit

        self.db.add(GroupAudit(org_id=group.org_id, group_id=group.id, actor_id=actor_id, actor_role="admin" if is_org_admin else "teacher", action="lesson_added",
                               assigned_teacher_id=group.teacher_id, created_at=bc.utc_now(),
                               snapshot={"lessonId": new_id, "validFrom": valid_from.isoformat(), "dayOfWeek": req.dayOfWeek, "startTime": req.startTime, "endTime": req.endTime}))
        new_lessons = None
        if monthly:         # LEDGER-FREEZE В1: the record of the decisions is written in the SAME transaction as the slot and its line of the journal (the commit is after it)
            self.db.flush()
            new_lessons = series.on_add(org_id, group, new_id, actor_id, students=getattr(req, "studentsDecision", None), payroll=getattr(req, "payrollDecision", None), decides=decides, role=role)
        else:               # LEDGER-FREEZE Г1-г: EVERY slot added here has a record (the payroll reads the lack of it as «ждёт», the window of the decisions shows records only): a slot of a package centre is «бесплатно / включить» at once
            series.on_add_outside_month(group, new_id, actor_id)
        self.db.commit()
        from . import money_effects as me
        from .ops_schemas import OpsWarning

        # the series does not stay on a day off of the centre that was given before it.  Inside the check of the money handed out the commit above only flushes and ``apply_to_lesson`` commits and rolls back by itself
        # (the exam release): it is done AFTER the real commit (``me.after_commit``) and its sentences are added to the answer then
        deferred = me.is_held(self.db) and not me.is_preview(self.db)
        if not deferred:
            warnings += DaysOffService(self.svc).apply_to_lesson(org_id, actor_id, group.id, new_id, valid_from)
        answer = ScheduleLessonResponseB(
            id=new_id, groupId=str(group.id), groupName=group.name, classLevel=group.class_level or 5,
            subject=new_slot["subject"], dayOfWeek=new_slot["dayOfWeek"], startTime=new_slot["startTime"],
            endTime=new_slot["endTime"], room=room, format=fmt, color=new_slot["color"], topic=new_slot["topic"],
            validFrom=new_slot["validFrom"], warnings=warnings, newLessons=new_lessons,
        )
        if deferred:
            group_id = group.id
            me.after_commit(self.db, lambda: answer.warnings.extend(OpsWarning(**w) for w in DaysOffService(self.svc).apply_to_lesson(org_id, actor_id, group_id, new_id, valid_from)))
        return answer

    # ------------------------------------------------------------------------------------------ one-off
    def create_one_off(self, org_id: str, req, *, actor_id: Optional[str], is_org_admin: bool):
        """``POST /org/schedule/occurrences`` (one lesson on one date).  #154: the lesson has a PURPOSE - ``makeup`` (of a cancelled lesson of the group; the slot is checked by the very function a move
        uses) or ``extra`` (free for the students, the money of the teacher: ``money``); the creation writes the pointer of the cancelled lesson and the audit row."""
        from .models import GroupScheduleOneOffLesson
        from .ops_schemas import ScheduleOccurrenceResponseB
        from .days_off import DaysOffService
        from .lesson_substitutions import one_off_authors
        from .one_off_purpose import MAKEUP, OneOffPurpose, apply_marks
        from uuid import UUID

        if not actor_id:
            raise PermissionError("Не удалось определить автора занятия")
        group = self.svc._require_group_access(org_id, req.groupId, actor_id=actor_id, is_org_admin=is_org_admin)
        group = self._lock_group(group)
        if group.status != "active":
            raise self.archived_error()
        purposes = OneOffPurpose(self.svc)
        actor_role = purposes.actor_role(org_id, actor_id)            # no membership in this centre = 403 before anything is written (LESSONS 17: no default role)
        may_decide = purposes.money_right(org_id, actor_role)
        purpose, money = purposes.check_request(req, manager=is_org_admin, money_right=may_decide)      # #159: ``none`` / ``paid`` only for who may decide the money (read under the lock of the group)
        now = bc.business_now()
        origin = origin_occ = None
        if purpose == MAKEUP:
            origin, origin_occ = purposes.makeup_origin(group, req.madeUpLessonId, req.madeUpDate)         # the row of the cancelled lesson is LOCKED from here on
        elif req.lessonDate < now.date():
            raise ValueError("Нельзя добавить разовый урок на прошедшую дату")
        fmt = req.format or "offline"
        room = normalize_room(req.room if req.room is not None or origin_occ is None else origin_occ.get("room"))       # a make-up keeps the room of the lesson it makes up for
        payload = {
            "dayOfWeek": req.lessonDate.isoweekday(),
            "startTime": req.startTime,
            "endTime": req.endTime,
            "subject": "Математика",
            "room": room,
            "format": fmt,
            "color": req.color or "blue",
            "topic": req.topic,
        }
        start_minutes, end_minutes = self.svc._validate_lesson_time_range(payload["startTime"], payload["endTime"])
        self.svc._validate_schedule_payload(payload)
        if purpose != MAKEUP and req.lessonDate == now.date() and start_minutes < now.hour * 60 + now.minute:
            raise ValueError("Нельзя добавить разовый урок на прошедшее время сегодняшнего дня")
        purposes.require_teacher(group, req.lessonDate, end_minutes)
        lesson_id = f"one-off-{uuid4().hex[:16]}"
        slot_warnings: List[Dict[str, str]] = []
        if purpose == MAKEUP:
            slot_warnings = purposes.makeup_slot(group, origin_occ, req.madeUpDate, req.lessonDate, payload, manager=is_org_admin)
        else:
            slot_warnings = purposes.slot_checks(group, lesson_id, req.lessonDate, payload, manager=is_org_admin)      # #154: GROUP_BUSY / TEACHER_BUSY / STUDENT_BUSY, after the lock of the group
        items = self._items(group, lesson_id, [req.lessonDate], req.startTime, req.endTime)
        warnings = self.room_warnings(group, lesson_id, items, room, fmt) + slot_warnings
        one_off = GroupScheduleOneOffLesson(
            id=lesson_id, org_id=group.org_id, group_id=group.id, lesson_date=req.lessonDate.isoformat(), payload=payload, created_by=UUID(actor_id),
            purpose=purpose, money=money, made_up_lesson_id=req.madeUpLessonId if purpose == MAKEUP else None,
            made_up_date=req.madeUpDate.isoformat() if purpose == MAKEUP else None,
        )
        self.db.add(one_off)
        if origin is not None:
            purposes.link(origin, lesson_id)
        purposes.audit_created(group, UUID(actor_id), actor_role, one_off, payload)
        if not is_org_admin:                 # a teacher adds it: the journal «Замены» says who (visibility only)
            from .lesson_substitutions import record_one_off_added

            record_one_off_added(self.svc, group, lesson_id, req.lessonDate, payload, UUID(actor_id))
        self.db.commit()
        warnings += DaysOffService(self.svc).warnings_for_date(org_id, req.lessonDate)      # a lesson on a day off is deliberate (a make-up): a warning, no cancellation
        resp = ScheduleOccurrenceResponseB(
            id=lesson_id, groupId=str(group.id), groupName=group.name, classLevel=group.class_level or 5, **payload,
            occurrenceDate=req.lessonDate.isoformat(), isOneOff=True, warnings=warnings,
            createdBy=one_off_authors(self.svc, [lesson_id]).get(lesson_id),
        )
        apply_marks(resp, purposes.marks([(group.id, lesson_id, req.lessonDate.isoformat())], manager=is_org_admin, actor=actor_id, money_right=may_decide).get((str(group.id), lesson_id, req.lessonDate.isoformat())))
        return resp

    # ------------------------------------------------------------------------- teacher overlap (all writers)
    def assert_teacher_free(self, *, group: Group, lesson_id: str, occurrence_date: date, payload: Dict[str, Any]) -> None:
        """Reject a transfer / revision / one-off lesson that overlaps another lesson of the teacher who teaches THIS lesson (the group
        teacher on that date or a substitute): one function for every writer (``TEACHER_BUSY`` 409 with ``conflicts``)."""
        teachers = LessonTeachers(self.svc)
        book = TeacherBook(self.db)
        end = hhmm_to_minutes(payload["endTime"])
        resolved = book.resolve(group, lesson_id, occurrence_date.isoformat(), end)
        teacher_id = resolved.teacher_id
        if teacher_id is None:
            return
        cand = BusyItem(occurrence_date.isoformat(), hhmm_to_minutes(payload["startTime"]), end, payload["startTime"], payload["endTime"],
                        str(group.id), group.name, lesson_id)
        conflicts = teachers.teacher_conflicts(group.org_id, teacher_id, [cand], ignore={cand.key}, book=book)
        if conflicts:
            from .ops_rules import short_name
            from .models import User

            teachers.raise_if_busy(conflicts, short_name(self.db.query(User).filter(User.id == teacher_id).first()))
