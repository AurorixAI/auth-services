"""The sentences the server WRITES into the database (the reason of a lesson, a comment of a request of «Замены»): ONE function each, so that the place that writes them and the place that
reads them back for an Uzbek reader (``src.core.uz.stored``) build the very same Russian text (UZ-С3 А3).  The endings are constants of this file: a reader that recognises a stored sentence
hands the constant itself to the function, never a piece cut out of the text."""
from __future__ import annotations

import re
from typing import Optional

ENDING_STAYS_HOLIDAY = "урок остался отменённым как «праздник»"
ENDING_KEPT_HOLIDAY_PAYROLL_CLOSED = "ждущая отмена осталась «праздник»: месяц зарплаты закрыт"
ENDING_CENTRE_AGAIN = "отмена снова «по вине центра»"
ENDING_WAITS_AGAIN = "ждущая отмена снова ждёт решения"
ENDING_CONFIRM_AGAIN = "отмена урока снова ждёт подтверждения"
DAY_OFF_ENDINGS = (ENDING_STAYS_HOLIDAY, ENDING_KEPT_HOLIDAY_PAYROLL_CLOSED, ENDING_CENTRE_AGAIN, ENDING_WAITS_AGAIN, ENDING_CONFIRM_AGAIN)

WHY_NOT_TEACHING = "ведёт уроки"
WHY_LEFT_CENTRE = "работает в центре"
SUBSTITUTE_WHYS = (WHY_NOT_TEACHING, WHY_LEFT_CENTRE)



def day_off_released_text(reason: str, ending: str) -> str:
    """The reason a lesson carries when the day off is voided: ``Выходной «Хайит» отменён: …`` (``ending`` is one of ``DAY_OFF_ENDINGS``)."""
    return f"Выходной «{reason}» отменён: {ending}"


def day_off_converted_text(reason: str) -> str:
    return f"Выходной «{reason}»: отмена урока стала «праздник», подтверждать её не нужно"


def day_off_returned_text(reason: str) -> str:
    return f"Выходной «{reason}» отменён: урок вернулся. Нужно новое решение."


def moved_text(day_month: str, start: str, end: str, reason: str) -> str:
    """The text of a lesson moved by a decision: ``Перенесён на 05.11, 10:00–11:30: причина``."""
    return f"Перенесён на {day_month}, {start}–{end}: {reason}"


_MOVED_RE = re.compile(r"Перенесён на (\d\d\.\d\d), (\d\d:\d\d)–(\d\d:\d\d): (.+)", re.S)


def moved_reason_of(text: Optional[str]) -> Optional[str]:
    """UZ-С4: the reason of a move WITHOUT the wrapper of ``moved_text`` (the screen of a moved lesson says the move itself, so it needs the reason alone).  The text is read by the pattern of the function that wrote it and
    must be built AGAIN by it (a person's own sentence that only looks like it is not cut); ``None`` for any other text."""
    m = _MOVED_RE.fullmatch(text or "")
    if m is None or moved_text(m.group(1), m.group(2), m.group(3), m.group(4))[:500] != text:        # the writer cuts at 500
        return None
    return m.group(4).strip() or None


def substitute_gone_text(name: str, why: str) -> str:
    """The comment of the new request of a substitute who left (``why`` is one of ``SUBSTITUTE_WHYS``)."""
    return f"Заменяющий {name} больше не {why}. Нужно новое решение."
