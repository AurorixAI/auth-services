"""ALGO-95 (20.12): «Начало занятий группы» - the journal of the group learns two actions.

Revision ID: ls1a2b3c4d5e
Revises: pp1a2b3c4d5e
Create Date: 2026-12-20

* ``group_audit``: the action CHECK (``ck_group_audit_action``) also accepts ``lessons_start_set`` (the start of the lessons of the group was moved: who, from which date to which, the days that moved) and
  ``lessons_start_confirmed`` (the answer «no, it did not work earlier»: the same date, written down, the question is not asked again).  NOT VALID, then VALIDATE (no long exclusive lock).
* No table, no column, no money row is touched; the line of the journal of money (``org_money_audit.action``) has no CHECK.

Rollback (downgrade): the old CHECK comes back as NOT VALID - the lines already written stay (the journal is not erased, ALGO-72), only new rows are constrained.  Repeating the up and the down is harmless.
"""
from __future__ import annotations

from alembic import op

revision: str = "ls1a2b3c4d5e"
down_revision: str = "pp1a2b3c4d5e"
branch_labels = None
depends_on = None

TABLE, CHECK = "group_audit", "ck_group_audit_action"
OLD = ("action IN ('created', 'updated', 'teacher_changed', 'student_archived', 'student_restored', 'group_price_set', 'membership_price_set', 'group_price_cancelled', "
       "'membership_price_cancelled', 'payment_writeoff', 'payment_writeoff_void', 'payment_refund', 'payment_refund_void', 'membership_pause_set', 'membership_pause_void', "
       "'opening_balance_set', 'opening_balance_void', 'group_lesson_type_set', 'student_left_group', 'group_archived', 'group_restored', 'lesson_teacher_set', "
       "'lesson_teacher_cleared', 'day_off_voided', 'lesson_restored', 'lesson_cancelled', 'one_off_created', 'one_off_money_decided', 'exam_release_pending', "
       "'exam_release_done', 'payment_void', 'payment_replace', 'payment_file_removed', 'student_transferred', 'lesson_added')")
NEW = OLD[:-1] + ", 'lessons_start_set', 'lessons_start_confirmed')"


def _replace(definition: str, *, validate: bool) -> None:
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CHECK}")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {CHECK} CHECK ({definition}) NOT VALID")
    if validate:
        op.execute(f"ALTER TABLE {TABLE} VALIDATE CONSTRAINT {CHECK}")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _replace(NEW, validate=True)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _replace(OLD, validate=False)          # NOT VALID: the lines of the two new actions that are already written stay; the journal is never erased
