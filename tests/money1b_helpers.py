"""Money-1 pack B: shared helpers of the PostgreSQL tests (a group with a real schedule, the account of a membership through the real loader)."""
import contextlib
import os
from datetime import date

from sqlalchemy.orm.attributes import flag_modified

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from src.auth import payment_status as ps


def slot(slot_id: str, weekday: int, valid_from: str, start: str = "10:00", end: str = "11:00") -> dict:
    """A weekly slot of the schedule of a group (``weekday``: 1 = Monday)."""
    return {"id": slot_id, "dayOfWeek": weekday, "startTime": start, "endTime": end, "format": "offline", "validFrom": valid_from}


MWF = [slot("mon", 1, "2026-01-01"), slot("wed", 3, "2026-01-01"), slot("fri", 5, "2026-01-01")]
"""A real schedule of a group: Monday, Wednesday, Friday at 10:00 (LESSONS 137: two or three days a week, not «every day»).  The default group of the ``world`` meets every day and has one more «live» slot, so a test whose numbers depend on the lessons of a period sets this schedule."""


def set_schedule(w, slots, group=None):
    group = group or w.group
    group.schedule = list(slots)
    flag_modified(group, "schedule")
    w.db.commit()


def account(w, membership_id, today: date | None = None) -> bl.Ledger:
    """The ledger of a membership by the REAL loader (the schedule, the prices, the payments of the database)."""
    w.db.expire_all()
    loader = ls.LedgerLoader(w.db, str(w.org.id), today or ps.business_today())
    loader.load_facts([membership_id])
    return bl.run_ledger(loader.build_input(membership_id))


def charge_of(ledger: bl.Ledger, period_start: date) -> int:
    """The charge of the period (cell) that starts on ``period_start``."""
    (seg,) = [s for s in ledger.segments if s.kind == "period" and s.period_start == period_start]
    return seg.amount


def hold_lessons(w, student, days, group=None):
    """Held (completed) lessons of the group on ``days`` where ``student`` was present (the rows the package counts; the lesson id is the one of the weekday slot of the test group)."""
    from src.models.auth import GroupAttendance

    group = group or w.group
    for day in days:
        w.db.query(GroupAttendance).filter_by(group_id=group.id, lesson_date=day.isoformat(), lesson_id=f"s{day.isoweekday()}").delete()          # LEDGER-FREEZE Б3: a lesson the owner has already resolved («Урока не было» before a leaving) is the row this one replaces
        w.db.add(GroupAttendance(org_id=w.org.id, group_id=group.id, lesson_date=day.isoformat(), lesson_id=f"s{day.isoweekday()}", status="completed",
                                 records={str(student.id): "present"}, roster_snapshot=[{"student_id": str(student.id)}]))
    w.db.commit()


# ---- the world of «Оплата с» and of the transfers (shared by several files) ----------------------------------------------------------------------------------

OPENS = [slot("mon", 1, "2026-11-05"), slot("wed", 3, "2026-11-05"), slot("fri", 5, "2026-11-05")]      # the group opens on Thursday 05.11: the first lesson is Friday 06.11


def opening_world(w, fixed_today, today: date = date(2026, 10, 21), schedule=None):
    from tests.pg_world import give_group_price
    from tests.test_pay2_api_pg import settings_block

    fixed_today(today)
    settings_block(w, accounting_start_date="2026-09-01")
    give_group_price(w.db, w.group, 300_000)
    set_schedule(w, OPENS if schedule is None else schedule)


def fresh_student(w, name="Новенький"):
    """A student of the centre who is in no group."""
    from src.models.auth import Student

    student = Student(org_id=w.org.id, first_name=name, last_name="Ученик", class_level=9, status="new")
    w.db.add(student)
    w.db.commit()
    return student


@contextlib.contextmanager
def clock_at(hhmm: str):
    """The wall time (Tashkent) of the frozen clock of ``fixed_today`` for a moment; the day stays the one of the test."""
    from tests.test_pay2_api_pg import CLOCK_AT

    before = CLOCK_AT["hhmm"]
    CLOCK_AT["hhmm"] = hhmm
    try:
        yield
    finally:
        CLOCK_AT["hhmm"] = before


def _was_in(w, student, group) -> bool:
    from src.models.auth import StudentGroup

    return w.db.query(StudentGroup).filter_by(student_id=student.id, group_id=group.id).first() is not None


MORNING = "09:00"          # the clock of the tests stands at 12:00 and the lessons of the test groups are at 10:00: a student «written down in the morning» comes BEFORE the lesson of the day (TRANSFER-PRORATION А3: a lesson that began before the coming is not his)


def add(w, student, *, client=None, expect=200, mode="add", group=None, at=None, **params):
    """«Добавить в группу» through the route; ``pay_from`` and the like go into the body, ``dry_run`` into the query.  ``at``: the wall time of the adding (default: the MORNING for an adding, the clock of the test for a transfer)."""
    from tests.test_pay2_api_pg import API, CLOCK_AT, owner

    if at is None and mode == "add" and "ALGO_TEST_CLOCK" not in os.environ and CLOCK_AT["hhmm"] is None and not _was_in(w, student, group or w.group):      # a test that sets its own wall time (``ALGO_TEST_CLOCK`` by ``monkeypatch``) keeps it; the wall time of a whole RUN (``ALGO_RUN_CLOCK``, see ``fixed_today``) does not move the adding - it is always before the lesson; a RETURN comes after the leaving of the day, not before it
        at = MORNING
    if at is not None and CLOCK_AT["hhmm"] != at:
        with clock_at(at):
            return add(w, student, client=client, expect=expect, mode=mode, group=group, at=at, **params)

    body = {k: v for k, v in params.items() if k != "dry_run"}
    if mode == "transfer":
        from tests.waiting_lessons import resolve          # LEDGER-FREEZE Б3: the lessons that wait for a mark are resolved by the owner first (the old worlds never marked them)

        resolve(w)
    if mode == "transfer" and "from_group_id" not in body:      # R3 П2: a transfer names its source (pass ``from_group_id=None`` to test the refusal)
        from tests.transfer_source import source_of

        body["from_group_id"] = source_of(w.db, student.id, (group or w.group).id)
    r = (client or owner(w)).post(f"{API}/org/groups/{(group or w.group).id}/students/{student.id}",
                                  params={"mode": mode, **({"dry_run": "true"} if params.get("dry_run") else {})}, json=body)
    assert r.status_code == expect, r.text
    return r.json()


def opening_until(w, m, until):
    """An opening balance «оплачено до» (no money): the notebook of the centre."""
    from src.models.auth import MembershipOpeningBalance

    w.db.add(MembershipOpeningBalance(org_id=w.org.id, membership_id=m.id, student_id=m.student_id, group_id=m.group_id, paid_until=until, source="manual", created_by=w.owner.id))
    w.db.commit()


def transfer(w, student, to, *, dry_run=False):
    from tests.test_pay2_api_pg import API, owner

    from tests.transfer_source import source_of
    from tests.waiting_lessons import resolve

    resolve(w, source_of(w.db, student.id, to.id))          # LEDGER-FREEZE Б3: the lessons of the group the student leaves that wait for a mark are resolved by the owner first (the old worlds never marked them); only those that BLOCK the transfer
    r = owner(w).post(f"{API}/org/groups/{to.id}/students/{student.id}", params={"mode": "transfer", **({"dry_run": "true"} if dry_run else {})}, json={"from_group_id": source_of(w.db, student.id, to.id)})
    assert r.status_code == 200, r.text
    return r.json()
