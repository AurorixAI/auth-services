"""PAYROLL-MONTH B1 / Б3: the ONE door.  A centre that has not chosen what it pays for has NO payroll: every payroll route answers 409 ``PAYROLL_BASIS_REQUIRED`` (a teacher: «Центр ещё не настроил расчёт
зарплаты») without a sum, a sheet and a payout cannot be made; every other route of the product that used to read the payroll (price, lesson type, teacher of a lesson, payments, pause, leave, a decision of
an additional lesson, the estimate of a substitute, the night check, the removal of a member) works as if the payroll part were not there - never 409 / 500 because of the basis.

World: ``lesson_rules_helpers.world`` (the group «Г» Mon / Wed 10:00, nine students who paid 450 000 for November, today Thu 26.11.2026 12:00) and the worlds of the older packs; the centre has NOT
chosen (``payroll_basis_unset``).  The expectation is by hand in the comments: here it is a status and «there is no sum», not a number."""
import json
from datetime import date, timedelta
from uuid import uuid4

import pytest

from tests.lesson_rules_helpers import MON, WED, world, clock, pg_session, needs_pg, client, API  # noqa: F401
from tests.payf_helpers import D, pay

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]
ORG = f"{API}/org"
OWNER_TEXT = "Выберите, за что платите преподавателям"
TEACHER_TEXT = "Центр ещё не настроил расчёт зарплаты"


def refused(r, text=OWNER_TEXT):
    d = r.json()["detail"]
    assert r.status_code == 409 and d["code"] == "PAYROLL_BASIS_REQUIRED" and d["message"] == text, (r.status_code, r.text[:300])
    return d


def mentions_pay(obj, path=""):
    """Every place of an answer where the PAYROLL speaks: a key with «payroll» / «sheet» in its name that holds something."""
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if ("payroll" in k.lower() or "sheet" in k.lower()) and v not in (None, [], {}, 0, False, ""):
                found.append(f"{path}/{k}")
            found += mentions_pay(v, f"{path}/{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found += mentions_pay(v, f"{path}[{i}]")
    return found


def test_every_payroll_route_of_the_owner_is_refused_without_a_sum(pg_session, clock):
    """Hand: the 14 payroll routes of the owner answer 409 with the code and the words, nothing else in the body (no total / amount / sheets); the settings, the rates, the basis and the counter of the
    menu stay open (200).  Nothing was created: the list of sheets (after the choice) is empty - checked in the test of the first choice."""
    w, g, people, members = world(pg_session, clock)
    c, P = client(w, "owner"), f"{ORG}/payroll"
    sid, pid = uuid4(), uuid4()
    calls = [
        c.get(f"{P}/months/2026-11"), c.post(f"{P}/months/2026-11/calculate", json={}), c.get(f"{P}/months/2026-11/export.xlsx"),
        c.post(f"{P}/sheets", json={"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": "x"}), c.get(f"{P}/sheets"), c.get(f"{P}/sheets?month=2026-11"),
        c.get(f"{P}/sheets/{sid}"), c.patch(f"{P}/sheets/{sid}", json={"revision": 1, "note": "x"}), c.get(f"{P}/sheets/{sid}/revisions"), c.get(f"{P}/sheets/{sid}/diff"),
        c.get(f"{P}/sheets/{sid}/export.xlsx"), c.get(f"{P}/payouts"), c.post(f"{P}/sheets/{sid}/payouts", json={"amount": 1000, "paid_on": "2026-11-26", "method": "cash"}),
        c.post(f"{P}/payouts/{pid}/void", json={"reason": "ошибка"}),
    ]
    assert len(calls) == 14
    for r in calls:
        d = refused(r)
        assert set(d) == {"code", "message"}
    assert [c.get(f"{P}/settings").status_code, c.get(f"{P}/rates").status_code, c.get(f"{P}/basis").status_code, c.get(f"{P}/basis/history").status_code, c.get(f"{P}/changed-months").status_code] == [200] * 5
    assert c.get(f"{P}/changed-months").json() == {"items": []}
    assert c.put(f"{P}/settings", json={"divisor": 12}).status_code == 200
    assert client(w, "admin").get(f"{P}/months/2026-11").status_code == 403           # the administrator is refused for the OLD reason (the owner's money), the door is not the first one


def test_the_teacher_is_told_and_gets_no_sum(pg_session, clock):
    """Hand: «Моя зарплата» of a teacher - the month and the list of months - 409 with the words for a teacher; not the words of the owner."""
    w, g, people, members = world(pg_session, clock)
    for url in (f"{ORG}/me/payroll?month=2026-11", f"{ORG}/me/payroll?month=2026-10", f"{ORG}/me/payroll/months"):
        refused(client(w, "A").get(url), TEACHER_TEXT)


def test_a_sheet_and_a_payout_cannot_exist_before_the_choice_and_can_right_after_it(pg_session, clock):
    """Hand: before the choice the save of a sheet is 409 and nothing is written; after ``PUT basis`` (any value) the same body is accepted (201) and the payout of that sheet too - the invariant the
    rule «the first choice acts for all the months» stands on: no sheet, no payout without a basis.  The month is 26.11 (a draft)."""
    from tests.lesson_rules_helpers import give_rate

    w, g, people, members = world(pg_session, clock)
    give_rate(w)
    body = {"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": "x"}
    refused(client(w, "owner").post(f"{ORG}/payroll/sheets", json=body))
    w.db.expire_all()
    from src.models.auth import PayrollPayout, PayrollSheet

    assert (w.db.query(PayrollSheet).filter_by(org_id=w.org.id).count(), w.db.query(PayrollPayout).filter_by(org_id=w.org.id).count()) == (0, 0)          # this centre's: the database is shared by the tests of a worker
    assert client(w, "owner").put(f"{ORG}/payroll/basis", json={"basis": "paid"}).status_code == 200
    from tests.lesson_rules_helpers import save_sheet

    sheet = save_sheet(w).json()
    assert client(w, "owner").get(f"{ORG}/payroll/sheets").json()[0]["id"] == sheet["id"]


def test_the_routes_that_are_not_payroll_work_without_the_payroll_part(pg_session, clock):
    """Hand: nothing in the list below answers 409 / 500; the answers carry no payroll part (no key about a payroll or a sheet that holds something).  The centre has a SAVED sheet of October
    that an old centre without the data update could have (written by the fixture, with a line of the group and of every student): the price change, the lesson type and the payments that used to
    measure it say nothing about it."""
    from tests.ops_helpers import closed_sheet

    w, g, people, members = world(pg_session, clock)
    closed_sheet(w, w.A, date(2026, 11, 1), saved="2026-11-20 12:00")
    from src.models.auth import PayrollSheet

    sheet = w.db.query(PayrollSheet).filter_by(org_id=w.org.id).one()
    sheet.lines = [{"group_id": str(g.id), "membership_id": str(m.id)} for m in members]            # the old sheet HAS a line of the group and of every student: the change of a price / a type measures it
    w.db.commit()
    owner = client(w, "owner")
    answers = {}

    def ok(name, r, codes=(200, 201)):
        assert r.status_code in codes, (name, r.status_code, r.text[:300])
        answers[name] = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}

    ok("pay", owner.post(f"{ORG}/memberships/{members[0].id}/payments", json={"amount": 100_000, "paid_on": "2026-11-25", "method": "cash"}))
    ok("void", owner.post(f"{ORG}/payments/{answers['pay']['payment']['id']}/void", json={"reason": "Внесено по ошибке"}))
    ok("price-dry", owner.put(f"{ORG}/groups/{g.id}/price?dry_run=1", json={"amount": 500_000, "valid_from": "2026-11-20"}))
    ok("price", owner.put(f"{ORG}/groups/{g.id}/price", json={"amount": 500_000, "valid_from": "2026-11-20"}))
    ok("override", owner.put(f"{ORG}/memberships/{members[1].id}/price-override", json={"amount": 400_000, "valid_from": "2026-11-20", "reason": "Скидка"}))
    ok("type", owner.put(f"{ORG}/groups/{g.id}/lesson-type", json={"lesson_type": "pair", "valid_from": "2026-11-20"}))
    ok("teacher", owner.put(f"{ORG}/groups/{g.id}/lesson-teacher", json={"lessonDate": "2026-12-02", "lessonId": WED, "teacherId": str(w.B.id), "reason": "Болезнь"}))
    ok("pause", owner.post(f"{ORG}/memberships/{members[2].id}/pauses", json={"first_day": "2026-11-27", "last_day": "2026-11-30"}))
    ok("leave-preview", owner.get(f"{ORG}/groups/{g.id}/students/{people[3].id}/leave-preview"))
    ok("leave", owner.post(f"{ORG}/groups/{g.id}/students/{people[3].id}/leave", json={"settle": []}))
    ok("removal", owner.get(f"{ORG}/members/{w.member('A').id}/removal-impact"))
    assert answers["removal"].pop("payroll") == {"unsaved_months": [], "unpaid_months": [], "text": ""}          # the shape stays, the lists and the words are empty (not «не сохранена» for every month)
    answers["pause"].pop("payroll", None)             # the pause counts the SAVED sheets that carry the student (a fixture sheet here; in a real centre without a basis there is none): not a calculation, not the basis
    for name, body in answers.items():
        assert mentions_pay(body) == [], (name, mentions_pay(body))
    assert "PAYROLL_BASIS" not in json.dumps(answers, ensure_ascii=False)


def test_the_night_check_skips_the_payroll_checks_with_the_note_and_does_not_fail(pg_session, clock):
    """Hand: the closed sheet of October of a centre without a basis (an old centre that missed the data update): the drift check I-3(г) is SKIPPED - the note «payroll_no_basis» = 1 sheet - and the run
    does not raise; no finding is made of it."""
    from src.auth import money_reconcile as mr
    from tests.ops_helpers import closed_sheet

    w, g, people, members = world(pg_session, clock)
    closed_sheet(w, w.A, date(2026, 10, 1), saved="2026-11-05 12:00")
    gaps = {}
    found = mr._drift(w.db, w.org.id, [closed_sheet_row for closed_sheet_row in w.db.query(__import__("src.models.auth", fromlist=["PayrollSheet"]).PayrollSheet).filter_by(org_id=w.org.id)], date(2026, 11, 26), gaps)
    assert found == [] and gaps == {mr.GAP_PAYROLL_NO_BASIS: 1}
    assert mr.reconcile_org(w.db, w.org.id, today=date(2026, 11, 26), snapshots=[]) is not None


def test_the_estimate_of_a_substitute_and_the_decision_of_an_additional_lesson_have_no_sum_without_a_basis(pg_session, clock):
    """Hand: the owner's window of a substitute: every candidate has ``substitutePayEstimate`` null and the reason ``BASIS_MISSING`` (not 0, not a number); the queue of the additional lessons
    shows the lesson without an estimate and the decision «оплатить» is still accepted."""
    from tests.b2_helpers import build_d2
    from tests.test_ops_b2_decide_pg import one

    clock.set("2026-10-21 14:00")
    w = build_d2(pg_session)
    item = one(w, "A", "L3", "2026-10-27")
    cands = client(w, "owner").get(f"{ORG}/substitutions/{item['id']}/candidates").json()["candidates"]
    assert cands and {(c["substitutePayEstimate"], c["substitutePayEstimateReason"]) for c in cands} == {(None, "BASIS_MISSING")}
    admin = client(w, "admin").get(f"{ORG}/substitutions/{item['id']}/candidates").json()["candidates"]
    assert {c["substitutePayEstimateReason"] for c in admin} == {"HIDDEN"}                  # the administrator's reason is the old one
    # the additional lesson of the older world: the queue and the decision
    from tests.ops_helpers import build_org
    from tests.test_p154_money_pg import decide, extra_world

    w2 = build_org(pg_session)
    g2, st2, ms2, made = extra_world(w2, clock, "wait", "A")
    queue = client(w2, "owner").get(f"{ORG}/one-off-decisions").json()
    assert queue["total"] == 1 and queue["items"][0]["lessonId"] == made and queue["items"][0].get("payEstimate") in (None, {}), queue["items"][0]
    decide(w2, "owner", made, "pay")


def test_the_basis_is_read_in_one_place_only():
    """Invariant 8 of the analysis: the key is read in ONE place - ``PayrollService.basis_at`` (the door ``_collect`` and the guards ask it); no other file of ``src/auth`` names the key, and the
    payroll names it for a READ once (``.value(centre_policy.PAYROLL_BASIS``); the page of the settings reads it through ``month_view``)."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "src" / "auth"
    users = sorted(p.name for p in root.glob("*.py") if re.search(r"\bPAYROLL_BASIS\b|[\"']payroll_basis[\"']", p.read_text(encoding="utf-8")))
    assert users == ["centre_policy.py", "payroll_service.py"], users
    text = (root / "payroll_service.py").read_text(encoding="utf-8")
    assert text.count(".value(centre_policy.PAYROLL_BASIS") == 1 and text.count("def basis_at") == 1
