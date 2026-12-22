"""UZ-С1 step 3: twins — the Uzbek phrase of the functions that build a phrase from parts (money, dates, coverage, the window of a payment, the receipt).

Tests 4, 5 and 7 of the spec.  The Russian function of ``src/auth/payments_texts.py`` is processed here as a copy (no hook, no database), so the file runs in both suites.
Every expected Uzbek text is written by hand from ``artifacts/uz-translate/server/edit/twins_s1b.md`` (the rows are named).
"""
import asyncio
import datetime as dt
import pathlib

import pytest

from src.core.uz import phrases, registry, runtime
from src.core.uz.registry import TWINS
from tests.test_uz_c1_core import entry, uz  # noqa: F401  (fixture)

pytestmark = pytest.mark.time_limit(240)
NB = "\u00a0"
SRC = pathlib.Path(__file__).resolve().parent.parent / "src"
D = dt.date


@pytest.fixture
def pt(uz):
    return uz.load("auth/payments_texts.py", (SRC / "auth/payments_texts.py").read_text(encoding="utf-8"), [], package="src.auth")


def both(uz, fn, *a, **k):
    """``(Russian, Uzbek)`` of a call inside an Uzbek request."""
    with uz.request() as reg:
        ru = fn(*a, **k)
        return ru, reg.get(ru, "NO PAIR")


def test_the_twins_of_the_money_and_the_dates(uz, pt):
    assert both(uz, pt.money, 269000) == (f"269{NB}000{NB}сум", f"269{NB}000{NB}soʻm")
    assert both(uz, pt.day_genitive, D(2026, 10, 21)) == ("21 октября", "21-oktabr")                              # row 1
    assert both(uz, pt.span_text, D(2026, 10, 12), D(2026, 10, 18)) == ("12–18 октября", "12–18-oktabr")        # row 2
    assert both(uz, pt.span_text, D(2026, 9, 30), D(2026, 10, 6)) == ("30 сентября – 6 октября", "30-sentabr – 6-oktabr")  # row 3
    assert both(uz, pt.short_span_text, D(2026, 10, 12), D(2026, 10, 18)) == ("12–18 окт.", "12–18-okt.")
    assert both(uz, pt.short_span_text, D(2026, 9, 30), D(2026, 10, 6)) == ("30 сент. – 6 окт.", "30-sent. – 6-okt.")
    assert both(uz, pt.short_span_text, D(2026, 10, 20), D(2026, 10, 20)) == ("20 окт.", "20-okt.")


def test_the_coverage_phrases_put_the_date_in_front_of_the_word(uz, pt):
    day = D(2026, 11, 15)
    assert both(uz, pt.cover_text, None, day) == ("Оплачено до 15.11", "15.11 gacha toʻlangan")                  # row 7
    assert both(uz, pt.cover_text, "forgiven", day) == ("Прощено до 15.11", "15.11 gacha qarz kechirilgan")      # row 8
    assert both(uz, pt.cover_text, "recalc", day) == ("Оплата не нужна до 15.11", "15.11 gacha toʻlov kerak emas")  # row 9
    assert both(uz, pt.paid_until_text, day) == ("Оплачено до 15.11", "15.11 gacha toʻlangan")
    with uz.request() as reg:
        assert pt.cover_text(None, None) is None and reg == {}                                                   # nothing said, no pair
    assert both(uz, pt.debt_sub, 12, D(2026, 11, 14), None, D(2026, 11, 20)) == ("ушёл 20.11 · просрочено 12 дней · оплачено до 14.11", "ketgan: 20.11 · 12 kun kechikkan · 14.11 gacha toʻlangan")   # row 13
    assert both(uz, pt.debt_sub, 12, D(2026, 11, 14), "forgiven") == ("просрочено 12 дней · прощено до 14.11", "12 kun kechikkan · 14.11 gacha qarz kechirilgan")   # row 14
    assert both(uz, pt.debt_sub, 12, D(2026, 11, 14), "recalc")[1] == "12 kun kechikkan · 14.11 gacha toʻlov kerak emas"                       # row 15
    assert pt.debt_sub(None, None) is None


def test_4_the_forgiven_day_is_a_term_not_a_sum(uz, pt):
    ru, uzb = both(uz, pt.cover_text, "forgiven", D(2026, 11, 30))
    assert ru == "Прощено до 30.11" and uzb == "30.11 gacha qarz kechirilgan"


def test_4_the_payment_pays_both_the_debt_and_the_sum_within_the_term_and_both_are_closed(uz, pt):
    kw = dict(debt_paid=269000, debt_before=269000, due_paid=500000, due_before=500000, advance=0, debt_after=0, paid_until_after=D(2026, 10, 15))
    ru, uzb = both(uz, pt.summary_text, **kw)
    assert ru == f"Погасит долг 269{NB}000{NB}сум · к оплате 500{NB}000{NB}сум → оплачено до 15.10"
    assert uzb == f"Qarz toʻliq yopiladi: 269{NB}000{NB}soʻm · «Toʻlanishi kerak» toʻliq yopiladi: 500{NB}000{NB}soʻm → 15.10 gacha toʻlangan"             # row 20 + 25
    simple = dict(debt_paid=100000, debt_before=100000, due_paid=500000, due_before=500000, advance=0, debt_after=0, paid_until_after=None)
    ru, uzb = both(uz, pt.summary_text, **simple)
    assert ru == f"Погасит долг 100{NB}000{NB}сум · к оплате 500{NB}000{NB}сум"
    assert uzb == f"Qarz toʻliq yopiladi: 100{NB}000{NB}soʻm · «Toʻlanishi kerak» toʻliq yopiladi: 500{NB}000{NB}soʻm"                                    # BOTH are closed


def test_the_window_of_a_payment_in_all_its_branches(uz, pt):
    m = lambda n: f"{n:,}".replace(",", NB) + NB + "soʻm"          # noqa: E731
    base = dict(debt_paid=0, debt_before=0, due_paid=0, due_before=0, advance=0, debt_after=0, paid_until_after=None)
    assert both(uz, pt.summary_text, **{**base, "debt_paid": 100000, "debt_before": 269000, "debt_after": 169000})[1] == f"Qarz qisman yopiladi: {m(269000)} ichidan {m(100000)} · toʻlanmay qoladi: {m(169000)}"   # row 28
    assert both(uz, pt.summary_text, **{**base, "due_paid": 100000, "due_before": 500000})[1] == f"«Toʻlanishi kerak» qisman yopiladi: {m(500000)} ichidan {m(100000)}"                                 # row 19
    adv = {**base, "debt_paid": 269000, "debt_before": 269000, "advance": 21000, "paid_until_after": D(2026, 11, 15), "advance_periods": [(D(2026, 11, 15), D(2026, 12, 14))]}
    assert both(uz, pt.summary_text, **adv)[1] == f"Qarz toʻliq yopiladi: {m(269000)} · Ortiqcha toʻlov {m(21000)} → keyingi davr (15.11–14.12) uchun oldindan toʻlov, 15.11 gacha toʻlangan"     # rows 22 + 26
    assert both(uz, pt.summary_text, **{**adv, "advance_periods": [(D(2026, 11, 15), D(2026, 11, 30)), (D(2026, 12, 1), D(2027, 1, 14))], "paid_until_after": None})[1].count("keyingi davrlar (15.11–14.01)") == 1   # row 23
    assert both(uz, pt.summary_text, **{**base, "paid_until_after": D(2026, 10, 15)})[1] == "15.10 gacha toʻlangan"                                                                                  # row 29
    lessons = both(uz, pt.summary_text, **{**base, "debt_paid": 269000, "debt_before": 269000, "lessons": (12, 9)})
    assert lessons[1] == f"Qarz toʻliq yopiladi: {m(269000)} → toʻlangan darslar: 12, shundan qolgani: 9"                                                                                              # row 32
    assert both(uz, pt.summary_text, **{**base, "lessons": (12, 9)})[1] == "Toʻlangan darslar: 12, shundan qolgani: 9"                                                                                    # row 33


def test_5_the_two_sums_are_not_swapped_a_refund_of_300000_from_450000(uz, pt):
    """«оплачено 300 000 из 450 000 сум»: the paid sum first, the whole after the slash; «qisman yopiladi: 450 000 soʻm ichidan 300 000 soʻm»: the whole first (rows 17, 42)."""
    m = lambda n: f"{n:,}".replace(",", NB) + NB + "soʻm"          # noqa: E731
    ru, uzb = both(uz, pt.partial_cover_text, 300000, 0, 450000, 150000, 0, None)
    assert ru == f"оплачено 300{NB}000 из 450{NB}000{NB}сум · долг 150{NB}000{NB}сум"
    assert uzb == f"toʻlangan: 300{NB}000 / {m(450000)} · qarz {m(150000)}"                                       # row 44
    ru, uzb = both(uz, pt.summary_text, debt_paid=300000, debt_before=450000, due_paid=0, due_before=0, advance=0, debt_after=150000, paid_until_after=None)
    assert uzb == f"Qarz qisman yopiladi: {m(450000)} ichidan {m(300000)} · toʻlanmay qoladi: {m(150000)}"
    assert uzb.index("450") < uzb.index("300") and ru.index("300") < ru.index("450")                              # the order of the two is the order of the language
    ru, uzb = both(uz, pt.partial_cover_text, 100000, 50000, 420000, 270000, 0, None)
    assert uzb == f"toʻlangan: 100{NB}000 / {m(420000)} · qarz kechirilgan: {m(50000)} · qarz {m(270000)}"      # row 45
    assert both(uz, pt.partial_cover_text, 100000, 0, 420000, 0, 320000, D(2026, 11, 23))[1] == f"toʻlangan: 100{NB}000 / {m(420000)} · toʻlanishi kerak: {m(320000)} (23.11 gacha)"        # row 42


def test_4_a_state_with_a_cover_that_has_a_twin_is_Uzbek_and_without_a_pair_it_is_Russian_whole(uz, pt):
    with uz.request() as reg:
        cover = pt.cover_text(None, D(2026, 11, 14))
        ru = pt.receipt_state_text(100000, 0, cover=cover)
        assert ru == f"не оплачено 100{NB}000{NB}сум, Оплачено до 14.11"
        assert reg[ru] == f"toʻlanmagan: 100{NB}000{NB}soʻm, 14.11 gacha toʻlangan"                              # row 58
    with uz.request() as reg:
        forward = pt.paid_forward_text(98000)
        ru = pt.receipt_state_text(100000, 0, cover=pt.cover_text(None, D(2026, 11, 14)), forward=forward)
        assert reg[ru] == f"toʻlanmagan: 100{NB}000{NB}soʻm, 14.11 gacha toʻlangan · oldindan toʻlangan: 98{NB}000{NB}soʻm"     # row 59
        assert pt.receipt_state_text(0, 50000) == f"аванс 50{NB}000{NB}сум" and reg[f"аванс 50{NB}000{NB}сум"] == f"oldindan toʻlov 50{NB}000{NB}soʻm"        # row 60
        assert reg[pt.receipt_state_text(0, 0, closed=True)] == "hisob-kitob yopilgan"
        assert reg[pt.receipt_state_text(0, 0)] == "hammasi toʻlangan"


def test_the_state_of_an_unknown_cover_stays_Russian_whole(uz, pt):
    with uz.request() as reg:
        ru = pt.receipt_state_text(100000, 0, cover="Оплачено до 14.11")
        assert reg[ru] is None                                                                                # nobody recorded the cover: the twin refuses, the whole phrase is Russian


def test_after_text_and_the_rest(uz, pt):
    m = lambda n: f"{n:,}".replace(",", NB) + NB + "soʻm"          # noqa: E731
    assert both(uz, pt.after_text, 100000, 50000, None)[1] == f"Toʻlovdan keyin qoladi: qarz — {m(100000)} · toʻlanishi kerak — {m(50000)}"      # row 35
    assert both(uz, pt.after_text, 0, 0, D(2026, 11, 15), None, 0, "recalc")[1] == "15.11 gacha toʻlov kerak emas"                               # row 39
    assert both(uz, pt.after_text, 0, 0, None, 3)[1] == "3 ta dars qoldi"                                                                       # row 38
    assert both(uz, pt.after_text, 0, 0, None, None, 21000)[1] == f"Oldindan toʻlov {m(21000)}"                                              # row 40
    assert both(uz, pt.after_text, 0, 0, None)[1] == "Hammasi toʻlangan"                                                                       # row 41
    assert both(uz, pt.debt_text, 187000)[1] == f"Qarz {m(187000)}" and both(uz, pt.debt_text, 150000, lessons=3)[1] == f"Qarz {m(150000)} · 3 ta dars"        # row 64
    assert both(uz, pt.due_text, 100000, 2)[1] == f"Toʻlanishi kerak: {m(100000)} · 2 ta dars"                                                   # row 65
    today = D(2026, 11, 20)
    assert [both(uz, pt.due_until_words, d, today)[1] for d in (today, D(2026, 11, 21), D(2026, 11, 24))] == ["bugun oxirgi kun", "ertagacha, 21.11", "24.11 gacha"]   # rows 74-76


# ------------------------------------------------------------------------------------------------------------------------------ the numbers on the way


def test_a_twin_that_changes_the_numbers_is_not_believed_unless_it_says_the_numbers_are_words(uz, pt, monkeypatch):
    twin = TWINS["payments_texts.lessons_left_text"]
    monkeypatch.setattr(twin, "fn", lambda left: "uch ta dars qoldi")
    assert both(uz, pt.lessons_left_text, 3)[1] is None
    monkeypatch.setattr(twin, "numbers", "words")
    assert both(uz, pt.lessons_left_text, 3)[1] == "uch ta dars qoldi"


# ------------------------------------------------------------------------------------------------------------------------------ test 7


def test_7_the_list_is_off_inside_the_Russian_function_and_back_after_an_exception(uz):
    seen = []
    phrases.uz_twin("synthetic.boom")(lambda x: "twin " + str(x))
    src = ('def boom(x):\n    from src.core.uz import runtime\n    SEEN.append(runtime.REG.get())\n    if x < 0:\n        raise ValueError("минус")\n    return f"Итог {x}"\n')
    try:
        m = uz.load("auth/synthetic.py", "SEEN = []\n" + src)
        m.SEEN = seen
        with uz.request() as reg:
            m.boom(1)
            assert seen == [None]                                   # nothing inside the Russian function writes a pair
            assert runtime.REG.get() is reg                         # the list is back
            with pytest.raises(ValueError):
                m.boom(-1)
            assert runtime.REG.get() is reg and seen == [None, None]     # back after the exception; the twin was not called
            assert "Итог -1" not in reg and reg["Итог 1"] == "twin 1"
    finally:
        TWINS.pop("synthetic.boom", None)


def test_7_a_twin_gets_plain_values_only(uz):
    calls = []
    phrases.uz_twin("synthetic.plain")(lambda *a, **k: calls.append(1) or "ok 1")
    src = 'def plain(*a, **k):\n    return "Итог 1"\n'
    try:
        m = uz.load("auth/synthetic.py", src)
        for bad in (iter([1]), (x for x in [1]), object(), lambda: 1, [iter([1])], {"a": object()}):
            with uz.request() as reg:
                m.plain(bad)
                assert reg["Итог 1"] is None, bad
        with uz.request() as reg:
            m.plain(1, "строка", None, D(2026, 1, 2), [1, (2, 3)], {"k": [D(2026, 1, 1)]})
            assert reg["Итог 1"] == "ok 1"
        assert len(calls) == 1
    finally:
        TWINS.pop("synthetic.plain", None)


def test_7_a_session_an_orm_object_an_async_or_a_generator_function_get_no_twin(uz):
    import sqlalchemy.orm

    phrases.uz_twin("synthetic.sess")(lambda *a, **k: "ok 1")
    phrases.uz_twin("synthetic.acoro")(lambda *a, **k: "ok 1")
    phrases.uz_twin("synthetic.gen")(lambda *a, **k: "ok 1")
    src = ('def sess(db):\n    return "Итог 1"\n'
           'async def acoro(x):\n    return "Итог 1"\n'
           'def gen(x):\n    yield "Итог 1"\n')
    try:
        m = uz.load("auth/synthetic.py", src)
        with uz.request() as reg:
            m.sess(sqlalchemy.orm.Session())
            assert reg["Итог 1"] is None                                  # a session as an argument: refused
        assert set(registry.TWIN_REFUSED) >= {"synthetic.acoro", "synthetic.gen"}
        assert not hasattr(m.acoro, "__uz_twin__") and not hasattr(m.gen, "__uz_twin__")
        with uz.request() as reg:
            assert asyncio.run(m.acoro(1)) == "Итог 1" and list(m.gen(1)) == ["Итог 1"] and reg == {}
    finally:
        for n in ("synthetic.sess", "synthetic.acoro", "synthetic.gen"):
            TWINS.pop(n, None)
            registry.TWIN_REFUSED.pop(n, None)


def test_7_a_twin_that_fails_or_answers_nothing_leaves_the_phrase_Russian(uz):
    def broken(x):
        raise RuntimeError("boom")

    phrases.uz_twin("synthetic.broken")(broken)
    phrases.uz_twin("synthetic.none")(lambda x: None)
    src = 'def broken(x):\n    return f"Итог {x}"\ndef none(x):\n    return f"Нет {x}"\n'
    try:
        m = uz.load("auth/synthetic.py", src)
        with uz.request() as reg:
            assert m.broken(1) == "Итог 1" and m.none(1) == "Нет 1"
            assert reg == {"Итог 1": None, "Нет 1": None}
        assert runtime.COUNTS["failure"] == 1 and runtime.COUNTS["twin_refused"] >= 1
    finally:
        TWINS.pop("synthetic.broken", None)
        TWINS.pop("synthetic.none", None)


def test_7_a_twin_is_handed_the_function_at_its_definition_so_from_import_gets_it(uz):
    phrases.uz_twin("synthetic.f")(lambda x: "bir " + str(x))
    try:
        m = uz.load("auth/synthetic.py", 'def f(x):\n    return f"Один {x}"\n')
        assert m.f.__uz_twin__ == "synthetic.f" and m.f.__name__ == "f"
    finally:
        TWINS.pop("synthetic.f", None)


# ------------------------------------------------------------------------------------------------------------------------------ the fingerprint


def test_12_every_twin_has_the_fingerprint_of_its_Russian_function():
    assert phrases.verify_fingerprints() == []
    assert len(TWINS) >= 20 and all(t.fp and len(t.fp) == 12 for t in TWINS.values() if t.name.startswith("payments_texts."))


def test_12_a_changed_Russian_function_makes_the_guard_red(monkeypatch, tmp_path):
    name = "payments_texts.money"
    monkeypatch.setattr(TWINS[name], "fp", "000000000000")
    errors = phrases.verify_fingerprints()
    assert errors and errors[0][0] == name and "changed" in errors[0][1] and phrases.fingerprint_of(name) in errors[0][1]
    # a change of the description is no change; a change of the code is
    path = SRC / "auth/payments_texts.py"
    text = path.read_text(encoding="utf-8")
    before = phrases.fingerprint_of(name)
    assert before is not None and "сум" in text

    def with_text(new):
        monkeypatch.setattr(phrases, "_read", lambda p: new if p == path else p.read_text(encoding="utf-8"))
        return phrases.fingerprint_of(name)

    assert with_text(text.replace('"""``269 000 сум`` (a non-breaking space before the unit too)."""', '"""another words of the description"""')) == before
    assert with_text(text.replace('return num(amount) + NBSP + "сум"', 'return num(amount) + NBSP + "сумм"')) != before


def test_the_purpose_of_a_payment_and_the_rows_of_a_list(uz, pt):
    m = lambda n: f"{n:,}".replace(",", NB) + NB + "soʻm"          # noqa: E731
    kw = lambda bucket, closes, **more: {"bucket": bucket, "closes": closes, "start": D(2026, 9, 15), "end": D(2026, 10, 14), **more}          # noqa: E731
    assert both(uz, pt.allocation_label, **kw("past_debt", True)) == ("Погашено за 15.09–14.10", "15.09–14.10 uchun qarz yopildi")                     # row 142
    assert both(uz, pt.allocation_label, **kw("past_debt", False))[1] == "15.09–14.10 uchun qarz qisman yopildi"                                       # row 143
    assert both(uz, pt.allocation_label, **kw("past_debt", True, package_no=2, start=D(2026, 9, 25), end=D(2026, 10, 21)))[1] == "Paket №2 (25.09–21.10) uchun qarz yopildi"          # row 144
    assert both(uz, pt.allocation_label, **kw("current", True)) == ("На текущий период 15.09–14.10", "Joriy davr uchun (15.09–14.10)")             # row 145
    assert both(uz, pt.allocation_label, **kw("current", True, package_no=2, start=D(2026, 9, 25), end=D(2026, 10, 21)))[1] == "Joriy paket uchun — №2 (25.09–21.10)"                   # row 146
    assert both(uz, pt.allocation_label, **kw("advance", True, package_no=3, start=D(2026, 10, 22), end=D(2026, 11, 18)))[1] == "Oldindan toʻlov — paket №3 (22.10–18.11)"          # row 147
    assert both(uz, pt.allocation_label, **kw("advance", True, start=D(2026, 11, 15), end=D(2026, 12, 14)))[1] == "15.11–14.12 uchun oldindan toʻlov"                                  # row 148
    days = [D(2026, 11, 18), D(2026, 11, 25)]
    assert both(uz, pt.series_label, days, True) == ("Погашено за новые уроки (ср 18.11, ср 25.11)", "Yangi darslar uchun qarz yopildi (cho 18.11, cho 25.11)")                          # row 149
    assert both(uz, pt.series_dates_text, days + [D(2026, 12, 2), D(2026, 12, 9)])[1] == "cho 18.11 va yana 3 ta"                                                                    # row 150
    assert both(uz, pt.opening_label, D(2026, 9, 1), False) == ("Частично погашен долг на начало учёта на 01.09.2026", "Boshlangʻich qarz (01.09.2026) qisman yopildi")                  # row 151
    with uz.request() as reg:
        debt, due = pt.debt_text(50000), pt.due_text(100000)
        both_text = pt.open_both_text(debt, due)
        assert reg[both_text] == f"Qarz {m(50000)} · toʻlanishi kerak: {m(100000)}"                                                                                                # row 66
    assert both(uz, pt.debt_also_text, 600000, None, 45)[1] == f"va yana qarz {m(600000)} · 45 kun kechikkan"                                                                       # row 67
    assert both(uz, pt.debt_also_text, 150000, 3, 45)[1] == f"va yana qarz {m(150000)} · 3 ta dars · 45 kun kechikkan"                                                              # row 68
    assert both(uz, pt.due_also_text, 231000, None, D(2026, 11, 24))[1] == f"va yana toʻlanishi kerak: {m(231000)} · 24.11 gacha"                                                   # row 70
    assert both(uz, pt.due_also_text, 231000, None, None)[1] == f"va yana toʻlanishi kerak: {m(231000)}"                                                                             # row 73


def test_the_window_that_went_stale_and_the_price_of_another_period(uz, pt):
    m = lambda n: f"{n:,}".replace(",", NB) + NB + "soʻm"          # noqa: E731
    assert both(uz, pt.stale_text, "pay_unpaid", 100000, 0)[1] == f"Oyna ochiq turgan vaqtda toʻlov allaqachon kiritildi: {m(100000)} toʻlanishi kerak edi, hozir toʻlanadigan summa yoʻq."      # row 48
    assert both(uz, pt.stale_text, "pay_unpaid", 100000, 70000)[1] == f"Oyna ochiq turgan vaqtda toʻlanishi kerak boʻlgan summa oʻzgardi: avval {m(100000)} edi, hozir {m(70000)}. Tekshiring va «Kiritish» tugmasini yana bosing."   # row 49
    assert both(uz, pt.stale_text, "pay_advance", 100000, 70000)[1].startswith("Oyna ochiq turgan vaqtda oʻquvchining oldindan toʻlovi oʻzgardi: avval")                                           # row 50
    assert both(uz, pt.stale_text, "debt", 100000, 70000) == (f"Сумма изменилась — обновите: было 100{NB}000{NB}сум, сейчас 70{NB}000{NB}сум", f"Summa oʻzgardi — yangilang: avval {m(100000)} edi, hozir {m(70000)}")   # row 51
    assert both(uz, pt.stale_text, "refundable", 100000, 70000)[1] == f"Qaytariladigan summa oʻzgardi: avval {m(100000)} edi, hozir {m(70000)}"                                                      # row 52
    assert both(uz, pt.stale_text, "advance", 100000, 70000)[1] == f"Oldindan toʻlov oʻzgardi: avval {m(100000)} edi, hozir {m(70000)}"                                                              # row 53
    start, end = D(2026, 11, 15), D(2026, 12, 14)
    assert both(uz, pt.price_change_warning, start, end, 600000, 500000)[1] == f"15.11–14.12 davrining narxi — {m(600000)} (hozir {m(500000)}): oldindan toʻlov bu davrda kamroq kunga yetadi"        # row 54
    assert both(uz, pt.price_change_warning, start, end, 400000, 500000)[1].endswith("koʻproq kunga yetadi")                                                                                        # row 55


def test_the_change_of_the_term_of_payment(uz, pt):
    before, after = {"days": 5, "lessons": 3}, {"days": 10, "lessons": 5}
    assert both(uz, pt.pay_due_changed_text, before, after, 3, 1)[1] == "Toʻlov muddati oʻzgartirildi: 5 → 10 kun; ruxsat etilgan toʻlanmagan darslar 3 → 5. «Toʻlanishi kerak» holatiga oʻtadi: 3; qarzdor boʻladi: 1. Summalar oʻzgarmaydi"   # row 91
    assert both(uz, pt.pay_due_changed_text, before, {"days": 10, "lessons": 3}, None, None)[1] == "Toʻlov muddati oʻzgartirildi: 5 → 10 kun. Summalar oʻzgarmaydi"                                                    # row 92


# ------------------------------------------------------------------------------------------------------------------------------ the cost (spec п. 15)


def test_the_same_phrase_of_a_list_is_translated_once_and_only_when_nothing_in_it_depends_on_the_request(uz):
    calls = []
    phrases.uz_twin("synthetic.debt")(lambda n, word=None: calls.append((n, word)) or f"Qarz {n}" + (f" {phrases.u(word)}" if word else ""))
    try:
        m = uz.load("auth/synthetic.py", 'def debt(n, word=None):\n    return f"Долг {n}" + (" " + word if word else "")\n')
        for _ in range(3):                                          # three requests, the same sum for many students
            with uz.request() as reg:
                assert m.debt(500) == "Долг 500" and reg["Долг 500"] == "Qarz 500"
        assert calls == [(500, None)]
        for pair in ("bir", "ikki"):                                # an argument whose Uzbek text belongs to THIS request: never remembered
            with uz.request() as reg:
                reg["слово"] = pair
                assert m.debt(7, "слово") == "Долг 7 слово" and reg["Долг 7 слово"] == "Qarz 7 " + pair
    finally:
        TWINS.pop("synthetic.debt", None)


def test_a_pair_that_failed_the_check_of_the_numbers_is_never_remembered(uz):
    phrases.uz_twin("synthetic.sum")(lambda n: "Qarz 1")
    try:
        m = uz.load("auth/synthetic.py", 'def sum(n):\n    return f"Долг {n}"\n')
        for _ in range(2):
            with uz.request() as reg:
                assert m.sum(500) == "Долг 500" and reg == {"Долг 500": None}
    finally:
        TWINS.pop("synthetic.sum", None)


def test_a_date_whose_replace_has_a_keyword_is_not_a_phrase_and_is_left_alone(uz):
    seen = []
    m = uz.load("auth/synthetic.py", 'def first(day):\n    return day.replace(day=1)\ndef swap(s):\n    return s.replace("а", "б")\n')
    m._uz_m_ = lambda sid, name, s, *a, **k: seen.append(name) or getattr(s, name)(*a, **k)
    assert m.first(D(2026, 12, 22)) == D(2026, 12, 1) and seen == []
    assert m.swap("мама") == "мбмб" and seen == ["replace"]


def test_days_and_numbers_are_added_without_a_call_and_a_text_still_with_one(uz):
    source = ('from datetime import timedelta\nimport datetime\ndef days(a, n):\n    return [a + timedelta(days=i) for i in range(n)] + [a + datetime.timedelta(days=1)]\n'
              'def total(a, b, c):\n    x = (a - b) + c\n    x += a // b\n    return x + b + 1\ndef text(a, b):\n    return "Долг " + a + b\n')
    calls = []
    m = uz.load("auth/synthetic.py", source)
    m._uz_add_ = m._uz_iadd_ = lambda sid, a, b: calls.append((a, b)) or a + b
    assert m.days(D(2026, 12, 31), 2) == [D(2026, 12, 31), D(2027, 1, 1), D(2027, 1, 1)] and calls == []
    assert m.total(9, 4, 2) == 14 and calls == [(9, 4)]              # x + b: two names, the code does not show what they are
    calls.clear()
    assert m.text("5", " дней") == "Долг 5 дней" and calls == [("Долг ", "5"), ("Долг 5", " дней")]


def test_a_function_of_names_of_people_is_left_as_it_is_and_really_builds_no_phrase():
    import ast

    from src.core.uz import rewrite

    for place in sorted(rewrite.DATA_FUNCTIONS):
        rel, name = place.split(":")
        source = (phrases.SRC / rel).read_text(encoding="utf-8")
        sites, constants = rewrite.analyse(source, "/src/" + rel)
        assert not [s for s in sites if s.place == place]
        assert not [text for text, places in constants.items() if place in places], place
        scope = ast.parse(source)
        for part in name.split("."):
            scope = next(n for n in scope.body if getattr(n, "name", None) == part)      # the function exists: a renamed one makes this red
