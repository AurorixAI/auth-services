"""ONE key of a person's name and ONE key of a phone (ALGO-80 step 4, SPEC 16.1-16.2, 20.7-20.8): the import asks a student of the centre «is it the same person?» through these functions.

The key of a name: the words of the surname and the first name, Latin letters read as Cyrillic (Uzbek and Russian Latin), then the normaliser of the exam entry
(``student_identity.normalize_name``: apostrophes, dashes, Uzbek Cyrillic, ``ё`` = ``е``), the order of the words does not matter.  Two names are candidates for «the same person» only when
the SETS of words are equal; a phone is the other half of the proof (``same_person``).  ``normalize_name`` itself and the exam entry are not touched.
A vowel + «йе» is read as the vowel + «е» in both scripts (Aliyev = Алиев, Abdullayev = Абдуллаев, Musayev, Boboyev, Gʻaniyev); «Mariya» = «Мария», «Yevgeniy» = «Евгений», «Aliya» = «Алия» do not change.
TWO levels (21.5): the SOFT key (``name_key``) folds ё = е and э = е and makes two names a CANDIDATE; the STRICT key (``name_key_strict``) does not fold them, the rest of the normalisation is the same, and only
an equal strict key together with an equal phone CONFIRMS the person («Ёркин» / «Эркин», «Ёлкина» / «Елкина» with one family phone are a question, never a confirmation).  Latin «yo» is «ё» in the strict key; a Latin «e» at the start of a word is «э» in it: «Evgeniy» / «Евгений», «Ekaterina» / «Екатерина», «Egor» / «Егор» are a QUESTION (a candidate with the same phone), never a confirmation.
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
    ("dzh", "ж"), ("sh", "ш"), ("ch", "ч"), ("yo", "ё"), ("yu", "ю"), ("ya", "я"), ("ts", "ц"), ("kh", "х"), ("zh", "ж"), ("dj", "ж"),
)
_LETTERS = {
    "a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф", "g": "г", "h": "х", "i": "и", "j": "ж", "k": "к", "l": "л", "m": "м",
    "n": "н", "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у", "v": "в", "w": "в", "x": "х", "y": "й", "z": "з",
}
_REMOVED_AFTER = str.maketrans({"ъ": None, "ь": None, "э": "е"})
_REMOVED_STRICT = str.maketrans({"ъ": None, "ь": None})
_KEPT_YO = "ѳ"      # the strict key keeps «ё» apart from «е»: the normaliser of the exam entry folds it, so the letter is hidden from it under a mark no name has
_VOWELS_BEFORE_YE = "аеиоуыюяѳэ"
_VOWEL_YE = re.compile("([" + _VOWELS_BEFORE_YE + "])йе")


def latin_to_cyrillic(raw: Optional[str], strict: bool = False) -> str:
    """Latin letters of ``raw`` read as Cyrillic (20.7); everything else stays.  ``ye`` at the start of a word is ``е``, elsewhere ``й`` + ``е``.
    ``strict`` (26.3): a Latin «e» at the START of a word is «э» (the Uzbek Latin writes the Russian «э» so: Erkin = Эркин, Elyor = Элёр, Eshmatov = Эшматов); the soft key folds «э» into «е» anyway, so
    «Erkin» / «Еркин» are a candidate with a question.  Known and accepted: «Майер» / «Маер» are strictly equal (the soft key and the strict key both read a Cyrillic «й» before a vowel as it is, 21.4), «Elena» / «Елена» are a question."""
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
            elif strict and text[i] == "e" and (i == 0 or not text[i - 1].isalpha()):
                out.append("э")
                i += 1
            else:
                out.append(_LETTERS.get(text[i], text[i]))
                i += 1
    return "".join(out)


def _words(part: Optional[str], strict: bool) -> list:
    text = latin_to_cyrillic(part, strict)
    if strict:
        text = normalize_name(text.replace("ё", _KEPT_YO)).replace("дж", "ж").translate(_REMOVED_STRICT)
    else:
        text = normalize_name(text).replace("дж", "ж").translate(_REMOVED_AFTER)
    return _VOWEL_YE.sub(r"\1е", text).split()      # the surnames of the type Aliyev / Abdullayev / Boboyev: vowel + «йе» = vowel + «е» on BOTH sides (Алиев, Абдуллаев)


def name_words(*parts: Optional[str], strict: bool = False) -> Tuple[str, ...]:
    """The distinct words of the name parts, comparable across scripts, sorted (so the order of the words and of the parts never matters)."""
    words = set()
    for part in parts:
        words.update(_words(part, strict))
    return tuple(sorted(words))


def name_key(last: Optional[str], first: Optional[str]) -> str:
    """ONE key of the name of a person (the file's «Фамилия» + «Имя», or the card's ``last_name`` + ``first_name``): the sorted words joined by a space; empty = no name."""
    return " ".join(name_words(last, first))


def name_key_strict(last: Optional[str], first: Optional[str]) -> str:
    """21.5: the STRICT key - ``name_key`` without the folding of «ё» = «е» and «э» = «е».  Only an equal strict key and an equal phone CONFIRM a person."""
    return " ".join(name_words(last, first, strict=True))


def extra_words_only(key_a: str, key_b: str) -> bool:
    """20.8: the two names differ ONLY by extra words (a patronymic, «угли», «кизи»): one set of words holds the other (at least two common words) and the rest are 1..``MAX_EXTRA_NAME_WORDS`` words.
    Such a pair is a candidate only together with an equal phone, and always WITH a question."""
    a, b = set(key_a.split()), set(key_b.split())
    small, big = (a, b) if len(a) <= len(b) else (b, a)
    return len(small) >= 2 and small < big and len(big - small) <= MAX_EXTRA_NAME_WORDS


def similar(key_a: str, phone_a: Optional[str], key_b: str, phone_b: Optional[str]) -> bool:
    """SPEC 29 / 34.1 (ONE place of «similar», next to «confirmed» = ``same_person``): two people may be one person when the SOFT keys of the names are equal, or when the names differ only by extra words and the phone is the same and not empty.
    Only a chain of such pairs makes a link of rows of the file and students of the centre; the person is asked, never merged by this."""
    if not key_a or not key_b:
        return False
    return key_a == key_b or (phone_a is not None and phone_a == phone_b and extra_words_only(key_a, key_b))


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
    """16.2 / 21.5: the person is CONFIRMED when the STRICT key of the name (``name_key_strict*``) is equal and the key of the phone is equal and not empty."""
    return bool(name_a) and name_a == name_b and phone_a is not None and phone_a == phone_b
