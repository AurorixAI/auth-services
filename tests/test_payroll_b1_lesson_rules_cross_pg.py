"""PAYROLL-B1 x LESSON-RULES: the crossings of the two packs after the merge of the branches; every expectation is worked out BY HAND in the comment before the call (a number that does not match
is not adjusted - the test stops).  Everything goes through the roads of the product (LESSONS 135).

World W1 (``payroll_b1_helpers``): the group «Г» Mon / Wed / Fri, price 450 000, the teacher's rate 50 %, the divisor 12: one student at one lesson = 450 000 x 50 % / 12 = 18 750.  Eight students
(0..7) paid on 01.11, the ninth has not.  Today Thu 26.11.2026 12:00; the lesson that is cancelled is Mon 23.11 (3 days ago, in the window of the teacher)."""
from datetime import date

import pytest

from tests.lesson_rules_helpers import MON, PAST_MON, WED, kind_in_db, marks_of, reconcile, save, set_kind, teacher_cancels
from tests.payroll_b1_helpers import ORG, build, calc, choose, clock, client, needs_pg, pg_session  # noqa: F401

pytestmark = needs_pg
HELD, PAID = 168_750, 150_000                      # nine present at one lesson on «held» (9 x 18 750) / eight payers on «paid» (8 x 18 750)
LESSONS = f"{ORG}/settings/lessons"


def world(pg_session, clock, basis):
    w, g, people, members = build(pg_session, clock, payers=range(8))
    choose(w, basis)
    return w, g, people, members


# ------------------------------------------------------------------------------------ (а) a cancellation that waits pays nothing
@pytest.mark.parametrize("basis, after_the_lesson", [("paid", PAID), ("held", HELD)])
@pytest.mark.parametrize("outcome", ["holiday", "centre", "withdrawn", "given_back"])
def test_a_waiting_cancellation_pays_no_salary_before_and_after_the_decision_only_the_return_pays(pg_session, clock, basis, after_the_lesson, outcome):
    """Hand: the only lesson of November that exists is Mon 23.11, the teacher cancels it (``unconfirmed``).  No lesson is held, so the salary of the teacher is 0 in BOTH bases: while it waits;
    after «праздник» (not a lesson); after «по вине центра» (not a lesson); after the teacher withdraws it (the lesson is «без отметки» again, nothing was held).  Only «Урок был» followed by the
    holding with nine present pays: held 9 x 18 750 = 168 750, paid 8 x 18 750 = 150 000 (the ninth student has not paid)."""
    w, g, people, members = world(pg_session, clock, basis)
    teacher_cancels(w, g)
    assert kind_in_db(w, g)[1] == "unconfirmed" and calc(w)["total_amount"] == 0
    owner = client(w, "owner")
    if outcome in ("holiday", "centre"):
        set_kind(w, g, outcome, reason="Решение владельца" if outcome == "centre" else None)
        assert calc(w)["total_amount"] == 0
    elif outcome == "withdrawn":
        assert client(w, "A").post(f"{ORG}/groups/{g.id}/lessons/withdraw-cancellation", json={"lessonDate": PAST_MON, "lessonId": MON}).status_code == 200
        assert calc(w)["total_amount"] == 0
    else:
        assert owner.post(f"{ORG}/groups/{g.id}/lessons/restore", json={"lessonDate": PAST_MON, "lessonId": MON, "reason": "Урок был"}).status_code == 200
        assert calc(w)["total_amount"] == 0                                           # given back, not yet held: nothing is paid
        reconcile(w, g, PAST_MON, MON, who="owner")
        save(w, g, people, PAST_MON, MON, who="owner", marks=marks_of(people, first_present=9))
        assert calc(w)["total_amount"] == after_the_lesson
        return
    assert calc(w)["total_amount"] == 0


# ------------------------------------------------------------------------------------ (б) the gate of the month works under both bases
@pytest.mark.parametrize("basis, total", [("paid", PAID), ("held", HELD)])
def test_the_gate_of_the_closing_save_holds_under_both_bases_and_lets_go_after_the_decision(pg_session, clock, basis, total):
    """Hand: Wed 25.11 is held with nine present (paid 150 000 / held 168 750); Mon 23.11 is cancelled by the teacher and waits.  After the month's end (02.12) the closing save (POST) and the re-save (PATCH
    of a draft saved on 26.11) are refused 409 ``UNCONFIRMED_CANCELLATIONS`` with ``count`` 1 in both bases; nothing is written by the refusal; after «праздник» the save passes with the same sum."""
    w, g, people, members = world(pg_session, clock, basis)
    reconcile(w, g, "2026-11-25", WED, who="owner")
    save(w, g, people, "2026-11-25", WED, who="owner", marks=marks_of(people, first_present=9))
    teacher_cancels(w, g)
    owner = client(w, "owner")
    draft = owner.post(f"{ORG}/payroll/sheets", json={"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": calc(w)["source_fingerprint"], "confirm_open_lessons": True})
    assert draft.status_code == 201 and draft.json()["total_amount"] == total, draft.text          # 26.11: the month is not over - a draft, no gate
    clock.set("2026-12-02 12:00")
    r = owner.patch(f"{ORG}/payroll/sheets/{draft.json()['id']}", json={"revision": draft.json()["revision"], "note": "Проверка", "confirm_open_lessons": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "UNCONFIRMED_CANCELLATIONS" and r.json()["detail"]["count"] == 1, r.text
    fresh = {"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": calc(w)["source_fingerprint"], "confirm_open_lessons": True, "revision": draft.json()["revision"]}
    r = owner.post(f"{ORG}/payroll/sheets", json=fresh)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "UNCONFIRMED_CANCELLATIONS", r.text
    assert [s["total_amount"] for s in owner.get(f"{ORG}/payroll/sheets", params={"month": "2026-11"}).json()] == [total]          # still the draft
    clock.set("2026-12-02 12:30")
    set_kind(w, g, "holiday")
    fresh["expected_fingerprint"] = calc(w)["source_fingerprint"]
    r = owner.post(f"{ORG}/payroll/sheets", json=fresh)
    assert r.status_code == 201 and r.json()["total_amount"] == total, r.text


# ------------------------------------------------------------------------------------ (в) a centre that has not chosen the basis
@pytest.mark.payroll_basis_unset
def test_the_centre_without_the_basis_runs_the_whole_cancellation_chain_without_409_or_500(pg_session, clock):
    """Hand: the real default (no basis).  The teacher cancels Mon 23.11 (200, waits); the lists «История» of the owner (200); the owner reads and changes the rules of the lessons (200, the
    window 14 days stays and the basis is NOT among the rules written); the owner confirms by a dry run and then for real («праздник», 200); the teacher cancels Wed 25.11 and withdraws it (200, 200).
    Not one answer is 409 / 500; the payroll's own roads say 409 ``PAYROLL_BASIS_REQUIRED`` (that is the only place where the basis is asked)."""
    w, g, people, members = build(pg_session, clock, payers=range(8))
    teacher_cancels(w, g)
    owner = client(w, "owner")
    assert owner.get(f"{ORG}/substitutions", params={"status": "decided"}).status_code == 200 and owner.get(f"{ORG}/substitutions").status_code == 200
    r = owner.put(LESSONS, json={"teacher_lesson_window_days": 14})
    assert r.status_code == 200, r.text
    assert owner.get(LESSONS).status_code == 200 and owner.get(f"{LESSONS}/history").status_code == 200
    set_kind(w, g, "holiday", dry_run=True)
    assert kind_in_db(w, g)[1] == "unconfirmed"                                       # the dry run wrote nothing
    set_kind(w, g, "holiday")
    assert kind_in_db(w, g)[1] == "holiday"
    teacher_cancels(w, g, day="2026-11-25", lesson=WED)
    assert client(w, "A").post(f"{ORG}/groups/{g.id}/lessons/withdraw-cancellation", json={"lessonDate": "2026-11-25", "lessonId": WED}).status_code == 200
    r = owner.post(f"{ORG}/payroll/months/2026-11/calculate", json={"teacher_ids": [str(w.A.id)]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "PAYROLL_BASIS_REQUIRED", r.text
    assert owner.get(f"{ORG}/payroll/basis").json()["chosen"] is False


# ------------------------------------------------------------------------------------ (г) the window of the lessons and the basis
@pytest.mark.payroll_basis_unset
def test_one_settings_request_cannot_carry_the_basis_and_the_service_writes_both_blocks_without_loss(pg_session, clock):
    """Hand: ``PUT /org/settings/lessons`` takes the rules of the lessons only (extra fields forbidden): a body with the window AND ``payroll_basis`` is 422 and writes NOTHING (the window stays at the
    default 7, no basis).  The one call that carries both keys (the service, as the owner's two settings would) writes both versions: the window 14 and the basis ``held`` are read back.  (Two requests at
    once, both orders: the pairs ``policy`` x ``basis`` of ``test_lesson_rules_c11_settings_race_pg``.)"""
    from src.auth import centre_policy
    from src.models.auth import Organization

    w, g, people, members = build(pg_session, clock, payers=range(8))
    owner = client(w, "owner")
    before = owner.get(LESSONS).json()
    r = owner.put(LESSONS, json={"teacher_lesson_window_days": 14, "payroll_basis": "held"})
    assert r.status_code == 422, r.text
    assert owner.get(LESSONS).json() == before and owner.get(f"{ORG}/payroll/basis").json()["chosen"] is False
    centre_policy.update(pg_session, str(w.org.id), str(w.owner.id), {"teacher_lesson_window_days": 14, "payroll_basis": "held"})
    pg_session.commit()
    pg_session.expire_all()
    block = pg_session.get(Organization, w.org.id).settings["policy"]
    assert (block["teacher_lesson_window_days"][-1]["value"], block["payroll_basis"][-1]["value"]) == (14, "held")
    assert owner.get(f"{ORG}/payroll/basis").json()["basis"] == "held"
