"""LEDGER-FREEZE, правки после проверки кода, П2 (LESSONS 241): the nightly reconciliation (I-7 «закрытый расчёт изменился без записи», I-2 «покрытие») is explained by a line of the journal of money (``org_money_audit``) only
by the ADDRESS of the line - the table ``money_reconcile.EXPLAINS_*``:  the way the centre counts the money explains every student; a debt confirmed (or taken back) explains the memberships it NAMES; a decision about a
series explains the memberships of ITS group; the pay of the teachers, the rules of the payroll / lessons and the lines of the check itself explain nobody.

The world of ``test_money_reconcile_i7_pg`` (the clock 20.11.2026): the SILENT shift is a price of the group edited in place (no record of the paths of the money says why); the line of the journal is written AFTER the
night that took the snapshot, in the shape the code writes it (the payout needs a saved sheet of a teacher and the debt a confirmed correction - both are other packs; the guard below reads the code for every action it writes)."""
import ast
import pathlib
from datetime import date
from uuid import uuid4

import pytest

from src.auth import business_clock as bc
from src.auth import money_journal_actions as actions
from src.auth import money_reconcile as mr
from src.models.auth import OrgMoneyAudit

from tests.pg_world import ensure_billing, give_group_price, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_money_reconcile_i7_pg import closed_world, i2, i7
from tests.test_payments_service_pg import mid, pay
from tests.test_pay2_api_pg import API, fixed_today, owner  # noqa: F401  (fixture)

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "auth"


def line(world, action, details):
    world.db.add(OrgMoneyAudit(org_id=world.org.id, actor_id=world.owner.id, action=action, occurred_at=bc.utc_now(), details=details))
    world.db.commit()


# each case: (the action, the details of the line as the code writes it, who the line explains in this world: "all" / "m0" / "group" / "nobody")
def cases(world, m0, m1):
    group = str(world.group.id)
    debt = lambda member: {"text": "Долг после исправления", "what": "пауза", "groupId": group, "studentId": str(uuid4()), "membershipId": str(member), "total": 100_000, "debts": [{"membershipId": str(member), "debt": 100_000}], "students": []}
    return {
        "payout_created": (actions.PAYOUT_CREATED, {"payout_id": str(uuid4()), "sheet_id": str(uuid4()), "teacher_id": str(uuid4()), "amount": 500_000, "text": "Выплата"}, "nobody"),
        "payout_voided": (actions.PAYOUT_VOIDED, {"payout_id": str(uuid4()), "amount": 500_000, "text": "Выплата отменена"}, "nobody"),
        "series_of_another_group": (actions.SERIES_DECIDED, {"text": "Решение", "groupId": str(uuid4()), "lessonId": "lesson-x", "students": {"from": "free", "to": "paid"}, "payroll": {"from": None, "to": "include"}, "total": 0}, "nobody"),
        "series_of_this_group": (actions.SERIES_DECIDED, {"text": "Решение", "groupId": group, "lessonId": "lesson-x", "students": {"from": "free", "to": "paid"}, "payroll": {"from": None, "to": "include"}, "total": 0}, "group"),
        "debt_after_schedule_of_this_membership": (actions.DEBT_AFTER_SCHEDULE, debt(m0), "m0"),
        "debt_after_schedule_of_another_membership": (actions.DEBT_AFTER_SCHEDULE, debt(m1), "nobody"),
        "lessons_start_of_another_group": (actions.LESSONS_START_CHANGED, {"text": "Начало занятий", "groupId": str(uuid4()), "from": "2027-01-15", "to": "2027-01-11", "total": 0}, "nobody"),
        "lessons_start_of_this_group": (actions.LESSONS_START_CHANGED, {"text": "Начало занятий", "groupId": group, "from": "2027-01-15", "to": "2027-01-11", "total": 0}, "group"),
        "policy_payroll_basis": (actions.POLICY_CHANGED, {"section": "payroll", "key": "payroll_basis", "before": None, "after": "held", "text": "Основа зарплаты"}, "nobody"),
        "openings_state": ("openings_state_changed", {"before": "pending", "after": "done", "text": "Запуск учёта завершён"}, "nobody"),
        "debt_of_this_membership": (actions.DEBT_CONFIRMED, debt(m0), "m0"),
        "debt_after_mark_of_this_membership": (actions.DEBT_AFTER_MARK, debt(m0), "m0"),
        "debt_undone_of_this_membership": (actions.DEBT_CONFIRMED_UNDONE, {"text": "Долг снят", "what": "пауза", "membershipId": str(m0), "debt": 100_000, "groupId": group}, "m0"),
        "recalc_removed_of_this_membership": (actions.RECALC_REMOVED, {"text": "Перерасчёт снят", "groupId": group, "debts": [{"membershipId": str(m0), "debt": 1}], "students": []}, "m0"),
        "debt_of_another_membership": (actions.DEBT_CONFIRMED, debt(m1), "nobody"),
        "billing_regime_changed": ("billing_regime_changed", {"text": "Способ счёта"}, "all"),
        "pay_due_changed": ("pay_due_changed", {"text": "Срок оплаты"}, "all"),
        "centre_cancel_recalc_changed": ("centre_cancel_recalc_changed", {"before": False, "after": True, "text": "Перерасчёт"}, "all"),
        "accounting_start_changed": ("accounting_start_changed", {"before": "2026-09-01", "after": "2026-10-01", "text": "Начало учёта"}, "all"),
    }


@pytest.mark.parametrize("name", ["payout_created", "payout_voided", "series_of_another_group", "series_of_this_group", "debt_after_schedule_of_this_membership", "debt_after_schedule_of_another_membership", "lessons_start_of_another_group", "lessons_start_of_this_group", "policy_payroll_basis", "openings_state", "debt_of_this_membership",
                                                      "debt_after_mark_of_this_membership", "debt_undone_of_this_membership", "recalc_removed_of_this_membership", "debt_of_another_membership",
                                                      "billing_regime_changed", "pay_due_changed", "centre_cancel_recalc_changed", "accounting_start_changed"])
def test_i7_a_closed_calculation_that_moved_in_silence_is_explained_only_by_a_line_addressed_to_it(world, fixed_today, name):
    """I-7: the closed calculation of the student who LEFT moves in silence (the price of the group edited in place) AFTER the first night.  A line of the journal written after that night: the ones addressed to him (his
    membership named; his group; the whole centre) explain it - no finding; the pay of a teacher, a decision about a series of ANOTHER group, a rule of the payroll, a debt of ANOTHER membership, the flag of the launch explain
    nothing - the finding I-7 of his membership is there."""
    s0, m0 = closed_world(world, fixed_today)
    action, details, who = cases(world, m0, mid(world, world.students[1]))[name]
    assert i7(mr.run(world.db, apply=True, only=[world.org.id])) == []
    give_group_price(world.db, world.group, 600_000)
    line(world, action, details)
    found = i7(mr.run(world.db, apply=True, only=[world.org.id]))
    assert [i["key"] for i in found] == ([] if who in ("all", "m0", "group") else [f"membership:{m0}"]), (name, found)


@pytest.mark.parametrize("name", ["payout_created", "series_of_another_group", "series_of_this_group", "debt_after_schedule_of_this_membership", "debt_after_schedule_of_another_membership", "lessons_start_of_another_group", "lessons_start_of_this_group", "policy_payroll_basis", "debt_of_this_membership", "debt_of_another_membership", "billing_regime_changed"])
def test_i2_the_coverage_that_moved_in_silence_is_explained_only_by_a_line_addressed_to_it(world, fixed_today, name):
    """I-2: the student who is IN the group paid 450 000, the coverage moves in silence (the price edited in place).  The same lines, the same answers: addressed to him (membership, group, centre) - explained; the others - the finding I-2."""
    fixed_today(date(2026, 11, 20))
    ensure_billing(world)
    s0 = world.students[0]
    m0 = mid(world, s0)
    pay(world, s0, amount=450_000)
    action, details, who = cases(world, m0, mid(world, world.students[1]))[name]
    mr.run(world.db, apply=True, only=[world.org.id])
    give_group_price(world.db, world.group, 300_000)
    line(world, action, details)
    found = i2(mr.run(world.db, apply=True, only=[world.org.id]))
    assert [i["key"] for i in found] == ([] if who in ("all", "m0", "group") else [f"membership:{m0}"]), (name, found)


def test_i7_the_real_change_of_the_way_the_centre_counts_explains_every_student(world, fixed_today):
    """I-7 through the route of the product: the owner switches «перерасчёт за уроки, отменённые центром» (a line ``centre_cancel_recalc_changed`` is written by the settings, not by the test); the closed calculation that moved
    in silence is explained as before the change of the table (the whole centre)."""
    s0, m0 = closed_world(world, fixed_today)
    mr.run(world.db, apply=True, only=[world.org.id])
    give_group_price(world.db, world.group, 600_000)
    r = owner(world).put(f"{API}/org/settings/payments", json={"centre_cancel_recalc": True})
    assert r.status_code == 200, r.text
    assert world.db.query(OrgMoneyAudit).filter_by(org_id=world.org.id, action="centre_cancel_recalc_changed").count() == 1
    assert i7(mr.run(world.db, apply=True, only=[world.org.id])) == []


# ------------------------------------------------------------------------------------------------------------ the guard: every line the code writes is in the table
def _constants(tree):
    return {t.id: node.value.value for node in ast.walk(tree) if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) for t in node.targets if isinstance(t, ast.Name)}


def _written_actions():
    """Every ``action`` the code of ``src/auth`` writes into ``org_money_audit``: ``OrgMoneyAudit(action=...)`` (a literal, a name of ``money_journal_actions`` or of the module), the tuples of
    ``audit.append(("...", {...}))`` of the settings and the names given to ``self._journal(row, NAME, ...)`` of the payouts."""
    found = {}
    for path in sorted(SRC.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "OrgMoneyAudit(" not in source:
            continue
        tree = ast.parse(source)
        local = {**{k: v for k, v in vars(actions).items() if isinstance(v, str)}, **_constants(tree)}

        def resolve(node):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return [node.value]
            if isinstance(node, ast.Name):
                return [local[node.id]] if node.id in local else []
            if isinstance(node, ast.IfExp):
                return resolve(node.body) + resolve(node.orelse)
            return []

        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "OrgMoneyAudit":
                for kw in node.keywords:
                    if kw.arg == "action":
                        for value in resolve(kw.value):
                            found.setdefault(value, set()).add(path.name)
            if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "append" and getattr(node.func.value, "id", None) == "audit" and node.args and isinstance(node.args[0], ast.Tuple):
                for value in resolve(node.args[0].elts[0]):
                    found.setdefault(value, set()).add(path.name)
            if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "_journal" and len(node.args) >= 2:
                for value in resolve(node.args[1]):
                    found.setdefault(value, set()).add(path.name)
    return found


def test_every_line_the_code_writes_into_the_journal_of_money_is_in_the_table_of_the_reconciliation():
    """A new action of ``org_money_audit`` without a row in ``EXPLAINS_*`` is a red test (it would explain nobody - or, before this table, everybody).  The table lists nothing the code does not write (a dead row is noise), and the
    four lists do not share an action."""
    written = _written_actions()
    table = (mr.EXPLAINS_CENTRE, mr.EXPLAINS_NAMED_MEMBERSHIPS, mr.EXPLAINS_GROUP, mr.EXPLAINS_NOBODY)
    listed = [a for part in table for a in part]
    assert len(listed) == len(set(listed)), "an action is in two lists"
    assert {"billing_regime_changed", "pay_due_changed", "centre_cancel_recalc_changed", "accounting_start_changed", "openings_state_changed", actions.PAYOUT_CREATED, actions.PAYOUT_VOIDED, actions.ACCEPTED, actions.REBASELINED,
            actions.POLICY_CHANGED, actions.DEBT_CONFIRMED, actions.DEBT_AFTER_MARK, actions.DEBT_CONFIRMED_UNDONE, actions.SERIES_DECIDED, actions.LESSONS_START_CHANGED, actions.DEBT_AFTER_SCHEDULE} <= set(written), sorted(written)      # the scan sees every place
    assert set(written) - set(listed) == set(), {a: sorted(files) for a, files in written.items() if a not in listed}
    assert set(listed) - set(written) == {actions.RECALC_REMOVED}, set(listed) - set(written)          # Д-2а 2.3: ``recalc_removed_with_debt`` is NOT written any more; the old lines in the databases are still read and explained (the one row that is on purpose)
