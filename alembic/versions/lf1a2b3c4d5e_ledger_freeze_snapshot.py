"""LEDGER-FREEZE А5 (08.12): the nightly snapshot keeps the numbers of a CLOSED membership - three nullable columns on ``money_reconcile_snapshots`` - and the finding invariant ``I-7``.

Revision ID: lf1a2b3c4d5e
Revises: rm1a2b3c4d5e
Create Date: 2026-12-08

* ``closed_charged`` / ``closed_debt`` / ``closed_advance``: charged, debt and advance of a membership that has NO open stay (a closed calculation), as of the night the snapshot was taken; ``NULL`` for a membership that is still
  in its group and for every row written before this revision.  The check I-7 («закрытый расчёт не сдвинулся без записи») compares them with the next night; a row with ``NULL`` has nothing to compare - the first night after the
  release only writes the numbers (no finding).
* ``ck_money_reconcile_findings_invariant`` is WIDENED by ``'I-7'`` (the same way as for I-5 and I-6).
Idempotent (a column that is there is left as it is, a constraint that has the value is left).  Rollback (downgrade): the three columns are dropped; the CHECK is not narrowed (a finding with the new value may already be stored - the
rule of the migrations of I-5 and I-6; an old reader ignores it).
"""
from __future__ import annotations

import re

import sqlalchemy as sa
from alembic import op

revision: str = "lf1a2b3c4d5e"
down_revision: str = "rm1a2b3c4d5e"
branch_labels = None
depends_on = None

TABLE = "money_reconcile_snapshots"
COLUMNS = ("closed_charged", "closed_debt", "closed_advance")
FINDINGS, CHECK, VALUE = "money_reconcile_findings", "ck_money_reconcile_findings_invariant", "I-7"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}
    for name in COLUMNS:
        if name not in have:
            op.add_column(TABLE, sa.Column(name, sa.BigInteger(), nullable=True))
    definition = op.get_bind().execute(
        sa.text("SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid WHERE t.relname = :t AND c.conname = :n"), {"t": FINDINGS, "n": CHECK},
    ).scalar()
    live = re.findall(r"'([^']+)'", definition or "")
    if live and VALUE not in live:
        listed = ", ".join(f"'{v}'" for v in [*live, VALUE])
        op.execute(f"ALTER TABLE {FINDINGS} DROP CONSTRAINT {CHECK}")
        op.execute(f"ALTER TABLE {FINDINGS} ADD CONSTRAINT {CHECK} CHECK (invariant IN ({listed})) NOT VALID")
        op.execute(f"ALTER TABLE {FINDINGS} VALIDATE CONSTRAINT {CHECK}")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}
    for name in reversed(COLUMNS):
        if name in have:
            op.drop_column(TABLE, name)
