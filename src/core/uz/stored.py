"""UZ-С3 А3: a Russian phrase that lies in the database (the reason of a lesson, a comment of a request) is recognised and built AGAIN by the very Russian function that wrote it; the mechanism of С1
writes the pair.  There is no second Uzbek text here.  Not recognised -> nothing is written and the text goes out as it is (a person's words, an old or a cut text).

Called where a stored text is read, before it is glued into another phrase, and by the exit layer for the fields of the kind ``pair``.  Only in an Uzbek request; never raises.
"""
from __future__ import annotations

import calendar
import re
from typing import Optional

from src.core.uz import registry, runtime
from src.core.uz.registry import CYR

# what the code writes when a person gave no reason: whole sentences, known by their text (the closed set; a person's own words are never looked up among the constants)
PLACEHOLDERS = frozenset({"Отмена подтверждена", "Преподаватель отозвал отмену", "Автор отмены отозвал её", "Исправлено"})
_REASON = re.compile(r"Выходной \((.+)\)", re.S)
_MOVED = re.compile(r"Перенесён на (\d\d)\.(\d\d), (\d\d):(\d\d)–(\d\d):(\d\d): (.+)", re.S)
_CONVERTED = re.compile(r"Выходной «(.+)»: отмена урока стала «праздник», подтверждать её не нужно", re.S)
_GONE = re.compile(r"Заменяющий (.+) больше не (.+)\. Нужно новое решение\.", re.S)
_OPEN, _VOIDED = "Выходной «", "» отменён: "
_RETURNED_TAIL = _VOIDED + "урок вернулся. Нужно новое решение."


def _real_time(h: str, m: str) -> bool:
    return int(h) < 24 and int(m) < 60


def _rebuilt(text: str) -> Optional[str]:
    """The Russian function that writes ``text``, called with what the strict pattern found; the result must be the text itself, else ``None``."""
    from src.auth import days_off, stored_texts as st

    made = None
    m = _REASON.fullmatch(text)
    if m:
        made = days_off.lesson_reason_text(m.group(1))
    m = _MOVED.fullmatch(text)
    if m and 1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(1)) <= calendar.monthrange(2024, int(m.group(2)))[1] and _real_time(m.group(3), m.group(4)) and _real_time(m.group(5), m.group(6)):
        made = st.moved_text(f"{m.group(1)}.{m.group(2)}", f"{m.group(3)}:{m.group(4)}", f"{m.group(5)}:{m.group(6)}", m.group(7))
    m = _CONVERTED.fullmatch(text)
    if m:
        made = st.day_off_converted_text(m.group(1))
    m = _GONE.fullmatch(text)
    if m:
        why = next((w for w in st.SUBSTITUTE_WHYS if w == m.group(2)), None)       # the constant of the code, not the piece cut out of the text
        if why is not None:
            made = st.substitute_gone_text(m.group(1), why)
    if text.startswith(_OPEN):
        if text.endswith(_RETURNED_TAIL) and len(text) > len(_OPEN) + len(_RETURNED_TAIL):
            made = st.day_off_returned_text(text[len(_OPEN):-len(_RETURNED_TAIL)])
        else:
            for ending in st.DAY_OFF_ENDINGS:
                tail = _VOIDED + ending
                if text.endswith(tail) and len(text) > len(_OPEN) + len(tail):
                    made = st.day_off_released_text(text[len(_OPEN):-len(tail)], ending)
                    break
    return made if made == text else None


def read(kind: str, text):
    """``text`` itself; in an Uzbek request, a stored sentence that is recognised also gets its pair into the list of the request."""
    try:
        reg = runtime.REG.get()
        if reg is None or runtime.STORED.get() is None or type(text) is not str or not CYR.search(text) or text in reg:
            return text
        if text in PLACEHOLDERS:
            uz, _why = registry.text_uz(text)
            if isinstance(uz, str):
                runtime.put(reg, text, uz, "stored")
            return text
        _rebuilt(text)
    except Exception as exc:                  # noqa: BLE001 - the Uzbek side is a decoration
        try:
            runtime.note("stored", "read_failed:" + type(exc).__name__)
        except Exception:                     # noqa: BLE001
            pass
    return text
