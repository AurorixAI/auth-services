"""Revision ``rm1a2b3c4d5e`` (TEACHER-PAYROLL step 2): ONE new table ``lesson_remarks`` - the CHECKs, the partial unique indexes, the foreign key of the group without a cascade, up / down / up.

Hand (a centre, a teacher, a group, November 2026):
  * a row «по занятию» (group + date + lesson id) and a row «урока нет в списке» (all three empty) are fine; two of three set is not;
  * the date must be inside ``month``; the text has 3 or more letters after the trim; the state is ``open`` / ``resolved``; a resolved row has who and when, an open one has not;
  * ONE open remark per (author, group, lesson, date): the second open one fails, an open one beside a resolved one is fine; ONE open «no lesson» remark per (author, month);
  * ONE key of idempotency per centre (the same key in another centre is fine, a row without a key may repeat);
  * the group cannot be deleted while a remark names it (no cascade); the centre can (its remarks go with it);
  * the way down drops the table and nothing else, the way up again makes it empty."""
import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from src.core.db_timezone import utc_connect_args
from tests.test_k2_1_migration_pg import BASE_URL, config, version

DB_NAME = "a5_auth_lesson_remarks_migrations"
BEFORE, HEAD = "pb1a2b3c4d5e", "rm1a2b3c4d5e"
ORG, ORG2 = "aaaaaaaa-0000-4000-8000-00000000000a", "bbbbbbbb-0000-4000-8000-00000000000b"
USER, GROUP = "dddddddd-0000-4000-8000-00000000000d", "eeeeeeee-0000-4000-8000-00000000000e"
KEY = "11111111-1111-4111-8111-111111111111"
pytestmark = pytest.mark.skipif(not BASE_URL, reason="Requires isolated a5_auth_migrations PostgreSQL")


@pytest.fixture
def engine(monkeypatch):
    base = make_url(BASE_URL)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT", connect_args=utc_connect_args(BASE_URL))
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {DB_NAME} WITH (FORCE)"))
        c.execute(text(f"CREATE DATABASE {DB_NAME}"))
    url = base.set(database=DB_NAME).render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", url)
    eng = create_engine(url, connect_args=utc_connect_args(url))
    yield eng
    eng.dispose()
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {DB_NAME} WITH (FORCE)"))
    admin.dispose()


def seed(c):
    for org in (ORG, ORG2):
        c.execute(text("INSERT INTO organizations (id, name, org_type, status) VALUES (:i, 'C', 'center', 'active')"), {"i": org})
    c.execute(text("INSERT INTO users (id, email, password_hash, first_name, last_name, role, must_change_password) VALUES (:u, 'rm@m1.invalid', 'x', 'A', 'B', 'teacher', false)"), {"u": USER})
    c.execute(text("INSERT INTO groups (id, org_id, name, class_level, created_at) VALUES (:g, :o, 'Математика 7', 7, now())"), {"g": GROUP, "o": ORG})


def add(c, *, org=ORG, month="2026-11", group=GROUP, day="2026-11-04", lesson="lesson-wed", body="Урок не вошёл", status="open", key=None, resolved=False):
    c.execute(text(
        "INSERT INTO lesson_remarks (id, org_id, author_id, month, group_id, lesson_date, lesson_id, text, status, idempotency_key, resolved_by, resolved_at) "
        "VALUES (gen_random_uuid(), :o, :u, :m, :g, :d, :l, :t, :s, :k, CASE WHEN :r THEN CAST(:u AS uuid) END, CASE WHEN :r THEN now() END)"),
        {"o": org, "u": USER, "m": month, "g": group, "d": day, "l": lesson, "t": body, "s": status, "k": key, "r": resolved})


def refused(engine, **kw):
    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            add(c, **kw)


def test_up_down_up_the_table_and_nothing_else(engine):
    cfg = config()
    command.upgrade(cfg, BEFORE)
    assert "lesson_remarks" not in inspect(engine).get_table_names()
    tables_before = set(inspect(engine).get_table_names())
    command.upgrade(cfg, HEAD)
    assert version(engine) == HEAD and "lesson_remarks" in inspect(engine).get_table_names()
    assert set(inspect(engine).get_table_names()) - tables_before == {"lesson_remarks"}                      # ONE new table
    assert {i["name"] for i in inspect(engine).get_indexes("lesson_remarks")} >= {
        "uq_lesson_remarks_open_lesson", "uq_lesson_remarks_open_no_lesson", "uq_lesson_remarks_idem", "ix_lesson_remarks_org_month_status", "ix_lesson_remarks_author_created"}
    with engine.begin() as c:
        seed(c)
        add(c)
    command.downgrade(cfg, BEFORE)
    assert version(engine) == BEFORE and set(inspect(engine).get_table_names()) == tables_before              # the way down drops the table, the others stand
    command.upgrade(cfg, HEAD)
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM lesson_remarks")).scalar_one() == 0
        assert c.execute(text("SELECT count(*) FROM groups")).scalar_one() == 1                                # the groups and the users the remarks pointed at are untouched


def test_the_upgrade_twice_changes_nothing(engine):
    """Idempotent: a table and the indexes that are there are left as they are (a database built by ``create_all`` and stamped back)."""
    import importlib.util
    from pathlib import Path

    cfg = config()
    command.upgrade(cfg, HEAD)
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "rm1a2b3c4d5e_lesson_remarks.py"
    spec = importlib.util.spec_from_file_location("rm1_revision", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    with engine.begin() as c:
        with Operations.context(MigrationContext.configure(c)):
            module.upgrade()
    assert len(inspect(engine).get_indexes("lesson_remarks")) == 5


def test_the_checks_say_no(engine):
    command.upgrade(config(), HEAD)
    with engine.begin() as c:
        seed(c)
        add(c)                                                                                              # a remark by a lesson
        add(c, group=None, day=None, lesson=None, month="2026-11")                                          # «урока нет в списке»
    refused(engine, status="closed")
    refused(engine, month="2026-13")
    refused(engine, month="2026-1", day="2026-1-04")
    refused(engine, body="  а ")                                                                            # 1 letter after the trim
    refused(engine, body="ab ")
    refused(engine, day=None)                                                                               # two of three
    refused(engine, lesson=None)
    refused(engine, group=None)
    refused(engine, day="2026-12-01")                                                                       # the date is outside the month
    refused(engine, status="resolved", resolved=False, day="2026-11-05", lesson="a")                        # resolved without who and when
    refused(engine, status="open", resolved=True, day="2026-11-05", lesson="b")                             # open with who and when
    with engine.begin() as c:
        add(c, body="abc", day="2026-11-05", lesson="c")                                                    # three letters is enough
        add(c, body="x" * 500, day="2026-11-05", lesson="d")


def test_one_open_remark_per_lesson_and_one_open_no_lesson_remark_per_month(engine):
    command.upgrade(config(), HEAD)
    with engine.begin() as c:
        seed(c)
        add(c)
    refused(engine)                                                                                         # the same lesson, open again
    with engine.begin() as c:
        add(c, status="resolved", resolved=True)                                                            # a resolved one beside the open one
        add(c, status="resolved", resolved=True)                                                            # and another: the history is not limited
        add(c, day="2026-11-06", lesson="lesson-fri")                                                       # another lesson
        add(c, lesson="one-off-1")                                                                          # another lesson id on the same day
        add(c, group=None, day=None, lesson=None)                                                           # no lesson
        add(c, group=None, day=None, lesson=None, month="2026-10")                                          # no lesson, another month
        add(c, group=None, day=None, lesson=None, status="resolved", resolved=True)
    refused(engine, group=None, day=None, lesson=None)                                                      # the second open «no lesson» of November


def test_the_key_of_idempotency_is_one_per_centre(engine):
    command.upgrade(config(), HEAD)
    with engine.begin() as c:
        seed(c)
        add(c, key=KEY)
        add(c, org=ORG2, group=None, day=None, lesson=None, key=KEY)                                        # the same key in another centre
        add(c, day="2026-11-06", lesson="x", key=None)
        add(c, day="2026-11-07", lesson="x", key=None)                                                      # no key: may repeat
    refused(engine, day="2026-11-09", lesson="y", key=KEY)


def test_the_group_has_no_cascade_and_the_centre_has(engine):
    command.upgrade(config(), HEAD)
    with engine.begin() as c:
        seed(c)
        add(c)
    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(text("DELETE FROM groups WHERE id = :g"), {"g": GROUP})
    with engine.begin() as c:
        c.execute(text("DELETE FROM lesson_remarks"))
        add(c)
        c.execute(text("UPDATE lesson_remarks SET org_id = :o2, group_id = NULL, lesson_date = NULL, lesson_id = NULL"), {"o2": ORG2})
        c.execute(text("DELETE FROM organizations WHERE id = :o"), {"o": ORG2})
        assert c.execute(text("SELECT count(*) FROM lesson_remarks")).scalar_one() == 0                     # the centre took its remarks with it


def test_the_chain_ends_at_the_remarks():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(config())
    assert script.get_heads() == ["pp1a2b3c4d5e"] and script.get_revision(HEAD).down_revision == BEFORE


def test_the_open_no_lesson_remark_is_one_per_centre_author_and_month(engine):
    """Review 02.12, item 1: the same author, the same month, two centres - two open «no lesson» remarks are fine; the second in the same centre is not."""
    command.upgrade(config(), HEAD)
    with engine.begin() as c:
        seed(c)
        add(c, group=None, day=None, lesson=None)
        add(c, org=ORG2, group=None, day=None, lesson=None)                                                 # the same author and month in the other centre
    refused(engine, group=None, day=None, lesson=None)
    refused(engine, org=ORG2, group=None, day=None, lesson=None)


def test_the_model_is_the_migration_indexes_and_the_default_of_created_at(engine):
    """Review 02.12, item 6: what the model says (``create_all`` of a test or a new database) is what the migration builds: the columns and the uniqueness of every index, the default of ``created_at``."""
    from src.models.auth import LessonRemark

    command.upgrade(config(), HEAD)
    built = {i["name"]: (list(i["column_names"]), bool(i["unique"])) for i in inspect(engine).get_indexes("lesson_remarks")}
    modelled = {i.name: ([c.name for c in i.columns], bool(i.unique)) for i in LessonRemark.__table__.indexes}
    assert built == modelled
    assert built["uq_lesson_remarks_open_no_lesson"][0] == ["org_id", "author_id", "month"]
    with engine.connect() as c:
        stored = c.execute(text("SELECT column_default FROM information_schema.columns WHERE table_name = 'lesson_remarks' AND column_name = 'created_at'")).scalar_one()
    default = LessonRemark.__table__.c.created_at.server_default
    assert default is not None and stored.replace("::text", "").replace(" ", "") == str(default.arg).replace(" ", "")
