"""Twins of the pay of teachers, lessons, substitutions, days off, openings and import (UZ-С2): the same rules as ``phrases.py`` (the mechanism, the helpers and the words of the money and the dates live there).

Words: ``artifacts/uz-translate/server/edit/twins_s2.md, twins_s3.md`` (read twice; the Uzbek text of a row is taken from there as it is).
"""
from __future__ import annotations

from datetime import date as dt_date

from src.core.text import cap_first, low_first
from src.core.uz.phrases import _series_dates_text, MONTHS, NBSP, WEEKDAYS, cover, day_, ddmm, money, num, span, u, uz_twin, year_month  # noqa: F401  (u: the Uzbek of a text argument; the helpers are those of the money and the dates)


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


# ------------------------------------------------------------------------------------------------------------------------------ days off (twins_s3 row 6; the sentences are written by the executor from the glossary: «own»)


@uz_twin("days_off.plan_head_text", fp="824ffa7ba153")
def _plan_head_text(lessons, groups, waiting_converted, others):
    if not lessons:
        if waiting_converted:
            return f"Yangi dars bekor qilinmaydi: qaror kutayotgan {waiting_converted} ta bekor qilish bayramga oʻtkaziladi"
        return "Yangi dars bekor qilinmaydi" if others else "Bekor qilinadigan dars yoʻq"
    return f"{groups} ta guruhda {lessons} ta dars bekor qilinadi"


@uz_twin("days_off.money_text", fp="698063995a00")
def _money_text(kept_centre_recalculated):
    return ("Oʻquvchilarning pullari oʻzgarmaydi: dam olish kuni uchun qayta hisob-kitob yoʻq"
            + (", markaz aybi bilan bekor qilingan darslar uchun allaqachon hisoblangan qayta hisob-kitob saqlanadi" if kept_centre_recalculated else "") + ".")


@uz_twin("days_off.void_summary", fp="9bec909e1f8e")
def _void_summary(restored, waiting, kept, *, dry_run):
    labels = ("Jadvalga qaytaramiz", "yana qaror kutadi", "bekor qilingan boʻlib qoladi") if dry_run else ("Jadvalga qaytdi", "yana qaror kutmoqda", "bekor qilingan boʻlib qoldi")
    parts = [f"{label}: {count} ta dars" for label, count in zip(labels, (restored, waiting, kept)) if count > 0]
    parts = [cap_first(p) if i == 0 else p for i, p in enumerate(parts)]
    if dry_run:
        return "; ".join(parts) if parts else "Jadvalga birorta dars qaytmaydi"
    return "Dam olish kuni bekor qilindi." + (f" {'; '.join(parts)}." if parts else "")


@uz_twin("days_off.applied_summary", fp="7cba0ee1d606")
def _applied_summary(cancelled, converted, blocked):
    return (f"Dam olish kuni belgilandi: bekor qilingan darslar {cancelled}" + (f", bekor qilish bayramga oʻtkazildi: {converted}" if converted else "")
            + (f", bekor qilinmagan darslar: {blocked}" if blocked else "") + ".")


# ------------------------------------------------------------------------------------------------------------------------------ substitutions: the history «Вид отмены изменён» (the sentences are the executor's, «own»)

KIND_UZ = {"centre": "markaz aybi bilan", "holiday": "bayram", "unconfirmed": "tasdiq kutmoqda"}


@uz_twin("lesson_substitutions.kind_change_text", fp="faa04bedd140")
def _kind_change_text(kind_from, kind_to):
    return f"{KIND_UZ[kind_from]} → {KIND_UZ[kind_to]}"          # an unknown kind: KeyError, the pair is not written (the answer stays Russian)


@uz_twin("lesson_substitutions.day_off_why_text", fp="50b0a0839dde")
def _day_off_why_text(named, day, voided):
    label = f"dam olish kuni «{u(named, data=True)}» {day}" if named else f"dam olish kuni {day}"
    return f"{label} bekor qilingan" if voided else label


@uz_twin("lesson_substitutions.kind_changed_text", fp="a2773a02b37e")
def _kind_changed_text(group_name, day, start, end, phrase, why, who):
    head = f"Bekor qilish turi oʻzgartirildi: {u(group_name, data=True) + ', ' if group_name is not None else ''}{day} {start}–{end}"
    parts = [head + (f": {u(phrase)}" if phrase else "")]
    if why:
        parts.append(f"sabab: {u(why, data=True)}")
    if who:
        parts.append(f"oʻzgartirdi: {u(who, data=True)}")
    return " ".join(p if p.endswith(".") else p + "." for p in (cap_first(q) if i else q for i, q in enumerate(parts)))


# ------------------------------------------------------------------------------------------------------------------------------ one-off lessons, series of new lessons (the sentences are the executor's, «own»)


@uz_twin("one_off_purpose.day_label", fp="e24846fc031d")
def _one_off_day_label(day):
    d = dt_date.fromisoformat(day)
    return f"{WEEKDAYS[d.weekday()]} {d.strftime('%d.%m')}"


@uz_twin("series_decisions.students_word", fp="701949cf2994")
def _students_word(count):
    return n_word(count, "ta oʻquvchi")


@uz_twin("series_decisions.students_dative", fp="db3b56a57bd7")
def _students_dative(count):
    return n_word(count, "ta oʻquvchiga")


@uz_twin("series_decisions.day_line", fp="a21cbefd3f22")
def _day_line(dates, students, same_dates):
    nb = NBSP
    return f"{_series_dates_text(dates)}{nb}— {n_word(students, 'ta oʻquvchi')}" if same_dates else f"{n_word(students, 'ta oʻquvchi')}{nb}— sanalari ularda har xil"


@uz_twin("series_decisions.calc_text", fp="319f30913b01")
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


@uz_twin("series_decisions.paid_label", fp="a01e9a63155d")
def _paid_label(unit):
    nb = NBSP
    return "Pullik" if unit is None else f"Pullik{nb}— bir dars uchun {num(unit)}"


# ------------------------------------------------------------------------------------------------------------------------------ cancellation_kind (twins_s3 row 1: the full stop is put after the Uzbek part, not read from the Russian one)

ROLE_UZ = {"owner": "markaz egasi", "admin": "administrator", "teacher": "oʻqituvchi"}


@uz_twin("cancellation_kind.already_decided_text", fp="4f26b7839a54")
def _already_decided_text(kind, role, name, time_text):
    at = f", soat {time_text}" if time_text else ""
    if kind is None:
        by_teacher = role == "teacher"
        head = "Oʻqituvchi bekor qilishni qaytarib oldi" if by_teacher else "Dars allaqachon belgilash uchun qaytarilgan"
        text = head + (f": {u(name, data=True)}" if name and not by_teacher else "") + at
        return text if text.endswith(".") else text + "."          # twins_s3 row 1: the stop is put after reading the end of the Uzbek phrase («Валиев Р.» has its own)
    who = f"{u(name, data=True)} ({ROLE_UZ.get(role, 'xodim')})" if name else "boshqa xodim"
    return f"Bekor qilishni {who} tasdiqladi" + at + f": {KIND_UZ[kind]}."


@uz_twin("cancellation_kind.held_text", fp="f54db8d7b449")
def _held_text(leader, teacher_can_mark, window):
    marks = f"darsni {u(leader, data=True)} belgilaydi" if leader else "oʻqituvchi davomatni belgilaydi"
    if teacher_can_mark:
        return f"Bekor qilish olib tashlanadi, {marks}{'' if marks.endswith('.') else '.'} Pul oddiy dars kabi hisoblanadi."
    return f"Bekor qilish olib tashlanadi. Dars {window} kundan eski: administrator yoki markaz egasi belgilaydi."


# ------------------------------------------------------------------------------------------------------------------------------ the basis of the pay and the price base: «since when» (twins_s2 rows 130-136, 158, 172-175)


@uz_twin("payroll_service.since_text_of", fp="bad86dd0fa44")
def _since_text_of(since):
    return "eng boshidan" if since is None else f"{year_month(since)} oyidan"


@uz_twin("payroll_service.since_line_text", fp="409160699155")
def _since_line_text(words, since_text):
    return f"{cap_first(u(words))} · {u(since_text)} amal qiladi"


@uz_twin("payroll_service.basis_change_text", fp="6ea04c2a3eea")
def _basis_change_text(start, current):
    return f"{year_month(start)} oyidan, yaʼni keyingi oydan amal qiladi. {year_month(current)} va yopilgan oylar avvalgi qoida boʻyicha hisoblanadi."


@uz_twin("payroll_price_base.price_change_text", fp="4b01e68454bc")
def _price_change_text(start, current):
    return f"{day_(start)}dan kuchga kiradi. {MONTHS[current.month - 1].capitalize()} va oldingi oylar oʻzgarmaydi."


# ------------------------------------------------------------------------------------------------------------------------------ the rates of a teacher (twins_s2 rows 145-146)

LESSON_TYPE_UZ = {"group": "Guruh", "mini_group": "Mini-guruh", "pair": "Juftlik", "individual": "Individual"}


@uz_twin("payroll_rates.rate_reason", fp="fba7cbb0057c")
def _rate_reason(lesson_type, before, now):
    from src.auth.payroll_engine import format_percent        # the one function that writes a percent (the Russian text uses it too)

    def shown(value):
        return format_percent(value).replace(".", ",")

    after = f"{shown(now)}%" if now is not None else "belgilanmagan"
    return f"«{LESSON_TYPE_UZ[lesson_type]}» stavkasi: {shown(before)}% → {after}"


@uz_twin("attendance_rules.marks_changed_text", fp="9dd302aefe06")
def _marks_changed_text(name, hhmm):
    return f"Belgilar oʻzgartirilgan: {u(name, data=True)}" + (f", soat {hhmm}" if hhmm else "") if name else "Belgilar allaqachon oʻzgartirilgan"


# ------------------------------------------------------------------------------------------------------------------------------ the openings file and the preview of the price base (twins_s2 rows 56-57, 137, 141-142)


@uz_twin("openings_excel.duplicate_text", fp="2b85d3b6f4c9")
def _duplicate_text(rows):
    """Rows 56-57: two rows «5- va 9-qatorlar»; three and more «bir necha marta» and «5-, 9- va 12-qatorlar» (the Russian text says «дважды» for every number)."""
    nums = [f"{r}-" for r in rows]
    listed = f"{nums[0]} va {nums[1]}" if len(nums) == 2 else ", ".join(nums[:-1]) + f" va {nums[-1]}"
    times = "ikki marta" if len(rows) == 2 else "bir necha marta"
    return f"Oʻquvchi faylda {times} uchraydi ({listed}qatorlar): hech biri qoʻllanmadi"


@uz_twin("payroll_price_base.cancel_text", fp="a71791df7a8b")
def _cancel_text(start):
    return f"{day_(start)}dagi oʻzgarish bekor qilinadi."


@uz_twin("payroll_price_base.example_text", fp="6dcc5b15dd34")
def _example_text(first, before, after):
    more = "koʻp" if after > before else "kam"
    return (f"Misol (joriy maʼlumotlar boʻyicha), {MONTHS[first.month - 1]}: jami oylik {money(before)} oʻrniga {money(after)} boʻlar edi — {money(abs(after - before))} {more}.")


# ------------------------------------------------------------------------------------------------------------------------------ the warnings of a line of the payroll (twins_s2 rows 81-83; the dictionary words of the same four sentences are the same)


@uz_twin("payroll_engine.warning_message", fp="fd5bd0eb93af")
def _warning_message(code, pending_excused=0, unpaid_due=0, include_unpaid=False):
    if code == "PERCENT_REQUIRED":
        return "Oʻqituvchining foizi koʻrsatilmagan"
    if code == "NO_FEE":
        return "Bir oylik narx belgilanmagan"
    if code == "EXCUSE_PENDING":
        return f"Tasdiqlanishini kutayotgan uzrli qoldirilgan darslar: {pending_excused}"
    if code == "UNPAID_LESSONS":
        return f"Oʻquvchi toʻlamagan darslar: {unpaid_due}" + (" (oylikka qoʻshilgan)" if include_unpaid else "")
    return None


@uz_twin("payroll_rates_service.rate_error_text", fp="7826191b08fc")
def _rate_error_text(label, message):
    """Row 86: the refusal stands after the kind of lesson with a small first letter («Guruh: foizda verguldan keyin …»); the table writes it so, the dictionary has the sentence with a capital."""
    return f"{u(label)}: {low_first(u(message))}"


# the names of the columns of the openings file inside a sentence about a cell (twins_s2 rows 58-62: the Uzbek name of the column is the one of the table)
CELL_TITLE_UZ = {"Оплачено до": "Qaysi kungacha toʻlangan", "Долг": "Qarz", "Долг на дату": "Qarz sanasi", "Осталось уроков": "Qolgan darslar"}


@uz_twin("openings_excel.cell_error_text", fp="8130aefac414")
def _cell_error_text(kind, title, value=""):
    head = CELL_TITLE_UZ.get(title)
    if head is None:
        raise Refuse("a column the table does not name")
    shown = u(value, data=True) if isinstance(value, str) else value
    if kind == "formula":
        return f"{head}: katakda qiymatsiz formula bor — faylni qiymatlar sifatida saqlang"
    if kind == "not_date":
        return f"{head}: «{shown}» — sana emas"
    if kind == "not_number":
        return f"{head}: «{shown}» — son emas"
    if kind == "not_whole":
        return f"{head}: «{shown}» — butun son emas"
    return f"{head}: son juda katta"


# ------------------------------------------------------------------------------------------------------------------------------ the check of the import (twins_s3 row 7: ``row_no`` -> «{n}-qator»)


@uz_twin("import_review_texts.row_no", fp="fc15fc5656c4")
def _row_no(n, word="строка"):
    """«строка 5» / «строку 5» / «Строки 5»: the case of the Russian word does not exist in Uzbek, the number goes in front («5-qator»)."""
    return f"{n}-qator"


@uz_twin("start_day_common.wd", fp="def7ca0f8651")
def _wd(day):
    """«пн 11.01» -> «du 11.01»: the short weekday of Uzbek, then the day and the month."""
    return f"{WEEKDAYS[day.weekday()]} {ddmm(day)}"


# ------------------------------------------------------------------------------------------------------------------------------ the lines of comparison of the check of the import (the class and the day go after a «·», the Uzbek word «sinf» after the number)


@uz_twin("import_review_view.centre_line", fp="a9d745e51741")
def _centre_line(name, where, phone, class_level, added):
    head = f"{u(name, data=True)} · " if name is not None else ""
    klass = f" · {class_level}-sinf" if class_level else ""
    day = f" · {u(added)}" if added is not None else ""
    return f"{head}{u(where, data=True)} · {u(phone)}{klass}{day}"


@uz_twin("import_review_view.row_line", fp="705bd374b3f9")
def _row_line(name, group, phone, class_level):
    head = f"{u(name, data=True)} · " if name is not None else ""
    klass = f" · {class_level}-sinf" if class_level else ""
    return f"{head}{u(group, data=True)} · {u(phone)}{klass}"


@uz_twin("import_review_view.file_line_text", fp="ce3d24ed1500")
def _file_line_text(phone, class_level, money):
    klass = f" · {class_level}-sinf" if class_level else ""
    return f"{u(phone)}{klass}{f' · {u(money)}' if money is not None else ''}"


# ------------------------------------------------------------------------------------------------------------------------------ the words of the check of the import where a number and a word stand together (own: the table has no row; the order of the dictionary of the lead is kept)


@uz_twin("import_review_texts.result_same_rows", fp="a72db82e259b")
def _result_same_rows(n):
    return "Bu qator yuqoridagi qatorning takrori deb hisoblanadi" if n == 1 else f"Bu {n} ta qator yuqoridagi qatorlarning takrori deb hisoblanadi"


@uz_twin("import_review_texts.opening_not_written", fp="c105d79deac0")
def _opening_not_written(n):
    return f"Oʻquvchi allaqachon guruhda boʻlgan qatorlarda toʻlov yoki qarz koʻrsatilgan, ular yozilmaydi — {n} ta qator"


@uz_twin("import_review_texts.same_numbered", fp="8e2bb87852c4")
def _same_numbered(i, detail):
    return f"Bu oʻsha — markazdagi {i}-oʻquvchi" + (f" ({u(detail)})" if detail else "")
