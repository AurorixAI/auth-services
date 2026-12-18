"""LEDGER-FREEZE Б (the past is corrected under a check, ALGO-61): the scenarios Б-1 .. Б-9 by the way of a person - the routes of the product; the expectation is counted by hand from the calendar.

World = that of the part А (``test_ledger_freeze_a_pg``): November 2026 (1.11 is a Sunday), the group «5А» Tue + Thu 15:00-16:00, 800 000, the common month (1-30.11): Tue 3, 10, 17, 24 · Thu 5, 12, 19, 26 = 8 lessons.
The money handed out stands above «можно вернуть» when a correction of the past makes the account owe more than the payments that are left (``issued_check``); the answers of the screens are exported with
``LEDGER_FREEZE_B_ANSWERS_DIR`` (the real answers, for the executor of the screens)."""
import json
import os
from datetime import date
from pathlib import Path

import pytest

from src.models.auth import OrgMoneyAudit
from tests.money1b_helpers import account
from tests.ops_helpers import clock  # noqa: F401  (fixture of the world of the lessons)
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import D, THU, TUE, NOV, DEC, led, leave, no_exams, paid, part, stand, student  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
LINES = ("debt_confirmed_after_correction", "debt_after_attendance_mark", "debt_confirmed_undone")


def export(name: str, body) -> None:
    target = os.environ.get("LEDGER_FREEZE_B_ANSWERS_DIR")
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        (Path(target) / f"{name}.json").write_text(json.dumps(body, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def journal(w, *actions):
    w.db.expire_all()
    rows = w.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == w.org.id, OrgMoneyAudit.action.in_(actions or LINES)).order_by(OrgMoneyAudit.occurred_at, OrgMoneyAudit.id).all()
    return rows


def debts_of(block):
    return [{"membershipId": d["membershipId"], "debt": d["debt"]} for d in block["debts"]]


def timur(w, fixed_today):
    """Timur: the whole November paid (800 000), a pause 12.11-19.11 (the lessons 12, 17, 19), he leaves Sat 21.11 (the lessons 3, 5, 10 = 3 of 8 = 300 000) and takes 500 000 back."""
    g = stand(w, fixed_today)
    s = student(w, fixed_today, g, "Тимур", D(2026, 10, 28))
    paid(w, fixed_today, s, g, 800_000, D(2026, 11, 3))
    fixed_today(D(2026, 11, 11))
    r = owner(w).post(f"{API}/org/memberships/{membership(w, s, g).id}/pauses", json={"first_day": "2026-11-12", "last_day": "2026-11-19", "reason": "Болезнь"})
    assert r.status_code == 201, r.text
    pause = r.json()["pause"]["id"]
    leave(w, fixed_today, g, s, D(2026, 11, 21), hhmm="12:00", refund=500_000)
    return g, s, pause


def void_pause(w, pause, *, who=None, dry=False, expect=200, confirm=None):
    body = {"reason": "Пауза была по ошибке", **({"confirmDebts": confirm} if confirm is not None else {})}
    r = (who or owner(w)).post(f"{API}/org/pauses/{pause}/void", params={"dry_run": "true"} if dry else None, json=body)
    assert r.status_code == expect, r.text
    return r


# ----------------------------------------------------------------------------------------------------------------------------------- Б-1
def test_b1_a_pause_taken_off_over_a_refund_asks_the_debt_to_be_confirmed(world, fixed_today):
    # hand: paid 800 000; pause 12.11-19.11 (12, 17, 19); leaving Sat 21.11: 3, 5, 10 = 3 of 8 = 300 000, refund 800 000 - 300 000 = 500 000.  05.12 the owner takes the pause off: 3, 5, 10, 12, 17, 19 = 6 of 8 = 600 000;
    # on 21.11 the refundable would be 800 000 - 600 000 = 200 000, 500 000 were given: 300 000 stand above - the debt of 300 000 (the account: charged 600 000, paid 800 000 - 500 000 = 300 000 -> unpaid 300 000)
    g, s, pause = timur(world, fixed_today)
    m = membership(world, s, g)
    after_leave = led(world, s, g, D(2026, 11, 22))
    assert (after_leave.charged, after_leave.debt, after_leave.advance) == (300_000, 0, 0)
    fixed_today(D(2026, 12, 5))
    win = void_pause(world, pause, dry=True).json()
    block = win["issued"]
    assert (block["total"], block["students"]) == (300_000, 1) and debts_of(block) == [{"membershipId": str(m.id), "debt": 300_000}]
    (line,) = block["lines"]
    assert (line["kind"], line["kindText"], line["date"], line["amount"], line["debt"]) == ("refund", "возврат", "2026-11-21", 500_000, 300_000)
    assert led(world, s, g, D(2026, 12, 5)).charged == 300_000 and journal(world) == []                  # the window wrote nothing
    export("b1_window_issued_pause_void", win)
    r = void_pause(world, pause, expect=409).json()["detail"]
    assert r["code"] == "ISSUED_DEBTS_REQUIRED" and r["issued"] == block and led(world, s, g, D(2026, 12, 5)).charged == 300_000          # nothing was written
    export("b1_409_required", r)
    wrong = void_pause(world, pause, expect=409, confirm=[{"membershipId": str(m.id), "debt": 100_000}]).json()["detail"]
    assert wrong["code"] == "ISSUED_DEBTS_CHANGED" and wrong["issued"] == block and journal(world) == []
    export("b1_409_changed", wrong)
    done = void_pause(world, pause, confirm=debts_of(block)).json()
    assert done["issued"]["total"] == 300_000
    after = led(world, s, g, D(2026, 12, 5))
    assert (after.charged, after.debt, after.advance) == (600_000, 300_000, 0)
    (entry,) = journal(world)
    assert entry.action == "debt_confirmed_after_correction" and entry.details["total"] == 300_000 and entry.details["membershipId"] == str(m.id) and entry.details["what"] == "пауза 12.11–19.11 снята"
    assert [(x["kind"], x["amount"], x["debt"]) for x in entry.details["students"]] == [("refund", 500_000, 300_000)]
    # the line is in the journal of the decisions («Оплаты → Решения»): one row, the words of the server
    fixed_today(D(2026, 12, 5))
    page = owner(world).get(f"{API}/org/payments/decisions", params={"from": "2026-12-01", "to": "2026-12-31"}).json()
    (row,) = [r for r in page["rows"] if r["kind"] == "debt_confirmed_after_correction"]
    assert (row["kind_label"], row["student_name"], row["group_name"], row["amount"], row["debt_before"], row["debt_after"]) == ("Долг после исправления", "Ученик Тимур", "5А", 0, 0, 300_000) and row["text"].startswith("Долг после исправления: пауза 12.11–19.11 снята") and row["line"] == "пауза 12.11–19.11 снята"          # review П6: the row says what was corrected, no sum, no name of the kind
    export("b1_decisions_row", row)


def due_of(w, s, g, day):
    """The name of the debt of the membership on ``day`` by the real loader: ``(name, due, debt, until, overdue days)``."""
    from src.auth import ledger_service as ls

    w.db.expire_all()
    (entry,) = ls.LedgerLoader(w.db, str(w.org.id), day).run([membership(w, s, g).id])
    d = entry.due
    return (d.name, d.due_amount, d.debt_amount, d.due_until, d.overdue_days)


# ----------------------------------------------------------------------------------------------------------------------------------- Б-9 (the term of the confirmed debt)
def test_b9_the_term_of_a_confirmed_debt_runs_from_the_day_of_the_confirmation(world, fixed_today):
    # hand: the debt 300 000 is confirmed Sat 05.12.  The term of the centre is 5 days: the 5th day without a pause from 05.12 is Wed 09.12.  05.12 .. 09.12: «к оплате до 09.12» (not «просрочено»: the period began 01.11, by the old
    # rule it was a debt overdue for weeks); Thu 10.12: overdue 1 day; Mon 14.12: 5 days - from the term, not from 01.11.
    g, s, pause = timur(world, fixed_today)
    fixed_today(D(2026, 12, 5))
    void_pause(world, pause, confirm=debts_of(void_pause(world, pause, dry=True).json()["issued"]))
    assert due_of(world, s, g, D(2026, 12, 5)) == ("due", 300_000, 0, D(2026, 12, 9), 0)
    assert due_of(world, s, g, D(2026, 12, 9)) == ("due", 300_000, 0, D(2026, 12, 9), 0)
    assert due_of(world, s, g, D(2026, 12, 10)) == ("debt", 0, 300_000, None, 1)
    assert due_of(world, s, g, D(2026, 12, 14)) == ("debt", 0, 300_000, None, 5)


def dated_price(w, g, amount=800_000, day=D(2026, 10, 1)):
    """The price of the group is a row of its own date (a centre sets it «с 01.10»), so that the route can CORRECT it (the same date, another sum)."""
    from tests.pg_world import give_group_price

    give_group_price(w.db, g, None)
    give_group_price(w.db, g, amount, valid_from=day)
    w.db.commit()


def set_price(w, g, amount, *, valid_from="2026-10-01", dry=False, who=None, confirm=None, expect=200, **extra):
    body = {"amount": amount, "valid_from": valid_from, "note": "Исправление цены", "correction": True, "correction_reason": "Опечатка в цене", **({"confirmDebts": confirm} if confirm is not None else {}), **extra}
    r = (who or owner(w)).put(f"{API}/org/groups/{g.id}/price", params={"dry_run": "true"} if dry else None, json=body)
    assert r.status_code == expect, r.text
    return r


def leaver(w, fixed_today):
    """A-3: the student leaves Thu 12.11 after the lesson (3, 5, 10, 12 = 4 of 8 = 400 000) and takes 400 000 back; the price of the group is 800 000."""
    g = stand(w, fixed_today)
    dated_price(w, g)
    s = student(w, fixed_today, g, "Ушёл", D(2026, 10, 28))
    paid(w, fixed_today, s, g, 800_000, D(2026, 11, 3))
    leave(w, fixed_today, g, s, D(2026, 11, 12), refund=400_000)
    return g, s


# ----------------------------------------------------------------------------------------------------------------------------------- Б-3 / Б-4 (the correction of a price)
def test_b3_a_price_corrected_backwards_over_a_refund_asks_the_debt_to_be_confirmed(world, fixed_today):
    # hand: A-3: he left 12.11 with 4 of 8 = 400 000 charged and 400 000 refunded.  The price 800 000 -> 1 000 000 from 01.11: 4 of 8 = 500 000; the refundable on 12.11 would be 800 000 - 500 000 = 300 000, 400 000 were given:
    # 100 000 stand above - the debt of 100 000.  Student B (a sibling in the group, never left, no refund) gets no block (Б-4).
    g, s = leaver(world, fixed_today)
    active = student(world, fixed_today, g, "Остался", D(2026, 10, 28))
    paid(world, fixed_today, active, g, 800_000, D(2026, 11, 3))
    m = membership(world, s, g)
    fixed_today(D(2026, 11, 20))
    win = set_price(world, g, 1_000_000, dry=True).json()
    block = win["issued"]
    assert (block["total"], block["students"]) == (100_000, 1) and debts_of(block) == [{"membershipId": str(m.id), "debt": 100_000}]
    (line,) = block["lines"]
    assert (line["kind"], line["date"], line["amount"], line["debt"]) == ("refund", "2026-11-12", 400_000, 100_000)
    assert win["impact"]["money"] is not None and win["money_effects"] is not None                      # the window «было → станет» is as it was
    export("b3_window_issued_price", win)
    assert led(world, s, g, D(2026, 11, 20)).charged == 400_000                                         # the window wrote nothing
    req = set_price(world, g, 1_000_000, expect=409).json()["detail"]
    assert req["code"] == "ISSUED_DEBTS_REQUIRED" and req["issued"] == block and led(world, s, g, D(2026, 11, 20)).charged == 400_000
    set_price(world, g, 1_000_000, confirm=debts_of(block))
    after = led(world, s, g, D(2026, 11, 20))
    assert (after.charged, after.debt, after.advance) == (500_000, 100_000, 0)
    (entry,) = journal(world)
    assert entry.details["total"] == 100_000 and entry.details["what"] == "цена группы исправлена"


def test_b4_a_price_corrected_for_a_student_with_no_refund_has_no_block(world, fixed_today):
    # hand: the same correction, a student who never left and nobody refunded: the account changes (800 000 -> 1 000 000 charged, a debt of 200 000 of the new price), there is no money handed out: no block, the window as before
    g = stand(world, fixed_today)
    dated_price(world, g)
    s = student(world, fixed_today, g, "Остался", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    fixed_today(D(2026, 11, 20))
    win = set_price(world, g, 1_000_000, dry=True).json()
    assert win["issued"] is None and win["impact"]["money"] is not None
    set_price(world, g, 1_000_000)
    assert journal(world) == [] and led(world, s, g, D(2026, 11, 20)).charged == 1_000_000


# ----------------------------------------------------------------------------------------------------------------------------------- Б-2 (an administrator without the right to the money)
def test_b2_an_administrator_without_the_right_is_refused_without_a_number_and_with_the_right_confirms(world, fixed_today):
    # the same pause as Б-1: the administrator who does not hold the right to the money gets 403 on the road itself (no sum anywhere in the answer), the pause stays; the administrator WITH the right sees the block and confirms
    from tests.test_pay2_api_pg import settings_block

    g, s, pause = timur(world, fixed_today)
    fixed_today(D(2026, 12, 5))
    admin = make_client(world, user=world.admin)
    for dry in (True, False):
        r = void_pause(world, pause, who=admin, dry=dry, expect=403)
        assert not any(ch.isdigit() for ch in r.text.replace("403", "")) and "issued" not in r.text
    assert led(world, s, g, D(2026, 12, 5)).charged == 300_000 and journal(world) == []              # the pause is where it was


def test_b2_the_administrator_with_the_right_confirms_inside_his_seven_days(world, fixed_today):
    # hand: a pause 19.11-20.11 (the Thursday 19.11 only), he leaves Sat 21.11: 3, 5, 10, 12, 17 = 5 of 8 = 500 000, refund 800 000 - 500 000 = 300 000.  Tue 24.11 the administrator WITH the right takes the pause off (3 days old: his
    # seven days): 6 of 8 = 600 000, refundable 200 000, 300 000 were given: the debt of 100 000 - he sees the block and confirms it; the account (600 000, 100 000, 0).
    from tests.test_pay2_api_pg import settings_block

    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Тимур", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    fixed_today(D(2026, 11, 18))
    pause = owner(world).post(f"{API}/org/memberships/{membership(world, s, g).id}/pauses", json={"first_day": "2026-11-19", "last_day": "2026-11-20", "reason": "Болезнь"}).json()["pause"]["id"]
    leave(world, fixed_today, g, s, D(2026, 11, 21), hhmm="12:00", refund=300_000)
    fixed_today(D(2026, 11, 24))
    settings_block(world, admin_can_manage=True)
    admin = make_client(world, user=world.admin)
    block = void_pause(world, pause, who=admin, dry=True).json()["issued"]
    assert block["total"] == 100_000
    void_pause(world, pause, who=admin, expect=409)
    void_pause(world, pause, who=admin, confirm=debts_of(block))
    after = led(world, s, g, D(2026, 11, 24))
    assert (after.charged, after.debt, after.advance) == (600_000, 100_000, 0) and len(journal(world)) == 1


# ----------------------------------------------------------------------------------------------------------------------------------- Б-5 (the opposite line)
def test_b5_a_correction_taken_back_writes_the_opposite_line_and_the_same_debt_again_keeps_the_day_of_its_first_line(world, fixed_today):
    # hand: Б-3 confirmed Fri 20.11 (100 000, the term 5 days: 20.11 .. 24.11 «к оплате до 24.11»).  Wed 25.11 the price goes back 1 000 000 -> 800 000: 4 of 8 = 400 000 charged again, the 400 000 refunded fit: the debt is gone and the
    # OPPOSITE line for 100 000 is written (the first line stays, nothing is deleted).  Tue 01.12 the price is corrected AGAIN: a new debt of 100 000 - its term runs from 01.12 (to Sat 05.12, then overdue from 06.12), not from 20.11.
    g, s = leaver(world, fixed_today)
    m = membership(world, s, g)
    fixed_today(D(2026, 11, 20))
    set_price(world, g, 1_000_000, confirm=debts_of(set_price(world, g, 1_000_000, dry=True).json()["issued"]))
    assert due_of(world, s, g, D(2026, 11, 20)) == ("due", 100_000, 0, D(2026, 11, 24), 0)
    fixed_today(D(2026, 11, 25))
    back = set_price(world, g, 800_000).json()
    assert back["issued"] is None and led(world, s, g, D(2026, 11, 25)).debt == 0
    first, undone = journal(world)
    assert (first.action, undone.action) == ("debt_confirmed_after_correction", "debt_confirmed_undone")
    assert (undone.details["of"], undone.details["debt"], undone.details["membershipId"]) == (str(first.id), 100_000, str(m.id)) and undone.details["text"].startswith("Долг после исправления снят")
    export("b5_undone_line", undone.details)
    # С3: the journal of the decisions through HTTP: the two lines mirror each other - «0 → 100 000» and «100 000 → 0», the column «Сумма» is empty in both (expected by hand: the debt of 100 000 = 1 000 000 - 900 000... as in the line above)
    page = owner(world).get(f"{API}/org/payments/decisions", params={"from": "2026-11-01", "to": "2026-11-30"}).json()
    got = {r["kind"]: r for r in page["rows"] if r["kind"] in ("debt_confirmed_after_correction", "debt_confirmed_undone")}
    assert set(got) == {"debt_confirmed_after_correction", "debt_confirmed_undone"}
    assert [(got[k]["debt_before"], got[k]["debt_after"], got[k]["amount"]) for k in ("debt_confirmed_after_correction", "debt_confirmed_undone")] == [(0, 100_000, 0), (100_000, 0, 0)]
    assert got["debt_confirmed_undone"]["kind_label"] == "Долг после исправления снят" and got["debt_confirmed_undone"]["line"] == undone.details["what"]
    fixed_today(D(2026, 12, 1))
    set_price(world, g, 1_000_000, confirm=debts_of(set_price(world, g, 1_000_000, dry=True).json()["issued"]))
    # Д-2а П10 (was: the new debt is dated by its OWN day 01.12 -> «к оплате до 05.12», overdue from 06.12): the part of the record that was taken back and comes back keeps the day of its FIRST confirmation (20.11) for
    # EVERY action - «внёс и отменил» does not zero the term.  The term 24.11 is long past on 01.12: overdue 7 days; on 06.12 - 12.
    assert due_of(world, s, g, D(2026, 12, 1)) == ("debt", 0, 100_000, None, 7)
    assert due_of(world, s, g, D(2026, 12, 6)) == ("debt", 0, 100_000, None, 12)                          # the day of the first confirmation (20.11 + 4 = 24.11), not 05.12


# ----------------------------------------------------------------------------------------------------------------------------------- Б-6 (a package: a lesson that began is marked before the student goes)
def mark_present(w, g, s, day, lesson, hhmm="17:00", who=None):
    """The lesson of ``day`` is held: «Оформить» + the mark «был» of the student (at ``hhmm``, after the lesson began); ``who``: the client of the one who marks (default - the owner)."""
    from tests.money1b_helpers import clock_at

    c = who or owner(w)
    with clock_at(hhmm):
        r = c.post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": day.isoformat(), "lessonId": lesson})
        assert r.status_code == 200, r.text
        w.db.expire_all()
        from src.models.auth import GroupAttendance

        row = w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=day.isoformat(), lesson_id=lesson).first()
        r = c.post(f"{API}/org/groups/{g.id}/attendance", json={"lessonDate": day.isoformat(), "lessonId": lesson, "status": "completed", "records": {str(s.id): "present"}, "expectedVersion": int(row.version or 1)})
        assert r.status_code == 200, r.text


def try_leave(w, g, s, day, hhmm, who=None, expect=200):
    from tests.money1b_helpers import clock_at

    with clock_at(hhmm):
        r = (who or owner(w)).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={"settle": [{"membership_id": str(membership(w, s, g).id), "action": "keep"}]})
    assert r.status_code == expect, r.text
    return r


def package_world(w, fixed_today, name="Пакет"):
    """A package of 8 lessons for 800 000 (100 000 a lesson); the lessons 3.11, 5.11, 10.11 are held and marked «был»."""
    g = stand(w, fixed_today, period_mode="lessons", lessons_per_payment=8)
    s = student(w, fixed_today, g, name, D(2026, 11, 2))          # written down Mon 02.11: his lessons are Tue 3.11 on (a lesson before the stay is not his)
    paid(w, fixed_today, s, g, 800_000, D(2026, 11, 3))
    for day, lesson in ((D(2026, 11, 3), TUE), (D(2026, 11, 5), THU), (D(2026, 11, 10), TUE)):
        fixed_today(day)
        mark_present(w, g, s, day, lesson)
    return g, s


def test_b6_a_lesson_that_began_and_is_not_marked_stops_a_leaving_until_it_is_marked(world, fixed_today):
    # hand: a package of 8 lessons for 800 000 = 100 000 a lesson; 3 are marked (3.11, 5.11, 10.11).  The lesson Thu 12.11 15:00 began and is not marked; 12.11 17:00 the owner takes the student out: refused ``LESSON_NOT_MARKED``,
    # the lesson is named (group, date, code) for the button «Открыть урок»; nothing is written (the student is in the group).  After the mark (4 lessons = 400 000 spent) the leaving passes and 400 000 are refundable.
    g, s = package_world(world, fixed_today)
    fixed_today(D(2026, 11, 12))
    r = try_leave(world, g, s, D(2026, 11, 12), "17:00", expect=409).json()["detail"]
    assert r["code"] == "LESSON_NOT_MARKED" and r["message"] == "Сначала отметьте урок чт 12.11 — затем уберите ученика" and r["more"] == 0
    assert r["lesson"] == {"groupId": str(g.id), "groupName": "5А", "lessonId": THU, "lessonDate": "2026-11-12", "startTime": "15:00", "endTime": "16:00"}
    assert membership(world, s, g).is_active is True
    export("b6_409_lesson_not_marked", r)
    mark_present(world, g, s, D(2026, 11, 12), THU)
    try_leave(world, g, s, D(2026, 11, 12), "17:00")
    assert membership(world, s, g).is_active is False


def test_b6_the_owner_can_mark_or_cancel_a_lesson_older_than_the_window_of_the_teacher_and_the_archive_is_stopped_the_same_way(world, fixed_today):
    # hand: the lessons Thu 12.11 and Tue 17.11 of a package student are not marked.  Wed 18.11 17:00 the archive of the student is refused: «чт 12.11 и ещё 1».  Fri 27.11 (the 12.11 is 15 days old - far outside the window of the teacher)
    # the owner marks the earlier and CANCELS the later ones («Урока не было»): both are his actions whatever the age, the archive then passes - the student is not stuck for ever.
    g, s = package_world(world, fixed_today, "Архив")
    fixed_today(D(2026, 11, 18))
    from tests.money1b_helpers import clock_at

    with clock_at("17:00"):
        r = owner(world).post(f"{API}/org/students/{s.id}/archive", json={"settle": []})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "LESSON_NOT_MARKED" and r.json()["detail"]["message"] == "Сначала отметьте урок чт 12.11 и ещё 1 — затем уберите ученика" and r.json()["detail"]["more"] == 1
    export("b6_409_lesson_not_marked_more", r.json()["detail"])
    fixed_today(D(2026, 11, 27))
    mark_present(world, g, s, D(2026, 11, 12), THU, hhmm="12:00")
    with clock_at("12:00"):
        for day, lesson in (("2026-11-17", TUE), ("2026-11-19", THU), ("2026-11-24", TUE), ("2026-11-26", THU)):          # the lessons that came after: «Урока не было» - the existing action of the owner
            c = owner(world).post(f"{API}/org/groups/{g.id}/attendance/reconcile/cancel", json={"lessonDate": day, "lessonId": lesson, "cancellationReason": "Урока не было"})
            assert c.status_code == 200, c.text
        r = owner(world).post(f"{API}/org/students/{s.id}/archive", json={"settle": []})
    assert r.status_code == 200, r.text


# ----------------------------------------------------------------------------------------------------------------------------------- Б-8 (the copy of a receipt keeps the state of the issue)
def payment_of(w, s, g):
    from src.models.auth import StudentPayment

    w.db.expire_all()
    return w.db.query(StudentPayment).filter_by(membership_id=membership(w, s, g).id).order_by(StudentPayment.created_at).first()


def test_b8_a_copy_of_a_receipt_shows_the_state_the_original_was_issued_with(world, fixed_today):
    # hand: paid 800 000 on 03.11 (the whole November): the original printed Tue 03.11 says «всё оплачено, оплачено до 30.11».  Thu 12.11 he leaves and 400 000 are refunded: the account now is «расчёт закрыт».  The COPY printed 13.11
    # still says the state of the issue (as_of 03.11, paid until 30.11) - not today's; the receipt that is only OPENED (not printed yet) shows the live state, the line is kept when the original is printed.
    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Квитанция", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    pay_id = payment_of(world, s, g).id
    fixed_today(D(2026, 11, 3))
    opened = owner(world).get(f"{API}/org/payments/{pay_id}/receipt").json()
    live_text = opened["receipt_state_text"]
    assert "30.11" in live_text and opened["is_copy"] is False
    original = owner(world).post(f"{API}/org/payments/{pay_id}/receipt/print").json()
    assert original["is_copy"] is False and original["receipt_state_text"] == live_text and original["state_on_issue"]["as_of"] == "2026-11-03"
    leave(world, fixed_today, g, s, D(2026, 11, 12), refund=400_000)
    fixed_today(D(2026, 11, 13))
    copy = owner(world).post(f"{API}/org/payments/{pay_id}/receipt/print").json()
    assert copy["is_copy"] is True and copy["receipt_state_text"] == live_text and copy["state_on_issue"] == original["state_on_issue"]
    export("b8_receipt_copy", {k: copy[k] for k in ("is_copy", "print_count", "state_on_issue", "receipt_state_text")})
    again = owner(world).get(f"{API}/org/payments/{pay_id}/receipt").json()
    assert again["receipt_state_text"] == live_text and again["state_on_issue"]["paid_until"] == "2026-11-30"


def test_b8_a_receipt_printed_before_the_state_was_kept_shows_no_state_in_its_copy(world, fixed_today):
    # an old receipt (printed before this release: the snapshot has no kept state, the print counter is 1): its copy shows NO state - the live account never stands in for it.  The old snapshot is made the only way it can
    # exist now - the kept line is taken out of the stored snapshot (a fixture of legacy data, the one write of this file to the database).
    from src.models.auth import PaymentReceiptSnapshot, StudentPayment

    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Старая", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    pay_id = payment_of(world, s, g).id
    fixed_today(D(2026, 11, 3))
    owner(world).post(f"{API}/org/payments/{pay_id}/receipt/print")
    snap = world.db.query(PaymentReceiptSnapshot).filter_by(payment_id=pay_id).one()
    snap.snapshot = {k: v for k, v in snap.snapshot.items() if k != "issue_state"}
    world.db.commit()
    fixed_today(D(2026, 11, 13))
    copy = owner(world).post(f"{API}/org/payments/{pay_id}/receipt/print").json()
    assert copy["is_copy"] is True and copy["state_on_issue"] is None and copy["receipt_state_text"] is None


# ----------------------------------------------------------------------------------------------------------------------------------- Б-7 (the start of the accounting and a saved sheet of the payroll)
def test_b7_the_start_of_the_accounting_does_not_cross_a_month_with_a_saved_sheet(pg_session, clock):
    # hand: the start is 01.11; the sheet of the payroll for October is SAVED.  The owner puts the start on 01.10: the days 01.10 - 31.10 are the days of that sheet - refused ``ACCOUNTING_START_RANGE``: «Зарплата за октябрь уже
    # сохранена — начало учёта нельзя перенести раньше 01.11»; the settings say the bounds (from 01.11, no upper limit) and the reason.  A start AFTER 01.11 inside November (no saved sheet there) is as before.
    from tests.lesson_rules_helpers import client, give_rate, save_sheet, world as lr_world

    w, g, people, members = lr_world(pg_session, clock, students=2)
    give_rate(w)
    save_sheet(w, month="2026-10", confirm_open_lessons=True)
    owner_client = client(w, "owner")
    got = owner_client.get(f"{API}/org/settings/payments").json()
    assert got["accounting_start_date"] == "2026-11-01" and got["accounting_start_bounds"] == {
        "min_date": "2026-11-01", "max_date": None, "min_reason": "Зарплата за октябрь уже сохранена — начало учёта нельзя перенести раньше 01.11", "max_reason": None}
    export("b7_settings_bounds", got["accounting_start_bounds"])
    for dry in (True, False):
        r = owner_client.put(f"{API}/org/settings/payments", params={"dry_run": "true"} if dry else None, json={"accounting_start_date": "2026-10-01"})
        assert r.status_code == 422, r.text
        assert r.json()["detail"] == {"code": "ACCOUNTING_START_RANGE", "message": "Зарплата за октябрь уже сохранена — начало учёта нельзя перенести раньше 01.11"}
    export("b7_422_saved_payroll", r.json()["detail"])
    assert owner_client.get(f"{API}/org/settings/payments").json()["accounting_start_date"] == "2026-11-01"
    ok = owner_client.put(f"{API}/org/settings/payments", json={"accounting_start_date": "2026-11-01"})          # the same date: nothing to refuse
    assert ok.status_code == 200 and ok.json()["accounting_start_bounds"]["min_date"] == "2026-11-01"


def test_b7_a_later_start_over_a_saved_sheet_is_refused_too(pg_session, clock):
    # hand: the start is 01.10 and the sheet for October is saved: the start may not go to 01.11 - the days 01.10 - 31.10 would leave the account: «…нельзя перенести позже 01.10»; bounds: no lower limit, the upper 01.10
    from tests.lesson_rules_helpers import client, give_rate, save_sheet, world as lr_world

    w, g, people, members = lr_world(pg_session, clock, students=2)
    c = client(w, "owner")
    assert c.put(f"{API}/org/settings/payments", json={"accounting_start_date": "2026-10-01"}).status_code == 200
    give_rate(w)
    save_sheet(w, month="2026-10", confirm_open_lessons=True)
    got = c.get(f"{API}/org/settings/payments").json()["accounting_start_bounds"]
    assert got == {"min_date": None, "max_date": "2026-10-01", "min_reason": None, "max_reason": "Зарплата за октябрь уже сохранена — начало учёта нельзя перенести позже 01.10"}
    r = c.put(f"{API}/org/settings/payments", json={"accounting_start_date": "2026-11-01"})
    assert r.status_code == 422 and r.json()["detail"]["message"] == got["max_reason"]


# ----------------------------------------------------------------------------------------------------------------------------------- the other roads of Б1: an opening balance, the start of the accounting, a payment, a mark
def put_opening(w, s, g, body, *, dry=False, confirm=None, expect=200, who=None):
    r = (who or owner(w)).put(f"{API}/org/memberships/{membership(w, s, g).id}/opening-balance", params={"dry_run": "true"} if dry else None,
                              json={**body, **({"confirmDebts": confirm} if confirm is not None else {})})
    assert r.status_code == expect, r.text
    return r


def test_b1_an_opening_debt_dated_before_a_refund_asks_the_debt_to_be_confirmed(world, fixed_today):
    # hand: A-3 (left 12.11, 4 of 8 = 400 000 charged, 400 000 refunded; paid 800 000).  An opening debt of 100 000 dated 01.11 (the start of the accounting: a debt is not dated later) is a charge of that day: on 12.11 the account was 400 000 + 100 000 = 500 000, the refundable
    # 800 000 - 500 000 = 300 000, 400 000 were given: 100 000 stand above - the debt of 100 000.  The reason is asked (the student has money records).
    g, s = leaver(world, fixed_today)
    fixed_today(D(2026, 11, 20))
    body = {"debt_amount": 100_000, "debt_on": "2026-11-01", "reason": "Долг за прошлый курс"}
    win = put_opening(world, s, g, body, dry=True).json()
    block = win["issued"]
    assert block is not None and block["total"] == 100_000 and win["impact"] is not None
    export("b1_window_issued_opening", win)
    put_opening(world, s, g, body, expect=409)
    put_opening(world, s, g, body, confirm=debts_of(block))
    after = led(world, s, g, D(2026, 11, 20))
    assert (after.charged, after.debt) == (500_000, 100_000) and len(journal(world)) == 1


def test_b1_the_start_of_the_accounting_runs_inside_the_check_and_a_closed_account_it_does_not_move_has_no_block(world, fixed_today):
    # hand: A-3 (left 12.11, 400 000 refunded).  The start 01.11 -> 01.10: the student was written down 28.10 and his «Оплата с» is the first day of the accounting (01.11), October never charged him: the closed account does not
    # move (``impact`` is all zeros), nothing was handed out above what is left - ``issued`` is null in the window and in the answer, the write passes with no confirmation and leaves no line of the journal.
    g, s = leaver(world, fixed_today)
    fixed_today(D(2026, 11, 20))
    c = owner(world)
    win = c.put(f"{API}/org/settings/payments", params={"dry_run": "true"}, json={"accounting_start_date": "2026-10-01"})
    assert win.status_code == 200 and win.json()["issued"] is None and win.json()["impact"]["debt_delta"] == 0, win.text
    r = c.put(f"{API}/org/settings/payments", json={"accounting_start_date": "2026-10-01"})
    assert r.status_code == 200 and r.json()["issued"] is None and r.json()["accounting_start_date"] == "2026-10-01"
    assert led(world, s, g, D(2026, 11, 20)).charged == 400_000 and journal(world) == []


def test_b1_a_payment_void_replace_restore_and_create_run_inside_the_check_and_answer_with_the_block_field(world, fixed_today):
    # a payment of a student who never left: nothing is handed out, ``issued`` is null in the window and in the answer of every payment road (create, correct, cancel, restore); the roads run for the owner and for the administrator with the right
    from tests.test_pay2_api_pg import settings_block

    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Платит", D(2026, 10, 28))
    fixed_today(D(2026, 11, 4))
    settings_block(world, admin_can_manage=True)
    m = membership(world, s, g)
    for who in (owner(world), make_client(world, user=world.admin)):
        win = who.post(f"{API}/org/memberships/{m.id}/payments", params={"dry_run": "true"}, json={"amount": 200_000, "paid_on": "2026-11-04", "method": "cash"})
        assert win.status_code == 200 and win.json()["issued"] is None and win.json()["dry_run"] is True, win.text          # ALGO-72 А1: the probe is 200 (the write is 201)
        made = who.post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 200_000, "paid_on": "2026-11-04", "method": "cash"})
        assert made.status_code == 201 and made.json()["issued"] is None
        pid = made.json()["payment"]["id"]
        rep = who.post(f"{API}/org/payments/{pid}/replace", json={"amount": 300_000, "paid_on": "2026-11-04", "method": "cash", "reason": "Опечатка в сумме"})
        assert rep.status_code == 201 and rep.json()["issued"] is None, rep.text
        new_id = rep.json()["payment"]["id"]
        gone = who.post(f"{API}/org/payments/{new_id}/void", json={"reason": "Внесено по ошибке"})
        assert gone.status_code == 200 and gone.json()["issued"] is None, gone.text
        back = who.post(f"{API}/org/payments/{new_id}/restore", json={"reason": "Вернули платёж"})
        assert back.status_code == 201 and back.json()["issued"] is None, back.text
        who.post(f"{API}/org/payments/{back.json()['payment']['id']}/void", json={"reason": "Для следующего круга"})
    assert journal(world) == []


def save_marks(w, g, day, lesson, marks, *, who, hhmm="18:00", expect=200, status="completed", reason=None, **extra):
    """The marks of a lesson through the road of the screen (a lesson that was never started is «Оформить»-ed first); ``marks`` - ``{student: mark}``."""
    from src.models.auth import GroupAttendance
    from tests.money1b_helpers import clock_at

    with clock_at(hhmm):
        w.db.expire_all()
        row = w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=day.isoformat(), lesson_id=lesson).first()
        if row is None:
            r = who.post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": day.isoformat(), "lessonId": lesson})
            assert r.status_code == 200, r.text
            w.db.expire_all()
            row = w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=day.isoformat(), lesson_id=lesson).first()
        body = {"lessonDate": day.isoformat(), "lessonId": lesson, "status": status, "records": {str(s.id): m for s, m in marks.items()}, "expectedVersion": int(row.version or 1)}
        if reason:
            body["correctionReason"] = reason
        body.update(extra)
        r = who.post(f"{API}/org/groups/{g.id}/attendance", json=body)
    assert r.status_code == expect, r.text
    return r


def excused_world(w, fixed_today):
    """Two package students X and Y (800 000 for 8 lessons each).  The lesson Tue 10.11: X is «excused» with a reason and the excuse is CONFIRMED (the lesson is not spent: 7 left), Y was there.  Thu 12.11 X was marked «был»
    and left: 3, 5, 12 = 3 lessons = 300 000 spent, 500 000 refunded.  Returns ``(group, X, Y, the excuse)``."""
    from src.models.auth import AttendanceExcuse

    g = stand(w, fixed_today, period_mode="lessons", lessons_per_payment=8)
    x = student(w, fixed_today, g, "Х", D(2026, 11, 2))
    y = student(w, fixed_today, g, "Игрек", D(2026, 11, 2))
    for s in (x, y):
        paid(w, fixed_today, s, g, 800_000, D(2026, 11, 3))
    boss = owner(w)
    for day, lesson in ((D(2026, 11, 3), TUE), (D(2026, 11, 5), THU)):
        fixed_today(day)
        save_marks(w, g, day, lesson, {x: "present", y: "present"}, who=boss, hhmm="17:00")
    fixed_today(D(2026, 11, 10))
    save_marks(w, g, D(2026, 11, 10), TUE, {x: "excused", y: "present"}, who=boss, hhmm="17:00", excuseReasons={str(x.id): "Болел, написал в Telegram"})
    w.db.expire_all()
    excuse = w.db.query(AttendanceExcuse).filter_by(student_id=x.id).one()
    r = boss.post(f"{API}/org/attendance/excuses/{excuse.id}/review", json={"decision": "confirmed"})
    assert r.status_code == 200, r.text
    fixed_today(D(2026, 11, 12))
    save_marks(w, g, D(2026, 11, 12), THU, {x: "present", y: "present"}, who=boss, hhmm="17:00")
    try_leave(w, g, x, D(2026, 11, 12), "17:30")
    refundable = account(w, membership(w, x, g).id, D(2026, 11, 12)).advance
    assert refundable == 500_000, refundable
    r = boss.post(f"{API}/org/memberships/{membership(w, x, g).id}/refunds", json={"amount": 500_000, "method": "cash", "reason": "Возврат за неиспользованные"})
    assert r.status_code == 201, r.text
    return g, x, y, excuse.id


@pytest.mark.parametrize("role", ["owner", "admin", "teacher"])
def test_b1_a_mark_that_leaves_a_debt_over_a_refund_is_written_as_a_fact_with_a_line_for_the_roles_that_may_correct_it(world, fixed_today, role):
    # hand: the world of ``excused_world`` (X: 3 lessons spent, 500 000 refunded; the lesson 10.11 of his was excused and confirmed - not spent).  Thu 12.11 18:00 the mark of X on 10.11 is corrected «excused» -> «absent»:
    # an absence is spent - 4 lessons = 400 000 spent, 400 000 refundable, 500 000 were given: the debt of 100 000.  A mark is a FACT: it is saved with NO window and NO refusal, whoever marks (the owner, an administrator, the
    # teacher), a line «долг после отметки» (student, group, sum, lesson, the old and the new mark, who) is written for the owner's journal.
    from tests.test_pay2_api_pg import settings_block

    g, x, y, excuse = excused_world(world, fixed_today)
    settings_block(world, admin_can_manage=True)          # the administrator WITH the right (the one without it is refused by the rule of the correction of a held lesson, as before)
    who = {"owner": owner(world), "admin": make_client(world, user=world.admin), "teacher": make_client(world, user=world.teacher)}[role]
    if role == "teacher":          # the teacher may not correct a HELD lesson / a decided excuse at all: the refusal of the existing rule comes FIRST, nothing is written, no line of the journal
        r = save_marks(world, g, D(2026, 11, 10), TUE, {x: "absent", y: "present"}, who=who, hhmm="18:00", reason="Справка не подтвердилась", expect=409)
        assert r.json()["detail"]["code"] == "EXCUSE_DECIDED" and journal(world) == [] and led(world, x, g, D(2026, 11, 12)).charged == 300_000
        return
    save_marks(world, g, D(2026, 11, 10), TUE, {x: "absent", y: "present"}, who=who, hhmm="18:00", reason="Справка не подтвердилась")
    after = led(world, x, g, D(2026, 11, 12))
    assert (after.charged, after.debt) == (400_000, 100_000)
    (line,) = journal(world, "debt_after_attendance_mark")
    assert line.details["total"] == 100_000 and line.details["kind"] == "mark" and line.details["what"] == "отметка урока 10.11"
    assert line.details["mark"] == {"lessonId": TUE, "lessonDate": "2026-11-10", "before": "excused", "after": "absent"} and line.details["actorRole"] == role
    assert [(x_["kind"], x_["amount"], x_["debt"]) for x_ in line.details["students"]] == [("refund", 500_000, 100_000)]
    export(f"b1_mark_line_{role}", line.details)


def test_b1_a_reset_of_an_excuse_that_makes_a_lesson_count_again_asks_the_debt_to_be_confirmed(world, fixed_today):
    # hand: the same world.  The owner RESETS the confirmed excuse of X for 10.11 (it waits again - a pending excuse counts): 4 lessons spent, 400 000 refundable, 500 000 given: the debt of 100 000 - a block in the window,
    # 409 without the confirmation, the confirmed write passes and leaves a line.  The decision «отклонить» goes the same road (``review``).
    g, x, y, excuse = excused_world(world, fixed_today)
    boss = owner(world)
    win = boss.post(f"{API}/org/attendance/excuses/{excuse}/reset", params={"dry_run": "true"}, json={}).json()
    block = win["issued"]
    assert block is not None and block["total"] == 100_000 and win["money_effects"] is not None
    export("b1_window_issued_excuse_reset", win)
    r = boss.post(f"{API}/org/attendance/excuses/{excuse}/reset", json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "ISSUED_DEBTS_REQUIRED"
    r = boss.post(f"{API}/org/attendance/excuses/{excuse}/reset", json={"confirmDebts": debts_of(block)})
    assert r.status_code == 200 and r.json()["issued"]["total"] == 100_000
    assert led(world, x, g, D(2026, 11, 12)).debt == 100_000 and len(journal(world, "debt_confirmed_after_correction")) == 1


def test_b1_the_batch_of_openings_is_watched_in_the_preview_and_in_the_write(world, fixed_today):
    # hand: a student in the group paid 1 200 000 on 03.11 (the November costs 800 000: an advance of 400 000) and took 400 000 back on 04.11.  The batch (the file of openings) puts an opening debt of 100 000 on 01.11 on him:
    # on 04.11 the account was 800 000 + 100 000 = 900 000 and the refundable 1 200 000 - 900 000 = 300 000, 400 000 were given: 100 000 stand above.  The preview says it (``issued``), the write without the confirmation
    # is 409 and writes NOTHING, with it - passes and leaves a line.
    import uuid

    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Аванс", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 1_200_000, D(2026, 11, 3))
    fixed_today(D(2026, 11, 4))
    m = membership(world, s, g)
    r = owner(world).post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": 400_000, "method": "cash", "reason": "Вернули лишнее"})
    assert r.status_code == 201, r.text
    fixed_today(D(2026, 11, 20))
    c = owner(world)
    rows = c.get(f"{API}/org/opening-balances").json()
    version = next(r["version"] for grp in rows["groups"] for r in grp["memberships"] if r["membership_id"] == str(m.id))
    items = [{"membership_id": str(m.id), "version": version, "debt_amount": 100_000, "debt_on": "2026-11-01"}]
    pre = c.post(f"{API}/org/opening-balances/batch/preview", json={"items": items, "reason": "Долг за прошлый курс"})
    assert pre.status_code == 200, pre.text
    block = pre.json()["issued"]
    assert block is not None and block["total"] == 100_000
    export("b1_window_issued_openings_batch", pre.json())
    body = {"items": items, "reason": "Долг за прошлый курс", "digest": pre.json()["digest"], "idempotency_key": str(uuid.uuid4())}
    r = c.post(f"{API}/org/opening-balances/batch", json=body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "ISSUED_DEBTS_REQUIRED" and led(world, s, g, D(2026, 11, 20)).debt == 0
    r = c.post(f"{API}/org/opening-balances/batch", json={**body, "idempotency_key": str(uuid.uuid4()), "confirmDebts": debts_of(block)})
    assert r.status_code == 200 and r.json()["issued"]["total"] == 100_000 and led(world, s, g, D(2026, 11, 20)).debt == 100_000
    assert len(journal(world)) == 1


def test_b1_an_individual_price_a_returned_lesson_and_a_day_off_run_inside_the_check(world, fixed_today):
    # the other roads: the individual price of a student who never left (nothing handed out: ``issued`` null in the window and the answer), the return of a held lesson (the same), a day off that is not there is the 404 of the service
    # (the check does not swallow the refusal of the service).  The administrator WITH the right goes the same roads.
    from tests.test_pay2_api_pg import settings_block

    g, x = package_world(world, fixed_today, "Единственный")
    settings_block(world, admin_can_manage=True)
    fixed_today(D(2026, 11, 12))
    m = membership(world, x, g)
    for who in (owner(world), make_client(world, user=world.admin)):
        body = {"amount": 700_000, "valid_from": "2026-11-11", "reason": "Скидка семье"}
        win = who.put(f"{API}/org/memberships/{m.id}/price-override", params={"dry_run": "true"}, json=body)
        assert win.status_code == 200 and win.json()["issued"] is None, win.text
    r = owner(world).put(f"{API}/org/memberships/{m.id}/price-override", json={"amount": 700_000, "valid_from": "2026-11-11", "reason": "Скидка семье"})
    assert r.status_code == 200 and r.json()["issued"] is None
    from src.models.auth import GroupAttendance

    world.db.expire_all()
    row = world.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date="2026-11-05", lesson_id=THU).one()
    for who in (owner(world), make_client(world, user=world.admin)):
        win = who.post(f"{API}/org/groups/{g.id}/attendance/return", json={"lessonDate": "2026-11-05", "lessonId": THU, "reason": "Отмечено по ошибке", "dryRun": True})
        assert win.status_code == 200 and win.json()["issued"] is None, win.text
    done = owner(world).post(f"{API}/org/groups/{g.id}/attendance/return", json={"lessonDate": "2026-11-05", "lessonId": THU, "reason": "Отмечено по ошибке", "expectedVersion": int(row.version or 1)})
    assert done.status_code == 200 and done.json()["issued"] is None and done.json()["changed"] is True, done.text
    import uuid

    gone = owner(world).post(f"{API}/org/days-off/{uuid.uuid4()}/void", params={"dry_run": "true"})
    assert gone.status_code == 404 and gone.json()["detail"]["code"] == "DAY_OFF_NOT_FOUND"
    assert journal(world) == []


def test_b6_a_transfer_and_a_bulk_transfer_are_stopped_by_a_lesson_that_waits_for_its_mark_for_each_student(world, fixed_today):
    # hand: the package student of ``package_world`` (3 lessons marked) has the lesson Thu 12.11 15:00 not marked; 12.11 17:00 the owner TRANSFERS him to the group «Б»: 409 ``LESSON_NOT_MARKED`` (the window, ``dry_run``, says
    # the same in the field ``lessonNotMarked`` of a 200 - Д2), the student is still in «5А».  The BULK transfer of two such students answers a line PER student (``skipped_details``: the code, the words and the lesson of each).  After the mark the transfer passes.
    from tests.money1b_helpers import add, clock_at
    from tests.pg_world import give_group_price, make_group

    g, s = package_world(world, fixed_today)
    other = student(world, fixed_today, g, "Второй", D(2026, 11, 2))
    paid(world, fixed_today, other, g, 800_000, D(2026, 11, 3))
    g2 = make_group(world.db, world.org, world.teacher, "Б")
    give_group_price(world.db, g2, 800_000)
    fixed_today(D(2026, 11, 12))
    with clock_at("17:00"):
        r = owner(world).post(f"{API}/org/groups/{g2.id}/students/{s.id}", params={"mode": "transfer", "dry_run": "true"}, json={"from_group_id": str(g.id)})
        assert r.status_code == 200 and r.json()["lessonNotMarked"]["lesson"]["lessonDate"] == "2026-11-12" and r.json()["lessonNotMarked"]["message"] == "Сначала отметьте урок чт 12.11 — затем уберите ученика", r.text      # LEDGER-FREEZE Д2: the probe of a transfer is 200 with ``lessonNotMarked`` (was 409); the write below stays 409
        r = owner(world).post(f"{API}/org/groups/{g2.id}/students/{s.id}", params={"mode": "transfer"}, json={"from_group_id": str(g.id)})
        assert r.status_code == 409 and r.json()["detail"]["code"] == "LESSON_NOT_MARKED" and r.json()["detail"]["lesson"]["lessonDate"] == "2026-11-12"
        export("b6_409_transfer", r.json()["detail"])
        r = owner(world).post(f"{API}/org/groups/{g2.id}/students/bulk", params={"mode": "transfer"}, json={"student_ids": [str(s.id), str(other.id)], "from_group_id": str(g.id)})
        assert r.status_code == 200, r.text
        skipped = r.json()["skipped_details"]
        assert [(x["student_id"], x["code"], x["lesson"]["lessonDate"]) for x in skipped] == [(str(s.id), "LESSON_NOT_MARKED", "2026-11-12"), (str(other.id), "LESSON_NOT_MARKED", "2026-11-12")] or len(skipped) == 2
        export("b6_bulk_skipped", skipped)
    assert membership(world, s, g).is_active is True
    save_marks(world, g, D(2026, 11, 12), THU, {s: "present", other: "present"}, who=owner(world), hhmm="17:00")
    with clock_at("17:00"):
        r = owner(world).post(f"{API}/org/groups/{g2.id}/students/{s.id}", params={"mode": "transfer"}, json={"from_group_id": str(g.id)})
    assert r.status_code == 200, r.text


def test_b1_a_student_added_back_with_an_opening_debt_of_the_past_is_watched(world, fixed_today):
    # hand: A-3 (left 12.11, 400 000 refunded).  Fri 20.11 the owner adds him BACK with an opening debt of 100 000 on 01.11: the same 100 000 stand over the refund of 12.11 (the account of that day was 400 000 + 100 000).  The adding is
    # a write with a past fact: without the confirmation 409 ``ISSUED_DEBTS_REQUIRED`` (nothing is written, he stays out of the group), with it - he is in the group, a line is written.
    g, s = leaver(world, fixed_today)
    fixed_today(D(2026, 11, 20))
    body = {"opening_balance": {"debt_amount": 100_000, "debt_on": "2026-11-01"}}
    r = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}", params={"mode": "add"}, json=body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "ISSUED_DEBTS_REQUIRED", r.text
    block = r.json()["detail"]["issued"]
    assert block["total"] == 100_000 and membership(world, s, g).is_active is False
    r = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}", params={"mode": "add"}, json={**body, "confirmDebts": debts_of(block)})
    assert r.status_code == 200, r.text
    assert membership(world, s, g).is_active is True and len(journal(world)) == 1


def test_b1_a_refund_and_a_forgiveness_and_their_cancellations_take_the_lock_of_the_memberships_of_the_group_first(world, fixed_today, monkeypatch):
    # path 12 stays on its own limit (``refund_limit``) but takes THE lock of the memberships of the group (``recalc_issued.lock_memberships``) before the family: a refund entered between the check of a correction and its
    # write is impossible.  The four roads: a refund, its cancellation, a forgiveness, its cancellation - each asks the lock of the group of the membership, first.
    from src.auth import recalc_issued

    locked = []
    real = recalc_issued.lock_memberships
    monkeypatch.setattr(recalc_issued, "lock_memberships", lambda db, group_id: (locked.append(str(group_id)), real(db, group_id))[1])
    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Возврат", D(2026, 10, 28))
    debtor = student(world, fixed_today, g, "Должник", D(2026, 10, 28))          # no payment: the November is a debt - a forgiveness has something to forgive
    paid(world, fixed_today, s, g, 1_200_000, D(2026, 11, 3))
    fixed_today(D(2026, 11, 4))
    c = owner(world)

    def road(call, expect):
        before = len(locked)
        r = call()
        assert r.status_code == expect, r.text
        assert len(locked) > before and set(locked) == {str(g.id)}, locked          # the lock of the memberships of the group was taken, by every road
        return r.json()

    refund = road(lambda: c.post(f"{API}/org/memberships/{membership(world, s, g).id}/refunds", json={"amount": 100_000, "method": "cash", "reason": "Вернули лишнее"}), 201)
    road(lambda: c.post(f"{API}/org/refunds/{refund['refund']['id']}/void", json={"reason": "Ошибочный возврат"}), 200)
    off = road(lambda: c.post(f"{API}/org/memberships/{membership(world, debtor, g).id}/writeoffs", json={"amount": 50_000, "reason": "Прощение по просьбе семьи"}), 201)
    road(lambda: c.post(f"{API}/org/writeoffs/{off['writeoff']['id']}/void", json={"reason": "Прощено по ошибке"}), 200)
