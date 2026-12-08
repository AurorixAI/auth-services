"""ALGO-64 Ц-17: a lesson of a NEW weekly series (the decision «платно» + «включить», LEDGER-FREEZE В) is priced by the monthly price of the period of the student - the same ``PriceInfo`` as an ordinary lesson - and NOT by the price
of the piece «Новые уроки»: student 360 000-type price of the student, group the price of the group.  World of ``test_ledger_freeze_v_pg`` (the group «5А», 800 000 a month, 8 lessons in November): the student with an individual price
640 000 pays 640 000; the student «Аля» without one."""
import pytest

from tests.test_ledger_freeze_v_pg import add_series, hold, pair_states, row_of, D, alia_world  # noqa: F401
from tests.test_ledger_freeze_v_pg import world, fixed_today, owner, API, student, paid, stand  # noqa: F401
from tests.pg_world import needs_pg, pg_session  # noqa: F401
from tests.ops_helpers import clock  # noqa: F401

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


@pytest.mark.parametrize("base, price_expected", [("student", 640_000), ("group", 800_000)])
def test_c17_a_lesson_of_a_paid_included_series_is_priced_by_the_period_of_the_student(world, fixed_today, base, price_expected):
    """The marks of the pair on 18.11 carry the price of the PERIOD of the student (student: his 640 000, group: 800 000 of the group), never ``round_1000(800 000 / 8)`` of the piece."""
    from tests.test_payroll_pg import calc
    from types import SimpleNamespace

    g = stand(world, fixed_today)
    full = student(world, fixed_today, g, "Полный", D(2026, 10, 28))
    fixed_today(D(2026, 10, 29))
    from tests.test_pay2_api_pg import membership
    r = owner(world).put(f"{API}/org/memberships/{membership(world, full, g).id}/price-override", json={"amount": 640_000, "valid_from": "2026-11-01", "reason": "По договорённости с семьёй", "confirm_unusual": True})
    assert r.status_code == 200, r.text
    paid(world, fixed_today, full, g, 640_000, D(2026, 11, 3))
    if base == "group":
        fixed_today(D(2026, 10, 15))
        c = owner(world)
        seen = c.get(f"{API}/org/payroll/price-base").json()
        assert c.put(f"{API}/org/payroll/price-base", json={"price_base": "group", "expected": {"price_base": seen["price_base"], "pending_from": None}}).status_code == 200
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")["id"]
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [full])
    fixed_today(D(2026, 11, 27))
    sheet = calc(world, SimpleNamespace(label="2026-11"), teacher_ids=[str(world.teacher.id)])["sheets"][0]
    line = next(x for x in sheet["lines"] if x["student_id"] == str(full.id))
    series_mark = next(m for m in line["marks"] if m["date"] == "2026-11-18")
    assert (series_mark["state"], series_mark["price"], sheet["price_base"]) == ("counted", price_expected, base)
