"""TEACHER-PAYROLL step 2 (02.12): «Сообщить о неточности» - one new table ``lesson_remarks``.

Revision ID: rm1a2b3c4d5e
Revises: pb1a2b3c4d5e
Create Date: 2026-12-02

* ``lesson_remarks``: a remark of a teacher about a lesson of his month (or «урока нет в списке»), the SNAPSHOT of the lesson (name of the group, start, end), the text (3-500), the state
  ``open`` / ``resolved``, the reply of the owner, who and when resolved it, the idempotency key.  The foreign key to the group has NO cascade (the snapshot outlives the group).
* CHECKs: the state, the month format, the length of the text, the lesson is all-or-none (group, date, lesson id), the date is inside the month, a resolved row has who and when (an open one has not).
* Indexes: the partial unique one open remark per (author, group, lesson, date) and one open «no lesson» remark per (centre, author, month); the unique key of idempotency per centre; the list of the owner
  ``(org_id, month, status)``; the count per day ``(author_id, created_at)``.
Idempotent (a table / an index that is there is left as it is).  Rollback (downgrade): the table is dropped; no other table is touched.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "rm1a2b3c4d5e"
down_revision: str = "pb1a2b3c4d5e"
branch_labels = None
depends_on = None

TABLE = "lesson_remarks"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    bind = op.get_bind()
    uuid = postgresql.UUID(as_uuid=True)
    if TABLE not in set(sa.inspect(bind).get_table_names()):
        op.create_table(
            TABLE,
            sa.Column("id", uuid, primary_key=True),
            sa.Column("org_id", uuid, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("author_id", uuid, sa.ForeignKey("users.id"), nullable=False),
            sa.Column("month", sa.String(7), nullable=False),
            sa.Column("group_id", uuid, sa.ForeignKey("groups.id"), nullable=True),
            sa.Column("lesson_date", sa.String(10), nullable=True),
            sa.Column("lesson_id", sa.String(100), nullable=True),
            sa.Column("group_name", sa.String(255), nullable=True),
            sa.Column("start_time", sa.String(5), nullable=True),
            sa.Column("end_time", sa.String(5), nullable=True),
            sa.Column("text", sa.String(500), nullable=False),
            sa.Column("status", sa.String(8), nullable=False, server_default="open"),
            sa.Column("reply", sa.String(500), nullable=True),
            sa.Column("resolved_by", uuid, sa.ForeignKey("users.id"), nullable=True),
            sa.Column("resolved_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("timezone('utc', now())")),
            sa.Column("idempotency_key", uuid, nullable=True),
            sa.CheckConstraint("status IN ('open', 'resolved')", name="ck_lesson_remarks_status"),
            sa.CheckConstraint("month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="ck_lesson_remarks_month"),
            sa.CheckConstraint("char_length(btrim(text)) >= 3", name="ck_lesson_remarks_text"),
            sa.CheckConstraint("(group_id IS NULL) = (lesson_date IS NULL) AND (group_id IS NULL) = (lesson_id IS NULL)", name="ck_lesson_remarks_lesson_all_or_none"),
            sa.CheckConstraint("lesson_date IS NULL OR substr(lesson_date, 1, 7) = month", name="ck_lesson_remarks_date_in_month"),
            sa.CheckConstraint("(status = 'open') = (resolved_at IS NULL) AND (status = 'open') = (resolved_by IS NULL)", name="ck_lesson_remarks_resolved_all_or_none"),
        )
    existing = {i["name"] for i in sa.inspect(bind).get_indexes(TABLE)}
    for name, cols, where in (
        ("uq_lesson_remarks_open_lesson", ["author_id", "group_id", "lesson_id", "lesson_date"], "status = 'open'"),
        ("uq_lesson_remarks_open_no_lesson", ["org_id", "author_id", "month"], "status = 'open' AND group_id IS NULL"),
        ("uq_lesson_remarks_idem", ["org_id", "idempotency_key"], "idempotency_key IS NOT NULL"),
    ):
        if name not in existing:
            op.create_index(name, TABLE, cols, unique=True, postgresql_where=sa.text(where))
    for name, cols in (("ix_lesson_remarks_org_month_status", ["org_id", "month", "status"]), ("ix_lesson_remarks_author_created", ["author_id", "created_at"])):
        if name not in existing:
            op.create_index(name, TABLE, cols)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
