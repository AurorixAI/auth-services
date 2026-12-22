"""UZ-С2 part A: the twins of the student money (and the month words that the payroll shares).  Every expected Uzbek text is written by hand from
``artifacts/uz-translate/server/edit/twins_s1a.md`` / ``twins_s1b.md`` (the rows are named); the Russian text is what the function returned before this commit.
The Russian functions are processed here as copies (no hook, no database), so the file runs in both suites."""
import datetime as dt
import pathlib

import pytest

from src.core.uz import phrases, phrases_money  # noqa: F401
from src.core.uz.registry import TWINS
from tests.test_uz_c1_core import uz  # noqa: F401  (fixture)
from tests.uz_c2_old_money import SOURCES

pytestmark = pytest.mark.time_limit(240)
NB = "\u00a0"
SRC = pathlib.Path(__file__).resolve().parent.parent / "src"
D = dt.date


def load(uz, rel, package="src.auth"):
    return uz.load(rel, (SRC / rel).read_text(encoding="utf-8"), [], package=package)


def both(uz, fn, *a, **k):
    with uz.request() as reg:
        ru = fn(*a, **k)
        if isinstance(ru, (list, tuple)):
            return ru, [reg.get(x, "NO PAIR") for x in ru]
        return ru, reg.get(ru, "NO PAIR")


def test_the_months_and_the_day_words_that_both_parts_use(uz):
    cp = load(uz, "auth/centre_policy.py")
    assert both(uz, cp.month_words, D(2026, 12, 1)) == ("декабря 2026", "2026-yil dekabr oyi")
    assert both(uz, cp.month_words, D(2027, 1, 1)) == ("января 2027", "2027-yil yanvar oyi")           # twins_s2 row 174 («2027-yil yanvar oyidan» = this + «dan boshlab» of the dictionary)
    assert both(uz, cp.month_words, D(2026, 3, 1)) == ("марта 2026", "2026-yil mart oyi")
    closed = load(uz, "auth/closed_period.py")
    assert both(uz, closed.month_title, D(2026, 11, 1)) == ("ноябрь 2026", "2026-yil noyabr")           # twins_s2 row 173
    assert both(uz, closed.month_title, D(2025, 5, 1)) == ("май 2025", "2025-yil may")
    xs = load(uz, "auth/xlsx_style.py")
    assert both(uz, xs.month_title, "2026-10") == ("Октябрь 2026", "2026-yil oktabr")                    # twins_s2 row 172
    assert both(uz, xs.month_title, "2026-01") == ("Январь 2026", "2026-yil yanvar")
    pb = load(uz, "auth/payroll_price_base.py")
    assert both(uz, pb._day_words, D(2027, 1, 1)) == (f"1{NB}января", "1-yanvar")                       # twins_s2 row 175 (the «с» is the dictionary's)
    assert both(uz, pb._day_words, D(2026, 12, 1)) == (f"1{NB}декабря", "1-dekabr")


def test_the_four_twins_are_registered_with_a_fingerprint():
    for name in ("centre_policy.month_words", "closed_period.month_title", "xlsx_style.month_title", "payroll_price_base._day_words"):
        assert name in TWINS and phrases.fingerprint_of(name) == TWINS[name].fp


# ------------------------------------------------------------------------------------------------------------------------------ the Russian text did not change: the old build (commit 924ada8c) = the new build, on every branch


def old(module, name):
    """The function as it was before UZ-С2, run in the namespace of the module as it is now (its helpers are the same)."""
    import importlib
    mod = importlib.import_module(f"src.auth.{module}")
    ns = dict(vars(mod))
    exec(SOURCES[(module, name)], ns)
    return ns[name], mod


def test_immediate_lines_the_old_build_is_the_new_build_on_every_branch():
    was, tx = old("payments_texts", "immediate_lines")
    t = D(2026, 11, 20)
    n = 0
    for debt in (0, 300000):
        for due in (0, 231000):
            for until in (None, t, D(2026, 11, 21), D(2026, 11, 24), D(2026, 11, 19)):
                for today in (None, t):
                    for total in (False, True):
                        for dl, ul, tw in ((0, 0, None), (14, 14, D(2026, 11, 3))):
                            kw = dict(debt_lessons=dl, due_lessons=ul, term_was=tw, total=total, today=today)
                            assert tx.immediate_lines(debt, due, until, **kw) == was(debt, due, until, **kw)
                            n += 1
    assert n == 160


def test_the_other_functions_taken_out_give_the_old_text():
    tx = old("payments_texts", "pay_due_impact_texts")[1]
    for a, b in ((0, 0), (1, 0), (2, 5), (3, 11), (21, 22), (0, 4)):
        assert tx.pay_due_impact_texts(a, b) == old("payments_texts", "pay_due_impact_texts")[0](a, b)
    for name in ("Физика 9", "другой группе", "«A», «B»"):
        assert tx.second_group_texts("Алгебра", name) == old("payments_texts", "second_group_texts")[0]("Алгебра", name)
    gains = [{"group_name": "Физика 9", "debt_fell": 300000, "debt": 100000, "advance_grew": 390000, "advance": 780000},
             {"group_name": "Б", "debt_fell": 5, "debt": 0, "advance_grew": 0, "advance": 0}, {"group_name": "В", "debt_fell": 0, "debt": 0, "advance_grew": 7, "advance": 7}, {"group_name": "Г", "debt_fell": 0, "debt": 0, "advance_grew": 0, "advance": 0}]
    for done in (False, True):
        assert tx.other_gains_text(gains, done=done) == old("payments_texts", "other_gains_text")[0](gains, done=done)
        assert tx.other_gains_text([], done=done) == ""


def test_the_refusals_taken_out_say_the_old_words_to_the_sign():
    """payments_service._refund_refusal and _check_backdate: the old text was built in place (``_sum`` = ``tx.money``); it is written here by hand from the old code."""
    from src.auth import payments_service as svc, payments_texts as tx
    assert svc._sum(100000) == tx.money(100000) == f"100{NB}000{NB}сум"                      # the sum went through ``_sum`` before, through ``tx.money`` now: the same function
    for amount in (0, 100000, 1234567):
        for is_refund in (True, False):
            for on in (D(2026, 11, 12), D(2026, 1, 5)):
                fact = f"уже есть {'возврат' if is_refund else 'перевод в другую группу'} от {on.strftime('%d.%m')} — выберите дату не раньше"
                want = f"Вернуть на эту дату можно не больше {svc._sum(amount)}: после неё {fact}" if amount else f"После этой даты {fact}"
                assert tx.refund_later_refusal(amount, is_refund, on) == want
    from src.auth import payment_status as ps
    for changing in (True, False):
        assert tx.backdate_owner_only_text(ps.ADMIN_BACKDATE_DAYS, changing) == f"Запись старше {ps.ADMIN_BACKDATE_DAYS} дней {'меняет' if changing else 'вносит'} владелец"


class Seg:
    def __init__(self, **k):
        self.__dict__.update(k)


def test_the_statement_and_the_period_label_taken_out_give_the_old_text():
    from src.auth import payments_statement_texts as st
    was_charge, _ = old("payments_statement_texts", "charge_words")
    was_up, _ = old("payments_statement_texts", "upcoming_line")
    n = 0
    for kind in ("period", "package", "series"):
        for price in (None, Seg(amount=0, source="group"), Seg(amount=500000, source="override"), Seg(amount=500000, source="group"), Seg(amount=500000, source=None)):
            for days_text in (None, "с 28.08 (2 урока из 13)", "(7 уроков из 13)", "11 дней из 31"):
                for lessons in (None, Seg(in_part=12, in_period=12), Seg(in_part=3, in_period=21)):
                    for basis in ("full", "lessons", "days"):
                        for pf, pt_ in ((D(2026, 9, 1), D(2026, 9, 30)), (D(2026, 8, 28), D(2026, 8, 31)), (D(2026, 9, 15), D(2026, 10, 14))):
                            seg = Seg(kind=kind, price=price, days_text=days_text, lessons=lessons, basis=basis, period_from=pf, period_to=pt_)
                            assert st.charge_words(seg) == was_charge(seg)
                            n += 1
    assert n == 3 * 5 * 4 * 3 * 3 * 3
    for kind in ("period", "package"):
        for paid in (0, 274000):
            seg = Seg(kind=kind, period_from=D(2026, 11, 1), period_to=D(2026, 11, 30), paid=paid, charge=500000)
            assert st.upcoming_line(seg) == was_up(seg)
    assert st.upcoming_line(Seg(kind="package", period_from=D(2026, 9, 25), period_to=D(2026, 10, 21), paid=274000, charge=500000)) == f"Пакет 25.09–21.10: оплачено 274{NB}000{NB}сум из 500{NB}000{NB}сум"


def test_the_period_label_of_the_views_is_the_old_one():
    from src.auth import payments_views as pv
    was, _ = old("payments_views", "period_label")
    today = D(2026, 11, 20)
    n = 0
    for kind in ("opening", "series", "package", "period"):
        for package_no in (None, 3):
            for by_cell in (False, True):
                for pf, pt_ in ((D(2026, 9, 1), D(2026, 9, 30)), (D(2025, 12, 1), D(2025, 12, 31)), (D(2026, 9, 15), D(2026, 10, 14)), (D(2026, 9, 30), D(2026, 9, 30))):
                    for advance in (False, True):
                        seg = Seg(kind=kind, package_no=package_no, by_cell=by_cell, period_start=pf, period_end=pt_)
                        assert pv.period_label(seg, today, advance=advance) == was(seg, today, advance=advance)
                        n += 1
    assert n == 128


# ------------------------------------------------------------------------------------------------------------------------------ the rows of twins_s1b (Russian = the table, Uzbek = the table)


def flat(s):
    return s.replace(NB, " ")


def check(uz, fn, args, kwargs, ru, uzb):
    r, got = both(uz, fn, *args, **kwargs)
    if isinstance(r, (list, tuple)):
        assert [flat(x) for x in r] == [flat(x) for x in ru], r
        assert None not in got and [flat(x) for x in got] == [flat(x) for x in uzb], got
    else:
        assert flat(r) == flat(ru), r
        assert got is not None and flat(got) == flat(uzb), got


@pytest.fixture
def pt(uz):
    return load(uz, "auth/payments_texts.py")


def test_rows_78_to_90_the_lines_of_the_adding_and_the_term(uz, pt):
    t, kw = D(2026, 11, 20), {}
    check(uz, pt.immediate_lines, (0, 300000, t), dict(due_lessons=14, today=t), ["К оплате сегодня: 300 000 сум (за 14 уроков)"], ["Bugun toʻlanishi kerak: 300 000 soʻm (14 ta dars uchun)"])           # 78
    check(uz, pt.immediate_lines, (0, 300000, D(2026, 11, 21)), dict(due_lessons=14, today=t), ["К оплате до завтра, 21.11: 300 000 сум (за 14 уроков)"], ["Ertagacha (21.11) toʻlanishi kerak: 300 000 soʻm (14 ta dars uchun)"])   # 79
    check(uz, pt.immediate_lines, (0, 300000, D(2026, 11, 19)), dict(due_lessons=14, today=t), ["К оплате до 19.11: 300 000 сум (за 14 уроков)"], ["19.11 gacha toʻlanishi kerak: 300 000 soʻm (14 ta dars uchun)"])      # 80
    check(uz, pt.immediate_lines, (0, 300000, None), {}, ["К оплате: 300 000 сум"], ["Toʻlanishi kerak: 300 000 soʻm"])                                            # 81
    for until, ru, uzb in ((t, "сегодня: ", "bugun "), (D(2026, 11, 21), "до завтра, 21.11: ", "ertagacha (21.11) "), (D(2026, 11, 19), "до 19.11: ", "19.11 gacha "), (None, ": ", "")):
        check(uz, pt.immediate_lines, (0, 900000, until), dict(total=True, today=t), [f"Всего к оплате{' ' if until else ''}{ru if until else ru}900 000 сум".replace("оплате ", "оплате ")], [f"Jami {uzb}toʻlanishi kerak: 900 000 soʻm"])   # 82
    check(uz, pt.immediate_lines, (300000, 0, None), dict(debt_lessons=14, term_was=D(2026, 11, 3)), ["Долг сразу: 300 000 сум (за 14 уроков) · срок был 03.11"], ["Qoʻshilishi bilan qarz: 300 000 soʻm (14 ta dars uchun) · muddati 03.11 edi"])   # 83
    check(uz, pt.immediate_lines, (900000, 0, None), dict(total=True), ["Всего долг сразу: 900 000 сум"], ["Qoʻshilishi bilan jami qarz: 900 000 soʻm"])                                  # 84
    check(uz, pt.immediate_lines, (300000, 231000, D(2026, 11, 24)), dict(term_was=D(2026, 11, 3), today=t), ["Долг 300 000 сум · срок был 03.11", "К оплате 231 000 сум до 24.11"],
          ["Qarz 300 000 soʻm · muddati 03.11 edi", "24.11 gacha toʻlanishi kerak: 231 000 soʻm"])                                                                                       # 85 + 86
    check(uz, pt.immediate_lines, (900000, 500000, D(2026, 11, 24)), dict(total=True, today=t), ["Всего долг 900 000 сум", "Всего к оплате 500 000 сум до 24.11"], ["Jami qarz 900 000 soʻm", "Jami 24.11 gacha toʻlanishi kerak: 500 000 soʻm"])
    with uz.request() as reg:
        text, free = pt.second_group_texts("Fizika 9", "«Matematika 8»")
        assert reg[text] == reg[free] == "«Fizika 9» guruhidagi bugungi dars uchun toʻlov olinmaydi: bu kun «Matematika 8» guruhida toʻlangan"          # 87
    with uz.request() as reg:
        text, _ = pt.second_group_texts("Fizika 9", "другой группе")
        assert text.endswith("в группе другой группе") and reg[text] == "«Fizika 9» guruhidagi bugungi dars uchun toʻlov olinmaydi: bu kun boshqa guruhda toʻlangan"   # 88 (the Russian is broken, as the table says)
    check(uz, pt.pay_due_impact_texts, (3, 0), {}, ["3 ученика из должников станут «К оплате»"], ["3 ta oʻquvchi qarzdorlardan «Toʻlanishi kerak» holatiga oʻtadi"])      # 89
    check(uz, pt.pay_due_impact_texts, (0, 2), {}, ["2 ученика станут должниками"], ["2 ta oʻquvchi qarzdor boʻladi"])                                                  # 90


def test_rows_124_127_to_129_156_to_171_the_till_the_days_and_the_transfer(uz, pt):
    check(uz, pt.cash_parts_text, (500000, 100000, 50000, 20000), {}, " (принято 500 000 сум, возвращено 100 000 сум, отменено 50 000 сум, исправлено +20 000 сум)",
          " (qabul qilindi: 500 000 soʻm, qaytarildi: 100 000 soʻm, bekor qilindi: 50 000 soʻm, tuzatildi: +20 000 soʻm)")                                              # 124
    assert flat(both(uz, pt.cash_parts_text, 0, 100000, 0, -5000)[1]) == " (qaytarildi: 100 000 soʻm, tuzatildi: −5 000 soʻm)"                          # the zero parts are not said
    assert pt.cash_parts_text(500000, 0, 0, 0) == ""
    kw = dict(billable_days=7, period_days=13)
    check(uz, pt.days_text, (), dict(basis="lessons", billable_days=0, period_days=0, first_day=D(2026, 10, 16), lessons_in_part=7, lessons_in_period=13), "с 16.10 (7 уроков из 13)", "16.10 dan boshlab (13 ta darsdan 7 tasi)")   # 127
    check(uz, pt.days_text, (), dict(basis="lessons", billable_days=0, period_days=0, lessons_in_part=7, lessons_in_period=13), "(7 уроков из 13)", "(13 ta darsdan 7 tasi)")                       # 128
    check(uz, pt.days_text, (), dict(basis="days", billable_days=11, period_days=31), "11 дней из 31", "31 kundan 11 kuni")                                                                   # 129
    check(uz, pt.transfer_new_group_text, ("Fizika 9", D(2026, 12, 3), 700000, 485000), {}, "В «Fizika 9» с 03.12: 700 000, к оплате 485 000", "«Fizika 9» guruhida 03.12 dan boshlab hisoblanadi: 700 000, toʻlanishi kerak: 485 000")   # 156
    check(uz, pt.transfer_new_group_text, ("Fizika 9", D(2026, 12, 3), 700000, 0), {}, "В «Fizika 9» с 03.12: 700 000, оплачено перешедшими деньгами", "«Fizika 9» guruhida 03.12 dan boshlab hisoblanadi: 700 000, oldingi guruhdan oʻtgan pul bilan toʻlangan")   # 157
    br = (D(2026, 11, 11), D(2026, 12, 14))
    check(uz, pt.transfer_new_group_text, ("Fizika 9", D(2026, 12, 3), 700000, 485000), dict(period=br), "В «Fizika 9» остаток периода 11.11–14.12: 700 000, к оплате 485 000", "«Fizika 9» guruhida davrning qolgan qismi (11.11–14.12) uchun hisoblanadi: 700 000, toʻlanishi kerak: 485 000")   # 158
    check(uz, pt.transfer_new_group_text, ("Fizika 9", D(2026, 12, 3), 700000, 0), dict(period=br), "В «Fizika 9» остаток периода 11.11–14.12: 700 000, оплачено перешедшими деньгами", "«Fizika 9» guruhida davrning qolgan qismi (11.11–14.12) uchun hisoblanadi: 700 000, oldingi guruhdan oʻtgan pul bilan toʻlangan")   # 159
    check(uz, pt.transfer_balance_text, (), dict(carried=640000, charged_now=280000, advance=360000, debt=0, group_name="Geometriya 8"),
          "Деньги ученика — 640 000 сум — переходят в группу «Geometriya 8»: сразу 280 000 сум пойдут на остаток месяца; аванс останется 360 000 сум",
          "Oʻquvchining puli — 640 000 soʻm — «Geometriya 8» guruhiga oʻtadi: 280 000 soʻm darhol oyning qolgan qismiga ketadi; oldindan toʻlov qoladi: 360 000 soʻm")   # 160
    check(uz, pt.transfer_balance_text, (), dict(carried=640000, charged_now=740000, advance=0, debt=100000, group_name="Geometriya 8"),
          "Деньги ученика — 640 000 сум — переходят в группу «Geometriya 8»: сразу 740 000 сум пойдут на остаток месяца; неоплачено останется 100 000 сум",
          "Oʻquvchining puli — 640 000 soʻm — «Geometriya 8» guruhiga oʻtadi: 740 000 soʻm darhol oyning qolgan qismiga ketadi; toʻlanmay qoladi: 100 000 soʻm")   # 161
    check(uz, pt.transfer_balance_text, (), dict(carried=640000, charged_now=0, advance=0, debt=0), "Деньги ученика — 640 000 сум — переходят в эту группу", "Oʻquvchining puli — 640 000 soʻm — shu guruhga oʻtadi")   # 162
    check(uz, pt.transfer_balance_text, (), dict(carried=640000, charged_now=0, advance=640000, debt=0, group_name="Geometriya 8"),
          "Деньги ученика — 640 000 сум — переходят в группу «Geometriya 8»; аванс останется 640 000 сум", "Oʻquvchining puli — 640 000 soʻm — «Geometriya 8» guruhiga oʻtadi; oldindan toʻlov qoladi: 640 000 soʻm")   # 163
    from src.auth.ledger_service import TransferExplained as TE
    base = dict(paid_amount=700000, kept_amount=485000, carried_amount=215000, debt_amount=0, part_from=None, part_to=None, lessons_in_part=9, lessons_in_period=13, days_in_part=None, days_in_period=None,
                part_amount=485000, price=700000, from_group_name="", to_group_name="")
    e = TE(**base)
    check(uz, pt.transfer_in_sub, (e,), {}, "оплачено 700 000 · за 9 уроков из 13 начислено 485 000 · перешло 215 000", "toʻlangan: 700 000 · 13 ta darsdan 9 tasi uchun hisoblangan: 485 000 · kelgan pul 215 000")      # 164
    e2 = TE(**{**base, "lessons_in_part": None, "lessons_in_period": None, "carried_amount": 0})
    check(uz, pt.transfer_in_sub, (e2,), {}, "оплачено 700 000 · начислено 485 000", "toʻlangan: 700 000 · hisoblangan: 485 000")                                                          # 165
    e3 = TE(**{**base, "kept_amount": 521000, "part_amount": 485000, "past_amount": 120000, "recalc_amount": 54000, "forgiven_amount": 30000, "carried_amount": 0})
    check(uz, pt.transfer_in_sub, (e3,), {}, "оплачено 700 000 · удержано 521 000: за 9 уроков из 13 — 485 000, прошлые периоды 120 000, перерасчёт −54 000, прощено −30 000",
          "toʻlangan: 700 000 · ushlab qolingan 521 000: 13 ta darsdan 9 tasi uchun — 485 000, oldingi davrlar 120 000, qayta hisob-kitob −54 000, kechirilgan qarz −30 000")                    # 166
    e4 = TE(**{**base, "kept_amount": 431000, "lessons_in_part": None, "lessons_in_period": None, "past_amount": 0, "recalc_amount": 54000, "carried_amount": 0})
    check(uz, pt.transfer_in_sub, (e4,), {}, "оплачено 700 000 · удержано 431 000: текущий период — 485 000, перерасчёт −54 000", "toʻlangan: 700 000 · ushlab qolingan 431 000: joriy davr — 485 000, qayta hisob-kitob −54 000")   # 167
    e5 = TE(**{**base, "debt_amount": 120000, "carried_amount": 0})
    assert flat(both(uz, pt.transfer_in_sub, e5)[1]) == "toʻlangan: 700 000 · 13 ta darsdan 9 tasi uchun hisoblangan: 485 000 · oldingi guruhda qoldi: qarz 120 000"                           # 168 (the Russian says «в этой группе»)
    check(uz, pt.cut_period_sub, (), dict(lessons_in_part=9, lessons_in_period=13, days_in_part=15, days_in_period=30, price=700000), "за 9 уроков из 13 · цена периода 700 000", "13 ta darsdan 9 tasi uchun · davr narxi 700 000")   # 169
    check(uz, pt.cut_period_sub, (), dict(lessons_in_part=None, lessons_in_period=None, days_in_part=15, days_in_period=30, price=700000), "за 15 дней из 30 · цена периода 700 000", "30 kundan 15 kuni uchun · davr narxi 700 000")   # 170
    check(uz, pt.cut_period_sub, (), dict(lessons_in_part=9, lessons_in_period=13, days_in_part=15, days_in_period=30, price=None), "за 9 уроков из 13", "13 ta darsdan 9 tasi uchun")                       # 171


def test_rows_172_to_185_215_216_the_refusals_and_the_other_groups(uz, pt):
    d = D(2026, 11, 12)
    check(uz, pt.refund_later_refusal, (100000, True, d), {}, "Вернуть на эту дату можно не больше 100 000 сум: после неё уже есть возврат от 12.11 — выберите дату не раньше",
          "Bu sanada koʻpi bilan 100 000 soʻm qaytarish mumkin: undan keyin, 12.11 kuni, pul qaytarilgan — 12.11 yoki undan keyingi sanani tanlang")                # 172
    check(uz, pt.refund_later_refusal, (100000, False, d), {}, "Вернуть на эту дату можно не больше 100 000 сум: после неё уже есть перевод в другую группу от 12.11 — выберите дату не раньше",
          "Bu sanada koʻpi bilan 100 000 soʻm qaytarish mumkin: undan keyin, 12.11 kuni, oʻquvchi boshqa guruhga oʻtkazilgan — 12.11 yoki undan keyingi sanani tanlang")   # 173
    check(uz, pt.refund_later_refusal, (0, True, d), {}, "После этой даты уже есть возврат от 12.11 — выберите дату не раньше", "Bu sanadan keyin, 12.11 kuni, pul qaytarilgan — 12.11 yoki undan keyingi sanani tanlang")   # 174
    check(uz, pt.refund_later_refusal, (0, False, d), {}, "После этой даты уже есть перевод в другую группу от 12.11 — выберите дату не раньше", "Bu sanadan keyin, 12.11 kuni, oʻquvchi boshqa guruhga oʻtkazilgan — 12.11 yoki undan keyingi sanani tanlang")   # 175
    check(uz, pt.backdate_owner_only_text, (7, False), {}, "Запись старше 7 дней вносит владелец", "7 kundan eski yozuvni faqat markaz egasi kiritadi")                    # 176 (the table's 30 is an example: the code says 7)
    check(uz, pt.backdate_owner_only_text, (7, True), {}, "Запись старше 7 дней меняет владелец", "7 kundan eski yozuvni faqat markaz egasi oʻzgartiradi")             # 177
    g = {"group_name": "Fizika 9", "debt_fell": 300000, "debt": 100000, "advance_grew": 390000, "advance": 780000}
    check(uz, pt.other_gains_text, ([g], ), dict(done=True), ["В группе «Fizika 9» неоплаченная сумма уменьшилась на 300 000 сум — до 100 000 сум; В группе «Fizika 9» аванс вырос на 390 000 сум — до 780 000 сум"][0],
          "«Fizika 9» guruhida toʻlanmagan summa 300 000 soʻmga kamaydi — 100 000 soʻm qoldi; «Fizika 9» guruhida oldindan toʻlov 390 000 soʻmga oshdi — jami 780 000 soʻm boʻldi")   # 178 + 180
    check(uz, pt.other_gains_text, ([{**g, "debt": 0, "advance_grew": 0}],), dict(done=False), "В группе «Fizika 9» неоплаченная сумма уменьшится на 300 000 сум: долга не останется", "«Fizika 9» guruhida toʻlanmagan summa 300 000 soʻmga kamayadi: qarz qolmaydi")   # 179
    check(uz, pt.new_debts_text, ([{"group_name": "Fizika 9", "amount": 900000, "total": 900000}],), dict(done=False), "В группе «Fizika 9» появится неоплаченная сумма 900 000 сум", "«Fizika 9» guruhida toʻlanmagan summa paydo boʻladi: 900 000 soʻm")   # 181
    check(uz, pt.new_debts_text, ([{"group_name": "Fizika 9", "amount": 900000, "total": 1100000}],), dict(done=True), "В группе «Fizika 9» неоплаченная сумма выросла на 900 000 сум — до 1 100 000 сум", "«Fizika 9» guruhida toʻlanmagan summa 900 000 soʻmga oshdi — jami 1 100 000 soʻm boʻldi")   # 182
    drops = [{"group_name": "Fizika 9", "amount": 300000, "total": 90000}]
    check(uz, pt.new_debts_text, ([],), dict(done=False, advance_drops=drops), "В группе «Fizika 9» аванс уменьшится на 300 000 сум — до 90 000 сум", "«Fizika 9» guruhida oldindan toʻlov 300 000 soʻmga kamayadi — 90 000 soʻm qoladi")   # 183
    zero = [{"group_name": "Fizika 9", "amount": 300000, "total": 0}]
    check(uz, pt.new_debts_text, ([],), dict(done=False, advance_drops=zero), "В группе «Fizika 9» не останется аванса: 300 000 сум", "«Fizika 9» guruhida oldindan toʻlov qolmaydi (hozir 300 000 soʻm)")   # 184
    check(uz, pt.new_debts_text, ([],), dict(done=True, advance_drops=zero), "В группе «Fizika 9» не осталось аванса: 300 000 сум", "«Fizika 9» guruhida oldindan toʻlov qolmadi (300 000 soʻm edi)")        # 185
    check(uz, pt.accounting_start_saved_text, (D(2026, 9, 1), D(2026, 11, 1)), dict(earlier=True), "Зарплата за сентябрь уже сохранена — начало учёта нельзя перенести раньше 01.11", "Sentabr uchun oylik allaqachon saqlangan — toʻlovlar hisobining boshlanishini 01.11 dan oldin qilib boʻlmaydi")   # 215
    check(uz, pt.accounting_start_saved_text, (D(2026, 9, 1), D(2026, 11, 1)), dict(earlier=False), "Зарплата за сентябрь уже сохранена — начало учёта нельзя перенести позже 01.11", "Sentabr uchun oylik allaqachон saqlangan — toʻlovlar hisobining boshlanishini 01.11 dan keyin qilib boʻlmaydi".replace("allaqachон", "allaqachon"))   # 216


# ------------------------------------------------------------------------------------------------------------------------------ the income page: the labels, the sentence under the cards, the dative, the till (rows 93-126)


@pytest.fixture
def pi(uz):
    return load(uz, "auth/payments_income.py")


def periods(pi, first, last, today, kind=None):
    cur = pi.resolve_period(first, last, today, kind)
    return cur, pi.previous_period(cur, today)


def test_rows_93_to_99_108_to_115_the_sentence_under_the_cards_in_all_its_periods(uz, pi):
    nb = lambda n: f"{n:,}".replace(",", " ")          # noqa: E731
    sm = lambda today, first, last, rec, prev, col=None, kind=None: (lambda c, p: both(uz, pi._summary_text, c, p, today, rec, prev, col))(*periods(pi, first, last, today, kind))      # noqa: E731
    today = D(2026, 10, 22)
    month = (D(2026, 10, 1), D(2026, 10, 31))
    ru, got = sm(today, *month, 7885000, 7040000, 63)                                                                    # running month: row 97, 111, 103, 107
    assert flat(ru) == "За октябрь (по 22-е) пришло 7 885 000 сум — на 12% больше, чем за те же дни сентября. Собрано 63% стоимости месяца."
    assert flat(got) == "Oktabrda (22-sanagacha) 7 885 000 soʻm tushdi — sentabrning xuddi shu kunlaridagidan 12% koʻp. Oy oʻqish haqining 63% yigʻildi."
    ru, got = sm(today, *month, 7000000, 10000000)                                                                       # row 104
    assert flat(ru).endswith("на 30% меньше, чем за те же дни сентября.") and flat(got) == "Oktabrda (22-sanagacha) 7 000 000 soʻm tushdi — sentabrning xuddi shu kunlaridagidan 30% kam."
    ru, got = sm(today, *month, 5000000, 5000000)                                                                        # row 105
    assert flat(ru).endswith("столько же, сколько за те же дни сентября.") and flat(got).endswith("sentabrning xuddi shu kunlaridagi bilan bir xil.")
    ru, got = sm(today, *month, 10000000, 10000100)                                                                      # row 106
    assert flat(ru).endswith("почти столько же, сколько за те же дни сентября.") and flat(got).endswith("sentabrning xuddi shu kunlaridagi bilan deyarli bir xil.")
    ru, got = sm(today, *month, 0, 7000000)                                                                              # row 101
    assert flat(ru) == "За октябрь (по 22-е) оплат не было; за те же дни сентября пришло 7 000 000 сум." and flat(got) == "Oktabrda (22-sanagacha) toʻlovlar boʻlmagan; sentabrning xuddi shu kunlarida 7 000 000 soʻm tushgan."
    ru, got = sm(today, *month, 0, 0)                                                                                    # row 100
    assert flat(ru) == "За октябрь (по 22-е) оплат не было." and flat(got) == "Oktabrda (22-sanagacha) toʻlovlar boʻlmagan."
    ru, got = sm(today, *month, 7885000, 0)                                                                              # row 102
    assert flat(ru) == "За октябрь (по 22-е) пришло 7 885 000 сум." and flat(got) == "Oktabrda (22-sanagacha) 7 885 000 soʻm tushdi."
    late = D(2026, 11, 20)                                                                                               # a closed month: rows 98, 103, 114
    ru, got = sm(late, *month, 7885000, 7040000)
    assert flat(ru) == "За октябрь пришло 7 885 000 сум — на 12% больше, чем за сентябрь." and flat(got) == "Oktabrda 7 885 000 soʻm tushdi — sentabrdagidan 12% koʻp."
    ru, got = sm(late, D(2025, 10, 1), D(2025, 10, 31), 7885000, 0)
    assert flat(ru) == "За октябрь 2025 пришло 7 885 000 сум." and flat(got) == "2025-yil oktabrda 7 885 000 soʻm tushdi."                                   # row 98
    ru, got = sm(D(2026, 10, 22), D(2026, 10, 22), D(2026, 10, 22), 7885000, 7040000)                                    # today: rows 93, 108
    assert flat(ru) == "Сегодня пришло 7 885 000 сум — на 12% больше, чем вчера." and flat(got) == "Bugun 7 885 000 soʻm tushdi — kechagidan 12% koʻp."
    ru, got = sm(D(2026, 10, 22), D(2026, 10, 21), D(2026, 10, 21), 7885000, 7040000)                                    # yesterday
    assert flat(ru).startswith("Вчера пришло") and flat(got) == "Kecha 7 885 000 soʻm tushdi — 20-oktabrdagidan 12% koʻp."                                       # the day before yesterday is a date: row 109
    ru, got = sm(D(2026, 10, 25), D(2026, 10, 21), D(2026, 10, 21), 7885000, 7040000)                                    # another day: rows 94, 109
    assert flat(ru) == "За 21 октября пришло 7 885 000 сум — на 12% больше, чем за 20 октября." and flat(got) == "21-oktabr kuni 7 885 000 soʻm tushdi — 20-oktabrdagidan 12% koʻp."
    ru, got = sm(D(2026, 10, 21), D(2026, 10, 19), D(2026, 10, 25), 7885000, 7040000)                                    # a running week: rows 95, 110
    assert flat(ru) == "За эту неделю (пн–ср) пришло 7 885 000 сум — на 12% больше, чем за те же дни прошлой недели." and flat(got) == "Shu haftada (du–cho) 7 885 000 soʻm tushdi — oʻtgan haftaning xuddi shu kunlaridagidan 12% koʻp."
    ru, got = sm(D(2026, 11, 20), D(2026, 10, 12), D(2026, 10, 18), 7885000, 7040000)                                    # a closed week: rows 96, 113
    assert flat(ru) == "За неделю 12–18 октября пришло 7 885 000 сум — на 12% больше, чем за предыдущую неделю." and flat(got) == "12–18-oktabr haftasida 7 885 000 soʻm tushdi — oldingi haftadagidan 12% koʻp."
    ru, got = sm(D(2026, 11, 20), D(2026, 10, 3), D(2026, 10, 20), 7885000, 0)                                           # own period: rows 99, 115
    assert flat(ru) == "За период 03.10–20.10 пришло 7 885 000 сум." and flat(got) == "03.10–20.10 davrida 7 885 000 soʻm tushdi."
    ru, got = sm(D(2026, 11, 20), D(2026, 10, 3), D(2026, 10, 20), 7885000, 7040000)
    assert flat(ru).endswith("чем за предыдущие 18 дней.") and flat(got) == "03.10–20.10 davrida 7 885 000 soʻm tushdi — oldingi 18 kundagidan 12% koʻp."
    ru, got = sm(D(2026, 11, 20), D(2026, 10, 3), D(2026, 10, 20), 0, 7040000)
    assert flat(got) == "03.10–20.10 davrida toʻlovlar boʻlmagan; oldingi 18 kunda 7 040 000 soʻm tushgan."
    cut = pi.Period("month", D(2026, 10, 1), D(2026, 10, 21), "октябрь", False)           # a month cut short (the table's «1–21 сентября»): rows 112
    prev_cut = pi.Period("month", D(2026, 9, 1), D(2026, 9, 21), "1–21 сентября", False)
    ru, got = both(uz, pi._summary_text, cut, prev_cut, D(2026, 11, 20), 0, 7000000, None)
    assert flat(ru) == "За октябрь оплат не было; за 1–21 сентября пришло 7 000 000 сум." and flat(got) == "Oktabrda toʻlovlar boʻlmagan; 1–21-sentabrda 7 000 000 soʻm tushgan."


def test_rows_116_to_123_the_percent_to_the_period_and_the_hint(uz, pi):
    def case(today, first, last, ru_delta, uz_delta, ru_hint, uz_hint, kind=None):
        cur, prev = periods(pi, first, last, today, kind)
        ru, got = both(uz, pi._delta_line, cur, prev, today, 12)
        assert flat(ru) == ru_delta and flat(got) == uz_delta, (ru, got)
        ru, got = both(uz, pi._previous_hint, cur, prev, today)
        assert flat(ru) == ru_hint and flat(got) == uz_hint, (ru, got)
    case(D(2026, 10, 21), D(2026, 10, 19), D(2026, 10, 25), "12% к тем же дням прошлой недели (12–14 окт.)", "oʻtgan haftaning xuddi shu kunlariga nisbatan 12% (12–14-okt.)", "тем же дням прошлой недели (12–14 окт.)", "oʻtgan haftaning xuddi shu kunlariga nisbatan (12–14-okt.)")   # 116, 123
    case(D(2026, 10, 22), D(2026, 10, 22), D(2026, 10, 22), "12% ко вчерашнему дню", "kechagi kunga nisbatan 12%", "вчерашнему дню", "kechagi kunga nisbatan")                  # 117
    case(D(2026, 10, 25), D(2026, 10, 21), D(2026, 10, 21), "12% к 20 октября", "20-oktabrga nisbatan 12%", "20 октября", "20-oktabrga nisbatan")                              # 118
    case(D(2026, 10, 22), D(2026, 10, 1), D(2026, 10, 31), "12% к 1–22 сентября", "1–22-sentabrga nisbatan 12%", "1–22 сентября", "1–22-sentabrga nisbatan")                  # 119
    case(D(2026, 11, 20), D(2026, 10, 12), D(2026, 10, 18), "12% к прошлой неделе", "oʻtgan haftaga nisbatan 12%", "прошлой неделе", "oʻtgan haftaga nisbatan")               # 120
    case(D(2026, 11, 20), D(2026, 10, 1), D(2026, 10, 31), "12% к сентябрю", "sentabrga nisbatan 12%", "сентябрю", "sentabrga nisbatan")                                       # 121
    case(D(2026, 11, 20), D(2026, 10, 3), D(2026, 10, 20), "12% к предыдущему периоду", "oldingi davrga nisbatan 12%", "предыдущему периоду", "oldingi davrga nisbatan")        # 122


def test_the_labels_of_the_periods_and_of_the_compared_one(uz, pi):
    today = D(2026, 10, 22)
    for args, ru, uzb in (
            (("day", today, today, today), "сегодня", "bugun"), (("day", D(2026, 10, 21), D(2026, 10, 21), today), "вчера", "kecha"), (("day", D(2026, 10, 20), D(2026, 10, 20), today), "20 октября", "20-oktabr"),
            (("week", D(2026, 10, 12), D(2026, 10, 18), today), "неделя 12–18 октября", "12–18-oktabr haftasi"), (("month", D(2026, 10, 1), D(2026, 10, 31), today), "октябрь", "oktabr"),
            (("month", D(2025, 10, 1), D(2025, 10, 31), today), "октябрь 2025", "2025-yil oktabr"), (("custom", D(2026, 10, 12), D(2026, 10, 18), today), "период 12.10–18.10", "12.10–18.10 davri"),
            (("month", D(2026, 9, 1), D(2026, 9, 21), today, True), "1–21 сентября", "1–21-sentabr")):
        check(uz, pi._label, args, {}, ru, uzb)
    late = D(2026, 11, 20)
    for first, last, t, ru, uzb in ((D(2026, 10, 22), D(2026, 10, 22), D(2026, 10, 22), "вчера", "kecha"), (D(2026, 10, 25), D(2026, 10, 25), D(2026, 10, 25), "вчера", "kecha"),
                                    (D(2026, 10, 1), D(2026, 10, 31), late, "сентябрь", "sentabr")):
        cur, prev = periods(pi, first, last, t)
        check(uz, pi._previous_label, (cur, prev, t), {}, ru, uzb)
    cur, prev = periods(pi, D(2026, 10, 1), D(2026, 10, 31), today)
    check(uz, pi._previous_label, (cur, prev, today), {}, "те же дни сентября", "sentabrning xuddi shu kunlari")
    cur, prev = periods(pi, D(2026, 10, 19), D(2026, 10, 25), D(2026, 10, 21))
    check(uz, pi._previous_label, (cur, prev, D(2026, 10, 21)), {}, "те же дни прошлой недели", "oʻtgan haftaning xuddi shu kunlari")
    cur, prev = periods(pi, D(2026, 10, 19), D(2026, 10, 25), D(2026, 10, 25))
    check(uz, pi._previous_label, (cur, prev, D(2026, 10, 25)), {}, "прошлая неделя", "oʻtgan hafta")
    cur, prev = periods(pi, D(2026, 10, 21), D(2026, 10, 21), D(2026, 10, 25))
    check(uz, pi._previous_label, (cur, prev, D(2026, 10, 25)), {}, "20 окт.", "20-okt.")
    cur, prev = periods(pi, D(2026, 10, 1), D(2026, 10, 31), D(2026, 11, 20))
    check(uz, pi._lead, (cur, D(2026, 11, 20)), {}, "За октябрь", "Oktabrda")
    cur, prev = periods(pi, D(2026, 10, 19), D(2026, 10, 25), D(2026, 10, 19))
    check(uz, pi._lead, (cur, D(2026, 10, 19)), {}, "За эту неделю (пн)", "Shu haftada (du)")                                              # row 95: the first day of the running week


def test_rows_124_to_126_the_till(uz, pi):
    t, other = D(2026, 10, 21), D(2026, 10, 20)
    check(uz, pi._cash_text, (t, t, 370000, 500000, 100000, 50000, 20000), {}, "Наличные в кассе за сегодня: 370 000 сум (принято 500 000 сум, возвращено 100 000 сум, отменено 50 000 сум, исправлено +20 000 сум)",
          "Kassadagi bugungi naqd pul: 370 000 soʻm (qabul qilindi: 500 000 soʻm, qaytarildi: 100 000 soʻm, bekor qilindi: 50 000 soʻm, tuzatildi: +20 000 soʻm)")                      # 124
    check(uz, pi._cash_text, (other, t, 370000, 370000, 0, 0, 0), {}, "Наличные в кассе за 20 октября: 370 000 сум", "Kassadagi 20-oktabr kungi naqd pul: 370 000 soʻm")                       # 125
    check(uz, pi._cash_label, (t, t), {}, "Наличные в кассе за сегодня", "Kassadagi bugungi naqd pul")
    check(uz, pi._cash_scope_text, (t, t), {}, "в кассе центра за сегодня (все группы)", "markaz kassasida bugun (barcha guruhlar)")                                                      # 126
    check(uz, pi._cash_scope_text, (other, t), {}, "в кассе центра за 20 октября (все группы)", "markaz kassasida 20-oktabr kuni (barcha guruhlar)")


def test_the_income_functions_taken_out_say_the_old_words(uz, pi):
    """The old build (the call written in the method) = the new function, on every kind of period."""
    from src.auth import payments_texts as tx
    for today in (D(2026, 10, 22), D(2026, 11, 20), D(2026, 10, 25)):
        for first, last in ((D(2026, 10, 1), D(2026, 10, 31)), (D(2026, 10, 19), D(2026, 10, 25)), (D(2026, 10, 12), D(2026, 10, 18)), (D(2026, 10, 3), D(2026, 10, 20)), (today, today)):
            cur, prev = periods(pi, first, last, today)
            for rec, pr, col in ((7885000, 7040000, 63), (0, 0, None), (5, 0, None), (0, 7, None), (9, 9, 1)):
                assert pi._summary_text(cur, prev, today, rec, pr, col) == tx.income_summary_text(lead=pi._lead(cur, today), received=rec, previous_received=pr, previous_ref=pi._previous_ref(cur, prev, today), collected_pct=col)
            assert pi._delta_line(cur, prev, today, 12) == tx.delta_text(12, pi._previous_dative(cur, prev, today))
    for day in (D(2026, 10, 21), D(2026, 10, 20)):
        label = "Наличные в кассе за " + ("сегодня" if day == D(2026, 10, 21) else tx.day_genitive(day))
        assert pi._cash_label(day, D(2026, 10, 21)) == label
        assert pi._cash_text(day, D(2026, 10, 21), 370000, 500000, 100000, 0, 0) == f"{label}: {tx.money(370000)}" + tx.cash_parts_text(500000, 100000, 0, 0)
        assert pi._cash_scope_text(day, D(2026, 10, 21)) == "в кассе центра за " + ("сегодня" if day == D(2026, 10, 21) else tx.day_genitive(day)) + " (все группы)"


# ------------------------------------------------------------------------------------------------------------------------------ the statement (rows 130-141, 152, 154-155)


def test_rows_130_to_141_the_title_and_the_line_of_a_charge(uz):
    st = load(uz, "auth/payments_statement_texts.py")
    price = lambda src, amount=500000: Seg(amount=amount, source=src)      # noqa: E731

    def seg(**k):
        return Seg(**{**dict(kind="period", price=price("override"), days_text=None, lessons=None, basis="full", period_from=D(2026, 9, 1), period_to=D(2026, 9, 30)), **k})
    sub_ru, sub_uz = "цена 500 000 сум в месяц · индивидуальная цена", "narx: oyiga 500 000 soʻm · individual narx"
    check(uz, st.charge_words, (seg(),), {}, ("Сентябрь 2026", sub_ru), ("Sentabr 2026", sub_uz))                                                                                      # 130, 136
    check(uz, st.charge_words, (seg(period_from=D(2026, 8, 28), period_to=D(2026, 8, 31), days_text="с 28.08 (2 урока из 13)", basis="lessons", price=price("group")),), {},
          ("Август 2026 — неполный месяц (с 28.08, 2 урока из 13)", "цена 500 000 сум в месяц · цена группы"), ("Avgust 2026 — toʻliq boʻlmagan oy (28.08 dan boshlab, 13 ta darsdan 2 tasi)", "narx: oyiga 500 000 soʻm · guruh narxi"))   # 131
    check(uz, st.charge_words, (seg(period_from=D(2026, 8, 1), period_to=D(2026, 8, 31), days_text="11 дней из 31", basis="days"),), {},
          ("Август 2026 — неполный месяц (11 дней из 31)", sub_ru), ("Avgust 2026 — toʻliq boʻlmagan oy (31 kundan 11 kuni)", sub_uz))                                                    # 132
    check(uz, st.charge_words, (seg(period_from=D(2026, 8, 28), period_to=D(2026, 8, 31), basis="lessons"),), {}, ("Август 2026 — неполный месяц (с 28.08)", sub_ru), ("Avgust 2026 — toʻliq boʻlmagan oy (28.08 dan boshlab)", sub_uz))   # 133
    check(uz, st.charge_words, (seg(period_from=D(2026, 9, 15), period_to=D(2026, 10, 14), days_text="с 20.09 (9 уроков из 13)", basis="lessons"),), {},
          ("Период 15.09–14.10 (с 20.09, 9 уроков из 13)", sub_ru), ("Davr 15.09–14.10 (20.09 dan boshlab, 13 ta darsdan 9 tasi)", sub_uz))                                                # 134
    check(uz, st.charge_words, (seg(kind="package", period_from=D(2026, 9, 25), period_to=D(2026, 10, 21), lessons=Seg(in_part=12, in_period=12), price=price("group")),), {},
          ("Пакет уроков 25.09–21.10 (12 из 12 уроков)", "цена 500 000 сум за пакет · цена группы"), ("Darslar paketi 25.09–21.10 (12 ta darsdan 12 tasi)", "narx: paket uchun 500 000 soʻm · guruh narxi"))   # 135, 137
    check(uz, st.upcoming_line, (Seg(kind="period", period_from=D(2026, 11, 1), period_to=D(2026, 11, 30), paid=274000, charge=500000),), {}, "01.11–30.11: оплачено 274 000 сум из 500 000 сум", "01.11–30.11 — toʻlangan: 274 000 / 500 000 soʻm")   # 138
    check(uz, st.upcoming_line, (Seg(kind="period", period_from=D(2026, 11, 1), period_to=D(2026, 11, 30), paid=0, charge=500000),), {}, "01.11–30.11: к оплате 500 000 сум", "01.11–30.11 — toʻlanishi kerak: 500 000 soʻm")                       # 139
    check(uz, st.upcoming_line, (Seg(kind="package", period_from=D(2026, 9, 25), period_to=D(2026, 10, 21), paid=274000, charge=500000),), {}, "Пакет 25.09–21.10: оплачено 274 000 сум из 500 000 сум", "Paket 25.09–21.10 — toʻlangan: 274 000 / 500 000 soʻm")   # 140
    check(uz, st.upcoming_line, (Seg(kind="package", period_from=D(2026, 9, 25), period_to=D(2026, 10, 21), paid=0, charge=500000),), {}, "Пакет 25.09–21.10: к оплате 500 000 сум", "Paket 25.09–21.10 — toʻlanishi kerak: 500 000 soʻm")                     # 141
    check(uz, st.period_label, (D(2026, 10, 1), None), {}, "с 01.10.2026", "01.10.2026 dan boshlab")                                                                                        # 154
    check(uz, st.period_label, (None, D(2026, 11, 15)), {}, "по 15.11.2026", "15.11.2026 gacha")                                                                                           # 155
    check(uz, st.period_label, (D(2026, 10, 1), D(2026, 10, 31)), {}, "Октябрь 2026", "Oktabr 2026")
    check(uz, st.period_label, (None, None), {}, "Все месяцы", "Barcha oylar")


def test_row_152_the_name_of_a_period_in_the_money_rows(uz):
    pv = load(uz, "auth/payments_views.py")
    today = D(2026, 11, 20)
    s = lambda **k: Seg(**{**dict(kind="period", package_no=None, by_cell=True, period_start=D(2026, 9, 1), period_end=D(2026, 9, 30)), **k})      # noqa: E731
    check(uz, pv.period_label, (s(), today), {}, "Сентябрь", "Sentabr")
    check(uz, pv.period_label, (s(period_start=D(2025, 12, 1), period_end=D(2025, 12, 31)), today), {}, "Декабрь 2025", "Dekabr 2025")
    check(uz, pv.period_label, (s(), today), dict(advance=True), "Аванс на сентябрь", "sentabr uchun oldindan toʻlov")
    check(uz, pv.period_label, (s(by_cell=False, period_start=D(2026, 11, 15), period_end=D(2026, 12, 14)), today), dict(advance=True), "Аванс на 15.11–14.12", "15.11–14.12 uchun oldindan toʻlov")
    check(uz, pv.period_label, (s(kind="package", package_no=3), today), {}, "Пакет № 3", "Paket № 3")
    check(uz, pv.period_label, (s(kind="opening"), today), {}, "Долг на начало учёта", "Boshlangʻich qarz")
