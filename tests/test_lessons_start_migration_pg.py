"""Revision ``ls1a2b3c4d5e`` (ALGO-95): the journal of the group (``group_audit``) accepts ``lessons_start_set`` and ``lessons_start_confirmed``; up / down / up; the rollback never erases a line already written."""
import pytest
from alembic import command
from sqlalchemy import text

from tests.test_k2_1_migration_pg import BASE_URL, config, engine, version  # noqa: F401  (engine is a fixture)

REVISION, BEFORE = "ls1a2b3c4d5e", "pp1a2b3c4d5e"
pytestmark = [pytest.mark.skipif(not BASE_URL, reason="Requires isolated a5_auth_migrations PostgreSQL"), pytest.mark.time_limit(300)]


def definition(engine):
    with engine.connect() as c:
        return c.execute(text("SELECT pg_get_constraintdef(oid), convalidated FROM pg_constraint WHERE conname = 'ck_group_audit_action'")).one()


def write(engine, action):
    """One line of the journal of a group (the foreign keys are switched off for the session: the table is the subject, not the people)."""
    with engine.begin() as c:
        c.execute(text("SET LOCAL session_replication_role = replica"))
        c.execute(text("INSERT INTO group_audit (id, org_id, group_id, actor_id, actor_role, action, snapshot, created_at) VALUES "
                       f"(gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'owner', '{action}', '{{}}', now())"))


def test_the_revision_sits_on_top_of_the_one_of_the_production():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(config())
    assert script.get_heads() == [REVISION] and script.get_revision(REVISION).down_revision == BEFORE


def test_up_down_up_the_new_actions_are_accepted_and_a_written_line_survives_the_rollback(engine):
    cfg = config()
    command.upgrade(cfg, BEFORE)
    assert "lessons_start_set" not in definition(engine)[0]
    with pytest.raises(Exception):
        write(engine, "lessons_start_set")
    command.upgrade(cfg, REVISION)
    assert version(engine) == REVISION
    text_, valid = definition(engine)
    assert valid is True and "'lessons_start_set'" in text_ and "'lessons_start_confirmed'" in text_ and "'lesson_added'" in text_ and "'student_transferred'" in text_          # widened, nothing lost
    write(engine, "lessons_start_set")
    write(engine, "lessons_start_confirmed")
    command.downgrade(cfg, BEFORE)
    assert version(engine) == BEFORE
    text_, valid = definition(engine)
    assert "lessons_start_set" not in text_ and valid is False          # NOT VALID: the two lines stay, only new rows are constrained
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM group_audit WHERE action IN ('lessons_start_set', 'lessons_start_confirmed')")).scalar() == 2
    with pytest.raises(Exception):
        write(engine, "lessons_start_set")
    command.upgrade(cfg, REVISION)
    command.upgrade(cfg, REVISION)                                # repeating is harmless
    text_, valid = definition(engine)
    assert valid is True and "'lessons_start_set'" in text_
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM group_audit WHERE action IN ('lessons_start_set', 'lessons_start_confirmed')")).scalar() == 2


def test_the_model_and_the_migration_say_the_same(engine):
    """The CHECK built from the models (a database made by ``create_all``) lists the same actions as the one the migration writes."""
    import re

    from src.models.auth import GroupAudit

    command.upgrade(config(), REVISION)
    mig = set(re.findall(r"'([a-z_]+)'", definition(engine)[0]))
    model = next(c for c in GroupAudit.__table__.constraints if getattr(c, "name", None) == "ck_group_audit_action")
    assert set(re.findall(r"'([a-z_]+)'", str(model.sqltext))) == mig
