"""Money-1 (A1): the ONE rule of a closed period for the actions that move lesson money.

A month of a teacher is CLOSED when the last sheet of it was saved after the month ended (the business time of the centre, ``utc_to_business_wall``) - variant C of
``area-payroll.md`` 6.  A sheet saved in the middle of the month (the owner pays an advance on the 15th) and an advance do not close it; the next save after the month's end does.
An owner / an administrator with the payments right may REOPEN a closed month (a reason, the journal ``payroll_period_reopenings``); a reopening lasts until the sheet is saved
again - the save after the correction closes the month again by the same rule, nothing else is stored.

Who is asked: the teacher of the lesson (the teacher frozen in its row, else the resolver of ``lesson_teachers``) in the month of the lesson date; a change of the teacher of a lesson
asks both teachers.  A lesson with no teacher has no sheet to protect.  The old rules this one replaces: the window «from the 1st of the previous month» (marks, cancellations, kind of a
cancellation, change of the teacher, days off, substitutions), the 30 days of a pause and the missing limit of a correction and of a decision on an excuse.

Payments are NOT under this rule (ДП-07): cancelling / correcting a payment is always allowed to the owner / an administrator with the right; when a closed month is touched the answer
only says so (``touched_months``), see ``money_effects.py``.

Nothing here commits.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from uuid import UUID

from sqlalchemy import event
from sqlalchemy.orm import Session

from src.models.auth import Organization, PayrollPeriodReopening, PayrollSheet, User

from . import business_clock as bc
from .ops_rules import OpsError, conflict, name_parts, short_name

PERIOD_CLOSED = "PERIOD_CLOSED"
MONTH_NAMES = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь")


def _uuid(value: Any) -> Optional[UUID]:
    if value is None:
        return None
    return value if isinstance(value, UUID) else UUID(str(value))


def month_first(day: Any) -> date:
    """The first day of the month of a date, an ISO date string or a ``YYYY-MM`` string."""
    if isinstance(day, str):
        day = date.fromisoformat(day[:10] if len(day) >= 10 else day + "-01")
    return day.replace(day=1)


def month_last(first: date) -> date:
    return first.replace(day=calendar.monthrange(first.year, first.month)[1])


def month_title(first: date) -> str:
    return f"{MONTH_NAMES[first.month - 1]} {first.year}"


@dataclass(frozen=True)
class ClosedMonth:
    teacher_id: UUID
    month: date            # the first day
    closed_on: date        # the business day the closing sheet was saved
    sheet_id: UUID

    @property
    def label(self) -> str:
        return self.month.strftime("%Y-%m")


def state_of_sheet(sheet: PayrollSheet, last_reopened_at: Optional[Any]) -> Tuple[str, date]:
    """``(state, saved_on)`` of a saved sheet: ``closed`` | ``reopened`` | ``open``.  Pure: the one place where the rule of the module docstring is written."""
    saved_on = bc.utc_to_business_wall(sheet.updated_at).date()
    if saved_on <= month_last(sheet.period_month):
        return "open", saved_on                      # saved inside the month: an advance, a look at the Excel
    if last_reopened_at is not None and last_reopened_at > sheet.updated_at:
        return "reopened", saved_on
    return "closed", saved_on


class ClosedPeriods:
    """The closed months of ONE centre, loaded once per REQUEST (``of``): a handful of rows - four columns, never the lines of a sheet - shared by every service of the request."""

    def __init__(self, db, org_id: Any) -> None:
        self.db = db
        self.org_id = org_id
        self._closed: Optional[Dict[date, Dict[UUID, ClosedMonth]]] = None
        self._reopened: Set[Tuple[UUID, date]] = set()

    @classmethod
    def of(cls, db, org_id: Any) -> "ClosedPeriods":
        """The snapshot of the session (Money-1 R3 #6): the attendance service, the day-off service and the substitutions used to read the sheets of the centre each on its own.  The cache lives
        in ``db.info`` and is dropped at the end of every transaction (a commit or a rollback), so a later save of a sheet or a reopening is seen."""
        cache = db.info.setdefault("closed_periods", {})
        key = str(org_id)
        if key not in cache:
            cache[key] = cls(db, org_id)
        return cache[key]

    # ------------------------------------------------------------------------------------------------ the snapshot
    def _load(self) -> Dict[date, Dict[UUID, ClosedMonth]]:
        if self._closed is not None:
            return self._closed
        sheets = self.db.query(PayrollSheet.id, PayrollSheet.teacher_id, PayrollSheet.period_month, PayrollSheet.updated_at).filter(PayrollSheet.org_id == self.org_id).all()
        last_reopen: Dict[Tuple[UUID, date], Any] = {}
        if sheets:
            for teacher_id, month, latest in (
                self.db.query(PayrollPeriodReopening.teacher_id, PayrollPeriodReopening.period_month, PayrollPeriodReopening.created_at)
                .filter(PayrollPeriodReopening.org_id == self.org_id).all()
            ):
                key = (teacher_id, month)
                if key not in last_reopen or latest > last_reopen[key]:
                    last_reopen[key] = latest
        out: Dict[date, Dict[UUID, ClosedMonth]] = {}
        self._reopened = set()
        for sheet_id, teacher_id, period_month, updated_at in sheets:
            state, saved_on = state_of_sheet(SimpleNamespace(updated_at=updated_at, period_month=period_month), last_reopen.get((teacher_id, period_month)))
            if state == "reopened":
                self._reopened.add((teacher_id, period_month))
            if state == "closed":
                out.setdefault(period_month, {})[teacher_id] = ClosedMonth(teacher_id, period_month, saved_on, sheet_id)
        self._closed = out
        return out

    def in_advance_chain(self, teacher_id: Any, month: date) -> bool:
        """Money-1 Г-5: does the month take and hand on an advance of the teacher?  A closed month does, and so does a REOPENED one - with the total of its last save, until it is saved
        again (else the advance of the month before it would reach the next month as money to pay a second time).  A month saved inside itself (``open``) is only a stage."""
        self._load()
        tid = _uuid(teacher_id)
        return self.closed_for([tid], month) is not None or (tid, month_first(month)) in self._reopened

    def invalidate(self) -> None:
        self._closed = None

    def any_closed(self, day: Any) -> bool:
        """Cheap pre-check for a loop over many lessons: is any teacher's month of this date closed at all (then the teacher of the lesson must be found)."""
        return month_first(day) in self._load()

    def closed_for(self, teacher_ids: Iterable[Any], day: Any) -> Optional[ClosedMonth]:
        """The first closed month among ``teacher_ids`` in the month of ``day``."""
        month = self._load().get(month_first(day))
        if not month:
            return None
        for teacher in teacher_ids:
            tid = _uuid(teacher)
            if tid is not None and tid in month:
                return month[tid]
        return None

    def closed_in_range(self, teacher_ids: Iterable[Any], first: date, last: date) -> Optional[ClosedMonth]:
        """The first closed month of ``teacher_ids`` that the days ``first..last`` touch (a pause over a range of days)."""
        ids = {t for t in (_uuid(x) for x in teacher_ids) if t is not None}
        cursor = month_first(first)
        while cursor <= last:
            month = self._load().get(cursor)
            if month:
                for tid in sorted(ids, key=str):
                    if tid in month:
                        return month[tid]
            cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
        return None

    def months_with_closed(self) -> Set[date]:
        return set(self._load())

    # ------------------------------------------------------------------------------------------------ the refusal
    def refusal(self, closed: ClosedMonth, what: str = "урок") -> OpsError:
        user = self.db.query(User).filter(User.id == closed.teacher_id).first()
        name = short_name(user)
        month = MONTH_NAMES[closed.month.month - 1]               # no reliable declension of a name: «Преподаватель: Эргашев К. · октябрь закрыт», not «Октябрь у Эргашева К. закрыт»
        head = f"Преподаватель: {name} · {month} закрыт" if name else f"{month.capitalize()} закрыт"
        text = (f"{head} (зарплата сохранена {closed.closed_on.strftime('%d.%m.%Y')}). "
                f"Чтобы изменить {what}, переоткройте месяц (это делает владелец или администратор с доступом к деньгам).")
        return conflict(PERIOD_CLOSED, text, month=closed.label, teacherId=str(closed.teacher_id), teacherName=name, teacherFirstName=name_parts(user)["first_name"], teacherLastName=name_parts(user)["last_name"], closedOn=closed.closed_on.isoformat())

    def can_reopen(self, actor_id: Any) -> bool:
        """Does THIS actor hold the right of the route that reopens a month (``require_payments_access``: the owner always, an admin when the owner allowed it)?  A role of no right (or nobody) - ``False``."""
        from src.models.auth import OrganizationMember

        from .dependencies import has_payments_access

        actor = _uuid(actor_id)
        member = self.db.query(OrganizationMember.org_role).filter(OrganizationMember.org_id == self.org_id, OrganizationMember.user_id == actor, OrganizationMember.is_active.is_(True)).first() if actor is not None else None
        return member is not None and has_payments_access({"org_id": str(self.org_id), "org_role": member[0]}, self.db)

    def month_refusal(self, closed: ClosedMonth, actor_id: Any = None) -> Tuple[str, Dict[str, Any]]:
        """П5 (review 09.12): THE refusal of a CHANGE that moves a saved sheet of a closed month - the price of a group, the price of a student, the type of lessons, the decision on a series: ``(message, fields)``.
        One text for every role; the fields: ``month`` («2026-11»), ``can_reopen`` (the right of THIS actor), ``teacherId``, ``teacherName``, ``closedOn`` («2026-12-03»), ``sheetId`` (+ the parts of the name).
        The refusal of a lesson / a mark (``refusal``) is another text and stays."""
        user = self.db.query(User).filter(User.id == closed.teacher_id).first()
        name = short_name(user)
        who = f" ({name})" if name else ""
        text = (f"Это изменение меняет зарплату за {month_title(closed.month)}{who}, а она уже сохранена {closed.closed_on.strftime('%d.%m.%Y')}. "
                f"Сначала переоткройте месяц — это делает владелец или администратор с доступом к деньгам.")
        parts = name_parts(user)
        return text, {"month": closed.label, "can_reopen": self.can_reopen(actor_id), "teacherId": str(closed.teacher_id), "teacherName": name, "teacherFirstName": parts["first_name"],
                      "teacherLastName": parts["last_name"], "closedOn": closed.closed_on.isoformat(), "sheetId": str(closed.sheet_id)}

    def month_conflict(self, closed: ClosedMonth, actor_id: Any = None) -> OpsError:
        text, fields = self.month_refusal(closed, actor_id)
        return conflict(PERIOD_CLOSED, text, **fields)

    def _hold_open(self, teacher_ids: Iterable[Any], months: Iterable[date]) -> None:
        """Money-1 R3 m9: a check that said «open» keeps the SAVED sheets of these teacher-months from being saved until this transaction ends (``FOR SHARE``): a correction that passed the check and
        a save of the sheet after the month ended are one after another, never at the same moment.  Readers do not wait for each other; only the save of the sheet waits."""
        ids = [t for t in (_uuid(x) for x in teacher_ids) if t is not None]
        wanted = sorted({month_first(m) for m in months})
        if not ids or not wanted:
            return
        self.db.query(PayrollSheet.id).filter(PayrollSheet.org_id == self.org_id, PayrollSheet.teacher_id.in_(ids), PayrollSheet.period_month.in_(wanted)).with_for_update(read=True).all()

    def assert_open(self, teacher_ids: Iterable[Any], day: Any, what: str = "урок", change_by: Any = None) -> None:
        teacher_ids = list(teacher_ids)
        closed = self.closed_for(teacher_ids, day)
        if closed is not None:
            raise self.refusal(closed, what) if change_by is None else self.month_conflict(closed, change_by or None)
        self._hold_open(teacher_ids, [month_first(day)])

    def assert_range_open(self, teacher_ids: Iterable[Any], first: date, last: date, what: str = "урок", change_by: Any = None) -> None:
        """``change_by`` (an actor id, or ``False`` for «nobody»): the check is of a CHANGE of the money rules - the one refusal of ``month_conflict`` instead of the refusal of a lesson."""
        teacher_ids = list(teacher_ids)
        closed = self.closed_in_range(teacher_ids, first, last)
        if closed is not None:
            raise self.refusal(closed, what) if change_by is None else self.month_conflict(closed, change_by or None)
        months, cursor = [], month_first(first)
        while cursor <= last:
            months.append(cursor)
            cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
        self._hold_open(teacher_ids, months)


# ---------------------------------------------------------------------------------------------- the teacher of a lesson / of a group
def lesson_teacher_ids(db, group, lesson_id: str, lesson_date: str, row: Optional[Any] = None, end_minutes: Optional[int] = None) -> List[UUID]:
    """The teacher whose month the lesson belongs to (a list of 0 or 1): the one frozen in its row, else the resolver's."""
    from .lesson_teachers import TeacherBook, effective_teacher

    if row is not None and row.teacher_id is not None:
        return [row.teacher_id]
    resolved = TeacherBook(db).resolve(group, lesson_id, lesson_date, end_minutes)
    teacher = effective_teacher(row, resolved)
    return [teacher] if teacher is not None else []


def group_teacher_ids(db, group, first: date, last: date) -> Set[UUID]:
    """Everybody who taught or leads the lessons of the group between two days: the teachers frozen in its journal rows + the teacher of the group + the assigned substitutes."""
    from src.models.auth import GroupAttendance, LessonTeacherAssignment

    from .lesson_teachers import TeacherBook

    ids: Set[UUID] = TeacherBook(db).teachers_between(group, bc.lesson_instant_utc(first, 0), bc.lesson_instant_utc(last, 24 * 60 - 1))       # R3 m3: the teachers OF THOSE DAYS, not the current one
    ids |= {t for (t,) in db.query(GroupAttendance.teacher_id).filter(
        GroupAttendance.group_id == group.id, GroupAttendance.teacher_id.isnot(None),
        GroupAttendance.lesson_date >= first.isoformat(), GroupAttendance.lesson_date <= last.isoformat()).distinct().all()}
    ids |= {t for (t,) in db.query(LessonTeacherAssignment.teacher_id).filter(
        LessonTeacherAssignment.group_id == group.id, LessonTeacherAssignment.cancelled_at.is_(None), LessonTeacherAssignment.lesson_date >= first.isoformat(),
        LessonTeacherAssignment.lesson_date <= last.isoformat()).distinct().all()}
    return ids


def unconfirmed_cancellations(db, org_id: Any, first: date, last: date, teacher_id: Optional[Any] = None) -> Dict[str, List[Dict[str, Any]]]:
    """LESSON-RULES С8: the cancellations that WAIT for the owner (``cancellation_kind = 'unconfirmed'``) of the lessons between two days, ``{teacher id: [item]}`` - the month of a lesson is the month of
    ITS teacher (``lesson_teacher_ids``: the teacher frozen in the row, else the resolver's, like the closing of a month), so the sheet of that teacher is the one they hold.  An item is
    ``{lessonDate, groupId, groupName, lessonId, teacherId, ageDays}``.  One query for the rows (+ the groups of the teacherless rows, which are rare)."""
    from src.models.auth import Group, GroupAttendance

    out: Dict[str, List[Dict[str, Any]]] = {}
    today = bc.business_today()
    rows = (db.query(GroupAttendance, Group.name).join(Group, Group.id == GroupAttendance.group_id)
            .filter(GroupAttendance.org_id == org_id, GroupAttendance.status == "cancelled", GroupAttendance.cancellation_kind == "unconfirmed",
                    GroupAttendance.lesson_date >= first.isoformat(), GroupAttendance.lesson_date <= last.isoformat())
            .order_by(GroupAttendance.lesson_date, GroupAttendance.lesson_id).all())
    for row, group_name in rows:
        teachers = [row.teacher_id] if row.teacher_id is not None else lesson_teacher_ids(db, db.get(Group, row.group_id), row.lesson_id, row.lesson_date, row)
        for tid in teachers:
            if teacher_id is not None and str(tid) != str(teacher_id):
                continue
            out.setdefault(str(tid), []).append({"lessonDate": row.lesson_date, "groupId": str(row.group_id), "groupName": group_name, "lessonId": row.lesson_id, "teacherId": str(tid),
                                                 "ageDays": (today - date.fromisoformat(row.lesson_date)).days})
    return out


def assert_lesson_open(db, group, row, what: str = "урок", change_by: Any = None) -> None:
    """THE refusal for an action on the pay of a HELD lesson (``row`` = its journal row): 409 ``PERIOD_CLOSED`` with the same code, text and way out («Переоткрыть месяц») everywhere.  One call for the
    decision on an excuse and for the decision on an additional lesson and its undo (stage walk D-4: «Оплатить» in a closed month had no check of its own and the saved sheet drifted by +62 501)."""
    ClosedPeriods.of(db, row.org_id).assert_open(lesson_teacher_ids(db, group, row.lesson_id, row.lesson_date, row), row.lesson_date, what, change_by)


# ---------------------------------------------------------------------------------------------- reopening (the journal of the closed period)
REASON_MIN, REASON_MAX = 3, 500


def accounting_start(db, org_id: Any) -> date:
    """The day the centre starts to account (the setting, else the day the centre was created): the lower bound of «open for ever» months (R3 #2) and of the type of lessons (R3 #4)."""
    from .ledger_service import accounting_start_of

    row = db.query(Organization.settings, Organization.created_at).filter(Organization.id == org_id).first()
    block = (row[0] or {}).get("payments") if row and isinstance(row[0], dict) else None
    return accounting_start_of(dict(block) if isinstance(block, dict) else {}, row[1] if row else None)


def open_lessons_since(db, org_id: Any, today: date) -> date:
    """The oldest day a lesson that nobody resolved (never started, still running, cancelled by mistake) is offered for a decision (R3 #2): the accounting start of the centre - and never
    later than the start of last month (the window this list had before, so a young centre loses nothing)."""
    return min(accounting_start(db, org_id), bc.month_window_start(today))


def group_open_actions_by_month(db, org_id: Any, actions: List[Any]) -> Dict[str, Any]:
    """The list «Уроки без отметки» grouped by month of the lesson (oldest first) with a counter in each month and in total (R3 #2)."""
    from .ops_schemas import OpenActionsMonth

    months: Dict[date, List[Any]] = {}
    for action in sorted(actions, key=lambda a: (a.lessonDate, a.startTime)):
        months.setdefault(month_first(action.lessonDate), []).append(action)
    return {
        "total": len(actions),
        "since": open_lessons_since(db, org_id, bc.business_today()).isoformat(),
        "months": [OpenActionsMonth(month=first.strftime("%Y-%m"), title=month_title(first).capitalize(), count=len(items), missed=sum(i.actionType == "missed" for i in items),
                                    inProgress=sum(i.actionType == "in_progress" for i in items), items=items) for first, items in sorted(months.items())],
    }


def open_lesson_key(lesson_date: Any, group_id: Any, lesson_id: Any) -> str:
    """The identity of an unresolved lesson in ``payroll_sheets.confirmed_open_lessons`` and in the reconciliation: ``<date>|<group>|<lesson>``."""
    return f"{str(lesson_date)[:10]}|{group_id}|{lesson_id}"


def _parse_month(text: str) -> date:
    try:
        first, _last = bc.month_bounds(text)
    except ValueError as exc:
        raise OpsError(422, "MONTH_INVALID", "Месяц указывается в формате ГГГГ-ММ, например 2026-09") from exc
    return first


def period_state(db, org_id: Any, teacher_id: Any, first: date) -> Dict[str, Any]:
    """``{"state": "none" | "open" | "closed" | "reopened", "closedOn", "sheetId", "reopened": {...} | None}`` of one teacher's month - what the screen of a lesson / of the month shows."""
    sheet = db.query(PayrollSheet).filter(PayrollSheet.org_id == org_id, PayrollSheet.teacher_id == teacher_id, PayrollSheet.period_month == first).first()
    if sheet is None:
        return {"state": "none", "closedOn": None, "sheetId": None, "sheetRevision": None, "reopened": None}
    last = (db.query(PayrollPeriodReopening).filter(PayrollPeriodReopening.org_id == org_id, PayrollPeriodReopening.teacher_id == teacher_id,
                                                    PayrollPeriodReopening.period_month == first).order_by(PayrollPeriodReopening.created_at.desc()).first())
    return _state_info(sheet, last, {last.reopened_by: db.query(User).filter(User.id == last.reopened_by).first()} if last is not None else {})


def _state_info(sheet: PayrollSheet, last: Optional[PayrollPeriodReopening], users: Dict[Any, Any]) -> Dict[str, Any]:
    state, saved_on = state_of_sheet(sheet, last.created_at if last else None)
    reopened = {"at": last.created_at.isoformat(), "by": short_name(users.get(last.reopened_by)), "reason": last.reason} if last is not None else None
    return {"state": state, "closedOn": saved_on.isoformat() if state != "open" else None, "sheetId": str(sheet.id), "sheetRevision": int(sheet.revision), "reopened": reopened}


def list_periods(db, org_id: Any, month: str) -> List[Dict[str, Any]]:
    """The saved sheets of a month with their period state, one line per teacher (no sums: this is the owner's / the administrator's view of WHO may still be corrected)."""
    first = _parse_month(month)
    sheets = db.query(PayrollSheet).filter(PayrollSheet.org_id == org_id, PayrollSheet.period_month == first).all()
    if not sheets:
        return []
    latest: Dict[Any, PayrollPeriodReopening] = {}              # R3 n3: three queries for any number of teachers (the sheets, their reopenings, the people), not three per teacher
    for row in (db.query(PayrollPeriodReopening).filter(PayrollPeriodReopening.org_id == org_id, PayrollPeriodReopening.period_month == first)
                .order_by(PayrollPeriodReopening.created_at.desc()).all()):
        latest.setdefault(row.teacher_id, row)
    wanted = {s.teacher_id for s in sheets} | {r.reopened_by for r in latest.values()}
    users = {u.id: u for u in db.query(User).filter(User.id.in_(wanted)).all()}
    out = []
    for sheet in sheets:
        out.append({"teacherId": str(sheet.teacher_id), "teacherName": short_name(users.get(sheet.teacher_id)), "teacherFirstName": name_parts(users.get(sheet.teacher_id))["first_name"], "teacherLastName": name_parts(users.get(sheet.teacher_id))["last_name"], "month": first.strftime("%Y-%m"), **_state_info(sheet, latest.get(sheet.teacher_id), users)})
    return sorted(out, key=lambda x: x["teacherName"] or "")


def saved_sheets_in_states(db, org_id: Any, first: date, before: date, states: Tuple[str, ...] = ("closed", "reopened")) -> List[PayrollSheet]:
    """The saved sheets of the months ``first <= month < before`` whose month is in one of ``states`` by THE rule (``state_of_sheet``): ``closed`` | ``reopened`` (``open`` is a sheet saved inside its month).
    Two queries for any number of teachers (the sheets, their reopenings); the full rows - the caller works the fresh totals out."""
    sheets = db.query(PayrollSheet).filter(PayrollSheet.org_id == org_id, PayrollSheet.period_month >= first, PayrollSheet.period_month < before).all()
    if not sheets:
        return []
    last_reopen: Dict[Tuple[UUID, date], Any] = {}
    for teacher_id, month, created in (db.query(PayrollPeriodReopening.teacher_id, PayrollPeriodReopening.period_month, PayrollPeriodReopening.created_at)
                                       .filter(PayrollPeriodReopening.org_id == org_id, PayrollPeriodReopening.period_month >= first, PayrollPeriodReopening.period_month < before).all()):
        key = (teacher_id, month)
        if key not in last_reopen or created > last_reopen[key]:
            last_reopen[key] = created
    return [sheet for sheet in sheets if state_of_sheet(sheet, last_reopen.get((sheet.teacher_id, sheet.period_month)))[0] in states]


def reopen_month(db, org_id: Any, teacher_id: Any, month: str, actor_id: Any, reason: str, sheet_revision: Optional[int] = None) -> Dict[str, Any]:
    """«Переоткрыть месяц» (owner / administrator with the payments right - checked by the route): the month of ``teacher_id`` is open for corrections until his sheet is saved again.
    Idempotent: a month that is open already (never closed, or reopened and not saved since) answers ``changed: false`` and writes nothing (I-7).  ``sheet_revision`` (R3 #11): the revision of the sheet
    the person saw; a late duplicate of the request, sent before the owner saved the sheet again, finds another revision and is refused (409 ``SHEET_CHANGED``) instead of reopening the month a second time."""
    first = _parse_month(month)
    text = (reason or "").strip()
    if not REASON_MIN <= len(text) <= REASON_MAX:
        raise OpsError(422, "REASON_REQUIRED", f"Причина: от {REASON_MIN} до {REASON_MAX} символов")
    tid = _uuid(teacher_id)
    sheet = (db.query(PayrollSheet).filter(PayrollSheet.org_id == org_id, PayrollSheet.teacher_id == tid, PayrollSheet.period_month == first)
             .with_for_update().populate_existing().first())      # the lock of the sheet: a save of it and a reopening are one after another
    if sheet is None:
        raise OpsError(404, "SHEET_NOT_FOUND", "Зарплата за этот месяц не сохранена: переоткрывать нечего")
    if sheet_revision is None:
        db.rollback()
        raise OpsError(422, "REVISION_REQUIRED", "Обновите страницу и повторите: данные месяца устарели")
    if int(sheet_revision) != int(sheet.revision):
        current = int(sheet.revision)
        db.rollback()
        raise OpsError(409, "SHEET_CHANGED", "Зарплату за месяц уже изменили. Обновите страницу и проверьте, нужно ли переоткрывать месяц", currentRevision=current)
    last = (db.query(PayrollPeriodReopening.created_at).filter(PayrollPeriodReopening.org_id == org_id, PayrollPeriodReopening.teacher_id == tid,
                                                                PayrollPeriodReopening.period_month == first).order_by(PayrollPeriodReopening.created_at.desc()).first())
    state, _ = state_of_sheet(sheet, last[0] if last else None)
    if state != "closed":
        db.rollback()
        return {"ok": True, "changed": False, "teacherId": str(tid), "month": first.strftime("%Y-%m"), **period_state(db, org_id, tid, first)}
    db.add(PayrollPeriodReopening(org_id=org_id, teacher_id=tid, period_month=first, sheet_id=sheet.id, sheet_revision=sheet.revision, reopened_by=_uuid(actor_id),
                                  reason=text, created_at=bc.utc_now()))
    db.commit()
    return {"ok": True, "changed": True, "teacherId": str(tid), "month": first.strftime("%Y-%m"), **period_state(db, org_id, tid, first)}


@event.listens_for(Session, "after_transaction_end")
def _forget_closed_periods(session, _transaction) -> None:
    """The snapshot of the closed months lives for one transaction: a commit or a rollback (also of a savepoint) drops it."""
    session.info.pop("closed_periods", None)
