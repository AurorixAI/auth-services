"""UZ-С2 part B: the twins of the payroll, the lessons, the openings and the import.  Every expected Uzbek text is written by hand from ``artifacts/uz-translate/server/edit/twins_s2.md`` /
``twins_s3.md`` (the rows are named; a text the tables do not have is marked «own»); the Russian text is what the function returned in 924ada8c (the OLD builders are copied here verbatim
as the reference of «the old build = the new build» on every branch).  The Russian functions are processed here as copies (no hook, no database): the file runs in both suites."""
import datetime as dt
import pathlib

import pytest

from src.auth import payments_texts as tx
from src.core.uz import phrases_work  # noqa: F401  (the twins register themselves)
from src.core.uz.registry import TWINS
from tests.test_uz_c1_core import entry, uz  # noqa: F401  (fixture)

pytestmark = pytest.mark.time_limit(240)
NB = "\u00a0"
SRC = pathlib.Path(__file__).resolve().parent.parent / "src"
D = dt.date


def load(uz, rel, entries=(), package="src.auth"):
    return uz.load(rel, (SRC / rel).read_text(encoding="utf-8"), list(entries), package=package)


def both(uz, fn, *a, **k):
    """``(Russian, Uzbek)`` of a call inside an Uzbek request."""
    with uz.request() as reg:
        ru = fn(*a, **k)
        return ru, reg.get(ru, "NO PAIR")


def plain(uz, fn, *a, **k):
    """The Russian text of a call in a Russian request (no list at all): what the user of the Russian screen gets."""
    return fn(*a, **k)


# ------------------------------------------------------------------------------------------------------------------------------ my_payroll, my_payroll_profile

STATE_ENTRIES = [entry("Зарплата за месяц ещё не сохранена", "Bu oy uchun oylik hali saqlanmagan", ["auth/my_payroll.py:<module>"])]


def old_unit_hint(template, sizes, package, groupmixed="число уроков в периоде оплаты", packmixed="число уроков в пакете"):
    if len(sizes) == 1:
        n = next(iter(sizes))
        return template.format(divisor=f"{n}{tx.NBSP}{tx.plural(n, 'урок', 'урока', 'уроков')}")
    return template.format(divisor=packmixed if package else groupmixed)


def test_rows_1_3_the_balance_of_my_payroll(uz):
    mp = load(uz, "auth/my_payroll.py")
    assert both(uz, mp._balance_text, 500000) == (f"К выплате 500{NB}000{NB}сум", f"Toʻlanadigan summa: 500{NB}000{NB}soʻm")            # row 1
    assert both(uz, mp._balance_text, -200000) == (f"Выплачено вперёд 200{NB}000{NB}сум", f"Oldindan toʻlab berilgan: 200{NB}000{NB}soʻm")   # row 2
    assert both(uz, mp._balance_text, 0) == ("Выплачено полностью", "Toʻliq toʻlab berildi")                                          # row 3
    assert both(uz, mp._balance_text, 1)[1] == f"Toʻlanadigan summa: 1{NB}soʻm"


@pytest.mark.parametrize("price_base,package,sizes,ru,uzt", [
    ("group", False, [12], "Цена группы за месяц ÷ 12 уроков × ваш процент", "Guruhning bir oylik narxi ÷ 12 ta dars × sizning foizingiz"),           # row 6
    ("group", False, [8, 12], "Цена группы за месяц ÷ число уроков в периоде оплаты × ваш процент", "Guruhning bir oylik narxi ÷ toʻlov davridagi darslar soni × sizning foizingiz"),   # row 7
    ("student", False, [8], "Цена ученика за месяц ÷ 8 уроков × ваш процент", "Oʻquvchining bir oylik narxi ÷ 8 ta dars × sizning foizingiz"),         # row 8
    ("student", False, [8, 9], "Цена ученика за месяц ÷ число уроков в периоде оплаты × ваш процент", "Oʻquvchining bir oylik narxi ÷ toʻlov davridagi darslar soni × sizning foizingiz"),  # row 9
    ("group", True, [8], "Цена пакета ÷ 8 уроков × ваш процент", "Paket narxi ÷ 8 ta dars × sizning foizingiz"),                                   # row 10
    ("group", True, [8, 12], "Цена пакета ÷ число уроков в пакете × ваш процент", "Paket narxi ÷ paketdagi darslar soni × sizning foizingiz"),        # row 11
    ("student", True, [1], "Цена пакета ученика ÷ 1 урок × ваш процент", "Oʻquvchi paketining narxi ÷ 1 ta dars × sizning foizingiz"),                # row 12
    ("student", True, [4, 8], "Цена пакета ученика ÷ число уроков в пакете × ваш процент", "Oʻquvchi paketining narxi ÷ paketdagi darslar soni × sizning foizingiz"),   # row 13
    ("student", False, [2, 3, 22], "Цена ученика за месяц ÷ число уроков в периоде оплаты × ваш процент", None),
])
def test_rows_6_13_the_hint_of_the_unit(uz, price_base, package, sizes, ru, uzt):
    mpp = load(uz, "auth/my_payroll_profile.py")
    got_ru, got_uz = both(uz, mpp.unit_hint_text, price_base, package, sizes)
    assert got_ru.replace(NB, " ") == ru
    assert got_ru == old_unit_hint((mpp.UNIT_HINTS_PACKAGE if package else mpp.UNIT_HINTS)[price_base], set(sizes), package)          # the old build = the new build
    if uzt:
        assert got_uz.replace(NB, " ") == uzt
    else:
        assert "toʻlov davridagi darslar soni" in got_uz
    assert mpp.unit_hint_text("nobody", False, [1]) is None


def test_the_unit_hint_of_the_old_method_is_the_new_function_on_every_branch(uz):
    mpp = load(uz, "auth/my_payroll_profile.py")
    eng = mpp.engine
    lines = [{"marks": [{"state": eng.COUNTED, "divisor": 12}, {"state": eng.COUNTED}, {"state": "other", "divisor": 5}]}]
    assert mpp.MyPayrollProfile._unit_hint(lines, 12, "group") == old_unit_hint(mpp.UNIT_HINTS["group"], {12}, False)
    lines = [{"marks": [{"state": eng.COUNTED, "divisor": 8}, {"state": eng.EXCUSED_PENDING, "divisor": 12}]}]
    assert mpp.MyPayrollProfile._unit_hint(lines, 12, "student", True) == old_unit_hint(mpp.UNIT_HINTS_PACKAGE["student"], {8, 12}, True)
    assert mpp.MyPayrollProfile._unit_hint([], 12, "student") == old_unit_hint(mpp.UNIT_HINTS["student"], set(), False)          # no mark: the sizes are empty, «the number of lessons in the period»
    assert mpp.MyPayrollProfile._unit_hint(lines, 12, "unknown") is None


def test_rows_14_16_who_waits_for_the_owner(uz):
    mpp = load(uz, "auth/my_payroll_profile.py")
    assert both(uz, mpp.waiting_head_text, 1) == ("Ждут решения владельца · 1", "Markaz egasi qarorini kutmoqda · 1")                  # row 14
    assert both(uz, mpp.waiting_head_text, 12)[1] == "Markaz egasi qarorini kutmoqda · 12"
    assert both(uz, mpp.waiting_item_text, D(2026, 11, 18), "5А", 1) == (f"ср 18.11 · 5А · 1{NB}ученик", f"cho 18.11 · 5А · 1{NB}ta oʻquvchi")    # row 15
    assert both(uz, mpp.waiting_item_text, D(2026, 11, 18), "5А", 2) == (f"ср 18.11 · 5А · 2{NB}ученика", f"cho 18.11 · 5А · 2{NB}ta oʻquvchi")   # row 16
    assert both(uz, mpp.waiting_item_text, D(2026, 11, 22), "", 11)[0] == f"вс 22.11 ·  · 11{NB}учеников"
    # the old build, verbatim
    for day, name, n in ((D(2026, 11, 18), "5А", 1), (D(2026, 11, 22), "", 5), (D(2026, 11, 16), "Математика", 21)):
        old = f"{tx.WEEKDAYS[day.weekday()]} {tx.ddmm(day)} · {name} · {n}{tx.NBSP}{tx.plural(n, 'ученик', 'ученика', 'учеников')}"
        assert mpp.waiting_item_text(day, name, n) == old


def test_rows_28_34_the_cancelled_lesson(uz):
    mpp = load(uz, "auth/my_payroll_profile.py")
    assert both(uz, mpp.moved_text, D(2026, 11, 25)) == ("Перенесён на 25.11", "Koʻchirilgan: 25.11")                                    # row 28
    assert both(uz, mpp.day_off_text) == ("Урок отменён выходным днём центра", "Dars markazning dam olish kuni sababli bekor qilingan")   # row 29
    assert both(uz, mpp.cancel_pending_text, "заболел") == ("Отменён: заболел", "Bekor qilingan: заболел")                                # row 30: the reason is the teacher's own text, as it is
    assert both(uz, mpp.cancel_pending_text, "") == ("Отменён", "Bekor qilingan")                                                       # rows 31, 34 (the words «ждёт подтверждения центра» are the next_text field)
    assert both(uz, mpp.cancel_kind_text, "holiday") == ("Отменён: праздник", "Bekor qilingan: bayram")                                  # row 32
    assert both(uz, mpp.cancel_kind_text, "centre") == ("Отменён: по вине центра", "Bekor qilingan: markaz aybi bilan")                  # row 33
    for kind in ("holiday", "centre"):                                                                                                  # the old build
        assert mpp.cancel_kind_text(kind) == f"{mpp.TEXT_CANCELLED}: {mpp.KIND_WORDS[kind]}"
    assert mpp.moved_text(D(2026, 11, 5)) == f"Перенесён на {D(2026, 11, 5).strftime('%d.%m')}"
    assert mpp.day_off_text() == mpp.CANCELLED_BY_DAY_OFF_TEXT.split(":")[0]
    assert mpp.cancel_pending_text("") == mpp.TEXT_CANCELLED and mpp.cancel_pending_text("х") == f"{mpp.TEXT_CANCELLED}: х"


def old_note(unmarked, open_, cancels, excuses, undecided, unpaid, paid, state_text):
    """The OLD ``_note`` of 924ada8c, verbatim (``paid`` = ``basis == BASIS_PAID``, ``state_text`` = ``ms.text`` of an unsaved finished month)."""
    parts = []
    if unmarked:
        parts.append(f"{unmarked} {tx.plural(unmarked, 'урок', 'урока', 'уроков')} без отметки")
    if open_:
        parts.append(f"{open_} {tx.plural(open_, 'урок не закрыт', 'урока не закрыты', 'уроков не закрыты')}")
    if cancels:
        parts.append(f"{cancels} {tx.plural(cancels, 'отменённый урок ждёт', 'отменённых урока ждут', 'отменённых уроков ждут')} подтверждения центра")
    if excuses:
        parts.append(f"{excuses} {tx.plural(excuses, 'пропуск ждёт', 'пропуска ждут', 'пропусков ждут')} решения")
    if undecided:
        parts.append(f"{undecided} {tx.plural(undecided, 'урок ждёт', 'урока ждут', 'уроков ждут')} решения об оплате")
    if unpaid:
        parts.append(f"{unpaid} {tx.plural(unpaid, 'урок ждёт', 'урока ждут', 'уроков ждут')} оплаты учеников")
    if paid and not unpaid:
        parts.append("зависит от оплат учеников")
    if not parts:
        return None
    return (f"{state_text}. " if state_text else "") + "Сумма может измениться: " + ", ".join(parts) + "."


NOTE_ROWS = [
    ((1, 0, 0, 0, 0, 0, False), "1 урок без отметки", "1 ta darsda davomat belgilanmagan"),                                    # row 35
    ((2, 0, 0, 0, 0, 0, False), "2 урока без отметки", "2 ta darsda davomat belgilanmagan"),                                    # row 36
    ((0, 1, 0, 0, 0, 0, False), "1 урок не закрыт", "1 ta dars yopilmagan"),                                                    # row 37
    ((0, 3, 0, 0, 0, 0, False), "3 урока не закрыты", "3 ta dars yopilmagan"),                                                  # row 38
    ((0, 0, 1, 0, 0, 0, False), "1 отменённый урок ждёт подтверждения центра", "1 ta bekor qilingan dars markaz tasdigʻini kutmoqda"),        # row 39
    ((0, 0, 2, 0, 0, 0, False), "2 отменённых урока ждут подтверждения центра", "2 ta bekor qilingan dars markaz tasdigʻini kutmoqda"),      # row 40
    ((0, 0, 0, 1, 0, 0, False), "1 пропуск ждёт решения", "1 ta qoldirilgan dars qaror kutmoqda"),                              # row 41
    ((0, 0, 0, 5, 0, 0, False), "5 пропусков ждут решения", "5 ta qoldirilgan dars qaror kutmoqda"),                            # row 42
    ((0, 0, 0, 0, 1, 0, False), "1 урок ждёт решения об оплате", "1 ta dars oylikka qoʻshilishi haqida qaror kutmoqda"),        # row 43
    ((0, 0, 0, 0, 2, 0, False), "2 урока ждут решения об оплате", "2 ta dars oylikka qoʻshilishi haqida qaror kutmoqda"),       # row 44
    ((0, 0, 0, 0, 0, 1, False), "1 урок ждёт оплаты учеников", "1 ta dars oʻquvchilar toʻlovini kutmoqda"),                     # row 45
    ((0, 0, 0, 0, 0, 4, False), "4 урока ждут оплаты учеников", "4 ta dars oʻquvchilar toʻlovini kutmoqda"),                    # row 46
]


@pytest.mark.parametrize("args,ru_part,uz_part", NOTE_ROWS)
def test_rows_35_46_the_parts_of_the_note(uz, args, ru_part, uz_part):
    mpp = load(uz, "auth/my_payroll_profile.py", STATE_ENTRIES)
    ru, uzt = both(uz, mpp.note_text, None, *args)
    assert ru == f"Сумма может измениться: {ru_part}." and uzt == f"Summa oʻzgarishi mumkin: {uz_part}."
    assert ru == old_note(*args, None)


def test_rows_47_50_the_whole_note(uz):
    mp = load(uz, "auth/my_payroll.py", STATE_ENTRIES)                                                # the words of the state are a constant of my_payroll (known by the object)
    mpp = load(uz, "auth/my_payroll_profile.py", STATE_ENTRIES)
    assert both(uz, mpp.note_text, None, 0, 0, 0, 0, 0, 0, True) == ("Сумма может измениться: зависит от оплат учеников.", "Summa oʻzgarishi mumkin: oʻquvchilar toʻlovlariga bogʻliq.")   # row 47
    assert both(uz, mpp.note_text, None, 2, 1, 0, 0, 0, 0, True) == (
        "Сумма может измениться: 2 урока без отметки, 1 урок не закрыт, зависит от оплат учеников.",
        "Summa oʻzgarishi mumkin: 2 ta darsda davomat belgilanmagan, 1 ta dars yopilmagan, oʻquvchilar toʻlovlariga bogʻliq.")                                   # row 48
    assert both(uz, mpp.note_text, mp.NOT_SAVED_TEXT, 1, 0, 0, 0, 0, 0, False) == (
        "Зарплата за месяц ещё не сохранена. Сумма может измениться: 1 урок без отметки.",
        "Bu oy uchun oylik hali saqlanmagan. Summa oʻzgarishi mumkin: 1 ta darsda davomat belgilanmagan.")                                                 # row 49
    assert both(uz, mpp.note_text, None, 0, 0, 0, 0, 0, 0, False) == (None, "NO PAIR")                                                 # nothing waits: no sentence
    assert both(uz, mpp.note_text, None, 0, 0, 0, 0, 0, 3, True)[0] == "Сумма может измениться: 3 урока ждут оплаты учеников."          # with «ждут оплаты» the tail is not repeated
    for args in ((0, 0, 0, 0, 0, 0, True), (1, 1, 1, 1, 1, 1, True), (21, 22, 25, 11, 12, 0, True), (0, 0, 0, 0, 0, 0, False)):
        for st in (None, "Зарплата за месяц ещё не сохранена"):
            assert mpp.note_text(st, *args) == old_note(*args, st)


def test_the_state_text_of_a_note_without_its_own_pair_makes_the_whole_note_russian(uz):
    mpp = load(uz, "auth/my_payroll_profile.py")                                                    # no entry for the words of the state
    ru, uzt = both(uz, mpp.note_text, "Что-то своё", 1, 0, 0, 0, 0, 0, False)
    assert ru == "Что-то своё. Сумма может измениться: 1 урок без отметки." and uzt is None          # the twin refused: the answer stays Russian


def test_row_5_the_rule_of_the_paid_basis_is_one_sentence_equal_to_the_old_cut(uz):
    mpp = load(uz, "auth/my_payroll_profile.py")
    assert mpp.RULE_TEXT_PAID == mpp.RULE_TEXT[:-1] + ", и кроме уроков, которые ученик ещё не оплатил."          # the old build = the literal


def fixture_entries(*prefixes):
    import json
    raw = json.loads((SRC.parent / "tests/fixtures/uz_c2_work_entries.json").read_text(encoding="utf-8"))
    return [e for e in raw if any(p in pl for e in [e] for pl in e["places"] for p in prefixes)]


def test_row_5_the_rule_text_of_the_paid_basis_is_translated_as_a_whole(uz):
    from src.core.uz import registry
    mpp = load(uz, "auth/my_payroll_profile.py", fixture_entries("my_payroll_profile.py:<module>"))
    assert registry.text_uz(mpp.RULE_TEXT_PAID) == ("Hisobga dars kuni guruh roʻyxatida boʻlgan barcha oʻquvchilar kiradi. Markaz tasdiqlagan uzrli sabab bilan qoldirilgan darslar kirmaydi, "
                                                    "oʻquvchi hali toʻlamagan darslar ham kirmaydi.", "")
