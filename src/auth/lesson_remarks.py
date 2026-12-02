"""TEACHER-PAYROLL step 2: «Сообщить о неточности» - a teacher tells the centre that a lesson of his month is wrong or missing, the owner answers once.  Nothing here is money: a remark neither pays nor
changes a lesson; the row of ``lesson_remarks`` is the whole trace (author, time, who closed it, one irreversible change ``open`` -> ``resolved``).

The rules (``TEACHER_PAYROLL_STEP2_SPEC.md``):  П1 the lesson must be among «the lessons of the month of this teacher» - ONE method (``MyPayrollProfile.month_lessons``, the one the profile is built from, with no
need of a rate or a chosen basis for the list of the lessons themselves); П1а «Урока нет в списке» - a remark without a lesson, one open per author and month; П2 the current and the previous month only; П3 a lesson that
already waits for the centre (a cancellation, the pay of an additional lesson) is refused; П4 one OPEN remark per lesson of one author (a partial unique index backs it); П5 at most 10 remarks created per author and
calendar day of the centre, counted from the rows under the lock of the author (refused attempts are not rows, LESSONS 72); П6 idempotency by a key and the body; П7 a closed month does not matter; П8 the owner closes, a second
close returns what is stored; П9 the author sees only his own; П10 the texts are texts.

Refusals are the project's «code + ready phrase» (``OpsError``): 422 ``REMARK_LESSON_NOT_YOURS`` / ``REMARK_LESSON_INVALID`` / ``REMARK_MONTH_TOO_OLD`` / ``REMARK_TEXT_INVALID`` / ``REMARK_REPLY_INVALID`` / ``MONTH_INVALID``,
409 ``REMARK_WAITS_FOR_CENTRE`` / ``REMARK_EXISTS`` / ``IDEMPOTENCY_MISMATCH``, 429 ``REMARK_LIMIT``, 404 ``REMARK_NOT_FOUND``.  The answer to the teacher is a white list (the owner's reply is in it, the name of the one who closed it is not)."""
from __future__ import annotations

import unicodedata
from datetime import date, datetime, time as dtime
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import func, or_, text as sql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.models.auth import LessonRemark, User

from . import business_clock as bc
from . import payments_texts as tx
from .closed_period import month_first
from .my_payroll import previous_month
from .ops_rules import OpsError, conflict, not_found, unprocessable
from .payments_files import staff_name
from .payroll_service import BASIS_REQUIRED_TEACHER_TEXT, PayrollError, PayrollService, parse_month

DAILY_LIMIT = 10
TEXT_MIN, TEXT_MAX, REPLY_MAX = 3, 500, 500
OPEN, RESOLVED = "open", "resolved"
WAITING_CODES = ("cancel_pending", "pay_undecided")             # the reasons of «Не вошли» the centre is already deciding (П3)

LESSON_NOT_YOURS_TEXT = "Этого урока нет среди ваших уроков месяца."
LESSON_INVALID_TEXT = "Укажите урок целиком (группа, день и урок) или выберите «Урока нет в списке»."
MONTH_TOO_OLD_TEXT = "Сообщить о неточности можно за текущий и предыдущий месяц."
WAITS_TEXT = "Этот урок уже ждёт решения центра — ответ появится здесь."
EXISTS_LESSON_TEXT = "По этому уроку замечание уже отправлено и ждёт ответа."
EXISTS_NO_LESSON_TEXT = "Замечание «Урока нет в списке» за этот месяц уже отправлено и ждёт ответа."
LIMIT_TEXT = f"Сегодня уже отправлено {DAILY_LIMIT} замечаний. Попробуйте завтра."
TEXT_INVALID_TEXT = f"Опишите, что не так: от {TEXT_MIN} до {TEXT_MAX} символов."
REPLY_INVALID_TEXT = f"Ответ — не длиннее {REPLY_MAX} символов."
MISMATCH_TEXT = "Этот ключ уже использован для другого замечания"
NOT_FOUND_TEXT = "Замечание не найдено"
GONE_FROM_PAY_TEXT = "урока сейчас нет в расчёте месяца"        # the owner reads it after «Сейчас в зарплате: »
BASIS_NOT_SET_TEXT = "расчёт зарплаты центра не настроен"      # ... when the centre has not chosen what it pays for: there is no list of lessons to look in
OPEN_INDEXES = ("uq_lesson_remarks_open_lesson", "uq_lesson_remarks_open_no_lesson")      # the indexes that mean «already sent»
IDEM_INDEX = "uq_lesson_remarks_idem"
_BLANKS = "\u3164\u2800\u115f\u1160\u17b4\u17b5\u180e"       # signs that draw nothing (Hangul filler, braille blank, ...)


# ------------------------------------------------------------------------------------------------------ the answers (unique names: the contract is frozen by the name of a class)
class LessonRemarkCreateBody(BaseModel):
    month: str = Field(..., max_length=7)
    group_id: Optional[UUID] = None
    date: Optional[str] = Field(None, max_length=10)
    lesson_id: Optional[str] = Field(None, max_length=100)
    text: str = Field(..., max_length=5000)                       # the real limit (3-500 after the trim) is checked with the phrase of the product


class LessonRemarkTeacherOut(BaseModel):
    """What the TEACHER reads about his remark (a white list): the lesson as it was at the creation (a snapshot), his text, the state, the day, the reply of the owner - never who closed it."""

    id: str
    month: str
    group_id: Optional[str] = None
    date: Optional[str] = None
    lesson_id: Optional[str] = None
    group_name: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    text: str
    status: str
    sent_on: str
    reply: Optional[str] = None
    resolved_on: Optional[str] = None


class LessonRemarkNowOut(BaseModel):
    in_pay: Optional[bool] = None
    text: str


class LessonRemarkLinkOut(BaseModel):
    group_id: str
    date: str
    lesson_id: str


class LessonRemarkOwnerOut(BaseModel):
    id: str
    author_id: str
    author_name: Optional[str] = None
    month: str
    group_id: Optional[str] = None
    date: Optional[str] = None
    lesson_id: Optional[str] = None
    group_name: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    text: str
    status: str
    sent_on: str
    reply: Optional[str] = None
    resolved_on: Optional[str] = None
    now_in_pay: Optional[LessonRemarkNowOut] = None              # «Сейчас в зарплате»: the same method and the same words the teacher reads; None for a remark without a lesson
    lesson_link: Optional[LessonRemarkLinkOut] = None


class LessonRemarkOwnerList(BaseModel):
    month: str
    teacher_id: str
    teacher_name: Optional[str] = None
    open_count: int
    items: List[LessonRemarkOwnerOut]


class LessonRemarkResolveBody(BaseModel):
    reply: Optional[str] = Field(None, max_length=5000)


class LessonRemarkMonthCount(BaseModel):
    month: str
    open: int


class LessonRemarkMonthSignal(BaseModel):
    items: List[LessonRemarkMonthCount]


# ------------------------------------------------------------------------------------------------------ small rules
def day_start_utc(day: date) -> datetime:
    """The start of the day of the centre as a naive UTC instant (the type of ``created_at``)."""
    return bc.business_wall_to_utc(datetime.combine(day, dtime.min))


def month_allowed(first: date, today: date) -> bool:
    """П2: the current and the previous month."""
    return first >= previous_month(today) and first <= month_first(today)


def blocked_text(reason_code: Optional[str], *, allowed: bool, open_here: bool) -> Optional[str]:
    """The ready phrase of why a lesson cannot get a remark now (``None``: it can): the month, the centre is already deciding (П3), an open remark of the author is there (П4)."""
    if not allowed:
        return MONTH_TOO_OLD_TEXT
    if reason_code in WAITING_CODES:
        return WAITS_TEXT
    if open_here:
        return EXISTS_LESSON_TEXT
    return None


def _clean(value: Optional[str]) -> str:
    return (value or "").strip()


def has_control(value: Optional[str]) -> bool:
    """A control character (``\\x00``, the bell, ``\\x85`` ...) is not a text: the database refuses ``\\x00`` and a person never types the others.  A line break and a tab are allowed."""
    return any(unicodedata.category(ch) == "Cc" and ch not in "\n\r\t" for ch in value or "")


def visible_length(value: str) -> int:
    """The characters of a text that can be SEEN: no spaces, no zero-width or format characters, no blanks (a text of those is not a text)."""
    return sum(1 for ch in value if not ch.isspace() and ch not in _BLANKS and unicodedata.category(ch) not in ("Cc", "Cf", "Zs", "Zl", "Zp", "Cs", "Co", "Cn"))


def _constraint(exc: IntegrityError) -> Optional[str]:
    """The name of the constraint (the index) the database refused on, ``None`` when the driver does not say."""
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None)


def lesson_key(group_id: Any, day: Any, lesson_id: Any) -> Tuple[str, str, str]:
    return str(group_id), str(day), str(lesson_id)


def sent_on(moment: Optional[datetime]) -> Optional[str]:
    return bc.utc_to_business_date(moment).isoformat() if moment is not None else None


def teacher_view(row: LessonRemark) -> Dict[str, Any]:
    return {"id": str(row.id), "month": row.month, "group_id": str(row.group_id) if row.group_id else None, "date": row.lesson_date, "lesson_id": row.lesson_id, "group_name": row.group_name,
            "start": row.start_time, "end": row.end_time, "text": row.text, "status": row.status, "sent_on": sent_on(row.created_at), "reply": row.reply, "resolved_on": sent_on(row.resolved_at)}


def _stored_equals(row: LessonRemark, author: UUID, month: str, group: Optional[UUID], day: Optional[str], lesson_id: Optional[str], body: str) -> bool:
    return (row.author_id == author and row.month == month and row.group_id == group and row.lesson_date == day and row.lesson_id == lesson_id and row.text == body)


def _ops(exc: PayrollError) -> OpsError:
    return OpsError(exc.status_code, exc.code or "MONTH_INVALID", exc.message)


# ------------------------------------------------------------------------------------------------------ the profile side
def open_counts(db: Session, org_id: str, first: date) -> Dict[UUID, int]:
    """``{author: open remarks}`` of a month of the centre - ONE aggregate for the list of the owner's month."""
    return {a: int(n) for a, n in db.query(LessonRemark.author_id, func.count()).filter(
        LessonRemark.org_id == org_id, LessonRemark.month == first.strftime("%Y-%m"), LessonRemark.status == OPEN).group_by(LessonRemark.author_id).all()}


def remark_months(db: Session, org_id: str) -> List[Dict[str, Any]]:
    """The months that have OPEN remarks and how many, oldest first - the signal across the months (the owner opens another month by default)."""
    return [{"month": m, "open": int(n)} for m, n in db.query(LessonRemark.month, func.count()).filter(
        LessonRemark.org_id == org_id, LessonRemark.status == OPEN).group_by(LessonRemark.month).order_by(LessonRemark.month).all()]


def decorate_profile(db: Session, out: Dict[str, Any], *, org_id: str, author_id: UUID, first: date, today: date) -> None:
    """Adds to the answer of the profile: ``remarks`` (the author's own remarks of the month, newest first), ``remarks_left_today``, and ``can_remark`` / ``remark_blocked_text`` of every lesson (the groups and
    «Не вошли»).  ONE query: the rows of the month and the rows created today of the author (the day is counted from the same rows)."""
    month = first.strftime("%Y-%m")
    since = day_start_utc(today)
    rows = db.query(LessonRemark).filter(LessonRemark.org_id == org_id, LessonRemark.author_id == author_id, or_(LessonRemark.month == month, LessonRemark.created_at >= since)).order_by(
        LessonRemark.created_at.desc(), LessonRemark.id).all()
    mine = [r for r in rows if r.month == month]
    out["remarks"] = [teacher_view(r) for r in mine]
    out["remarks_left_today"] = max(DAILY_LIMIT - sum(1 for r in rows if r.created_at >= since), 0)
    allowed = month_allowed(first, today)
    open_keys = {lesson_key(r.group_id, r.lesson_date, r.lesson_id) for r in mine if r.status == OPEN and r.group_id is not None}
    for group in out["groups"]:
        for lesson in group["lessons"]:
            blocked = blocked_text(None, allowed=allowed, open_here=lesson_key(group["group_id"], lesson["date"], lesson["lesson_id"]) in open_keys)
            lesson["can_remark"], lesson["remark_blocked_text"] = blocked is None, blocked
    for item in out["not_counted"] or []:
        blocked = blocked_text(item["reason_code"], allowed=allowed, open_here=lesson_key(item["group_id"], item["date"], item["lesson_id"]) in open_keys)
        item["can_remark"], item["remark_blocked_text"] = blocked is None, blocked


# ------------------------------------------------------------------------------------------------------ the service
class LessonRemarks:
    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------------------------------ create (the teacher)
    def create(self, org_id: str, author_id: UUID, body: LessonRemarkCreateBody, key: Optional[UUID]) -> Tuple[Dict[str, Any], bool]:
        """``(remark, created)``: ``created`` is False for the repeat of a request with the same key and the same body (the stored remark again)."""
        now = bc.business_now()                                           # ONE moment for the whole request
        today = now.date()
        words = _clean(body.text)
        if has_control(body.text) or visible_length(words) < TEXT_MIN or len(words) > TEXT_MAX:
            raise unprocessable("REMARK_TEXT_INVALID", TEXT_INVALID_TEXT)
        try:
            first, _last = parse_month(body.month, today)
            PayrollService(self.db).require_basis(org_id, first, BASIS_REQUIRED_TEACHER_TEXT)       # the centre has not chosen what it pays for: no remark of any kind, with the words of the profile
        except PayrollError as exc:
            raise _ops(exc)
        month = first.strftime("%Y-%m")
        group, day, lesson_id = body.group_id, body.date, body.lesson_id
        if (group is None) != (day is None) or (group is None) != (lesson_id is None) or (lesson_id is not None and not _clean(lesson_id)):
            raise unprocessable("REMARK_LESSON_INVALID", LESSON_INVALID_TEXT)
        if day is not None:
            try:
                same_month = date.fromisoformat(day).strftime("%Y-%m") == month
            except ValueError:
                same_month = False
            if not same_month:
                raise unprocessable("REMARK_LESSON_INVALID", LESSON_INVALID_TEXT)
        try:
            self._lock_author(org_id, author_id)                         # the author is locked for the transaction: the day's count and the open remark are read under it
            if key is not None:
                known = self._by_key(org_id, key)
                if known is not None:
                    return self._replay(known, author_id, month, group, day, lesson_id, words), False
            if not month_allowed(first, today):
                raise unprocessable("REMARK_MONTH_TOO_OLD", MONTH_TOO_OLD_TEXT)
            since = day_start_utc(today)
            sent = self.db.query(func.count()).select_from(LessonRemark).filter(LessonRemark.org_id == org_id, LessonRemark.author_id == author_id, LessonRemark.created_at >= since).scalar()
            if int(sent or 0) >= DAILY_LIMIT:
                raise OpsError(429, "REMARK_LIMIT", LIMIT_TEXT)
            snapshot: Dict[str, Optional[str]] = {"group_name": None, "start_time": None, "end_time": None}
            if group is not None:
                from .my_payroll_profile import MyPayrollProfile  # lazy: the profile builder imports this module's answers

                lesson = MyPayrollProfile(self.db).month_lessons(org_id, author_id, month, now).lessons.get(lesson_key(group, day, lesson_id))
                if lesson is None:
                    raise unprocessable("REMARK_LESSON_NOT_YOURS", LESSON_NOT_YOURS_TEXT)
                if lesson.reason_code in WAITING_CODES:
                    raise conflict("REMARK_WAITS_FOR_CENTRE", WAITS_TEXT)
                snapshot = {"group_name": lesson.group_name, "start_time": lesson.start, "end_time": lesson.end}
            if self._open_exists(org_id, author_id, month, group, day, lesson_id):
                raise conflict("REMARK_EXISTS", EXISTS_LESSON_TEXT if group is not None else EXISTS_NO_LESSON_TEXT)
            row = LessonRemark(org_id=UUID(str(org_id)), author_id=author_id, month=month, group_id=group, lesson_date=day, lesson_id=lesson_id, text=words, status=OPEN, idempotency_key=key,
                               created_at=bc.utc_now(), **snapshot)
            self.db.add(row)
            self.db.flush()
            self.db.commit()
        except IntegrityError as exc:                                     # the backstop of the indexes: another key or another road took the place meanwhile
            self.db.rollback()
            name = _constraint(exc)
            if name == IDEM_INDEX and key is not None:                    # the key was used meanwhile: the stored remark (or the mismatch)
                known = self._by_key(org_id, key)
                if known is not None:
                    return self._replay(known, author_id, month, group, day, lesson_id, words), False
            elif name in OPEN_INDEXES:                                    # only the place of an open remark means «already sent»
                raise conflict("REMARK_EXISTS", EXISTS_LESSON_TEXT if group is not None else EXISTS_NO_LESSON_TEXT)
            raise                                                         # any other refusal of the database is not «already sent»
        except OpsError:
            self.db.rollback()
            raise
        return teacher_view(row), True

    def _lock_author(self, org_id: str, author_id: UUID) -> None:
        self.db.execute(sql("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"lesson-remark:{org_id}:{author_id}"})

    def _by_key(self, org_id: str, key: UUID) -> Optional[LessonRemark]:
        return self.db.query(LessonRemark).filter(LessonRemark.org_id == org_id, LessonRemark.idempotency_key == key).first()

    def _replay(self, known: LessonRemark, author_id: UUID, month: str, group: Optional[UUID], day: Optional[str], lesson_id: Optional[str], words: str) -> Dict[str, Any]:
        if not _stored_equals(known, author_id, month, group, day, lesson_id, words):
            self.db.rollback()
            raise conflict("IDEMPOTENCY_MISMATCH", MISMATCH_TEXT)
        self.db.rollback()                                                # nothing was written: let go of the lock
        return teacher_view(known)

    def _open_exists(self, org_id: str, author_id: UUID, month: str, group: Optional[UUID], day: Optional[str], lesson_id: Optional[str]) -> bool:
        query = self.db.query(LessonRemark.id).filter(LessonRemark.org_id == org_id, LessonRemark.author_id == author_id, LessonRemark.status == OPEN)
        if group is None:
            query = query.filter(LessonRemark.month == month, LessonRemark.group_id.is_(None))
        else:
            query = query.filter(LessonRemark.group_id == group, LessonRemark.lesson_date == day, LessonRemark.lesson_id == lesson_id)
        return query.first() is not None

    # ------------------------------------------------------------------------------------------ the owner
    def owner_list(self, org_id: str, teacher_id: UUID, month: str) -> Dict[str, Any]:
        now = bc.business_now()
        try:
            first, _last = parse_month(month, now.date())
            teacher = PayrollService(self.db).require_teacher(org_id, teacher_id)
        except PayrollError as exc:
            raise _ops(exc)
        label = first.strftime("%Y-%m")
        rows = self.db.query(LessonRemark).filter(LessonRemark.org_id == org_id, LessonRemark.author_id == teacher_id, LessonRemark.month == label).all()
        rows.sort(key=lambda r: (0, r.created_at, str(r.id)) if r.status == OPEN else (1, -(r.resolved_at or r.created_at).timestamp(), str(r.id)))
        items = self._owner_items(org_id, rows, now, {teacher_id: staff_name(teacher.first_name, teacher.last_name)})
        return {"month": label, "teacher_id": str(teacher_id), "teacher_name": staff_name(teacher.first_name, teacher.last_name), "open_count": sum(1 for r in rows if r.status == OPEN), "items": items}

    def _owner_items(self, org_id: str, rows: List[LessonRemark], now: datetime, names: Dict[UUID, Optional[str]]) -> List[Dict[str, Any]]:
        """The owner's cards.  «Сейчас в зарплате» of the lessons comes from ONE ``month_lessons`` per (author, month) - the method of the teacher's own profile, the same words."""
        known: Dict[Tuple[UUID, str], Any] = {}
        if any(r.group_id is not None for r in rows):
            from .my_payroll_profile import MyPayrollProfile  # lazy

            profile = MyPayrollProfile(self.db)
            for author, month in {(r.author_id, r.month) for r in rows if r.group_id is not None}:
                known[(author, month)] = profile.month_lessons(org_id, author, month, now)
        out = []
        for r in rows:
            item = {**teacher_view(r), "author_id": str(r.author_id), "author_name": names.get(r.author_id), "now_in_pay": None, "lesson_link": None}
            if r.group_id is not None:
                listed = known[(r.author_id, r.month)]
                found = listed.lessons.get(lesson_key(r.group_id, r.lesson_date, r.lesson_id))
                gone = BASIS_NOT_SET_TEXT if listed.basis_required else GONE_FROM_PAY_TEXT
                item["now_in_pay"] = ({"in_pay": True, "text": tx.money(int(found.amount or 0))} if found is not None and found.in_pay else
                                      {"in_pay": False, "text": found.reason_text or gone} if found is not None else {"in_pay": None, "text": gone})
                item["lesson_link"] = {"group_id": str(r.group_id), "date": r.lesson_date, "lesson_id": r.lesson_id}
            out.append(item)
        return out

    def resolve(self, org_id: str, remark_id: UUID, actor_id: UUID, reply: Optional[str]) -> Dict[str, Any]:
        """П8: ``UPDATE ... WHERE status = 'open'`` - the first close wins, the second answer is the stored remark (its reply stays); a remark of another centre or of nobody is a 404."""
        now = bc.business_now()
        words = _clean(reply)
        if has_control(reply) or len(words) > REPLY_MAX:
            raise unprocessable("REMARK_REPLY_INVALID", REPLY_INVALID_TEXT)
        words = words if visible_length(words) else None                  # a reply of nothing visible is no reply
        moment = bc.utc_now()
        self.db.query(LessonRemark).filter(LessonRemark.id == remark_id, LessonRemark.org_id == org_id, LessonRemark.status == OPEN).update(
            {"status": RESOLVED, "reply": words, "resolved_by": actor_id, "resolved_at": moment}, synchronize_session=False)
        self.db.commit()
        row = self.db.query(LessonRemark).filter(LessonRemark.id == remark_id, LessonRemark.org_id == org_id).populate_existing().first()
        if row is None:
            raise not_found("REMARK_NOT_FOUND", NOT_FOUND_TEXT)
        author = self.db.query(User).filter(User.id == row.author_id).first()
        names = {row.author_id: staff_name(author.first_name, author.last_name) if author is not None else None}
        return self._owner_items(org_id, [row], now, names)[0]
