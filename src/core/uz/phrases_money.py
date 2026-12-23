"""Twins of the student money: payments, income, statement, recalculations, leaving, the mode of a centre (UZ-С2): the same rules as ``phrases.py`` (the mechanism, the helpers and the words of the money and the dates live there).

Words: ``artifacts/uz-translate/server/edit/twins_s1a.md, twins_s1b.md`` (read twice; the Uzbek text of a row is taken from there as it is).
"""
from __future__ import annotations

from src.core.uz.phrases import uz_twin  # noqa: F401

import re
from datetime import timedelta
from typing import Optional

from src.core.text import cap_first, low_first
from src.core.uz.runtime import Refuse
from src.core.uz.phrases import money as say_money          # for a twin whose parameter is called ``money`` too: the names of the parameters are the names of the function
from src.core.uz.phrases import MONTHS, MONTHS_SHORT, NBSP, cover, ddmm, day_, money, num, short_span, span, ta_dars, year_month, u  # noqa: F401

# ------------------------------------------------------------------------------------------------------------------------------ helpers of the money part (twins_s1b «Помощники» rows 5-6)


def share(part, total, unit: str) -> str:
    """«13 ta darsdan 7 tasi» / «31 kundan 11 kuni» (rows 5-6): the whole first, then the part."""
    return f"{total} ta darsdan {part} tasi" if unit == "lessons" else f"{total} kundan {part} kuni"


def month_cap(day) -> str:
    return cap_first(MONTHS[day.month - 1])


def _group(name: str) -> str:
    return f"«{u(name, data=True)}»"


# ------------------------------------------------------------------------------------------------------------------------------ payments_texts: the lines of the adding (rows 78-90)


def _until_uz(due_until, today) -> str:
    if not due_until:
        return ""
    if today is not None and due_until == today:
        return "bugun"
    if today is not None and (due_until - today).days == 1:
        return f"ertagacha ({ddmm(due_until)})"
    return f"{ddmm(due_until)} gacha"


def _lessons_tail_uz(lessons) -> str:
    return f" ({ta_dars(lessons)} uchun)" if lessons else ""


def _was_uz(term_was) -> str:
    return f" · muddati {ddmm(term_was)} edi" if term_was else ""


@uz_twin("payments_texts._debt_part_line", fp="0c9cfe7e980f")
def _debt_part_line(total, debt, term_was):
    return f"{'Jami qarz' if total else 'Qarz'} {money(debt)}{_was_uz(term_was)}"


def _due_head(total, due_until, today) -> str:
    words = _until_uz(due_until, today)
    head = (words + " " if words else "") + "toʻlanishi kerak"
    return "Jami " + head if total else cap_first(head)


@uz_twin("payments_texts._due_part_line", fp="d44717084879")
def _due_part_line(total, due, due_until, today):
    return f"{_due_head(total, due_until, today)}: {money(due)}"


def _debt_only_head_uz(total) -> str:
    return "Qoʻshilishi bilan jami qarz" if total else "Qoʻshilishi bilan qarz"


@uz_twin("payments_texts._debt_only_caption", fp="02a3d46e1b24")
def _debt_only_caption(total, term_was):
    return f"{_debt_only_head_uz(total)}{_was_uz(term_was)}"


@uz_twin("payments_texts._debt_only_line", fp="b8a19c434ec0")
def _debt_only_line(total, debt, lessons, term_was):
    return f"{_debt_only_head_uz(total)}: {money(debt)}{_lessons_tail_uz(lessons)}{_was_uz(term_was)}"


@uz_twin("payments_texts._due_only_caption", fp="83f0c3097e65")
def _due_only_caption(total, due_until, today):
    return _due_head(total, due_until, today)


@uz_twin("payments_texts._due_only_line", fp="79042cf7b5c3")
def _due_only_line(total, due, due_until, today, lessons):
    return f"{_due_only_caption(total, due_until, today)}: {money(due)}{_lessons_tail_uz(lessons)}"


@uz_twin("payments_texts._impact_to_due_text", fp="e4cc8cde4c60")
def _impact_to_due_text(count):
    return f"{count} ta oʻquvchi qarzdorlardan «Toʻlanishi kerak» holatiga oʻtadi"


@uz_twin("payments_texts._impact_to_debt_text", fp="36f9988e1d05")
def _impact_to_debt_text(count):
    return f"{count} ta oʻquvchi qarzdor boʻladi"


@uz_twin("payments_texts._second_group_text", fp="53802ee9a44a")
def _second_group_text(group_name, where):
    holder = "boshqa guruhda" if where == "другой группе" else f"{u(where, data=True)} guruhida"      # the Russian words «другой группе» are a constant of the code (leave_effects.second_groups)
    return f"{_group(group_name)} guruhidagi bugungi dars uchun toʻlov olinmaydi: bu kun {holder} toʻlangan"


# ------------------------------------------------------------------------------------------------------------------------------ payments_texts: the days of a period, the till, the transfer (rows 124, 127-129, 156-171)


@uz_twin("payments_texts.days_text", fp="8f913df5bbb4")
def _days_text(*, basis, billable_days, period_days, first_day=None, lessons_in_part=None, lessons_in_period=None):
    if basis == "lessons" and lessons_in_part is not None and lessons_in_period is not None:
        since = f"{ddmm(first_day)} dan boshlab " if first_day is not None else ""
        return f"{since}({share(lessons_in_part, lessons_in_period, 'lessons')})"
    if basis == "days":
        return share(billable_days, period_days, "days")
    return None


@uz_twin("payments_texts.cash_parts_text", fp="a9d3e7710d1f")
def _cash_parts_text(received, refunded, cancelled, corrected=0):
    if not (refunded or cancelled or corrected):
        return ""
    parts = [f"{word}: {money(amount)}" for amount, word in ((received, "qabul qilindi"), (refunded, "qaytarildi"), (cancelled, "bekor qilindi")) if amount]
    if corrected:
        parts.append(f"tuzatildi: {'+' if corrected > 0 else chr(0x2212)}{money(abs(corrected))}")
    return " (" + ", ".join(parts) + ")"


@uz_twin("payments_texts.transfer_balance_text", fp="15f720d6af14")
def _transfer_balance_text(*, carried, charged_now, advance, debt, group_name=None):
    where = f"{_group(group_name)} guruhiga" if group_name else "shu guruhga"
    head = f"Oʻquvchining puli — {money(carried)} — {where} oʻtadi"
    if charged_now:
        head += f": {money(charged_now)} darhol oyning qolgan qismiga ketadi"
    parts = [head]
    if debt:
        parts.append(f"toʻlanmay qoladi: {money(debt)}")
    if advance:
        parts.append(f"oldindan toʻlov qoladi: {money(advance)}")
    return "; ".join(parts)


@uz_twin("payments_texts.transfer_new_group_text", fp="1d3e6c6ad3b3")
def _transfer_new_group_text(group_name, first_day, charge, due, period=None):
    since = f"davrning qolgan qismi ({ddmm(period[0])}–{ddmm(period[1])}) uchun" if period else f"{ddmm(first_day)} dan boshlab"
    return f"{_group(group_name)} guruhida {since} hisoblanadi: {num(charge)}, " + (f"toʻlanishi kerak: {num(due)}" if due else "oldingi guruhdan oʻtgan pul bilan toʻlangan")


def _part_words_uz(e) -> Optional[str]:
    if e.lessons_in_part is not None and e.lessons_in_period:
        return share(e.lessons_in_part, e.lessons_in_period, "lessons")
    if e.days_in_part is not None and e.days_in_period:
        return share(e.days_in_part, e.days_in_period, "days")
    return None


@uz_twin("payments_texts._kept_words", fp="b14d2581104f")
def _kept_words(e):
    words = _part_words_uz(e)
    if e.part_amount == e.kept_amount or (e.part_amount is None and not e.kept_amount):
        return (f"{words} uchun " if words else "") + f"hisoblangan: {num(e.kept_amount)}"
    items = []
    if e.part_amount:
        items.append(f"{words} uchun — {num(e.part_amount)}" if words else f"joriy davr — {num(e.part_amount)}")
    if e.past_amount:
        items.append(f"oldingi davrlar {num(e.past_amount)}")
    if e.recalc_amount:
        items.append(f"qayta hisob-kitob −{num(e.recalc_amount)}")
    if e.forgiven_amount:
        items.append(f"kechirilgan qarz −{num(e.forgiven_amount)}")
    return f"ushlab qolingan {num(e.kept_amount)}: " + ", ".join(items)


@uz_twin("payments_texts.transfer_in_sub", fp="a9d5febf1a8b")
def _transfer_in_sub(e):
    parts = [f"toʻlangan: {num(e.paid_amount)}", _kept_words(e)]
    if e.carried_amount > 0:
        parts.append(f"kelgan pul {num(e.carried_amount)}")
    if e.debt_amount > 0:
        parts.append(f"oldingi guruhda qoldi: qarz {num(e.debt_amount)}")
    return " · ".join(parts)


@uz_twin("payments_texts.cut_period_sub", fp="37edfda166e4")
def _cut_period_sub(*, lessons_in_part, lessons_in_period, days_in_part, days_in_period, price):
    shared = share(lessons_in_part, lessons_in_period, "lessons") if lessons_in_part is not None and lessons_in_period else share(days_in_part, days_in_period, "days")
    return f"{shared} uchun" + (f" · davr narxi {num(price)}" if price else "")


# ------------------------------------------------------------------------------------------------------------------------------ payments_texts: the other groups, the refusals (rows 172-185, 215-216)


def _ed(done: bool, now: str, past: str) -> str:
    return past if done else now


@uz_twin("payments_texts._debt_fell_text", fp="026314e71f4d")
def _debt_fell_text(g, done):
    head = f"{_group(g['group_name'])} guruhida toʻlanmagan summa {money(g['debt_fell'])}ga {_ed(done, 'kamayadi', 'kamaydi')}"
    return head + (f" — {money(g['debt'])} {_ed(done, 'qoladi', 'qoldi')}" if g["debt"] else f": qarz {_ed(done, 'qolmaydi', 'qolmadi')}")


@uz_twin("payments_texts._advance_grew_text", fp="20ae46821723")
def _advance_grew_text(g, done):
    return f"{_group(g['group_name'])} guruhida oldindan toʻlov {money(g['advance_grew'])}ga {_ed(done, 'oshadi', 'oshdi')} — jami {money(g['advance'])} {_ed(done, 'boʻladi', 'boʻldi')}"


@uz_twin("payments_texts._new_debt_text", fp="4045acec88e8")
def _new_debt_text(debt, done):
    amount, total = int(debt["amount"]), int(debt["total"])
    name = _group(debt["group_name"])
    if amount == total:
        return f"{name} guruhida toʻlanmagan summa {_ed(done, 'paydo boʻladi', 'paydo boʻldi')}: {money(amount)}"
    return f"{name} guruhida toʻlanmagan summa {money(amount)}ga {_ed(done, 'oshadi', 'oshdi')} — jami {money(total)} {_ed(done, 'boʻladi', 'boʻldi')}"


@uz_twin("payments_texts._advance_drop_text", fp="4853a3e4a34f")
def _advance_drop_text(drop, done):
    amount, total = int(drop["amount"]), int(drop["total"])
    name = _group(drop["group_name"])
    if total == 0:
        return f"{name} guruhida oldindan toʻlov qolmadi ({money(amount)} edi)" if done else f"{name} guruhida oldindan toʻlov qolmaydi (hozir {money(amount)})"
    return f"{name} guruhida oldindan toʻlov {money(amount)}ga {_ed(done, 'kamayadi', 'kamaydi')} — {money(total)} {_ed(done, 'qoladi', 'qoldi')}"


@uz_twin("payments_texts.refund_later_refusal", fp="61e2aae271f7", numbers="words")      # the table says the date twice in Uzbek («undan keyin, 12.11 kuni … 12.11 yoki …»)
def _refund_later_refusal(amount, is_refund, on):
    fact = f"{ddmm(on)} kuni, " + ("pul qaytarilgan" if is_refund else "oʻquvchi boshqa guruhga oʻtkazilgan") + f" — {ddmm(on)} yoki undan keyingi sanani tanlang"
    if amount:
        return f"Bu sanada koʻpi bilan {money(amount)} qaytarish mumkin: undan keyin, {fact}"
    return f"Bu sanadan keyin, {fact}"


@uz_twin("payments_texts.backdate_owner_only_text", fp="de4ed0cd01dd")
def _backdate_owner_only_text(days, changing):
    return f"{days} kundan eski yozuvni faqat markaz egasi {'oʻzgartiradi' if changing else 'kiritadi'}"


@uz_twin("payments_texts.accounting_start_saved_text", fp="d1d2abb4d704")
def _accounting_start_saved_text(month, bound, *, earlier):
    return f"{month_cap(month)} uchun oylik allaqachon saqlangan — toʻlovlar hisobining boshlanishini {ddmm(bound)} dan {'oldin' if earlier else 'keyin'} qilib boʻlmaydi"

# ------------------------------------------------------------------------------------------------------------------------------ payments_income: the labels of a period, the sentence under the cards (rows 93-126)


def _ddmm_span(first, last) -> str:
    year = first.year != last.year
    f = first.strftime("%d.%m.%Y" if year else "%d.%m")
    return f"{f}–{last.strftime('%d.%m.%Y' if year else '%d.%m')}"


def _month_name(day, today) -> str:
    return MONTHS[day.month - 1] if day.year == today.year else f"{day.year}-yil {MONTHS[day.month - 1]}"


@uz_twin("payments_income._label", fp="59dbec507b70")
def _income_label(kind, first, last, today, partial=False):
    if partial:
        return span(first, last)
    if kind == "day":
        if first == today:
            return "bugun"
        if (today - first).days == 1:
            return "kecha"
        return day_(first)
    if kind == "week":
        return f"{span(first, last)} haftasi"
    if kind == "month":
        return _month_name(first, today)
    return f"{_ddmm_span(first, last)} davri"


_WEEKDAYS_UZ = ("du", "se", "cho", "pa", "ju", "sha", "ya")


def _lead_uz(p, today) -> str:
    if p.kind == "day" and p.first == today:
        return "Bugun"
    if p.kind == "day" and (today - p.first).days == 1:
        return "Kecha"
    if p.kind == "week" and p.in_progress:
        first, last = _WEEKDAYS_UZ[p.first.isoweekday() - 1], _WEEKDAYS_UZ[today.isoweekday() - 1]
        return "Shu haftada (" + (first if first == last else f"{first}–{last}") + ")"
    if p.kind == "week":
        return f"{span(p.first, p.last)} haftasida"
    if p.kind == "month" and p.in_progress:
        return f"{cap_first(MONTHS[p.first.month - 1])}da ({today.day}-sanagacha)"
    if p.kind == "day":
        return f"{day_(p.first)} kuni"
    if p.kind == "month":
        return cap_first(_month_name(p.first, today)) + "da" if p.first.year == today.year else f"{_month_name(p.first, today)}da"
    return f"{_ddmm_span(p.first, p.last)} davrida"


@uz_twin("payments_income._lead", fp="66d147e7f7bc")
def _income_lead(p, today):
    return _lead_uz(p, today)


def _month_end(day):
    import calendar
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _prev_forms(cur, prev, today):
    """«sentabrda» / «sentabrdagidan» / «sentabrdagi bilan» (rows 108-115): the place, the comparison «than», the comparison «as»."""
    if cur.kind == "day":
        if (today - prev.first).days == 1:
            return "kecha", "kechagidan", "kechagi bilan"
        return f"{day_(prev.first)} kuni", f"{day_(prev.first)}dagidan", f"{day_(prev.first)}dagi bilan"
    if cur.in_progress and cur.kind == "week":
        base = "oʻtgan haftaning xuddi shu kunlari"
    elif cur.in_progress and cur.kind == "month":
        base = f"{MONTHS[prev.first.month - 1]}ning xuddi shu kunlari"
    elif cur.kind != "custom" and (cur.in_progress or (cur.kind == "month" and prev.last != _month_end(prev.first))):
        base = span(prev.first, prev.last)
    elif cur.kind == "week":
        base = "oldingi hafta"
    elif cur.kind == "month":
        base = MONTHS[prev.first.month - 1]
    else:
        base = f"oldingi {prev.days} kun"
    return base + "da", base + "dagidan", base + "dagi bilan"


@uz_twin("payments_income._summary_text", fp="b91215bd6aba")
def _income_summary_text(cur, prev, today, received, previous_received, collected_pct):
    lead = _lead_uz(cur, today)
    where, than, same = _prev_forms(cur, prev, today)
    if received <= 0:
        text = f"{lead} toʻlovlar boʻlmagan"
        text += f"; {where} {money(previous_received)} tushgan." if previous_received > 0 else "."
    elif previous_received <= 0:
        text = f"{lead} {money(received)} tushdi."
    else:
        raw = (received - previous_received) * 100
        pct = (-1 if raw < 0 else 1) * ((abs(raw) * 2 + previous_received) // (2 * previous_received))
        if received == previous_received:
            diff = f"{same} bir xil"
        elif pct == 0:
            diff = f"{same} deyarli bir xil"
        else:
            diff = f"{than} {abs(pct)}% {'koʻp' if pct > 0 else 'kam'}"
        text = f"{lead} {money(received)} tushdi — {diff}."
    if collected_pct is not None:
        text += f" Oy uchun oʻqish haqidan yigʻilgan: {collected_pct}%."
    return text


@uz_twin("payments_income._previous_label", fp="73d3c287d2e4")
def _income_previous_label(cur, prev, today):
    if cur.kind == "day":
        return "kecha" if (today - prev.first).days == 1 else short_span(prev.first, prev.last)
    if cur.in_progress and cur.kind == "week":
        return "oʻtgan haftaning xuddi shu kunlari"
    if cur.in_progress and cur.kind == "month":
        return f"{MONTHS[prev.first.month - 1]}ning xuddi shu kunlari"
    if cur.kind == "week" and not cur.in_progress:
        import datetime as _dt
        this_monday = today - _dt.timedelta(days=today.isoweekday() - 1)
        if prev.first == this_monday - _dt.timedelta(days=7):
            return "oʻtgan hafta"
    if cur.kind == "month" and prev.last == _month_end(prev.first) and prev.first.day == 1:
        return _month_name(prev.first, today)
    return short_span(prev.first, prev.last)


def _dative_uz(cur, prev, today):
    """``(the words, the dates in brackets)`` of «к сентябрю» (rows 116-123): the percent of the delta line stands between the two."""
    if cur.in_progress and cur.kind == "week":
        return "oʻtgan haftaning xuddi shu kunlariga nisbatan", f"({short_span(prev.first, prev.last)})"
    if cur.kind == "day":
        return ("kechagi kunga nisbatan" if (today - prev.first).days == 1 else f"{day_(prev.first)}ga nisbatan"), ""
    if cur.kind != "custom" and (cur.in_progress or (cur.kind == "month" and prev.last != _month_end(prev.first))):
        return f"{span(prev.first, prev.last)}ga nisbatan", ""
    if cur.kind == "week":
        return "oʻtgan haftaga nisbatan", ""
    if cur.kind == "month":
        return f"{MONTHS[prev.first.month - 1]}ga nisbatan", ""
    return "oldingi davrga nisbatan", ""


@uz_twin("payments_income._previous_hint", fp="36439e60ade2")
def _income_previous_hint(cur, prev, today):
    if not (cur.in_progress and cur.kind == "week") and cur.kind not in ("day", "custom") and (cur.in_progress or (cur.kind == "month" and prev.last != _month_end(prev.first))):
        return span(prev.first, prev.last)          # the Russian hint «1–21 сентября» is also the label of that period: ONE Uzbek text (two_translations), the table's «…ga nisbatan» stays in the delta line
    if cur.kind == "day" and (today - prev.first).days != 1:
        return day_(prev.first)                       # «19 октября»: the hint is also the label of that day (see above)
    words, dates = _dative_uz(cur, prev, today)
    return f"{words} {dates}".strip()


@uz_twin("payments_income._delta_line", fp="e543c8d9202e")
def _income_delta_line(cur, prev, today, pct):
    words, dates = _dative_uz(cur, prev, today)
    return f"{words} {abs(pct)}%" + (f" {dates}" if dates else "")


def _cash_label_uz(day, today) -> str:
    return "Kassadagi bugungi naqd pul" if day == today else f"Kassadagi {day_(day)} kungi naqd pul"


@uz_twin("payments_income._cash_label", fp="27ec2effd482")
def _income_cash_label(day, today):
    return _cash_label_uz(day, today)


@uz_twin("payments_income._cash_text", fp="5a29b9bd0955")
def _income_cash_text(day, today, expected, received, refunded, cancelled, corrected):
    return f"{_cash_label_uz(day, today)}: {money(expected)}" + _cash_parts_text(received, refunded, cancelled, corrected)


@uz_twin("payments_income._cash_scope_text", fp="962475c08679")
def _income_cash_scope_text(day, today):
    return "markaz kassasida " + ("bugun" if day == today else f"{day_(day)} kuni") + " (barcha guruhlar)"


# ------------------------------------------------------------------------------------------------------------------------------ the statement: the title and the line of a charge, the period of the title block (rows 130-141, 154-155, 152)


def _days_parts(days_text: str):
    """The numbers of the Russian ``days_text`` (``с 16.10 (7 уроков из 13)`` / ``(7 уроков из 13)`` / ``11 дней из 31``): ``(since, share)``; the Uzbek share is built from them, the Uzbek string is not cut."""
    m = re.match(r"^(?:с (\d\d\.\d\d) )?\((\d+) \S+ из (\d+)\)$", days_text.strip())
    if m:
        return m.group(1), share(m.group(2), m.group(3), "lessons")
    m = re.match(r"^(\d+) \S+ из (\d+)$", days_text.strip())
    if m:
        return None, share(m.group(1), m.group(2), "days")
    raise Refuse("a days_text of an unknown shape")


def _is_calendar_month(start, end) -> bool:
    return (start.year, start.month) == (end.year, end.month) and (start.day == 1 or end == _month_end(start))


def _statement_month_title(key: str) -> str:
    return f"{cap_first(MONTHS[int(key[5:7]) - 1])} {key[:4]}"


@uz_twin("payments_statement_texts.month_title", fp="00908fba7f86")
def _statement_month_title_twin(key):
    return _statement_month_title(key)


@uz_twin("payments_statement_texts._charge_title", fp="c03a9d69cae2")
def _charge_title(kind, basis, days_text, lessons, period_from, period_to):
    if days_text:
        since, shared = _days_parts(days_text)
        part = f"{since} dan boshlab, {shared}" if since else shared
    elif kind == "package" and lessons:
        part = share(lessons[0], lessons[1], "lessons")
    else:
        part = ""
    span_ = f"{ddmm(period_from)}–{ddmm(period_to)}"
    if kind == "package":
        return f"Darslar paketi {span_}{f' ({part})' if part else ''}"
    if _is_calendar_month(period_from, period_to):
        key = f"{period_from.year:04d}-{period_from.month:02d}"
        partial = bool(days_text) or basis in ("lessons", "days")
        words = part or f"{ddmm(period_from)} dan boshlab"
        return f"{_statement_month_title(key)} — toʻliq boʻlmagan oy ({words})" if partial else _statement_month_title(key)
    return f"Davr {span_}{f' ({part})' if part else ''}"


@uz_twin("payments_statement_texts._charge_sub", fp="07873a8f3050")
def _charge_sub(kind, price, source):
    if price is None:
        return "narx belgilanmagan"
    if price == 0:
        return "bepul"
    word = {"override": "individual narx", "group": "guruh narxi"}.get(source, "narx belgilanmagan")
    return f"narx: {'paket uchun' if kind == 'package' else 'oyiga'} {money(price)} · {word}"


@uz_twin("payments_statement_texts._upcoming_line_of", fp="307a9cab23c9")
def _upcoming_line_of(kind, period_from, period_to, paid, charge):
    span_ = f"{ddmm(period_from)}–{ddmm(period_to)}"
    period = f"Paket {span_}" if kind == "package" else span_
    return f"{period} — " + (f"toʻlangan: {num(paid)} / {money(charge)}" if paid > 0 else f"toʻlanishi kerak: {money(charge)}")


@uz_twin("payments_statement_texts.period_label", fp="1f4c88fc2594")
def _statement_period_label(date_from, date_to):
    if date_from and date_to and date_from.day == 1 and date_to == _month_end(date_from) and (date_from.year, date_from.month) == (date_to.year, date_to.month):
        return _statement_month_title(f"{date_from.year:04d}-{date_from.month:02d}")
    if date_from and date_to:
        return f"{date_from.strftime('%d.%m.%Y')}–{date_to.strftime('%d.%m.%Y')}"
    if date_from:
        return f"{date_from.strftime('%d.%m.%Y')} dan boshlab"
    if date_to:
        return f"{date_to.strftime('%d.%m.%Y')} gacha"
    return "Barcha oylar"


@uz_twin("payments_views._period_name_of", fp="c9a8d8ac9e1e")
def _period_name_of(kind, package_no, first, last, by_cell, today, advance):
    import datetime as _dt
    if kind == "opening":
        return "Boshlangʻich qarz"
    if kind == "series":
        return "Yangi darslar uchun oldindan toʻlov" if advance else "Yangi darslar"
    if kind == "package":
        return "Oldindan toʻlov: keyingi paket darslari" if advance else f"Paket № {package_no}" if package_no is not None else "Paket"
    if by_cell and first.day == 1 and (last + _dt.timedelta(days=1)).day == 1 and (first.year, first.month) == (last.year, last.month):
        name = MONTHS[first.month - 1] + (f" {first.year}" if first.year != today.year else "")
        return f"{name} uchun oldindan toʻlov" if advance else cap_first(name)
    name = ddmm(first) if first == last else f"{ddmm(first)}–{ddmm(last)}"
    return f"{name} uchun oldindan toʻlov" if advance else name

# ------------------------------------------------------------------------------------------------------------------------------ the sentence of the effects of an action (money_effects, money_whatif, recalc_issued)


def _signed_uz(n) -> str:
    return ("+" if n > 0 else "−" if n < 0 else "") + num(abs(int(n))) + NBSP + "soʻm"


@uz_twin("money_effects.text_of", fp="9efc244e0890")
def _effects_text_of(students, payroll, *, done, closed_blocks=False, action_month=None):
    parts = []
    gave = sum(1 for s in students if s["delta"] > 0)
    took = sum(1 for s in students if s["delta"] < 0)
    if took:
        parts.append(f"paketdan 1 ta dars {'yechildi' if done else 'yechiladi'} ({took} ta oʻquvchida)")
    if gave:
        parts.append(f"paketga 1 ta dars {'qaytarildi' if done else 'qaytadi'} ({gave} ta oʻquvchida)")
    for line in payroll:
        y, m = int(line["month"][:4]), int(line["month"][5:7])
        title = f"{y}-yil {MONTHS[m - 1]}"
        closed = line["state"] == "closed"
        note = " (oy yopilgan: avval uni qayta oching)" if closed and closed_blocks and not done else (" (oy yopilgan)" if closed else "")
        verb = "oʻzgardi" if done else "oʻzgaradi"
        if "changedBy" in line:
            who = f" ({u(line['teacherName'], data=True)})" if line.get("teacherName") else ""
            tail = f"{_signed_uz(line['changedBy'])}ga {verb}"
            if line["driftAfter"] != line["changedBy"]:
                tail += " (yana saqlangan summaga teng)" if line["driftAfter"] == 0 else f" (saqlangan summaga nisbatan: {_signed_uz(line['driftAfter'])})"
            cause = ""
            if action_month and line["month"] != action_month and line["changedBy"]:
                cause = " — qayta hisob-kitob shu oy uchun oʻquvchilarning toʻlanmagan summasini kamaytiradi" if line["changedBy"] > 0 else " — shu oy uchun oʻquvchilarda yana toʻlanmagan summa paydo boʻladi"
            if done and line["driftAfter"] != 0:
                parts.append(f"{title} uchun oylik{who} {tail}{cause}{',' if cause else ' —'} " + ("oy yopilgan, " if closed else "") + "yangi summani saqlang")
            else:
                parts.append(f"{title} uchun oylik{who} {tail}{note}{cause}")
        else:
            parts.append(f"{title} uchun oylik {verb}{note}")
    text = "; ".join(parts)
    return cap_first(text) if text else ""


def _cover_word_uz(kind) -> str:
    return {"forgiven": "qaysi kungacha qarz kechirilgan", "recalc": "qaysi kungacha toʻlov kerak emas"}.get(kind or "", "qaysi kungacha toʻlangan")


def _day_or_dash(day) -> str:
    return ddmm(day) if day else "—"             # a student who never paid: «— → 24.10»


@uz_twin("money_whatif.sentence", fp="8e5803409775")
def _whatif_sentence(name, before, after, *, on=None, next_period=None):
    parts = []
    if before["debt"] != after["debt"]:
        parts.append(f"toʻlanmagan summa {money(before['debt'])} → {money(after['debt'])}")
    if before["advance"] != after["advance"]:
        parts.append(f"oldindan toʻlov {money(before['advance'])} → {money(after['advance'])}")
    if before["paid_until"] != after["paid_until"] and not after.get("package"):
        parts.append(f"{_cover_word_uz(after.get('covered_by') or before.get('covered_by'))}: {_day_or_dash(before['paid_until'])} → {_day_or_dash(after['paid_until'])}")
    lb, la = before["lessons"], after["lessons"]
    if after.get("package") and not before.get("package") and la is not None:
        parts.append(f"qolgan darslar: {la['left']}")
    elif lb is not None and la is not None:
        if lb["covered"] != la["covered"]:
            parts.append(f"toʻlangan darslar {lb['covered']} → {la['covered']}")
        if lb["left"] != la["left"]:
            parts.append(f"qolgan darslar {lb['left']} → {la['left']}")
    if next_period:
        if next_period.get("package"):
            parts.append(f"keyingi paket: {num(next_period['amount_before'])} → {money(next_period['amount_after'])} (≈ {ddmm(next_period['period_from'])} dan)")
        else:
            sign = "+" if next_period["difference"] > 0 else "−"
            parts.append(f"keyingi davr {ddmm(next_period['period_from'])} dan: {num(next_period['amount_before'])} → {money(next_period['amount_after'])} ({sign}{num(abs(next_period['difference']))})")
    head = f"{u(name, data=True)} ({ddmm(on)} holatiga)" if on else u(name, data=True)
    return f"{head}: " + "; ".join(parts) if parts else f"{head}: pul oʻzgarmaydi"


@uz_twin("money_whatif.summary_text", fp="54dbb9f6cb4f")
def _whatif_summary_text(count, debt_delta, advance_delta, days_lost, lessons_lost=0, next_count=0, next_delta=0):
    if not count:
        return "Oʻquvchilarning puli oʻzgarmaydi"
    bits = []
    if debt_delta:
        bits.append(f"toʻlanmagan summa {money(debt_delta)}ga oshadi")
    if advance_delta:
        bits.append(f"oldindan toʻlov {money(-advance_delta)}ga kamayadi")
    if days_lost:
        bits.append(f"toʻlangan kunlar {days_lost} taga kamayadi")
    if lessons_lost:
        bits.append(f"toʻlangan darslar {lessons_lost} taga kamayadi")
    if next_count:
        bits.append(f"keyingi davr yoki paket {money(abs(next_delta))}ga {'qimmatroq' if next_delta > 0 else 'arzonroq'} — {next_count} ta oʻquvchida")
    return f"{count} ta oʻquvchida oʻzgaradi" + (": " + ", ".join(bits) if bits else "")


@uz_twin("recalc_issued.issued_title", fp="837b297186a9")
def _issued_title(total, students):
    return f"Qarz paydo boʻladi: {money(total)}" + (f" ({students} ta oʻquvchi)" if students > 1 else "")


def _outflow_uz(refunds, moves) -> str:
    r = f"qaytarilgan ({', '.join(ddmm(d) for d in refunds)})" if refunds else ""
    m = f"boshqa guruhga oʻtkazilgan ({', '.join(ddmm(d) for d in moves)})" if moves else ""
    return "pul allaqachon " + (f"{r} va {m}" if r and m else r or m)


@uz_twin("recalc_issued._outflow_words", fp="50a4e00af0d9")
def _outflow_words(refunds, moves):
    return _outflow_uz(refunds, moves)


@uz_twin("recalc_issued.split_words", fp="f9c5108f1ea0")
def _split_words(now, later, day):
    first = "0" if not now else money(now)
    return f"Hozir — {first}, pauza tugagach, {ddmm(day)} dan boshlab — {money(later)}" if day is not None else f"Hozir — {first}, keyinroq — {money(later)}"


@uz_twin("recalc_issued._issued_cause", fp="2586979293c2")
def _issued_cause(total_now, total_later, common, refunds, moves):
    return _outflow_uz(refunds, moves) + (f". {_split_words(total_now, total_later, common)}" if common is not None else "")


@uz_twin("recalc_issued._issued_full_title", fp="ea617e03430a")
def _issued_full_title(total, students, total_now, total_later, common, refunds, moves):
    title = _issued_title(total, students)
    if total_later:
        title += f" — {_issued_cause(total_now, total_later, common, refunds, moves)}"
    return title


@uz_twin("recalc_issued.reason_text", fp="821a577bc70a")
def _reason_text(kind, day, to_name):
    when = f"{day.day:02d}.{day.month:02d}"
    if kind == "refund":
        return f"{when} kuni qaytarilgan pul oʻzgarishdan keyin qaytarish mumkin boʻlgan summadan koʻp"
    return f"{when} kuni «{u(to_name, data=True)}» guruhiga oʻtgan pul oʻzgarishdan keyin oʻtishi mumkin boʻlgan summadan koʻp"


# ------------------------------------------------------------------------------------------------------------------------------ leaving: the balances, the sum «к оплате», the lines of the recalculation, the blockers of the cancel (twins_s1a)


@uz_twin("start_day_common.sum_title", fp="73fe57fd605b")
def _sum_title(month):
    return f"{cap_first(MONTHS[month.month - 1])} uchun summa:"


@uz_twin("payroll_export.basis_caption", fp="e48019b7ff1c")
def _basis_caption(words):
    return "Hisoblash asosi: " + " / ".join(u(w) for w in dict.fromkeys(words))


@uz_twin("leave_effects._balance_text", fp="755b40fb9947")
def _balance_text(name, kind, amount, money, due_until, left_on, same_group):
    sum_text = f" {say_money(amount)}" if money else ""
    if kind == "due":
        what = f"toʻlanishi kerak:{sum_text}" + (f" {ddmm(due_until)} gacha" if money and due_until else "") if money else "toʻlanishi kerak boʻlgan summa qolgan"
    else:
        what = f"{'qarz' if kind == 'debt' else 'oldindan toʻlov'}{sum_text} qolgan"
    dmy = left_on.strftime("%d.%m.%Y") if left_on else ""
    if same_group:
        return f"Bu guruhda avval ham boʻlgan{f', ketgan: {dmy}' if left_on else ''} — {what}"
    return f"«{u(name, data=True)}» guruhi{f' (ketgan: {dmy})' if left_on else ''} — {what}. Tafsilotlar guruh koʻchirmasida"


@uz_twin("leave_effects._due_stays_text", fp="f59f067c0547")
def _due_stays_text(group_name, money, done, named_due, due_until):
    if money:
        until = f" {ddmm(due_until)} gacha" if due_until else ""
        return f"Oʻquvchida toʻlanishi kerak boʻlgan summa qoldi: {say_money(named_due)}{until}" if done else f"Toʻlanishi kerak boʻlib qoladi: {say_money(named_due)}{until}"
    return f"«{u(group_name, data=True)}» guruhida toʻlanishi kerak boʻlgan summa qoladi, muddat oʻzgarmaydi: uni guruh koʻchirmasida toʻlash yoki kechirish mumkin"


@uz_twin("leave_recalc._label", fp="dc654cc498d3")
def _recalc_label(start, end):
    import datetime as _dt
    if start.day == 1 and (end + _dt.timedelta(days=1)).day == 1 and (start.year, start.month) == (end.year, end.month):
        return cap_first(MONTHS[start.month - 1])
    return ddmm(start) if start == end else f"{ddmm(start)}–{ddmm(end)}"


@uz_twin("leave_recalc._wording_text", fp="3abfcfaf8cc0")
def _wording_text(kind, label, before, after, done):
    if kind == "ahead":
        return f"{u(label)} {'boshlanmadi' if done else 'boshlanmaydi'}: {money(after or 0)} oldindan toʻlov boʻlib {'qoldi' if done else 'qoladi'}"
    if kind == "forgiven":
        return f"Kechirilgan qarz: {num(before or 0)} → {money(after or 0)}"
    return f"{u(label)}: {num(before or 0)} → {money(after or 0)}"


_BLOCK_TAIL = "shuning uchun chiqarish bekor qilinmaydi: oʻquvchi odatdagidek qoʻshiladi, avvalgi individual narx va pauzalar qaytmaydi"


@uz_twin("leave_undo._refund_blocker_text", fp="a66bf5ca32a2")
def _refund_blocker_text(money, amount, group_name):
    what = f"{say_money(amount)} oldindan toʻlov qaytarildi" if money else "oldindan toʻlov qaytarildi"
    return f"Oʻquvchi bugun guruhdan chiqarilgan, lekin shundan keyin «{u(group_name, data=True)}» guruhida unga {what} — {_BLOCK_TAIL}"


@uz_twin("leave_undo._forgiven_blocker_text", fp="7c00fe4aa52e")
def _forgiven_blocker_text(money, amount):
    what = f"{say_money(amount)} qarz kechirildi" if money else "toʻlanmagan summa kechirildi"
    return f"Oʻquvchi bugun guruhdan chiqarilgan, lekin shundan keyin unga {what} — {_BLOCK_TAIL}"


@uz_twin("leave_undo._transfer_gone_text", fp="470a36d721b4")
def _transfer_gone_text(name):
    return f"Bugun oʻquvchi «{u(name, data=True)}» guruhiga, u yerdan esa yana boshqasiga oʻtkazilgan — {_BLOCK_TAIL}"


@uz_twin("leave_undo._transfer_back_text", fp="b98f08ba3a65")
def _transfer_back_text(name):
    return f"Bugun oʻquvchi «{u(name, data=True)}» guruhiga oʻtkazilgan. Hammasini avvalgidek qaytarish uchun uni shu guruhdan qaytarib oʻtkazing"


# ------------------------------------------------------------------------------------------------------------------------------ the move of «Оплата с», the forecast row, the change of the way to pay (rows 200-214)

from src.core.uz.phrases import WEEKDAYS  # noqa: E402


def _dates_uz(days) -> str:
    if len(days) > 6:                                         # pay_from_edit.MAX_DATES_LISTED
        return f"{ta_dars(len(days))}: {ddmm(days[0])} dan {ddmm(days[-1])} gacha"
    return ", ".join(f"{WEEKDAYS[d.weekday()]} {ddmm(d)}" for d in days)


def _short_dates_uz(days) -> str:
    days = sorted(days)
    if len(days) == 1:
        return ddmm(days[0])
    if len({(d.year, d.month) for d in days}) == 1:
        return ", ".join(str(d.day) for d in days[:-1]) + " va " + ddmm(days[-1])
    names = [ddmm(d) for d in days]
    return ", ".join(names[:-1]) + " va " + names[-1]


@uz_twin("pay_from_edit._added_text", fp="f98642380b87")
def _added_text(added):
    return f"Summaga darslar kiradi: {_dates_uz(added)}. Ularga davomat belgilash mumkin."


@uz_twin("pay_from_edit._without_text", fp="9c997ae92bd4")
def _without_text(without):
    return f"{_short_dates_uz(without)} — davomat bu oʻquvchisiz belgilangan: jurnalda unga belgi qoʻying."


@uz_twin("pay_from_edit._not_paid_text", fp="1a2fb5aed5b6")
def _not_paid_text(days):
    return f"Toʻlanmaydigan darslar: {_dates_uz(days)}."


@uz_twin("pay_from_edit._marked_free_text", fp="846b3f634210")
def _marked_free_text(n, new_day):
    return f"{ddmm(new_day)} sanasigacha boʻlgan {n} ta darsda «keldi» belgisi turibdi — {'u' if n == 1 else 'ular'} bepul."


@uz_twin("pay_from_edit._teacher_pay_text", fp="adb59d127808")
def _teacher_pay_text(count, pays):
    return f"Oʻqituvchiga {'u' if count == 1 else 'ular'} uchun {'toʻlanadi' if pays else 'toʻlanmaydi'}."


@uz_twin("pay_upcoming._lessons_text_of", fp="f89d184e564a")
def _lessons_text_of(part, total, month):
    return f"{MONTHS[month - 1]} oyida {ta_dars(part)} (jami {total} ta)"


@uz_twin("regime_preview._advance_text", fp="ed5602ee7149")
def _advance_text(advance_before, debt_after, advance_after, unmarked):
    tail = f"qarz {money(debt_after)}" if debt_after else f"qoldiq {money(advance_after)}" if advance_after else "qoldiq yoʻq"
    text = f"paket uchun toʻlangan {money(advance_before)} yangi usulda hisobga olinadi, {tail}"
    if not unmarked:
        return text
    when = f"{ddmm(unmarked[0])} kungi darsda" if len(unmarked) == 1 else f"{ddmm(unmarked[0]) if unmarked[0] == unmarked[-1] else ddmm(unmarked[0]) + '–' + ddmm(unmarked[-1])} kunlaridagi darslarda"
    return f"agar {when} davomat belgilanmasa: {text}"


def _part_words_plain(basis, lessons_in_part, lessons_in_period, days, nominal_days) -> str:
    if basis == "lessons" and lessons_in_part is not None and lessons_in_period is not None:
        return share(lessons_in_part, lessons_in_period, "lessons")
    if basis == "days":
        return share(days, nominal_days, "days")
    return ""


@uz_twin("regime_preview._part_words_of", fp="3b0a7ee1c801")
def _part_words_of(basis, lessons_in_part, lessons_in_period, days, nominal_days):
    return _part_words_plain(basis, lessons_in_part, lessons_in_period, days, nominal_days)


@uz_twin("regime_preview._period_side_text", fp="a0940e8493bb")
def _period_side_text(first, last, amount, basis, lessons_in_part, lessons_in_period, days, nominal_days):
    part = _part_words_plain(basis, lessons_in_part, lessons_in_period, days, nominal_days)
    period = ddmm(first) if first == last else f"{ddmm(first)}–{ddmm(last)}"
    return f"{period}: {money(amount)}" + (f" ({part})" if part else "")


@uz_twin("regime_preview._package_side_text", fp="7bb80e3ecaef")
def _package_side_text(size, price, state, days):
    tail = "birinchi darsdan boshlanadi" if state == "not_begun" else "tugadi" if state == "full" else f"davom etmoqda, {days} / {size}"
    return f"paket ({ta_dars(size)}) — {money(price)}, {tail}"


@uz_twin("regime_preview._nothing_side_text", fp="f0fb733cfded")
def _nothing_side_text():
    return "hech narsa hisoblanmagan"


@uz_twin("regime_preview._unit_words_of", fp="c62900f9e7b5")
def _unit_words_of(package, lessons):
    return f"{'paket' if package else 'oy'}, {ta_dars(lessons)}"


@uz_twin("regime_preview._header_text", fp="35e3bf8f3946")
def _header_text(n, cancelled, empty_reason, first, last, all_pay_from, all_pay_day):
    from src.auth import regime_preview as rp
    if cancelled:
        return u(rp.CANCEL_TEXT) if not n else f"Bugun saqlangan oʻzgartirish bekor qilinadi. {n} ta oʻquvchi uchun oʻzgartirishdan keyin hisoblangan summalar oʻzgaradi"
    if empty_reason == "all_packages_running":
        return u(rp.ALL_PACKAGES_TEXT)
    if not n:
        return u(rp.NOBODY_TEXT)
    span = "" if first is None else f", {ddmm(first)} dan boshlab" if first == last else f", {ddmm(first)}–{ddmm(last)} kunlari"
    text = f"Oʻzgartirish {n} ta oʻquvchi uchun amal qiladi{span}."
    if all_pay_from is not None:
        text += f" {all_pay_from.strftime('%d.%m.%Y')} dan boshlab hamma har oyning {all_pay_day}-sanasida toʻlaydi."
    return text

# ------------------------------------------------------------------------------------------------------------------------------ the most frequent glue sites of the shadow run of С1 (REPORT.md section 5) that no table has


@uz_twin("payments_texts.advance_card_text", fp="adbeb3b35552")
def _advance_card_text(students, left_students):
    if students <= 0:
        return ""
    text = f"{students} ta oʻquvchi"
    if left_students > 0:
        text += f" · {left_students} tasi guruhdan ketgan"
    return text


@uz_twin("money_effects.signed_money", fp="dd0b80df16fc")
def _signed_money(n):
    return _signed_uz(n)


@uz_twin("payments_views._run_label", fp="14f9c838f28c")
def _run_label(first_label, end_label):
    return f"{u(first_label)} – {low_first(u(end_label))}"


@uz_twin("payments_income._collection_month_label", fp="645f2dade266")
def _collection_month_label(first):
    return year_month(first)


@uz_twin("payments_views._cover_phrase_text", fp="7df2cfc4cab4")
def _cover_phrase_text(kind, until):
    return cover(until, kind)


# ------------------------------------------------------------------------------------------------------------------------------ money_words: the sum of a receipt in words

_UZ_HUNDREDS = ("", "yuz", "ikki yuz", "uch yuz", "toʻrt yuz", "besh yuz", "olti yuz", "yetti yuz", "sakkiz yuz", "toʻqqiz yuz")
_UZ_TENS = ("", "oʻn", "yigirma", "oʻttiz", "qirq", "ellik", "oltmish", "yetmish", "sakson", "toʻqson")
_UZ_ONES = ("", "bir", "ikki", "uch", "toʻrt", "besh", "olti", "yetti", "sakkiz", "toʻqqiz")
_UZ_SCALES = ("", "ming", "million", "milliard")


def number_words(amount: int) -> str:
    """The integer ``0 .. 999 999 999 999`` in Uzbek words: «sakkiz yuz ming», «bir million ikki yuz ellik ming»; a thousand and a million always say how many («bir ming»: nothing can be written in front of it)."""
    if amount == 0:
        return "nol"
    words = []
    for index in range(len(_UZ_SCALES) - 1, -1, -1):
        group = amount // 1000 ** index % 1000
        if group:
            words += [_UZ_HUNDREDS[group // 100], _UZ_TENS[group // 10 % 10], _UZ_ONES[group % 10], _UZ_SCALES[index]]
    return " ".join(word for word in words if word)


@uz_twin("money_words.amount_words", fp="444288d8f0f2", numbers="words")
def _amount_words(amount, currency_word="сум"):
    if currency_word != "сум":
        raise Refuse("the twin knows the sum only")
    return f"{cap_first(number_words(amount))} soʻm"


# ------------------------------------------------------------------------------------------------------------------------------ UZ-С6: the glues the shadow run of all the tests named


@uz_twin("lesson_not_marked.lesson_words", fp="bace52acb0f9")
def _lesson_words(day, more):
    return f"{WEEKDAYS[day.weekday()]} {ddmm(day)}" + (f" va yana {more} ta" if more else "")


@uz_twin("schedule_cancel_guard._text", fp="3b0ec6094c89")
def _centre_cancelled_ahead(days):
    one, after = len(days) == 1, ddmm(days[-1] + timedelta(days=1))
    named = ", ".join(ddmm(d) for d in days[:3]) + (" va boshqa darslar" if len(days) > 3 else " darsi" if one else " darslari")
    return (f"{named} markaz aybi bilan bekor qilingan, {'u' if one else 'ular'} uchun toʻlov olib tashlangan. "
            f"{after} yoki undan keyingi sanani tanlang yoki avval {'darsni' if one else 'darslarni'} qaytaring")


@uz_twin("money_effects._pending_share_text", fp="3643b8eae961")
def _pending_share_text(now, pending):
    from src.auth import centre_policy

    words = centre_policy.KEYS[centre_policy.PAYROLL_PRICE_BASE].words
    month = MONTHS[pending[1].month - 1]
    return f"1-{month}gacha oʻqituvchi oyligi {u(words(now))} hisoblanadi, 1-{month}dan{NBSP}— {u(words(pending[0]))}."


@uz_twin("payments_reports.reference_text", fp="6f0916243a72")
def _statement_reference_text(lead, day, what, group_name, debt):
    where = f" («{u(group_name, data=True)}» guruhi)" if group_name else ""
    return f"{u(lead)} ({ddmm(day)}): {u(what)}{where} — {money(debt)}"
