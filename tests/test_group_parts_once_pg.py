"""READY1-FIX-B 4.4: групповые части расчёта читаются и вычисляются один раз на загрузчик (ТЗ artifacts/analysis/READY1_FIX_B_SPEC.md п. 4.4).

(а) ``_read_schedule``: группа уже прочитана и состав загрузчика не менялся - участников заново не перебирают;
    участников добавили после первого прохода (порция) - группа новых читается;
(б) ``_template`` (``schedule_composition``): окно одного состава считается один раз на загрузчик, второй состав с тем же ключом берёт готовый ответ;
    другой ключ (слот ещё не записан в момент договора) считается заново и даёт свой ответ.
Равенство денег ловят эталон (``money_golden.sh``) и прежние наборы расчёта."""
from datetime import datetime

import pytest

from src.auth import business_clock as bc
from src.auth import ledger_service as ls
from src.auth import schedule_rules
from src.models.auth import StudentGroup
from tests.ops_helpers import clock  # noqa: F401  (fixture of the world of the lessons)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import D  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, owner, settings_block  # noqa: F401  (fixture)
from tests.test_series_batch_loaders_pg import build_world

pytestmark = [needs_pg, pytest.mark.time_limit(600)]


class CountingMembers(dict):
    """A dict that counts how many times it was walked (``values`` / ``items`` / ``__iter__``)."""

    walks = 0

    def values(self):
        type(self).walks += 1
        return super().values()

    def items(self):
        type(self).walks += 1
        return super().items()

    def __iter__(self):
        type(self).walks += 1
        return super().__iter__()


def membership_ids(w, student, group):
    return [m for (m,) in w.db.query(StudentGroup.id).filter(StudentGroup.student_id == student.id, StudentGroup.group_id == group.id)]


def make_loader(w):
    return ls.LedgerLoader(w.db, str(w.org.id), bc.business_today())


def test_c1_a_group_already_read_does_not_walk_the_members_again(world, fixed_today):
    # hand: two groups, two students each = 4 memberships; the loader reads both groups once (a pass over the members); ten more asks about group 1 walk nothing and read nothing
    (g1, full1, late1), (g2, full2, late2) = build_world(world, fixed_today, 2)
    loader = make_loader(world)
    loader.load_facts([m for st, g in ((full1, g1), (late1, g1), (full2, g2), (late2, g2)) for m in membership_ids(world, st, g)])
    loader.members = CountingMembers(loader.members)
    loader._read_schedule(g1)          # the first ask after the facts: the loader's groups are read together
    assert {g1.id, g2.id} <= loader._scheduled
    CountingMembers.walks = 0
    for _ in range(10):
        loader._read_schedule(g1)
        loader._read_schedule(g2)
    assert CountingMembers.walks == 0          # before the fix: 20 passes over the members


def test_c2_members_added_after_the_first_pass_read_their_group(world, fixed_today):
    # hand: the loader is run in portions (the night reconciliation): group 2 comes in a later portion - after the early exit of group 1 it is read all the same
    (g1, full1, _late1), (g2, full2, _late2) = build_world(world, fixed_today, 2)
    loader = make_loader(world)
    loader.load_facts(membership_ids(world, full1, g1))
    loader._read_schedule(g1)
    loader._read_schedule(g1)
    assert g2.id not in loader._scheduled
    loader.load_facts(membership_ids(world, full2, g2))          # the second portion: the members grew
    loader._read_schedule(g1)          # asked about the OLD group: the new one is read too
    assert g2.id in loader._scheduled


def test_c3_a_group_met_by_an_ask_is_read_once_even_when_it_has_no_members(world, fixed_today):
    # hand: a group of no member of the loader (the first ask is about it) is read once and then stays read
    (g1, full1, _late1), (g2, _full2, _late2) = build_world(world, fixed_today, 2)
    loader = make_loader(world)
    loader.load_facts(membership_ids(world, full1, g1))
    loader._read_schedule(g2)
    assert {g1.id, g2.id} <= loader._scheduled
    from src.auth.service import AuthService

    asked = []
    original = AuthService._preload_schedule_data
    AuthService._preload_schedule_data = lambda self, ids, **kw: (asked.append(list(ids)), original(self, ids, **kw))[1]
    try:
        loader._read_schedule(g2)
        loader._read_schedule(g1)
    finally:
        AuthService._preload_schedule_data = original
    assert asked == []


def count_payloads(monkeypatch):
    made = {"n": 0}
    original = schedule_rules.revised_payload

    def counted(*a, **k):
        made["n"] += 1
        return original(*a, **k)

    monkeypatch.setattr(schedule_rules, "revised_payload", counted)
    return made


def test_c4_the_template_of_a_window_is_worked_out_once_per_key(world, fixed_today, monkeypatch):
    # hand: group 1 «Вт + Чт» + a slot of Wed from 18.11: the same window asked by two compositions of the SAME group (two agreements of two moments, both after every slot was written) = one run
    (g1, *_), = build_world(world, fixed_today, 1)
    loader = make_loader(world)
    made = count_payloads(monkeypatch)
    first = loader.composition(g1, datetime(2026, 11, 20), None).pattern(D(2026, 11, 1), D(2026, 11, 30), False)
    after_first = made["n"]
    assert after_first > 0 and len(first) > 0
    second = loader.composition(g1, datetime(2026, 12, 1), None).pattern(D(2026, 11, 1), D(2026, 11, 30), False)
    assert made["n"] == after_first            # before the fix: twice as many
    assert list(second) == list(first)
    again = loader.composition(g1, datetime(2026, 12, 1), None).pattern(D(2026, 11, 1), D(2026, 11, 30), False)
    assert again == second and made["n"] == after_first


def test_c5_another_key_is_worked_out_again_and_says_its_own(world, fixed_today, monkeypatch):
    # hand: a moment BEFORE the slot of Wed was written down (the owner wrote it 14.11) keeps no such slot: another set of kept slots = another key = another answer (fewer lessons), not the stored one
    (g1, *_), = build_world(world, fixed_today, 1)
    loader = make_loader(world)
    late = loader.composition(g1, datetime(2026, 12, 1), None).pattern(D(2026, 11, 1), D(2026, 11, 30), False)
    made = count_payloads(monkeypatch)
    early = loader.composition(g1, datetime(2026, 11, 2), None).pattern(D(2026, 11, 1), D(2026, 11, 30), False)
    assert made["n"] > 0
    assert len(early) < len(late)
    assert [d for d, _ in early] == [d for d, _ in late if d.isoweekday() in (2, 4)]


def test_c6_the_answer_is_not_a_list_the_reader_can_change(world, fixed_today):
    (g1, *_), = build_world(world, fixed_today, 1)
    loader = make_loader(world)
    got = loader.composition(g1, datetime(2026, 12, 1), None).pattern(D(2026, 11, 1), D(2026, 11, 30), False)
    assert isinstance(got, tuple)
