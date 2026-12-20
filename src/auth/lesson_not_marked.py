"""LEDGER-FREEZE Б3: a student of a package is not taken out of a group while a lesson of his stay that has begun is not marked.

In the way of counting «пакет» the lessons a student attended are what he pays; a lesson that began by the schedule, was not cancelled and has no saved mark is not yet attended or missed.  A leaving, a transfer to
another group, the archive of the student would close the stay and the account would then be settled WITHOUT that lesson - the money would be given back (or carried to the new group) by a number that the mark
changes afterwards.  So the removal is refused (409 ``LESSON_NOT_MARKED``) until the lesson is marked (or cancelled - both are the existing actions of the owner and of the administrator, whatever the age of the lesson:
the window of the teacher (``lesson_window_days``) does not bind them): «Сначала отметьте урок чт 12.11 — затем уберите ученика».  The answer names the lesson for the button «Открыть урок».

One rule for every way out of a stay; the lessons are those the list «Уроки без отметки» holds (``AuthService.get_open_attendance_actions``: a past occurrence of the schedule with no row, in an OPEN month of the payroll,
not cancelled) that lie inside the open stay of the student."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from src.models.auth import Student, StudentGroup

from . import billing_ledger as bl
from . import business_clock as bc
from . import membership_periods
from .closed_period import open_lessons_since
from .ops_rules import conflict

CODE = "LESSON_NOT_MARKED"
WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")


@dataclass(frozen=True)
class Unmarked:
    """The earliest lesson of the stay that waits for its mark, and how many more wait."""
    membership_id: str
    student_id: str
    group_id: str
    group_name: str
    lesson_id: str
    lesson_date: date
    start_time: str
    end_time: str
    more: int


def lesson_words(day: date, more: int) -> str:
    """«чт 12.11» / «чт 12.11 и ещё 2»."""
    return f"{WEEKDAYS[day.weekday()]} {day.strftime('%d.%m')}" + (f" и ещё {more}" if more else "")


def _starts(day: date, hhmm: str, joined: datetime) -> bool:
    """The lesson began after the student was written down (a lesson of the day he came that began before he did is not his)."""
    from .service import lesson_start_as_naive_utc

    try:
        hours, minutes = (int(x) for x in hhmm.split(":")[:2])
    except ValueError:
        return True
    return lesson_start_as_naive_utc(day, hours * 60 + minutes) >= joined


def unmarked_of(db: Session, org_id: Any, memberships: Sequence[StudentGroup], *, now: Optional[datetime] = None) -> List[Unmarked]:
    """The memberships (of ONE action: a leaving, a transfer, an archive) that cannot be closed: the package is the way of counting of the membership and a lesson of the open stay waits for its mark."""
    from .payments_service import PaymentService
    from .service import AuthService

    if not memberships:
        return []
    today = bc.business_today()
    pay = PaymentService(db)
    periods = membership_periods.periods_by_membership(db, [m.id for m in memberships])
    svc = AuthService(db)
    out: List[Unmarked] = []
    for m in memberships:
        stay = next((p for p in reversed(periods.get(m.id, [])) if p.left_at is None), None)
        if stay is None:
            continue
        if pay._entry_of(str(org_id), m.id, today).ledger.mode != bl.LESSONS:          # a calendar month or a shared month is paid for the period, a lesson that waits for its mark moves nothing
            continue
        present = membership_periods.present_from(stay.joined_at, stay.billing_from)          # ALGO-100: the stay begins for the roster at the earlier of the adding and 00:00 of the «Оплата с»
        first = max(bc.utc_to_business_date(present), open_lessons_since(db, org_id, today))          # the list «Уроки без отметки» starts at the accounting start of the centre: a lesson before it is no one's to mark
        waiting = [a for a in svc.get_open_attendance_actions(str(org_id), actor_id=None, is_org_admin=True, now=now, only_group_id=str(m.group_id), since=first, until=today)
                   if a.actionType == "missed" and _starts(date.fromisoformat(a.lessonDate), a.startTime, present)]
        if not waiting:
            continue
        waiting.sort(key=lambda a: (a.lessonDate, a.startTime))
        head = waiting[0]
        out.append(Unmarked(str(m.id), str(m.student_id), str(m.group_id), head.groupName, head.lessonId, date.fromisoformat(head.lessonDate), head.startTime, head.endTime, len(waiting) - 1))
    return out


def probe(db: Session, org_id: Any, memberships: Sequence[StudentGroup], *, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Д2: the SAME answer as the refusal of the write (``{lesson, more, students, message}``) for a PROBE (the window of a leaving, an archive, a transfer): ``None`` when nothing waits.  It reads only - no rollback of the session
    (``assert_marked`` rolls back before it refuses, a probe has still to say the rest of its numbers); no sum in it."""
    found = unmarked_of(db, org_id, memberships, now=now)
    if not found:
        return None
    entries, text = _answer(db, found)
    return {"lesson": entries[0]["lesson"], "more": found[0].more, "students": entries, "message": text}


def assert_marked(db: Session, org_id: Any, memberships: Sequence[StudentGroup], *, now: Optional[datetime] = None) -> None:
    """409 ``LESSON_NOT_MARKED`` when any of the memberships has a lesson of its stay that began and waits for its mark (nothing is written: the caller has not started to write).  One student: the lesson is
    ``lesson`` (group, date, code, times) and ``more``; several (a mass action): ``students`` - one entry per student, ``lesson`` is the first's."""
    found = unmarked_of(db, org_id, memberships, now=now)
    if not found:
        return
    entries, text = _answer(db, found)
    db.rollback()
    raise conflict(CODE, text, lesson=entries[0]["lesson"], more=found[0].more, students=entries)


def _answer(db: Session, found: List[Unmarked]) -> "tuple[List[Dict[str, Any]], str]":
    """The entries and the sentence of the refusal / of the probe (ONE place: the window and the write say the same)."""
    entries = [{"studentId": u.student_id, "membershipId": u.membership_id, "lesson": {"groupId": u.group_id, "groupName": u.group_name, "lessonId": u.lesson_id, "lessonDate": u.lesson_date.isoformat(),
                                                                                        "startTime": u.start_time, "endTime": u.end_time}, "more": u.more} for u in found]
    first = found[0]
    if len(found) == 1:
        text = f"Сначала отметьте урок {lesson_words(first.lesson_date, first.more)} — затем уберите ученика"
    else:
        text = f"Сначала отметьте уроки у {len(found)} учеников (первый — {lesson_words(first.lesson_date, first.more)}) — затем уберите их"
    names = {sid: " ".join(x for x in (last, name) if x) for sid, last, name in db.query(Student.id, Student.last_name, Student.first_name).filter(Student.id.in_([UUID(u.student_id) for u in found])).all()}
    for entry in entries:
        entry["studentName"] = names.get(UUID(entry["studentId"]), "")
    return entries, text
