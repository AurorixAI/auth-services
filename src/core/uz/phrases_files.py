"""Twins of the phrases of the FILES a person downloads (UZ-П5-Б): the Excel of the payroll, the journal of payments, the statement, and their csv.

The same rules as ``phrases.py`` (the mechanism, the helpers of the money and the dates live there); the words are the rows of ``artifacts/uz-translate/server/edit/twins_s2.md`` (payroll 87-126) and of the table of the files
(``artifacts/analysis/uz-p5b-export-spec.md``).  A file is not JSON: the cells say their phrase with ``uz_files.say`` and find the pair these twins write.
"""
from __future__ import annotations

from datetime import date

from src.core.uz.phrases import MONTHS, num, uz_twin
from src.core.uz.runtime import u


# ------------------------------------------------------------------------------------------------------------------------------ the names of the files


@uz_twin("xlsx_style.month_slug", fp="0084bde9c467")
def _month_slug(day):
    """«2026-oktabr»: the year first, then the month, as the glossary writes it (the part of a name of a file)."""
    return f"{day.year}-{MONTHS[day.month - 1]}"


# ------------------------------------------------------------------------------------------------------------------------------ the payroll file (rows 87-126)


@uz_twin("payroll_export._sum", fp="9bbaf51dad3e")
def _sum(amount):
    return f"{int(amount):,}".replace(",", " ") + " soʻm"


_LEGEND_GREY = "kulrang 1 — dars oʻtgan, lekin oʻquvchi toʻlamagan («Ishlab topilgan»ga kirmaydi)"                                                 # rows 101-102 as the table writes them
_LEGEND_GREY_INCLUDED = "kulrang 1 — dars oʻtgan, lekin oʻquvchi toʻlamagan («Ishlab topilgan»ga faqat «Oylikka qoʻshilgan» ustunida «ha» boʻlsa kiradi)"


@uz_twin("payroll_export.legend_line", fp="6eb249ccf596")
def _legend_line(show_included, show_unpaid=True):
    from src.auth import payroll_export as pe              # the head and the tail are the constants of the code: their Uzbek is the entry of the dictionary of the place

    if not show_unpaid:
        return u(pe.LEGEND_HEAD) + u(pe.LEGEND_TAIL_ALONE)
    return u(pe.LEGEND_HEAD) + (_LEGEND_GREY_INCLUDED if show_included else _LEGEND_GREY) + " · " + u(pe.LEGEND_TAIL_ALONE)


@uz_twin("payroll_export._earned_words", fp="d46c5718dd2a")
def _earned_words(sheet):
    from src.auth import payroll_export as pe

    earned, paid, to_pay, word = pe._balance(sheet.get("payout"), sheet["total_amount"])           # plain numbers and one of the words of the code: its Uzbek is the entry of the dictionary
    parts = [f"Ishlab topilgan: {_sum(earned)}"]
    if sheet.get("payout"):
        parts += [f"Toʻlab berildi: {_sum(paid)}", f"{u(word)}: {_sum(to_pay)}"]
    if sheet.get("written_off_total"):
        parts.append(f"qarzi kechirilgan darslar: {sheet['written_off_total']} ta")
    return " · ".join(parts)


@uz_twin("payroll_export._word_sum", fp="2aee3ca1e959")
def _word_sum(word, amount):
    return f"{u(word)}: {_sum(amount)}"


@uz_twin("payroll_export._price_note", fp="0b88193d13a8")
def _price_note(line):
    if line.get("fee_overridden"):
        return None                                                      # the owner wrote this sum on the sheet; nothing to explain
    parts = []
    if line.get("price_changed"):
        steps = []
        for step in line.get("price_steps") or ():
            day = date.fromisoformat(step["date"])
            amount = step.get("amount")
            steps.append(f"{day:%d.%m} dan boshlab: " + ("belgilanmagan" if amount is None else _sum(amount)))
        parts.append("Narx bu oyda oʻzgargan — " + "; ".join(steps))                              # rows 103-104
    if line.get("price_student_text"):
        parts.append(u(str(line["price_student_text"])))                 # ALGO-64: the words of the server under the price on the screen (row 107)
    elif line.get("price_source") == "override":
        parts.append("Oʻquvchining individual narxi")                    # row 105
    return ". ".join(parts) or None                                      # row 106: both


@uz_twin("payroll_export._word", fp="b5b00b43565d")
def _word(text):
    return u(text)


# ------------------------------------------------------------------------------------------------------------------------------ the journal of payments


@uz_twin("payments_journal_xlsx.kind_line", fp="5cd2b8c3e546")
def _kind_line(kind_label, kind_sum):
    return f"{u(kind_label)}: {num(kind_sum)}"


# ------------------------------------------------------------------------------------------------------------------------------ the statement


@uz_twin("payments_statement_texts.totals_text", fp="d62165434e8c")
def _totals_text(sums, balance_label, balance_text):
    parts = [f"{u(label)}: {num(value)}" for label, value in sums]
    parts.append(f"{u(balance_label)}: {u(balance_text)}")
    return " · ".join(parts)


@uz_twin("payments_statement_xlsx.sums_text", fp="84126ddb7f48")
def _sums_text(pairs):
    return " · ".join(f"{u(label)} {num(value)}" for label, value in pairs)
