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


# ---------------------------------------------------------------------------------------------- Б9.4
def test_the_values_of_the_basis_are_written_in_one_module_only():
    """Б9.4.  The strings ``"held"`` / ``"paid"`` that a statement about a BASIS compares or passes live in ``centre_policy`` (``BASIS_HELD`` / ``BASIS_PAID`` and the rule ``lesson_counts``); every
    other module asks the rule.  Hand: the search of ``src/auth`` (the syntax tree, not the text) finds no such string outside ``centre_policy.py``; the older uses of the words for another thing
    (the state of a make-up lesson, a payment) have no ``basis`` in their statement."""
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "src" / "auth"
    found = []
    for path in sorted(root.glob("*.py")):
        if path.name == "centre_policy.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parent = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value in ("held", "paid") and not (isinstance(parent.get(node), ast.Dict) and node in parent[node].keys):      # a KEY «paid» is a sum, not the basis
                stmt = node
                while stmt in parent and not isinstance(stmt, ast.stmt):
                    stmt = parent[stmt]
                if "basis" in ast.unparse(stmt).lower():
                    found.append(f"{path.name}:{node.lineno}: {ast.unparse(stmt)[:90]}")
    assert not found, "the basis is compared with a string outside centre_policy:\n" + "\n".join(found)


@pytest.mark.parametrize("basis, paid, counts", [("paid", True, True), ("paid", False, False), ("held", True, True), ("held", False, True)])
def test_the_one_rule_a_lesson_counts_for_the_pay(basis, paid, counts):
    """Б9.4.  Hand: «засчитано для зарплаты»: a lesson of a student who has paid counts in both bases; one of a student who has not paid counts only in ``held`` (the table above)."""
    from src.auth import centre_policy

    assert centre_policy.lesson_counts(basis, paid) is counts


# ---------------------------------------------------------------------------------------------- Б9.5
def test_the_legend_of_a_sheet_without_the_unpaid_cell_is_its_own_text_not_a_slice_of_another():
    """Б9.5.  Hand: the legend without the grey cell is the head + «пусто — ученика в группе не было» exactly (no «·» at its start, nothing cut from the middle of another string)."""
    from src.auth import payroll_export as px

    assert px.legend_line(False, show_unpaid=False) == px.LEGEND_HEAD + "пусто — ученика в группе не было"
    assert px.legend_line(False) == px.LEGEND_HEAD + px.LEGEND_GREY + " · пусто — ученика в группе не было"
    assert not hasattr(px, "HELD_NOTE")


# ---------------------------------------------------------------------------------------------- Б9.6
def test_the_hint_of_the_key_ends_with_the_whole_phrase():
    """Б9.6.  Hand: the hint of the key says «…закрытые месяцы считаются по прежнему правилу.» (the word «правилу» was missing)."""
    from src.auth import centre_policy

    assert centre_policy.KEYS[centre_policy.PAYROLL_BASIS].hint == "Новое правило начнёт действовать со следующего месяца: текущий и закрытые месяцы считаются по прежнему правилу."


def test_no_function_has_the_same_decorator_twice():
    """Б9.6.  Hand: the search of ``src/auth`` (syntax tree) finds no function with a repeated decorator (the double ``@staticmethod`` of ``_refuse_unpaid_tick``)."""
    import ast
    import pathlib

    twice = []
    for path in sorted((pathlib.Path(__file__).resolve().parents[1] / "src" / "auth").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names = [ast.unparse(d) for d in node.decorator_list]
                twice += [f"{path.name}:{node.lineno} {node.name} {n}" for n in set(names) if names.count(n) > 1]
    assert not twice, twice
