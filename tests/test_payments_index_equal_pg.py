"""ALGO-79 C1a (PostgreSQL): the answer of «Оплаты» through the SHARED calculation (flag ``PAYMENTS_INDEX`` on, the routes) equals the old way (flag off) field by field.

The old way stays in the code as the reference.  One centre with everything the money has: packages of lessons or a calendar month, payments of every size (a debt, a part, enough, an advance), pauses, leavers (with
an advance, with a debt), transfers, opening balances, a forgiveness, two teachers, three groups.  For EVERY tab x (no filter | group | teacher | search) x (no sort | sort by debt) x the age of the debt x ``left_only`` the
two answers are equal as JSON; the pages (several in every tab) are slices of the full answer; and the objects the readers share are not changed between two requests (compared at the HTTP level, twice).

``tab_counts`` equals the ``students`` / ``total`` the six old requests of ``limit=1`` said."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from src.auth import payments_index as pi
from src.core.config import get_settings
from tests.money1b_helpers import MWF, add, fresh_student, opening_until, set_schedule, transfer
from tests.pg_world import ensure_billing, give_group_price, make_group, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, settings_block  # noqa: F401  (fixtures)
from tests.test_pay_tails_money_pg import forgive, leave
from tests.test_payments_service_pg import pay

pytestmark = [needs_pg, pytest.mark.time_limit(900)]
D = date
TABS = ("debtors", "debt", "to_pay", "expiring", "active", "paused", "advance", "left_open", "all", "none")
SCREEN = ("debtors", "to_pay", "expiring", "active", "advance", "paused")
AGES = (None, "to_30", "31_60", "61_90", "over_90")
LAST = ["Ёлкин", "Абдуллаев", "Юсупов", "Каримов", "О'Нил", "Зуев", "Ахмедов", "Ёжиков", "Орлова", "Тошматов"]


def student(w, i):
    return fresh_student(w, f"{LAST[i % len(LAST)]} Имя{i:03d}")


def group(w, name, teacher):
    g = make_group(w.db, w.org, teacher, name)
    g.max_students = None
    give_group_price(w.db, g, 600_000)
    set_schedule(w, MWF, g)
    ensure_billing(w, g, price=None)
    w.db.commit()
    return g


def hold(w, g, studs, first, last):
    """The lessons of the group (Monday, Wednesday, Friday) from ``first`` to ``last`` held with all of ``studs`` present: the packages are spent (a debt where nothing was paid)."""
    from src.models.auth import GroupAttendance

    day = first
    while day <= last:
        if day.isoweekday() in (1, 3, 5):
            w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=day.isoformat(), lesson_id=f"s{day.isoweekday()}").delete()
            w.db.add(GroupAttendance(org_id=w.org.id, group_id=g.id, lesson_date=day.isoformat(), lesson_id=f"s{day.isoweekday()}", status="completed",
                                     records={str(s.id): "present" for s in studs}, roster_snapshot=[{"student_id": str(s.id)} for s in studs]))
        day += timedelta(days=1)
    w.db.commit()


def rich_world(w, fixed_today, mode):
    """~75 participations on 21.11.2026; ``mode``: ``lessons`` (packages of 12) or ``calendar`` (a common month from the 1st)."""
    block = {"accounting_start_date": "2026-07-01", "billing_anchor": "fixed_day", "billing_day": 1}
    block.update({"period_mode": "lessons", "lessons_per_payment": 12} if mode == "lessons" else {"period_mode": "calendar"})
    fixed_today(D(2026, 7, 6))
    settings_block(w, **block)
    g1, g2, g3 = group(w, "Физика", w.teacher), group(w, "Химия", w.teacher), group(w, "Биология", w.teacher2)
    people, n = [], 0

    def join(g, count, on):
        nonlocal n
        fixed_today(on)
        for _ in range(count):
            s = student(w, n)
            n += 1
            add(w, s, group=g, mode="add")
            people.append((s, g))

    join(g1, 14, D(2026, 7, 6))          # the oldest debts (over 90 days)
    join(g1, 12, D(2026, 8, 24))         # 61-90
    join(g1, 8, D(2026, 10, 5))          # 31-60
    join(g2, 14, D(2026, 11, 2))         # up to 30
    join(g3, 14, D(2026, 11, 9))
    fixed_today(D(2026, 11, 21))
    held = {g1.id: ([s for s, g in people if g.id == g1.id], D(2026, 10, 12)), g2.id: ([s for s, g in people if g.id == g2.id], D(2026, 11, 4)), g3.id: ([s for s, g in people if g.id == g3.id], D(2026, 11, 11))}
    for g in (g1, g2, g3):
        hold(w, g, held[g.id][0], held[g.id][1], D(2026, 11, 20))       # 18 lessons of Физика, 8 of Химия, 6 of Биология: with a package of 12 the first group owes, the others have some left
    by_group = {g.id: [(s, gg) for s, gg in people if gg.id == g.id] for g in (g1, g2, g3)}
    sizes = (0, 150_000, 300_000, 600_000, 1_200_000, 1_800_000)       # a debt, a part, a part, a month, two months, three (an advance)
    for i, (s, g) in enumerate(people):
        if sizes[i % 6]:
            pay(w, s, g, amount=sizes[i % 6], paid_on=D(2026, 11, 3 + i % 10))
    owner_client = owner(w)
    for i in [i for i in range(len(people)) if i % 6 in (3, 4)]:      # a current pause of the students who paid (a debtor on pause is a debtor): the status «на паузе»
        s, g = people[i]
        r = owner_client.post(f"{API}/org/memberships/{membership(w, s, g).id}/pauses", json={"first_day": "2026-11-21", "last_day": "2026-11-27"})
        assert r.status_code == 201, r.text
    for i in range(3, len(people), 9):                      # a debt forgiven in part
        s, g = people[i]
        try:
            forgive(w, s, g, 50_000)
        except AssertionError:
            pass
    for s, g in by_group[g3.id][:2]:                           # an opening balance: «оплачено до»
        opening_until(w, membership(w, s, g), D(2026, 12, 5))
    for s, g in by_group[g1.id][-3:]:                          # leavers: a debt, a closed stay with money
        leave(w, g, s)
    for s, g in by_group[g2.id][:2] + by_group[g3.id][-3:]:
        leave(w, g, s)
    for s, g in by_group[g1.id][14:17]:                        # transfers Физика -> Биология
        transfer(w, s, g3)
    return g1, g2, g3, people


def get(w, path, **params):
    w.db.expire_all()
    r = owner(w).get(f"{API}{path}", params={k: v for k, v in params.items() if v is not None})
    assert r.status_code == 200, (path, params, r.text[:300])
    return r.json()


def both(w, monkeypatch, path, **params):
    """``(old, new)``: the same request with the flag off and on."""
    answers = []
    for flag in ("0", "1"):
        monkeypatch.setenv("PAYMENTS_INDEX", flag)
        get_settings.cache_clear()
        answers.append(get(w, path, **params))
    return answers


@pytest.fixture(params=["lessons", "calendar"])
def centre(request, world, fixed_today):
    return (*rich_world(world, fixed_today, request.param), request.param)


def test_summary_pages_counters_and_shared_objects(centre, world, monkeypatch):
    g1, g2, g3, people, mode = centre
    old, new = both(world, monkeypatch, "/org/payments/summary")
    assert new == old
    assert old["tracked_total"] >= 40 and old["debtors"] > 5 and old["paused"] > 5 and old["students_with_advance"] > 5, {k: old[k] for k in ("tracked_total", "debtors", "paused", "students_with_advance")}
    # the pages of every tab are slices of the full answer; more than two pages of four in the tabs the world fills
    monkeypatch.setenv("PAYMENTS_INDEX", "1")
    get_settings.cache_clear()
    sizes, whole_of = {}, {}
    for tab in ("debtors", "to_pay", "expiring", "active", "paused", "advance", "all"):
        whole = whole_of[tab] = get(world, "/org/payments/status", bucket=tab, limit=500)
        sizes[tab] = whole["total"]
        n, limit = whole["total"], 4
        for offset in sorted({0, (n // 2) // limit * limit, max(n - 3, 0), n, n + 5}):
            page = get(world, "/org/payments/status", bucket=tab, limit=limit, offset=offset)
            assert page["items"] == whole["items"][offset: offset + limit] and page["total"] == n and page["offset"] == offset, (tab, offset)
            assert {k: v for k, v in page.items() if k not in ("items", "limit", "offset")} == {k: v for k, v in whole.items() if k not in ("items", "limit", "offset")}, (tab, offset)
    assert min(sizes[t] for t in ("debtors", "active", "paused", "advance", "all")) > 8 and (mode == "calendar" or sizes["to_pay"] + sizes["expiring"] > 0), sizes      # (the packages make «к оплате» and «заканчивается»; a calendar month of this world does not)
    # the objects the readers share do not change between two requests (the HTTP level, twice), and the words of «Аванс» stay on that tab
    again = {tab: get(world, "/org/payments/status", bucket=tab, limit=500) for tab in ("advance", "debtors", "all")}
    assert again == {tab: whole_of[tab] for tab in again}
    assert all(r["tab_text"] for r in whole_of["advance"]["items"]) and all(r["tab_text"] is None for r in whole_of["all"]["items"])
    # the counters of a group / teacher equal what the six old requests said; the search does not touch them
    for flt in ({"group_id": str(g1.id)}, {"group_id": str(g3.id)}, {"teacher_id": str(world.teacher.id)}, {"teacher_id": str(world.teacher2.id)}):
        monkeypatch.setenv("PAYMENTS_INDEX", "0")
        get_settings.cache_clear()
        six = {tab: get(world, "/org/payments/status", bucket=tab, limit=1, **flt) for tab in SCREEN}
        monkeypatch.setenv("PAYMENTS_INDEX", "1")
        get_settings.cache_clear()
        for bucket in ("all", "advance"):
            page = get(world, "/org/payments/status", bucket=bucket, limit=1, search="Имя", **flt)
            assert page["tab_counts"] == {tab: {"students": six[tab]["students"], "rows": six[tab]["total"]} for tab in SCREEN}, (flt, bucket)
        assert sum(v["rows"] for v in page["tab_counts"].values()) > 0
    assert get(world, "/org/payments/status", bucket="all", limit=1)["tab_counts"] is None       # no group / teacher: the summary of the centre says it


def test_every_tab_filter_sort_age_and_left_only_is_equal(centre, world, monkeypatch):
    g1, g2, g3, people, mode = centre
    teacher = str(world.teacher.id)
    filters = [{}, {"group_id": str(g1.id)}, {"teacher_id": teacher}, {"teacher_id": str(world.teacher2.id)}, {"search": "Имя01"}, {"teacher_id": teacher, "search": "Ёлкин"},
               {"teacher_id": str(world.other_org.id)}, {"group_id": str(world.foreign_group.id)}]
    combos = [(tab, flt, sort, None, False) for tab in TABS for flt in filters for sort in (None, "debt")]
    combos += [(tab, flt, None, age, False) for tab in ("debtors", "to_pay", "all") for flt in filters[:3] + filters[4:5] for age in AGES[1:]]
    combos += [("advance", flt, sort, None, True) for flt in filters[:3] for sort in (None, "debt")]
    nonempty = 0
    for tab, flt, sort, age, left_only in combos:
        old, new = both(world, monkeypatch, "/org/payments/status", bucket=tab, limit=500, sort=sort, age=age, left_only="true" if left_only else None, **flt)
        counts = (old.pop("tab_counts"), new.pop("tab_counts"))
        assert new == old, (mode, tab, flt, sort, age, left_only)
        assert counts[0] is None and (counts[1] is not None) == bool({"group_id", "teacher_id"} & set(flt)), (tab, flt)
        nonempty += bool(old["total"])
    assert len(combos) > 190 and nonempty > 90, (len(combos), nonempty)


def test_the_sort_kind_of_every_tab_is_the_old_dispatch():
    """The six kinds replace the old ``if`` chain of ``_sort_key``: the kind of every (tab, sort) is what the old chain chose."""
    old = {("advance", False): "advance", ("advance", True): "advance", ("left_open", False): "left_open", ("to_pay", True): "to_pay", ("debtors", False): "debt", ("debtors", True): "debt",
           ("expiring", False): "expiring", ("expiring", True): "debt", ("active", False): "name", ("active", True): "debt", ("paused", False): "name", ("all", False): "name", ("none", False): "name",
           ("all", True): "debt"}
    for (bucket, by_debt), kind in old.items():
        assert pi.sort_kind(bucket, by_debt) == kind, (bucket, by_debt)
