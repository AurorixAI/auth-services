"""REL-2 (PostgreSQL, through the routes of the product): the corrections after the full check of the merged head - the retirement of a day off (п.5) and the write of the import with openings (п.6).

World of п.5 (``test_money_issued_d4_race_pg``): «later_world» - payments 300 + 144, the pause 12-20.11, the refund 177; the payment 144 cancelled and confirmed on 13.11: the record 144 is ALIVE (the debt of today 0).
The day off of Mon 23.11 retires the records AFTER its cycle in a transaction of its own."""
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from src.auth import issued_check
from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import make_group, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import D, no_exams, pay  # noqa: F401
from tests.test_algo72_b6_issued_rule_pg import expect_block, later_world, journal, payment_id, void_payment
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]


def _alive_record_world(world, fixed_today):
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    return g, s, m


def _day_off(world):
    return owner(world).post(f"{API}/org/days-off", json={"dateFrom": "2026-11-23", "dateTo": "2026-11-23", "reason": "Хайит"})


def test_a_day_off_locks_only_the_groups_that_hold_a_live_record(world, fixed_today, monkeypatch):
    """A second group («Вторая», lessons every day, nobody in it) is in the cycle of the day off but holds no record: the retirement locks the group of the record ONLY (before: both).  Hand: the record 144 is alive, the
    day off of 23.11 cancels the lesson of «5А»: ``lock_families`` is asked ONE group."""
    g, _s, _m = _alive_record_world(world, fixed_today)
    other = make_group(world.db, world.org, world.teacher2, "Вторая")
    world.db.commit()
    asked = []
    real = issued_check.lock_families
    monkeypatch.setattr(issued_check, "lock_families", lambda db, groups: asked.append([str(x) for x in groups]) or real(db, groups))
    r = _day_off(world)
    assert r.status_code == 201, r.text
    assert asked == [[str(g.id)]], (asked, str(other.id))


def _deadlock():
    return OperationalError("SELECT ... FOR UPDATE", {}, SimpleNamespace(pgcode="40P01"))


def test_a_deadlock_in_the_retirement_of_a_day_off_is_tried_once_more_and_the_retirement_is_written(world, fixed_today, monkeypatch):
    """The locks of the retirement meet a deadlock with a write in flight on the FIRST try (the database rolls it back): the second try (the same locks) goes through - the day off is 201 and the dormant part is retired
    as without a deadlock.  Hand (the world of Д-4 п.11): the record 144 alive, the family pays 10 on 14.11 with the retirement of THAT write held back (acting 134): the day off writes «снято» 10 ONCE, the record is alive 134.
    Before the fix the first failure was only logged and the record stayed alive 144 to the next write."""
    from tests.test_money_issued_d4_race_pg import UNDONE, _alive

    _g, _s, m = _alive_record_world(world, fixed_today)
    fixed_today(D(2026, 11, 14))
    with monkeypatch.context() as hold:
        hold.setattr(issued_check.IssuedWatch, "_retire_after", lambda self: None)
        pay(world, m, 10_000, D(2026, 11, 14))
    assert _alive(world, m) == 144_000 and journal(world, UNDONE) == []
    calls = []
    real = issued_check.retire

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise _deadlock()
        return real(*a, **k)

    monkeypatch.setattr(issued_check, "retire", flaky)
    r = _day_off(world)
    assert r.status_code == 201, r.text
    assert len(calls) == 2
    assert [x.details["debt"] for x in journal(world, UNDONE)] == [10_000] and _alive(world, m) == 134_000


def test_a_second_deadlock_is_logged_and_the_day_off_stands(world, fixed_today, monkeypatch, caplog):
    """Two deadlocks in a row: ONE retry only - then the failure is logged with its trace and the day off stands as committed (201): the next write of the family retires the same records."""
    _alive_record_world(world, fixed_today)
    calls = []

    def always(*a, **k):
        calls.append(1)
        raise _deadlock()

    monkeypatch.setattr(issued_check, "retire", always)
    r = _day_off(world)
    assert r.status_code == 201, r.text
    assert len(calls) == 2
    assert any("were not retired" in rec.getMessage() for rec in caplog.records)


# ----------------------------------------------------------------------------------------------------------------- п.6: the write of the import with openings costs no lock of the group and no account of its students
def _file_of_300_with_openings():
    from datetime import date

    from tests.test_import_load300_pg import FIRSTS, LASTS
    from tests.test_import_existing_group_pg import book

    rows = [[LASTS[i % len(LASTS)], FIRSTS[(i // len(LASTS)) % len(FIRSTS)] + str(i), 7, None, f"Г-{i // 30 + 1}", None, date(2026, 10, 31)] for i in range(300)]          # 300 NEW students in 10 groups of 30, each with «оплачено до»: an opening of its own
    return book([[f"Г-{g + 1}", 7, None, 40] for g in range(10)], rows)


WRITE_STATEMENTS = 19_007          # the statements of the write of the file of 300 (the whole write: the students, the groups, the openings): measured 20 787 BEFORE REL-2 п.6, 19 307 after it (-1 480), 19 007 after REL-4 п.5 (-300: the one read of the money of the student that every row with an opening made, now gone with the branch of the watch)
WRITE_LOCKS = 1_800          # ... of them with a lock (``FOR UPDATE`` / ``KEY SHARE``): 2 400 BEFORE (the group and its memberships of every row), 1 800 after (6 a row: the student, the group, the roster ... of the write itself)


def test_the_write_of_a_file_of_300_new_students_with_openings_takes_no_lock_of_the_group_and_runs_no_account(pg_session, clock):
    """A student that is NEW has no money handed out: the check of the money (``IssuedWatch`` of the whole group) measured nothing and still locked the group and its memberships and read the world of every student of the
    group for every row.  Counted: the write of 300 rows, each with an opening - the statements and the statements with a lock, pinned (20 787 / 2 400 before the fix)."""
    from sqlalchemy import event

    from tests.import_q_helpers import send
    from tests.test_import_existing_group_pg import build_d0

    clock.set("2026-10-21 14:00")
    w = build_d0(pg_session, "rel2open", with_history=False)
    data = _file_of_300_with_openings()
    seen = []
    listener = lambda conn, cursor, statement, parameters, context, executemany: seen.append(statement)          # noqa: E731
    engine = w.db.get_bind()
    event.listen(engine, "before_cursor_execute", listener)
    try:
        r = send(w, "commit", data, None, "owner")
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["counts"]["students_enrolled"] == 300 and r.json()["counts"]["openings"] == 300, r.json()["issues"][:2]
    locks = sum(1 for q in seen if " FOR UPDATE" in q.upper() or " FOR NO KEY UPDATE" in q.upper() or " FOR KEY SHARE" in q.upper())
    assert (len(seen), locks) == (WRITE_STATEMENTS, WRITE_LOCKS)


def test_the_opening_of_a_new_student_of_the_import_writes_no_line_of_another_student_under_its_words(world, fixed_today, monkeypatch):
    """The world of п.5 with a DORMANT part (the record 144 alive, acting 134; a part of 10 is for the next write of the family to retire).  The file adds a NEW student with an opening to the group of that family.  The
    opening of a new student touches nobody's money: the journal gets NO «снято» line (before: the check of the whole group retired the part of ANOTHER student under the words «ученик добавлен с остатком на начало»)."""
    from datetime import date

    from tests.import_q_helpers import send
    from tests.test_import_existing_group_pg import book
    from tests.test_money_issued_d4_race_pg import UNDONE, _alive

    g, _s, m = _alive_record_world(world, fixed_today)
    fixed_today(D(2026, 11, 14))
    with monkeypatch.context() as hold:
        hold.setattr(issued_check.IssuedWatch, "_retire_after", lambda self: None)
        pay(world, m, 10_000, D(2026, 11, 14))
    assert _alive(world, m) == 144_000 and journal(world, UNDONE) == []
    data = book([], [["Новиков", "Ильдар", 7, None, g.name, None, date(2026, 11, 30)]])
    r = send(world, "commit", data, None, "owner")
    assert r.status_code == 200 and r.json()["counts"]["students_enrolled"] == 1 and r.json()["counts"]["openings"] == 1, r.text[:300]
    assert journal(world, UNDONE) == [] and _alive(world, m) == 144_000
