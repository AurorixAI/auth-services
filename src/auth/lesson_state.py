"""THE one classifier of the state of a lesson of the schedule (REGIME-PREVIEW правка 3, А5; moved out of ``my_payroll_profile``, which keeps using it with the same behaviour).

A lesson of the schedule is in ONE of three states by its attendance row: CANCELLED (the row says so, whatever the kind), COMPLETED (a closed attendance) or OPEN (no row, or a row that is not closed: «без отметки» /
«урок начат и не закрыт»).  The reason codes and the words of the profile of a teacher («Не вошли в зарплату») and the words of a cancelled lesson live here, so the window of the change of the way of paying (lessons that wait for a mark)
and the profile of the payroll never judge the same lesson twice in two ways."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Optional, Tuple
from uuid import UUID

from .cancellation_kind import CANCELLED_BY_DAY_OFF_TEXT, KIND_WORDS, UNCONFIRMED

# the state of a lesson by its row
CANCELLED, COMPLETED, OPEN = "cancelled", "completed", "open"

# reason codes of «Не вошли» (С4)
UNMARKED, IN_PROGRESS, CANCEL_PENDING, CANCELLED_CENTRE, CANCELLED_HOLIDAY, DAY_OFF = "unmarked", "in_progress", "cancel_pending", "cancelled_centre", "cancelled_holiday", "day_off"
MOVED, REPLACED = "moved", "replaced"
TEXT_UNMARKED, TEXT_IN_PROGRESS = "Без отметки", "Урок начат и не закрыт"
NEXT_ADMIN_MARKS, NEXT_CLOSE_IN_JOURNAL = "отметку ставит администратор", "закройте урок в журнале"
NEXT_PENDING, NEXT_REPLACED = "ждёт подтверждения центра", "урок в его зарплате"
TEXT_CANCELLED = "Отменён"


def of_row(row: Any) -> str:
    """The state of a lesson by its attendance row (``None`` = there is no row: the lesson was not opened)."""
    status = getattr(row, "status", None)
    if status == "cancelled":
        return CANCELLED
    if status == "completed":
        return COMPLETED
    return OPEN


def open_code(in_progress: bool) -> Tuple[str, str]:
    """``(code, text)`` of a lesson that waits for a mark: begun and not closed, or without any mark."""
    return (IN_PROGRESS, TEXT_IN_PROGRESS) if in_progress else (UNMARKED, TEXT_UNMARKED)


def cancelled(row: Any, key: Tuple[str, str, str], me: UUID, moved: Dict[Tuple[str, str, str], Any], pending: set) -> Tuple[str, str, Optional[str]]:
    """``(code, text, next_text)`` of a cancelled lesson of mine: the words of the server (``KIND_WORDS``, ``CANCELLED_BY_DAY_OFF_TEXT``); the reason of a waiting cancellation only when the TEACHER wrote it."""
    if moved.get(key):
        return MOVED, f"Перенесён на {date.fromisoformat(moved[key]).strftime('%d.%m')}", None
    if row.day_off_id is not None:
        return DAY_OFF, CANCELLED_BY_DAY_OFF_TEXT.split(":")[0], None            # the tail of the sentence («отмените сам выходной») is the owner's way out, not the teacher's
    if key in pending or row.cancellation_kind == UNCONFIRMED:
        own = row.marked_by == me and (row.cancellation_reason or "").strip()
        return CANCEL_PENDING, f"{TEXT_CANCELLED}: {own}" if own else TEXT_CANCELLED, NEXT_PENDING
    if row.cancellation_kind == "holiday":
        return CANCELLED_HOLIDAY, f"{TEXT_CANCELLED}: {KIND_WORDS['holiday']}", None
    if row.cancellation_kind == "centre":
        return CANCELLED_CENTRE, f"{TEXT_CANCELLED}: {KIND_WORDS['centre']}", None
    return CANCELLED_CENTRE, TEXT_CANCELLED, None                                   # an old cancellation: no kind, neutral for the money
