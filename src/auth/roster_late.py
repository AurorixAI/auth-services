"""ALGO-100, part 2: a student who PAYS for a lesson that was already marked without him.

The roster of a lesson is frozen when the lesson is marked (``GroupAttendance.roster_snapshot``) and is never rewritten by itself.  A student who by the rule of the roster WAS in the group at the hour of the lesson
(``memberships_at``: a stay covers the hour from ``membership_periods.present_from``, he is not in the archive, not on a pause) but is not in the frozen roster is taken in by «Исправить отметки» (or by the marks of a lesson that goes on):
``admit`` writes him into the snapshot with ``added_late: true``.  ONE function decides who may be taken in - the write, the probe of the correction (``lesson_return.correction_impact``) and the saving use the same ``admit``;
the journal names those students in ``rosterLateStudents`` (``journal_late``: the same rule in one pass for all the lessons of the page - the Python twin of ``memberships_at``, no query per lesson).
Nobody is taken OUT of a frozen roster.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set
from uuid import UUID

from sqlalchemy.orm.attributes import flag_modified

from src.models.auth import MembershipPause, Student, StudentGroup

from . import business_clock as bc
from . import membership_periods as mp
from .membership_pauses import not_paused_at
from .student_archive import student_not_archived_at

TAIL = "Если ученик был на уроке: «⋯ → Исправить отметки»"


def without_tail(hint: str) -> str:
    """The hint for the one who cannot correct the marks (an administrator without the money right, a teacher outside his window, a closed month): the fact without the way out he has not got."""
    return hint[: -len(TAIL)].rstrip() if hint.endswith(TAIL) else hint


def memberships_at(db, group_id: Any, instant: datetime, student_ids: Optional[Iterable[Any]] = None) -> List[StudentGroup]:
    """THE rule of the roster of a lesson that begins at ``instant`` (naive UTC): the memberships of the group that cover it (ANY stay, from ``present_from``), whose student was not in the archive then and is not on a pause that day.
    ``student_ids``: only those students."""
    query = db.query(StudentGroup).filter(StudentGroup.group_id == group_id, mp.member_at(instant), student_not_archived_at(instant), not_paused_at(instant))
    if student_ids is not None:
        query = query.filter(StudentGroup.student_id.in_(list(student_ids)))
    return query.order_by(StudentGroup.joined_at, StudentGroup.id).all()


def frozen_ids(roster_snapshot: Any) -> Set[str]:
    return {str(e.get("student_id")) for e in roster_snapshot if isinstance(e, dict) and e.get("student_id")} if isinstance(roster_snapshot, list) else set()


def hour_of(svc, occurrence: Optional[Dict[str, Any]], lesson_date: date) -> Optional[datetime]:
    """THE hour (naive UTC) a lesson begins - of its occurrence in the schedule (``startTime`` / ``endTime``); ``None`` when the day is no longer in the schedule or the time cannot be read (the hour is unknown: nobody is taken in)."""
    if not occurrence:
        return None
    try:
        return bc.lesson_instant_utc(lesson_date, svc._validate_lesson_time_range(occurrence.get("startTime"), occurrence.get("endTime"))[0])
    except (TypeError, ValueError):
        return None


def hours_of(svc, lessons: Sequence[Dict[str, Any]]) -> Dict[str, datetime]:
    """``{lesson key: hour}`` of the lessons of the journal page that have one."""
    out: Dict[str, datetime] = {}
    for lesson in lessons:
        try:
            hour = hour_of(svc, lesson, date.fromisoformat(lesson["date"]))
        except (KeyError, TypeError, ValueError):
            continue
        if hour is not None:
            out[lesson["instanceKey"]] = hour
    return out


def admit(svc, att, instant: Optional[datetime], student_ids: Iterable[Any]) -> List[str]:
    """Write into the frozen roster of ``att`` the students of ``student_ids`` who are not in it and who the rule of ``memberships_at`` puts in the group at ``instant``; returns their ids (in the order of the roster).
    A row with no frozen roster (a legacy one) and an unknown hour take nobody in."""
    if instant is None or not isinstance(att.roster_snapshot, list):
        return []
    known = frozen_ids(att.roster_snapshot)
    wanted = []
    for raw in student_ids:
        try:
            if str(raw) not in known:
                wanted.append(UUID(str(raw)))
        except (TypeError, ValueError):
            continue
    if not wanted:
        return []
    found = memberships_at(svc.db, att.group_id, instant, wanted)
    entries = [{**entry, "added_late": True} for entry in svc._roster_of(found)]
    if not entries:
        return []
    att.roster_snapshot = [*att.roster_snapshot, *entries]
    flag_modified(att, "roster_snapshot")
    return [e["student_id"] for e in entries]


def admit_for_probe(db, group, att, student_ids: Iterable[Any]) -> List[str]:
    """The same ``admit`` for the probe of a correction (``lesson_return.correction_impact``): the hour comes from the schedule."""
    from .service import AuthService

    svc = AuthService(db)
    day = date.fromisoformat(att.lesson_date)
    occurrence = next((o for o in svc._resolved_occurrences_for_group(group, date_from=day, date_to=day) if o["id"] == att.lesson_id), None)
    return admit(svc, att, hour_of(svc, occurrence, day), student_ids)


def _short(day: date) -> str:
    return day.strftime("%d.%m")


def journal_late(db, group, rows: Sequence[Any], instants: Dict[str, datetime], *, money_right: bool) -> Dict[str, List[Dict[str, str]]]:
    """``{lesson key: [{studentId, hint}]}``: who was in the group at the hour of a started / held lesson by the rule of ``memberships_at`` but is not in its frozen roster.
    ``rows``: ``[(key, GroupAttendance)]``; ``instants``: ``{key: the hour (naive UTC)}`` (a lesson whose hour is unknown is not here).  Four queries for the whole page, none per lesson.
    ``hint`` by the rights of the viewer: the date of the «Оплата с» is the money of the student - only for the money right."""
    todo = [(key, att) for key, att in rows if key in instants and isinstance(att.roster_snapshot, list) and att.status in ("in_progress", "completed")]
    if not todo:
        return {}
    members = db.query(StudentGroup.id, StudentGroup.student_id).filter(StudentGroup.group_id == group.id).all()
    if not members:
        return {}
    periods = mp.periods_by_membership(db, [m for m, _ in members])
    student_of = {m: s for m, s in members}
    archive = {sid: (moment if status == "archived" else None) for sid, status, moment in db.query(Student.id, Student.status, Student.archived_at).filter(Student.id.in_(list(student_of.values()))).all()}
    pauses: Dict[Any, List[Any]] = defaultdict(list)
    for mid, first, last in db.query(MembershipPause.membership_id, MembershipPause.first_day, MembershipPause.last_day).filter(
            MembershipPause.membership_id.in_(list(student_of)), MembershipPause.voided_at.is_(None)).all():
        pauses[mid].append((first, last))
    from .service import membership_covers_instant as covers          # lazy: the service imports this module

    out: Dict[str, List[Dict[str, str]]] = {}
    for key, att in todo:
        instant = instants[key]
        day = bc.utc_to_business_date(instant)
        known = frozen_ids(att.roster_snapshot)
        for mid, sid in student_of.items():
            if str(sid) in known or any(a <= day <= b for a, b in pauses.get(mid, ())):
                continue
            covering = next((p for p in periods.get(mid, []) if covers(mp.present_from(p.joined_at, p.billing_from), p.left_at, instant, archive.get(sid))), None)
            if covering is None:
                continue
            present = mp.present_from(covering.joined_at, covering.billing_from)
            if present is not None and mp.naive_utc(covering.joined_at) is not None and present < mp.naive_utc(covering.joined_at):          # the «Оплата с» made him a member of that hour
                joined = _short(bc.utc_to_business_date(covering.joined_at))
                head = f"В группе с {joined}, оплата с {_short(covering.billing_from)}. Урок отметили раньше. " if money_right else f"В группе с {joined}. Урок отметили раньше. "
            else:                                                       # a pause taken back later, or an archive that stayed: he was there, the roster was frozen without him
                head = "Урок отметили без этого ученика. "
            out.setdefault(key, []).append({"studentId": str(sid), "hint": head + TAIL})
    return out
