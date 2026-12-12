"""READY1-FIX-B 3.4: «Ждут решения» и «Замены» читают книгу не «загрузчик на группу», а пачками (ТЗ artifacts/analysis/READY1_FIX_B_SPEC.md п. 3.4).

Мир тот же, что в ЛЕДЖЕР-ФРИЗ В (ноябрь 2026): группа «Вт + Чт 15:00», ученик целого месяца платит 800 000 03.11, Аля в группе с 11.11 платит 500 000;
в каждую группу 14.11 владелец записывает среду «с 18.11» (ручкой продукта) - серия ждёт решения; 16.11 её видят в очереди.
Ожидание считается «по одной группе» старыми примитивами (``pairs_of_group``, загрузчик одной группы, ``_card_calc`` одной строки), которые остаются в коде как эталон.

(а) пачка = только группы, не связанные переводами ни прямо, ни по цепочке, и одно допущение; связанные - по одной, как раньше;
(б) все допущения регистрируются до чтения;
число загрузчиков и запросов не растёт с числом групп (1 / 10 / 50)."""
import itertools

import pytest

from src.auth import business_clock as bc
from src.auth import ledger_service as ls
from src.auth.series_decisions import SeriesDecisions
from src.auth.service import AuthService
from src.models.auth import LessonSeriesDecision
from tests.money1b_helpers import set_schedule
from tests.ops_helpers import clock  # noqa: F401  (fixture of the world of the lessons)
from tests.pg_world import count_queries, ensure_billing, give_group_price, make_client, make_group, make_member, make_user, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import D, TT, no_exams, paid, student  # noqa: F401
from tests.test_ledger_freeze_b_pg import due_of  # noqa: F401
from tests.test_ledger_freeze_v_pg import add_series, decide
from tests.test_pay2_api_pg import API, fixed_today, owner, settings_block  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(900)]

SEEN = D(2026, 11, 16)


def build_world(w, fixed_today, count):
    """``count`` groups, each with its own teacher and a waiting series (Wed from 18.11); the first student of a group pays the whole month, the second came 11.11."""
    fixed_today(D(2026, 10, 28))
    settings_block(w, accounting_start_date="2026-11-01", billing_anchor="fixed_day", billing_day=1)
    set_schedule(w, [], w.group)
    groups = []
    for i in range(count):
        teacher = make_user(w.db, "teacher", f"Т{i}")
        make_member(w.db, w.org, teacher, "teacher")
        g = make_group(w.db, w.org, teacher, f"Г{i:02d}")
        give_group_price(w.db, g, 800_000)
        set_schedule(w, TT, g)
        ensure_billing(w, g, price=None)
        full = student(w, fixed_today, g, f"Полный{i}", D(2026, 10, 28))
        late = student(w, fixed_today, g, f"Аля{i}", D(2026, 11, 11), pay_from="2026-11-11")
        paid(w, fixed_today, full, g, 800_000, D(2026, 11, 3))
        paid(w, fixed_today, late, g, 500_000, D(2026, 11, 11))
        add_series(w, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=make_client(w, user=teacher))          # a teacher leaves it «ждёт»
        groups.append((g, full, late))
    fixed_today(SEEN)
    w.db.expire_all()
    return groups


def lesson_id_of(w, g):
    return w.db.query(LessonSeriesDecision.lesson_id).filter(LessonSeriesDecision.group_id == g.id).scalar()


def deco(w):
    return SeriesDecisions(AuthService(w.db))


def count_loaders(monkeypatch):
    made = {"n": 0}
    original = ls.LedgerLoader.__init__

    def counted(self, *a, **k):
        made["n"] += 1
        return original(self, *a, **k)

    monkeypatch.setattr(ls.LedgerLoader, "__init__", counted)
    return made


def alone_pairs(w, groups):
    """The pairs of every group read BY ITSELF (the loader of one group)."""
    svc = deco(w)
    out = {}
    for g in groups:
        slot_id = lesson_id_of(w, g)
        for s, pair in svc.pairs_of_group(w.org.id, g, [slot_id]).items():
            out[(g.id, s)] = pair
    return out


def alone_pieces(w, groups, assume_now):
    """The pieces of the book of every group read BY ITSELF, the series assumed paid from ``now`` or as the table says."""
    out = {}
    now = bc.utc_now()
    for g in groups:
        slot_id = lesson_id_of(w, g)
        loader = ls.LedgerLoader(w.db, str(w.org.id), bc.business_today(), **({"series_assume": {(g.id, slot_id): now}} if assume_now else {}))
        out[(g.id, slot_id)] = SeriesDecisions._pieces_of(loader, g, [slot_id])[slot_id]
    return out


def norm(pieces):
    return sorted((ds, sorted(rows)) for ds, rows in pieces)


def test_b1_all_at_once_equals_one_by_one_in_three_orders(world, fixed_today):
    # hand: four groups of the same shape: the series Wed 18.11 + 25.11 touches both students of each (2 students, dates 18.11 and 25.11); one by one and all at once must say the same, whatever the order of the groups.
    groups = [g for g, *_ in build_world(world, fixed_today, 4)]
    svc = deco(world)
    expected = alone_pairs(world, groups)
    assert len(expected) == 4 and all(count == 2 and len(dates) == 2 for count, dates in expected.values())
    orders = [groups, list(reversed(groups)), groups[2:] + groups[:2]]
    for order in orders:
        got = svc.pairs_of_groups(world.org.id, [(g, [lesson_id_of(world, g)]) for g in order])
        assert got == expected


@pytest.mark.parametrize("assume_now", [True, False])
def test_b2_the_pieces_of_the_cards_all_at_once_equal_one_by_one_in_three_orders(world, fixed_today, assume_now):
    # hand: the cards of the list read the pieces «если платно сейчас» (the series that waits) or «что начислено» (decided «платно»); the same numbers one group at a time.
    built = build_world(world, fixed_today, 4)
    groups = [g for g, *_ in built]
    if not assume_now:
        for g in groups:
            decide(world, g, lesson_id_of(world, g), students="paid")          # decided «платно» - the payroll still waits: the series is in the list
    world.db.expire_all()
    svc = deco(world)
    shown_all = svc._waiting(world.org.id)
    assert len(shown_all) == 4
    expected = alone_pieces(world, groups, assume_now)
    for order in itertools.islice(itertools.permutations(shown_all), 0, 24, 8):          # three different orders
        got = svc._cards_pieces(world.org.id, list(order), bc.utc_now())
        assert {k: norm(v) for k, v in got.items()} == {k: norm(v) for k, v in expected.items()}


def test_b3_two_groups_with_waiting_series_and_a_transfer_between_them_keep_their_sums_and_periods(world, fixed_today):
    # hand: Аля goes from Г00 to Г01 on 12.11 (a transfer): her stay in Г00 closes, her carry moves to Г01; both groups keep a waiting series.  The sums, the periods and the dates of BOTH groups are those of the
    # groups read one by one - and the two groups are NOT put into one loader (they are linked by the transfer): the loaders of the two are made one per group.
    groups = build_world(world, fixed_today, 2)
    (a, _full_a, late_a), (b, _full_b, _late_b) = groups
    fixed_today(D(2026, 11, 12))
    from tests.money1b_helpers import transfer

    transfer(world, late_a, b)
    fixed_today(SEEN)
    world.db.expire_all()
    svc = deco(world)
    expected = alone_pairs(world, [a, b])
    got = svc.pairs_of_groups(world.org.id, [(a, [lesson_id_of(world, a)]), (b, [lesson_id_of(world, b)])])
    assert got == expected
    built = []
    original = ls.LedgerLoader.select

    def spy(self, **kw):
        built.append(kw.get("group_id") or sorted(map(str, kw.get("group_ids") or [])))
        return original(self, **kw)

    import pytest as _p

    mp = _p.MonkeyPatch()
    mp.setattr(ls.LedgerLoader, "select", spy)
    try:
        svc.pairs_of_groups(world.org.id, [(a, [lesson_id_of(world, a)]), (b, [lesson_id_of(world, b)])])
    finally:
        mp.undo()
    assert len(built) == 2 and all(not isinstance(x, list) or len(x) == 1 for x in built), built          # linked groups: one loader (one select) per group
    # the card sums of the list are those of a row read alone
    shown = svc._waiting(world.org.id)
    pieces = svc._cards_pieces(world.org.id, shown, bc.utc_now())
    ref = alone_pieces(world, [a, b], True)
    assert {k: norm(v) for k, v in pieces.items()} == {k: norm(v) for k, v in ref.items()}


@pytest.mark.parametrize("count", [1, 10, 50])
def test_b4_the_number_of_loaders_does_not_grow_with_the_number_of_groups(world, fixed_today, monkeypatch, count):
    build_world(world, fixed_today, count)
    made = count_loaders(monkeypatch)
    items = deco(world).pending(world.org.id, money=True)
    assert len(items) == count
    assert made["n"] <= 3, made          # the pairs (since always) + the cards «if paid now»: a few loaders for ANY number of groups


@pytest.mark.time_limit(1800)
def test_b5_the_number_of_queries_does_not_grow_with_the_number_of_groups(world, fixed_today):
    # LESSONS 81: the same path with 1, 10 and 50 groups of waiting series costs the same number of SQL statements.
    counts = {}
    built = 0
    for count in (1, 10, 50):
        # the world grows: the groups of the earlier rounds stay (and wait), so the path is measured on the whole centre at each size
        if built == 0:
            groups = build_world(world, fixed_today, count)
            built = count
        else:
            extra = build_more(world, fixed_today, built, count)
            built = count
        world.db.expire_all()
        n, items = count_queries(world, lambda: deco(world).pending(world.org.id, money=True))
        assert len(items) == count
        counts[count] = n
    assert counts[1] == counts[10] == counts[50], counts


def build_more(w, fixed_today, have, count):
    """Groups ``have .. count - 1`` in the world that stands (same shape as ``build_world``)."""
    fixed_today(D(2026, 10, 28))
    out = []
    for i in range(have, count):
        teacher = make_user(w.db, "teacher", f"Т{i}")
        make_member(w.db, w.org, teacher, "teacher")
        g = make_group(w.db, w.org, teacher, f"Г{i:02d}")
        give_group_price(w.db, g, 800_000)
        set_schedule(w, TT, g)
        ensure_billing(w, g, price=None)
        full = student(w, fixed_today, g, f"Полный{i}", D(2026, 10, 28))
        late = student(w, fixed_today, g, f"Аля{i}", D(2026, 11, 11), pay_from="2026-11-11")
        paid(w, fixed_today, full, g, 800_000, D(2026, 11, 3))
        paid(w, fixed_today, late, g, 500_000, D(2026, 11, 11))
        add_series(w, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=make_client(w, user=teacher))          # a teacher leaves it «ждёт»
        out.append((g, full, late))
    fixed_today(SEEN)
    return out


def test_b6_the_routes_answer_with_the_numbers_of_the_groups_read_one_by_one(world, fixed_today):
    # hand: every card of the queue says «2 ученика, ср 18.11, ср 25.11, если платно: 2 урока × 100 000 = 200 000»; the badge of «Замены» and its list count the same three series.
    groups = [g for g, *_ in build_world(world, fixed_today, 3)]
    r = owner(world).get(f"{API}/org/one-off-decisions")
    assert r.status_code == 200, r.text
    items = [i for i in r.json()["items"] if i["kind"] == "series"]
    assert sorted(i["groupName"] for i in items) == ["Г00", "Г01", "Г02"]
    nb = " "
    for item in items:
        assert (item["studentsTotal"], item["dates"], item["calcText"]) == (2, ["2026-11-18", "2026-11-25"], f"Если платно: 2{nb}урока × 100{nb}000 = 200{nb}000{nb}сум с ученика")
    badge = owner(world).get(f"{API}/org/substitutions/summary").json()
    assert badge["oneOffDecisionsTotal"] == 3
    listed = owner(world).get(f"{API}/org/substitutions", params={"status": "pending"}).json()
    assert listed["waitingTotal"] == badge["waitingTotal"]
    # the same as the card of a row read alone (``_card_calc`` with no pieces given builds the loader of its own group)
    svc = deco(world)
    shown = svc._waiting(world.org.id)
    for row, group, count, dates in shown:
        alone = svc._card_calc(world.org.id, group, row, dates, bc.utc_now(), True)
        mine = next(i for i in items if i["groupId"] == str(group.id))
        assert (alone["students"], alone["calcText"], alone["paidLabel"]) == (mine["studentsTotal"], mine["calcText"], mine["paidLabel"])
