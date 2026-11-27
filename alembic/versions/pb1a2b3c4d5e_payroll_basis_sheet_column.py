"""PAYROLL-MONTH B1 (Б5, 27.11): a saved sheet of the payroll knows what the month was paid for.

Revision ID: pb1a2b3c4d5e
Revises: lr3a2b3c4d5e
Create Date: 2026-11-27

* ``payroll_sheets.basis`` (``paid`` | ``held``, NOT NULL, default ``paid``): the basis of the month when the sheet was saved; every sheet that exists is ``paid`` (the only rule there was).  The screens and the
  Excel read the basis of a month from the answer, never from the settings of the centre.
* The UPDATE OF THE DATA (B7, not a branch of compatibility): a centre that has at least one sheet or one payout gets ``payroll_basis = paid`` from ``min`` (its history was calculated so) with a line in the
  journal of the rules written by «обновление данных»; a centre without any stays without a choice (the payroll asks the owner).  A centre that already has a choice is not touched (run twice: no duplicates).
Rollback (downgrade): the choices and their journal lines are removed, the constraint and the column are dropped.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "pb1a2b3c4d5e"
down_revision: str = "lr3a2b3c4d5e"
branch_labels = None
depends_on = None

CHECK = "ck_payroll_sheets_basis"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    bind = op.get_bind()
    if "basis" not in {c["name"] for c in sa.inspect(bind).get_columns("payroll_sheets")}:
        op.add_column("payroll_sheets", sa.Column("basis", sa.String(8), nullable=False, server_default="paid"))
    op.execute(f"ALTER TABLE payroll_sheets DROP CONSTRAINT IF EXISTS {CHECK}")
    op.execute(f"ALTER TABLE payroll_sheets ADD CONSTRAINT {CHECK} CHECK (basis IN ('paid', 'held')) NOT VALID")
    op.execute(f"ALTER TABLE payroll_sheets VALIDATE CONSTRAINT {CHECK}")
    op.execute(GRANT_PAID)


GRANT_PAID = """
WITH history AS (
    SELECT o.id AS org_id FROM organizations o
    WHERE (EXISTS (SELECT 1 FROM payroll_sheets s WHERE s.org_id = o.id) OR EXISTS (SELECT 1 FROM payroll_payouts p WHERE p.org_id = o.id))
      AND NOT ((CASE jsonb_typeof(o.settings -> 'policy') WHEN 'object' THEN o.settings -> 'policy' ELSE '{}'::jsonb END) ? 'payroll_basis')
), changed AS (
    UPDATE organizations o
       SET settings = jsonb_set(
               CASE jsonb_typeof(o.settings) WHEN 'object' THEN o.settings ELSE '{}'::jsonb END, '{policy}',
               (CASE jsonb_typeof(o.settings -> 'policy') WHEN 'object' THEN o.settings -> 'policy' ELSE '{}'::jsonb END) || jsonb_build_object('payroll_basis', jsonb_build_array(
                   jsonb_build_object('from', 'min', 'value', 'paid', 'at', to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD"T"HH24:MI:SS.US')))), true)
      FROM history WHERE o.id = history.org_id
    RETURNING o.id
)
INSERT INTO org_money_audit (id, org_id, actor_id, action, occurred_at, details)
SELECT gen_random_uuid(), id, NULL, 'policy_changed', now() AT TIME ZONE 'utc',
       jsonb_build_object('section', 'payroll', 'key', 'payroll_basis', 'before', 'null'::jsonb, 'after', 'paid', 'from', 'min', 'kind', 'first', 'by', 'обновление данных',
                          'text', 'За что платим преподавателю: не выбрано → за оплаченные уроки (обновление данных: у центра уже есть зарплата)')
FROM changed
"""


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DELETE FROM org_money_audit WHERE action = 'policy_changed' AND details ->> 'section' = 'payroll'")
    op.execute("UPDATE organizations SET settings = settings #- '{policy,payroll_basis}' WHERE settings -> 'policy' ? 'payroll_basis'")
    op.execute(f"ALTER TABLE payroll_sheets DROP CONSTRAINT IF EXISTS {CHECK}")
    op.drop_column("payroll_sheets", "basis")
