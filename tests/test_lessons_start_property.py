"""ALGO-95 R3 p.6 (the stopped day): the move of the start over random worlds WITH stops, late days and corrections - no database.  What the move says (the date, the lessons that appear and go) is what the lessons really are
afterwards, and the way back gives the same lessons.  2 000 worlds, a fixed seed."""
import random
from collections import Counter
from datetime import date, datetime, timedelta
from types import SimpleNamespace as NS

import pytest

from src.auth import business_clock as bc
from src.auth import lessons_start as L
from src.auth import schedule_composition as sc

pytestmark = pytest.mark.time_limit(120)
NOW = datetime(2027, 1, 25, 6, 0)
ACCOUNTING = date(2027, 1, 1)
WITH_REVISIONS = False


def build(days):
    group = NS(id="g", schedule=[{"id": d["id"], "dayOfWeek": d["wd"], "startTime": "15:00", "endTime": "16:00", "format": "offline", "validFrom": d["vf"].isoformat()} for d in days], status="active", settings=None,
              archived_intervals=None, active_intervals=None)
    stops = {d["id"]: [(d["stop"][0], d["stop"][1].isoformat())] for d in days if d.get("stop")}
    overrides = [NS(scope="recurring", lesson_id=d["id"], effective_date=r[0].isoformat(), payload={"dayOfWeek": r[1], "startTime": "15:00", "endTime": "16:00", "format": "offline"}, created_at=r[2])
                 for d in days for r in d.get("rev", [])]
    return group, sc.facts_of(group, {d["id"]: d["rec"] for d in days}, stops, overrides, {})


def state_of(days):
    group, facts = build(days)
    return L.read_state(None, None, group, loader=NS(_facts_of=lambda _g: facts))


def real(days, a, b):
    """The lessons the group REALLY has in ``a .. b``: every day by its corrections up to its stop as it stands (the one function the books read)."""
    _group, facts = build(days)
    out = set()
    for slot in facts.slots:
        for day, _ in sc.slot_days(slot, a, b, sc.stop_at(facts.stops.get(slot.lesson_id, ()), datetime.max), facts.revisions.get(slot.lesson_id, ()), (), lambda d, p: None):
            out.add((slot.lesson_id, day))
    return out


def moved(days, plan):
    """The days as the move leaves them: ``validFrom`` of every moved day is the new start, the corrections as the plan moved them."""
    ids = {s.lesson_id for s in plan.slots}
    out = []
    for d in days:
        copy = dict(d)
        if d["id"] in ids:
            copy["vf"] = plan.target
            copy["rev"] = [(date.fromisoformat(r.effective_date), r.payload["dayOfWeek"], r.written) for r in plan.revisions_new[d["id"]]]
        out.append(copy)
    return out


def accepted(state, plan):
    """What the service lets through: no later day turns into an original one, no stopped day is left with no lesson."""
    return L.originals_after(state, plan.target) == state.originals and not plan.vanishing


def test_the_move_of_the_start_is_what_it_says_on_random_worlds_with_stops(monkeypatch):
    monkeypatch.setattr(bc, "utc_now", lambda: NOW)
    rnd = random.Random(95)
    bad, example = Counter(), {}
    tried = went = back_checked = back_refused = vanishing_refused = 0
    for _ in range(2000):
        rec0 = datetime(2027, 1, rnd.randint(4, 14), rnd.randint(4, 16), 0)
        days = []
        first_from = rec0.date() + timedelta(days=rnd.choice([0, 0, 1, 2, 5]))          # the first schedule is written «from» ONE day
        for i, wd in enumerate(rnd.sample(range(1, 8), rnd.randint(1, 4))):
            late = rnd.random() < 0.3
            rec = rec0 + (timedelta(days=rnd.randint(2, 8)) if late and i else timedelta(hours=rnd.choice([0, 0, 1, 20, 26])))
            vf = max(rec.date(), rec.date() + timedelta(days=rnd.choice([0, 0, 1, 2, 5]))) if late and i else max(rec.date(), first_from)
            day = dict(id=f"s{i}", wd=wd, vf=vf, rec=rec)
            if rnd.random() < 0.4:
                written = rec + timedelta(days=rnd.randint(0, 6), hours=1)
                day["stop"] = (written, (written + timedelta(days=rnd.randint(1, 9))).date())
            if WITH_REVISIONS and rnd.random() < 0.25:
                written = rec + timedelta(hours=1)
                day["rev"] = [((written + timedelta(days=rnd.randint(1, 4))).date(), rnd.randint(1, 7), written)]
            days.append(day)
        state = state_of(days)
        if state.start is None:
            continue
        plan = L.plan_move(state, state.start + timedelta(days=rnd.randint(-14, 14)), ACCOUNTING)
        if plan.target == state.start:
            continue
        tried += 1

        def note(what):
            bad[what] += 1
            example.setdefault(what, (days, str(state.start), str(plan.target)))

        if plan.vanishing:
            vanishing_refused += 1
            continue
        if L.originals_after(state, plan.target) != state.originals:
            continue
        went += 1
        after = moved(days, plan)
        lo, hi = ACCOUNTING, date(2027, 2, 28)
        before_lessons, after_lessons = real(days, lo, hi), real(after, lo, hi)
        appeared, gone = after_lessons - before_lessons, before_lessons - after_lessons
        s2 = state_of(after)
        if s2.start != plan.target:
            note("the date after the move is not the date of the answer")
        if appeared != set(plan.appeared):
            note("the lessons that appear are not the ones named")
        if gone != set(plan.removed):
            note("the lessons that go are not the ones named")
        if s2.originals - state.originals:
            note("a day written later became an original one")
        back = L.plan_move(s2, state.start, ACCOUNTING)
        if back.target != state.start:
            note("the way back leads to another date")
            continue
        if not accepted(s2, back):          # a day written the hour before the first lesson turns into an original one at the old date: the refusal LESSONS_START_LATER_DAY, nothing is written
            back_refused += 1
            continue
        back_checked += 1
        if real(moved(after, back), lo, hi) != before_lessons:
            note("there and back gives other lessons")
    assert tried > 500 and went > 200 and back_checked > 200 and vanishing_refused > 20, (tried, went, back_checked, back_refused, vanishing_refused)
    for what, (days, was, target) in example.items():
        print('EX', what, was, '->', target, [{k: (str(v) if k != 'rev' else [str(x) for x in v]) for k, v in d.items()} for d in days])
    assert not bad, (dict(bad), {k: v for k, v in list(example.items())[:2]})
