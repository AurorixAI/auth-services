"""The keys and the readings of a name and the key of a phone (``src/auth/name_keys.py``; SPEC 16.1-16.2, 18, 20.7, 20.8, 20.12, 70.1; IMPORT_NAMES_THEORY): pure functions, no database.
The exam entry (``student_identity.normalize_name``) and the STRICT key are NOT changed by the rule of the written-otherwise: their tests stay as they were."""
import itertools
import re

import pytest

from src.auth import name_keys as nk
from src.auth.student_identity import normalize_name
from tests import name_pair_tables as tables
from tests.name_old_similar_table import OLD_SIMILAR


def key_strict_of(full_name):      # one string typed in one field
    return nk.name_key_strict(full_name, None)


def cells(full_name):
    """A name typed as one string, as the two cells of the file: the first word is the surname, the rest is the first name (a name of one word has no surname cell)."""
    head, _, rest = full_name.partition(" ")
    return (head, rest) if rest else ("", head)


def sim(a, b):
    """The degree of two names typed as ONE string each."""
    return nk.similarity(nk.readings(*cells(a)), nk.readings(*cells(b)))


def sim_one_cell(a, b):
    """The degree of two writings of ONE name (the tables): each is the content of one cell."""
    return nk.similarity(nk.readings("", a), nk.readings("", b))


def sim_cells(a, b):
    """The degree of two names given as ``(surname, first name)``."""
    return nk.similarity(nk.readings(*a), nk.readings(*b))

SAME = [
    ("Karimov Aziz", "Каримов Азиз"),
    ("Aziz Karimov", "Каримов Азиз"),                        # the order of the words does not matter
    ("Yo'ldosh Rahmonov", "Йўлдош Рахмонов"),
    ("O'g'iloy Karimova", "Ўғилой Каримова"),
    ("Ma'rufjon Alimov", "Маъруфжон Алимов"),
    ("Natalya Petrova", "Наталья Петрова"),
    ("Djamshid Sultonov", "Жамшид Султонов"),
    ("Oʻktam Yusupov", "Уктам Юсупов"),                      # the modifier letter ʻ
    ("O‘ktam Yusupov", "Уктам Юсупов"),                      # the quote ‘
    ("Sherzod Toshmatov", "Шерзод Тошматов"),
    ("Cholpon Ergasheva", "Чолпон Эргашева"),
    ("Yusuf Hamidov", "Юсуф Хамидов"),
    ("Yakub Qodirov", "Якуб Кодиров"),
    ("Tsoy Viktor", "Цой Виктор"),
    ("Xurshid Nazarov", "Хуршид Назаров"),
    ("Zhanna Ivanova", "Жанна Иванова"),
    ("Gʻayrat Ibragimov", "Ғайрат Ибрагимов"),
    ("Yevgeniy Petrov", "Евгений Петров"),
    ("Yodgor Karimov", "Ёдгор Каримов"),                     # ё = е
    ("Ёлкина Мария", "Елкина Мария"),
    ("Иванова-Петрова Анна", "Иванова Петрова Анна"),         # a dash is a space
    ("Alisher  Navoiy", "Алишер Навоий"),                    # a double space
    ("Dilshod Yo'ldoshev", "Дилшод Йўлдошев"),
    ("KARIMOV AZIZ", "karimov aziz"),
    ("Aliyev Ali", "Алиев Али"),                              # the surnames of the type -iyev (the miss of the first run): «iy» + «e» = «ие»
    ("Ali Aliyev", "Алиев Али"),
    ("Valiyev Jamshid", "Валиев Жамшид"),
    ("Gʻaniyev Sardor", "Ганиев Сардор"),
    ("G'aniyev Sardor", "Ғаниев Сардор"),
    ("Aliyeva Madina", "Алиева Мадина"),
    ("Valiyeva Dilnoza", "Валиева Дилноза"),
    ("Qodiriyev Bobur", "Кодириев Бобур"),
    ("Habiyev Aziz", "Хабиев Азиз"),
    ("Mariya Karimova", "Мария Каримова"),                   # what the fold must NOT break: «ия», «ий» at the end
    ("Aliya Karimova", "Алия Каримова"),
    ("Yevgeniy Aliyev", "Евгений Алиев"),
    ("Dmitriy Sidorov", "Дмитрий Сидоров"),
    ("Abdullayev Aziz", "Абдуллаев Азиз"),                   # 21.4: a vowel + «yev» (the surnames of the type -ayev / -oyev / -uyev / -eyev)
    ("Musayev Ali", "Мусаев Али"),
    ("Isayev Sardor", "Исаев Сардор"),
    ("Boboyev Jasur", "Бобоев Жасур"),
    ("Mirzayeva Dilnoza", "Мирзаева Дилноза"),
    ("Rajabboyev Aziz", "Раджаббоев Азиз"),
    ("Kamayev Timur", "Камаев Тимур"),
    ("Tuyev Bobur", "Туев Бобур"),
    ("Nazarayev Said", "Назараев Саид"),
    ("Abdullayeva Madina", "Абдуллаева Мадина"),
    ("Zaripoyev Anvar", "Зарипоев Анвар"),
    ("Soliyev Akbar", "Солиев Акбар"),
    ("Gʻulomboyev Sher", "Гуломбоев Шер"),
    ("Mayer Anna", "Майер Анна"),
]
DIFFERENT = [
    ("Karimov Aziz", "Karimov Azim"),
    ("Aziz Karimov", "Aziza Karimova"),
    ("Aliyev Ali", "Aliyev Vali"),
    ("Karimov Aziz", "Каримов"),                              # one word is not the name
    ("Aliyev Ali", "Алиева Али"),                             # the surname of a man is not the surname of a woman
    ("Aliyev Ali", "Алиев Алия"),
    ("Mariya Karimova", "Марий Каримова"),
    ("Musayev Ali", "Мусаева Али"),                           # 21.4 does not make the surnames of a man and of a woman one
]
# the pairs the OLD soft key told apart and the rule of the written-otherwise reads as ONE name in two writings (IMPORT_NAMES_THEORY §4): a question, never a merge
ALIKE_NOW = [
    ("O'ktam Yusupov", "Oktam Yusupov"),                      # §4.9: a missed apostrophe
    ("Boboyev Jasur", "Бобаев Жасур"),                        # §4.1: о = а (the twins of the surname: a question one by one, §7)
    ("Isayev Sardor", "Исаев Сардар"),
]


@pytest.mark.parametrize("a,b", SAME)
def test_k1_the_same_name_in_another_script_order_or_spelling_is_a_spelling(a, b):
    assert sim(a, b) == nk.SPELLING and key_strict_of(a) != "" != key_strict_of(b)


@pytest.mark.parametrize("a,b", DIFFERENT)
def test_k2_another_person_is_not_alike(a, b):
    assert sim(a, b) is None


@pytest.mark.parametrize("a,b", ALIKE_NOW)
def test_k2a_the_names_the_old_key_told_apart_are_a_spelling_now(a, b):
    assert sim(a, b) == nk.SPELLING


def test_k3_extra_words_are_a_guess_and_with_a_phone_the_strict_keys_say_so():
    """20.8: «Karimov Aziz o'g'li» is NOT the same STRICT key as «Каримов Азиз» (the default «this is he» needs an equal phone); as a guess of the written-otherwise it is a question."""
    long_, short = key_strict_of("Karimov Aziz o'g'li"), key_strict_of("Каримов Азиз")
    assert long_ != short and nk.extra_words_only(long_, short) and nk.extra_words_only(short, long_)
    assert nk.extra_words_only(key_strict_of("Каримов Азиз Рустамович угли"), short)           # two extra words: the limit of the exam entry
    assert not nk.extra_words_only(key_strict_of("Каримов Азиз а б в"), short)                  # three: no
    assert not nk.extra_words_only(short, short)
    assert not nk.extra_words_only(key_strict_of("Азиз"), key_strict_of("Азиз Каримов"))      # one word is not a name
    assert sim_cells(("Каримов", "Азиз а б"), ("Каримов", "Азиз")) == nk.GUESS and sim_cells(("Каримов", "Азиз а б в"), ("Каримов", "Азиз")) is None


def test_k4_the_strict_key_is_built_from_the_parts_of_a_card_and_from_one_string_alike():
    assert nk.name_key_strict("Karimov", "Aziz") == key_strict_of("Aziz Karimov") == nk.name_key_strict("Азиз", "Каримов")
    assert nk.name_key_strict(None, None) == "" == key_strict_of("")
    assert nk.readings(None, None).plain == frozenset() and nk.similarity(nk.readings(None, None), nk.readings("", "")) is None      # nobody is alike to nobody


def test_k5_the_exam_entry_is_not_changed_by_the_key():
    assert normalize_name("Oʻg'iloy") == "ogiloy" and normalize_name("Ўғилой") == "угилой"          # the old words of the exam entry, as they were


def test_k6_the_person_is_confirmed_by_the_name_and_a_phone_that_is_not_empty():
    a = key_strict_of("Karimov Aziz")
    assert nk.same_person(a, nk.phone_key("+998901234567"), key_strict_of("Азиз Каримов"), nk.phone_key("90 123 45 67"))
    assert not nk.same_person(a, None, a, None)                                                       # no phone on both sides: not confirmed
    assert not nk.same_person(a, nk.phone_key("+998901234567"), a, nk.phone_key("+998901234568"))
    assert not nk.same_person("", "1", "", "1")


@pytest.mark.parametrize("a,b", [("+998901234567", "998901234567"), ("+998901234567", "90 123 45 67"), ("+998901234567", "8 90 123 45 67"), ("+998901234567", "0 90 123 45 67"),
                                 ("+7 701 234 56 78", "8 701 234 56 78")])
def test_k7_one_phone_one_key(a, b):
    assert nk.phone_key(a) == nk.phone_key(b) is not None


@pytest.mark.parametrize("a,b", [("+7 990 123-45-67", "90 123 45 67"), ("901234568", "901234567"), ("8 371 234 56 78", "+998 71 234 56 78")])
def test_k8_another_phone_another_key(a, b):
    assert nk.phone_key(a) != nk.phone_key(b)


# 21.5: the SOFT key makes a CANDIDATE (ё = е, э = е); only the STRICT key with an equal phone CONFIRMS a person
STRICT_SAME = [("Karimov Aziz", "Каримов Азиз"), ("Yodgor Karimov", "Ёдгор Каримов"), ("Ёлкина Мария", "Ёлкина Мария"), ("Ali Aliyev", "Алиев Али"),
               ("Abdullayev Aziz", "Абдуллаев Азиз"), ("Эркин Каримов", "Каримов Эркин"), ("Yo'ldosh Rahmonov", "Йўлдош Рахмонов"),
               # 26.3: a Latin «e» at the start of a word is «э» in the strict key
               ("Erkin", "Эркин"), ("Elyor", "Элёр"), ("Eshmatov", "Эшматов"), ("Erkin Karimov", "Каримов Эркин"), ("Eshmatov Elyor", "Эшматов Элёр"), ("Ergash", "Эргаш"), ("Zebo", "Зебо"), ("Yevgeniy", "Евгений"),
               # accepted and written in the key: the strict key does not tell «й» before a vowel apart (21.4)
               ("Майер", "Маер")]
SOFT_ONLY = [("Ёрқин Каримов", "Эркин Каримов"), ("Ёлкина Мария", "Елкина Мария"), ("Ёркин Каримов", "Еркин Каримов"), ("Эркин Каримов", "Еркин Каримов"), ("Yodgor Karimov", "Едгор Каримов"),
             # 26.3: «Erkin» is «Эркин», not «Еркин» - a candidate with a question; «Elena» / «Елена» likewise (accepted)
             ("Erkin", "Еркин"), ("Erkin Karimov", "Еркин Каримов"), ("Elena", "Елена"),
             # 27.6: the same for «Evgeniy» / «Ekaterina» / «Egor» (a question, not a confirmation)
             ("Evgeniy", "Евгений"), ("Ekaterina", "Екатерина"), ("Egor", "Егор")]


@pytest.mark.parametrize("a,b", STRICT_SAME)
def test_k9_the_strict_key_is_equal_where_the_person_is_the_same(a, b):
    assert key_strict_of(a) == key_strict_of(b) != "" and sim(a, b) == nk.SPELLING      # an equal strict key is always a spelling (no pair is lost)


@pytest.mark.parametrize("a,b", SOFT_ONLY)
def test_k10_the_soft_key_is_equal_and_the_strict_key_differs_so_the_pair_is_a_question(a, b):
    assert sim(a, b) == nk.SPELLING and key_strict_of(a) != key_strict_of(b)
    phone = nk.phone_key("+998901234567")
    assert not nk.same_person(key_strict_of(a), phone, key_strict_of(b), phone)


def test_k11_the_parts_and_the_one_string_give_the_same_strict_key():
    assert nk.name_key_strict("Ёлкина", "Мария") == key_strict_of("Мария Ёлкина") != key_strict_of("Мария Елкина")


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# the READINGS and the ONE degree of likeness (IMPORT_NAMES_THEORY §2-§4): the tables of the lead and of Opus with the numbers pinned, the names that stay different, the guesses, the patronymic
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
def table_pairs(*texts):
    """Every pair of writings of ONE name of the tables: the Latin, the Latin without an apostrophe and each Russian one, each against each."""
    for text in texts:
        for item in text.split(";"):
            latin, russian = item.split("=")
            for a, b in itertools.combinations(dict.fromkeys([latin, latin.replace("'", "")] + russian.split(",")), 2):
                yield a, b


def test_n1_the_list_of_the_lead_431_pairs_are_all_one_name():
    pairs = list(table_pairs(tables.LEAD_FIRST, tables.LEAD_LAST))
    assert len(pairs) == 431 and [p for p in pairs if sim_one_cell(*p) is None] == []


def test_n2_the_list_of_opus_426_of_433_pairs_and_the_seven_misses_by_name():
    pairs = list(table_pairs(tables.OPUS_FIRST, tables.OPUS_LAST))
    missed = sorted(f"{a}/{b}" for a, b in pairs if sim_one_cell(a, b) is None)
    assert len(pairs) == 433 and len(pairs) - len(missed) == 426
    assert missed == sorted(["Eshonqulov/Ишанкулов", "Эшонкулов/Ишанкулов", "Husaynov/Гусейнов", "Хусайнов/Гусейнов", "Хусейнов/Гусейнов", "Temirov/Тимиров", "Темиров/Тимиров"])


def test_n3_the_near_pairs_49_become_alike_68_stay_different_by_name():
    alike = [tuple(p.split("|")) for p in tables.NEAR_ALIKE.split(";")]
    different = [tuple(p.split("|")) for p in tables.NEAR_STILL_DIFFERENT.split(";")]
    assert len(alike) == 49 and len(different) == 68 and len({*alike, *different}) == len(alike) + len(different) == len(tables.NEAR_DIFFERENT.split(";"))
    assert [p for p in alike if sim_one_cell(*p) is None] == [] and [p for p in different if sim_one_cell(*p) is not None] == []


@pytest.mark.parametrize("a,b", [
    (("Olimov", "Norbek"), ("Olimov", "Nurbek")), (("Norova", "Lola"), ("Nurova", "Lola")), (("Normatov", "Sardor"), ("Nurmatov", "Sardor")),      # the Latin «o» is a guess against Cyrillic ONLY
    (("Каримов", "Хасан"), ("Каримов", "Хусан")), (("Каримов", "Камол"), ("Каримов", "Комил")), (("Каримов", "Амир"), ("Каримов", "Умар")),      # the twins are named so
    (("Каримов", "Алина"), ("Каримов", "Алёна")), (("Каримов", "Нодир"), ("Каримов", "Нодира")), (("Каримов", "Азиз"), ("Каримова", "Азиз")), (("Нурова", "Лола"), ("Норова", "Лола")),
    (("Karimov", "Aziz Rustam o'g'li"), ("Каримов", "Рустам")),      # the father is not the son
    (("Karimov", "Aziz Rustam o'g'li"), ("Каримов", "Азиз Бахтиёрович")), (("Каримов", "Азиз Рустамович"), ("Каримов", "Азиз Бахтиёрович")),      # two patronymics must meet
    (("Karimov", "Otabek"), ("Karimov", "Otajon")), (("Karimov", "Aziz"), ("Karimov", "Abdulla")),
])
def test_n4_the_names_that_are_never_alike(a, b):
    assert sim_cells(a, b) is None and sim_cells(b, a) is None


@pytest.mark.parametrize("a,b", [
    (("Karimov", "Aziz Rustam o'g'li"), ("Каримов", "Азиз Рустамович")), (("Karimova", "Malika Rustam qizi"), ("Каримова", "Малика Рустамовна")),
    (("Karimov", "Muhammad Ali Rustam o'g'li"), ("Каримов", "Мухаммадали")), (("Karimov", "Aziz Abdulla o'g'li"), ("Каримов", "Азиз Абдуллаевич")),
    (("Karimov", "Aziz Rustam o'g'li"), ("Каримов", "Азиз")), (("Каримов", "Азиз Рустамович"), ("Каримов", "Азиз")),      # the patronymic of ONE side only
    (("Каримов", "Абдул-Азиз"), ("Karimov", "Abdulaziz")), (("Каримов", "Мухаммад Али"), ("Karimov", "Muhammadali")),
])
def test_n5_the_patronymic_is_taken_off_before_the_names_are_read(a, b):
    assert sim_cells(a, b) == nk.SPELLING and sim_cells(b, a) == nk.SPELLING


@pytest.mark.parametrize("a,b", [
    ((("Yo'ldoshev", "Otkir")), ("Юлдашев", "Уткир")),      # (а) a Latin «o» without an apostrophe may be «ў» - against Cyrillic
    (("Karimov", "Aziz"), ("Каримов", "Азизжон")), (("Karimov", "Azizbek"), ("Каримов", "Азиз")), (("Karimov", "Aziz"), ("Karimov", "Azizjon")),      # (б) the ending
    (("Karimov", "Aziz Rustam"), ("Каримов", "Азиз")), (("Karimov", "Muhammad Ali"), ("Каримов", "Мухаммад")),      # (в) other extra words, two at most
])
def test_n6_the_guesses_are_a_guess_not_a_spelling(a, b):
    assert sim_cells(a, b) == nk.GUESS and sim_cells(b, a) == nk.GUESS


def test_n7_a_guess_is_never_compared_with_a_guess():
    assert sim_cells(("Karimov", "Azizjon"), ("Karimov", "Aziz Rustam")) is None      # the ending against the extra words: both are guesses
    assert sim_cells(("Karimov", "Azizbek"), ("Karimov", "Azizjon")) is None
    assert sim_cells(("Karimov", "Otkir"), ("Karimov", "Utkir")) is None      # «o» = «ў» only against a name written in Cyrillic (the Latin «u» is no Cyrillic)
    assert sim_cells(("Karimov", "Otkir"), ("Каримов", "Уткир")) == nk.GUESS and sim_cells(("Karimov", "Utkir"), ("Каримов", "Уткир")) == nk.SPELLING
    assert sim_cells(("Karimov", "Aziz Rustam Karim Ali"), ("Karimov", "Aziz")) is None      # three extra words are no guess


def test_n8_several_rules_at_work_the_worse_degree_stands():
    """The patronymic of one side is a spelling and the ending is a guess: the pair is a GUESS, not a spelling (§3)."""
    assert sim_cells(("Karimov", "Azizjon Rustam o'g'li"), ("Каримов", "Азиз")) == nk.GUESS
    assert sim_cells(("Karimov", "Azizjon"), ("Каримов", "Азиз")) == nk.GUESS


def test_n9_the_stem_of_a_short_name_is_not_a_name_and_a_quiet_apostrophe_is_a_reading():
    assert sim_cells(("Karimov", "Bek"), ("Karimov", "")) is None      # the stem is shorter than three letters
    assert sim_cells(("Каримов", "Ўктам"), ("Karimov", "Oktam")) == nk.SPELLING and sim_cells(("Каримов", "Ўктам"), ("Каримов", "Уктам")) == nk.SPELLING


def test_n10_the_readings_are_a_value_of_the_name_alone_a_second_ask_is_the_same_object_and_the_mark_moves_with_the_spelling():
    assert nk.readings("Karimov", "Aziz") is nk.readings("Karimov", "Aziz")
    assert nk.readings("Каримов", "Уктам").digest != nk.readings("Каримов", "Ўктам").digest      # the strict key is equal, the readings are not: the token must move
    assert nk.readings("Karimov", "Aziz").buckets >= nk.readings("Karimov", "Aziz").plain


def test_n11_no_pair_that_was_alike_before_the_rule_stops_being_alike():
    """20.8 / theory §4 (в): the table of the OLD rule (c82f1f3: the soft key equal, or extra words with an equal phone) - every pair of it is alike now, with the phone it needed."""
    assert len(OLD_SIMILAR) > 300 and any(phone for *_, phone in OLD_SIMILAR) and not all(phone for *_, phone in OLD_SIMILAR)
    lost = [(a, b, phone) for a, b, phone in OLD_SIMILAR if nk.similarity(nk.readings(*a), nk.readings(*b), phone) is None]
    assert lost == []


def test_n12_extra_words_with_an_equal_phone_are_a_guess_and_without_a_phone_only_in_the_first_name():
    a, b = ("Каримов", "Азиз"), ("Мирзо Каримов", "Азиз")      # an extra word in the SURNAME cell
    assert nk.similarity(nk.readings(*a), nk.readings(*b)) is None and nk.similarity(nk.readings(*a), nk.readings(*b), True) == nk.GUESS


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# S-V6 73.1: an EQUAL strict key is never «not alike» (theory §3): the property over every word of the tables, written in the Uzbek and in the Russian Latin
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
_UZ_LATIN = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s",
             "т": "t", "у": "u", "ф": "f", "х": "x", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "'", "ы": "i", "э": "e", "ю": "yu", "я": "ya", "ў": "o'", "ғ": "g'", "қ": "q", "ҳ": "h", "ь": ""}
_RU_LATIN = {**_UZ_LATIN, "ж": "zh", "х": "kh", "й": "y", "щ": "shch", "ы": "y", "ъ": "", "ў": "u", "ғ": "g", "қ": "k", "ҳ": "kh", "ь": ""}
EXTRA_WORDS = ("Поляков", "Гулямов", "Нилюфар", "Любимов", "Ильяс", "Лютфуллаев", "Люция", "Юлия", "Аляутдинов", "Зулейха", "Гюзель", "Ляззат", "Мелюзов", "Ляйсан", "Оля")


def _latin(word, alphabet):
    return "".join(alphabet.get(ch, ch) for ch in word.lower()).capitalize()


def _table_words():
    words = set(EXTRA_WORDS)
    for text in (tables.LEAD_FIRST, tables.LEAD_LAST, tables.OPUS_FIRST, tables.OPUS_LAST):
        for item in text.split(";"):
            latin, russian = item.split("=")
            words.update(w for w in russian.split(",") if " " not in w)
    return sorted(words)


def test_n13_an_equal_strict_key_is_never_not_alike_for_every_word_of_the_tables_in_both_latin_scripts():
    """«Polyakov» / «Поляков», «Gulyamov» / «Гулямов», «Nilyufar» / «Нилюфар», «Lyubimov» / «Любимов»: the strict key is equal, so the pair is at least a spelling (else a silent double without a phone)."""
    words = _table_words()
    assert len(words) > 300
    checked, lost = 0, []
    for word in words:
        for alphabet in (_UZ_LATIN, _RU_LATIN):
            latin = _latin(word, alphabet)
            if nk.name_key_strict("", latin) != nk.name_key_strict("", word):
                continue
            checked += 1
            for one, other in (((latin,), (word,)), ((word,), (latin,))):
                if sim_cells(("", one[0]), ("", other[0])) is None or sim_cells(("Karimov", one[0]), ("Каримов", other[0])) is None:
                    lost.append(f"{one[0]}/{other[0]}")
    assert checked > 500 and lost == []


@pytest.mark.parametrize("latin,russian", [("Polyakov Ivan", "Поляков Иван"), ("Gulyamov Aziz", "Гулямов Азиз"), ("Karimov Nilyufar", "Каримов Нилюфар"), ("Lyubimov Anvar", "Любимов Анвар")])
def test_n14_the_four_found_by_opus_are_a_spelling_in_both_directions(latin, russian):
    assert nk.name_key_strict(*cells(latin)) == nk.name_key_strict(*cells(russian)) and sim(latin, russian) == nk.SPELLING == sim(russian, latin)


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# S-V6 73.3: the limit of the variants lives in ONE place (theory §8); 73.1: «ля» / «лю» is an ADDITIONAL reading
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
def test_n15_lya_and_lyu_are_an_additional_reading_not_at_the_end_of_a_word():
    assert sim("Гулямов Азиз", "Гуломов Азиз") == nk.SPELLING and sim("Gulyamov Aziz", "Гулямов Азиз") == nk.SPELLING
    assert sim("Нилюфар", "Нилуфар") == nk.SPELLING == sim("Nilyufar", "Нилюфар")
    assert sim("Karimova Оля", "Karimova Алла") is None and sim("Каримова Оля", "Каримова Алла") is None and sim("Каримов Ильяс", "Karimov Ilyos") == nk.SPELLING


@pytest.mark.time_limit(60)
def test_n16_the_limit_of_the_variants_a_long_cell_is_one_plain_reading_and_no_name_has_over_64_readings():
    cell = "Muhammad Abdulla Rustam Karim Ali Valiyev Sobir Olimjon"      # eight words
    long_name = nk.readings("Karimov", cell)
    assert len(long_name.plain) == 1 and not long_name.guess and not long_name.guess_o and long_name.strict in long_name.buckets
    five = nk.readings("Olimov Odilov Otabekov", "Oybek Orif")      # five words, six «o» without an apostrophe: three at most, ``guess_o`` stays small
    assert len(five.plain) <= 64 and len(five.guess_o) <= 7 * 64
    worst = "Gulyamov Lyubimov Olyaoloyaolya Oloyoolyaolya Loyolyaoloyaoloyao"      # FIVE words (the most that are read), ``ля`` / ``лю`` and «o» in every one of them: the worst case of the readings
    assert len(worst.split()) == 5 and len(worst) > 60
    from_cells = nk.readings("Gulyamov Lyubimov", "Olyaoloyaolya Oloyoolyaolya Loyolyaoloyaoloyao")
    assert from_cells.plain and len(from_cells.plain) <= 64 and len(from_cells.guess_o) <= 7 * 64
    best = min(_timed(lambda i=i: nk.readings(f"Gulyamov{i} Lyubimov", "Olyaoloyaolya Oloyoolyaolya Loyolyaoloyaoloyao")) for i in range(5))      # a fresh cell each time: not the remembered one
    assert best < 0.05


def _timed(call):
    import time
    start = time.perf_counter()
    call()
    return time.perf_counter() - start


def test_n17_three_o_at_most_in_the_whole_name_not_three_in_every_word():
    latin = ("Yoldoshev", "Otkir Olim")      # four «o» without an apostrophe in three words
    assert sim_cells(latin, ("Юлдушев", "Уткир Олим")) == nk.GUESS      # the first three are «ў»
    assert sim_cells(latin, ("Юлдушев", "Уткир Улим")) is None      # the fourth is not guessed


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# S-V7 76.3: the property «alike by EVERY word => alike as a whole» over the product of the surnames x the first names of ALL the tables
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
def _is_latin(text):
    return bool(re.search('[a-z]', text.lower()))


@pytest.mark.time_limit(300)
def test_n18_alike_by_every_word_is_alike_as_a_whole_for_every_surname_by_every_first_name_of_the_tables():
    """A surname written two ways that is alike (the table pairs, ``sim_one_cell``) and a first name written two ways that is alike: the whole name is alike, in the degree of the worse of the two (never ``None``, never better)."""
    last_pairs = [p for p in table_pairs(tables.LEAD_LAST, tables.OPUS_LAST) if sim_one_cell(*p)]
    first_pairs = [p for p in table_pairs(tables.LEAD_FIRST, tables.OPUS_FIRST) if sim_one_cell(*p)]
    assert len(last_pairs) > 280 and len(first_pairs) > 200
    lost, count = [], 0
    for (la, lb), (fa, fb) in itertools.product(last_pairs, first_pairs):
        if _is_latin(la) != _is_latin(fa) or _is_latin(lb) != _is_latin(fb):      # a name is written in ONE script (a Latin surname with a Cyrillic first name is not a name anyone types)
            continue
        count += 1
        whole = sim_cells((la, fa), (lb, fb))
        if whole is None or (nk.GUESS in (sim_one_cell(la, lb), sim_one_cell(fa, fb)) and whole != nk.GUESS):
            lost.append(f"{la} {fa} / {lb} {fb}")
    assert count > 60_000 and lost == [], (len(lost), lost[:8])


def test_n19_the_strict_key_is_first_two_names_with_the_patronymic_in_another_place_are_a_spelling():
    """76.3: an equal strict key is a spelling BEFORE the patronymics are compared (they may stand in another place: «Азиз Ахмад угли» / «Ахмад Азиз угли» - the words of the key are the same)."""
    assert sim_cells(("Каримов", "Азиз Ахмад угли"), ("Каримов", "Ахмад Азиз угли")) == nk.SPELLING
    assert nk.similarity(nk.readings("Каримов", "Азиз Ахмад угли"), nk.readings("Каримов", "Ахмад Азиз угли"), True) == nk.SPELLING


def test_n20_the_four_of_the_lead_run_on_32a5f2c_are_alike_now():
    """76.1 / 76.2: «o» of -ov is not counted in the three of guess (а); «ля» / «лю» is a reading of a Latin word too."""
    assert sim_cells(("Toshpolatov", "Oktam"), ("Ташпулатов", "Уктам")) == nk.GUESS
    assert sim_cells(("Qochqorov", "Olmas"), ("Кучкаров", "Улмас")) == nk.GUESS
    assert sim_cells(("Gulyamov", "Aziz"), ("Gulomov", "Aziz")) == nk.SPELLING == sim_cells(("Gulyamov", "Aziz"), ("G'ulomov", "Aziz"))
    assert sim_cells(("Karimov", "Nilyufar"), ("Karimov", "Nilufar")) == nk.SPELLING
    assert sim_cells(("Karimova", "Olya"), ("Karimova", "Alla")) is None      # «ля» at the end of a word is not read
    assert sim_cells(("Sodiqova", "Oysha"), ("Содикова", "Уйша")) == nk.GUESS      # the ending -ova is not a place of «ў»
