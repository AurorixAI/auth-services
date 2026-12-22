"""UZ-П5: the language of a FILE the server writes (a workbook, a CSV, its name): one question and one way to say a phrase.

``uzbek_file()`` - the person who asked works in Uzbek AND the Uzbek texts are on (``request_language()``); otherwise the file is Russian, byte for byte as before.
``say(text)`` - a phrase of the SERVER in the language of the file: the pair of the request first, then the constants of the dictionary; a phrase nobody knows stays Russian.
A text of a PERSON (a name, a group, a comment, a reason) never goes through ``say``: a comment «аванс» equal to a word of the dictionary would come out translated.
The answers of JSON are translated by the exit layer; a file is not JSON, so what the layer does for a field is done here for a cell.
"""
from __future__ import annotations

from typing import Any

from src.core.request_lang import UZ, request_language


def uzbek_file() -> bool:
    return request_language() == UZ


def say(text: Any) -> Any:
    if not isinstance(text, str) or not text or not uzbek_file():
        return text
    from src.core.uz import runtime                         # not imported without the variable: the Russian server never loads the dictionary
    from src.core.uz.outgoing import translate_string

    return translate_string(text, runtime.REG.get() or {})[0]
