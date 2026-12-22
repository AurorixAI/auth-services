"""Shared rules and the error type of the operations package (LOGIC-B).

Every new or changed endpoint answers a refusal as ``{"detail": {"code": "<CODE>", "message": "<ru text>", ...}}``
(SPEC 0.2).  ``OpsError`` is an ``HTTPException`` so it works in every FastAPI app (also the test apps that mount
the router only) and a service called directly can be asserted with ``pytest.raises(OpsError)``.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, Optional

from fastapi import HTTPException

# ---------------------------------------------------------------------------------------------------- errors


class OpsError(HTTPException):
    """A coded refusal.  ``status_code`` follows 0.2: 403 rights, 404 no object, 409 state, 422 input, 503 outside."""

    def __init__(self, status_code: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(status_code=status_code, detail={"code": code, "message": message, **extra})
        self.code = code
        self.message = message
        self.extra = extra


def forbidden(code: str, message: str, **extra: Any) -> OpsError:
    return OpsError(403, code, message, **extra)


def assert_cancellation_kind_allowed(kind: Optional[str], money_right: bool) -> None:
    """Money-1 Г-16: the kind of a cancellation is money (``holiday`` = no recalculation for the students, ``centre`` = they are credited by the centre's setting).  Whoever has no right to the
    money does not choose it: the lesson is cancelled «по вине центра» and the money follow the setting of the centre.  One rule for every road of a cancellation."""
    if kind not in (None, "centre") and not money_right:
        raise forbidden("MONEY_RIGHT_REQUIRED", "Вид отмены «Праздник, выходной» меняет перерасчёт ученикам: его выбирает владелец или администратор с доступом к деньгам. Без него урок отменяется «по вине центра»")


def not_found(code: str, message: str, **extra: Any) -> OpsError:
    return OpsError(404, code, message, **extra)


def conflict(code: str, message: str, **extra: Any) -> OpsError:
    return OpsError(409, code, message, **extra)


def unprocessable(code: str, message: str, **extra: Any) -> OpsError:
    return OpsError(422, code, message, **extra)


def unavailable(code: str, message: str, **extra: Any) -> OpsError:
    return OpsError(503, code, message, **extra)


class EnrolmentRefused(ValueError):
    """``AuthService.add_student_to_group`` refuses (wave E DM-043): a ValueError, so every ``except ValueError`` and the router's 400 keep working; ``code`` is what the
    window of a return from the archive (``skip_code``) and the import of a file react to - never the wording of the message."""

    code = "refused"


class GroupArchivedForEnrolment(EnrolmentRefused):
    """Enrolment into an archived group: a ValueError (the bulk add reports it per student), the router answers 409 ``GROUP_ARCHIVED``."""

    code = "group_archived"


class GroupFull(EnrolmentRefused):
    """The group has no free place: ``limit`` is its size, ``taken`` the students in it now."""

    code = "group_full"

    def __init__(self, limit: Optional[int] = None, taken: Optional[int] = None) -> None:
        super().__init__("В группе достигнут лимит учеников")
        self.limit, self.taken = limit, taken


class StudentArchivedForEnrolment(EnrolmentRefused):
    """An archived student cannot be put into a group (he is brought back first); no machine code of the return window: it cannot meet it."""


class GroupNotFoundForEnrolment(EnrolmentRefused):
    code = "not_found"


class LessonInProgressForRoster(EnrolmentRefused):
    """A lesson of the group is open: its roster is frozen until the lesson is closed."""

    code = "lesson_in_progress"


LESSON_WINDOW_DEFAULT_DAYS = 7          # the default of the rule of the centre «сколько дней преподаватель сам оформляет прошедший урок» (``centre_policy`` takes it from here: one number)
WAITING_CANCEL_LABEL = "Отмена ждёт подтверждения"          # LESSON-TAILS S7: the state label of a lesson whose cancellation waits for the owner (the teacher dashboard shows it as it is)


def lesson_too_old_text(window_days: int) -> str:
    """The refusal of a lesson older than the window - the number comes from the rule of the centre (the catalogue below says it for the default)."""
    return f"Урок старше {window_days} дн. — его закрывает администратор или владелец."


def group_archived() -> OpsError:
    """409 ``GROUP_ARCHIVED``: an archived group is read-only (SPEC O4)."""
    return conflict("GROUP_ARCHIVED", ERROR_CATALOGUE["GROUP_ARCHIVED"][1])


# UZ-С4: the 403 of a role without the money right says its CODE (the screen shows its own card instead of the bare words, and never reads the words)
MONEY_ACCESS_DENIED = "MONEY_ACCESS_DENIED"

# UZ-С4: the 409 ``NOBODY_CAME`` says its message (``Никто не пришёл. …``) and, apart, the QUESTION - the same sentence without its first words; the screen shows the question and never cuts the message by its words (LESSONS 352).
# UZ-С5: ONE rule in ONE place - the message and the question are made of the same two parts (the consequence of finishing; the way out), not typed twice
NOBODY_CAME_CONSEQUENCE = "Если завершить, урок будет считаться проведённым: он засчитывается ученикам (у учеников с пакетом из пакета спишется 1 урок) и войдёт в зарплату преподавателя"
NOBODY_CAME_WAY_OUT = "Если урока не было, нажмите «Урока не было»"
NOBODY_CAME_QUESTION = NOBODY_CAME_CONSEQUENCE + ". " + NOBODY_CAME_WAY_OUT
NOBODY_CAME_MESSAGE = "Никто не пришёл. " + NOBODY_CAME_CONSEQUENCE
NOBODY_CAME_ASKED = "Никто не пришёл. " + NOBODY_CAME_QUESTION        # the answer of the save of the attendance: the message with the way out

# code -> (HTTP status, default message); the catalogue the contract exports (``errors.json``)
ERROR_CATALOGUE: Dict[str, tuple[int, str]] = {
    "DUPLICATE_SLOT": (409, "Такой урок уже есть в расписании группы"),
    "TEACHER_BUSY": (409, "У преподавателя уже есть урок в это время"),
    "GROUP_ARCHIVED": (409, "Группа в архиве: изменить её нельзя. Верните её из архива"),
    "VALID_FROM_PAST": (422, "Дата начала не может быть в прошлом"),
    "END_BEFORE_START": (422, "Дата окончания не может быть раньше даты начала"),
    "NO_STUDENTS": (409, "В группе нет учеников — урок начать нельзя. Добавьте учеников в группу."),
    "NO_STUDENTS_COMPLETE": (409, "В составе урока нет учеников — завершить нельзя. Отметьте «Урока не было»."),
    "ATTENDANCE_CONFLICT": (409, "Отметки уже изменил другой сотрудник"),
    "LESSON_HAS_LIVE_EXAM": (409, "У урока есть незавершённый экзамен"),
    "LESSON_TOO_OLD": (403, lesson_too_old_text(LESSON_WINDOW_DEFAULT_DAYS)),
    "LESSON_OUTSIDE_WINDOW": (422, "Урок вне окна уроков без отметки"),
    "PERIOD_CLOSED": (409, "Месяц закрыт (зарплата сохранена). Чтобы изменить урок, переоткройте месяц (это делает владелец или администратор с доступом к деньгам)"),
    "MONEY_RIGHT_REQUIRED": (403, "Это действие меняет деньги: его выполняет владелец или администратор с доступом к деньгам"),
    "NOBODY_CAME": (409, NOBODY_CAME_MESSAGE),
    "LESSON_NOT_HELD": (404, "Проведённого урока нет: возвращать нечего"),
    "NOT_LESSON_TEACHER": (403, "Этот урок ведёт другой преподаватель"),
    "TARGET_NOT_TEACHER": (422, "Выберите преподавателя центра"),
    "TEACHER_REQUIRED": (422, "Выберите преподавателя"),
    "LESSON_TEACHER_CHANGED": (409, "Преподаватель урока уже изменён"),
    "LESSON_CANCELLED": (409, "Урок отменён"),
    "LESSON_NOT_FOUND": (404, "Урок не найден"),
    "STATUS_USE_ARCHIVE_ACTION": (422, "Используйте «В архив» / «Вернуть из архива» у группы"),
    "GROUP_ARCHIVE_BLOCKED": (409, "Группу нельзя архивировать"),
    "ALREADY_ARCHIVED": (409, "Группа уже в архиве"),
    "NOT_ARCHIVED": (409, "Группа не в архиве"),
    "TEACHER_INACTIVE": (409, "Преподаватель группы больше не ведёт уроки"),
    "EXAM_SERVICE_UNAVAILABLE": (503, "Не удалось проверить экзамены группы. Повторите попытку."),
    "MEMBER_HAS_ASSIGNMENTS": (409, "У сотрудника есть группы или начатые уроки"),
    "NOT_REMOVED": (409, "Сотрудник не удалён"),
    "UNASSIGNED_NOT_CONFIRMED": (422, "Подтвердите, что группа останется без преподавателя"),
    "EMAIL_REQUIRED": (422, "Укажите email приглашаемого сотрудника"),
    "EMAIL_INVALID": (422, "Проверьте email приглашаемого сотрудника"),
    "ONLY_OWNER_INVITES_ADMIN": (403, "Приглашать администраторов может только владелец"),
    "ALREADY_MEMBER": (409, "Этот email уже работает в центре"),
    "EMAIL_IN_OTHER_ORG": (409, "Этот email уже зарегистрирован в другом центре. Пока один email работает только в одном центре."),
    "INVITE_EMAIL_MISMATCH": (400, "Это приглашение выдано для другого email"),
    "IMPORT_IN_PROGRESS": (409, "Импорт уже выполняется. Подождите минуту"),
    "STAFF_ROLE_REQUIRED": (403, "Добавлять учеников может администратор центра"),
    "GROUP_NOT_FOUND": (404, "Группа не найдена"),
    "MEMBER_NOT_FOUND": (404, "Сотрудник не найден"),
    "VALID_FROM_RANGE": (422, "Дата начала не может быть позже чем через 365 дней"),
    # Money-1 R3 n1: the codes of the closed period / the return of a lesson / the list «Требует разбора», in the catalogue the contract exports
    "SHEET_NOT_FOUND": (404, "Зарплата за этот месяц не сохранена: переоткрывать нечего"),
    "REASON_REQUIRED": (422, "Причина: от 3 до 500 символов"),
    "LESSON_IN_PROGRESS": (409, "Урок идёт: сначала завершите его, затем назначьте того, кто провёл"),
    "MONTH_INVALID": (422, "Месяц указывается в формате ГГГГ-ММ, например 2026-09"),
    "REVISION_REQUIRED": (422, "Обновите страницу и повторите: данные месяца устарели"),
    "SHEET_CHANGED": (409, "Зарплату за месяц уже изменили. Обновите страницу и проверьте, нужно ли переоткрывать месяц"),
    "VERSION_REQUIRED": (422, "Обновите страницу и повторите: нужна текущая версия урока"),
    "RESTORE_BEFORE_START": (409, "Этот урок был раньше начала учёта центра: вернуть его на отметку нельзя"),
}

# ---------------------------------------------------------------------------------------- window rule (decision 7)

# LESSON-RULES С0: the number of days is the rule of the CENTRE (``centre_policy.LESSON_WINDOW_DAYS``), asked ONCE per request and handed here - there is no constant beside the code.


def teacher_lesson_window_start(today: date, window_days: int) -> date:
    """A teacher closes / reconciles / cancels lessons with ``lesson_date >= today - window_days`` (SPEC decision 7; the window is the rule of the centre)."""
    return today - timedelta(days=window_days)


def lesson_age_days(lesson_date: date, today: date) -> int:
    return (today - lesson_date).days


def is_too_old_for_teacher(lesson_date: date, today: date, window_days: int) -> bool:
    return lesson_date < teacher_lesson_window_start(today, window_days)


# ------------------------------------------------------------------------------------------------- small helpers

def normalize_room(value: Optional[str]) -> Optional[str]:
    """``room`` is stored as typed or as ``None`` (SPEC O11): blank -> ``None``; no placeholder is invented."""
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def room_key(value: Optional[str]) -> Optional[str]:
    """Case- and space-insensitive key of a room, for the ``ROOM_BUSY`` warning."""
    room = normalize_room(value)
    return " ".join(room.lower().split()) if room else None


def minutes_overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    """Half-open intervals: 10:00-11:30 and 11:30-13:00 do not overlap."""
    return a_start < b_end and a_end > b_start


def hhmm_to_minutes(value: str) -> int:
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


def full_name(user: Any) -> Optional[str]:
    if user is None:
        return None
    name = f"{user.first_name or ''} {user.last_name or ''}".strip()
    return name or None


def name_parts(user: Any) -> dict:
    """Money-1 V7/Н7: the parts of a person's name next to a ready ``teacher_name`` - the front assembles «Имя Фамилия» (lists, titles) or «Фамилия И.» (sentences) itself."""
    if user is None:
        return {"first_name": None, "last_name": None}
    return {"first_name": (user.first_name or "").strip() or None, "last_name": (user.last_name or "").strip() or None}


def short_name(user: Any) -> Optional[str]:
    """«Рахимов Т.» as the spec shows it (last name + initial of the first name)."""
    if user is None:
        return None
    last = (user.last_name or "").strip()
    first = (user.first_name or "").strip()
    if last and first:
        return f"{last} {first[0]}."
    return last or first or None


# ------------------------------------------------------------------------------------ student status (O15)


def student_status_view(status: Optional[str], has_group: bool) -> str:
    """``status_view`` of a student (SPEC O15): the DB status stays ("active" = "was enrolled"); the answer says what is true now.

    ``archived`` -> ``archived``; ``active`` without a live membership -> ``no_group``; a NULL status -> ``new``; else the status itself.
    """
    if status == "archived":
        return "archived"
    if status == "active" and not has_group:
        return "no_group"
    return status or "new"
