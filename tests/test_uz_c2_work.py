"""UZ-С2 part B: the twins of the payroll, the lessons, the openings and the import.  Every expected Uzbek text is written by hand from ``artifacts/uz-translate/server/edit/twins_s2.md`` /
``twins_s3.md`` (the rows are named; a text the tables do not have is marked «own»); the Russian text is what the function returned in 924ada8c (the OLD builders are copied here verbatim
as the reference of «the old build = the new build» on every branch).  The Russian functions are processed here as copies (no hook, no database): the file runs in both suites."""
import datetime as dt
import pathlib

import pytest

from src.auth import payments_texts as tx
from src.core.uz import phrases_work, runtime  # noqa: F401  (the twins register themselves)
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


def both_with(uz, pairs, fn, *a, **k):
    """``(Russian, Uzbek)`` of a call in an Uzbek request whose list already holds ``pairs`` (the pairs of the phrases that were built before: a head, a date line)."""
    with uz.request() as reg:
        reg.update(pairs)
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


# ------------------------------------------------------------------------------------------------------------------------------ days_off (twins_s3 row 6: no text of the table, the sentences are the executor's, «own»)

from types import SimpleNamespace as NS  # noqa: E402


def old_plan_head(tx_, one, cancellable, convertible=(), remaining=(), waiting_converted=0):
    """The OLD ``plan_head`` of 924ada8c, verbatim."""
    if not cancellable:
        if waiting_converted:
            n = waiting_converted
            what = f"{n} {tx_.plural(n, 'ждущая отмена', 'ждущие отмены', 'ждущих отмен')} {'станет' if one(n) else 'станут'} праздником"
            return f"Новых отмен не будет: {what}"
        return "Новых отмен не будет" if (convertible or remaining) else "Уроков для отмены нет"
    names = list(dict.fromkeys(l.groupName for l in cancellable))
    n, m = len(cancellable), len(names)
    verb = "Будет отменён" if one(n) else "Будут отменены"
    return f"{verb} {n} {tx_.lessons_word(n)} в {m} {tx_.plural(m, 'группе', 'группах', 'группах')}"


def test_days_off_the_head_of_the_plan_is_the_old_build_on_every_branch_and_has_its_uzbek(uz):
    do = load(uz, "auth/days_off.py")
    lessons = lambda *groups: [NS(groupName=g) for g in groups]          # noqa: E731
    cases = [((), (), (), 0), ((), (), (), 1), ((), (), (), 2), ((), (), (), 5), ((), (1,), (), 0), ((), (), (1,), 0), ((), (1,), (), 3),
             (lessons("A"), (), (), 0), (lessons("A", "A"), (), (), 0), (lessons("A", "B", "C", "D", "E"), (), (), 0), (lessons(*"ABCDEFGHIJKLMNOPQRSTU"), (), (), 7)]
    for cancellable, convertible, remaining, waiting in cases:
        assert do.plan_head(list(cancellable), convertible, remaining, waiting) == old_plan_head(do.tx, do._one, list(cancellable), convertible, remaining, waiting)
    assert both(uz, do.plan_head, lessons("A"), (), (), 0) == ("Будет отменён 1 урок в 1 группе", "1 ta guruhda 1 ta dars bekor qilinadi")
    assert both(uz, do.plan_head, lessons("A", "B", "B", "A", "C"), (), (), 0) == ("Будут отменены 5 уроков в 3 группах", "3 ta guruhda 5 ta dars bekor qilinadi")
    assert both(uz, do.plan_head, [], (), (), 2) == ("Новых отмен не будет: 2 ждущие отмены станут праздником", "Yangi dars bekor qilinmaydi: qaror kutayotgan 2 ta bekor qilish bayramga oʻtkaziladi")
    assert both(uz, do.plan_head, [], (1,), (), 0) == ("Новых отмен не будет", "Yangi dars bekor qilinmaydi")
    assert both(uz, do.plan_head, [], (), (), 0) == ("Уроков для отмены нет", "Bekor qilinadigan dars yoʻq")


def test_days_off_money_void_and_applied_sentences(uz):
    do = load(uz, "auth/days_off.py")
    assert both(uz, do.money_text, False) == ("Деньги учеников не изменятся: за выходной перерасчёта нет.", "Oʻquvchilarning pullari oʻzgarmaydi: dam olish kuni uchun qayta hisob-kitob yoʻq.")
    assert both(uz, do.money_text, True)[1].endswith("allaqachon hisoblangan qayta hisob-kitob saqlanadi.") and both(uz, do.money_text, True)[0].endswith("сохраняется.")
    assert both(uz, do.void_summary, 1, 2, 1, dry_run=False) == ("Выходной отменён. В расписание вернулось: 1 урок; снова ждут решения: 2 урока; остались отменёнными: 1 урок.",
                                                                 "Dam olish kuni bekor qilindi. Jadvalga qaytdi: 1 ta dars; yana qaror kutmoqda: 2 ta dars; bekor qilingan boʻlib qoldi: 1 ta dars.")
    assert both(uz, do.void_summary, 0, 2, 0, dry_run=False) == ("Выходной отменён. Снова ждут решения: 2 урока.", "Dam olish kuni bekor qilindi. Yana qaror kutmoqda: 2 ta dars.")      # the first part opens the sentence
    assert both(uz, do.void_summary, 0, 0, 0, dry_run=False) == ("Выходной отменён.", "Dam olish kuni bekor qilindi.")
    assert both(uz, do.void_summary, 3, 0, 1, dry_run=True) == ("Вернём в расписание: 3 урока; останутся отменёнными: 1 урок", "Jadvalga qaytaramiz: 3 ta dars; bekor qilingan boʻlib qoladi: 1 ta dars")
    assert both(uz, do.void_summary, 0, 0, 0, dry_run=True) == ("В расписание не вернётся ни один урок", "Jadvalga birorta dars qaytmaydi")
    assert both(uz, do.applied_summary, 3, 1, 2) == ("Выходной назначен: отменено уроков 3, отмена переведена в праздник: 1, не отменены 2.",
                                                     "Dam olish kuni belgilandi: bekor qilingan darslar 3, bekor qilish bayramga oʻtkazildi: 1, bekor qilinmagan darslar: 2.")
    assert both(uz, do.applied_summary, 4, 0, 0) == ("Выходной назначен: отменено уроков 4.", "Dam olish kuni belgilandi: bekor qilingan darslar 4.")


# ------------------------------------------------------------------------------------------------------------------------------ lesson_substitutions: the line «Вид отмены изменён» (twins_s3 row 7; the sentences are «own»)


def old_kind_changed(group, day, start, end, kinds, trigger, named, reason, who_name, who_role, kind_words, role_words, void_kind="day_off_void"):
    """The OLD ``_kind_change_phrase`` and ``_kind_changed_text`` of 924ada8c, verbatim (the objects of the database replaced by plain values)."""
    from src.core.text import cap_first
    phrase = None if not kinds.get("from") or not kinds.get("to") else f"{kind_words.get(kinds.get('from'), kinds.get('from'))} → {kind_words.get(kinds.get('to'), kinds.get('to'))}"
    label = f"выходной день «{named}» {day}" if named else f"выходной день {day}"
    why = (label if trigger == "day_off" else f"{label} отменён" if trigger == void_kind else reason)
    who = who_name or role_words.get(who_role or "")
    parts = [f"Вид отмены изменён: {group + ', ' if group is not None else ''}{day} {start}–{end}" + (f": {phrase}" if phrase else "")]
    if why:
        parts.append(f"причина: {why}")
    if who:
        parts.append(f"изменил: {who}")
    return " ".join(p if p.endswith(".") else p + "." for p in (cap_first(q) if i else q for i, q in enumerate(parts)))


def test_the_history_line_of_a_changed_kind_is_the_old_build_and_has_its_uzbek(uz):
    ls = load(uz, "auth/lesson_substitutions.py")
    from src.auth.cancellation_kind import KIND_WORDS, ROLE_WORDS
    cases = [("Математика", "23.11", "15:00", "16:00", {"from": "centre", "to": "holiday"}, "day_off", "Хайит", None, None, "owner"),
             ("5А", "28.10", "09:00", "10:00", {"from": "unconfirmed", "to": "centre"}, "day_off_void", None, None, "Валиев Р.", None),
             (None, "01.12", "09:00", "10:00", {}, None, None, "ошибся.", None, "admin"),
             ("", "01.12", "09:00", "10:00", {"from": "holiday", "to": "centre"}, "other", None, "по просьбе", None, None)]
    for group, day, start, end, kinds, trigger, named, reason, who_name, who_role in cases:
        phrase = ls.kind_change_text(kinds["from"], kinds["to"]) if kinds.get("from") and kinds.get("to") else None
        why = (ls.day_off_why_text(named, day, False) if trigger == "day_off" else ls.day_off_why_text(named, day, True) if trigger == "day_off_void" else reason)
        who = who_name or ROLE_WORDS.get(who_role or "")
        assert ls.kind_changed_text(group, day, start, end, phrase, why, who) == old_kind_changed(group, day, start, end, kinds, trigger, named, reason, who_name, who_role, KIND_WORDS, ROLE_WORDS)
    assert both(uz, ls.kind_change_text, "centre", "holiday") == ("по вине центра → праздник", "markaz aybi bilan → bayram")
    assert both(uz, ls.day_off_why_text, "Хайит", "28.10", False) == ("выходной день «Хайит» 28.10", "dam olish kuni «Хайит» 28.10")
    assert both(uz, ls.day_off_why_text, None, "28.10", True) == ("выходной день 28.10 отменён", "dam olish kuni 28.10 bekor qilingan")
    with uz.request() as reg:
        phrase = ls.kind_change_text("centre", "holiday")
        why = ls.day_off_why_text("Хайит", "23.11", False)
        ru = ls.kind_changed_text("Математика", "23.11", "15:00", "16:00", phrase, why, "Валиев Р.")
        assert ru == "Вид отмены изменён: Математика, 23.11 15:00–16:00: по вине центра → праздник. Причина: выходной день «Хайит» 23.11. Изменил: Валиев Р."
        assert reg[ru] == "Bekor qilish turi oʻzgartirildi: Математика, 23.11 15:00–16:00: markaz aybi bilan → bayram. Sabab: dam olish kuni «Хайит» 23.11. Oʻzgartirdi: Валиев Р."
        assert reg[ls.kind_changed_text("Математика", "01.12", "9:00", "10:00", None, None, None)] == "Bekor qilish turi oʻzgartirildi: Математика, 01.12 9:00–10:00."
    with uz.request() as reg:                                                                                                  # an unknown kind: the whole line stays Russian
        phrase = ls.kind_change_text("odd", "holiday")
        ru = ls.kind_changed_text("Группа", "01.12", "9:00", "10:00", phrase, None, None)
        assert reg.get(ru) is None


# ------------------------------------------------------------------------------------------------------------------------------ one-off lessons and the series of new lessons (no text in the tables: «own»)


def test_the_day_of_a_one_off_lesson_and_the_words_of_a_series(uz):
    oo = load(uz, "auth/one_off_purpose.py")
    assert both(uz, oo.day_label, "2026-11-02") == ("пн 02.11", "du 02.11")
    assert both(uz, oo.day_label, "2026-11-08") == ("вс 08.11", "ya 08.11")
    assert both(uz, oo.candidate_label, "2026-12-28", "23:00", "23:45") == ("пн 28.12, 23:00–23:45", "du 28.12, 23:00–23:45")
    sd = load(uz, "auth/series_decisions.py", [entry("Если платно", "Agar pullik boʻlsa", ["auth/x.py:<module>"]), entry("Начислено", "Hisoblangan", ["auth/x.py:<module>"])])
    assert both(uz, sd.students_word, 1) == (f"1{NB}ученик", f"1{NB}ta oʻquvchi")
    assert both(uz, sd.students_word, 2)[0] == f"2{NB}ученика" and both(uz, sd.students_word, 11)[0] == f"11{NB}учеников"
    assert both(uz, sd.students_dative, 21) == (f"21{NB}ученику", f"21{NB}ta oʻquvchiga")
    assert both(uz, sd.students_dative, 6) == (f"6{NB}ученикам", f"6{NB}ta oʻquvchiga")
    days = [D(2026, 11, 18), D(2026, 11, 25)]
    assert both(uz, sd.day_line, days, 6, True) == (f"ср 18.11, ср 25.11{NB}— 6{NB}учеников", f"cho 18.11, cho 25.11{NB}— 6{NB}ta oʻquvchi")
    assert both(uz, sd.day_line, days, 1, False) == (f"1{NB}ученик{NB}— даты у них разные", f"1{NB}ta oʻquvchi{NB}— sanalari ularda har xil")
    assert both(uz, sd.paid_label, None) == ("Платно", "Pullik")
    assert both(uz, sd.paid_label, 100000) == (f"Платно{NB}— 100{NB}000{NB}за{NB}урок", f"Pullik{NB}— bir dars uchun 100{NB}000")


def test_the_calculation_line_of_a_series_has_both_shapes_and_the_past_tail(uz):
    sd = load(uz, "auth/series_decisions.py")
    heads = {"Если платно": "Pullik boʻlsa", "Начислено": "Hisoblangan"}
    two = [D(2026, 11, 18), D(2026, 11, 25)]
    same = [(two, [(100000, 100000), (100000, 100000)])]
    assert both_with(uz, heads, sd.calc_text, same, "Если платно") == (f"Если платно: 2{NB}урока × 100{NB}000 = 200{NB}000{NB}сум с ученика",
                                                                      f"Pullik boʻlsa: 2 ta dars × 100{NB}000 = 200{NB}000{NB}soʻm har bir oʻquvchidan")
    diff = [(two, [(100000, 200000)]), (two[:1], [(150000, 150000)])]
    assert both_with(uz, heads, sd.calc_text, diff, "Начислено") == (f"Начислено: всего 350{NB}000{NB}сум у 2{NB}учеников", f"Hisoblangan: jami 350{NB}000{NB}soʻm, 2{NB}ta oʻquvchidan")
    ru, uzt = both_with(uz, heads, sd.calc_text, same, None, True)
    assert ru == f"2{NB}урока × 100{NB}000 = 200{NB}000{NB}сум с ученика. Прошедшие уроки бесплатны." and uzt.endswith("har bir oʻquvchidan. Oʻtib ketgan darslar bepul.")
    assert both_with(uz, heads, sd.calc_text, diff, "Что-то своё")[1] is None                       # a head nobody translated: the whole line stays Russian


# ------------------------------------------------------------------------------------------------------------------------------ cancellation_kind (twins_s3 row 1; «own» sentences)


def old_already_decided(kind, role, name, time_text, role_words, kind_words):
    """The OLD branches of ``already_decided`` of 924ada8c, verbatim."""
    who = {"decided_by_name": name, "decided_by_role": role, "decided_at_text": time_text}
    if kind is None:
        by_teacher = who["decided_by_role"] == "teacher"
        head = "Преподаватель отозвал отмену" if by_teacher else "Урок уже вернули на отметку"
        return f"{head}" + (f": {who['decided_by_name']}" if who["decided_by_name"] and not by_teacher else "") + (f" в {who['decided_at_text']}" if who["decided_at_text"] else "") + "."
    who_text = f"{who['decided_by_name']} ({role_words.get(who['decided_by_role'], 'сотрудник')})" if who["decided_by_name"] else "другой сотрудник"
    return f"Отмену подтвердил {who_text}" + (f" в {who['decided_at_text']}" if who["decided_at_text"] else "") + f": {kind_words.get(kind, kind)}."


def old_held(leader, teacher_can_mark, window):
    marks = f"урок отметит {leader}" if leader else "преподаватель отметит посещаемость"
    return (f"Отмена снимается, {marks}{'' if marks.endswith('.') else '.'} Деньги считаются как за обычный урок." if teacher_can_mark
            else f"Отмена снимается. Урок старше {window} дн.: отметит администратор или владелец.")


def test_already_decided_text_is_the_old_build_on_every_branch_and_has_its_uzbek(uz):
    ck = load(uz, "auth/cancellation_kind.py")
    names, times, roles = (None, "Валиев Р."), (None, "15:30"), ("teacher", "admin", "owner", "other", None)
    for kind in (None, "centre", "holiday", "unconfirmed"):
        for role in roles:
            for name in names:
                for t in times:
                    assert ck.already_decided_text(kind, role, name, t) == old_already_decided(kind, role, name, t, ck.ROLE_WORDS, ck.KIND_WORDS)
    assert both(uz, ck.already_decided_text, None, "teacher", "Валиев Р.", "15:30") == ("Преподаватель отозвал отмену в 15:30.", "Oʻqituvchi bekor qilishni qaytarib oldi, soat 15:30.")
    assert both(uz, ck.already_decided_text, None, "admin", "Валиев Р.", None)[0] == "Урок уже вернули на отметку: Валиев Р.."          # the Russian code puts its stop always
    assert both(uz, ck.already_decided_text, None, "admin", "Валиев Р.", None)[1] == "Dars allaqachon belgilash uchun qaytarilgan: Валиев Р."
    assert both(uz, ck.already_decided_text, "centre", "owner", "Али К.", "09:05") == ("Отмену подтвердил Али К. (владелец) в 09:05: по вине центра.",
                                                                                      "Bekor qilishni Али К. (markaz egasi) tasdiqladi, soat 09:05: markaz aybi bilan.")      # the full stop after a name that ends with one
    assert both(uz, ck.already_decided_text, "holiday", "admin", None, None) == ("Отмену подтвердил другой сотрудник: праздник.", "Bekor qilishni boshqa xodim tasdiqladi: bayram.")
    assert both(uz, ck.already_decided_text, "odd", "admin", None, None)[1] is None                                         # an unknown kind: Russian


def test_the_held_text_of_the_outcome_is_the_old_build_and_has_its_uzbek(uz):
    ck = load(uz, "auth/cancellation_kind.py")
    for leader in (None, "Валиев Р.", "Али К"):
        for can in (True, False):
            for window in (1, 3, 21):
                assert ck.held_text(leader, can, window) == old_held(leader, can, window)
    assert both(uz, ck.held_text, None, True, 3) == ("Отмена снимается, преподаватель отметит посещаемость. Деньги считаются как за обычный урок.",
                                                     "Bekor qilish olib tashlanadi, oʻqituvchi davomatni belgilaydi. Pul oddiy dars kabi hisoblanadi.")
    assert both(uz, ck.held_text, "Валиев Р.", True, 3)[1] == "Bekor qilish olib tashlanadi, darsni Валиев Р. belgilaydi. Pul oddiy dars kabi hisoblanadi."          # no second dot after «Р.»
    assert both(uz, ck.held_text, None, False, 3) == ("Отмена снимается. Урок старше 3 дн.: отметит администратор или владелец.",
                                                      "Bekor qilish olib tashlanadi. Dars 3 kundan eski: administrator yoki markaz egasi belgilaydi.")


# ------------------------------------------------------------------------------------------------------------------------------ payroll_service / payroll_price_base: the basis of the pay, «since when» (twins_s2 rows 130-136, 158, 161-163)


def test_since_words_of_the_basis_and_the_price_base(uz):
    ps_ = load(uz, "auth/payroll_service.py")
    cp = ps_.centre_policy
    for since in (None, D(2026, 12, 1), D(2027, 1, 1)):                               # the old build
        assert ps_.since_text_of(since) == ("с самого начала" if since is None else f"с {cp.month_words(since)}")
    assert both(uz, ps_.since_text_of, None) == ("с самого начала", "eng boshidan")
    assert both(uz, ps_.since_text_of, D(2026, 12, 1)) == ("с декабря 2026", "2026-yil dekabr oyidan")                           # row 131 / 162
    assert both(uz, ps_.since_text_of, D(2027, 1, 1)) == ("с января 2027", "2027-yil yanvar oyidan")                             # row 174
    words = ps_.centre_policy.KEYS[cp.PAYROLL_BASIS].words("paid")
    for w in ("за оплаченные уроки", "за все проведённые уроки"):
        for st in ("с самого начала", "с декабря 2026"):
            assert ps_.since_line_text(w, st) == f"{w[0].upper() + w[1:]} · действует {st}"
    pairs = {"за оплаченные уроки": "toʻlangan darslar uchun", "с самого начала": "eng boshidan", "с декабря 2026": "2026-yil dekabr oyidan"}
    assert both_with(uz, pairs, ps_.since_line_text, "за оплаченные уроки", "с самого начала") == ("За оплаченные уроки · действует с самого начала", "Toʻlangan darslar uchun · eng boshidan amal qiladi")   # row 161
    assert both_with(uz, pairs, ps_.since_line_text, "за оплаченные уроки", "с декабря 2026")[1] == "Toʻlangan darslar uchun · 2026-yil dekabr oyidan amal qiladi"
    assert both(uz, ps_.since_line_text, "за оплаченные уроки", "с самого начала")[1] is None                                    # no pair for the words: the line stays Russian
    for start, current in ((D(2027, 1, 1), D(2026, 12, 1)), (D(2026, 4, 1), D(2026, 3, 1))):
        old = (f"Начнёт действовать с {cp.month_words(start)} — со следующего месяца. {ps_.payments_texts.MONTHS_NOMINATIVE[current.month - 1].capitalize()} {current.year} "
               "и закрытые месяцы считаются по прежнему правилу.")
        assert ps_.basis_change_text(start, current) == old
    assert both(uz, ps_.basis_change_text, D(2027, 1, 1), D(2026, 12, 1)) == (
        "Начнёт действовать с января 2027 — со следующего месяца. Декабрь 2026 и закрытые месяцы считаются по прежнему правилу.",
        "2027-yil yanvar oyidan, yaʼni keyingi oydan amal qiladi. 2026-yil dekabr va yopilgan oylar avvalgi qoida boʻyicha hisoblanadi.")               # row 158


def test_the_window_text_of_a_change_of_the_price_base(uz):
    pb = load(uz, "auth/payroll_price_base.py")
    for today in (D(2026, 12, 15), D(2026, 12, 31), D(2026, 1, 1)):                     # the last days of a month and the 1st (rule 212)
        start, current = pb.centre_policy.next_month_start(today), today.replace(day=1)
        assert pb.PriceBaseService.change_text(today) == f"Начнёт действовать с {pb._day_words(start)}. {pb.tx.MONTHS_NOMINATIVE[current.month - 1].capitalize()} и прошлые месяцы не меняются."
    assert both(uz, pb.PriceBaseService.change_text, D(2026, 12, 15)) == (f"Начнёт действовать с 1{NB}января. Декабрь и прошлые месяцы не меняются.",
                                                                          "1-yanvardan kuchga kiradi. Dekabr va oldingi oylar oʻzgarmaydi.")        # row 136


def test_rows_145_146_the_rate_of_a_teacher(uz):
    from decimal import Decimal as Dc
    pr = load(uz, "auth/payroll_rates.py")
    assert both(uz, pr.rate_reason, "group", Dc("50.00"), Dc("45")) == ("Ставка «Группа»: 50% → 45%", "«Guruh» stavkasi: 50% → 45%")                         # row 145
    assert both(uz, pr.rate_reason, "group", Dc("50"), None) == ("Ставка «Группа»: 50% → не задана", "«Guruh» stavkasi: 50% → belgilanmagan")                 # row 146
    assert both(uz, pr.rate_reason, "individual", Dc("62.50"), Dc("0.5")) == ("Ставка «Индивидуально»: 62,5% → 0,5%", "«Individual» stavkasi: 62,5% → 0,5%")
    assert both(uz, pr.rate_reason, "pair", Dc("10"), Dc("12"))[1] == "«Juftlik» stavkasi: 10% → 12%" and both(uz, pr.rate_reason, "mini_group", Dc("10"), Dc("12"))[1] == "«Mini-guruh» stavkasi: 10% → 12%"


def test_the_conflict_of_the_marks_is_the_old_build_and_has_its_uzbek(uz):
    ar = load(uz, "auth/attendance_rules.py")
    for name in (None, "", "Валиев Р."):
        for hhmm in (None, "15:30"):
            old = f"Отметки изменены: {name}" + (f", {hhmm}" if hhmm else "") if name else "Отметки уже изменены"
            assert ar.marks_changed_text(name, hhmm) == old
    assert both(uz, ar.marks_changed_text, "Валиев Р.", "15:30") == ("Отметки изменены: Валиев Р., 15:30", "Belgilar oʻzgartirilgan: Валиев Р., soat 15:30")
    assert both(uz, ar.marks_changed_text, "Валиев Р.", None)[1] == "Belgilar oʻzgartirilgan: Валиев Р."
    assert both(uz, ar.marks_changed_text, None, "15:30") == ("Отметки уже изменены", "Belgilar allaqachon oʻzgartirilgan")


# ------------------------------------------------------------------------------------------------------------------------------ the refusals exam-service writes for auth


@pytest.mark.parametrize("ru,uzt", [
    ("Нельзя отменить урок: экзамен «Контрольная 5» уже запущен или имеет попытки учеников.", "Darsni bekor qilib boʻlmaydi: «Контрольная 5» imtihoni allaqachon boshlangan yoki unda oʻquvchilar urinishlari bor."),
    ("Нельзя прекратить регулярные занятия: экзамен «A», «B {0}» уже активен или имеет попытки учеников.", "Muntazam darslarni toʻxtatib boʻlmaydi: «A», «B {0}» imtihoni allaqachon boshlangan yoki unda oʻquvchilar urinishlari bor."),
    ("Нельзя архивировать группу: экзамен «A» уже идёт или имеет попытки учеников", "Guruhni arxivga olib boʻlmaydi: «A» imtihoni allaqachon boshlangan yoki unda oʻquvchilar urinishlari bor"),
    ("Экзамен «A» уже нельзя безопасно вернуть в черновик", "«A» imtihonini endi xavfsiz tarzda qoralamaga qaytarib boʻlmaydi"),
])
def test_the_refusals_of_exam_service_are_read_and_the_title_of_the_exam_stays_as_the_person_wrote_it(uz, ru, uzt):
    eb = load(uz, "auth/exam_bridge.py")
    assert both(uz, eb.refusal_text, ru) == (ru, uzt) and both(uz, eb.refusal_text, {"message": f" {ru} "}) == (ru, uzt)
    assert plain(uz, eb.refusal_text, ru) == ru


def test_a_refusal_of_exam_service_nobody_named_stays_russian_and_an_empty_one_is_none(uz):
    eb = load(uz, "auth/exam_bridge.py")
    text = "Экзамен «A» занят: попробуйте позже"
    ru, pair = both(uz, eb.refusal_text, text)
    assert ru == text and pair in (runtime.NO, "NO PAIR")
    assert [eb.refusal_text(x) for x in (None, "", "  ", {}, {"message": None}, 5)] == [None] * 6
