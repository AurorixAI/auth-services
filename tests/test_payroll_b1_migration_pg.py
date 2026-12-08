"""Revision ``pb1a2b3c4d5e`` (PAYROLL-MONTH B1, Б5 + Б7): ``payroll_sheets.basis`` and the UPDATE OF THE DATA: a centre that has a sheet gets ``paid`` from ``min`` (with a line in the journal of the rules
by «обновление данных»), a centre without one stays without a choice, a centre that already chose is not touched; running it again changes nothing (no duplicates); the way down removes the choices and
their lines and the column; up / down / up.

Hand: three centres - ``A`` has a sheet and no choice, ``B`` has nothing, ``C`` has a sheet and has CHOSEN ``held`` (from 2026-12-01 after ``paid``).  After the update: A: ONE version
``[{from: min, value: paid}]`` and ONE journal line (section payroll, before null, after paid, by «обновление данных»); B: no ``policy`` at all; C: its two versions, no new line.  The sheet of A is ``paid``
(the default of the column) and the basis of every month of A, read the way the code reads it, is ``paid`` (2020-01, 2026-11, 2031-05)."""
from datetime import date

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from src.auth import centre_policy
from src.core.db_timezone import utc_connect_args
from tests.test_k2_1_migration_pg import BASE_URL, config, version

DB_NAME = "a5_auth_payroll_basis_migrations"
BEFORE, HEAD = "lr3a2b3c4d5e", "pb1a2b3c4d5e"
A, B, C = "aaaaaaaa-0000-4000-8000-00000000000a", "bbbbbbbb-0000-4000-8000-00000000000b", "cccccccc-0000-4000-8000-00000000000c"
USER = "dddddddd-0000-4000-8000-00000000000d"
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


CHOSEN_BY_C = '{"policy": {"payroll_basis": [{"from": "min", "value": "paid", "at": "2026-10-01T00:00:00"}, {"from": "2026-12-01", "value": "held", "at": "2026-11-26T00:00:00"}]}}'


def seed(c):
    for org, name in ((A, "A"), (B, "B"), (C, "C")):
        c.execute(text("INSERT INTO organizations (id, name, org_type, status) VALUES (:i, :n, 'center', 'active')"), {"i": org, "n": name})
    c.execute(text("UPDATE organizations SET settings = CAST(:s AS jsonb) WHERE id = :i"), {"s": CHOSEN_BY_C, "i": C})
    c.execute(text("INSERT INTO users (id, email, password_hash, first_name, last_name, role, must_change_password) VALUES (:u, 'pb@m1.invalid', 'x', 'A', 'B', 'teacher', false)"), {"u": USER})
    for org, month in ((A, "2026-10-01"), (C, "2026-10-01")):
        c.execute(text("INSERT INTO payroll_sheets (id, org_id, teacher_id, period_month, source_fingerprint, created_by, updated_by) VALUES (gen_random_uuid(), :o, :u, :m, 'x', :u, :u)"),
                  {"o": org, "u": USER, "m": month})


def basis_versions(c, org):
    return c.execute(text("SELECT settings -> 'policy' -> 'payroll_basis' FROM organizations WHERE id = :i"), {"i": org}).scalar()


def journal(c, org):
    return c.execute(text("SELECT details FROM org_money_audit WHERE org_id = :i AND action = 'policy_changed'"), {"i": org}).scalars().all()


def test_up_down_up_the_data_update_and_the_column(engine):
    cfg = config()
    command.upgrade(cfg, BEFORE)
    with engine.begin() as c:
        seed(c)
    assert "basis" not in {col["name"] for col in inspect(engine).get_columns("payroll_sheets")}
    command.upgrade(cfg, HEAD)
    assert version(engine) == HEAD
    with engine.connect() as c:
        (versions_a,), lines_a = [basis_versions(c, A)], journal(c, A)
        assert [{k: v for k, v in x.items() if k != "at"} for x in versions_a] == [{"from": "min", "value": "paid"}]
        assert len(lines_a) == 1 and lines_a[0]["by"] == "обновление данных" and lines_a[0]["section"] == "payroll" and lines_a[0]["before"] is None and lines_a[0]["after"] == "paid"
        assert lines_a[0]["text"].startswith("За что платим преподавателю: не выбрано → за оплаченные уроки") and "вычет" not in lines_a[0]["text"].lower()
        assert c.execute(text("SELECT settings -> 'policy' FROM organizations WHERE id = :i"), {"i": B}).scalar() is None and journal(c, B) == []
        assert [{k: v for k, v in x.items() if k != "at"} for x in basis_versions(c, C)] == [{"from": "min", "value": "paid"}, {"from": "2026-12-01", "value": "held"}] and journal(c, C) == []
        assert c.execute(text("SELECT basis FROM payroll_sheets WHERE org_id = :i"), {"i": A}).scalar() == "paid"
        # the basis of every month of A, read the way the code reads it
        key = centre_policy.KEYS[centre_policy.PAYROLL_BASIS]
        assert [centre_policy.value_of(versions_a, key, d) for d in (date(2020, 1, 1), date(2026, 11, 1), date(2031, 5, 1))] == ["paid"] * 3
    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(text("UPDATE payroll_sheets SET basis = 'both' WHERE org_id = :i"), {"i": A})
    command.downgrade(cfg, BEFORE)
    with engine.connect() as c:
        assert basis_versions(c, A) is None and journal(c, A) == [] and basis_versions(c, C) is None            # the way down removes every choice and its line
        assert "basis" not in {col["name"] for col in inspect(engine).get_columns("payroll_sheets")}
    command.upgrade(cfg, HEAD)
    with engine.connect() as c:
        # the way down took the owner's choice of C with it (a rollback of the feature); C has a sheet, so the second way up gives it ``paid`` like A; B (nothing) stays without
        assert len(basis_versions(c, A)) == 1 and len(journal(c, A)) == 1 and len(basis_versions(c, C)) == 1 and len(journal(c, C)) == 1 and basis_versions(c, B) is None


def test_running_the_update_twice_writes_nothing_new(engine):
    """Hand: after ``upgrade`` the same ``UPDATE`` run once more (a repeated deploy) finds A already chosen: still ONE version and ONE line."""
    import importlib.util
    from pathlib import Path

    cfg = config()
    command.upgrade(cfg, BEFORE)
    with engine.begin() as c:
        seed(c)
    command.upgrade(cfg, HEAD)
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "pb1a2b3c4d5e_payroll_basis_sheet_column.py"
    spec = importlib.util.spec_from_file_location("pb1_revision", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.begin() as c:
        c.execute(text(module.GRANT_PAID))
    with engine.connect() as c:
        assert len(basis_versions(c, A)) == 1 and len(journal(c, A)) == 1 and len(journal(c, C)) == 0


def test_pb1_sits_on_lr3_and_the_revision_of_the_remarks_on_top_of_it():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(config())
    assert script.get_heads() == ["lf1a2b3c4d5e"] and script.get_revision("rm1a2b3c4d5e").down_revision == HEAD and script.get_revision(HEAD).down_revision == BEFORE


@pytest.mark.parametrize("settings", ['{"policy": null}', '{"policy": null, "payroll": {"divisor": 12}}', 'null'], ids=["policy-json-null", "policy-null-and-other-keys", "settings-json-null"])
def test_a_json_null_in_the_settings_is_an_empty_block_not_an_array(engine, settings):
    """Б9.6.  Hand: a centre D has a sheet and ``settings`` = ``{"policy": null}`` (a JSON ``null`` is NOT an SQL NULL: ``COALESCE`` keeps it and ``null || object`` makes an array).  After the update:
    ``policy`` is an OBJECT with ONE key ``payroll_basis`` = ``[{from: min, value: paid}]`` (the other keys of the settings stay), ONE line of the journal; the code reads ``paid`` for every month."""
    cfg = config()
    command.upgrade(cfg, BEFORE)
    with engine.begin() as c:
        c.execute(text("INSERT INTO organizations (id, name, org_type, status) VALUES (:i, 'D', 'center', 'active')"), {"i": A})
        c.execute(text("UPDATE organizations SET settings = CAST(:s AS jsonb) WHERE id = :i"), {"s": settings, "i": A})
        c.execute(text("INSERT INTO users (id, email, password_hash, first_name, last_name, role, must_change_password) VALUES (:u, 'pb@m1.invalid', 'x', 'A', 'B', 'teacher', false)"), {"u": USER})
        c.execute(text("INSERT INTO payroll_sheets (id, org_id, teacher_id, period_month, source_fingerprint, created_by, updated_by) VALUES (gen_random_uuid(), :o, :u, '2026-10-01', 'x', :u, :u)"), {"o": A, "u": USER})
    command.upgrade(cfg, HEAD)
    with engine.connect() as c:
        block = c.execute(text("SELECT settings -> 'policy' FROM organizations WHERE id = :i"), {"i": A}).scalar()
        assert isinstance(block, dict) and list(block) == ["payroll_basis"], block
        assert [{k: v for k, v in x.items() if k != "at"} for x in block["payroll_basis"]] == [{"from": "min", "value": "paid"}] and len(journal(c, A)) == 1
        if "payroll" in settings:
            assert c.execute(text("SELECT settings -> 'payroll' ->> 'divisor' FROM organizations WHERE id = :i"), {"i": A}).scalar() == "12"
        assert centre_policy.value_of(block["payroll_basis"], centre_policy.KEYS[centre_policy.PAYROLL_BASIS], date(2026, 11, 1)) == "paid"
