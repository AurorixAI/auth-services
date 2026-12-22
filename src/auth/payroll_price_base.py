"""ALGO-64 (С1, С5): the rule «От какой цены считаем зарплату» - its row of the settings (read, write with ``expected``, withdraw a waiting change) and the block «что изменится» of its window (the preview).

ONE mechanism of the rules of a centre (``centre_policy``): this module is the words and the locks of the key ``payroll_price_base``, never a second copy of the mechanism.  Any change, the first included, acts from the 1st day of
the NEXT month (the key has a default, so there is no «first choice»: ``PolicyKey.first_correctable`` is false and ``update`` never asks whether anything is written).  The write takes the lock of the basis
(``payroll-basis:{org}``) EXCLUSIVE - a save and a recalculation of a sheet hold it shared - and reads «today» after it, so a change at 23:59:59 of the last day of a month and a save at 00:00:01 of the next one meet in one order only.

The preview writes nothing and reads no saved sheet: the numbers come from the live calculation of the last whole month twice (``_collect`` with the base asked), nothing is saved."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List, Optional
from uuid import UUID

from src.models.auth import Group, StudentGroup

from . import centre_policy, payments_texts as tx, payroll_engine as engine, payroll_rates, pricing
from .ops_rules import conflict
from .payroll_service import BASIS_CHANGED_TEXT, PayrollBasisRequired, PayrollService, month_label, since_line_text, since_text_of
from . import payment_status as ps

NBSP = tx.NBSP
LABEL = "От какой цены считаем зарплату"
MODAL_TITLE = "От какой цены считаем зарплату?"
SAME_REASON = "Выберите другой вариант"
KEEP_BUTTON = "Оставить как сейчас"
EXAMPLE_LINE = f"Пример: группа 450{NBSP}000, ученик платит 360{NBSP}000, преподаватель получает 50{NBSP}%"
CARDS = {
    centre_policy.PRICE_BASE_STUDENT: ("От цены ученика", "Процент считается от того, что платит ученик. Индивидуальная цена меняет и зарплату преподавателя.", f"За урок 15{NBSP}000{NBSP}сум"),
    centre_policy.PRICE_BASE_GROUP: ("От цены группы", "Процент считается от цены группы. Индивидуальная цена ученика зарплату преподавателя не меняет.", f"За урок 18{NBSP}750{NBSP}сум"),
}


def example_lead(first: date) -> str:
    """«Пример за ноябрь по текущим данным»: the month in the accusative (for an inanimate masculine noun it is the nominative: «за ноябрь», «за март»)."""
    return f"Пример за {tx.MONTHS_NOMINATIVE[first.month - 1]} по текущим данным"


def _day_words(first: date) -> str:
    """«1 января»: the day a change acts from (always the 1st)."""
    return f"1{NBSP}{tx.MONTHS_GENITIVE[first.month - 1]}"


def price_change_text(start: date, current: date) -> str:
    """«Начнёт действовать с 1 января. Декабрь и прошлые месяцы не меняются.» from the first day of the next month and the current month (plain values: a twin writes the Uzbek)."""
    return f"Начнёт действовать с {_day_words(start)}. {tx.MONTHS_NOMINATIVE[current.month - 1].capitalize()} и прошлые месяцы не меняются."


def cancel_text(start: date) -> str:
    """«Смена с 1 января отменится.»: the first day of the waiting change (plain value: a twin writes the Uzbek)."""
    return f"Смена с {_day_words(start)} отменится."


def example_text(first: date, before: int, after: int) -> str:
    """«Пример за ноябрь по текущим данным: зарплата 4 440 000 вместо 4 125 000 сум, на 315 000 больше.»: the first day of the month and the two sums (plain values: a twin writes the Uzbek)."""
    sum_ = f"{NBSP}сум"
    more = "больше" if after > before else "меньше"
    return (f"{example_lead(first)}: зарплата {tx.num(after)} вместо {tx.num(before)}{sum_}, на {tx.num(abs(after - before))} {more}.")


class PriceBaseService(PayrollService):
    KEY = centre_policy.PAYROLL_PRICE_BASE

    # ---------------------------------------------------------------------------------------------------------- the row
    def view(self, org_id: str) -> Dict[str, Any]:
        """``GET /org/payroll/price-base``: the value in force now, since when, the change that waits, the words of the row and of the window - all of them the server's."""
        key = centre_policy.KEYS[self.KEY]
        today = ps.business_today()
        state = centre_policy.CentrePolicy.of(self.db, org_id).month_view(self.KEY, today)
        current, start = today.replace(day=1), centre_policy.next_month_start(today)
        value, since, pending = state["value"], state["since"], state["pending"]
        since_text = since_text_of(since)
        words = key.words(value)
        out: Dict[str, Any] = {
            "label": LABEL, "price_base": value, "words": words, "since": None if since is None else month_label(since), "since_text": since_text, "pending": None,
            "current_month": month_label(current), "change_from": month_label(start), "change_from_text": centre_policy.month_words(start), "change_immediate": False,
            "change_text": self.change_text(today), "change_button": f"Изменить с {_day_words(start)}", "modal_title": MODAL_TITLE, "current_line": f"Сейчас: {words}",
            "example_line": EXAMPLE_LINE, "same_reason": SAME_REASON,
            "since_line": since_line_text(words, since_text), "pending_line": None, "cancel_label": None,
            "options": [{"value": v, "words": key.words(v), "title": CARDS[v][0], "text": CARDS[v][1], "example": CARDS[v][2]} for v in key.allowed]}
        if pending is not None:
            day = _day_words(pending["from"])
            out["pending"] = {"price_base": pending["value"], "words": key.words(pending["value"]), "from_month": month_label(pending["from"]), "from_text": centre_policy.month_words(pending["from"]), "from_day_text": day}
            out["pending_line"] = f"С {day}: {key.words(pending['value'])}"
            out["cancel_label"] = f"Отменить смену с {day}"
        return out

    @staticmethod
    def change_text(today: date) -> str:
        """«Начнёт действовать с 1 января. Декабрь и прошлые месяцы не меняются.»"""
        return price_change_text(centre_policy.next_month_start(today), today.replace(day=1))

    @staticmethod
    def _seen_of(view: Dict[str, Any]) -> Dict[str, Any]:
        return {"price_base": view["price_base"], "pending_from": None if view["pending"] is None else view["pending"]["from_month"]}

    def set(self, org_id: str, actor_id: str, value: str, expected: Dict[str, Any]) -> Dict[str, Any]:
        """``PUT /org/payroll/price-base``: the owner's alone (the route).  The lock of the basis is taken first (exclusive), then the row of the centre, and «today» is read AFTER them; ``expected`` is what the owner saw: if
        the rule is different now, 409 ``PAYROLL_PRICE_BASE_CHANGED`` with the current state and nothing is written.  The value in force written while a change waits changes NOTHING (the owner withdraws a change with
        ``DELETE …/pending``).  One key per call."""
        centre_policy.check_value(self.KEY, value)
        self._lock_basis(org_id, shared=False)
        self._lock_org_row(org_id)
        view = self.view(org_id)
        if self._seen_of(view) != expected:
            self.db.rollback()
            raise conflict("PAYROLL_PRICE_BASE_CHANGED", BASIS_CHANGED_TEXT, current=view)
        centre_policy.update(self.db, org_id, actor_id, {self.KEY: value}, nothing_written=lambda: False)
        return self.view(org_id)

    def cancel_pending(self, org_id: str, actor_id: str, from_month: str) -> Dict[str, Any]:
        """``DELETE /org/payroll/price-base/pending?from=YYYY-MM``: withdraw the waiting change that starts in exactly this month; none (it has started or was withdrawn): 409 with the current state."""
        self._lock_basis(org_id, shared=False)
        if not centre_policy.cancel_pending(self.db, org_id, actor_id, self.KEY, from_month):
            raise conflict("PAYROLL_PRICE_BASE_CHANGED", BASIS_CHANGED_TEXT, current=self.view(org_id))
        return self.view(org_id)

    # ---------------------------------------------------------------------------------------------------------- the preview
    def preview(self, org_id: str, value: str) -> Dict[str, Any]:
        """``GET /org/payroll/price-base/preview?value=``: what the change to ``value`` means - the lines of the window.  WRITES NOTHING and reads no saved sheet."""
        centre_policy.check_value(self.KEY, value)
        today = ps.business_today()
        state = centre_policy.CentrePolicy.of(self.db, org_id).month_view(self.KEY, today)
        now, pending = state["value"], state["pending"]
        out: Dict[str, Any] = {"value": value, "same": value == now, "cancels": False, "button": f"Изменить с {_day_words(centre_policy.next_month_start(today))}", "change_text": None, "students": 0,
                               "students_text": None, "example_text": None, "groups_without_price": 0, "groups_text": None, "lines": []}
        if value == now:
            if pending is not None:
                text = cancel_text(pending["from"])
                out.update(cancels=True, button=KEEP_BUTTON, change_text=text, lines=[text])
            return out
        out["change_text"] = self.change_text(today)
        lines = [out["change_text"]]
        students, groups_missing = self._individual_prices(org_id, today)
        out["students"] = students
        if students:
            out["students_text"] = f"У {students}{NBSP}{'ученика' if students % 10 == 1 and students % 100 != 11 else 'учеников'} сейчас индивидуальная цена."
            lines.append(out["students_text"])
            out["example_text"] = self._example(org_id, today, now, value)
            if out["example_text"]:
                lines.append(out["example_text"])
        else:
            out["students_text"] = "Учеников с индивидуальной ценой сейчас нет: зарплата не изменится."
            lines.append(out["students_text"])
        if value == centre_policy.PRICE_BASE_GROUP and groups_missing:
            out["groups_without_price"] = groups_missing
            where = f"В {groups_missing}{NBSP}{'группе' if groups_missing % 10 == 1 and groups_missing % 100 != 11 else 'группах'}"
            out["groups_text"] = f"{where} цена группы не задана: там зарплата считается от цены ученика."
            lines.append(out["groups_text"])
        out["lines"] = lines
        return out

    def _individual_prices(self, org_id: str, today: date) -> "tuple[int, int]":
        """``(the number of DIFFERENT students who have an individual price in force today that is not the price of the group, the number of groups with active students that have no price of their own)``."""
        rows = (self.db.query(StudentGroup.id, StudentGroup.group_id, StudentGroup.student_id).join(Group, Group.id == StudentGroup.group_id)
                .filter(Group.org_id == org_id, Group.status == "active", StudentGroup.is_active.is_(True)).all())
        if not rows:
            return 0, 0
        books = pricing.load_books(self.db, {r.group_id for r in rows}, {r.id for r in rows})
        students = set()
        for row in rows:
            price = books.price(row.id, row.group_id, today)
            if price.source == pricing.SOURCE_OVERRIDE and price.group_amount is not None and price.amount != price.group_amount:
                students.add(row.student_id)
        missing = sum(1 for gid in {r.group_id for r in rows} if books.group_price(gid, today) is None)
        return len(students), missing

    def _month_total(self, org_id: str, first: date, last: date, base: str) -> int:
        """The sum of the whole centre for a month by the live calculation under ``base`` - nothing is saved (the rates of the month, no ticks)."""
        seed = self._collect(org_id, first, last, price_base=base)
        book = payroll_rates.load_book(self.db, org_id, list(seed.teachers))
        return sum(engine.sheet_total(self._render(teacher, book.percents_at(tid, first), {}, seed.divisor)) for tid, teacher in seed.teachers.items())

    def _example(self, org_id: str, today: date, now: str, value: str) -> Optional[str]:
        """«Пример за ноябрь по текущим данным: зарплата 4 440 000 вместо 4 125 000 сум, на 315 000 больше.»: the last whole month, by TWO calculations (a free student with a debt has other states of lessons in the two bases, not only
        another price).  ``None``: the centre has not chosen what it pays for, the month is before the accounting, the sums are equal."""
        from .billing_start import accounting_start_of

        last = today.replace(day=1) - timedelta(days=1)
        first = last.replace(day=1)
        if last < accounting_start_of(self.db, org_id):
            return None
        try:
            before, after = self._month_total(org_id, first, last, now), self._month_total(org_id, first, last, value)
        except PayrollBasisRequired:
            return None
        if before == after:
            return None
        return example_text(first, before, after)
