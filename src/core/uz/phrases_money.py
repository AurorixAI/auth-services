"""Twins of the student money: payments, income, statement, recalculations, leaving, the mode of a centre (UZ-С2): the same rules as ``phrases.py`` (the mechanism, the helpers and the words of the money and the dates live there).

Words: ``artifacts/uz-translate/server/edit/twins_s1a.md, twins_s1b.md`` (read twice; the Uzbek text of a row is taken from there as it is).
"""
from __future__ import annotations

from src.core.uz.phrases import uz_twin  # noqa: F401

import re
from typing import Optional

from src.core.text import cap_first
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


@uz_twin("payments_texts._debt_part_line", fp="9d7cfe2f38e5")
def _debt_part_line(total, debt, term_was):
    return f"{'Jami qarz' if total else 'Qarz'} {money(debt)}{_was_uz(term_was)}"


def _due_head(total, due_until, today) -> str:
    words = _until_uz(due_until, today)
    head = (words + " " if words else "") + "toʻlanishi kerak"
    return "Jami " + head if total else cap_first(head)


@uz_twin("payments_texts._due_part_line", fp="ebb5e68ef164")
def _due_part_line(total, due, due_until, today):
    return f"{_due_head(total, due_until, today)}: {money(due)}"


@uz_twin("payments_texts._debt_only_line", fp="7932ad369367")
def _debt_only_line(total, debt, lessons, term_was):
    return f"{'Qoʻshilishi bilan jami qarz' if total else 'Qoʻshilishi bilan qarz'}: {money(debt)}{_lessons_tail_uz(lessons)}{_was_uz(term_was)}"


@uz_twin("payments_texts._due_only_line", fp="1d50ebe2fd08")
def _due_only_line(total, due, due_until, today, lessons):
    return f"{_due_head(total, due_until, today)}: {money(due)}{_lessons_tail_uz(lessons)}"


@uz_twin("payments_texts._impact_to_due_text", fp="16afa085ee95")
def _impact_to_due_text(count):
    return f"{count} ta oʻquvchi qarzdorlardan «Toʻlanishi kerak» holatiga oʻtadi"


@uz_twin("payments_texts._impact_to_debt_text", fp="c8aeae192786")
def _impact_to_debt_text(count):
    return f"{count} ta oʻquvchi qarzdor boʻladi"


@uz_twin("payments_texts._second_group_text", fp="aa85968fb851")
def _second_group_text(group_name, where):
    holder = "boshqa guruhda" if where == "другой группе" else f"{u(where, data=True)} guruhida"      # the Russian words «другой группе» are a constant of the code (leave_effects.second_groups)
    return f"{_group(group_name)} guruhidagi bugungi dars uchun toʻlov olinmaydi: bu kun {holder} toʻlangan"


# ------------------------------------------------------------------------------------------------------------------------------ payments_texts: the days of a period, the till, the transfer (rows 124, 127-129, 156-171)


@uz_twin("payments_texts.days_text", fp="ecf3588af838")
def _days_text(*, basis, billable_days, period_days, first_day=None, lessons_in_part=None, lessons_in_period=None):
    if basis == "lessons" and lessons_in_part is not None and lessons_in_period is not None:
        since = f"{ddmm(first_day)} dan boshlab " if first_day is not None else ""
        return f"{since}({share(lessons_in_part, lessons_in_period, 'lessons')})"
    if basis == "days":
        return share(billable_days, period_days, "days")
    return None


@uz_twin("payments_texts.cash_parts_text", fp="3e33a06a7bfd")
def _cash_parts_text(received, refunded, cancelled, corrected=0):
    if not (refunded or cancelled or corrected):
        return ""
    parts = [f"{word}: {money(amount)}" for amount, word in ((received, "qabul qilindi"), (refunded, "qaytarildi"), (cancelled, "bekor qilindi")) if amount]
    if corrected:
        parts.append(f"tuzatildi: {'+' if corrected > 0 else chr(0x2212)}{money(abs(corrected))}")
    return " (" + ", ".join(parts) + ")"


@uz_twin("payments_texts.transfer_balance_text", fp="2444ad466214")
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


@uz_twin("payments_texts.transfer_new_group_text", fp="f55fe02ad474")
def _transfer_new_group_text(group_name, first_day, charge, due, period=None):
    since = f"davrning qolgan qismi ({ddmm(period[0])}–{ddmm(period[1])}) uchun" if period else f"{ddmm(first_day)} dan boshlab"
    return f"{_group(group_name)} guruhida {since} hisoblanadi: {num(charge)}, " + (f"toʻlanishi kerak: {num(due)}" if due else "oldingi guruhdan oʻtgan pul bilan toʻlangan")


def _part_words_uz(e) -> Optional[str]:
    if e.lessons_in_part is not None and e.lessons_in_period:
        return share(e.lessons_in_part, e.lessons_in_period, "lessons")
    if e.days_in_part is not None and e.days_in_period:
        return share(e.days_in_part, e.days_in_period, "days")
    return None


@uz_twin("payments_texts._kept_words", fp="169e99fed4dc")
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


@uz_twin("payments_texts.transfer_in_sub", fp="a833c4641dc4")
def _transfer_in_sub(e):
    parts = [f"toʻlangan: {num(e.paid_amount)}", _kept_words(e)]
    if e.carried_amount > 0:
        parts.append(f"kelgan pul {num(e.carried_amount)}")
    if e.debt_amount > 0:
        parts.append(f"oldingi guruhda qoldi: qarz {num(e.debt_amount)}")          # the table says «prior group»; the Russian says «в этой группе» (a mistake of the Russian, reported)
    return " · ".join(parts)


@uz_twin("payments_texts.cut_period_sub", fp="9ed8e9a0910f")
def _cut_period_sub(*, lessons_in_part, lessons_in_period, days_in_part, days_in_period, price):
    shared = share(lessons_in_part, lessons_in_period, "lessons") if lessons_in_part is not None and lessons_in_period else share(days_in_part, days_in_period, "days")
    return f"{shared} uchun" + (f" · davr narxi {num(price)}" if price else "")


# ------------------------------------------------------------------------------------------------------------------------------ payments_texts: the other groups, the refusals (rows 172-185, 215-216)


def _ed(done: bool, now: str, past: str) -> str:
    return past if done else now


@uz_twin("payments_texts._debt_fell_text", fp="4b55fc23dc60")
def _debt_fell_text(g, done):
    head = f"{_group(g['group_name'])} guruhida toʻlanmagan summa {money(g['debt_fell'])}ga {_ed(done, 'kamayadi', 'kamaydi')}"
    return head + (f" — {money(g['debt'])} {_ed(done, 'qoladi', 'qoldi')}" if g["debt"] else f": qarz {_ed(done, 'qolmaydi', 'qolmadi')}")


@uz_twin("payments_texts._advance_grew_text", fp="144bf08670ea")
def _advance_grew_text(g, done):
    return f"{_group(g['group_name'])} guruhida oldindan toʻlov {money(g['advance_grew'])}ga {_ed(done, 'oshadi', 'oshdi')} — jami {money(g['advance'])} {_ed(done, 'boʻladi', 'boʻldi')}"


@uz_twin("payments_texts._new_debt_text", fp="623d41a1167b")
def _new_debt_text(debt, done):
    amount, total = int(debt["amount"]), int(debt["total"])
    name = _group(debt["group_name"])
    if amount == total:
        return f"{name} guruhida toʻlanmagan summa {_ed(done, 'paydo boʻladi', 'paydo boʻldi')}: {money(amount)}"
    return f"{name} guruhida toʻlanmagan summa {money(amount)}ga {_ed(done, 'oshadi', 'oshdi')} — jami {money(total)} {_ed(done, 'boʻladi', 'boʻldi')}"


@uz_twin("payments_texts._advance_drop_text", fp="d604bbca42a3")
def _advance_drop_text(drop, done):
    amount, total = int(drop["amount"]), int(drop["total"])
    name = _group(drop["group_name"])
    if total == 0:
        return f"{name} guruhida oldindan toʻlov qolmadi ({money(amount)} edi)" if done else f"{name} guruhida oldindan toʻlov qolmaydi (hozir {money(amount)})"
    return f"{name} guruhida oldindan toʻlov {money(amount)}ga {_ed(done, 'kamayadi', 'kamaydi')} — {money(total)} {_ed(done, 'qoladi', 'qoldi')}"


@uz_twin("payments_texts.refund_later_refusal", fp="41e510f9be86", numbers="words")      # the table says the date twice in Uzbek («undan keyin, 12.11 kuni … 12.11 yoki …»)
def _refund_later_refusal(amount, is_refund, on):
    fact = f"{ddmm(on)} kuni, " + ("pul qaytarilgan" if is_refund else "oʻquvchi boshqa guruhga oʻtkazilgan") + f" — {ddmm(on)} yoki undan keyingi sanani tanlang"
    if amount:
        return f"Bu sanada koʻpi bilan {money(amount)} qaytarish mumkin: undan keyin, {fact}"
    return f"Bu sanadan keyin, {fact}"


@uz_twin("payments_texts.backdate_owner_only_text", fp="e41b9d8f46c1")
def _backdate_owner_only_text(days, changing):
    return f"{days} kundan eski yozuvni faqat markaz egasi {'oʻzgartiradi' if changing else 'kiritadi'}"


@uz_twin("payments_texts.accounting_start_saved_text", fp="a08b2b98a6aa")
def _accounting_start_saved_text(month, bound, *, earlier):
    return f"{month_cap(month)} uchun oylik allaqachon saqlangan — toʻlovlar hisobining boshlanishini {ddmm(bound)} dan {'oldin' if earlier else 'keyin'} qilib boʻlmaydi"

# ------------------------------------------------------------------------------------------------------------------------------ payments_income: the labels of a period, the sentence under the cards (rows 93-126)


def _ddmm_span(first, last) -> str:
    year = first.year != last.year
    f = first.strftime("%d.%m.%Y" if year else "%d.%m")
    return f"{f}–{last.strftime('%d.%m.%Y' if year else '%d.%m')}"


def _month_name(day, today) -> str:
    return MONTHS[day.month - 1] if day.year == today.year else f"{day.year}-yil {MONTHS[day.month - 1]}"


@uz_twin("payments_income._label", fp="d54258075512")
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


@uz_twin("payments_income._lead", fp="fc364dc2ec2a")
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


@uz_twin("payments_income._summary_text", fp="4342f665974b")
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
        text += f" Oy oʻqish haqining {collected_pct}% yigʻildi."
    return text


@uz_twin("payments_income._previous_label", fp="317c252036f0")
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


@uz_twin("payments_income._previous_hint", fp="01350e5af3b8")
def _income_previous_hint(cur, prev, today):
    words, dates = _dative_uz(cur, prev, today)
    return f"{words} {dates}".strip()


@uz_twin("payments_income._delta_line", fp="715fbc90d588")
def _income_delta_line(cur, prev, today, pct):
    words, dates = _dative_uz(cur, prev, today)
    return f"{words} {abs(pct)}%" + (f" {dates}" if dates else "")


def _cash_label_uz(day, today) -> str:
    return "Kassadagi bugungi naqd pul" if day == today else f"Kassadagi {day_(day)} kungi naqd pul"


@uz_twin("payments_income._cash_label", fp="35aca98fa17d")
def _income_cash_label(day, today):
    return _cash_label_uz(day, today)


@uz_twin("payments_income._cash_text", fp="96ea8fbfec00")
def _income_cash_text(day, today, expected, received, refunded, cancelled, corrected):
    return f"{_cash_label_uz(day, today)}: {money(expected)}" + _cash_parts_text(received, refunded, cancelled, corrected)


@uz_twin("payments_income._cash_scope_text", fp="d965f59ec3e2")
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


@uz_twin("payments_statement_texts.month_title", fp="d77c7dc77e72")
def _statement_month_title_twin(key):
    return _statement_month_title(key)


@uz_twin("payments_statement_texts._charge_title", fp="309869d4f210")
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


@uz_twin("payments_statement_texts._charge_sub", fp="f4729878c432")
def _charge_sub(kind, price, source):
    if price is None:
        return "narx belgilanmagan"
    if price == 0:
        return "bepul"
    word = {"override": "individual narx", "group": "guruh narxi"}.get(source, "narx belgilanmagan")
    return f"narx: {'paket uchun' if kind == 'package' else 'oyiga'} {money(price)} · {word}"


@uz_twin("payments_statement_texts._upcoming_line_of", fp="c810d569ee8e")
def _upcoming_line_of(kind, period_from, period_to, paid, charge):
    span_ = f"{ddmm(period_from)}–{ddmm(period_to)}"
    period = f"Paket {span_}" if kind == "package" else span_
    return f"{period} — " + (f"toʻlangan: {num(paid)} / {money(charge)}" if paid > 0 else f"toʻlanishi kerak: {money(charge)}")


@uz_twin("payments_statement_texts.period_label", fp="3f95d3da4e0f")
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


@uz_twin("payments_views._period_name_of", fp="7cace778f3d5")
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
