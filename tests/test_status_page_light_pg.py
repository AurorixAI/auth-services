"""READY1-FIX-B 4.2: вкладка «Все» считает только страницу (ТЗ artifacts/analysis/READY1_FIX_B_SPEC.md п. 4.2; инварианты И1, И6).

Путь страницы: лёгкий список участий области (те же SQL-фильтры) -> сортировка тем же ``_sort_key`` -> полный расчёт ТОЛЬКО участий страницы.  Эталон «как было» — тот же запрос при выключенном
``payments_service.LIGHT_STATUS_PAGE`` (полный путь: считает всех, режет срез).  Ожидания считаются руками (центр из 220 участий; имена с «ё» / апострофом / двойным пробелом).
Равенство денег на настоящих данных ловит ``money_golden.sh``."""
from datetime import date

import pytest
from sqlalchemy import event

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from src.auth import payments_service as pservice
from src.models.auth import Student
from tests.ledger_redis_helpers import old_way  # noqa: F401  (fixture)
from tests.money1b_helpers import MWF, add, set_schedule, transfer
from tests.pg_world import ensure_billing, give_group_price, make_group, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, owner, settings_block  # noqa: F401  (fixtures)
from tests.test_payments_service_pg import pay

pytestmark = [needs_pg, pytest.mark.time_limit(900), pytest.mark.usefixtures("old_way")]      # ALGO-79 C1a: this file is about the light path of the old way (the new one is compared with it in ``test_payments_index_equal_pg``)
D = date
LAST = ["Ёлкин", "Абдуллаев", "Юсупов", "Каримов", "О'Нил", "Зуев", "Ахмедов", "Ёжиков", "Орлова", "Тошматов"]


def student(w, last, first):
    s = Student(org_id=w.org.id, first_name=first, last_name=last, class_level=9, status="new")
    w.db.add(s)
    w.db.commit()
    return s


def group(w, name, teacher):
    g = make_group(w.db, w.org, teacher, name)
    g.max_students = None
    give_group_price(w.db, g, 600_000)
    set_schedule(w, MWF, g)
    ensure_billing(w, g, price=None)
    w.db.commit()
    return g


def fill(w, g, students):
    r = owner(w).post(f"{API}/org/groups/{g.id}/students/bulk", params={"mode": "add"}, json={"student_ids": [str(s.id) for s in students]})
    assert r.status_code == 200 and r.json()["added"] == len(students), r.text[:300]


def big_world(w, fixed_today):
    """220 участий: Физика (преподаватель 1) 100, Химия (преподаватель 1) 70, Биология (преподаватель 2) 50; двое учатся в двух группах; часть платит.  Пакеты по 12 занятий: у платящих есть «хватит до»."""
    fixed_today(D(2026, 11, 21))
    settings_block(w, accounting_start_date="2026-10-01", billing_anchor="fixed_day", billing_day=1, period_mode="lessons", lessons_per_payment=12)
    g1, g2, g3 = group(w, "Физика", w.teacher), group(w, "Химия", w.teacher), group(w, "Биология", w.teacher2)
    people = [student(w, LAST[i % len(LAST)], f"Имя{i:03d}") for i in range(216)]
    special = [student(w, "Ёлкин", "Анна  Мария"), student(w, "О'Нил", "Шон"), student(w, "Двойной", "Ученик"), student(w, "Двойной", "Партнёр")]
    allp = people + special
    fill(w, g1, allp[:100])
    fill(w, g2, allp[100:170])
    fill(w, g3, allp[170:216] + [special[0]])
    fill(w, g1, [special[1]])
    fill(w, g3, [special[2]])                  # «Двойной Ученик»: Биология и Химия
    fill(w, g2, [special[2], special[3]])
    for s in allp[:30]:
        pay(w, s, g1, amount=300_000, paid_on=D(2026, 11, 3))
    return g1, g2, g3, allp


def get(w, **params):
    w.db.expire_all()
    r = owner(w).get(f"{API}/org/payments/status", params={"bucket": "all", **params})
    assert r.status_code == 200, r.text[:300]
    return r.json()


def full(w, monkeypatch, **params):
    """Эталон: тот же запрос полным путём (считает всех, режет срез)."""
    with monkeypatch.context() as m:
        m.setattr(pservice, "LIGHT_STATUS_PAGE", False, raising=False)
        return get(w, limit=500, **params)


def same_as_slice(w, ref, limit, offset, **params):
    page = get(w, limit=limit, offset=offset, **params)
    want = {**ref, "items": ref["items"][offset: offset + limit], "limit": limit, "offset": offset}
    assert page == want, (limit, offset, params)


class RunCounter:
    def __init__(self, monkeypatch):
        self.calls = 0
        original = bl.run_ledger

        def counted(*a, **k):
            self.calls += 1
            return original(*a, **k)

        monkeypatch.setattr(bl, "run_ledger", counted)


def test_a_page_of_the_all_tab_runs_the_ledger_only_for_its_own_participations(world, fixed_today, monkeypatch):
    # hand: 220 участий, страница limit=50 без переводов = 50 расчётов (до правки: 220)
    big_world(world, fixed_today)
    counter = RunCounter(monkeypatch)
    page = get(world, limit=50)
    assert page["total"] >= 200 and len(page["items"]) == 50
    assert counter.calls <= 50, counter.calls
    counter.calls = 0
    last = get(world, limit=50, offset=page["total"] - 10)
    assert len(last["items"]) == 10 and counter.calls <= 10, counter.calls


def test_every_page_is_a_slice_of_the_full_list_for_every_offset_and_limit(world, fixed_today, monkeypatch):
    g1, g2, g3, allp = big_world(world, fixed_today)
    ref = full(world, monkeypatch)
    n = ref["total"]
    assert n >= 200 and ref["students"] == len({x["student_id"] for x in ref["items"]})
    assert any(x["paid_through_forecast"] for x in ref["items"]), "в эталоне нет ни одного «хватит до»: тест не ловит forecasts"
    for limit in (50, 200):
        for offset in range(0, n + 1, 50):
            same_as_slice(world, ref, limit, offset)
    for offset in range(0, n + 1):
        same_as_slice(world, ref, 1, offset)
    same_as_slice(world, ref, 50, n + 1000)                       # пустая страница за концом


def test_a_student_with_two_active_participations_is_the_same_on_a_page_of_one_of_them(world, fixed_today, monkeypatch):
    g1, g2, g3, allp = big_world(world, fixed_today)
    ref = full(world, monkeypatch)
    sid = str(allp[-2].id)                                         # «Двойной Ученик»: Биология и Химия
    at = [i for i, x in enumerate(ref["items"]) if x["student_id"] == sid]
    assert len(at) == 2 and at[1] == at[0] + 1
    same_as_slice(world, ref, 1, at[0])
    same_as_slice(world, ref, 1, at[1])
    same_as_slice(world, ref, 2, at[0])


@pytest.mark.parametrize("params", [
    {"search": "ё"}, {"search": "Ёлкин"}, {"search": "ёлкин"}, {"search": "О'Нил"}, {"search": "анна  мария"}, {"search": "  двойной   партнёр "}, {"search": "несуществующий"},
])
def test_search_is_the_same_as_the_full_list(world, fixed_today, monkeypatch, params):
    big_world(world, fixed_today)
    ref = full(world, monkeypatch, **params)
    for offset in range(0, ref["total"] + 1, 50):
        same_as_slice(world, ref, 50, offset, **params)
    same_as_slice(world, ref, 1, 0, **params)
    same_as_slice(world, ref, 200, 0, **params)


def test_group_and_teacher_filters_are_the_same_as_the_full_list(world, fixed_today, monkeypatch):
    g1, g2, g3, _ = big_world(world, fixed_today)
    for params in ({"group_id": str(g1.id)}, {"group_id": str(g3.id)}, {"teacher_id": str(world.teacher.id)}, {"teacher_id": str(world.teacher2.id)},
                   {"teacher_id": str(world.teacher.id), "search": "ё"}, {"group_id": str(g2.id), "search": "Имя1"}):
        ref = full(world, monkeypatch, **params)
        assert ref["total"] > 0, params
        for limit in (1, 50, 200):
            for offset in range(0, ref["total"] + 1, 50 if limit != 1 else 17):
                same_as_slice(world, ref, limit, offset, **params)


def test_sort_debt_age_and_left_only_go_the_full_way(world, fixed_today, monkeypatch):
    big_world(world, fixed_today)
    counter = RunCounter(monkeypatch)
    get(world, limit=50, sort="debt")
    assert counter.calls >= 200, counter.calls
    counter.calls = 0
    get(world, limit=50, age="to_30")
    assert counter.calls >= 200, counter.calls
    counter.calls = 0
    get(world, limit=50, left_only="true")
    assert counter.calls >= 200, counter.calls


def chain_world(w, fixed_today, groups):
    """Ученик идёт по цепочке из ``groups`` групп (переводы Г1 -> Г2 -> ...); рядом ещё четыре ученика."""
    fixed_today(D(2026, 11, 21))
    settings_block(w, accounting_start_date="2026-10-01", billing_anchor="fixed_day", billing_day=1)
    gs = [group(w, f"Цепь {i:02d}", w.teacher) for i in range(groups)]
    walker = student(w, "Бегунов", "Цепь")
    fill(w, gs[0], [walker] + [student(w, f"Сосед{i}", "Рядом") for i in range(4)])
    pay(w, walker, gs[0], amount=300_000, paid_on=D(2026, 11, 3))
    for g in gs[1:]:
        transfer(w, walker, g)
    return gs, walker


@pytest.mark.parametrize("groups,fallback", [(4, False), (10, True)])
def test_a_chain_of_transfers_is_the_same_and_a_chain_longer_than_eight_goes_the_full_way(world, fixed_today, monkeypatch, groups, fallback):
    # hand: 10 групп = 9 переводов = 10 участий; страница стартует с живого (последнего) и за 8 шагов успевает 9 участий -> 10-е не посчитано -> откат
    gs, walker = chain_world(world, fixed_today, groups)
    ref = full(world, monkeypatch)
    loads = []
    original = ls.LedgerLoader.load
    monkeypatch.setattr(ls.LedgerLoader, "load", lambda self, **kw: (loads.append(kw), original(self, **kw))[1])
    for offset in range(0, ref["total"] + 1):
        same_as_slice(world, ref, 1, offset)
    same_as_slice(world, ref, 50, 0)
    assert bool(loads) is fallback, (groups, len(loads))


def test_a_page_of_the_all_tab_reads_the_prices_exactly_once(world, fixed_today, monkeypatch):
    # hand: ONE load of the facts per request -> group_prices and membership_price_overrides are each selected once (before: twice, the second load_facts re-read the prices)
    big_world(world, fixed_today)
    counter = RunCounter(monkeypatch)
    statements = []
    engine = world.db.get_bind()
    listener = lambda conn, cur, stmt, *a: statements.append(" ".join(stmt.split()))
    event.listen(engine, "before_cursor_execute", listener)
    try:
        page = get(world, limit=50)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert len(page["items"]) == 50
    # the light path answered: the ledger ran once per row of the page (50), not once per participation of the centre (220 > limit); the full path would give >= 200
    assert page["total"] >= 200 and counter.calls == 50, (page["total"], counter.calls)
    reads = {t: sum(q.upper().startswith("SELECT") and f"FROM {t}" in q for q in statements) for t in ("group_prices", "membership_price_overrides")}
    assert reads == {"group_prices": 1, "membership_price_overrides": 1}, reads
