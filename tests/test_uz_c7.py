"""UZ-С7: the phrases the shadow run of the whole suite found in Russian (a glue the mechanism refuses at run time), and the guard that reads such a glue in the source."""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUN = '''
import json, sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace
import src.core.uz  # noqa: F401
from src.core.uz import runtime
from src.auth import cancellation_kind as ck, import_ops as io, import_review_texts as rt, import_review_view as rv, lesson_not_marked as lnm, money_effects as me, payments_income as pi, payments_reports as pr
from src.auth import money_whatif as mw, payments_reports as pr, regime_preview as rp, start_day_common as sd
from src.auth import payments_texts as tx, recalc_issued as ri, schedule_cancel_guard as sg
from src.auth import days_off as do, leave_effects, lessons_start as ls, payroll_export as pe, payroll_service  # noqa: F401
D = date(2026, 12, 10)                      # Thursday
MONEY = {"debt": 0, "advance": 0, "paid_until": None, "lessons": None}
card = SimpleNamespace(created_at=datetime(2026, 12, 10, 9, 30))
same = [{"amount": 50_000}] * 5
words = lambda added: ck.outcome_texts(added, recalc_off=False, zero_text=None, window=7, teacher_can_mark=True)["centre_text"]
CASES = {
    "lesson": lambda: lnm.lesson_words(D, 0), "lesson_more": lambda: lnm.lesson_words(D, 2),
    "outcome_same": lambda: words(same), "outcome_mixed": lambda: words([{"amount": 50_000}, {"amount": 40_000}]),
    "deduction": lambda: me.deduction_text(same[:3], done=False), "deduction_done": lambda: me.deduction_text(same[:1], done=True, past=False),
    "pending": lambda: me._pending_share_text("student", ("group", date(2027, 1, 1))),
    "guard_one": lambda: sg._text([D]), "guard_two": lambda: sg._text([D, D + timedelta(days=2)]), "guard_many": lambda: sg._text([D + timedelta(days=i) for i in range(5)]),
    "undone": lambda: pi.IncomeReports._decision_text("leave_undone", {"restored_counts": {"a": 2, "b": 1}}, {}, None),
    "undone_empty": lambda: pi.IncomeReports._decision_text("leave_undone", {}, {}, None),
    "reference": lambda: pr.reference_text(ri.LEADS[ri.DEBT_CONFIRMED], D, ri.reason_text("refund", D, None), "Beta", 50_000),
    "card": lambda: rt.same_numbered(1, rv.added_on(card, True)),
    "import_two": lambda: io.skipped_row(1, "IN_OTHER_GROUP", "m", "s", "g", other=io._where(["Alfa", "Beta"])).reason,
    "series": lambda: tx.series_row_text([D, D + timedelta(days=2)], 100_000),
    # the real dictionary run
    "never_paid": lambda: mw.sentence("Юсупов Бек", {**MONEY, "debt": 100_000}, {**MONEY, "debt": 200_000, "paid_until": D}, on=D),
    "moved": lambda: sd.shift_text("15.01–14.02", "11.01–10.02", ["Орлова Дана", "Каримова Лола"]), "moved_many": lambda: sd.shift_text("15.01–14.02", "11.01–10.02", ["а", "б", "в", "г"]),
    "group_word": lambda: (io.match_key("Группа  А"), rt.result_second_pending("Группа А"))[1],
    "unit": lambda: rp._unit_words_of(False, 13),
    # the review
    "start_admin": lambda: ls.question_texts(SimpleNamespace(start=D), [1, 2, 3], D, money_right=False, teacher=False)["cardText"],
    "way_out": lambda: day_off_not_marked(), "month_title": lambda: sd.sum_title(D), "two_bases": lambda: pe.basis_caption([payroll_service.basis_words(b) for b in ("held", "paid", "held")]),
}


def day_off_not_marked():
    """The real ``_apply`` of a day off cut by the database, whose mark «не завершён» could not be written."""
    row = SimpleNamespace(id=1, date_from=D, date_to=D, reason="x", incomplete=False)
    query = SimpleNamespace(filter=lambda *a: SimpleNamespace(one=lambda: row))
    def run(*a):
        step = do.DayOffStep()
        step.down = True
        return step
    service = SimpleNamespace(db=SimpleNamespace(query=lambda *a: query), _lessons=lambda *a: ([], []), _run=run, _set_incomplete=lambda *a: False,
                              _out=lambda r: do.DayOffOut.model_construct(id="1"))
    do.DayOffApplied, kept = (lambda **k: k), do.DayOffApplied
    try:
        return do.DaysOffService._apply(service, "o", "a", 1)["summary"]
    finally:
        do.DayOffApplied = kept



out = {}
for name, build in CASES.items():
    reg = {}
    token = runtime.REG.set(reg)
    try:
        ru = build()
    finally:
        runtime.REG.reset(token)
    out[name] = [ru, reg.get(ru)]
from src.mail import render  # noqa: F401
from src.auth import days_off, excel_names  # noqa: F401  (the constants of a module are known once it is imported)
from src.core.uz import outgoing
outgoing.load_fields()
refusal = {"detail": [{"type": "value_error", "msg": "Value error, Укажите причину: не короче 3 символов", "ours": True}]}
out["_refusal"] = json.loads(outgoing.translate_json(json.dumps(refusal, ensure_ascii=False).encode(), {}, "POST /org/days-off"))["detail"][0]["msg"]
out["_words"] = [outgoing.translate_string(t, {})[0] for t in ("да", "нет", "Расчётов нет", "Расчётов нет — можно убирать")]
out["_kinds"] = [outgoing.kind_of("title", "PUT /x", p) for p in ("issued", "money", "exam")] + [outgoing.kind_of(k, "PUT /x", "rows") for k in ("unit_before", "unit_after", "package_from")]
out["_foreign"] = list(outgoing.translate_string("Value error, Чужие слова", {}))
print(json.dumps(out))
'''
HAND = {      # written by hand
    "lesson": ("чт 10.12", "pa 10.12"),
    "lesson_more": ("чт 10.12 и ещё 2", "pa 10.12 va yana 2 ta"),
    "outcome_same": ("Перерасчёт 5 ученикам по 50 000 сум, всего 250 000 сум. Преподавателю урок не оплачивается.",
                     "Qayta hisob-kitob: 5 ta oʻquvchi (har biriga 50 000 soʻm), jami 250 000 soʻm. Oʻqituvchiga bu dars uchun toʻlanmaydi."),
    "outcome_mixed": ("Перерасчёт 2 ученикам, всего 90 000 сум. Преподавателю урок не оплачивается.", "Qayta hisob-kitob: 2 ta oʻquvchi, jami 90 000 soʻm. Oʻqituvchiga bu dars uchun toʻlanmaydi."),
    "deduction": ("Ученикам снимем перерасчёт за этот урок: всего 150 000 сум (3 ученика); урок снова ждёт отметки — в зарплату преподавателя он войдёт, когда его проведут",
                  "Oʻquvchilarning bu dars boʻyicha qayta hisob-kitobi bekor qilinadi: jami 150 000 soʻm (3 ta oʻquvchi); dars yana belgilanishini kutmoqda — oʻqituvchi oyligiga u oʻtkazilgandan keyin kiradi"),
    "deduction_done": ("Ученикам снят перерасчёт за этот урок: всего 50 000 сум (1 ученик); урок снова в расписании",
                       "Oʻquvchilarning bu dars boʻyicha qayta hisob-kitobi bekor qilindi: jami 50 000 soʻm (1 ta oʻquvchi); dars yana jadvalda"),
    "pending": ("До 1 января зарплата преподавателя считается от цены ученика, с 1 января — от цены группы.",
                "1-yanvargacha oʻqituvchi oyligi oʻquvchi narxidan hisoblanadi, 1-yanvardan — guruh narxidan."),
    "guard_one": ("Урок 10.12 отменён по вине центра, и за него снята оплата. Выберите дату с 11.12 или сначала верните урок",
                  "10.12 darsi markaz aybi bilan bekor qilingan, u uchun toʻlov olib tashlangan. 11.12 yoki undan keyingi sanani tanlang yoki avval darsni qaytaring"),
    "guard_two": ("Уроки 10.12, 12.12 отменены по вине центра, и за них снята оплата. Выберите дату с 13.12 или сначала верните уроки",
                  "10.12, 12.12 darslari markaz aybi bilan bekor qilingan, ular uchun toʻlov olib tashlangan. 13.12 yoki undan keyingi sanani tanlang yoki avval darslarni qaytaring"),
    "guard_many": ("Уроки 10.12, 11.12, 12.12 и др. отменены по вине центра, и за них снята оплата. Выберите дату с 15.12 или сначала верните уроки",
                   "10.12, 11.12, 12.12 va boshqa darslar markaz aybi bilan bekor qilingan, ular uchun toʻlov olib tashlangan. 15.12 yoki undan keyingi sanani tanlang yoki avval darslarni qaytaring"),
    "undone": ("Ученика убрали и в тот же день вернули — всё осталось как было: цены и паузы сохранены: 3 записи",
               "Oʻquvchi guruhdan chiqarilib, oʻsha kunning oʻzida qaytarildi — hammasi avvalgidek qoldi: narxlar va pauzalar saqlandi: 3 ta yozuv"),
    "undone_empty": ("Ученика убрали и в тот же день вернули — всё осталось как было: цены и паузы сохранены",
                     "Oʻquvchi guruhdan chiqarilib, oʻsha kunning oʻzida qaytarildi — hammasi avvalgidek qoldi: narxlar va pauzalar saqlandi"),
    "reference": ("Долг после исправления 10.12: Возврат 10.12 больше, чем положено после изменения (группа «Beta») — 50 000 сум",
                  "Tuzatishdan keyingi qarz (10.12): 10.12 kuni qaytarilgan pul oʻzgarishdan keyin qaytarish mumkin boʻlgan summadan koʻp («Beta» guruhi) — 50 000 soʻm"),
    "card": ("Это он — В центре 1 (добавлен 10.12.2026 14:30)", "Bu oʻsha — markazdagi 1-oʻquvchi (qoʻshilgan: 10.12.2026 14:30)"),
    "import_two": ("ученик уже состоит в группах «Alfa», «Beta»; перевод выполните вручную — при переводе переносятся оплаты",
                   "oʻquvchi allaqachon boshqa guruhda oʻqiydi (guruhlar: «Alfa», «Beta»); oʻtkazishni qoʻlda bajaring — oʻtkazishda toʻlovlar koʻchiriladi"),
    "never_paid": ("Юсупов Бек (на 10.12): неоплаченная сумма 100 000 сум → 200 000 сум; оплачено до — → 10.12",
                   "Юсупов Бек (10.12 holatiga): toʻlanmagan summa 100 000 soʻm → 200 000 soʻm; qaysi kungacha toʻlangan: — → 10.12"),
    "moved": ("Период: 15.01–14.02 → 11.01–10.02 (Каримова Лола, Орлова Дана)", "Davr: 15.01–14.02 → 11.01–10.02 (Каримова Лола, Орлова Дана)"),
    "moved_many": ("Период: 15.01–14.02 → 11.01–10.02 (у 4 учеников)", "Davr: 15.01–14.02 → 11.01–10.02 (4 ta oʻquvchida)"),
    "group_word": ("Выберите, добавлять ли в «Группа А»", "«Группа А» guruhiga qoʻshish yoki qoʻshmaslikni tanlang"),
    "unit": ("месяц, 13 уроков", "oy, 13 ta dars"),
    "start_admin": ("По расписанию группа начинает 10.12, а 3 ученика платят раньше. Занималась ли она до 10.12 — укажет владелец",
                    "Jadval boʻyicha guruh 10.12 kuni boshlanadi, lekin 3 ta oʻquvchi undan oldingi davr uchun toʻlaydi. Guruh 10.12 gacha shugʻullanganmi — buni markaz egasi koʻrsatadi"),
    "way_out": ("Выходной назначен: отменено уроков 0. Отметка «не завершён» не сохранилась: обновите страницу и нажмите «Продолжить».",
                "Dam olish kuni belgilandi: bekor qilingan darslar 0. «Yakunlanmagan» belgisi saqlanmadi: sahifani yangilang va «Davom etish» tugmasini bosing."),
    "month_title": ("Сумма за декабрь:", "Dekabr uchun summa:"),
    "two_bases": ("Основа: за все проведённые уроки / за оплаченные уроки", "Hisoblash asosi: oʻtkazilgan barcha darslar uchun / toʻlangan darslar uchun"),
    "series": ("чт 10.12, сб 12.12 · 2 × 100 000", "pa 10.12, sha 12.12 · 2 × 100 000"),
}


@pytest.fixture(scope="module")
def spoken():
    """A process of its own with the texts on: the suite itself may run without them."""
    env = {**os.environ, "ALGO_UZ_TEXTS": "1", "PYTHONPATH": str(ROOT), "DATABASE_URL": "postgresql+psycopg2://x:x@127.0.0.1:1/x"}
    done = subprocess.run([sys.executable, "-W", "ignore", "-c", RUN], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("name", HAND)
def test_the_whole_sentence_has_its_uzbek_pair(spoken, name):
    plain = [None if t is None else t.replace("\u00a0", " ") for t in spoken[name]]
    assert plain == list(HAND[name])


def _guard():
    spec = importlib.util.spec_from_file_location("uz_glue", ROOT / "scripts/uz_glue.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_guard_reads_a_glue_that_loses_its_translation(tmp_path):
    (tmp_path / "auth").mkdir()
    (tmp_path / "auth/x.py").write_text('''
DAYS = ("пн", "вт")

def counted(n):
    return f"{n} {plural(n, 'ученик', 'ученика', 'учеников')}"

def day(d, t):
    return f"{DAYS[d]} {t}"

def tail(d):
    return "Оплачено до" + " " + d

def whole(n):
    return f"Всего {n} {plural(n, 'ученик', 'ученика', 'учеников')}"

def listed(n):
    return f"{counted(n)}; {day(1, n)}"

def ended(n):
    return "Готово." + (" Отметьте урок" if n else "")

def total(a, b):
    a += b
    return a + 1
''', encoding="utf-8")
    assert list(_guard().risky(tmp_path)) == ["auth/x.py:counted", "auth/x.py:day", "auth/x.py:tail"]          # a template with words of its own, a safe joint and arithmetic are no glue


def test_the_check_is_red_for_a_new_glue_and_for_an_explanation_of_a_place_that_is_gone():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import uz_check
    finally:
        sys.path.remove(str(ROOT / "scripts"))
    found = {"auth/a.py:f": ["3: x"], "auth/b.py:g": ["4: y"], "auth/c.py:h": ["5: z"], "auth/d.py:i": ["6: q"]}
    errors = uz_check.check_glue(found, {"auth/b.py:g": "why", "auth/gone.py:k": "why"}, {"auth/c.py": "the console"}, {"d.i"})
    assert [place for place, _message in errors] == ["auth/a.py:f", "auth/gone.py:k"]


def test_a_refusal_of_a_validator_keeps_its_prefix_and_gets_the_uzbek_text(spoken):
    """pydantic puts «Value error, » before the text of our validator; the screens take it off, the text after it must be in the reader's language."""
    assert spoken["_refusal"] == "Value error, Sababni yozing: kamida 3 ta belgi"
    assert spoken["_foreign"] == ["Value error, Чужие слова", "missing"]


def test_the_fields_the_real_dictionary_run_found_are_texts(spoken):
    """The title of a block of money is a text on every route, the title of an exam is a name; the cells «Было / Станет» of the change of the way of paying are texts."""
    assert spoken["_kinds"] == ["text", "text", "data", "text", "text", "text"]
    assert spoken["_words"] == ["ha", "yoʻq", "Hisob-kitoblar yoʻq", "Hisob-kitoblar yoʻq — chiqarish mumkin"]          # one meaning in two places, one translation: a text alone is found by its words


def test_a_text_that_stands_alone_has_one_translation():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import uz_check
    finally:
        sys.path.remove(str(ROOT / "scripts"))
    parts = [{"ru": ru, "uz": uz} for ru in uz_check.PARTS_WITH_TWO for uz in ("a", "b")]
    assert uz_check.check_two_translations(parts + [{"ru": "Готово", "uz": "Tayyor"}] * 2) == []
    errors = uz_check.check_two_translations(parts + [{"ru": "Расчётов нет", "uz": "a"}, {"ru": "Расчётов нет", "uz": "b"}])
    assert len(errors) == 1 and "two translations (a / b)" in errors[0][1]
    assert "remove it" in uz_check.check_two_translations(parts[2:])[0][1]


def test_only_the_descriptions_of_schemas_and_routes_are_left_as_they_are():
    import ast

    from src.core.uz import rewrite
    live = lambda text: [k.arg for k in rewrite._live_keywords(ast.parse(text).body[0].value)]
    assert live('DayOffApplied(summary="x", id=1)') == ["summary", "id"] and live('Field(None, description="x", ge=1)') == ["ge"] and live('router.post("/x", summary="x", status_code=1)') == ["status_code"]


def test_a_twin_has_the_names_of_the_parameters_of_its_function():
    """A call by keyword (``_balance_text(money=True)``) would lose the pair without a word."""
    import importlib
    import inspect

    from src.core.uz import phrases, phrases_files, phrases_money, phrases_work  # noqa: F401
    from src.core.uz.registry import TWINS
    assert len(TWINS) >= 170                         # all four files are read: without the money file the check would be green over nothing
    wrong = []
    for name, twin in TWINS.items():
        module, function = name.rsplit(".", 1)
        found = next((pre + module for pre in ("src.auth.", "src.core.", "src.mail.") if importlib.util.find_spec(pre + module)), None)
        ours = [p.name for p in inspect.signature(inspect.unwrap(getattr(importlib.import_module(found), function))).parameters.values()]
        if ours != [p.name for p in inspect.signature(twin.fn).parameters.values()]:
            wrong.append(name)
    assert wrong == []
