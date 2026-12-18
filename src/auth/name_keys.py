"""ONE key of a person's name, the READINGS of a name and ONE key of a phone (ALGO-80 step 4, ALGO-78 S-V5; SPEC 16.1-16.2, 20.7-20.8, 70.1; ``IMPORT_NAMES_THEORY.md``): the import asks a student of the centre «is it the same person?» through these functions.

The STRICT key of a name (``name_key_strict``): the words of the surname and the first name, Latin letters read as Cyrillic (Uzbek and Russian Latin), then the normaliser of the exam entry (``student_identity.normalize_name``: apostrophes,
dashes, Uzbek Cyrillic), the order of the words does not matter; it keeps «ё» apart from «е» and «э» from «е».  Only an equal strict key together with an equal phone CONFIRMS a person (``same_person``): «Ёркин» / «Эркин» with one
family phone are a question, never a confirmation.  Latin «yo» is «ё» in the strict key; a Latin «e» at the start of a word is «э» in it.  A vowel + «йе» is read as the vowel + «е» in both scripts (Aliyev = Алиев).
``normalize_name`` itself and the exam entry are not touched.

«Written otherwise» is another question: ``readings`` and ``similarity`` (below) say whether two names are one name written in another way, or alike only by a guess; the person is ASKED, never merged by this.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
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
    ``strict`` (26.3): a Latin «e» at the START of a word is «э» (the Uzbek Latin writes the Russian «э» so: Erkin = Эркин, Elyor = Элёр, Eshmatov = Эшматов); the readings (§4.3) fold «э» into «е» anyway, so
    «Erkin» / «Еркин» are a candidate with a question.  Known and accepted: «Майер» / «Маер» are strictly equal (the strict key reads a Cyrillic «й» before a vowel as it is, 21.4), «Elena» / «Елена» are a question."""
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


def _words(part: Optional[str]) -> list:
    text = normalize_name(latin_to_cyrillic(part, True).replace("ё", _KEPT_YO)).replace("дж", "ж").translate(_REMOVED_STRICT)
    return _VOWEL_YE.sub(r"\1е", text).split()      # the surnames of the type Aliyev / Abdullayev / Boboyev: vowel + «йе» = vowel + «е» on BOTH sides (Алиев, Абдуллаев)


def name_words(*parts: Optional[str]) -> Tuple[str, ...]:
    """The distinct words of the name parts, comparable across scripts, sorted (so the order of the words and of the parts never matters)."""
    words = set()
    for part in parts:
        words.update(_words(part))
    return tuple(sorted(words))


def name_key_strict(last: Optional[str], first: Optional[str]) -> str:
    """21.5: the STRICT key of the name of a person (the file's «Фамилия» + «Имя», or the card's ``last_name`` + ``first_name``): the sorted words joined by a space; empty = no name.  Only an equal strict key and an equal phone CONFIRM a person."""
    return " ".join(name_words(last, first))


def extra_words_only(key_a: str, key_b: str) -> bool:
    """20.8: the two STRICT keys differ ONLY by extra words (a patronymic, «угли», «кизи»): one set of words holds the other (at least two common words) and the rest are 1..``MAX_EXTRA_NAME_WORDS`` words.
    With an equal phone such a pair is the default «this is he» (still a question when the person asks); without it only a guess (``similarity``)."""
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
    """16.2 / 21.5: the person is CONFIRMED when the STRICT key of the name (``name_key_strict*``) is equal and the key of the phone is equal and not empty."""
    return bool(name_a) and name_a == name_b and phone_a is not None and phone_a == phone_b


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# The READINGS of a name and the ONE degree of likeness (IMPORT_NAMES_THEORY §3, §4, §8).  The import asks «is it the same child written otherwise?» ONLY through ``similarity``: the links, the defaults,
# «no seats», the hints and the mass buttons all read it.  Nothing here confirms a person (that is ``same_person`` with the strict key and a phone) and nothing here changes the strict key or ``normalize_name``.
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
SPELLING, GUESS = "spelling", "guess"      # the degrees (the worse is the later); no likeness = ``None``
_LATIN = re.compile("[a-z]")
_DELIMITERS = re.compile(r"[\s\-‐‑‒–—,.]+")
_BARE_O = re.compile("([oOоО])[" + re.escape(_APOSTROPHE) + "]")      # «o'» read as «o»: the apostrophe was not typed
_ANY_APOSTROPHE = re.compile("[" + re.escape(_APOSTROPHE) + "]")
_LYA = re.compile("л[яю](?=\\w)")      # «ля» / «лю» not at the end of a word: an ADDITIONAL reading (Гулямов = Гуломов, Нилюфар = Нилуфар); the word as written stays a reading (Polyakov = Поляков)
_LYA_TO = {"ля": "ла", "лю": "лу"}
_LLOH = re.compile("лах$")
_NOT_O = re.compile("o(?:v|va|vna|vich)$")      # the «o» of the endings -ov / -ova / -ovna / -ovich: a Latin «o» there is never «ў» (it is not counted in the three of guess (а))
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
_MAX_WORDS, _MAX_READINGS = 5, 64      # THE limit of the variants (§8), kept in ``_combine`` alone: one choice of the words gives at most 64 readings (over it: only the words as written); more than five words (the patronymic taken off) = ONE plain reading and no guesses
_CACHE = 20_000      # the words and the names are remembered for a file (3000 people: 0.05 s); the server serves many centres, so the memory is bounded


class Readings(NamedTuple):
    """What a name can be read as.  ``plain``: the readings as written (with and without a typed apostrophe); ``guess``: the readings that need a guess (the ending -жон/-бек/-хон dropped, the extra words dropped);
    ``guess_o``: a Latin «o» without an apostrophe read as «ў» (compared with a name written in Cyrillic only); ``patronymic``: the stems of the patronymic (it is NOT in the readings), ``None`` = there is none."""
    plain: FrozenSet[str]
    guess: FrozenSet[str]
    guess_o: FrozenSet[str]
    latin: bool
    patronymic: Optional[FrozenSet[str]]
    buckets: FrozenSet[str]      # every reading and the strict key: two names that are alike share one of them (the search of the candidates)
    strict: str      # the strict key of the name: an EQUAL strict key is a spelling at least (§3)
    digest: str      # a short mark of the readings, the guesses and the patronymic (the token of the preview moves when a name is spelled in another way)


def _combine(parts: List[Tuple[str, ...]]) -> Set[str]:
    """The names made of one reading of every word (the first reading of a word is the one as written).  Over ``_MAX_READINGS`` of them: only the readings as written - the limit of the variants lives HERE."""
    if math.prod(len(p) for p in parts) > _MAX_READINGS:
        parts = [p[:1] for p in parts]
    return {" ".join(sorted(set(combo))) for combo in itertools.product(*parts)}


@lru_cache(maxsize=_CACHE)
def _fold(word: str, lya: bool = False) -> str:
    text = latin_to_cyrillic(word)
    if lya:
        text = _LYA.sub(lambda m: _LYA_TO[m.group()], text)      # before the soft sign goes (Ильяс stays Илёс); not at the end of a word (Оля is not Алла)
    text = normalize_name(text).replace("дж", "ж").translate(_REMOVED_AFTER)
    for pattern, replacement in _FOLDS:
        text = pattern.sub(replacement, text)
    for old, new in _ROOTS:
        if text.startswith(old):
            text = new + text[len(old):]
    return _LLOH.sub("ла", text)


@lru_cache(maxsize=_CACHE)
def _read(word: str) -> Tuple[str, ...]:
    """The readings of ONE word, the one as written first: with and without a typed apostrophe (§4.9), and a Cyrillic «ля» / «лю» also as «ла» / «лу» (§4.4)."""
    bare = _BARE_O.sub(r"\1", word).replace("ў", "о").replace("Ў", "О")
    return tuple(dict.fromkeys(_fold(text, lya) for text in (word, bare) for lya in ((False, True) if _LYA.search(latin_to_cyrillic(text)) else (False,))))


def _spots_of(word: str) -> List[int]:
    """The places of the Latin «o» of a word that may be «ў»: every «o» but the one of the endings -ov / -ova / -ovna / -ovich."""
    ending = _NOT_O.search(word.lower())
    return [i for i, ch in enumerate(word) if ch in "oO" and not (ending and i == ending.start())]


def _marked(variant: Tuple[str, ...]) -> Set[str]:
    """Guess (а): the readings where a Latin «o» typed without an apostrophe is «ў»; at most three «o» in the WHOLE name, each of them a letter of its own (§4.9)."""
    spots = [(w, i) for w, word in enumerate(variant) if _LATIN.search(word.lower()) and not _ANY_APOSTROPHE.search(word) for i in _spots_of(word)][:3]
    out: Set[str] = set()
    for size in range(1, len(spots) + 1):
        for combo in itertools.combinations(spots, size):
            chars = [list(word) for word in variant]
            for w, i in combo:
                chars[w][i] += "'"
            out |= _combine([_read("".join(c)) for c in chars])
    return out


def _split_patronymic(words: List[str]) -> Tuple[List[str], Optional[FrozenSet[str]]]:
    """§4.10: the patronymic is not the first word of the cell «Имя»: a word on -ович / -евич / -овна / -евна, or the word before ўғли / қизи; the name is read without it."""
    for i in range(1, len(words)):
        folded = _fold(words[i])
        if i >= 2 and folded in _SON:
            return words[:i - 1] + words[i + 1:], frozenset(_read(words[i - 1])) | _marked((words[i - 1],))
        if _PATRONYMIC.search(folded):
            return words[:i] + words[i + 1:], frozenset(_PATRONYMIC.sub("", r) for r in (*_read(words[i]), *_marked((words[i],))))
    return words, None


def _without_ending(reading: str) -> Optional[str]:
    return next((reading[:-len(e)] for e in _ENDINGS if reading.endswith(e) and len(reading) >= len(e) + _MIN_STEM), None)


@lru_cache(maxsize=_CACHE)
def readings(last: Optional[str], first: Optional[str]) -> Readings:
    """The readings of a person's name (the surname and the first name, each as the cell holds it); the words of one cell written together or apart are one."""
    last_words = [w for w in _DELIMITERS.split(last or "") if w]
    name_words, patronymic = _split_patronymic([w for w in _DELIMITERS.split(first or "") if w])
    words = last_words + name_words
    if not words:
        return Readings(frozenset(), frozenset(), frozenset(), False, None, frozenset(), "", "")
    strict = name_key_strict(last, first)
    latin = any(_LATIN.search(w.lower()) for w in words)
    digest_of = lambda plain, guess: hashlib.sha1(json.dumps([sorted(plain), sorted(guess), sorted(patronymic or ())], ensure_ascii=False).encode("utf-8")).hexdigest()[:12]      # not the Latin «o» guesses: the same name in Latin and in Cyrillic is one person (62.2)
    if len(words) > _MAX_WORDS:      # a long cell is a note, not a name: ONE plain reading, no guesses
        plain = frozenset(_combine([_read(w)[:1] for w in words]))
        return Readings(plain, frozenset(), frozenset(), latin, patronymic, plain | {strict}, strict, digest_of(plain, ()))
    plain: Set[str] = set()
    marked: Set[str] = set()
    variants = {tuple(words), tuple(x for x in ("".join(last_words), "".join(name_words)) if x)}      # Абдул Азиз = Abdulaziz
    for variant in variants:
        plain |= _combine([_read(w) for w in variant])
        marked |= _marked(variant)
    own, at = [_read(w) for w in words], len(last_words)
    guess: Set[str] = set()
    if name_words:
        ends = tuple(s for s in map(_without_ending, own[at]) if s)      # guess (б): Азизжон — Азиз
        if ends:
            guess |= _combine(own[:at] + [ends] + own[at + 1:])
        later = range(at + 1, len(words))      # guess (в): the words after the name, at most two (Aziz Rustam — Азиз)
        for dropped in itertools.chain(itertools.combinations(later, 1), itertools.combinations(later, 2)):
            kept = [p for i, p in enumerate(own) if i not in dropped]
            if len(kept) >= 2:
                guess |= _combine(kept)
    guess -= plain
    guess_o = frozenset(marked - plain) if latin else frozenset()
    return Readings(frozenset(plain), frozenset(guess), guess_o, latin, patronymic, frozenset(plain | guess | guess_o | {strict}), strict, digest_of(plain, guess))


def _extra_words_only(a: Readings, b: Readings) -> bool:
    """20.8: some reading of one name holds the words of a reading of the other, at least two common words, and the rest are 1..``MAX_EXTRA_NAME_WORDS`` words (in any cell, at any place)."""
    for x in a.plain:
        for y in b.plain:
            small, big = sorted((set(x.split()), set(y.split())), key=len)
            if len(small) >= 2 and small < big and len(big - small) <= MAX_EXTRA_NAME_WORDS:
                return True
    return False


def similarity(a: Readings, b: Readings, same_phone: bool = False) -> Optional[str]:
    """THE rule of «written otherwise» (§3): ``SPELLING`` = one name written in another way (or a patronymic on one side only), ``GUESS`` = alike only by a guess, ``None`` = not alike.
    A guess is compared with the plain reading of the other side, never with another guess; «o» = «ў» only against a name written in Cyrillic.  Patronymics on both sides must meet.
    ``same_phone`` (the phones are equal and not empty): names that differ ONLY by extra words are a guess too (20.8: no pair that was a question before the rule stops being one).
    When several rules work at once (a patronymic on one side AND a guess in the name) the pair is as bad as its WORST rule: a spelling never makes a guess a spelling."""
    if not a.plain or not b.plain:
        return None
    if a.strict == b.strict:      # an EQUAL strict key is a spelling at least (§3) and is read FIRST, before the patronymics meet: the same words in another order are one name (Азиз Ахмад угли / Ахмад Азиз угли)
        return SPELLING
    if a.patronymic is not None and b.patronymic is not None and not a.patronymic & b.patronymic:
        return None
    if a.plain & b.plain:
        return SPELLING
    if (a.guess | (frozenset() if b.latin else a.guess_o)) & b.plain or (b.guess | (frozenset() if a.latin else b.guess_o)) & a.plain:
        return GUESS
    return GUESS if same_phone and _extra_words_only(a, b) else None
