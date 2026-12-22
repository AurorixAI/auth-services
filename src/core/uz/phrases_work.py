"""Twins of the pay of teachers, lessons, substitutions, days off, openings and import (UZ-С2): the same rules as ``phrases.py`` (the mechanism, the helpers and the words of the money and the dates live there).

Words: ``artifacts/uz-translate/server/edit/twins_s2.md, twins_s3.md`` (read twice; the Uzbek text of a row is taken from there as it is).
"""
from __future__ import annotations

from datetime import date as dt_date

from src.core.text import cap_first
from src.core.uz.phrases import _series_dates_text, MONTHS, NBSP, WEEKDAYS, cover, day_, ddmm, money, num, span, u, uz_twin, year_month  # noqa: F401  (u: the Uzbek of a text argument; the helpers are those of the money and the dates)


def n_word(n: int, word: str) -> str:
    """«12 ta dars»: the number, the non-breaking space of the Russian code, the one word that stands after a number in Uzbek."""
    return f"{n}{NBSP}{word}"


# ------------------------------------------------------------------------------------------------------------------------------ «Моя зарплата» (twins_s2 rows 1-16, 26-50)


@uz_twin("my_payroll._balance_text", fp="e1640f84672e")
def _balance_text(balance):
    if balance > 0:
        return f"Toʻlanadigan summa: {money(balance)}"
    if balance < 0:
        return f"Oldindan toʻlab berilgan: {money(-balance)}"
    return "Toʻliq toʻlab berildi"


_UNIT_HINT_HEAD = {("group", False): "Guruhning bir oylik narxi", ("student", False): "Oʻquvchining bir oylik narxi",
                   ("group", True): "Paket narxi", ("student", True): "Oʻquvchi paketining narxi"}


@uz_twin("my_payroll_profile.unit_hint_text", fp="26e12d85af58")
def _unit_hint_text(price_base, package, divisors):
    head = _UNIT_HINT_HEAD.get((price_base, bool(package)))
    if head is None:
        return None
    divisor = n_word(divisors[0], "ta dars") if len(divisors) == 1 else ("paketdagi darslar soni" if package else "toʻlov davridagi darslar soni")
    return f"{head} ÷ {divisor} × sizning foizingiz"


@uz_twin("my_payroll_profile.waiting_item_text", fp="eb5d27a60439")
def _waiting_item_text(day, group_name, students):
    return f"{WEEKDAYS[day.weekday()]} {ddmm(day)} · {u(group_name, data=True)} · {n_word(students, 'ta oʻquvchi')}"


@uz_twin("my_payroll_profile.waiting_head_text", fp="85a11cd2710c")
def _waiting_head_text(count):
    return f"Markaz egasi qarorini kutmoqda · {count}"


@uz_twin("my_payroll_profile.moved_text", fp="562f95651ff8")
def _moved_text(day):
    return f"Koʻchirilgan: {ddmm(day)}"


@uz_twin("my_payroll_profile.day_off_text", fp="d812b86acc32")
def _day_off_text():
    return "Dars markazning dam olish kuni sababli bekor qilingan"


@uz_twin("my_payroll_profile.cancel_pending_text", fp="ea75d1bfe147")
def _cancel_pending_text(own):
    return f"Bekor qilingan: {u(own, data=True)}" if own else "Bekor qilingan"


@uz_twin("my_payroll_profile.cancel_kind_text", fp="34226cda9b28")
def _cancel_kind_text(kind):
    return {"holiday": "Bekor qilingan: bayram", "centre": "Bekor qilingan: markaz aybi bilan"}[kind]


@uz_twin("my_payroll_profile.note_text", fp="3b297bb2ff5f")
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


# ------------------------------------------------------------------------------------------------------------------------------ days off (twins_s3 row 6; the sentences are written by the executor from the glossary: «own»)


@uz_twin("days_off.plan_head_text", fp="f8302962bef0")
def _plan_head_text(lessons, groups, waiting_converted, others):
    if not lessons:
        if waiting_converted:
            return f"Yangi dars bekor qilinmaydi: qaror kutayotgan {waiting_converted} ta bekor qilish bayramga oʻtkaziladi"
        return "Yangi dars bekor qilinmaydi" if others else "Bekor qilinadigan dars yoʻq"
    return f"{groups} ta guruhda {lessons} ta dars bekor qilinadi"


@uz_twin("days_off.money_text", fp="a9d0e23923c0")
def _money_text(kept_centre_recalculated):
    return ("Oʻquvchilarning pullari oʻzgarmaydi: dam olish kuni uchun qayta hisob-kitob yoʻq"
            + (", markaz aybi bilan bekor qilingan darslar uchun allaqachon hisoblangan qayta hisob-kitob saqlanadi" if kept_centre_recalculated else "") + ".")


@uz_twin("days_off.void_summary", fp="ccb251df06bf")
def _void_summary(restored, waiting, kept, *, dry_run):
    labels = ("Jadvalga qaytaramiz", "yana qaror kutadi", "bekor qilingan boʻlib qoladi") if dry_run else ("Jadvalga qaytdi", "yana qaror kutmoqda", "bekor qilingan boʻlib qoldi")
    parts = [f"{label}: {count} ta dars" for label, count in zip(labels, (restored, waiting, kept)) if count > 0]
    parts = [cap_first(p) if i == 0 else p for i, p in enumerate(parts)]
    if dry_run:
        return "; ".join(parts) if parts else "Jadvalga birorta dars qaytmaydi"
    return "Dam olish kuni bekor qilindi." + (f" {'; '.join(parts)}." if parts else "")


@uz_twin("days_off.applied_summary", fp="a9671bbf6d5e")
def _applied_summary(cancelled, converted, blocked):
    return (f"Dam olish kuni belgilandi: bekor qilingan darslar {cancelled}" + (f", bekor qilish bayramga oʻtkazildi: {converted}" if converted else "")
            + (f", bekor qilinmagan darslar: {blocked}" if blocked else "") + ".")


# ------------------------------------------------------------------------------------------------------------------------------ substitutions: the history «Вид отмены изменён» (the sentences are the executor's, «own»)

KIND_UZ = {"centre": "markaz aybi bilan", "holiday": "bayram", "unconfirmed": "tasdiq kutmoqda"}


@uz_twin("lesson_substitutions.kind_change_text", fp="1ed48a8dc6c0")
def _kind_change_text(kind_from, kind_to):
    return f"{KIND_UZ[kind_from]} → {KIND_UZ[kind_to]}"          # an unknown kind: KeyError, the pair is not written (the answer stays Russian)


@uz_twin("lesson_substitutions.day_off_why_text", fp="88471d6f1b9d")
def _day_off_why_text(named, day, voided):
    label = f"dam olish kuni «{u(named, data=True)}» {day}" if named else f"dam olish kuni {day}"
    return f"{label} bekor qilingan" if voided else label


@uz_twin("lesson_substitutions.kind_changed_text", fp="ec3decca9992")
def _kind_changed_text(group_name, day, start, end, phrase, why, who):
    head = f"Bekor qilish turi oʻzgartirildi: {u(group_name, data=True) + ', ' if group_name is not None else ''}{day} {start}–{end}"
    parts = [head + (f": {u(phrase)}" if phrase else "")]
    if why:
        parts.append(f"sabab: {u(why, data=True)}")
    if who:
        parts.append(f"oʻzgartirdi: {u(who, data=True)}")
    return " ".join(p if p.endswith(".") else p + "." for p in (cap_first(q) if i else q for i, q in enumerate(parts)))


# ------------------------------------------------------------------------------------------------------------------------------ one-off lessons, series of new lessons (the sentences are the executor's, «own»)


@uz_twin("one_off_purpose.day_label", fp="68b09c545fc9")
def _one_off_day_label(day):
    d = dt_date.fromisoformat(day)
    return f"{WEEKDAYS[d.weekday()]} {d.strftime('%d.%m')}"


@uz_twin("series_decisions.students_word", fp="988f64f71bd9")
def _students_word(count):
    return n_word(count, "ta oʻquvchi")


@uz_twin("series_decisions.students_dative", fp="4987c0d06efd")
def _students_dative(count):
    return n_word(count, "ta oʻquvchiga")


@uz_twin("series_decisions.day_line", fp="e8cea37d3c71")
def _day_line(dates, students, same_dates):
    nb = NBSP
    return f"{_series_dates_text(dates)}{nb}— {n_word(students, 'ta oʻquvchi')}" if same_dates else f"{n_word(students, 'ta oʻquvchi')}{nb}— sanalari ularda har xil"


@uz_twin("series_decisions.calc_text", fp="c9964e095801")
def _calc_text(pieces, head, past=False):
    nb = NBSP
    lead = f"{u(head)}: " if head else ""
    shapes = {(len(ds), tuple(sorted({unit for unit, _ in rows}))) for ds, rows in pieces}
    total = sum(amount for _, rows in pieces for _, amount in rows)
    if len(shapes) == 1 and len(next(iter(shapes))[1]) == 1:
        lessons, (unit,) = next(iter(shapes))
        text = f"{lead}{lessons} ta dars × {num(unit)} = {num(lessons * unit)}{nb}soʻm har bir oʻquvchidan"
    else:
        text = f"{lead}jami {num(total)}{nb}soʻm, {len(pieces)}{nb}ta oʻquvchidan"
    return text + ("." + " Oʻtib ketgan darslar bepul." if past else "")


@uz_twin("series_decisions.paid_label", fp="0cf7b30943e4")
def _paid_label(unit):
    nb = NBSP
    return "Pullik" if unit is None else f"Pullik{nb}— bir dars uchun {num(unit)}"


# ------------------------------------------------------------------------------------------------------------------------------ cancellation_kind (twins_s3 row 1: the full stop is put after the Uzbek part, not read from the Russian one)

ROLE_UZ = {"owner": "markaz egasi", "admin": "administrator", "teacher": "oʻqituvchi"}


@uz_twin("cancellation_kind.already_decided_text", fp="f0e4e3949070")
def _already_decided_text(kind, role, name, time_text):
    at = f", soat {time_text}" if time_text else ""
    if kind is None:
        by_teacher = role == "teacher"
        head = "Oʻqituvchi bekor qilishni qaytarib oldi" if by_teacher else "Dars allaqachon belgilash uchun qaytarilgan"
        text = head + (f": {u(name, data=True)}" if name and not by_teacher else "") + at
        return text if text.endswith(".") else text + "."          # twins_s3 row 1: the stop is put after reading the end of the Uzbek phrase («Валиев Р.» has its own)
    who = f"{u(name, data=True)} ({ROLE_UZ.get(role, 'xodim')})" if name else "boshqa xodim"
    return f"Bekor qilishni {who} tasdiqladi" + at + f": {KIND_UZ[kind]}."


@uz_twin("cancellation_kind.held_text", fp="f778d6ecf33a")
def _held_text(leader, teacher_can_mark, window):
    marks = f"darsni {u(leader, data=True)} belgilaydi" if leader else "oʻqituvchi davomatni belgilaydi"
    if teacher_can_mark:
        return f"Bekor qilish olib tashlanadi, {marks}{'' if marks.endswith('.') else '.'} Pul oddiy dars kabi hisoblanadi."
    return f"Bekor qilish olib tashlanadi. Dars {window} kundan eski: administrator yoki markaz egasi belgilaydi."


# ------------------------------------------------------------------------------------------------------------------------------ the basis of the pay and the price base: «since when» (twins_s2 rows 130-136, 158, 172-175)


@uz_twin("payroll_service.since_text_of", fp="de4f200a40e7")
def _since_text_of(since):
    return "eng boshidan" if since is None else f"{year_month(since)} oyidan"


@uz_twin("payroll_service.since_line_text", fp="25b53f658052")
def _since_line_text(words, since_text):
    return f"{cap_first(u(words))} · {u(since_text)} amal qiladi"


@uz_twin("payroll_service.basis_change_text", fp="7b6c64aea185")
def _basis_change_text(start, current):
    return f"{year_month(start)} oyidan, yaʼni keyingi oydan amal qiladi. {year_month(current)} va yopilgan oylar avvalgi qoida boʻyicha hisoblanadi."


@uz_twin("payroll_price_base.price_change_text", fp="adb18c2eedd7")
def _price_change_text(start, current):
    return f"{day_(start)}dan kuchga kiradi. {MONTHS[current.month - 1].capitalize()} va oldingi oylar oʻzgarmaydi."


# ------------------------------------------------------------------------------------------------------------------------------ the rates of a teacher (twins_s2 rows 145-146)

LESSON_TYPE_UZ = {"group": "Guruh", "mini_group": "Mini-guruh", "pair": "Juftlik", "individual": "Individual"}


@uz_twin("payroll_rates.rate_reason", fp="0d6647d56344")
def _rate_reason(lesson_type, before, now):
    from src.auth.payroll_engine import format_percent        # the one function that writes a percent (the Russian text uses it too)

    def shown(value):
        return format_percent(value).replace(".", ",")

    after = f"{shown(now)}%" if now is not None else "belgilanmagan"
    return f"«{LESSON_TYPE_UZ[lesson_type]}» stavkasi: {shown(before)}% → {after}"


@uz_twin("attendance_rules.marks_changed_text", fp="fffbb3f31742")
def _marks_changed_text(name, hhmm):
    return f"Belgilar oʻzgartirilgan: {u(name, data=True)}" + (f", soat {hhmm}" if hhmm else "") if name else "Belgilar allaqachon oʻzgartirilgan"
