"""PAYROLL-MONTH B1 / Б9.1: the basis of a MONTH is ``pay_basis`` (``paid`` | ``held``) and ``pay_basis_words`` in every answer of a month; ``basis`` stays only where it means something else
(``payout.basis``: ``fresh`` | ``saved``; the settings read ``GET /org/payroll/basis``).  The field is REQUIRED in every model: a forgotten pass must fail here, not say «за оплаченные» in silence.

Hand: six month models (SheetOut, SheetBrief, MonthOverview, CalculateResponse, MyMonth, MonthSeed), each has both fields, both required, and none has a field ``basis``."""
import dataclasses

import pytest

from src.auth import my_payroll_router, payroll_schemas
from src.auth.payroll_service import MonthSeed

PYDANTIC = [payroll_schemas.SheetOut, payroll_schemas.SheetBrief, payroll_schemas.MonthOverview, payroll_schemas.CalculateResponse, my_payroll_router.MyMonth]


@pytest.mark.parametrize("model", PYDANTIC, ids=lambda m: m.__name__)
def test_a_month_model_names_the_basis_pay_basis_and_requires_it(model):
    fields = model.model_fields
    assert "basis" not in fields, "the name of the basis of a month is pay_basis (payout.basis means fresh|saved)"
    for name in ("pay_basis", "pay_basis_words"):
        assert name in fields and fields[name].is_required(), f"{model.__name__}.{name} must be a required field (no default)"


def test_the_seed_of_a_month_has_pay_basis_without_a_default():
    by_name = {f.name: f for f in dataclasses.fields(MonthSeed)}
    assert "basis" not in by_name and "pay_basis" in by_name
    assert by_name["pay_basis"].default is dataclasses.MISSING and by_name["pay_basis"].default_factory is dataclasses.MISSING


def test_the_payout_state_keeps_its_own_basis():
    """``payout.basis`` is ``fresh`` | ``saved`` - another meaning, the name stays."""
    assert "basis" in payroll_schemas.PayoutState.model_fields
