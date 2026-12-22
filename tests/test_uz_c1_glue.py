"""UZ-С1 step 2: the glue (``+``, ``+=``, ``join``, an f-string without words of its own), the methods of a string, ``cap_first``, and the Russian outcomes of test 4."""
import ast
import pathlib

import pytest

from src.core.uz import registry, rewrite, runtime
from tests.test_uz_c1_core import entry, uz  # noqa: F401  (fixture)

pytestmark = pytest.mark.time_limit(240)
SRC = pathlib.Path(__file__).resolve().parent.parent / "src"


def real(uz, rel, entries=()):
    return uz.load(rel, (SRC / rel).read_text(encoding="utf-8"), entries, package="src.auth")


# ------------------------------------------------------------------------------------------------------------------------------ the joints


@pytest.mark.parametrize("a, mid, b, safe", [
    ("Погасит долг 100 000 сум", "", " · к оплате 500 000 сум", True),
    ("Долг", "; ", "срок", True), ("Долг", ", ", "срок", True), ("Долг", ": ", "срок", True), ("Долг", " — ", "срок", True), ("Строка", "\n", "Строка", True),
    ("Всё оплачено.", " ", "Станут", True), ("Это всё!", "", " Дальше", True), ("Фраза", "", ". Станут долгом", True),
    ("Оплачено до", " ", "14.11", False), ("5", " ", "дней", False), ("Перевод 02.12 в «Лицей-А»", "", " больше, чем положено", False),
    ("на 30 % меньше", "", ", чем за 18 ноября", False), ("на 30 % меньше", ", ", "чем за 18 ноября", False), ("Сумма", ", ", "сколько было", False), ("Сумма", "", ", сколько было", False),
    ("Всё оплачено. ", "", "Станут", True), ("Всё оплачено.", "", " Станут", True), ("Всё оплачено", ". ", "Станут", True),
    ("Долг", " ", "(из них 5)", True), ("слово", "", "слово", False),
])
def test_a_joint_is_safe_only_where_the_order_of_whole_parts_is_kept(a, mid, b, safe):
    assert runtime.joint_is_safe((a, b), ("", mid, ""), 1) is safe


def test_an_empty_part_does_not_hide_a_bad_joint():
    for parts, seps in ((("5", "", "дней"), ("", " ", "", "")), (("Оплачено до", "", "14.11"), ("", " ", "", ""))):
        ps, ss = runtime.compact(parts, seps)
        assert ps == [parts[0], parts[2]] and ss == ["", " ", ""]
        assert runtime.joint_is_safe(ps, ss, 1) is False
    ps, ss = runtime.compact(("Долг", "", "срок"), ("", "; ", "", ""))
    assert runtime.joint_is_safe(ps, ss, 1) is True
    assert runtime.compact(("", "a", ""), ("<", "", "", ">")) == (["a"], ["<", ">"])


def test_glue_of_an_empty_middle_is_russian_and_a_sentence_border_in_the_first_part_is_kept(uz):
    m = uz.load("auth/x.py", 'def g(a, b, c):\n    return f"{a} {b}{c}"\ndef h(a, b):\n    return a + b\n')
    with uz.request() as reg:
        reg["5"], reg["дней"] = "5", "kun"
        assert m.g("Долг 5", "", "дней") == "Долг 5 дней"
        assert reg["Долг 5 дней"] is None
        reg["Всё оплачено. "], reg["Станут долгом"] = "Hammasi toʻlangan. ", "Qarz boʻladi"
        assert m.h("Всё оплачено. ", "Станут долгом") == "Всё оплачено. Станут долгом"
        assert reg["Всё оплачено. Станут долгом"] == "Hammasi toʻlangan. Qarz boʻladi"


def test_a_part_with_Cyrillic_nobody_recorded_leaves_the_place_in_the_list_of_data(uz):
    m = uz.load("auth/x.py", 'def g(a, b):\n    return f"{a}: {b}"\n')
    runtime.DATA_PLACES.clear()
    with uz.request() as reg:
        reg["Долг"] = "Qarz"
        m.g("Долг", "Иван Петров")
    assert [(k[0], k[2]) for k in runtime.DATA_PLACES] == [("auth/x.py:g", "glue-fstring")]


def test_a_part_between_two_brackets_written_next_to_it_is_enclosed():
    assert runtime.joint_is_safe(("Группа «", "Алгебра", "» закрыта"), ("", "", "", ""), 1) is True
    assert runtime.joint_is_safe(("Группа «", "Алгебра", "» закрыта"), ("", "", "", ""), 2) is True
    assert runtime.joint_is_safe(("Группа ", "Алгебра", " закрыта"), ("", "", "", ""), 1) is False


# ------------------------------------------------------------------------------------------------------------------------------ the operators

SRC_OPS = '''
def add(a, b):
    return a + b
def iadd(a, b):
    a += b
    return a
def number(a):
    a += 1
    return a + 1
def lists(a):
    a += [1]
    return a + [2]
def join(parts):
    return "; ".join(parts)
def word_join(parts):
    return " и ".join(parts)
def fg(a, b):
    return f"{a} · {b}"
def attr(o, b):
    o.text += b
    return o.text
'''
WORDS = [entry("Долг", "Qarz", ["auth/x.py:<module>"])]


def test_a_plus_between_parts_with_a_safe_separator_gives_a_pair_and_an_unsafe_one_does_not(uz):
    m = uz.load("auth/x.py", SRC_OPS)
    with uz.request() as reg:
        reg["Долг 5"], reg["срок 7"] = "Qarz 5", "muddat 7"
        assert m.fg("Долг 5", "срок 7") == "Долг 5 · срок 7"
        assert reg["Долг 5 · срок 7"] == "Qarz 5 · muddat 7"
        assert m.add("Долг 5", " · срок 7") == "Долг 5 · срок 7" and m.add("Долг 5", "срок 7") == "Долг 5срок 7"
        assert reg["Долг 5срок 7"] is None                            # no separator at the joint: Russian, and marked so
        assert m.iadd("Долг 5", "; срок 7") == "Долг 5; срок 7" and reg["Долг 5; срок 7"] == "Qarz 5; срок 7"      # «; срок 7» was recorded by nobody: a person's text, as it is
        assert m.join(["Долг 5", "срок 7"]) == "Долг 5; срок 7"
    assert runtime.COUNTS["glue"] >= 1


def test_a_glue_of_a_persons_texts_writes_nothing_and_a_part_without_a_translation_makes_the_whole_russian(uz):
    m = uz.load("auth/x.py", SRC_OPS)
    with uz.request() as reg:
        m.fg("Иван Петров", "Группа Б")
        assert reg == {}                                                # all of it is data
        reg["Долг 5"] = None
        m.fg("Долг 5", "Иван")
        assert reg["Долг 5 · Иван"] is None and runtime.COUNTS["infected"] == 1


def test_the_Russian_result_of_every_operator_is_the_one_of_the_source_and_numbers_and_lists_are_left_alone(uz):
    before = len(registry.SITES)
    m = uz.load("auth/x.py", SRC_OPS)
    new = [s for s in registry.SITES[before:]]
    plain = {}
    exec(compile(SRC_OPS, "x", "exec"), plain)
    for name, args in (("add", ("Из", "ъ")), ("add", (1, 2)), ("iadd", ("а", "б")), ("number", (3,)), ("join", (["а", "б"],)), ("word_join", (["а", "б"],)), ("fg", ("а", "б"))):
        with uz.request():
            assert getattr(m, name)(*args) == plain[name](*args), name
    for name in ("lists",):
        a, b = [1], [1]
        assert getattr(m, name)(a) == plain[name](b) and a == b == [1, 1]          # ``+=`` keeps the sense for a list
    class Box:
        text = "а"
    assert m.attr(Box(), "б") == "аб"
    assert {(s.place, s.kind) for s in new if s.place in ("auth/x.py:number", "auth/x.py:lists")} == set()      # a number, a list: no call
    assert ("auth/x.py:attr", "iadd") not in {(s.place, s.kind) for s in new}                                      # an attribute as the target: not touched


def test_join_takes_an_iterator_once_and_a_word_between_the_parts_is_russian(uz):
    m = uz.load("auth/x.py", SRC_OPS)
    taken = []
    def gen():
        for p in ("Долг 1", "срок 2"):
            taken.append(p)
            yield p
    with uz.request() as reg:
        reg["Долг 1"], reg["срок 2"] = "Qarz 1", "muddat 2"
        assert m.join(gen()) == "Долг 1; срок 2" and taken == ["Долг 1", "срок 2"]
        assert reg["Долг 1; срок 2"] == "Qarz 1; muddat 2"
        assert m.word_join(["Долг 1", "срок 2"]) == "Долг 1 и срок 2" and reg["Долг 1 и срок 2"] is None
    with pytest.raises(TypeError):
        m.join(5)


def test_the_methods_of_a_string_do_the_same_to_the_uzbek_text(uz):
    src = ('def up(t):\n    return t.upper()\ndef strip(t):\n    return t.strip(" .")\ndef rep(t):\n    return t.replace("5", "7")\ndef repc(t):\n    return t.replace("Долг", "Остаток")\n'
           'def cap(t):\n    return t.capitalize()\n')
    m = uz.load("auth/x.py", src)
    with uz.request() as reg:
        reg["долг 5 ."] = "qarz 5 ."
        assert m.strip("долг 5 .") == "долг 5" and reg["долг 5"] == "qarz 5"
        assert m.rep("долг 5") == "долг 7" and reg["долг 7"] == "qarz 7"
        assert m.up("долг 7") == "ДОЛГ 7" and reg["ДОЛГ 7"] == "QARZ 7"
        reg["Долг 5"] = "Qarz 5"
        assert m.repc("Долг 5") == "Остаток 5" and reg["Остаток 5"] is None                   # a Russian argument: no Uzbek of it
        assert m.cap("человек") == "Человек" and "Человек" not in reg                          # a person's text: stays a person's text
    with uz.request() as reg:
        reg["ДОЛГ"] = None
        assert m.up("ДОЛГ") == "ДОЛГ" and reg == {"ДОЛГ": None}


def test_methods_of_things_that_are_not_text_work_as_before(uz):
    import datetime

    src = 'def f(d):\n    return d.replace(day=1)\ndef g(t):\n    return t.strip()\n'
    m = uz.load("auth/x.py", src)
    with uz.request():
        assert m.f(datetime.date(2026, 5, 9)) == datetime.date(2026, 5, 1) and m.g(b" a ") == b"a"


# ------------------------------------------------------------------------------------------------------------------------------ cap_first


def test_the_first_letter_helper_is_in_every_place_that_changed_it_by_hand():
    """No ``x[0].upper()`` / ``x[:1].lower()`` is left in the sources (in a sum of strings OR in an f-string): the processing knows ``cap_first`` / ``low_first``, not the hand-made cut."""
    left = []
    for path in sorted(SRC.rglob("*.py")):
        if path.name in ("text.py", "student_id_service.py"):          # the helper itself; a transliteration of ONE letter (no phrase)
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("upper", "lower") and not n.args and isinstance(n.func.value, ast.Subscript):
                sl = n.func.value.slice
                if isinstance(n.func.value.value, ast.Call) and isinstance(sl, ast.Constant):
                    continue                                              # ``x.split(":")[0].lower()``: a piece of a list, not the first letter of a phrase
                if (isinstance(sl, ast.Constant) and sl.value == 0) or (isinstance(sl, ast.Slice) and sl.lower is None and isinstance(sl.upper, ast.Constant) and sl.upper.value == 1):
                    left.append(f"{path.name}:{n.lineno}")
    assert left == [], "use cap_first / low_first of src/core/text.py: " + ", ".join(left)


def test_cap_first_is_the_old_expression_and_does_not_fail_on_an_empty_text():
    from src.core.text import cap_first, low_first

    for t in ("человек", "Человек", "123", " а", "ёж", "x"):
        assert cap_first(t) == t[0].upper() + t[1:] and low_first(t) == t[0].lower() + t[1:]
    assert cap_first("") == "" and low_first("") == ""


def test_the_first_letter_changes_in_the_uzbek_text_too(uz):
    m = uz.load("auth/x.py", 'from src.core.text import cap_first, low_first\ndef up(t):\n    return cap_first(t)\ndef down(t):\n    return low_first(t)\n')
    with uz.request() as reg:
        reg["долг 5"] = "qarz 5"
        reg["Расчёт закрыт"] = "Hisob yopildi"
        assert m.up("долг 5") == "Долг 5" and reg["Долг 5"] == "Qarz 5"
        assert m.down("Расчёт закрыт") == "расчёт закрыт" and reg["расчёт закрыт"] == "hisob yopildi"
        assert m.up("") == ""


# ------------------------------------------------------------------------------------------------------------------------------ test 4: the Russian outcomes of the real code


def test_4_a_state_with_a_coverage_phrase_that_has_no_twin_is_Russian_whole(uz, monkeypatch):
    from src.core.uz.registry import TWINS

    monkeypatch.delitem(TWINS, "payments_texts.cover_text", raising=False)       # the coverage has no twin (as before the twins existed; without the variable the list may be empty)
    m = real(uz, "auth/payments_texts.py", [entry("не оплачено {0}", "{0} toʻlanmagan", ["auth/payments_texts.py:receipt_state_text"])])
    with uz.request() as reg:
        money = m.money(100000)
        cover = m.cover_text(None, __import__("datetime").date(2026, 11, 14))
        reg[money] = "100\u00a0000\u00a0soʻm"                            # what a twin of money writes
        text = m.receipt_state_text(100000, 0, cover=cover)
        assert text == f"не оплачено {money}, Оплачено до 14.11"
        assert reg[cover] is None                                          # «Оплачено до» + a date: a glue without a safe joint
        assert reg[text] is None                                           # never «100 000 soʻm toʻlanmagan, Оплачено до 14.11»


def test_4_a_comparison_whose_second_half_starts_with_chem_is_Russian_even_when_its_pieces_are_known(uz):
    m = real(uz, "auth/payments_texts.py")
    with uz.request() as reg:
        for ru in ("на 30% меньше",):
            reg[ru] = "30% kam"
        reg["за 18 ноября"] = "18-noyabr uchun"
        out = m.income_summary_text(lead="За октябрь", received=700000, previous_received=1000000, previous_ref="за 18 ноября")
        assert out is not None and "30% меньше, чем за 18 ноября" in out
        assert reg[out] is None and not any(v and "kam" in v and "uchun" in v and "30%" in v for v in reg.values() if v)


def test_4_a_transfer_in_a_named_group_is_Russian_whole_without_a_twin_and_Uzbek_with_it(uz, monkeypatch):
    """UZ-С2 gave ``reason_text`` a twin (twins_s1b row 199): the glue ``…» + « больше, чем…»`` itself is still unsafe, so WITHOUT the twin the phrase stays Russian whole (the C1 proof), WITH it - Uzbek."""
    import datetime

    from src.core.uz import phrases_money  # noqa: F401  (the twins register themselves)
    from src.core.uz.registry import TWINS
    with monkeypatch.context() as mp:
        mp.delitem(TWINS, "recalc_issued.reason_text")
        m = real(uz, "auth/recalc_issued.py")
        with uz.request() as reg:
            text = m.reason_text("transfer", datetime.date(2026, 12, 2), "Лицей-А")
            assert text == "Перевод 02.12 в «Лицей-А» больше, чем положено после изменения"
            assert reg.get(text) is None and text in reg
    m = real(uz, "auth/recalc_issued.py")
    with uz.request() as reg:
        text = m.reason_text("transfer", datetime.date(2026, 12, 2), "Лицей-А")
        assert reg[text] == "02.12 kuni «Лицей-А» guruhiga oʻtgan pul oʻzgarishdan keyin oʻtishi mumkin boʻlgan summadan koʻp"
