"""ALGO-64 (09.12): a saved sheet of the payroll knows what price the percent was taken from.

Revision ID: pp1a2b3c4d5e
Revises: lf2b3c4d5e6f
Create Date: 2026-12-09

* ``payroll_sheets.price_base`` (``student`` | ``group``, NOT NULL, default ``student``): the base of the month when the sheet was saved; every sheet that exists is ``student`` (the only rule there was).
  The revisions of a sheet do not get the column; no money table is touched.  The rule itself (``payroll_price_base``) lives in the settings of the centre.
Rollback (downgrade): the constraint and the column are dropped (the rule values in the settings of the centre are removed with their journal lines).
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "pp1a2b3c4d5e"
down_revision: str = "lf2b3c4d5e6f"
branch_labels = None
depends_on = None

CHECK = "ck_payroll_sheets_price_base"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    bind = op.get_bind()
    if "price_base" not in {c["name"] for c in sa.inspect(bind).get_columns("payroll_sheets")}:
        op.add_column("payroll_sheets", sa.Column("price_base", sa.String(8), nullable=False, server_default="student"))
    op.execute(f"ALTER TABLE payroll_sheets DROP CONSTRAINT IF EXISTS {CHECK}")
    op.execute(f"ALTER TABLE payroll_sheets ADD CONSTRAINT {CHECK} CHECK (price_base IN ('student', 'group')) NOT VALID")
    op.execute(f"ALTER TABLE payroll_sheets VALIDATE CONSTRAINT {CHECK}")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DELETE FROM org_money_audit WHERE action = 'policy_changed' AND details ->> 'key' = 'payroll_price_base'")
    op.execute("UPDATE organizations SET settings = settings #- '{policy,payroll_price_base}' WHERE settings -> 'policy' ? 'payroll_price_base'")
    op.execute(f"ALTER TABLE payroll_sheets DROP CONSTRAINT IF EXISTS {CHECK}")
    op.drop_column("payroll_sheets", "price_base")
