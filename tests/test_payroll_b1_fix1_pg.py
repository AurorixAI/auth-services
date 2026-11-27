"""PAYROLL-MONTH B1 / Б9 (the batch after the review of the server code): the rules that the review named, each with its own test, the expectation worked out BY HAND in the comment before the call.

World W1 (``payroll_b1_helpers``): the group «Г» Mon / Wed / Fri, 450 000, the rate 50 %, the divisor 12: one student at one lesson = 450 000 x 50 % / 12 = 18 750.  The student number nine
(``people[8]``) has not paid.  Today Thu 26.11.2026 12:00."""
import dataclasses
import time
from datetime import date

import pytest

from src.auth.payments_service import PaymentService
from src.auth.payroll_schemas import CalculateRequest, SheetCreate
from src.auth.payroll_service import PayrollService
from src.models.auth import PayrollSheet
from tests.ops_helpers import run_parallel
from tests.payroll_b1_helpers import WED, build, calc, choose, hold, line_of, clock, pg_session, needs_pg, client, ORG  # noqa: F401

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]


# ---------------------------------------------------------------------------------------------- Б9.2
@pytest.mark.parametrize("debtor_paid", [False, True])
def test_held_the_price_of_a_lesson_without_a_period_price_is_the_price_of_the_day_paid_or_not(pg_session, clock, monkeypatch, debtor_paid):
    """Б9.2.  Hand: ``held``, one lesson, nine present; the ledger has NO segment price for the lesson of the ninth student (a lesson «без сегмента счёта»: ``price`` is ``None``, the source
    ``unpriced``) - the answer of the ledger is the same whether the student has paid or not, only the flag ``paid`` differs (the payment of a debtor must not move the sum of ``held``).
    The base is then the price of the DAY (450 000): 9 x 450 000 x 50 % / 12 = 9 x 18 750 = 168 750 in both variants.  (The ledger of the product never gives ``paid`` with no price for a real
    lesson, so the answer of the coverage is replaced for this one student: the rule is about the condition, not about a way to reach it.)"""
    w, g, people, members = build(pg_session, clock, payers=range(8))
    choose(w, "held")
    hold(w, g, people, "2026-11-25", WED)
    real = PaymentService.lesson_coverage
    debtor = members[8].id

    def covers(self, org_id, membership_ids, first_day, last_day):
        out = real(self, org_id, membership_ids, first_day, last_day)
        return {k: (dataclasses.replace(v, paid=debtor_paid, price=None, cover_source="unpriced", segment_id=None) if k[0] == debtor else v) for k, v in out.items()}

    monkeypatch.setattr(PaymentService, "lesson_coverage", covers)
    sheet = calc(w)
    assert line_of(sheet, people[8])["amount"] == 18_750 and sheet["total_amount"] == 168_750


# ---------------------------------------------------------------------------------------------- Б9.3
FIRST_WORDS = "Начнёт действовать сразу: по зарплате ещё ничего не записано."
NEXT_WORDS = "Начнёт действовать с декабря 2026 — со следующего месяца. Ноябрь 2026 и закрытые месяцы считаются по прежнему правилу."


def _view(w) -> dict:
    return client(w, "owner").get(f"{ORG}/payroll/basis").json()


def _save(w, month: str = "2026-11") -> dict:
    shown = calc(w, month)
    r = client(w, "owner").post(f"{ORG}/payroll/sheets", json={"month": month, "teacher_id": str(w.A.id), "expected_fingerprint": shown["source_fingerprint"], "confirm_open_lessons": True})
    assert r.status_code == 201, r.text
    return r.json()


def _world_with_a_lesson(pg_session, clock):
    """W1, the lesson of Wed 25.11 held, nine present, the ninth has not paid; the owner has chosen ``paid`` (the first choice).  Hand: paid 8 x 18 750 = 150 000; held 9 x 18 750 = 168 750."""
    w, g, people, members = build(pg_session, clock, payers=range(8))
    choose(w, "paid")
    hold(w, g, people, "2026-11-25", WED)
    assert calc(w)["total_amount"] == 150_000
    return w, g, people, members


def test_a_change_of_the_first_choice_acts_at_once_while_nothing_is_written_for_the_payroll(pg_session, clock):
    """Б9.3.  Hand: no sheet, no payout: the owner chose ``paid`` and at once asks ``held`` - the first choice is CORRECTED: November is ``held`` now (168 750, not 150 000), nothing is waiting
    (no ``pending``), the value acts «с самого начала»; the journal says ``corrected`` and «исправлен первый выбор»; the window said «сразу» before and says it after."""
    w, g, people, members = _world_with_a_lesson(pg_session, clock)
    before = _view(w)
    assert (before["change_immediate"], before["change_text"]) == (True, FIRST_WORDS)
    after = choose(w, "held")
    assert (after["basis"], after["pending"], after["since"], after["change_immediate"], after["change_text"]) == ("held", None, None, True, FIRST_WORDS)
    assert calc(w)["total_amount"] == 168_750 and calc(w)["pay_basis"] == "held"
    lines = {i["details"]["kind"]: i["text"] for i in client(w, "owner").get(f"{ORG}/payroll/basis/history").json()["items"]}
    assert set(lines) == {"first", "corrected"} and lines["corrected"] == "За что платим преподавателю: за оплаченные уроки → за все проведённые уроки (исправлен первый выбор)"
    assert choose(w, "paid")["pending"] is None and calc(w)["total_amount"] == 150_000                   # and back: still the correction


@pytest.mark.parametrize("payout", [False, True])
def test_after_the_first_sheet_or_the_first_payout_a_change_acts_from_the_next_month(pg_session, clock, payout):
    """Б9.3.  Hand: the sheet of November is saved (150 000), optionally a payout of 50 000 is made: from now on a change is «со следующего месяца»: ``held`` waits for December
    (``pending.from_month`` 2026-12), November stays ``paid`` = 150 000, the window says so."""
    w, g, people, members = _world_with_a_lesson(pg_session, clock)
    sheet = _save(w)
    if payout:
        r = client(w, "owner").post(f"{ORG}/payroll/sheets/{sheet['id']}/payouts", json={"amount": 50_000, "paid_on": "2026-11-26", "method": "cash"})
        assert r.status_code == 201, r.text
    view = _view(w)
    assert (view["change_immediate"], view["change_text"]) == (False, NEXT_WORDS)
    after = choose(w, "held")
    assert (after["basis"], after["pending"]["basis"], after["pending"]["from_month"], after["change_immediate"]) == ("paid", "held", "2026-12", False)
    assert calc(w)["total_amount"] == 150_000 and calc(w)["pay_basis"] == "paid"


# ---- the race: the FIRST sheet of the centre against the change of the basis (a payout needs a sheet, so the first thing written is always a sheet) -------------------------------
def _saver(w, fingerprint, delay=0.0):
    """The save of November.  ``fingerprint`` None: the owner looks again when he starts (``delay`` later) - the preview is the one of THAT moment; else the preview he saw before."""
    def go(svc):
        time.sleep(delay)
        service = PayrollService(svc.db)
        seen = fingerprint or service.calculate(str(w.org.id), "2026-11", CalculateRequest(teacher_ids=[w.A.id])).sheets[0].source_fingerprint
        return service.save_sheet(str(w.org.id), str(w.owner.id), SheetCreate(month="2026-11", teacher_id=w.A.id, expected_fingerprint=seen, confirm_open_lessons=True))
    return go


SEEN_FIRST = {"basis": "paid", "pending_from": None, "change_immediate": True}          # what the owner saw before the race: ``paid`` in force, nothing waits, «сразу» (nothing is written yet)
SEEN_UNCHOSEN = {"basis": None, "pending_from": None, "change_immediate": True}


def _changer(w, value, delay=0.0):
    def go(svc):
        time.sleep(delay)
        return PayrollService(svc.db).set_basis(str(w.org.id), str(w.owner.id), value, SEEN_FIRST)
    return go


def _after_the_race(pg_session, w):
    """``(the basis the sheet was saved with (None: no sheet), the basis the policy gives November now, the view of the settings)``; the saved sheet and the policy must agree."""
    pg_session.expire_all()
    sheet = pg_session.query(PayrollSheet).filter_by(org_id=w.org.id).first()
    service = PayrollService(pg_session)
    return (sheet.basis if sheet is not None else None), service.basis_at(str(w.org.id), date(2026, 11, 1)), service.basis_view(str(w.org.id))


def _race(pg_session, clock, monkeypatch, *, saw_before=False, slow_save=0.0, slow_change=0.0, hold_change=0.0, hold_save=0.0, change_refused=False):
    """The first sheet is saved (``paid``) while the owner changes ``paid -> held``; the delays make the order (``slow_*``: the start) or the overlap (``hold_*``: the call keeps what it has
    taken for that long) the one the test names.  ``saw_before``: the owner pressed «сохранить» under the preview he saw BEFORE the race (``paid`` = 150 000).  The owner chose under the setting he saw BEFORE the race («сразу»): when the sheet is saved first that setting is stale and the change is refused 409 ``PAYROLL_BASIS_CHANGED`` (``change_refused``; B1 pack 2).
    Returns ``(w, outcome, the error of the save)``."""
    w, g, people, members = _world_with_a_lesson(pg_session, clock)
    seen = calc(w)["source_fingerprint"] if saw_before else None
    with monkeypatch.context() as m:
        if hold_change:
            real_empty = PayrollService._nothing_written
            m.setattr(PayrollService, "_nothing_written", lambda self, org_id: (lambda answer: (time.sleep(hold_change), answer)[1])(real_empty(self, org_id)))
        if hold_save:
            real_collect = PayrollService._collect
            m.setattr(PayrollService, "_collect", lambda self, *a, **k: (lambda got: (time.sleep(hold_save), got)[1])(real_collect(self, *a, **k)))
        out = run_parallel(w, _saver(w, seen, slow_save), _changer(w, "held", slow_change))
    if change_refused:
        assert getattr(out[1][1], "code", None) == "PAYROLL_BASIS_CHANGED", out
    else:
        assert out[1][1] is None, out
    return w, out[0][1], _after_the_race(pg_session, w)


def test_the_change_of_the_first_choice_moves_the_data_the_owner_saw_so_the_save_of_the_old_preview_is_refused(pg_session, clock):
    """Б9.3.  Hand: the owner looked at November under ``paid`` (150 000) and the first choice was corrected to ``held`` (168 750) before he pressed «сохранить»: the data moved, the save of the old
    preview is 409 ``SHEET_DATA_CHANGED``, nothing is saved; the new preview is 168 750 and saves."""
    w, g, people, members = _world_with_a_lesson(pg_session, clock)
    old = calc(w)["source_fingerprint"]
    choose(w, "held")
    r = client(w, "owner").post(f"{ORG}/payroll/sheets", json={"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": old, "confirm_open_lessons": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "SHEET_DATA_CHANGED", r.text
    assert _save(w)["total_amount"] == 168_750


def test_race_the_change_wins_the_order_the_first_sheet_is_saved_under_the_new_basis(pg_session, clock, monkeypatch):
    """Б9.3, order 1.  Hand: the change is done first (nothing written yet: acts at once, ``held``), then the owner looks again and saves: the sheet is ``held`` = 168 750; nothing waits."""
    w, error, (saved_with, in_force, view) = _race(pg_session, clock, monkeypatch, slow_save=0.7)
    assert error is None and (saved_with, in_force, view["pending"]) == ("held", "held", None)
    assert calc(w)["total_amount"] == 168_750


def test_race_the_save_wins_the_order_the_stale_change_is_refused(pg_session, clock, monkeypatch):
    """Б9.3, order 2 (B1 pack 2).  Hand: the sheet is saved first (``paid`` = 150 000); the change was chosen under «сразу» that the owner saw before: the setting is «со следующего месяца» now, so the change is
    refused 409 ``PAYROLL_BASIS_CHANGED`` and writes nothing - not «at once» over a saved sheet and not a December change the owner did not see: the sheet and November stay ``paid``, nothing waits."""
    w, error, (saved_with, in_force, view) = _race(pg_session, clock, monkeypatch, saw_before=True, slow_change=0.7, change_refused=True)
    assert error is None and (saved_with, in_force, view["pending"]) == ("paid", "paid", None)


def test_race_the_change_holds_its_decision_the_save_waits_and_the_old_preview_is_refused(pg_session, clock, monkeypatch):
    """Б9.3, overlap A.  Hand: the change has looked («ничего не записано») and takes its time before it writes; the save of the preview seen under ``paid`` starts meanwhile and must NOT run
    beside it: it waits for the change, collects November under ``held`` (168 750) and is refused ``SHEET_DATA_CHANGED`` - never a sheet ``paid`` in a month that the policy has made ``held``;
    no sheet is written (the outcome below is read from the sheets table: none), the policy is ``held`` at once."""
    from src.auth.payroll_service import DataChanged

    w, error, (saved_with, in_force, view) = _race(pg_session, clock, monkeypatch, saw_before=True, slow_save=0.3, hold_change=1.2)
    assert isinstance(error, DataChanged) and (saved_with, in_force, view["pending"]) == (None, "held", None)


def test_race_the_save_holds_the_month_the_change_waits_and_is_refused(pg_session, clock, monkeypatch):
    """Б9.3, overlap B (B1 pack 2).  Hand: the save has collected the month under ``paid`` and takes its time; the change starts meanwhile: it must wait for the save, find the sheet and - the setting it was
    chosen under («сразу») being stale - be refused 409 ``PAYROLL_BASIS_CHANGED``; never «at once» over a sheet that was saved ``paid``."""
    w, error, (saved_with, in_force, view) = _race(pg_session, clock, monkeypatch, saw_before=True, slow_change=0.3, hold_save=1.2, change_refused=True)
    assert error is None and (saved_with, in_force, view["pending"]) == ("paid", "paid", None)


# ---------------------------------------------------------------------------------------------- Б9.9
def _settings_writer(w, which, delay):
    """A writer of the settings of the centre in its OWN session, the way a request is: the auth check has already read the row of the centre into the session (the identity map) before the writer
    runs; ``delay`` makes the order."""
    from src.models.auth import Organization

    def go(svc):
        row = svc.db.query(Organization).filter(Organization.id == w.org.id).one()          # kept (a request holds it: the identity map keeps only what is referenced)
        time.sleep(delay)
        service = PayrollService(svc.db)
        answer = service.set_basis(str(w.org.id), str(w.owner.id), "held", SEEN_UNCHOSEN) if which == "basis" else service.update_settings(str(w.org.id), str(w.owner.id), 10, "2026-11")
        assert row is not None
        return answer
    return go


@pytest.mark.parametrize("first", ["basis", "divisor"])
def test_the_basis_and_the_divisor_written_at_once_lose_neither(pg_session, clock, first):
    """Б9.9.  Hand: the owner (two tabs) chooses ``held`` and sets the divisor 10 from November at the same moment.  Both writers had read the row of the centre before either wrote (the order is
    made by a delay: ``first`` writes at once, the other 0.6 s later).  Result in both orders: the basis ``held`` is in force for November AND the divisor of November is 10 - no write is lost.
    The writer of the basis already takes the row afresh (``populate_existing``); the writer of the divisor does not: when it is SECOND the first write is lost (the order ``basis`` first)."""
    w, g, people, members = build(pg_session, clock, payers=range(8))
    delays = {"basis": 0.0 if first == "basis" else 0.6, "divisor": 0.0 if first == "divisor" else 0.6}
    out = run_parallel(w, _settings_writer(w, "basis", delays["basis"]), _settings_writer(w, "divisor", delays["divisor"]))
    assert [err for _, err in out] == [None, None], out
    pg_session.expire_all()
    service = PayrollService(pg_session)
    assert (service.basis_at(str(w.org.id), date(2026, 11, 1)), service.divisor_at(str(w.org.id), date(2026, 11, 1))) == ("held", 10)
