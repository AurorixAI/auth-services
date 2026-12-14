"""Revision ``pp1a2b3c4d5e`` (ALGO-64): ``payroll_sheets.price_base`` (``student`` | ``group``, NOT NULL, default ``student``, CHECK); up, down and up again; no money table is written; the rule values of the settings go with the downgrade, their lines of the
journal STAY (ALGO-72 А2), the basis of the payroll stays."""
import pytest
from alembic import command
from sqlalchemy import inspect, text

from tests.test_k2_1_migration_pg import BASE_URL, config, engine, version  # noqa: F401  (engine is a fixture)

REVISION, BEFORE = "pp1a2b3c4d5e", "lf2b3c4d5e6f"
ORG = "00000000-0000-0000-0000-0000000000e1"
pytestmark = [pytest.mark.skipif(not BASE_URL, reason="Requires isolated a5_auth_migrations PostgreSQL"), pytest.mark.time_limit(300)]
MONEY = ("student_payments", "org_money_audit", "payroll_sheets", "membership_pauses")


def column(engine):
    with engine.connect() as c:
        return c.execute(text("SELECT is_nullable, column_default FROM information_schema.columns WHERE table_name = 'payroll_sheets' AND column_name = 'price_base'")).first()


def check_exists(engine):
    with engine.connect() as c:
        return bool(c.execute(text("SELECT 1 FROM pg_constraint WHERE conname = 'ck_payroll_sheets_price_base'")).first())


def test_up_down_up_the_column_the_check_and_the_rule_values(engine):
    cfg = config()
    command.upgrade(cfg, BEFORE)
    assert column(engine) is None
    with engine.begin() as c:
        c.execute(text(f"INSERT INTO organizations (id, name, org_type, status, settings) VALUES ('{ORG}', 'PB', 'center', 'active', "
                       "CAST('{\"policy\": {\"payroll_basis\": [{\"from\": \"min\", \"value\": \"held\"}], \"payroll_price_base\": [{\"from\": \"2027-01-01\", \"value\": \"group\"}]}}' AS jsonb))"))
        c.execute(text(f"INSERT INTO org_money_audit (id, org_id, action, occurred_at, details) VALUES (gen_random_uuid(), '{ORG}', 'policy_changed', now(), CAST('{{\"section\": \"payroll\", \"key\": \"payroll_price_base\"}}' AS jsonb))"))
        c.execute(text(f"INSERT INTO org_money_audit (id, org_id, action, occurred_at, details) VALUES (gen_random_uuid(), '{ORG}', 'policy_changed', now(), CAST('{{\"section\": \"payroll\", \"key\": \"payroll_basis\"}}' AS jsonb))"))
    with engine.connect() as c:
        before = {t: c.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in MONEY}
    command.upgrade(cfg, "head")
    assert version(engine) == REVISION and "price_base" in {x["name"] for x in inspect(engine).get_columns("payroll_sheets")}
    nullable, default = column(engine)
    assert nullable == "NO" and "student" in (default or "") and check_exists(engine)
    with engine.connect() as c:
        assert {t: c.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in MONEY} == before          # a money table is not written
    command.downgrade(cfg, BEFORE)
    assert version(engine) == BEFORE and column(engine) is None and not check_exists(engine)
    with engine.connect() as c:
        settings = c.execute(text(f"SELECT settings FROM organizations WHERE id = '{ORG}'")).scalar()
        keys = [r[0] for r in c.execute(text(f"SELECT details ->> 'key' FROM org_money_audit WHERE org_id = '{ORG}'"))]
    assert "payroll_price_base" not in settings["policy"] and "payroll_basis" in settings["policy"]
    assert sorted(keys) == ["payroll_basis", "payroll_price_base"]                      # the journal of the choice is not erased by the rollback
    command.upgrade(cfg, "head")
    assert version(engine) == REVISION and check_exists(engine)
    with engine.connect() as c:
        again = sorted(r[0] for r in c.execute(text(f"SELECT details ->> 'key' FROM org_money_audit WHERE org_id = '{ORG}'")))
    assert again == ["payroll_basis", "payroll_price_base"]                              # and the second roll-up does not duplicate it
    command.upgrade(cfg, "head")                                                       # repeating is harmless
    command.stamp(cfg, BEFORE)
    command.upgrade(cfg, "head")                                                       # the revision runs again over the column that is there
    assert version(engine) == REVISION and check_exists(engine)
