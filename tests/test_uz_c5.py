"""UZ-С5 (server, no database): the words that the screens used to cut out of a sentence of the server now come apart, and the rest of the small things of the review of UZ-С4.

* ``immediate_captions``: the words over the big sum, ONE per line of ``immediate_lines``.  «Was = is»: for every case of the grid the caption equals what the screen used to cut out of the line
  (the expression of the old ``captionOf`` is written here by hand: ``^(.+?): [\\d\\s]+\\s?сум(?: \\(за [^)]*\\))?(.*)$``; a line of another shape stays whole).
* ``issued_title`` made of its two parts: the head and the cause; the Russian title is the one of before (the formula is written here by hand).
* ``NOBODY_CAME``, ``default_text``, ``text_of`` are made of their parts: the Russian text is byte for byte the old literal on every branch.
The Uzbek words of the captions are written by hand (the same words as the lines of ``test_uz_c2_money``)."""
import datetime as dt
import re

import pytest

from src.core.uz import phrases, phrases_money  # noqa: F401
from src.core.uz.registry import TWINS
from tests.test_uz_c1_core import uz  # noqa: F401  (fixture)
from tests.test_uz_c2_money import both, check, flat, load

pytestmark = pytest.mark.time_limit(240)
D = dt.date
NB = "\u00a0"
OLD_SENTENCE = re.compile(r"^(.+?): [\d\s]+\s?сум(?: \(за [^)]*\))?(.*)$")          # the expression of the screen before UZ-С5 (``enrol-bar.ts``)


def old_caption(line):
    match = OLD_SENTENCE.match(line.strip())
    return f"{match[1]}{match[2]}" if match else line.strip()


def test_the_caption_of_every_line_is_what_the_screen_used_to_cut_out_of_it():
    from src.auth import payments_texts as tx

    t = D(2026, 11, 20)
    n = 0
    for debt in (0, 300000):
        for due in (0, 231000):
            for until in (None, t, D(2026, 11, 21), D(2026, 11, 24), D(2026, 11, 19)):
                for today in (None, t):
                    for total in (False, True):
                        for dl, ul, tw in ((0, 0, None), (14, 14, D(2026, 11, 3)), (1, 21, D(2026, 11, 3))):
                            lines = tx.immediate_lines(debt, due, until, debt_lessons=dl, due_lessons=ul, term_was=tw, total=total, today=today)
                            captions = tx.immediate_captions(debt, due, until, term_was=tw, total=total, today=today)
                            assert captions == [old_caption(x) for x in lines] and len(captions) == len(lines), (lines, captions)
                            if len(lines) == 1:
                                assert "сум" not in captions[0] and "(за" not in captions[0] and ":" not in captions[0], captions
                            n += 1
    assert n == 240


def test_the_caption_of_the_samples_of_the_review():
    """The four cases of ``review-c4/out/immediate.json`` (Russian side)."""
    from src.auth import payments_texts as tx

    t = D(2026, 11, 20)
    assert tx.immediate_captions(0, 231000, D(2026, 11, 24), today=t) == ["К оплате до 24.11"]
    assert tx.immediate_captions(300000, 0, None, term_was=D(2026, 11, 3)) == ["Долг сразу · срок был 03.11"]
    assert tx.immediate_captions(0, 419000, D(2026, 11, 24), total=True, today=t) == ["Всего к оплате до 24.11"]
    two = tx.immediate_lines(300000, 231000, D(2026, 11, 24), term_was=D(2026, 11, 3), today=t)
    assert len(two) == 2 and tx.immediate_captions(300000, 231000, D(2026, 11, 24), term_was=D(2026, 11, 3), today=t) == two          # two lines: each is its own caption
    assert tx.immediate_captions(0, 0, None) == [] and tx.immediate_lines(0, 0, None) == []


def test_the_line_of_a_sum_in_term_is_made_of_its_caption():
    from src.auth import payments_texts as tx

    t = D(2026, 11, 20)
    for until in (None, t, D(2026, 11, 21), D(2026, 11, 24)):
        for total in (False, True):
            (caption,) = tx.immediate_captions(0, 300000, until, total=total, today=t)
            (line,) = tx.immediate_lines(0, 300000, until, due_lessons=14, total=total, today=t)
            assert line == f"{caption}: {tx.money(300000)} (за 14 уроков)"


def test_the_captions_in_uzbek_say_no_sum_and_no_lessons(uz):
    pt = load(uz, "auth/payments_texts.py")
    t = D(2026, 11, 20)
    check(uz, pt.immediate_captions, (0, 231000, D(2026, 11, 24)), dict(today=t), ["К оплате до 24.11"], ["24.11 gacha toʻlanishi kerak"])
    check(uz, pt.immediate_captions, (0, 231000, t), dict(today=t), ["К оплате сегодня"], ["Bugun toʻlanishi kerak"])
    check(uz, pt.immediate_captions, (0, 231000, D(2026, 11, 21)), dict(today=t), ["К оплате до завтра, 21.11"], ["Ertagacha (21.11) toʻlanishi kerak"])
    check(uz, pt.immediate_captions, (0, 231000, None), {}, ["К оплате"], ["Toʻlanishi kerak"])
    check(uz, pt.immediate_captions, (300000, 0, None), dict(term_was=D(2026, 11, 3)), ["Долг сразу · срок был 03.11"], ["Qoʻshilishi bilan qarz · muddati 03.11 edi"])
    check(uz, pt.immediate_captions, (300000, 0, None), {}, ["Долг сразу"], ["Qoʻshilishi bilan qarz"])
    check(uz, pt.immediate_captions, (0, 419000, D(2026, 11, 24)), dict(total=True, today=t), ["Всего к оплате до 24.11"], ["Jami 24.11 gacha toʻlanishi kerak"])
    check(uz, pt.immediate_captions, (900000, 0, None), dict(total=True), ["Всего долг сразу"], ["Qoʻshilishi bilan jami qarz"])
    check(uz, pt.immediate_captions, (300000, 231000, D(2026, 11, 24)), dict(term_was=D(2026, 11, 3), today=t),
          pt.immediate_lines(300000, 231000, D(2026, 11, 24), term_was=D(2026, 11, 3), today=t),
          ["Qarz 300 000 soʻm · muddati 03.11 edi", "24.11 gacha toʻlanishi kerak: 231 000 soʻm"])           # two lines: the caption is the line itself


def test_the_two_new_twins_are_registered_with_a_fingerprint():
    for name in ("payments_texts._due_only_caption", "payments_texts._debt_only_caption", "recalc_issued._issued_cause"):
        assert name in TWINS and phrases.fingerprint_of(name) == TWINS[name].fp


# ------------------------------------------------------------------------------------------------------------------------------ the title of the block of the debt, in two parts
def old_full_title(ri, total, students, now, later, common, refunds, moves):
    """The title before UZ-С5, written by hand: the head, then «: » and the money words, then «. » and the sentence of the pause when one day is common."""
    title = ri.issued_title(total, students)
    if later:
        title += f": {ri._outflow_words(refunds, moves)}" + (f". {ri.split_words(now, later, common)}" if common is not None else "")
    return title


def test_the_title_is_the_head_and_the_cause_the_russian_words_are_the_old_ones():
    from src.auth import recalc_issued as ri

    d1, d2, day = D(2026, 11, 12), D(2026, 11, 14), D(2026, 11, 21)
    n = 0
    for total, students in ((144000, 1), (500000, 3), (1000000, 21)):
        for now, later in ((total, 0), (0, total), (56000, total - 56000)):
            for common in (None, day):
                for refunds, moves in (([d1], []), ([d1, d2], []), ([], [d1]), ([d1], [d2])):
                    title = ri._issued_full_title(total, students, now, later, common, refunds, moves)
                    assert title == old_full_title(ri, total, students, now, later, common, refunds, moves)
                    head = ri.issued_title(total, students)
                    if later:
                        cause = ri._issued_cause(now, later, common, refunds, moves)
                        assert title == f"{head}: {cause}" and cause[0].islower()
                    else:
                        assert title == head
                    n += 1
    assert n == 72


def test_the_head_and_the_cause_in_uzbek(uz):
    ri = load(uz, "auth/recalc_issued.py")
    d1, day = D(2026, 11, 12), D(2026, 11, 21)
    check(uz, ri._issued_cause, (0, 144000, day, [d1], []), {}, "деньги уже возвращены (возврат 12.11). Сейчас — 0, с 21.11, когда кончится пауза, — 144 000 сум",
          "pul allaqachon qaytarilgan (12.11). Hozir — 0, pauza tugagach, 21.11 dan boshlab — 144 000 soʻm")
    check(uz, ri._issued_cause, (0, 200000, None, [d1], []), {}, "деньги уже возвращены (возврат 12.11)", "pul allaqachon qaytarilgan (12.11)")
    check(uz, ri._issued_full_title, (144000, 1, 0, 144000, day, [d1], []), {},
          "Появится долг 144 000 сум: деньги уже возвращены (возврат 12.11). Сейчас — 0, с 21.11, когда кончится пауза, — 144 000 сум",
          "Qarz paydo boʻladi: 144 000 soʻm — pul allaqachon qaytarilgan (12.11). Hozir — 0, pauza tugagach, 21.11 dan boshlab — 144 000 soʻm")        # the whole title is the same as before


# ------------------------------------------------------------------------------------------------------------------------------ one rule in one place
OLD_QUESTION = "Если завершить, урок будет считаться проведённым: он засчитывается ученикам (у учеников с пакетом из пакета спишется 1 урок) и войдёт в зарплату преподавателя. Если урока не было, нажмите «Урока не было»"
OLD_MESSAGE = "Никто не пришёл. Если завершить, урок будет считаться проведённым: он засчитывается ученикам (у учеников с пакетом из пакета спишется 1 урок) и войдёт в зарплату преподавателя"


def test_nobody_came_is_made_of_its_parts_and_says_the_old_words():
    from src.auth import ops_rules

    assert ops_rules.NOBODY_CAME_QUESTION == OLD_QUESTION
    assert ops_rules.ERROR_CATALOGUE["NOBODY_CAME"] == (409, OLD_MESSAGE) and ops_rules.NOBODY_CAME_MESSAGE == OLD_MESSAGE
    assert ops_rules.NOBODY_CAME_ASKED == f"Никто не пришёл. {OLD_QUESTION}"
    assert OLD_MESSAGE.endswith(ops_rules.NOBODY_CAME_CONSEQUENCE) and OLD_QUESTION.startswith(ops_rules.NOBODY_CAME_CONSEQUENCE)


def test_the_day_of_the_charge_is_made_of_its_reason_and_says_the_old_words_on_every_branch():
    from src.auth import billing_start as bs

    t, other, start = D(2026, 10, 21), D(2026, 10, 25), D(2026, 11, 2)
    # default_text: (today is the first lesson) / (a later first lesson) / (the start of the accounting) / (no lessons)
    cases = [
        ({"default_pay_from": t, "first_lesson": t, "today": t}, None, "Оплата с 21.10.2026 — сегодня у группы занятие"),
        ({"default_pay_from": other, "first_lesson": other, "today": t}, None, "Оплата с 25.10.2026 — ближайшее занятие группы"),
        ({"default_pay_from": start, "first_lesson": None, "today": t}, start, "Оплата с 02.11.2026 — начало учёта центра"),
        ({"default_pay_from": t, "first_lesson": None, "today": t}, None, "Оплата с 21.10.2026 — у группы нет занятий в ближайшие дни"),
        ({"default_pay_from": start, "first_lesson": None, "today": t}, D(2026, 11, 1), "Оплата с 02.11.2026 — у группы нет занятий в ближайшие дни"),
    ]
    for info, accounting_start, want in cases:
        assert bs.default_text(info, accounting_start) == want
        assert bs.default_text(info, accounting_start) == f"Оплата с {info['default_pay_from'].strftime('%d.%m.%Y')} — {bs.default_reason(info, accounting_start)}"
    # text_of: staff chose / no lesson / the first lesson of the group
    assert bs.text_of(D(2026, 10, 25), t, True, other) == "Оплата считается с 25.10.2026: так выбрал сотрудник"
    assert bs.text_of(D(2026, 10, 25), t, True, None) == "Оплата считается с 25.10.2026: так выбрал сотрудник"
    assert bs.text_of(D(2026, 10, 21), t, False, None) == "Оплата считается с 21.10.2026: у группы нет занятий в ближайшие дни"
    assert bs.text_of(D(2026, 10, 25), t, False, other) == "Оплата считается с 25.10.2026 — с первого занятия группы"
    for explicit in (True, False):
        for first in (None, other):
            assert bs.text_of(other, t, explicit, first).endswith(bs.reason_of(explicit, first))


def test_a_reason_of_a_price_asks_for_the_reason():
    from src.auth import pricing

    for call in (lambda: pricing.check_correction_reason("ab"), lambda: pricing.check_override_input(100000, "ab")):
        with pytest.raises(pricing.PriceInvalid) as caught:
            call()
        assert caught.value.detail["code"] == "REASON_REQUIRED" and caught.value.detail["reasonAsked"] is True, caught.value.detail
