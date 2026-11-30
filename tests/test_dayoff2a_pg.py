"""DAYOFF-2А (PostgreSQL): taking a deduction away is never silent (``DAYOFF2A_SPEC.md`` С1-С4 + Р2-1, Р2-2, Р2-8..Р2-10, Р2-16).  Every test goes the road of the product (LESSONS 135): the cancellation, the payments,
the refunds, the change of the kind, the return of the lesson are requests of the screens; the database is only read.

World: ``lesson_rules_helpers.world`` (the group «Г», Mon / Wed 10:00-11:30, 9 lessons in November, price 450 000, every student paid 450 000 on 01.11, the recalculation on; today Thu 26.11.2026).  Mon 23.11 cancelled
«по вине центра» deducts 450 000 / 9 = 50 000 from every student (the account (advance, unpaid, recalculated) = (50 000, 0, 50 000)); the future Mon 30.11 the same."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from src.models.auth import GroupAttendance, OrgMoneyAudit
from tests.lesson_rules_helpers import MON, PAST_MON, account, accounts, kind_in_db, set_kind, teacher_cancels, world, clock, pg_session, needs_pg, client, API  # noqa: F401
from tests.payf_helpers import cancel

pytestmark = needs_pg
FUTURE_MON = "2026-11-30"
LINES = "recalc_removed_with_debt"
TITLE = "Из этого перерасчёта уже выдано — возникнет долг"


def export_answer(name: str, body) -> None:
    """With ``DAYOFF2A_ANSWERS_DIR`` set the REAL answer is written as a file for the screens (rule 178); otherwise nothing."""
    target = os.environ.get("DAYOFF2A_ANSWERS_DIR")
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        (Path(target) / f"{name}.json").write_text(json.dumps(body, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def refund(w, member, amount: int, who: str = "owner", expect=(200, 201)):
    r = client(w, who).post(f"{API}/org/memberships/{member.id}/refunds", json={"amount": amount, "method": "cash", "reason": "Вернули"})
    assert r.status_code in expect, r.text
    return r


def window(w, g, *, day=PAST_MON, lesson=MON, to="holiday", expected="centre"):
    r = set_kind(w, g, to, day=day, lesson=lesson, expected=expected, reason="Это был праздник", dry_run=True)
    return r.json()


def change(w, g, *, confirm=None, expect=200, day=PAST_MON, lesson=MON, to="holiday", expected="centre"):
    extra = {"confirmDebts": confirm} if confirm is not None else {}
    return set_kind(w, g, to, day=day, lesson=lesson, expected=expected, reason="Это был праздник", expect=expect, **extra)


def journal(w):
    w.db.expire_all()
    return w.db.query(OrgMoneyAudit).filter_by(org_id=w.org.id, action=LINES).order_by(OrgMoneyAudit.occurred_at).all()


def debts_of(block):
    return [{"membershipId": d["membershipId"], "debt": d["debt"]} for d in block["debts"]]


# ===================================================================================== С1: the window counts the deduction in both directions
def test_c1_the_window_names_the_deductions_the_change_to_a_holiday_takes_away(pg_session, clock):
    """Hand (3 students, 450 000 / 9 lessons = 50 000): Mon 23.11 «по вине центра» -> «праздник»: the window answers three rows of 50 000, the total 150 000, three students; no debt block; nothing is written.
    The old code answered ``total`` 0 and the constant «Ученикам: без перерасчёта» (the hole Ц4а)."""
    w, g, people, members = world(pg_session, clock, students=3)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    assert accounts(w, members) == [(50_000, 0, 50_000)] * 3
    win = window(w, g)
    assert [(r["name"], r["amount"]) for r in win["removed"]] == [(f"Ученик{i} Тест", 50_000) for i in (1, 2, 3)]
    assert (win["removed_total"], win["removed_students"], win["total"], win["issued"]) == (150_000, 3, 0, None)
    assert win["holiday_text"].startswith("Ученикам снимем перерасчёт: всего 150") and "3 ученика" in win["holiday_text"] and "без перерасчёта" not in win["holiday_text"]
    assert kind_in_db(w, g) == ("cancelled", "centre") and accounts(w, members) == [(50_000, 0, 50_000)] * 3
    export_answer("c1_window_removed_three", win)


def test_c1_nothing_to_take_away_keeps_the_old_words_and_the_other_direction_is_as_it_was(pg_session, clock):
    """(1) a lesson cancelled as a «праздник» -> «по вине центра»: nothing is taken away (``removed`` empty), the window names the ADDED deduction as before (3 × 50 000); (2) the setting of the recalculation is
    off: a change to «праздник» has nothing to take away: the old sentence «Ученикам: без перерасчёта»."""
    w, g, people, members = world(pg_session, clock, students=3)
    teacher_cancels(w, g, who="owner", cancellationKind="holiday")
    win = window(w, g, to="centre", expected="holiday")
    assert win["removed"] == [] and win["removed_total"] == 0 and (win["total"], win["students"]) == (150_000, 3) and win["holiday_text"] == "Ученикам: без перерасчёта. Преподавателю урок не оплачивается."
    w2, g2, _p, _m = world(pg_session, clock, students=2, recalc=False, salt="off")
    teacher_cancels(w2, g2, who="owner", cancellationKind="centre")
    off = window(w2, g2)
    assert off["removed"] == [] and off["recalc_off"] is True and off["holiday_text"] == "Ученикам: без перерасчёта. Преподавателю урок не оплачивается."
    export_answer("c1_window_nothing_to_remove", off)
    export_answer("c1_window_other_direction", win)


# ===================================================================================== С3: no debt - no confirmation, a debt - the list is confirmed
def test_c3_without_a_debt_the_change_needs_no_confirmation(pg_session, clock):
    """Hand: nobody was refunded: (50 000, 0, 50 000) -> (0, 0, 0) for the three; the request without ``confirmDebts`` passes as before; no line of the journal of money."""
    w, g, people, members = world(pg_session, clock, students=3)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    change(w, g)
    assert kind_in_db(w, g) == ("cancelled", "holiday") and accounts(w, members) == [(0, 0, 0)] * 3 and journal(w) == []


def test_c3_a_refund_handed_out_of_the_deduction_asks_for_the_debt_to_be_confirmed(pg_session, clock):
    """(а) Hand: Mon 23.11 «по вине центра» (advance 50 000 each of three); the centre refunds the first 50 000 (0, 0, 50 000).  The window: the block «выдано» - the first student, «возврат», 26.11, 50 000, debt 50 000,
    total 50 000.  The change without the list = 409 ``RECALC_DEBTS_REQUIRED`` with the same block; with another sum = 409 ``RECALC_DEBTS_CHANGED``; both write nothing; with the list as it is = 200, the account of the
    first (0, 50 000, 0), of the other two (0, 0, 0), ONE line of the journal of money with the students and the sums."""
    w, g, people, members = world(pg_session, clock, students=3)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    refund(w, members[0], 50_000)
    assert account(w, members[0]) == (0, 0, 50_000)
    win = window(w, g)
    block = win["issued"]
    assert block["title"] == TITLE and block["total"] == 50_000 and block["students"] == 1
    (line,) = block["lines"]
    assert (line["name"], line["kind"], line["kindText"], line["date"], line["amount"], line["debt"]) == ("Ученик1 Тест", "refund", "возврат", "2026-11-26", 50_000, 50_000)
    assert debts_of(block) == [{"membershipId": str(members[0].id), "debt": 50_000}] and win["removed_total"] == 150_000
    export_answer("c3_window_issued", win)
    req = change(w, g, expect=409).json()["detail"]
    assert req["code"] == "RECALC_DEBTS_REQUIRED" and req["issued"] == block and kind_in_db(w, g) == ("cancelled", "centre")
    export_answer("c3_409_required", req)
    wrong = change(w, g, confirm=[{"membershipId": str(members[0].id), "debt": 30_000}], expect=409).json()["detail"]
    assert wrong["code"] == "RECALC_DEBTS_CHANGED" and wrong["issued"] == block and kind_in_db(w, g) == ("cancelled", "centre") and journal(w) == []
    export_answer("c3_409_changed", wrong)
    change(w, g, confirm=debts_of(block))
    assert kind_in_db(w, g) == ("cancelled", "holiday") and accounts(w, members) == [(0, 50_000, 0), (0, 0, 0), (0, 0, 0)]
    (entry,) = journal(w)
    assert entry.details["total"] == 50_000 and entry.details["debts"] == debts_of(block) and entry.details["lessonDate"] == PAST_MON
    assert [(s["studentId"], s["kind"], s["amount"], s["debt"]) for s in entry.details["students"]] == [(str(people[0].id), "refund", 50_000, 50_000)]
    again = change(w, g, confirm=debts_of(block))          # a double press: the same final kind = 200 «ничего не изменилось», never a second line (Р2-8)
    assert again.json()["changed"] is False and len(journal(w)) == 1


def test_c3_a_part_of_the_deduction_refunded_is_a_debt_of_that_part(pg_session, clock):
    """(б) Hand: the first student is refunded 30 000 of his 50 000 (advance 20 000): taking the deduction away leaves him 30 000 in debt (not 50 000), the account (0, 30 000, 0)."""
    w, g, people, members = world(pg_session, clock, students=3)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    refund(w, members[0], 30_000)
    block = window(w, g)["issued"]
    assert block["total"] == 30_000 and [(l["amount"], l["debt"]) for l in block["lines"]] == [(30_000, 30_000)]
    change(w, g, confirm=debts_of(block))
    assert account(w, members[0]) == (0, 30_000, 0)


def test_c3_the_settings_journal_does_not_show_the_line_of_a_removed_deduction(pg_session, clock):
    """(Р2-5, 16) the line «перерасчёт снят с долгом» is in ``org_money_audit`` (the sheet of the family reads it) and NOT in the journal of the money settings."""
    w, g, people, members = world(pg_session, clock, students=2)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    refund(w, members[0], 50_000)
    change(w, g, confirm=debts_of(window(w, g)["issued"]))
    assert len(journal(w)) == 1
    items = client(w, "owner").get(f"{API}/org/settings/payments/history").json()["items"]
    assert LINES not in {i["action"] for i in items}


# ===================================================================================== С3: the return of a lesson
def restore(w, g, *, day, who="owner", dry=False, confirm=None, expect=200, reason="Урок был"):
    body = {"lessonDate": day, "lessonId": MON, "reason": reason, "expectedKind": "centre", "dryRun": dry, **({"confirmDebts": confirm} if confirm is not None else {})}
    r = client(w, who).post(f"{API}/org/groups/{g.id}/lessons/restore", json=body)
    assert r.status_code == expect, r.text
    return r.json()


def test_c3_the_return_of_a_future_lesson_names_the_debt_and_needs_it_confirmed(pg_session, clock):
    """(а) Hand: Mon 30.11 (future) cancelled «по вине центра» (50 000 each of three), the first student refunded 50 000.  «Вернуть урок»: the window carries the block «выдано» (50 000) and the three deductions; the
    return without the list = 409 ``RECALC_DEBTS_REQUIRED`` (the lesson stays cancelled); with the list = 200, the row is gone, the account of the first (0, 50 000, 0), ONE line of the journal «урок возвращён»."""
    w, g, people, members = world(pg_session, clock, students=3)
    cancel(w, g, MON, FUTURE_MON, kind="centre")
    refund(w, members[0], 50_000)
    win = restore(w, g, day=FUTURE_MON, dry=True)
    block = win["issued"]
    assert block["title"] == TITLE and block["total"] == 50_000 and sum(d["amount"] for d in win["deductions"]) == 150_000
    export_answer("restore_future_window_issued", win)
    refused = restore(w, g, day=FUTURE_MON, expect=409)["detail"]
    assert refused["code"] == "RECALC_DEBTS_REQUIRED" and refused["issued"] == block and kind_in_db(w, g, FUTURE_MON) == ("cancelled", "centre")
    stale = restore(w, g, day=FUTURE_MON, confirm=[{"membershipId": str(members[0].id), "debt": 10_000}], expect=409)["detail"]
    assert stale["code"] == "RECALC_DEBTS_CHANGED" and journal(w) == []
    restore(w, g, day=FUTURE_MON, confirm=debts_of(block))
    assert kind_in_db(w, g, FUTURE_MON) is None and account(w, members[0]) == (0, 50_000, 0)
    (entry,) = journal(w)
    assert entry.details["what"] == "урок 30.11, урок возвращён" and entry.details["total"] == 50_000


def test_c3_the_return_to_the_mark_of_a_past_lesson_names_the_debt_too(pg_session, clock):
    """(6) Hand: Mon 23.11 (past) «по вине центра», the first refunded 50 000: «Вернуть на отметку» asks the same confirmation; with it - ``returnedToReview``, the account of the first (0, 50 000, 0)."""
    w, g, people, members = world(pg_session, clock, students=3)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    refund(w, members[0], 50_000)
    win = restore(w, g, day=PAST_MON, dry=True)
    assert win["issued"]["total"] == 50_000 and win["returnedToReview"] is True
    export_answer("restore_past_window_issued", win)
    assert restore(w, g, day=PAST_MON, expect=409)["detail"]["code"] == "RECALC_DEBTS_REQUIRED"
    done = restore(w, g, day=PAST_MON, confirm=debts_of(win["issued"]))
    assert done["returnedToReview"] is True and account(w, members[0]) == (0, 50_000, 0)


def test_c3_a_return_without_a_handed_out_refund_needs_no_confirmation(pg_session, clock):
    w, g, people, members = world(pg_session, clock, students=3)
    cancel(w, g, MON, FUTURE_MON, kind="centre")
    win = restore(w, g, day=FUTURE_MON, dry=True)
    assert win.get("issued") is None
    restore(w, g, day=FUTURE_MON)
    assert accounts(w, members) == [(0, 0, 0)] * 3 and journal(w) == []


# ===================================================================================== С4 / Р2-2: the role without the right to the money
def test_c4_an_administrator_without_the_right_cannot_return_a_lesson_whose_deduction_was_handed_out(pg_session, clock):
    """Hand: Mon 30.11 «по вине центра», the first refunded 50 000.  An administrator WITHOUT the right of money: the return (window and write) = 409 ``RECALC_ISSUED_NEEDS_MONEY_RIGHT`` with the rule in words and no
    number, nothing is written; without a handed-out refund (the second lesson, Wed 02.12... here: after the owner gave the refund back) the return passes as before; the change of the kind is not open to him at all (403)."""
    w, g, people, members = world(pg_session, clock, students=3)
    cancel(w, g, MON, FUTURE_MON, kind="centre")
    refund(w, members[0], 50_000)
    for dry in (True, False):
        out = restore(w, g, day=FUTURE_MON, who="admin", dry=dry, expect=409)["detail"]
        assert out["code"] == "RECALC_ISSUED_NEEDS_MONEY_RIGHT" and out["message"] == "Вернуть этот урок может владелец или администратор с правом на деньги"
        assert "issued" not in out and not any(ch.isdigit() for ch in out["message"])
    export_answer("restore_refused_without_right", out)
    assert kind_in_db(w, g, FUTURE_MON) == ("cancelled", "centre") and journal(w) == []
    set_kind(w, g, "holiday", day=FUTURE_MON, expected="centre", reason="Это был праздник", who="admin", dry_run=True, expect=403)


def test_c4_an_administrator_without_the_right_returns_a_lesson_nobody_was_handed_money_for_as_before(pg_session, clock):
    w, g, people, members = world(pg_session, clock, students=3)
    cancel(w, g, MON, FUTURE_MON, kind="centre")
    out = restore(w, g, day=FUTURE_MON, who="admin")
    assert out["restored"] is True and out.get("issued") is None and out.get("deductions") is None and kind_in_db(w, g, FUTURE_MON) is None


# ===================================================================================== Р2-1: the race with a refund (two separate sessions, both orders)
def _change_in(session, w, g, confirm=None, dry=False):
    from src.auth.cancellation_kind import ChangeCancellationKind, change_cancellation_kind

    body = ChangeCancellationKind(lessonDate=PAST_MON, lessonId=MON, cancellationKind="holiday", reason="Это был праздник", expectedKind="centre", confirmDebts=confirm)
    return change_cancellation_kind(session, str(w.org.id), str(g.id), body, actor_id=str(w.owner.id), dry_run=dry)


def _refund_in(session, w, member, amount=50_000):
    from src.auth.payments_service import PaymentService

    return PaymentService(session).create_refund(str(w.org.id), member.id, str(w.owner.id), amount=amount, method="cash", reason="Вернули", note=None, actor_role="owner")


def test_r2_1_a_refund_saved_after_the_window_stops_the_change_with_the_new_list(pg_session, clock):
    """Order 1. Hand: the window (session A) says «долга нет» (nobody was refunded); the refund of 50 000 is SAVED by another session (B); the change (A) without the list: 409 ``RECALC_DEBTS_REQUIRED`` with the new
    block (50 000), the kind did not change.  (The old code wrote the change: the first student owed 50 000 in silence.)"""
    from sqlalchemy.orm import Session

    from src.auth.ops_rules import OpsError

    w, g, people, members = world(pg_session, clock, students=3)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    engine = pg_session.get_bind()
    with Session(bind=engine) as a, Session(bind=engine) as b:
        assert _change_in(a, w, g, dry=True)["issued"] is None
        _refund_in(b, w, members[0])
        with pytest.raises(OpsError) as caught:
            _change_in(a, w, g)
        detail = caught.value.detail
        assert caught.value.status_code == 409 and detail["code"] == "RECALC_DEBTS_REQUIRED" and detail["issued"]["total"] == 50_000
    assert kind_in_db(w, g) == ("cancelled", "centre") and account(w, members[0]) == (0, 0, 50_000)


def test_r2_1_a_refund_that_comes_while_the_change_holds_the_locks_waits_and_is_judged_by_the_new_account(pg_session, clock, monkeypatch):
    """Order 2. Hand: the change (session A, no debt at the moment it measures) holds the locks of the group, the row and the memberships; the refund of 50 000 (session B) WAITS for them; A commits (account (0, 0, 0));
    the refund is then judged by the NEW account: ``REFUND_EXCEEDS_ADVANCE`` (nothing to return any more) - no debt, no refund written.  Without the lock of the memberships the refund goes through at once and
    the family owes 50 000."""
    import threading

    from src.auth import recalc_issued as ri
    from src.auth.payments_service import PaymentError
    from tests.test_payment_carry_over_pg import run_in_thread, wait_until_blocked

    w, g, people, members = world(pg_session, clock, students=3)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    engine = pg_session.get_bind()
    locked, release = threading.Event(), threading.Event()
    real_worlds = ri.centre_worlds

    def paused(*args, **kwargs):
        if not locked.is_set():
            locked.set()
            assert release.wait(60)
        return real_worlds(*args, **kwargs)

    monkeypatch.setattr(ri, "centre_worlds", paused)
    ta, oa = run_in_thread(engine, lambda s: _change_in(s, w, g))
    assert locked.wait(60)
    tb, ob = run_in_thread(engine, lambda s: _refund_in(s, w, members[0]))
    wait_until_blocked(engine)
    assert tb.is_alive()
    release.set()
    for t in (ta, tb):
        t.join(timeout=60)
    assert "error" not in oa, oa.get("error")
    assert isinstance(ob.get("error"), PaymentError) and ob["error"].code == "REFUND_EXCEEDS_ADVANCE", ob
    assert kind_in_db(w, g) == ("cancelled", "holiday") and accounts(w, members) == [(0, 0, 0)] * 3


# ===================================================================================== С7: the label «выходной» only under a LIVE day off
def _journal_of(w, g, month="2026-11"):
    return client(w, "owner").get(f"{API}/org/groups/{g.id}/attendance", params={"month": month}).json()


def test_c7_the_label_day_off_is_only_for_a_row_under_a_live_day_off_and_the_row_carries_its_name(pg_session, clock):
    """Hand: the day off «Хайит» on Mon 30.11 cancels the lesson itself: the journal says ``day_off`` for it and ``cancellationDayOffs`` carries «Хайит» (for the owner AND for a teacher: it is not money).  The day off
    is voided (the lesson comes back); then the OLD state is set by hand (a row of a day off that is gone, as the old code left it: the marker stays, the kind is a holiday - the one write in the database,
    this state cannot be made by the road any more): the journal shows an ordinary ``holiday`` and no name."""
    from tests.test_dayoff1_pg import day_off, void

    w, g, people, members = world(pg_session, clock, students=3)
    made = day_off(w, FUTURE_MON, reason="Хайит")
    key = f"{FUTURE_MON}_{MON}"
    for who in ("owner", "A"):
        j = client(w, who).get(f"{API}/org/groups/{g.id}/attendance", params={"month": "2026-11"}).json()
        assert j["cancellationKinds"][key] == "day_off" and j["cancellationDayOffs"][key] == "Хайит"
        export_answer(f"c7_journal_live_day_off_{who}", {"cancellationKinds": j["cancellationKinds"], "cancellationDayOffs": j["cancellationDayOffs"]})
    void(w, made)
    w.db.add(GroupAttendance(org_id=w.org.id, group_id=g.id, lesson_date=FUTURE_MON, lesson_id=MON, status="cancelled", records={}, roster_snapshot=[], marked_by=w.owner.id, cancellation_reason="Выходной (Хайит)",
                             cancellation_kind="holiday", day_off_id=made["dayOff"]["id"], version=1))          # the OLD state: a cancelled lesson of a voided day off
    w.db.commit()
    j = _journal_of(w, g)
    assert j["cancellationKinds"][key] == "holiday" and key not in j["cancellationDayOffs"]
    export_answer("c7_journal_old_row_ordinary", {"cancellationKinds": j["cancellationKinds"], "cancellationDayOffs": j["cancellationDayOffs"]})


# ===================================================================================== С6: the words of the money only for the role with the right
def test_c6_the_warning_of_a_cancellation_on_a_day_off_date_has_no_money_words_for_a_role_without_the_right(pg_session, clock):
    """Hand: today 26.11, two extra lessons of «Г» (10:00-10:40, 10:45-11:30) began; the day off «Хайит» holds 26.11.  The owner cancels the first by hand («Урока не было»), the teacher «A» the second: the
    owner reads «…урок отменён как «выходной», ученикам перерасчёта не будет», the teacher «26.11 — выходной день центра (Хайит). Урок отменён.» (no word of the money of the students)."""
    from tests.test_dayoff1_pg import day_off

    w, g, people, members = world(pg_session, clock, students=3)
    clock.set("2026-11-26 09:00")
    extras = []
    for start, end in (("10:00", "10:40"), ("10:45", "11:30")):
        r = client(w, "admin").post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": "2026-11-26", "startTime": start, "endTime": end, "purpose": "extra", "money": "none"})
        assert r.status_code == 201, r.text
        extras.append(r.json()["id"])
    clock.set("2026-11-26 12:00")
    day_off(w, "2026-11-26", reason="Хайит")
    texts = {}
    for who, extra in (("owner", extras[0]), ("A", extras[1])):
        r = teacher_cancels(w, g, day="2026-11-26", lesson=extra, who=who)
        texts[who] = [x["message"] for x in r.json().get("warnings", []) if x["code"] == "CANCELLED_AS_HOLIDAY"]
    assert texts["owner"] == ["26.11 — выходной день центра (Хайит): урок отменён как «выходной», ученикам перерасчёта не будет"]
    assert texts["A"] == ["26.11 — выходной день центра (Хайит). Урок отменён."]
    export_answer("c6_warning_teacher", texts["A"])


# ===================================================================================== Р2-5: the family sees where the debt came from
def test_r2_5_the_statement_after_the_removal_carries_the_reference_line_in_no_total(pg_session, clock):
    """Hand: the first of three was refunded 50 000, the owner changed the kind and confirmed the debt: the statement of the first has ONE reference line «Перерасчёт снят 26.11: урок 23.11, причина отмены
    изменена — 50 000 сум» (the Excel too), the summary and the rows are what the ledger says ((0, 50 000, 0): no row of the recalculation); the statement of the second has none; after a RETURN of the lesson the
    line says «урок возвращён»."""
    import io

    from openpyxl import load_workbook

    from src.auth import payments_texts as tx

    w, g, people, members = world(pg_session, clock, students=3)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    refund(w, members[0], 50_000)
    change(w, g, confirm=debts_of(window(w, g)["issued"]))
    st = client(w, "owner").get(f"{API}/org/memberships/{members[0].id}/statement").json()
    assert [(r["date"], r["amount"], r["text"]) for r in st["references"]] == [("2026-11-26", 50_000, f"Перерасчёт снят 26.11: урок 23.11, причина отмены изменена — {tx.money(50_000)}")]
    assert st["summary"]["unpaid"] == 50_000 and st["summary"]["recalculated"] == 0 and all(r["type"] != "recalc" for r in st["rows"])
    assert client(w, "owner").get(f"{API}/org/memberships/{members[1].id}/statement").json().get("references", []) == []          # an empty list is not in the answer (the frozen statements stay as they are)
    export_answer("r2_5_statement_references", st["references"])
    x = client(w, "owner").get(f"{API}/org/memberships/{members[0].id}/statement/export", params={"format": "xlsx"})
    assert x.status_code == 200, x.text[:200]
    cells = [c.value for row in load_workbook(io.BytesIO(x.content)).active.iter_rows() for c in row if isinstance(c.value, str)]
    assert any("Перерасчёт снят 26.11: урок 23.11" in c for c in cells)


# ===================================================================================== С8: the words of the window of a day off
def test_c8_a_head_with_only_waiting_cancellations_says_how_many_become_a_holiday(pg_session, clock):
    """Hand: Mon 23.11 (past): the teacher «A» cancelled the lessons of «Г» and «Г2» («Урока не было» without the right to confirm: they WAIT).  The day off on 23.11: nothing to cancel, the waiting ones become a holiday -
    «Новых отмен не будет: 2 ждущие отмены станут праздником»; with one waiting - «1 ждущая отмена станет праздником»."""
    from tests.test_dayoff1_pg import day_off, second_group

    w, g, people, members = world(pg_session, clock, students=3)
    g2 = second_group(pg_session, w)
    teacher_cancels(w, g, who="A")
    assert day_off(w, PAST_MON, dry=True)["title"] == "Новых отмен не будет: 1 ждущая отмена станет праздником"
    teacher_cancels(w, g2, lesson="lesson-mon2", who="A")
    plan = day_off(w, PAST_MON, dry=True)
    assert plan["title"] == "Новых отмен не будет: 2 ждущие отмены станут праздником" and plan["cancellable"] == []
    export_answer("c8_plan_head_waiting", plan)


def test_c8_a_past_date_does_not_list_the_past_lessons_among_those_not_cancelled(pg_session, clock):
    """Hand: Wed 25.11 (past, the lesson of «Г» was never marked): the old plan listed «Урок уже прошёл или идёт» under «не будут отменены» (27 lines on stage); now the plan and the result of the day off list nothing:
    blocked is empty, the head is «Уроков для отмены нет»."""
    from tests.test_dayoff1_pg import day_off

    w, g, people, members = world(pg_session, clock, students=3)
    plan = day_off(w, "2026-11-25", dry=True)
    assert plan["blocked"] == [] and plan["title"] == "Уроков для отмены нет"
    made = day_off(w, "2026-11-25")
    assert made["blocked"] == [] and made["cancelled"] == []


def test_c8_a_lesson_cancelled_by_hand_on_the_date_and_left_after_the_day_off_is_voided_says_so(pg_session, clock):
    """Hand: today 26.11, an extra lesson 10:00-10:40 (it began).  The day off 26.11 is live; the owner cancels the extra by hand (a holiday under the day off); the day off is voided: the lesson stays cancelled and the
    reason is «Отменён вручную в день выходного» (code ``hand_cancelled``), not «Урок сегодня уже начался»."""
    from tests.test_dayoff1_pg import day_off

    w, g, people, members = world(pg_session, clock, students=3)
    clock.set("2026-11-26 09:00")
    r = client(w, "admin").post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": "2026-11-26", "startTime": "10:00", "endTime": "10:40", "purpose": "extra", "money": "none"})
    assert r.status_code == 201, r.text
    extra = r.json()["id"]
    clock.set("2026-11-26 12:00")
    made = day_off(w, "2026-11-26")
    teacher_cancels(w, g, day="2026-11-26", lesson=extra, who="owner")
    voided = client(w, "owner").post(f"{API}/org/days-off/{made['dayOff']['id']}/void", params={"dry_run": "true"}).json()
    item = next(k for k in voided["kept"] if k["lessonId"] == extra)
    assert (item["reason"], item["code"]) == ("Отменён вручную в день выходного", "hand_cancelled")
    export_answer("c8_void_hand_cancelled", voided)


# ===================================================================================== С10 / Р2-7: one sentence for the credit, none of the sums for a role without the right
def test_c10_the_sentence_of_the_credit_is_one_for_the_window_and_the_dialog_and_has_no_sum_without_the_right(pg_session, clock):
    """Hand (three students, 50 000 each): the owner reads «Ученикам зачтётся по 50 000 сум» in the sentence under the lesson AND in the text of the dialog of «Урока не было» (not «неоплаченная сумма
    уменьшится сразу на …», which is false for those who paid); an administrator WITHOUT the right reads «Ученикам будет перерасчёт за этот урок» (no sum), the owner of the same lesson with the right of the money
    keeps the sum."""
    from src.auth import payments_texts as tx

    w, g, people, members = world(pg_session, clock, students=3)
    url = f"{API}/org/groups/{g.id}/lessons/cancel-consequence"
    q = {"lessonDate": FUTURE_MON, "lessonId": MON}
    sentence = f"Ученикам зачтётся по {tx.money(50_000)}"
    assert client(w, "owner").get(url, params=q).json()["consequence"] == sentence
    assert client(w, "admin").get(url, params=q).json()["consequence"] == "Ученикам будет перерасчёт за этот урок"
    dialog = client(w, "owner").post(f"{API}/org/groups/{g.id}/attendance/reconcile/cancel", params={"dry_run": "true"}, json={"lessonDate": PAST_MON, "lessonId": MON, "cancellationReason": "Урока не было", "cancellationKind": "centre"}).json()
    assert dialog["moneyEffects"]["text"].startswith(sentence) and "неоплаченная" not in dialog["moneyEffects"]["text"] and dialog["consequence"] == sentence
    export_answer("c10_cancel_dry_owner", dialog)


# ===================================================================================== С2 / Р2-9: a transfer to another group
def test_r2_9_money_carried_to_another_group_is_a_debt_on_the_account_it_went_to(pg_session, clock):
    """(г) Hand: Mon 23.11 «по вине центра» (50 000 each of three); the first student is TRANSFERRED to «Г2»: the 50 000 of his advance goes with him (the transfer carries what could leave the old account that
    day: 100 000 = his 50 000 advance + the 50 000 deduction) and covers the 90 000 charge of «Г2» (advance 10 000).  The window of the change to «праздник» names him: «перевод в «Г2»», 26.11, 100 000 carried, debt 40 000
    (the least of: 50 000 of the carried money that was the deduction, 50 000 of the deduction, 40 000 the debt of the account grows) - and the debt is on his account in «Г2» (the transfer is derived: without the deduction it carries nothing), the old closed membership has none.  After the confirmed change the debt is in the list of the unpaid of «Г2» and can be paid."""
    from tests.test_dayoff1_pg import second_group

    w, g, people, members = world(pg_session, clock, students=3)
    g2 = second_group(pg_session, w)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    r = client(w, "owner").post(f"{API}/org/groups/{g2.id}/students/bulk", params={"mode": "transfer"}, json={"student_ids": [str(people[0].id)], "from_group_id": str(g.id)})
    assert r.status_code in (200, 201), r.text
    from src.models.auth import StudentGroup

    w.db.expire_all()
    new = w.db.query(StudentGroup).filter_by(group_id=g2.id, student_id=people[0].id).one()
    before_new = account(w, new)
    win = window(w, g)
    block = win["issued"]
    assert before_new == (10_000, 0, 0) and block is not None and block["total"] == 40_000          # hand: 100 000 went with him (his 50 000 advance + the 50 000 deduction), «Г2» charged 90 000 -> advance 10 000; without the deduction 50 000 goes: unpaid 40 000
    (line,) = block["lines"]
    assert (line["kind"], line["kindText"], line["amount"], line["debt"], line["groupName"], line["debtGroupName"]) == ("transfer", "перевод в «Г2»", 100_000, 40_000, "Г", "Г2")
    assert debts_of(block) == [{"membershipId": str(new.id), "debt": 40_000}]
    export_answer("r2_9_window_transfer", win)
    change(w, g, confirm=debts_of(block))
    after_new = account(w, new)
    assert after_new == (0, 40_000, 0)          # the 50 000 did not come: the whole charge of «Г2» is unpaid (the 10 000 of the advance that would have been left are gone, no debt for them)
    listed = client(w, "owner").get(f"{API}/org/payments/status", params={"bucket": "all", "limit": 100}).json()["items"]
    mine = [i for i in listed if i["membership_id"] == str(new.id)]
    assert [(i["unpaid"], i["group_name"], i["state"]) for i in mine] == [(40_000, "Г2", "to_pay")], mine          # (15) the debt is in the list of the NEW group, named «к оплате» (the term has not passed)
    r = client(w, "owner").post(f"{API}/org/memberships/{new.id}/payments", json={"amount": 40_000, "paid_on": "2026-11-26", "method": "cash"})
    assert r.status_code in (200, 201), r.text
    assert account(w, new) == (0, 0, 0)          # and it can be paid



# ===================================================================================== С5 / Р2-6: the nightly check - a reference (INFO), not a finding
def test_c5_a_debt_left_by_a_road_without_a_window_is_told_and_a_confirmed_one_is_not(pg_session, clock):
    """(10) Hand: the first of three was refunded 50 000 of his deduction; the owner then TURNS THE SETTING OFF (a road without a window: the deductions of the centre go, the student owes 50 000): the nightly
    check gives ONE reference ``issued_over_limit`` for him (actual 50 000, confirmed 0) and NO finding (no I-1..I-6 for it, the letter does not move).  The second world: the same debt left through the WINDOW with the
    confirmation: no reference (the confirmed 50 000 are taken off).  A world with a refund that fitted: none."""
    from src.auth import money_reconcile as mr

    w, g, people, members = world(pg_session, clock, students=3)
    cancel(w, g, MON, FUTURE_MON, kind="centre")          # a lesson that is still to come: the setting turned off TODAY takes its deduction away (a lesson of the past keeps it: the setting acts from the day it is changed)
    refund(w, members[0], 50_000)
    told: list = []
    found = mr.reconcile_org(w.db, w.org.id, info=told)
    assert [x for x in told if x.invariant == mr.INFO and x.details["what"] == mr.INFO_ISSUED] == [] and found == []          # control: with the deduction in place nothing stands above
    r = client(w, "owner").put(f"{API}/org/settings/payments", json={"centre_cancel_recalc": False})
    assert r.status_code == 200, r.text
    assert account(w, members[0]) == (0, 50_000, 0)
    w.db.expire_all()
    told = []
    found = mr.reconcile_org(w.db, w.org.id, info=told)
    mine = [x for x in told if x.details["what"] == mr.INFO_ISSUED]
    assert [(x.subject_id, x.expected, x.actual) for x in mine] == [(str(members[0].id), 0, 50_000)] and [x for x in found if x.subject_id == str(members[0].id)] == []
    w2, g2, _p, ms2 = world(pg_session, clock, students=3, salt="c5b")
    teacher_cancels(w2, g2, who="owner", cancellationKind="centre")
    refund(w2, ms2[0], 50_000)
    change(w2, g2, confirm=debts_of(window(w2, g2)["issued"]))
    told2: list = []
    mr.reconcile_org(w2.db, w2.org.id, info=told2)
    assert [x for x in told2 if x.details["what"] == mr.INFO_ISSUED and x.subject_id == str(ms2[0].id)] == []
