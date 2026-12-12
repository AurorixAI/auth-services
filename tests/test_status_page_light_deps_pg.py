"""READY1-FIX-B 12.1 (И1): a row of the tab «Все» depends on the OTHER participations of its student, not only on the chain of its transfers: the pauses of the other participation decide which day of
leaving that participation holds (``_load_left_days`` -> ``_holds_day``, the mode «Пакеты»), and so whether the group where the student was added on that day charges the day.  The light path must see
those pauses as the full path does.  Everything below goes the way of a person (the routes of the product)."""
from datetime import date

import pytest

from src.auth import payments_service as pservice
from tests.money1b_helpers import add, clock_at, set_schedule, slot
from tests.pg_world import ensure_billing, give_group_price, make_group, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import D, THU, TUE, no_exams, paid, stand, student  # noqa: F401  (no_exams: fixture)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(600)]
EVENING = [slot("a1", 1, "2026-10-01", "18:00", "19:00"), slot("a4", 4, "2026-10-01", "18:00", "19:00")]      # Monday + Thursday 18:00 (two days a week, LESSONS 137)
DAY = D(2026, 11, 12)                                                                                       # Thursday: the day of the leaving


def mark(w, g, people, day, lesson, value, hhmm):
    """The lesson is held (``Оформить``) and the marks of ``people`` are saved, at ``hhmm`` (after the lesson began)."""
    from src.models.auth import GroupAttendance

    with clock_at(hhmm):
        r = owner(w).post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": day.isoformat(), "lessonId": lesson})
        assert r.status_code == 200, r.text
        w.db.expire_all()
        row = w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=day.isoformat(), lesson_id=lesson).first()
        r = owner(w).post(f"{API}/org/groups/{g.id}/attendance", json={"lessonDate": day.isoformat(), "lessonId": lesson, "status": "completed",
                                                                        "records": {str(s.id): value for s in people}, "expectedVersion": int(row.version or 1)})
        assert r.status_code == 200, r.text


def packages_centre(w, fixed_today):
    """The centre counts PACKAGES of 8 lessons (800 000 = 100 000 a lesson): group Б (Tue + Thu 15:00) and group А (Mon + Thu 18:00), both 800 000."""
    b = stand(w, fixed_today, name="Б", period_mode="lessons", lessons_per_payment=8)
    a = make_group(w.db, w.org, w.teacher, "А")
    give_group_price(w.db, a, 800_000)
    set_schedule(w, EVENING, a)
    ensure_billing(w, a, price=None)
    return a, b


def pause(w, s, g, first, last, expect=201):
    r = owner(w).post(f"{API}/org/memberships/{membership(w, s, g).id}/pauses", json={"first_day": first, "last_day": last, "reason": "Болезнь"})
    assert r.status_code == expect, r.text


def leave_and_add(w, s, b, a):
    """Thu 12.11 17:30 the student leaves Б (its lesson of 15:00 is marked), 17:40 the owner adds him to А by hand (no transfer); Mon 16.11 he is back in Б."""
    with clock_at("17:30"):
        r = owner(w).post(f"{API}/org/groups/{b.id}/students/{s.id}/leave", json={"settle": [{"membership_id": str(membership(w, s, b).id), "action": "keep"}]})
        assert r.status_code == 200, r.text
    add(w, s, group=a, mode="add", at="17:40")


def row_of(rows, m):
    (x,) = [x for x in rows if x["membership_id"] == str(m.id)]
    return x


def get(w, **params):
    w.db.expire_all()
    r = owner(w).get(f"{API}/org/payments/status", params={"bucket": "all", **params})
    assert r.status_code == 200, r.text[:300]
    return r.json()


def full(w, monkeypatch, **params):
    with monkeypatch.context() as m:
        m.setattr(pservice, "LIGHT_STATUS_PAGE", False, raising=False)
        return get(w, limit=500, **params)


def test_a_day_of_leaving_that_lies_in_a_pause_of_the_other_participation_is_charged_by_the_group_added_that_day_on_every_path(world, fixed_today, monkeypatch):
    # hand: the package is 800 000 / 8 = 100 000 a lesson.  Каримов: Б from Mon 02.11, paid 800 000 on 03.11, held 03.11, 05.11, 10.11 (present) and 12.11 15:00 (marked «не был», it is counted).
    # Thu 12.11 17:30 he leaves Б; 17:40 the owner adds him to А (Mon + Thu 18:00) by hand: the lesson of А of 12.11 18:00 is held and marked «был» at 19:30.  Mon 16.11 he is back in Б; the same day the
    # owner puts a pause of Б on 12-13.11 (the lesson of 12.11 is «nobody's» in Б, the product allows a pause over a day where the mark is «не был»).  So the day of the leaving, 12.11, is NOT held by Б
    # (a day of its pause) and А charges it: А = 1 lesson = 100 000 unpaid (lessons_unpaid 1, due_amount 100 000); Б = 3 lessons spent (03, 05, 10) = 300 000, an advance of 800 000 - 300 000 = 500 000.
    a, b = packages_centre(world, fixed_today)
    s = student(world, fixed_today, b, "Каримов", D(2026, 11, 2))
    paid(world, fixed_today, s, b, 800_000, D(2026, 11, 3))
    for day, lesson in ((D(2026, 11, 3), TUE), (D(2026, 11, 5), THU), (D(2026, 11, 10), TUE)):
        fixed_today(day)
        mark(world, b, [s], day, lesson, "present", "17:00")
    fixed_today(DAY)
    mark(world, b, [s], DAY, THU, "absent", "17:00")
    leave_and_add(world, s, b, a)
    mark(world, a, [s], DAY, "a4", "present", "19:30")
    fixed_today(D(2026, 11, 16))
    add(world, s, group=b, mode="add", at="10:00")
    pause(world, s, b, "2026-11-12", "2026-11-13")
    ref = full(world, monkeypatch)
    m_a, m_b = membership(world, s, a), membership(world, s, b)
    want_a = row_of(ref["items"], m_a)
    assert (want_a["unpaid"], want_a["lessons_unpaid"], want_a["due_amount"], want_a["advance"]) == (100_000, 1, 100_000, 0)
    assert (row_of(ref["items"], m_b)["unpaid"], row_of(ref["items"], m_b)["advance"]) == (0, 500_000)
    card = owner(world).get(f"{API}/org/students/{s.id}/memberships").json()
    assert row_of(card, m_a) == want_a and row_of(card, m_b) == row_of(ref["items"], m_b)
    at = [x["membership_id"] for x in ref["items"]].index(str(m_a.id))
    page = get(world, limit=1, offset=at)                       # the page has А (М1) and has no Б (М2)
    assert [x["membership_id"] for x in page["items"]] == [str(m_a.id)]
    assert page["items"][0] == want_a


def test_every_page_of_one_and_of_three_is_a_slice_of_the_full_list_in_a_centre_of_packages_with_pauses_and_returns(world, fixed_today, monkeypatch):
    # twenty students of Б; every second one leaves Б on 12.11 and is added to А by hand the same day (М1), every one comes back to Б on 16.11; every fourth gets a pause of Б on 12-13.11
    # (there the day of the leaving is А's, as in the test above); every fifth is also in a third group «В» (two participations for the whole time).  The page = the slice of the full list, byte for byte.
    a, b = packages_centre(world, fixed_today)
    c = make_group(world.db, world.org, world.teacher, "В")
    give_group_price(world.db, c, 800_000)
    set_schedule(world, [slot("c3", 3, "2026-10-01", "16:00", "17:00"), slot("c5", 5, "2026-10-01", "16:00", "17:00")], c)
    ensure_billing(world, c, price=None)
    people = []
    for i in range(20):
        s = student(world, fixed_today, b, f"Ученик{i:02d}", D(2026, 11, 2))
        if i % 5 == 0:
            add(world, s, group=c, mode="add", at="09:30")
        people.append(s)
    for s in people[::2]:
        paid(world, fixed_today, s, b, 800_000, D(2026, 11, 3))
    for day, lesson in ((D(2026, 11, 3), TUE), (D(2026, 11, 5), THU), (D(2026, 11, 10), TUE)):
        fixed_today(day)
        mark(world, b, people, day, lesson, "present", "17:00")
    fixed_today(DAY)
    mark(world, b, people, DAY, THU, "absent", "17:00")
    movers = people[::2]
    for s in movers:
        leave_and_add(world, s, b, a)
    mark(world, a, movers, DAY, "a4", "present", "19:30")
    fixed_today(D(2026, 11, 16))
    for s in movers:
        add(world, s, group=b, mode="add", at="10:00")
    for s in people[::4]:
        pause(world, s, b, "2026-11-12", "2026-11-13")
    ref = full(world, monkeypatch)
    n = ref["total"]
    assert n >= 30 and any(x["lessons_unpaid"] for x in ref["items"] if x["group_name"] == "А"), "the world has no lesson charged by А: the test would catch nothing"
    for limit in (1, 3):
        for offset in range(0, n + 1, limit):
            page = get(world, limit=limit, offset=offset)
            assert page == {**ref, "items": ref["items"][offset: offset + limit], "limit": limit, "offset": offset}, (limit, offset)
