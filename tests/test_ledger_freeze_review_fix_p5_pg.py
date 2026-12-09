"""LEDGER-FREEZE review П5 (09.12): ONE refusal «месяц закрыт» for a change of the money rules (the price of a group, the price of a student, the type of lessons, the decision on a series).

The four places and their exact words go through the routes in ``test_ledger_freeze_closed_sheets_pg`` (price, student price, type of lessons - ``refused_as_closed``), ``test_ledger_freeze_review_fix_p1_pg``
(the first price, its cancelling) and ``test_ledger_freeze_review_fix_p3_pg`` (the decision on a series).  Here: ``can_reopen`` follows the right of the ROLE to the reopening (the right of the route
``reopen_payroll_period``), the words without a name of a teacher, and the word «тип занятий» of the product (no «вид занятий» in the words of the server)."""
import pathlib
from datetime import date

import pytest

from src.auth.closed_period import ClosedPeriods, month_first
from tests.ops_helpers import closed_sheet, grant_money_right, needs_pg, pg_session  # noqa: F401  (fixture)
from tests.payf_helpers import build_org

pytestmark = [needs_pg, pytest.mark.time_limit(120)]

TAIL = "Сначала переоткройте месяц — это делает владелец или администратор с доступом к деньгам."


def test_p5_1_can_reopen_is_the_right_of_the_role_of_the_reopening_route(pg_session):
    """Hand: the route of the reopening is ``require_payments_access`` = the owner always, an administrator when the owner allowed it, a teacher never.  The refusal says it per ACTOR: owner true; admin false
    until the right is given, then true; teacher false; nobody false."""
    w = build_org(pg_session)
    periods = ClosedPeriods.of(w.db, w.org.id)
    grant_money_right(w, False)
    assert (periods.can_reopen(w.owner.id), periods.can_reopen(w.admin.id), periods.can_reopen(w.A.id), periods.can_reopen(None)) == (True, False, False, False)
    grant_money_right(w, True)
    assert (periods.can_reopen(w.owner.id), periods.can_reopen(w.admin.id), periods.can_reopen(w.A.id)) == (True, True, False)


def test_p5_2_the_words_and_the_fields_of_the_refusal_with_and_without_a_name(pg_session):
    """Hand: the sheet of teacher A of November saved 03.12 -> «Это изменение меняет зарплату за ноябрь 2026 (<Фамилия И.>), а она уже сохранена 03.12.2026. Сначала переоткройте месяц …»; the fields: month
    2026-11, can_reopen of the actor, teacherId, teacherName, closedOn 2026-12-03, sheetId.  A teacher whose name is unknown: no brackets."""
    from uuid import uuid4

    from src.auth.closed_period import ClosedMonth

    w = build_org(pg_session)
    grant_money_right(w, False)
    closed_sheet(w, w.A, date(2026, 11, 1), saved="2026-12-03 10:00")
    periods = ClosedPeriods.of(w.db, w.org.id)
    closed = periods.closed_for([w.A.id], date(2026, 11, 10))
    assert closed is not None
    text, fields = periods.month_refusal(closed, w.admin.id)
    name = fields["teacherName"]
    assert name and text == f"Это изменение меняет зарплату за ноябрь 2026 ({name}), а она уже сохранена 03.12.2026. {TAIL}"
    assert (fields["month"], fields["can_reopen"], fields["teacherId"], fields["closedOn"], fields["sheetId"]) == ("2026-11", False, str(w.A.id), "2026-12-03", str(closed.sheet_id))
    assert periods.month_refusal(closed, w.owner.id)[1]["can_reopen"] is True
    nobody = ClosedMonth(uuid4(), month_first(date(2026, 11, 1)), date(2026, 12, 3), closed.sheet_id)
    assert periods.month_refusal(nobody, w.owner.id)[0] == f"Это изменение меняет зарплату за ноябрь 2026, а она уже сохранена 03.12.2026. {TAIL}"
    err = periods.month_conflict(closed, w.owner.id)
    assert err.status_code == 409 and err.detail["code"] == "PERIOD_CLOSED" and err.detail["message"].endswith(TAIL)


def test_p5_3_the_word_of_the_product_is_the_type_of_lessons_not_the_kind():
    """The window of the screen is «Тип занятий»: the words of the server never say «вид занятий» (the change of ``2d048b0`` is taken back)."""
    root = pathlib.Path(__file__).resolve().parents[1] / "src"
    found = [str(p.relative_to(root)) for p in root.rglob("*.py") if any(f in p.read_text(encoding="utf-8") for f in ("вид занятий", "вида занятий", "виду занятий", "Вид занятий"))]
    assert found == []
