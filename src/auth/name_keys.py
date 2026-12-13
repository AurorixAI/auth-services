"""ONE key of a person's name and ONE key of a phone (ALGO-80 step 4, SPEC 16.1-16.2, 20.7-20.8): the import and the page «Новый ученик» both ask a student of the centre «is it the same person?» through these functions.

The key of a name: the words of the surname and the first name, Latin letters read as Cyrillic (Uzbek and Russian Latin), then the normaliser of the exam entry
(``student_identity.normalize_name``: apostrophes, dashes, Uzbek Cyrillic, ``ё`` = ``е``), the order of the words does not matter.  Two names are candidates for «the same person» only when
the SETS of words are equal; a phone is the other half of the proof (``same_person``).  ``normalize_name`` itself and the exam entry are not touched.
«ий» + «е» is read as «ие» in both scripts (Aliyev = Алиев, Valiyev, Gʻaniyev); «Mariya» = «Мария», «Yevgeniy» = «Евгений», «Aliya» = «Алия» do not change.
Not covered (accepted): a double name written together or apart (Abdulaziz / Abdul Aziz).
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

from .student_identity import MAX_EXTRA_NAME_WORDS, normalize_name

# an apostrophe in any of its shapes right after «o» / «g» is the Uzbek letter ў / ғ (Oʻ O‘ O' ...); read BEFORE the normaliser deletes the apostrophes
_APOSTROPHE = "'‘’ʻʼ`´"
_UZ_UNITS = (
    (re.compile("o[" + re.escape(_APOSTROPHE) + "]"), "у"),
    (re.compile("g[" + re.escape(_APOSTROPHE) + "]"), "г"),
)
# the longest sequences first (the scan takes the first that fits)
_DIGRAPHS = (
    ("dzh", "ж"), ("sh", "ш"), ("ch", "ч"), ("yo", "е"), ("yu", "ю"), ("ya", "я"), ("ts", "ц"), ("kh", "х"), ("zh", "ж"), ("dj", "ж"),
)
_LETTERS = {
    "a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф", "g": "г", "h": "х", "i": "и", "j": "ж", "k": "к", "l": "л", "m": "м",
    "n": "н", "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у", "v": "в", "w": "в", "x": "х", "y": "й", "z": "з",
}
_REMOVED_AFTER = str.maketrans({"ъ": None, "ь": None, "э": "е"})


def latin_to_cyrillic(raw: Optional[str]) -> str:
    """Latin letters of ``raw`` read as Cyrillic (20.7); everything else stays.  ``ye`` at the start of a word is ``е``, elsewhere ``й`` + ``е``."""
    text = (raw or "").lower()
    for pattern, cyrillic in _UZ_UNITS:
        text = pattern.sub(cyrillic, text)
    out = []
    i = 0
    while i < len(text):
        for latin, cyrillic in _DIGRAPHS:
            if text.startswith(latin, i):
                out.append(cyrillic)
                i += len(latin)
                break
        else:
            if text.startswith("ye", i) and (i == 0 or not text[i - 1].isalpha()):
                out.append("е")
                i += 2
            else:
                out.append(_LETTERS.get(text[i], text[i]))
                i += 1
    return "".join(out)


def name_words(*parts: Optional[str]) -> Tuple[str, ...]:
    """The distinct words of the name parts, comparable across scripts, sorted (so the order of the words and of the parts never matters)."""
    words = set()
    for part in parts:
        text = normalize_name(latin_to_cyrillic(part)).replace("дж", "ж").translate(_REMOVED_AFTER).replace("ийе", "ие")      # the surnames of the type Aliyev / Valiyev: «iy» + «e» = «ие» on BOTH sides (Алиев)
        words.update(text.split())
    return tuple(sorted(words))


def name_key(last: Optional[str], first: Optional[str]) -> str:
    """ONE key of the name of a person (the file's «Фамилия» + «Имя», or the card's ``last_name`` + ``first_name``): the sorted words joined by a space; empty = no name."""
    return " ".join(name_words(last, first))


def name_key_of(full_name: Optional[str]) -> str:
    """The same key from one string typed in one field («Джамшид Каримов» on the page «Новый ученик»)."""
    return " ".join(name_words(full_name))


def extra_words_only(key_a: str, key_b: str) -> bool:
    """20.8: the two names differ ONLY by extra words (a patronymic, «угли», «кизи»): one set of words holds the other (at least two common words) and the rest are 1..``MAX_EXTRA_NAME_WORDS`` words.
    Such a pair is a candidate only together with an equal phone, and always WITH a question."""
    a, b = set(key_a.split()), set(key_b.split())
    small, big = (a, b) if len(a) <= len(b) else (b, a)
    return len(small) >= 2 and small < big and len(big - small) <= MAX_EXTRA_NAME_WORDS


def phone_key(raw: Optional[str]) -> Optional[str]:
    """ONE key of a phone for the students of the centre and the rows of the file (12.1, 15.3): only the digits; 12 digits from 998 -> the last 9; 10 digits from 8 or 0 -> the last 9;
    9 digits as they are; 11 digits from 7 or 8 -> the last 10; otherwise all the digits.  No digits («-», «нет») = no phone (``None``).  Equal keys = one phone; «one is the end of the other» is NOT a rule (not transitive).
    (``demo_requests.normalise_phone`` answers another question - «is it a number we can call, in the +998 form» - and is left alone: its tests pin its words.)"""
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if not digits:
        return None
    if len(digits) == 12 and digits.startswith("998"):
        return digits[-9:]
    if len(digits) == 10 and digits[0] in "08":
        return digits[-9:]
    if len(digits) == 11 and digits[0] in "78":
        return digits[-10:]
    return digits


def same_person(name_a: str, phone_a: Optional[str], name_b: str, phone_b: Optional[str]) -> bool:
    """16.2: the person is CONFIRMED when the key of the name is equal and the key of the phone is equal and not empty."""
    return bool(name_a) and name_a == name_b and phone_a is not None and phone_a == phone_b
