"""Twins of the pay of teachers, lessons, substitutions, days off, openings and import (UZ-С2): the same rules as ``phrases.py`` (the mechanism, the helpers and the words of the money and the dates live there).

Words: ``artifacts/uz-translate/server/edit/twins_s2.md, twins_s3.md`` (read twice; the Uzbek text of a row is taken from there as it is).
"""
from __future__ import annotations

from src.core.uz.phrases import NBSP, WEEKDAYS, cover, day_, ddmm, money, num, span, u, uz_twin  # noqa: F401  (u: the Uzbek of a text argument; the helpers are those of the money and the dates)


def n_word(n: int, word: str) -> str:
    """«12 ta dars»: the number, the non-breaking space of the Russian code, the one word that stands after a number in Uzbek."""
    return f"{n}{NBSP}{word}"


# ------------------------------------------------------------------------------------------------------------------------------ «Моя зарплата» (twins_s2 rows 1-16, 26-50)


@uz_twin("my_payroll._balance_text", fp="3baf18f57a79")
def _balance_text(balance):
    if balance > 0:
        return f"Toʻlanadigan summa: {money(balance)}"
    if balance < 0:
        return f"Oldindan toʻlab berilgan: {money(-balance)}"
    return "Toʻliq toʻlab berildi"


_UNIT_HINT_HEAD = {("group", False): "Guruhning bir oylik narxi", ("student", False): "Oʻquvchining bir oylik narxi",
                   ("group", True): "Paket narxi", ("student", True): "Oʻquvchi paketining narxi"}


@uz_twin("my_payroll_profile.unit_hint_text", fp="f3ad2a4e87aa")
def _unit_hint_text(price_base, package, divisors):
    head = _UNIT_HINT_HEAD.get((price_base, bool(package)))
    if head is None:
        return None
    divisor = n_word(divisors[0], "ta dars") if len(divisors) == 1 else ("paketdagi darslar soni" if package else "toʻlov davridagi darslar soni")
    return f"{head} ÷ {divisor} × sizning foizingiz"


@uz_twin("my_payroll_profile.waiting_item_text", fp="69022f3dd4a7")
def _waiting_item_text(day, group_name, students):
    return f"{WEEKDAYS[day.weekday()]} {ddmm(day)} · {u(group_name, data=True)} · {n_word(students, 'ta oʻquvchi')}"


@uz_twin("my_payroll_profile.waiting_head_text", fp="3c97c9306b42")
def _waiting_head_text(count):
    return f"Markaz egasi qarorini kutmoqda · {count}"


@uz_twin("my_payroll_profile.moved_text", fp="66ddb33e7561")
def _moved_text(day):
    return f"Koʻchirilgan: {ddmm(day)}"


@uz_twin("my_payroll_profile.day_off_text", fp="3c9fe8fec069")
def _day_off_text():
    return "Dars markazning dam olish kuni sababli bekor qilingan"


@uz_twin("my_payroll_profile.cancel_pending_text", fp="6e481a490b35")
def _cancel_pending_text(own):
    return f"Bekor qilingan: {u(own, data=True)}" if own else "Bekor qilingan"


@uz_twin("my_payroll_profile.cancel_kind_text", fp="f07c992ea560")
def _cancel_kind_text(kind):
    return {"holiday": "Bekor qilingan: bayram", "centre": "Bekor qilingan: markaz aybi bilan"}[kind]


@uz_twin("my_payroll_profile.note_text", fp="a2d1de73b7ac")
def _note_text(state_text, unmarked, open_, cancels, excuses, undecided, unpaid, paid_tail):
    parts = []
    if unmarked:
        parts.append(f"{unmarked} ta darsda davomat belgilanmagan")
    if open_:
        parts.append(f"{open_} ta dars yopilmagan")
    if cancels:
        parts.append(f"{cancels} ta bekor qilingan dars markaz tasdigʻini kutmoqda")
    if excuses:
        parts.append(f"{excuses} ta qoldirilgan dars qaror kutmoqda")
    if undecided:
        parts.append(f"{undecided} ta dars oylikka qoʻshilishi haqida qaror kutmoqda")
    if unpaid:
        parts.append(f"{unpaid} ta dars oʻquvchilar toʻlovini kutmoqda")
    if paid_tail and not unpaid:
        parts.append("oʻquvchilar toʻlovlariga bogʻliq")
    if not parts:
        return None
    return (f"{u(state_text)}. " if state_text else "") + "Summa oʻzgarishi mumkin: " + ", ".join(parts) + "."
