"""PAYROLL-MONTH B1 / Б9.8: the sweep «the centre has NOT chosen the basis» is wider: the actions of the product that are NOT payroll (archive of a group, a transfer, a refund, the return of a student on the
day he left, the cancellation of a lesson by the centre, the decision on an excuse, the dismissal of a teacher, ``/org/payroll-periods`` and the reopening of a month, the whole night check over several
centres where ONE has no basis) work as if the payroll part were not there: no 500, no 409 because of the basis, no payroll part in the answer.  Every test builds its own centre (no shared answers, no
shared world); the centre has the real default (``payroll_basis_unset``).  Hand: the expectation is a status and «no payroll in the answer», the money numbers are the ones of the older tests.

World: ``lesson_rules_helpers.world`` (the group «Г» Mon / Wed 10:00, nine students who paid 450 000 for November, today Thu 26.11.2026 12:00)."""
import json
from datetime import date

import pytest

from tests.lesson_rules_helpers import MON, WED, PAST_MON, marks_of, reconcile, save, teacher_cancels, world, clock, pg_session, needs_pg, client, API  # noqa: F401
from tests.payroll_b1_helpers import ORG
from tests.test_payroll_b1_door_pg import mentions_pay

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]


def silent(name, r, codes=(200, 201)):
    """The answer is a success, the basis is not named and no key of the answer speaks of a payroll / a sheet with something in it.  Returns the body."""
    assert r.status_code in codes, (name, r.status_code, r.text[:300])
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    assert "PAYROLL_BASIS" not in json.dumps(body, ensure_ascii=False) and mentions_pay(body) == [], (name, mentions_pay(body))
    return body


def leave_with_refund(w, g, person):
    """The leaving as the screen does it: the preview, then the leaving with the refund of the advance it offered."""
    owner = client(w, "owner")
    preview = owner.get(f"{ORG}/groups/{g.id}/students/{person.id}/leave-preview").json()
    items = []
    for m in preview["memberships"]:
        money = m["money"]
        base = {"membership_id": m["membership_id"], "expected_as_of": preview["as_of"], "expected_advance": money["advance"], "expected_unpaid": money["unpaid"], "expected_refundable": money["refundable"]}
        items.append({**base, "action": "refund", "method": "cash", "reason": "Группа закрыта"} if money["refundable"] else {**base, "action": "keep"})
    return silent("leave", owner.post(f"{ORG}/groups/{g.id}/students/{person.id}/leave", json={"settle": items}))


def test_the_archive_of_a_group_works_without_the_payroll_part(pg_session, clock):
    """Hand: the archive is first refused for the active students (the old rule), then the nine leave (each advance refunded) and the administrator archives the group: 200, the group is archived, nothing
    of a payroll in any answer."""
    w, g, people, members = world(pg_session, clock)
    blocked = client(w, "admin").post(f"{ORG}/groups/{g.id}/archive", json={"missedLessonsAction": "cancel", "reason": "Закрыта"})
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "GROUP_ARCHIVE_BLOCKED"
    for person in people:
        leave_with_refund(w, g, person)
    done = silent("archive", client(w, "admin").post(f"{ORG}/groups/{g.id}/archive", json={"missedLessonsAction": "cancel", "reason": "Закрыта"}))
    assert done.get("status") == "archived" or done.get("isActive") is False or done.get("archived"), done


def test_the_transfer_of_a_student_to_another_group_works_without_the_payroll_part(pg_session, clock):
    """Hand: the student moves from «Г» to a second group of the same teacher: the preview (``dry_run``) and the real transfer answer 200 and do not speak of a payroll."""
    from tests.ops_helpers import new_group, new_slot
    from tests.pg_world import give_group_price
    from tests.payf_helpers import D

    w, g, people, members = world(pg_session, clock)
    g2 = new_group(pg_session, w.org, w.ids, "G2", "Вторая", w.A, [new_slot("lesson-tue", 2, "10:00", "11:30", "2026-01-01")])
    give_group_price(pg_session, g2, 450_000, valid_from=D(2026, 1, 1))
    pg_session.commit()
    url = f"{ORG}/groups/{g2.id}/students/{people[0].id}"
    silent("transfer-dry", client(w, "owner").post(url, params={"mode": "transfer", "dry_run": "true"}, json={"from_group_id": str(g.id)}))
    silent("transfer", client(w, "owner").post(url, params={"mode": "transfer"}, json={"from_group_id": str(g.id)}))


def test_a_refund_to_a_student_works_without_the_payroll_part(pg_session, clock):
    """Hand: the first student puts 450 000 more on his account (an advance: December in advance) and gets it back in cash: the payment and the refund answer 201, nothing of a payroll."""
    w, g, people, members = world(pg_session, clock)
    silent("pay", client(w, "owner").post(f"{ORG}/memberships/{members[0].id}/payments", json={"amount": 450_000, "paid_on": "2026-11-26", "method": "cash"}))
    silent("refund", client(w, "owner").post(f"{ORG}/memberships/{members[0].id}/refunds", json={"amount": 450_000, "method": "cash", "reason": "ученик ушёл"}))


def test_a_student_who_comes_back_on_the_day_he_left_works_without_the_payroll_part(pg_session, clock):
    """Hand: the student leaves the group on 26.11 and the same day the administrator puts him back (mode ``add``): both 200 / 201, nothing of a payroll."""
    w, g, people, members = world(pg_session, clock)
    silent("leave", client(w, "owner").post(f"{ORG}/groups/{g.id}/students/{people[0].id}/leave", json={"settle": []}))
    silent("return", client(w, "owner").post(f"{ORG}/groups/{g.id}/students/{people[0].id}", params={"mode": "add"}, json={}), codes=(200, 201))


def test_the_cancellation_of_a_lesson_by_the_centre_works_without_the_payroll_part(pg_session, clock):
    """Hand: the owner cancels the lesson of Mon 23.11 that nobody started («урока не было») and gives the kind «праздник»: both answer 200, nothing of a payroll."""
    from tests.lesson_rules_helpers import kind_in_db, set_kind

    w, g, people, members = world(pg_session, clock)
    silent("cancel", teacher_cancels(w, g, who="owner"))
    silent("kind", set_kind(w, g, "holiday", who="owner", expected=kind_in_db(w, g)[1], reason="Праздничный день"), codes=(200, 201))


def test_the_decision_on_an_excuse_works_without_the_payroll_part(pg_session, clock):
    """Hand: Wed 25.11 the first student is «уважительная» (a reason), the owner approves it: 200, nothing of a payroll in the answer."""
    from src.models.auth import AttendanceExcuse

    w, g, people, members = world(pg_session, clock)
    reconcile(w, g, "2026-11-25", WED, who="owner")
    marks = marks_of(people, mark="present")
    marks[str(people[0].id)] = "excused"
    silent("save", save(w, g, people, "2026-11-25", WED, who="owner", status="in_progress", marks=marks, excuseReasons={str(people[0].id): "Болел"}))
    w.db.expire_all()
    excuse = w.db.query(AttendanceExcuse).filter_by(student_id=people[0].id).one()
    silent("review", client(w, "owner").post(f"{API}/org/attendance/excuses/{excuse.id}/review", json={"decision": "confirmed"}))


def test_the_dismissal_of_a_teacher_works_without_the_payroll_part(pg_session, clock):
    """Hand: the owner hands the groups of the teacher A over to B (POST) and removes A from the centre: both 200, the answers say nothing of a payroll (the window before it has an empty payroll part: tested
    in the door test)."""
    w, g, people, members = world(pg_session, clock)
    member = w.ids("member_A")
    silent("handover", client(w, "owner").post(f"{ORG}/members/{member}/handover", json={"assignments": [{"groupId": str(g.id), "teacherId": str(w.B.id)}]}))
    silent("remove", client(w, "owner").delete(f"{ORG}/members/{member}"))


def test_the_list_of_the_closed_months_and_the_reopening_work_without_the_basis(pg_session, clock):
    """Hand: an old centre that missed the data update has a CLOSED sheet of October (the fixture).  ``GET /org/payroll-periods`` lists it (state ``closed``) and the owner reopens the month with a
    reason: 200 ``changed`` true, state ``reopened`` - the basis is not asked (it is not a calculation)."""
    from tests.ops_helpers import closed_sheet

    w, g, people, members = world(pg_session, clock)
    closed_sheet(w, w.A, date(2026, 10, 1), saved="2026-11-05 12:00")
    listed = client(w, "owner").get(f"{ORG}/payroll-periods", params={"month": "2026-10"})
    assert listed.status_code == 200 and [i["state"] for i in listed.json()["items"]] == ["closed"], listed.text
    row = listed.json()["items"][0]
    done = client(w, "owner").post(f"{ORG}/payroll-periods/2026-10/reopen", json={"teacher_id": str(w.A.id), "reason": "Ошибка в отметках", "sheet_revision": row.get("sheetRevision") or 1})
    assert done.status_code == 200 and done.json()["changed"] is True and done.json()["state"] == "reopened", done.text
    assert "PAYROLL_BASIS" not in done.text


def test_the_whole_night_check_over_several_centres_where_one_has_no_basis(pg_session, clock):
    """Hand: centre ONE has not chosen and has an old closed sheet (the check of its drift is skipped - the note ``payroll_no_basis`` - and nothing fails; the fixture sheet has a total of 100 and no lines: a finding of its own, ``total``); centre TWO chose ``paid``: Wed 25.11 held, nine
    present (eight paid: 150 000), the sheet saved on 02.12 (it closes November), the ninth pays on 03.12 (+ 18 750): the check finds ONE drift (I-3) in the centre TWO and none in ONE.  The run does not
    fail for ONE (``failed`` is empty), both centres are checked."""
    from src.auth import money_reconcile as mr
    from tests.ops_helpers import closed_sheet
    from tests.payroll_b1_helpers import WED as WED_B1, build, choose, hold, save_sheet

    one, g1, people1, members1 = world(pg_session, clock, salt="one")
    closed_sheet(one, one.A, date(2026, 10, 1), saved="2026-11-05 12:00")
    two, g2, people2, members2 = build(pg_session, clock, payers=range(8))
    choose(two, "paid")
    hold(two, g2, people2, "2026-11-25", WED_B1)
    clock.set("2026-12-02 12:00")
    saved = save_sheet(two, "2026-11", )
    assert saved.status_code == 201 and saved.json()["total_amount"] == 150_000, saved.text
    clock.set("2026-12-03 12:00")
    paid = client(two, "owner").post(f"{ORG}/memberships/{members2[8].id}/payments", json={"amount": 450_000, "paid_on": "2026-12-03", "method": "cash"})
    assert paid.status_code == 201, paid.text
    result = mr.run(pg_session, apply=False, today=date(2026, 12, 3), only=[one.org.id, two.org.id])
    assert result["failed"] == [] and result["centres"] == 2, {k: result[k] for k in ("failed", "centres", "findings")}
    found = [f for f in mr.reconcile_org(pg_session, two.org.id, today=date(2026, 12, 3), snapshots=[]) if f.invariant == "I-3"]
    assert [f.subject_id for f in found] == [saved.json()["id"]]
    # ONE: its fixture sheet (a total of 100 with no lines) is a finding of its OWN («total»), never a drift of the payroll: the drift check is skipped for a centre without a basis
    assert [f for f in mr.reconcile_org(pg_session, one.org.id, today=date(2026, 12, 3), snapshots=[]) if f.invariant == "I-3" and f.details.get("what") != "total"] == []
