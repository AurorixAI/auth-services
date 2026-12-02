"""TEACHER-PAYROLL step 2 (PostgreSQL): the races of the remarks with REAL parallel transactions (each call has its own session and connection; a barrier lets them go together; every wait has a limit).

By hand (the world of the mock, today Thu 26.11 12:00; Kamol has 14 lessons to write about):
  * two requests about ONE lesson with DIFFERENT keys: exactly one remark is created, the other is ``REMARK_EXISTS`` (the author is locked for the transaction, the partial unique index stands behind it) - 3 rounds;
  * the same key twice (a double click): one remark, the second answer is the same remark (a repeat, not a new one);
  * 9 remarks are sent today; the 10th and the 11th at the same moment: one is accepted, the other is ``REMARK_LIMIT`` - the day has exactly 10 rows;
  * two closes with different replies in BOTH orders: the owner's row is locked, the first waiter is the first closer; the first reply stays, the second answer is the stored remark."""
import threading
import time
import uuid
from typing import Any, Callable, Dict, List

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from src.auth.lesson_remarks import LessonRemarkCreateBody, LessonRemarks
from src.auth.ops_rules import OpsError
from src.models.auth import LessonRemark
from tests.lesson_remarks_helpers import TEXT, body_of, profile, remarkable, send
from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payroll_profile_world import build_world
from tests.test_payment_carry_over_pg import engine  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
JOIN_SECONDS = 60


def parallel(engine, *calls: Callable[[Session], Any]) -> List[Dict[str, Any]]:
    """Every call in its own thread with its own session; all start together (a barrier with a limit); the threads are daemons and are joined with a limit."""
    barrier = threading.Barrier(len(calls))
    outcomes: List[Dict[str, Any]] = [{} for _ in calls]

    def run(index: int, fn: Callable[[Session], Any]) -> None:
        with Session(engine) as session:
            try:
                barrier.wait(timeout=20)
                outcomes[index]["value"] = fn(session)
            except BaseException as exc:  # noqa: BLE001  (reported to the test)
                session.rollback()
                outcomes[index]["error"] = exc

    threads = [threading.Thread(target=run, args=(i, fn), daemon=True) for i, fn in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=JOIN_SECONDS)
    assert not any(t.is_alive() for t in threads), "a request of the race did not finish"
    return outcomes


def creator(w, key_tuple, *, key=None, who=None):
    body = LessonRemarkCreateBody(**body_of(key_tuple))
    return lambda session: LessonRemarks(session).create(str(w.org.id), (who or w.A).id, body, key)


def codes(outcomes) -> List[str]:
    out = []
    for o in outcomes:
        if "error" in o:
            assert isinstance(o["error"], OpsError), repr(o["error"])                                           # a refusal of the product, never a 500
            out.append(o["error"].detail["code"])
        else:
            out.append("created" if o["value"][1] else "replayed")
    return sorted(out)


def rows(w, **filters):
    w.db.expire_all()
    return w.db.query(LessonRemark).filter_by(org_id=w.org.id, **filters).all()


def test_two_parallel_creates_about_one_lesson_with_different_keys_make_one_remark(pg_session, clock, engine):
    w = build_world(pg_session, clock, "held")
    keys = remarkable(profile(w))[:3]
    for number, k in enumerate(keys):
        one, two = uuid.UUID(int=0x5E1B8C2A00004000800000000000 + 2 * number), uuid.UUID(int=0x5E1B8C2A00004000800000000000 + 2 * number + 1)
        outcomes = parallel(engine, creator(w, k, key=one), creator(w, k, key=two))
        assert codes(outcomes) == ["REMARK_EXISTS", "created"], codes(outcomes)
        assert len(rows(w, group_id=k[0], lesson_date=k[1], lesson_id=k[2], status="open")) == 1


def free_creator(w, *, key=None, who=None, text="Урока нет в моём списке"):
    body = LessonRemarkCreateBody(month="2026-11", text=text)
    return lambda session: LessonRemarks(session).create(str(w.org.id), (who or w.A).id, body, key)


def test_two_parallel_remarks_without_a_lesson_of_one_author_in_one_centre_make_one(pg_session, clock, engine):
    """Review 02.12, item 1: the second «урока нет в списке» of one author in one centre at the same moment is ``REMARK_EXISTS`` (3 rounds, a round with the open one closed between)."""
    w = build_world(pg_session, clock, "held")
    for number in range(3):
        outcomes = parallel(engine, free_creator(w, text=f"Нет урока, раз {number}"), free_creator(w, text=f"Нет урока, два {number}"))
        assert codes(outcomes) == ["REMARK_EXISTS", "created"], codes(outcomes)
        (open_one,) = rows(w, group_id=None, month="2026-11", status="open")
        LessonRemarks(pg_session).resolve(str(w.org.id), open_one.id, w.owner.id, None)


def test_the_same_key_twice_at_once_is_one_remark_and_a_repeat(pg_session, clock, engine):
    w = build_world(pg_session, clock, "held")
    k = remarkable(profile(w))[0]
    key = uuid.UUID("5e1b8c2a-0000-4000-8000-0000000000aa")
    outcomes = parallel(engine, creator(w, k, key=key), creator(w, k, key=key))
    assert codes(outcomes) == ["created", "replayed"], codes(outcomes)
    ids = {o["value"][0]["id"] for o in outcomes}
    assert len(ids) == 1 and len(rows(w)) == 1


def test_the_tenth_and_the_eleventh_remark_of_a_day_at_the_same_moment(pg_session, clock, engine):
    """9 are sent (by the road of the product); two more at once - one is the 10th, the other the 11th (``REMARK_LIMIT``); the day ends with exactly 10 rows."""
    w = build_world(pg_session, clock, "held")
    keys = remarkable(profile(w))
    for k in keys[:9]:
        send(w, "A", body_of(k))
    outcomes = parallel(engine, creator(w, keys[9]), creator(w, keys[10]))
    assert codes(outcomes) == ["REMARK_LIMIT", "created"], codes(outcomes)
    assert len(rows(w, author_id=w.A.id)) == 10
    assert profile(w)["remarks_left_today"] == 0


def waiting(engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")).scalar_one())


def wait_for_waiters(engine, count: int, seconds: int = 30) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if waiting(engine) >= count:
            return
        time.sleep(0.05)
    raise AssertionError(f"{count} request(s) never waited for the lock")


@pytest.mark.parametrize("first, second", [("Да, ошибка была", "Нет, всё верно"), ("Нет, всё верно", "Да, ошибка была")], ids=["yes-then-no", "no-then-yes"])
def test_two_closes_with_different_replies_in_both_orders_keep_the_first(pg_session, clock, engine, first, second):
    """The row of the remark is held by a third connection; the first closer comes and waits, then the second; the holder lets go: the closers go in the order they came.  The FIRST reply is stored, the second
    answer is the same stored remark (the second reply is dropped).  Both orders."""
    w = build_world(pg_session, clock, "held")
    sent = send(w, "A", body_of(remarkable(profile(w))[0]))
    outcomes: Dict[str, Dict[str, Any]] = {"one": {}, "two": {}}

    def closer(name: str, reply: str) -> threading.Thread:
        def run() -> None:
            with Session(engine) as session:
                try:
                    outcomes[name]["value"] = LessonRemarks(session).resolve(str(w.org.id), uuid.UUID(sent["id"]), w.owner.id, reply)
                except BaseException as exc:  # noqa: BLE001
                    session.rollback()
                    outcomes[name]["error"] = exc

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    holder = Session(engine)
    try:
        holder.execute(text("SELECT id FROM lesson_remarks WHERE id = :i FOR UPDATE"), {"i": sent["id"]})
        t1 = closer("one", first)
        wait_for_waiters(engine, 1)
        t2 = closer("two", second)
        wait_for_waiters(engine, 2)
    finally:
        holder.commit()
        holder.close()
    for t in (t1, t2):
        t.join(timeout=JOIN_SECONDS)
    assert not (t1.is_alive() or t2.is_alive()), "a close did not finish"
    assert "error" not in outcomes["one"] and "error" not in outcomes["two"], outcomes
    assert outcomes["one"]["value"]["reply"] == first and outcomes["two"]["value"]["reply"] == first
    assert outcomes["one"]["value"]["status"] == outcomes["two"]["value"]["status"] == "resolved"
    (row,) = rows(w)
    assert (row.status, row.reply) == ("resolved", first) and row.resolved_by == w.owner.id
