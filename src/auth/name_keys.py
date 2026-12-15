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

import hashlib
import itertools
import json
import re
from functools import lru_cache
from typing import FrozenSet, Iterable, List, NamedTuple, Optional, Set, Tuple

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


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# The READINGS of a name and the ONE degree of likeness (IMPORT_NAMES_THEORY §3, §4, §8).  The import asks «is it the same child written otherwise?» ONLY through ``similarity``: the links, the defaults,
# «no seats», the hints and the mass buttons all read it.  Nothing here confirms a person (that is ``same_person`` with the strict key and a phone) and nothing here changes the strict key or ``normalize_name``.
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
SPELLING, GUESS = "spelling", "guess"      # the degrees (the worse is the later); no likeness = ``None``
_WORSE = (SPELLING, GUESS)
_LATIN = re.compile("[a-z]")
_DELIMITERS = re.compile(r"[\s\-‐‑‒–—,.]+")
_BARE_O = re.compile("([oOоО])[" + re.escape(_APOSTROPHE) + "]")      # «o'» read as «o»: the apostrophe was not typed
_ANY_APOSTROPHE = re.compile("[" + re.escape(_APOSTROPHE) + "]")
_LYA = re.compile("ля(?=\\w)")
_LLOH = re.compile("лах$")
# §4: one sound = one letter, applied in this order to a word that is already Cyrillic (о = а, ы = и, йо = ё = я = е = э, й = и, a double letter = one, -уддин = -иддин ...)
_FOLDS = tuple((re.compile(p), r) for p, r in (
    ("йу", "ю"), ("йа", "я"), ("йо", "е"), ("йю", "ю"), ("йя", "я"), ("о", "а"), ("ы", "и"), ("я", "е"), ("([аеиуюэ])йе", r"\1е"),
    ("ей(?=[бвгджзклмнпрстфхцчшщ])", "ай"), ("й", "и"), (r"([а-я])\1", r"\1"), ("ие", "е"), ("у[дт]?дин", "идин")))
# §4.8: the frequent names with another root of the writing (read from the START of the word, after the folds above)
_ROOTS = (("ибрагим", "ибрахим"), ("мухамед", "мухамад"), ("ахмед", "ахмад"), ("фируз", "феруз"), ("тимур", "темур"), ("сетар", "ситар"), ("искандер", "искандар"), ("хадиж", "хадич"),
          ("бегзад", "бекзад"), ("хужа", "хажа"), ("ишак", "исхак"), ("махим", "максим"), ("алехе", "алексе"), ("алеха", "алекса"))
_SON = {"угли", "агли", "кизи"}      # «ўғли / оғли / қизи / qizi» after the folds
_PATRONYMIC = re.compile("(авич|евич|авна|евна)$")
_ENDINGS = ("жан", "бек", "хан")      # -жон / -бек / -хон after the folds (guess б)
_MIN_STEM = 3


class Readings(NamedTuple):
    """What a name can be read as.  ``plain``: the readings as written (with and without a typed apostrophe); ``guess``: the readings that need a guess (the ending -жон/-бек/-хон dropped, the extra words dropped);
    ``guess_o``: a Latin «o» without an apostrophe read as «ў» (compared with a name written in Cyrillic only); ``patronymic``: the stems of the patronymic (it is NOT in the readings), ``None`` = there is none."""
    plain: FrozenSet[str]
    guess: FrozenSet[str]
    guess_o: FrozenSet[str]
    latin: bool
    patronymic: Optional[FrozenSet[str]]
    buckets: FrozenSet[str]      # every reading: two names that are alike share one of them (the search of the candidates)
    digest: str      # a short mark of all of it (the token of the preview moves when a name is spelled in another way)


def _combine(parts: Iterable[FrozenSet[str]]) -> Set[str]:
    return {" ".join(sorted(set(combo))) for combo in itertools.product(*parts)}


@lru_cache(maxsize=None)
def _fold(word: str) -> str:
    text = latin_to_cyrillic(word)
    if not _LATIN.search(word.lower()):
        text = _LYA.sub("ла", text).replace("лю", "лу")      # Гулямов = Гуломов; before the soft sign goes (Ильяс stays Илёс); not at the end of a word (Оля is not Алла)
    text = normalize_name(text).replace("дж", "ж").translate(_REMOVED_AFTER)
    for pattern, replacement in _FOLDS:
        text = pattern.sub(replacement, text)
    for old, new in _ROOTS:
        if text.startswith(old):
            text = new + text[len(old):]
    return _LLOH.sub("ла", text)


@lru_cache(maxsize=None)
def _read(word: str) -> Tuple[FrozenSet[str], FrozenSet[str]]:
    """``(plain, with the guess «o» = «ў»)`` readings of ONE word (§4.9: a missed apostrophe gives the word two readings)."""
    plain = frozenset({_fold(word), _fold(_BARE_O.sub(r"\1", word).replace("ў", "о").replace("Ў", "О"))})
    if not _LATIN.search(word.lower()) or _ANY_APOSTROPHE.search(word):
        return plain, plain
    spots = [i for i, ch in enumerate(word) if ch in "oO"][:3]
    marked = set(plain)
    for size in range(1, len(spots) + 1):
        for combo in itertools.combinations(spots, size):
            chars = list(word)
            for i in combo:
                chars[i] += "'"
            marked.add(_fold("".join(chars)))
    return plain, frozenset(marked)


def _split_patronymic(words: List[str]) -> Tuple[List[str], Optional[FrozenSet[str]]]:
    """§4.10: the patronymic is not the first word of the cell «Имя»: a word on -ович / -евич / -овна / -евна, or the word before ўғли / қизи; the name is read without it."""
    for i in range(1, len(words)):
        folded = _fold(words[i])
        if i >= 2 and folded in _SON:
            return words[:i - 1] + words[i + 1:], _read(words[i - 1])[1]
        if _PATRONYMIC.search(folded):
            return words[:i] + words[i + 1:], frozenset(_PATRONYMIC.sub("", r) for r in _read(words[i])[1])
    return words, None


def _without_ending(reading: str) -> Optional[str]:
    return next((reading[:-len(e)] for e in _ENDINGS if reading.endswith(e) and len(reading) >= len(e) + _MIN_STEM), None)


@lru_cache(maxsize=None)
def readings(last: Optional[str], first: Optional[str]) -> Readings:
    """The readings of a person's name (the surname and the first name, each as the cell holds it); the words of one cell written together or apart are one."""
    last_words = [w for w in _DELIMITERS.split(last or "") if w]
    name_words, patronymic = _split_patronymic([w for w in _DELIMITERS.split(first or "") if w])
    words = last_words + name_words
    if not words:
        return Readings(frozenset(), frozenset(), frozenset(), False, None, frozenset(), "")
    latin = any(_LATIN.search(w.lower()) for w in words)
    plain: Set[str] = set()
    marked: Set[str] = set()
    for variant in {tuple(words), tuple(x for x in ("".join(last_words), "".join(name_words)) if x)}:      # Абдул Азиз = Abdulaziz
        plain |= _combine(_read(w)[0] for w in variant)
        marked |= _combine(_read(w)[1] for w in variant)
    own, at = [_read(w)[0] for w in words], len(last_words)
    guess: Set[str] = set()
    if name_words:
        ends = frozenset(s for s in map(_without_ending, own[at]) if s)      # guess (б): Азизжон — Азиз
        if ends:
            guess |= _combine(own[:at] + [ends] + own[at + 1:])
        later = range(at + 1, len(words))      # guess (в): the words after the name, at most two (Aziz Rustam — Азиз)
        for dropped in itertools.chain(itertools.combinations(later, 1), itertools.combinations(later, 2)):
            kept = [p for i, p in enumerate(own) if i not in dropped]
            if len(kept) >= 2:
                guess |= _combine(kept)
    guess -= plain
    guess_o = frozenset(marked - plain) if latin else frozenset()
    every = frozenset(plain | guess | guess_o)
    digest = hashlib.sha1(json.dumps([sorted(every), sorted(patronymic or ()), latin], ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
    return Readings(frozenset(plain), frozenset(guess), guess_o, latin, patronymic, every, digest)


def similarity(a: Readings, b: Readings) -> Optional[str]:
    """THE rule of «written otherwise» (§3): ``SPELLING`` = one name written in another way (or a patronymic on one side only), ``GUESS`` = alike only by a guess, ``None`` = not alike.
    A guess is compared with the plain reading of the other side, never with another guess; «o» = «ў» only against a name written in Cyrillic.  Patronymics on both sides must meet.
    Several rules at work (a patronymic on one side AND a guess in the name): the WORSE degree stands."""
    if not a.plain or not b.plain or (a.patronymic is not None and b.patronymic is not None and not a.patronymic & b.patronymic):
        return None
    if a.plain & b.plain:
        name = SPELLING
    elif (a.guess | (frozenset() if b.latin else a.guess_o)) & b.plain or (b.guess | (frozenset() if a.latin else b.guess_o)) & a.plain:
        name = GUESS
    else:
        return None
    return max([name] + ([SPELLING] if (a.patronymic is None) != (b.patronymic is None) else []), key=_WORSE.index)
