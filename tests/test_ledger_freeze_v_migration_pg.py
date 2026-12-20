"""Revision ``lf2b3c4d5e6f`` (LEDGER-FREEZE В): the table of the decisions about weekly slots; the record «ученикам бесплатно / в зарплату включить» for the slots that are not of the original schedule; up / down / up; idempotent; no write to a money table."""
import json

import pytest
from alembic import command
from sqlalchemy import inspect, text

from tests.test_k2_1_migration_pg import BASE_URL, config, engine, version  # noqa: F401  (engine is a fixture)

REVISION, BEFORE = "lf2b3c4d5e6f", "lf1a2b3c4d5e"
TABLE = "lesson_series_decisions"
ORG, GROUP_A, GROUP_B = "00000000-0000-0000-0000-0000000000f1", "00000000-0000-0000-0000-0000000000f2", "00000000-0000-0000-0000-0000000000f3"
pytestmark = [pytest.mark.skipif(not BASE_URL, reason="Requires isolated a5_auth_migrations PostgreSQL"), pytest.mark.time_limit(300)]
MONEY = ("student_payments", "org_money_audit", "payroll_sheets", "membership_pauses")


def slot(sid, day, valid_from):
    return {"id": sid, "dayOfWeek": day, "startTime": "15:00", "endTime": "16:00", "validFrom": valid_from, "format": "offline"}


def seed(c):
    c.execute(text(f"INSERT INTO organizations (id, name, org_type, status) VALUES ('{ORG}', 'LF', 'center', 'active')"))
    # A: the original Tuesday + Thursday (the same day: the original schedule) and a Wednesday added later (the series); B: one slot only (the original)
    a = [slot("lesson-tue", 2, "2026-10-01"), slot("lesson-thu", 4, "2026-10-01"), slot("lesson-wed", 3, "2026-11-18")]
    b = [slot("lesson-mon", 1, "2026-10-05")]
    for gid, name, rows in ((GROUP_A, "A", a), (GROUP_B, "B", b)):
        c.execute(text("INSERT INTO groups (id, org_id, name, class_level, status, created_at, updated_at, schedule) VALUES (:g, :o, :n, 9, 'active', '2026-09-01 08:00', '2026-09-01 08:00', CAST(:s AS json))"), {"g": gid, "o": ORG, "n": name, "s": json.dumps(rows)})


def rows(engine):
    with engine.connect() as c:
        return sorted((str(r.group_id), r.lesson_id, r.students, r.payroll) for r in c.execute(text(f"SELECT group_id, lesson_id, students, payroll FROM {TABLE}")))


def money_counts(engine):
    with engine.connect() as c:
        return {t: c.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in MONEY}


def test_the_revision_sits_on_lf1_and_ALGO64_sits_on_it():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(config())
    assert script.get_heads() == ["ls1a2b3c4d5e"] and script.get_revision("ls1a2b3c4d5e").down_revision == "pp1a2b3c4d5e" and script.get_revision("pp1a2b3c4d5e").down_revision == REVISION and script.get_revision(REVISION).down_revision == BEFORE        # ALGO-64 (price base of a sheet) sits on top


def test_up_down_up_the_later_slot_gets_the_record_the_original_ones_do_not_and_no_money_table_is_written(engine):
    cfg = config()
    command.upgrade(cfg, BEFORE)
    with engine.begin() as c:
        seed(c)
    before = money_counts(engine)
    command.upgrade(cfg, REVISION)
    assert version(engine) == REVISION and TABLE in inspect(engine).get_table_names()
    assert rows(engine) == [(GROUP_A, "lesson-wed", "free", "include")]               # the Wednesday only: the pay of the open month stays as it shows, the students are not charged for it
    assert money_counts(engine) == before                                              # a money table is not written
    with engine.begin() as c, pytest.raises(Exception):                                # the CHECKs hold
        c.execute(text(f"INSERT INTO {TABLE} (id, org_id, group_id, lesson_id, students, payroll, added_at) VALUES (gen_random_uuid(), '{ORG}', '{GROUP_B}', 'x', 'bogus', 'wait', now())"))
    command.downgrade(cfg, BEFORE)
    assert version(engine) == BEFORE and TABLE not in inspect(engine).get_table_names()
    command.upgrade(cfg, REVISION)
    assert rows(engine) == [(GROUP_A, "lesson-wed", "free", "include")]


def test_a_repeat_keeps_the_record_somebody_has_already_changed(engine):
    cfg = config()
    command.upgrade(cfg, BEFORE)
    with engine.begin() as c:
        seed(c)
    command.upgrade(cfg, REVISION)
    with engine.begin() as c:
        c.execute(text(f"UPDATE {TABLE} SET students = 'paid' WHERE lesson_id = 'lesson-wed'"))
    command.downgrade(cfg, BEFORE)
    command.upgrade(cfg, REVISION)
    assert rows(engine) == [(GROUP_A, "lesson-wed", "free", "include")]                # the table was dropped and made again: the rule gives the same rows
    command.upgrade(cfg, REVISION)                                                       # repeating is harmless
    with engine.begin() as c:
        c.execute(text(f"UPDATE {TABLE} SET students = 'paid'"))
    command.stamp(cfg, BEFORE)                                                          # the revision runs again over the table that is there
    command.upgrade(cfg, REVISION)
    assert version(engine) == REVISION
    assert rows(engine) == [(GROUP_A, "lesson-wed", "paid", "include")]                # ON CONFLICT DO NOTHING: what a person changed stays
