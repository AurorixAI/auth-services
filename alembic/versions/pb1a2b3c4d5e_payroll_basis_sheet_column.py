"""PAYROLL-MONTH B1 (Б5, 27.11): a saved sheet of the payroll knows what the month was paid for.

Revision ID: pb1a2b3c4d5e
Revises: lr3a2b3c4d5e
Create Date: 2026-11-27

* ``payroll_sheets.basis`` (``paid`` | ``held``, NOT NULL, default ``paid``): the basis of the month when the sheet was saved; every sheet that exists is ``paid`` (the only rule there was).  The screens and the
  Excel read the basis of a month from the answer, never from the settings of the centre.
Rollback (downgrade): the constraint and the column are dropped.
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


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"ALTER TABLE payroll_sheets DROP CONSTRAINT IF EXISTS {CHECK}")
    op.drop_column("payroll_sheets", "basis")
