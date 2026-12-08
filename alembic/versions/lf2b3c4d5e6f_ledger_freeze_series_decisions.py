"""LEDGER-FREEZE В1 (08.12): the table of the decisions about a weekly slot (a series) + a record for every slot that is already there and is not of the original schedule.

Revision ID: lf2b3c4d5e6f
Revises: lf1a2b3c4d5e
Create Date: 2026-12-08

* ``lesson_series_decisions``: one row per weekly slot of a group (``group_id`` + ``lesson_id`` is unique): ``students`` = ``wait`` / ``free`` / ``paid``, ``payroll`` = ``wait`` / ``include`` / ``none``, who added and who decided and when.
* DATA: every weekly slot that already stands in ``groups.schedule`` and is NOT of the original schedule of its group (its ``validFrom`` is later than the earliest ``validFrom`` of the group plus one day - the rule of
  ``schedule_rules.ORIGINAL_SCHEDULE_DAYS``) gets the row ``students = free`` / ``payroll = include``: the teacher does not lose the money that the open month already shows, the students are not charged for what was free until now.  The migration
  writes NO money table (a payment, a charge, a journal of money, a payroll sheet): only this table.  Idempotent: a slot that has a row keeps it (``ON CONFLICT DO NOTHING``), a table that is there is not created again.
Rollback (downgrade): the table is dropped.
"""
from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "lf2b3c4d5e6f"
down_revision: str = "lf1a2b3c4d5e"
branch_labels = None
depends_on = None

TABLE = "lesson_series_decisions"
ORIGINAL_SCHEDULE_DAYS = 1      # the same number as ``schedule_rules.ORIGINAL_SCHEDULE_DAYS`` (a migration does not import the code it migrates away from)
BUSINESS_UTC_OFFSET_HOURS = 5    # the business clock of the product: Asia/Tashkent, UTC+5 with no summer time (``business_clock``)


def _valid_from(slot: dict, created_at) -> str:
    value = slot.get("validFrom")
    if isinstance(value, str) and len(value) == 10:
        return value
    return "0001-01-01" if created_at is None else (created_at + timedelta(hours=BUSINESS_UTC_OFFSET_HOURS)).date().isoformat()      # a slot with no validFrom: the day the group was written down (``legacy_valid_from``)


def _lesson_id(group_id, slot: dict) -> str:
    """The id of a slot as ``AuthService._lesson_id_for_slot`` reads it (a slot of an old writer has none: the id is made of the group, the day and the start)."""
    return str(slot.get("id") or f"lesson-{group_id}-{slot.get('day_of_week') or slot.get('dayOfWeek', 1)}-{slot.get('start_time') or slot.get('startTime', '10:00')}")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    bind = op.get_bind()
    if TABLE not in sa.inspect(bind).get_table_names():
        op.create_table(
            TABLE,
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("org_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("group_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("groups.id", ondelete="CASCADE"), nullable=False),
            sa.Column("lesson_id", sa.String(100), nullable=False),
            sa.Column("students", sa.String(8), nullable=False, server_default="wait"),
            sa.Column("payroll", sa.String(8), nullable=False, server_default="wait"),
            sa.Column("added_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("added_at", sa.DateTime(), nullable=False),
            sa.Column("students_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("students_at", sa.DateTime(), nullable=True),
            sa.Column("payroll_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("payroll_at", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("group_id", "lesson_id", name="uq_lesson_series_decisions_slot"),
            sa.CheckConstraint("students IN ('wait', 'free', 'paid')", name="ck_lesson_series_decisions_students"),
            sa.CheckConstraint("payroll IN ('wait', 'include', 'none')", name="ck_lesson_series_decisions_payroll"),
        )
        op.create_index("idx_lesson_series_decisions_org", TABLE, ["org_id"])
    now = sa.text("(now() AT TIME ZONE 'utc')")
    stamp = bind.execute(sa.select(now)).scalar()
    insert = sa.text(
        f"INSERT INTO {TABLE} (id, org_id, group_id, lesson_id, students, payroll, added_at, students_at, payroll_at) "
        "VALUES (:id, :org, :group, :lesson, 'free', 'include', :at, :at, :at) ON CONFLICT (group_id, lesson_id) DO NOTHING")
    for group_id, org_id, schedule, created_at in bind.execute(sa.text("SELECT id, org_id, schedule, created_at FROM groups WHERE schedule IS NOT NULL AND jsonb_typeof(schedule::jsonb) = 'array'")):
        slots = [s for s in (schedule or []) if isinstance(s, dict)]
        if not slots:
            continue
        firsts = {_lesson_id(group_id, s): _valid_from(s, created_at) for s in slots}
        original_until = (date.fromisoformat(min(firsts.values())) + timedelta(days=ORIGINAL_SCHEDULE_DAYS)).isoformat()
        for lesson_id, first in firsts.items():
            if first > original_until:
                bind.execute(insert, {"id": uuid4(), "org": org_id, "group": group_id, "lesson": lesson_id, "at": stamp})


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    if TABLE in sa.inspect(op.get_bind()).get_table_names():
        op.drop_index("idx_lesson_series_decisions_org", table_name=TABLE)
        op.drop_table(TABLE)
