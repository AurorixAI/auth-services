"""The key of a name and of a phone (``src/auth/name_keys.py``; SPEC 16.1-16.2, 18, 20.7, 20.8, 20.12): pure functions, no database.
The exam entry (``student_identity.normalize_name``) is NOT changed by this module: its own tests stay as they were."""
import pytest

from src.auth import name_keys as nk
from src.auth.student_identity import normalize_name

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
]
DIFFERENT = [
    ("Karimov Aziz", "Karimov Azim"),
    ("Aziz Karimov", "Aziza Karimova"),
    ("Aliyev Ali", "Aliyev Vali"),
    ("O'ktam Yusupov", "Oktam Yusupov"),                      # ў is not о
    ("Karimov Aziz", "Каримов"),                              # one word is not the name
    ("Aliyev Ali", "Алиева Али"),                             # the surname of a man is not the surname of a woman
    ("Aliyev Ali", "Алиев Алия"),
    ("Mariya Karimova", "Марий Каримова"),
]


@pytest.mark.parametrize("a,b", SAME)
def test_k1_the_same_name_in_another_script_order_or_spelling_has_one_key(a, b):
    first, second = nk.name_key_of(a), nk.name_key_of(b)
    assert first == second != "", (first, second)


@pytest.mark.parametrize("a,b", DIFFERENT)
def test_k2_another_person_is_another_key(a, b):
    assert nk.name_key_of(a) != nk.name_key_of(b)


def test_k3_a_patronymic_is_an_extra_word_never_the_same_key_but_a_pair_with_a_question():
    """20.8: «Karimov Aziz o'g'li» is NOT a candidate by the name alone; with the phone equal it is a candidate WITH a question."""
    long_, short = nk.name_key_of("Karimov Aziz o'g'li"), nk.name_key_of("Каримов Азиз")
    assert long_ != short and nk.extra_words_only(long_, short) and nk.extra_words_only(short, long_)
    assert nk.extra_words_only(nk.name_key_of("Каримов Азиз Рустамович угли"), short)           # two extra words: the limit of the exam entry
    assert not nk.extra_words_only(nk.name_key_of("Каримов Азиз а б в"), short)                  # three: no
    assert not nk.extra_words_only(short, short)
    assert not nk.extra_words_only(nk.name_key_of("Азиз"), nk.name_key_of("Азиз Каримов"))      # one word is not a name


def test_k4_the_key_is_built_from_the_parts_of_a_card_and_from_one_string_alike():
    assert nk.name_key("Karimov", "Aziz") == nk.name_key_of("Aziz Karimov") == nk.name_key("Азиз", "Каримов")
    assert nk.name_key(None, None) == "" == nk.name_key_of("")


def test_k5_the_exam_entry_is_not_changed_by_the_key():
    assert normalize_name("Oʻg'iloy") == "ogiloy" and normalize_name("Ўғилой") == "угилой"          # the old words of the exam entry, as they were


def test_k6_the_person_is_confirmed_by_the_name_and_a_phone_that_is_not_empty():
    a = nk.name_key_of("Karimov Aziz")
    assert nk.same_person(a, nk.phone_key("+998901234567"), nk.name_key_of("Азиз Каримов"), nk.phone_key("90 123 45 67"))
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
