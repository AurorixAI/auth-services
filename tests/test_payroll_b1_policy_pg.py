"""PAYROLL-MONTH B1 / Б1: the mechanism of the rules of a centre learns a key «by months» (the basis of the payroll): the first choice acts for all the time, a change from the 1st day of the NEXT
month (Asia/Tashkent), a return to the value in force removes the pending change, the journal (section «payroll») says «было» = the value in force NOW.  The keys of the lessons are untouched
(their own tests are green without an edit).  The expectation is worked out by hand in the comment BEFORE the call.

World: a centre that has not chosen (``payroll_basis_unset``: the real default), today Thu 26.11.2026 12:00 Tashkent."""
import dataclasses
from datetime import date, timedelta

import pytest

from src.auth import centre_policy as cp
from src.auth.centre_policy import CentrePolicy
from src.auth.money_journal_actions import POLICY_CHANGED
from src.models.auth import Organization, OrgMoneyAudit

from tests.ops_helpers import build_org, clock, needs_pg, pg_session, run_parallel  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]
B = cp.PAYROLL_BASIS


@pytest.fixture
def w(pg_session, clock):
    clock.set("2026-11-26 12:00")
    world = build_org(pg_session)
    pg_session.commit()
    world.clock = clock
    return world


def tick(w):
    """The journal is ordered by the moment: a frozen clock would give two lines one moment - every write of a test is one minute after the one before."""
    w.clock.state["now"] += timedelta(minutes=1)


def put(w, value, db=None, *, step=True):
    if step:
        tick(w)
    return cp.update(db or w.db, w.org.id, w.owner.id, {B: value})


def versions(w):
    w.db.expire_all()
    org = w.db.query(Organization).filter_by(id=w.org.id).one()
    return [{k: v for k, v in x.items() if k != "at"} for x in (org.settings or {}).get("policy", {}).get(B, [])]


def month_value(w, first):
    w.db.expire_all()
    return CentrePolicy.of(w.db, w.org.id).value(B, first)


def journal(w):
    return cp.history(w.db, w.org.id, section=cp.PAYROLL_SECTION)["items"]


def test_nothing_chosen_is_none_for_every_month(w):
    """Nothing stored: the value is ``None`` for any month (the key has no default), the words say «не выбрано»."""
    for first in (date(2020, 1, 1), date(2026, 11, 1), date(2030, 1, 1)):
        assert month_value(w, first) is None
    assert cp.KEYS[B].default is None and cp.KEYS[B].words(None) == "не выбрано" and cp.KEYS[B].by_month is True
    assert journal(w) == []


def test_the_first_choice_acts_for_all_the_time(w):
    """Hand: nothing chosen -> «за все проведённые уроки»: ONE version ``from = min`` (not from today, not from the next month): January 2020, November 2026, 2030 - all ``held``.
    The journal: one line, before ``None``, after ``held``, kind ``first``, the author is the owner."""
    put(w, cp.BASIS_HELD)
    assert versions(w) == [{"from": "min", "value": "held"}]
    for first in (date(2020, 1, 1), date(2026, 10, 1), date(2026, 11, 1), date(2027, 6, 1)):
        assert month_value(w, first) == "held"
    (line,) = journal(w)
    assert (line["details"]["before"], line["details"]["after"], line["details"]["kind"], line["details"]["from"], line["details"]["section"]) == (None, "held", "first", "min", "payroll")
    assert line["text"] == "За что платим преподавателю: не выбрано → за все проведённые уроки" and line["actor_id"] == str(w.owner.id)


def test_a_change_acts_from_the_next_month_and_the_journal_says_what_is_in_force_now(w):
    """Hand: 26.11 choose ``paid`` (all the time), then change to ``held``: the new version starts 01.12.2026; November (01.11) stays ``paid``, December (01.12) and later are ``held``.
    The journal has two lines; the second: before = ``paid`` (in force NOW, not the future), after = ``held``, from 2026-12-01, the words end with «(с декабря 2026)»."""
    put(w, cp.BASIS_PAID)
    put(w, cp.BASIS_HELD)
    assert versions(w) == [{"from": "min", "value": "paid"}, {"from": "2026-12-01", "value": "held"}]
    assert [month_value(w, date(2026, m, 1)) for m in (10, 11, 12)] == ["paid", "paid", "held"] and month_value(w, date(2027, 3, 1)) == "held"
    newest = journal(w)[0]
    assert (newest["details"]["before"], newest["details"]["after"], newest["details"]["from"], newest["details"]["kind"]) == ("paid", "held", "2026-12-01", "change")
    assert newest["text"] == "За что платим преподавателю: за оплаченные уроки → за все проведённые уроки (с декабря 2026)"
    assert len(journal(w)) == 2


def test_the_same_value_writes_nothing_and_only_the_withdrawal_removes_the_pending_change(w):
    """Hand: paid (min); held (pending from 01.12) = 2 lines; held again - the pending one already says so: no line, versions as before; paid again (the value in force) - B1 pack 2: NOT a withdrawal,
    nothing changes (versions as before, 2 lines); ``cancel_pending`` of 2026-12 REMOVES the version (versions = [min paid]) and writes one line (kind ``cancelled``, before = after = ``paid``); a second
    withdrawal finds nothing: ``False``, no line.  Lines in all: 3."""
    put(w, "paid")
    put(w, "held")
    snapshot = versions(w)
    put(w, "held")
    assert versions(w) == snapshot and len(journal(w)) == 2
    put(w, "paid")
    assert versions(w) == snapshot and len(journal(w)) == 2
    tick(w)
    assert cp.cancel_pending(w.db, w.org.id, w.owner.id, B, "2026-12") is True
    assert versions(w) == [{"from": "min", "value": "paid"}] and month_value(w, date(2026, 12, 1)) == "paid"
    last = journal(w)[0]
    assert (last["details"]["kind"], last["details"]["before"], last["details"]["after"]) == ("cancelled", "paid", "paid")
    assert last["text"] == "За что платим преподавателю: смена на «за все проведённые уроки» с декабря 2026 отменена, остаётся «за оплаченные уроки»"
    put(w, "paid")
    assert cp.cancel_pending(w.db, w.org.id, w.owner.id, B, "2026-12") is False
    assert len(journal(w)) == 3


def test_a_third_value_replaces_the_pending_version_with_the_same_from(w, monkeypatch):
    """The mechanism is general (not «two values»): a test key with three values.  Hand: a (min); b pending from 01.12; c on the same day REPLACES it (versions [a min, c 01.12], not three), the journal
    says before = ``a`` (in force now), after = ``c``, kind ``replaced``."""
    key = dataclasses.replace(cp.KEYS[B], name="x_by_month", allowed=("a", "b", "c"), labels=())
    monkeypatch.setitem(cp.KEYS, "x_by_month", key)
    for value in ("a", "b", "c"):
        tick(w)
        cp.update(w.db, w.org.id, w.owner.id, {"x_by_month": value})
    w.db.expire_all()
    stored = [{k: v for k, v in x.items() if k != "at"} for x in w.db.query(Organization).filter_by(id=w.org.id).one().settings["policy"]["x_by_month"]]
    assert stored == [{"from": "min", "value": "a"}, {"from": "2026-12-01", "value": "c"}]
    newest = journal(w)[0]["details"]
    assert (newest["before"], newest["after"], newest["kind"]) == ("a", "c", "replaced")


@pytest.mark.parametrize("now, starts", [
    ("2026-11-30 23:59", "2026-12-01"),     # the last minute of November in Tashkent: the next month is December
    ("2026-12-01 00:01", "2027-01-01"),     # one minute later it is December: the next month is January of the next year
    ("2026-12-31 23:59", "2027-01-01"),
    ("2027-01-01 00:01", "2027-02-01"),
])
def test_the_boundary_of_the_day_is_the_one_of_tashkent(w, clock, now, starts):
    """Hand: the 'next month' is by the Tashkent calendar day (UTC+5): at 30.11 23:59 (= 18:59 UTC) it is still November -> from 01.12; at 01.12 00:01 (= 30.11 19:01 UTC) it is December already ->
    from 01.01.2027; the year turns over at 31.12 23:59 -> 01.01.2027 and 01.01.2027 00:01 -> 01.02.2027."""
    clock.set("2026-11-01 09:00")
    put(w, "paid")
    clock.set(now)
    put(w, "held", step=False)
    assert versions(w)[-1] == {"from": starts, "value": "held"}


def test_the_two_owners_at_once_leave_one_consistent_history(w):
    """Hand: two owners choose at the same moment, one ``held`` and one ``paid`` (nothing chosen yet).  The row of the centre is locked: the first writes ``min`` and the second sees it - so the
    result is ONE version from ``min`` and at most ONE pending change, never two ``min`` and never a lost line: lines = versions written; the first line has before ``None`` and no other has.  (Б9.6: the two values differ - EXACTLY two versions, the winner from ``min``, the loser from 01.12.)"""
    w.db.commit()
    results = run_parallel(w, lambda svc: put(w, "held", svc.db, step=False), lambda svc: put(w, "paid", svc.db, step=False))
    assert [e for _, e in results] == [None, None], results
    stored = versions(w)
    # Б9.6: the values differ, so there are EXACTLY two versions: the winner of the lock is in force from ``min``, the loser is the pending change from 01.12 with the OTHER value
    assert [v["from"] for v in stored] == ["min", "2026-12-01"] and {v["value"] for v in stored} == {"held", "paid"} and stored[0]["value"] != stored[1]["value"]
    lines = sorted(journal(w), key=lambda l: l["details"]["before"] is not None)             # the first line (before None) then the change
    assert len(lines) == 2 and (lines[0]["details"]["before"], lines[0]["details"]["after"], lines[0]["details"]["kind"]) == (None, stored[0]["value"], "first")
    assert (lines[1]["details"]["before"], lines[1]["details"]["after"], lines[1]["details"]["kind"], lines[1]["details"]["from"]) == (stored[0]["value"], stored[1]["value"], "change", "2026-12-01")
    assert month_value(w, date(2026, 11, 1)) == stored[0]["value"] and month_value(w, date(2026, 12, 1)) == stored[1]["value"]       # November is the winner's, December the loser's


def test_the_lines_of_the_two_sections_do_not_mix_and_the_lessons_keys_are_as_before(w):
    """The journal of the lessons shows no line of the payroll and the other way round; a lesson key written next to the basis changes in the old way (from today, the section «lessons»)
    and does not touch the basis."""
    put(w, "held")
    tick(w)
    cp.update(w.db, w.org.id, w.owner.id, {cp.LESSON_WINDOW_DAYS: 14})
    lessons = cp.history(w.db, w.org.id)["items"]
    assert [i["key"] for i in lessons] == [cp.LESSON_WINDOW_DAYS] and [i["key"] for i in journal(w)] == [B]
    w.db.expire_all()
    block = w.db.query(Organization).filter_by(id=w.org.id).one().settings["policy"]
    assert block[cp.LESSON_WINDOW_DAYS][-1]["from"] == "2026-11-26" and month_value(w, date(2026, 11, 1)) == "held"
    assert w.db.query(OrgMoneyAudit).filter_by(org_id=w.org.id, action=POLICY_CHANGED).count() == 2


def test_a_value_that_is_not_allowed_is_refused_and_changes_nothing(w):
    from src.auth.ops_rules import OpsError

    for bad in ("both", "", None, True, 1):
        with pytest.raises(OpsError) as caught:
            cp.update(w.db, w.org.id, w.owner.id, {B: bad})
        assert caught.value.code == "POLICY_VALUE_INVALID", bad
        w.db.rollback()
    assert versions(w) == [] and journal(w) == []
