"""MONEY-ISSUED measurements (the facts of the code 3b532d9 that the theory ``MONEY_ISSUED_THEORY.md`` talks about), through the routes of the product (PostgreSQL).

EVERY test below PINS A FACT of the present code (green on e7143fb); the name and the docstring say «факт 3b532d9, по теории должно стать …».  Where the fact differs from the theory both numbers are written down.
Nothing in ``src/`` is touched.  Every measurement prints a line ``FACT <name> {...}`` and appends it to ``facts.jsonl`` in the folder of the task (the numbers: coverage / paid, charged, debt, advance, refundable,
the excess of the judge (``bl.outflows_over_limit`` of the plain world and of the world the watch reads), the floor of a pause (``bl._pause_floor``), the code of the answer, the block, the journal).

World (hand-counted, LESSONS 137, 144): «Общий месяц» from the 1st, 800 000 a month, Mon + Wed 10:00, November 2026: Mon 2 9 16 23 30, Wed 4 11 18 25 = 9 lessons.  Entering Thu 12.11: 16 18 23 25 30 = 5 of 9
= 444 444 -> 444 000; three lessons (23, 25, 30) = 267 000; two (16, 18) = 178 000; one = 89 000 (800 000 / 9 = 88 889 -> 89 000 is the deduction of a lesson cancelled by the centre).
"""
import json
import os
from datetime import date

import pytest

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from src.auth import recalc_issued as ri
from src.models.auth import OrgMoneyAudit
from tests.money1b_helpers import account
from tests.pg_world import make_client, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, needs_pg, pay, put_pause, refund  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_algo72_b3_pause_refund_chain_pg import code
from tests.test_algo72_b6_issued_rule_pg import cancel_future, centre_recalc, payment_id, restore_lesson, void_payment
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]
D = date
OUT = "/Users/arslan/Desktop/ALGO/artifacts/money1-stage/.cache/tailsb7/facts.jsonl"


# ----------------------------------------------------------------------------------------------------------------- the instruments
def snap(w, m, day):
    """The numbers of one participation on ``day`` read by the REAL loader: the ledger, the floor of the pauses, the free money (coverage - charged - floor), the excess of the judge in the plain world and in the world the watch reads."""
    w.db.expire_all()
    loader = ls.LedgerLoader(w.db, str(w.org.id), day)
    loader.load_facts([m.id])
    inp = loader.build_input(m.id)
    led = bl.run_ledger(inp)
    floor = 0          # Д-1: ``_pause_floor`` is gone - the free money is the field of the account of waiting
    cover = led.paid - led.refunded + led.transferred_in - led.transferred_out + led.recalculated + led.written_off
    watch = ri.worlds_of(w.db, w.org.id, [m.id], transfers=True)[str(m.id)]
    return {"day": day.isoformat(), "paid": led.paid, "refunded": led.refunded, "recalc": led.recalculated, "wroff": led.written_off, "cover": cover, "charged": led.charged, "debt": led.debt, "advance": led.advance,
            "refundable": led.refundable, "floor": floor, "free": led.free, "over": sum(x.over for x in bl.outflows_over_limit(inp)), "over_watch": sum(x.over for x in bl.outflows_over_limit(watch.inp))}


def rec(name, **kv):
    line = json.dumps({"name": name, **kv}, ensure_ascii=False, default=str)
    print("FACT", line)
    try:
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def lines_of(w):
    w.db.expire_all()
    return sorted((r.action, (r.details or {}).get("total")) for r in w.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == w.org.id).all() if r.action.startswith(("debt_", "recalc_")))


def answer(r):
    """The answer of a route in short: the status, the code, the block of confirmation (total / now / later)."""
    body = r.json() if r.content else {}
    detail = body.get("detail") if isinstance(body, dict) else None
    issued = (detail.get("issued") if isinstance(detail, dict) else None) or (body.get("issued") if isinstance(body, dict) else None)
    return {"status": r.status_code, "code": code(r) if isinstance(detail, (dict, str)) else None,
            "block": None if not issued else {"total": issued.get("total"), "now": issued.get("totalNow"), "later": issued.get("totalLater")}}


def refund_on(w, m, amount, on, *, dry=False, expected=None):
    body = {"amount": amount, "method": "cash", "reason": "ученик не придёт", "effective_on": on.isoformat(), **({"expected_refundable": expected} if expected is not None else {})}
    return owner(w).post(f"{API}/org/memberships/{m.id}/refunds", params={"dry_run": "true"} if dry else {}, json=body)


def allowed_on(w, m, on):
    """The sum the product allows for a refund DATED ``on`` (the window: a refund of a huge sum is refused with the number of «можно вернуть»)."""
    r = refund_on(w, m, 10_000_000, on, dry=True)
    assert r.status_code == 422, r.text
    return r.json()["detail"]["refundable"]


# ----------------------------------------------------------------------------------------------------------------- М1
def test_m1_fact_3b532d9_cancel_ahead_refund_same_day_judge_sees_excess_89_000_theory_89_000(world, fixed_today):
    """М1 (Г, cancel AHEAD).  The deduction for the lessons the centre cancelled is on.  444 000 paid 12.11; 20.11 the centre cancels the lesson 23.11 («по вине центра»): the deduction 800 000 / 9 -> 89 000 (the lesson
    stands in a period that has begun).  Cover 444 000 + 89 000 = 533 000, charged 444 000: refundable 89 000; the refund 89 000 on 20.11 is LEGAL.  The judge of 20.11 drops the cancellation of the day AFTER 20.11
    (23 > 20): its limit is 0 -> excess 89 000 at once (the theory: 89 000).  Then the return of the lesson 23.11 into the schedule: the block, how much."""
    g = centre(world, fixed_today)
    centre_recalc(world)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    fixed_today(D(2026, 11, 20))
    cancel_future(world, g, "2026-11-23")
    before = snap(world, m, D(2026, 11, 20))
    refund(world, m, 89_000, expected=89_000, expect=201)
    after = snap(world, m, D(2026, 11, 20))
    probe = answer(restore_lesson(world, g, "2026-11-23", dry=True))
    write = answer(restore_lesson(world, g, "2026-11-23"))
    assert (before["refundable"], before["over"], after["over"], after["over_watch"]) == (89_000, 0, 89_000, 89_000)          # the theory: 89 000 - the same
    assert probe == {"status": 200, "code": None, "block": {"total": 89_000, "now": None, "later": None}} and (write["status"], write["code"]) == (409, "RECALC_DEBTS_REQUIRED") and lines_of(world) == []
    rec("M1", before=before, after=after, restore_probe=probe, restore_write=write, journal=lines_of(world), after_restore=snap(world, m, D(2026, 11, 20)))


# ----------------------------------------------------------------------------------------------------------------- М2
def test_m2_fact_3b532d9_refund_dated_back_the_product_allows_266_000_judge_sees_excess_266_000_theory_266_000(world, fixed_today):
    """М2 (Г, BACKDATED).  444 000 paid 12.11, 800 000 paid 24.11 (the family pays the next month early); 25.11 the owner enters a refund DATED 20.11.  The product (``refund_limit``: the stay is cut on 20.11 = 2 lessons 16, 18
    = 178 000) allows 444 000 - 178 000 = 266 000; the judge of 20.11 keeps the stay open (5 lessons 444 000, the money of 24.11 is not there yet): its limit 0 -> excess 266 000 (the theory: 266 000).  Then the cancellation
    of the payment 800 000: a block or a silence, the debt."""
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    fixed_today(D(2026, 11, 24))
    pay(world, m, 800_000, D(2026, 11, 24))
    fixed_today(D(2026, 11, 25))
    allowed = allowed_on(world, m, D(2026, 11, 20))
    before = snap(world, m, D(2026, 11, 25))
    r = refund_on(world, m, allowed, D(2026, 11, 20))          # no ``expected_refundable``: the window of a dated refund compares it with TODAY's number (800 000), not with the dated one (measured: 409 «сумма изменилась»)
    assert r.status_code == 201, r.text
    after = snap(world, m, D(2026, 11, 25))
    pid = payment_id(world, m, 800_000)
    probe = answer(void_payment(world, pid, dry=True))
    write = answer(void_payment(world, pid))
    done = None
    if write["status"] == 409 and write["block"]:
        done = answer(void_payment(world, pid, confirm=[{"membershipId": str(m.id), "debt": write["block"]["total"]}]))
    assert (allowed, r.status_code, before["refundable"], after["over"], after["over_watch"]) == (266_000, 201, 800_000, 266_000, 266_000)          # the theory: 266 000 - the same
    assert probe["block"] is None and write == {"status": 200, "code": None, "block": None} and done is None and lines_of(world) == []          # the cancellation of the payment 800 000: SILENT
    assert snap(world, m, D(2026, 11, 25))["debt"] == 266_000          # the debt 266 000 without a block and without a line
    rec("M2", allowed=allowed, refund_status=r.status_code, before=before, after=after, void_probe=probe, void_write=write, void_confirmed=done, journal=lines_of(world), after_void=snap(world, m, D(2026, 11, 25)))


# ----------------------------------------------------------------------------------------------------------------- М3
def _makeup_world(w, fixed_today, today):
    g = centre(w, fixed_today)
    centre_recalc(w)
    s = enrol(w, fixed_today, g)
    m = membership(w, s, g)
    pay(w, m, 444_000, D(2026, 11, 12))
    fixed_today(D(2026, 11, 20))
    cancel_future(w, g, "2026-11-23")
    fixed_today(D(2026, 11, 24))
    refund(w, m, 89_000, expected=89_000, expect=201)
    fixed_today(today)
    return g, s, m


def _makeup(w, g, who, day):
    body = {"groupId": str(g.id), "lessonDate": day, "startTime": "14:00", "endTime": "15:30", "purpose": "makeup", "madeUpLessonId": "mon", "madeUpDate": "2026-11-23"}
    return who.post(f"{API}/org/schedule/occurrences", json=body)


@pytest.mark.parametrize("who", ["teacher", "admin_no_money"])
@pytest.mark.parametrize("today, day", [(D(2026, 11, 26), "2026-11-28"), (D(2026, 12, 2), "2026-12-04")], ids=["26.11", "02.12"])
def test_m3_fact_3b532d9_makeup_lifts_the_deduction_that_was_refunded_no_gate(world, fixed_today, who, today, day):
    """М3 (Д, makeup).  The lesson 23.11 is cancelled by the centre with the deduction 89 000 (20.11), the refund 89 000 on 24.11 (legal: the judge of 24.11 sees the cancellation, 23 <= 24), then a makeup of the lesson
    23.11 is created by the TEACHER of the group / an administrator without the right of the money: the deduction goes -> debt +89 000, the excess +89 000, and there is no gate (theory: the same numbers, plus a
    confirmation/refusal-without-sums that does not exist yet).  Two days: 26.11 (December has not begun) and 02.12 (December is in the books: the debt of December 800 000 is there before and after - the delta is the number)."""
    g, s, m = _makeup_world(world, fixed_today, today)
    before = snap(world, m, today)
    jb = lines_of(world)
    client = make_client(world, user=world.teacher if who == "teacher" else world.admin)
    r = _makeup(world, g, client, day)
    after = snap(world, m, today)
    assert (after["debt"] - before["debt"], after["over"] - before["over"], r.status_code, lines_of(world)) == (89_000, 89_000, 201, jb)          # no gate, no journal (the theory: the same, the gate to come)
    rec("M3", who=who, today=today, makeup_day=day, before=before, after=after, answer=answer(r), text=r.text[:200], debt_delta=after["debt"] - before["debt"], over_delta=after["over"] - before["over"], journal_before=jb, journal_after=lines_of(world))


# ----------------------------------------------------------------------------------------------------------------- М4
def _revise_wed_to_fri(w, client):
    return client.put(f"{API}/org/schedule/lessons/wed/recurrence", json={"effectiveFrom": "2026-11-26", "dayOfWeek": 5, "reason": "Перенос дня"})


def test_m4_fact_3b532d9_wed_to_fri_after_a_refund_grows_the_charge_444_to_533_no_gate(world, fixed_today):
    """М4 (Д, schedule).  444 000 + 800 000 (December) paid 12.11, the refund 800 000 on 13.11 (legal: 1 244 000 - 444 000); 14.11 the TEACHER moves Wed -> Fri from 26.11 (Mon 16 23 30, Wed 18 25, Fri 27 = six real
    lessons of the stay, the denominator is frozen at 9): charged 800 000 x 6 / 9 = 533 333 -> 533 000 (theory: 444 000 -> 533 000), the debt 89 000 and the excess 89 000 at once, no gate."""
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    pay(world, m, 800_000, D(2026, 11, 12))
    fixed_today(D(2026, 11, 13))
    refund(world, m, 800_000, expected=800_000, expect=201)
    fixed_today(D(2026, 11, 14))
    before = snap(world, m, D(2026, 11, 14))
    r = _revise_wed_to_fri(world, make_client(world, user=world.teacher))
    after4 = snap(world, m, D(2026, 11, 14))
    assert (before["charged"], after4["charged"], after4["debt"], after4["over"], r.status_code, lines_of(world)) == (444_000, 533_000, 89_000, 89_000, 200, [])          # 444 000 -> 533 000: the same as the theory
    rec("M4a", before=before, after=snap(world, m, D(2026, 11, 14)), answer=answer(r), text=r.text[:200], journal=lines_of(world), at_27=snap(world, m, D(2026, 11, 27)))


def test_m4_fact_3b532d9_wed_to_fri_student_without_refunds_and_the_full_month_student(world, fixed_today):
    """М4 (separately).  A student WITHOUT refunds and without the December payment (444 000 paid, entered 12.11): does the 89 000 debt appear at the change Wed -> Fri from 26.11?  And the student who studied the WHOLE month
    (entered 02.11, 800 000 paid, all 9 lessons + the Friday 27.11 = ten real lessons against the frozen nine)."""
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    s2 = enrol(world, fixed_today, g, name="Борис", day=D(2026, 11, 2))
    m2 = membership(world, s2, g)
    pay(world, m2, 800_000, D(2026, 11, 2))
    fixed_today(D(2026, 11, 14))
    before, before2 = snap(world, m, D(2026, 11, 14)), snap(world, m2, D(2026, 11, 14))
    r = _revise_wed_to_fri(world, make_client(world, user=world.teacher))
    n2, w2 = snap(world, m, D(2026, 11, 14)), snap(world, m2, D(2026, 11, 14))
    assert (before["charged"], n2["charged"], n2["debt"], n2["over"]) == (444_000, 533_000, 89_000, 0)          # a student WITHOUT refunds gets the debt 89 000 too (a fact, not a defect of the issued money: the excess is 0)
    assert (before2["charged"], w2["charged"], w2["debt"]) == (800_000, 800_000, 0)          # the whole-month student: the charge stays 800 000 (the full cell is never above the price)
    rec("M4b", answer=answer(r), no_refund_before=before, no_refund_after=snap(world, m, D(2026, 11, 14)), no_refund_at_27=snap(world, m, D(2026, 11, 27)),
        whole_month_before=before2, whole_month_after=snap(world, m2, D(2026, 11, 14)), whole_month_at_27=snap(world, m2, D(2026, 11, 27)))


# ----------------------------------------------------------------------------------------------------------------- М5
def _five_base(w, fixed_today, *, recalc=False, personal=False, paid=444_000, pauses=(("2026-11-12", "2026-11-20"),), group_price=None):
    g = centre(w, fixed_today, personal=personal)
    if recalc:
        centre_recalc(w)
    if group_price:
        from tests.pg_world import give_group_price

        give_group_price(w.db, g, None)
        give_group_price(w.db, g, group_price, valid_from=D(2026, 10, 1))
        w.db.commit()
    s = enrol(w, fixed_today, g)
    m = membership(w, s, g)
    pay(w, m, paid, D(2026, 11, 12))
    for first, last in pauses:
        put_pause(w, m, first, last)
    return g, s, m


def _w5_none(w, ft):
    return _five_base(w, ft)


def _w5_cancel(w, ft):
    g, s, m = _five_base(w, ft, recalc=True)
    cancel_future(w, g, "2026-11-23")
    return g, s, m


def _w5_price_planned(w, ft):
    g, s, m = _five_base(w, ft)
    r = owner(w).put(f"{API}/org/groups/{g.id}/price", json={"amount": 900_000, "valid_from": "2026-11-21", "note": "Новая цена"})
    assert r.status_code == 200, r.text
    return g, s, m


def _w5_price_900(w, ft):
    return _five_base(w, ft, paid=500_000, group_price=900_000)


def _w5_two_pauses(w, ft):
    return _five_base(w, ft, pauses=(("2026-11-12", "2026-11-15"), ("2026-11-16", "2026-11-20")))


def _w5_personal(w, ft):
    return _five_base(w, ft, personal=True, paid=800_000)


def _opening(w, m, amount=100_000):
    from tests.test_algo72_b6_issued_rule_pg import opening

    r = opening(w, m, amount=amount)
    assert r.status_code == 200, r.text


def _w5_forgiven(w, ft):
    from tests.test_pay_tails_money_pg import forgive

    g, s, m = _five_base(w, ft)
    _opening(w, m, 500_000)          # an opening debt 500 000 against 444 000 of money: the debt 56 000 stands on 12.11 and the forgiveness USES itself on it
    forgive(w, s, g)
    return g, s, m


def _w5_opening(w, ft):
    g, s, m = _five_base(w, ft)
    _opening(w, m)
    return g, s, m


M5_WORLDS = {"a_none": _w5_none, "b_cancel_12_11_with_deduction": _w5_cancel, "c1_price_planned_21_11": _w5_price_planned, "c2_price_900_from_01_11": _w5_price_900, "d_two_pauses": _w5_two_pauses,
             "e_personal_period": _w5_personal, "f_forgiveness_used": _w5_forgiven, "g_opening_debt": _w5_opening}


@pytest.mark.parametrize("name", list(M5_WORLDS))
def test_m5_fact_3b532d9_continuity_of_the_free_money_over_the_end_of_a_pause(world, fixed_today, name):
    """М5 (С2).  The world «pause 12-20.11» (444 000 paid 12.11); the number ``cover - charged - floor`` the evening of 20.11 and the morning of 21.11 (the day the delayed period begins) with nobody doing anything.
    The theory: it does not change (С2), but for a lesson of the delayed period cancelled by the centre with a deduction: 177 000 -> 266 000 (the deduction is seen only from the first day of the period).  Every row prints both
    numbers and the jump."""
    g, s, m = M5_WORLDS[name](world, fixed_today)
    fixed_today(D(2026, 11, 20))
    a = snap(world, m, D(2026, 11, 20))
    fixed_today(D(2026, 11, 21))
    b = snap(world, m, D(2026, 11, 21))
    expected_jump = {"b_cancel_12_11_with_deduction": 89_000}.get(name, 0)
    assert b["free"] - a["free"] == expected_jump, (name, a["free"], b["free"])          # theory (С2): 0 everywhere; FACT 3b532d9: +89 000 for (б) only (177 000 -> 266 000)
    rec("M5", world=name, evening_20=a, morning_21=b, jump_free=b["free"] - a["free"], jump_refundable=b["refundable"] - a["refundable"])


# ----------------------------------------------------------------------------------------------------------------- М6
from collections import defaultdict  # noqa: E402
from datetime import timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from src.auth.payments_service import PaymentService  # noqa: E402
from tests.money1b_helpers import clock_at  # noqa: E402
from tests.single_read_world import build_world, centre_entries, mark_many, pairs_by_regime  # noqa: E402
from tests.test_algo72_b3_pause_refund_chain_pg import over_now  # noqa: E402
from tests.test_pay2_api_pg import settings_block  # noqa: E402

M6_SINGLE_READ = {
    # (regime, today, two lessons of А, variant): (refunds tried, accepted, accepted with an excess > 0) - the FACT of 3b532d9; the theory (С1): the last number is 0 everywhere
    ('cm', 12, True, 'back1'): (1, 1, 1),
    ('cm', 12, True, 'back5'): (1, 1, 1),
    ('cm', 12, True, 'second_earlier'): (3, 3, 1),
    ('cm', 12, True, 'today'): (2, 2, 0),
    ('cm', 12, True, 'twice'): (4, 4, 0),
    ('cm', 13, False, 'back1'): (5, 5, 0),
    ('cm', 13, False, 'back5'): (2, 2, 2),
    ('cm', 13, False, 'second_earlier'): (7, 7, 2),
    ('cm', 13, False, 'today'): (5, 5, 0),
    ('cm', 13, False, 'twice'): (10, 10, 0),
    ('cm', 16, False, 'back1'): (7, 7, 1),
    ('cm', 16, False, 'back5'): (3, 3, 1),
    ('cm', 16, False, 'second_earlier'): (14, 14, 1),
    ('cm', 16, False, 'today'): (7, 7, 0),
    ('cm', 16, False, 'twice'): (14, 14, 0),
    ('cm', 16, True, 'back1'): (3, 3, 1),
    ('cm', 16, True, 'back5'): (1, 1, 1),
    ('cm', 16, True, 'second_earlier'): (6, 6, 1),
    ('cm', 16, True, 'today'): (3, 3, 0),
    ('cm', 16, True, 'twice'): (6, 6, 0),
    ('cm2pk', 16, False, 'back1'): (4, 4, 0),
    ('cm2pk', 16, False, 'back5'): (1, 1, 0),
    ('cm2pk', 16, False, 'second_earlier'): (8, 8, 0),
    ('cm2pk', 16, False, 'today'): (4, 4, 0),
    ('cm2pk', 16, False, 'twice'): (8, 8, 0),
    ('cm2pk', 16, True, 'back1'): (7, 7, 0),
    ('cm2pk', 16, True, 'back5'): (4, 4, 0),
    ('cm2pk', 16, True, 'second_earlier'): (14, 14, 0),
    ('cm2pk', 16, True, 'today'): (7, 7, 0),
    ('cm2pk', 16, True, 'twice'): (14, 14, 0),
    ('pk', 12, False, 'back1'): (1, 1, 0),
    ('pk', 12, False, 'back5'): (1, 1, 0),
    ('pk', 12, False, 'second_earlier'): (4, 4, 0),
    ('pk', 12, False, 'today'): (3, 3, 0),
    ('pk', 12, False, 'twice'): (6, 6, 0),
    ('pk', 12, True, 'back1'): (3, 3, 0),
    ('pk', 12, True, 'back5'): (3, 3, 0),
    ('pk', 12, True, 'second_earlier'): (7, 7, 0),
    ('pk', 12, True, 'today'): (4, 4, 0),
    ('pk', 12, True, 'twice'): (8, 8, 0),
    ('pk', 13, False, 'back1'): (5, 5, 0),
    ('pk', 13, False, 'back5'): (2, 2, 0),
    ('pk', 13, False, 'second_earlier'): (7, 7, 0),
    ('pk', 13, False, 'today'): (5, 5, 0),
    ('pk', 13, False, 'twice'): (10, 10, 0),
    ('pk', 13, True, 'back1'): (3, 3, 0),
    ('pk', 13, True, 'back5'): (2, 2, 0),
    ('pk', 13, True, 'second_earlier'): (5, 5, 0),
    ('pk', 13, True, 'today'): (3, 3, 0),
    ('pk', 13, True, 'twice'): (6, 6, 0),
    ('pk', 16, False, 'back1'): (14, 14, 0),
    ('pk', 16, False, 'back5'): (6, 6, 0),
    ('pk', 16, False, 'second_earlier'): (28, 28, 0),
    ('pk', 16, False, 'today'): (14, 14, 0),
    ('pk', 16, False, 'twice'): (28, 28, 0),
    ('pk', 16, True, 'back1'): (18, 18, 0),
    ('pk', 16, True, 'back5'): (10, 10, 0),
    ('pk', 16, True, 'second_earlier'): (36, 36, 0),
    ('pk', 16, True, 'today'): (18, 18, 0),
    ('pk', 16, True, 'twice'): (36, 36, 0),
    ('pk2cm', 16, False, 'back1'): (18, 18, 2),
    ('pk2cm', 16, False, 'back5'): (7, 7, 0),
    ('pk2cm', 16, False, 'second_earlier'): (36, 36, 0),
    ('pk2cm', 16, False, 'today'): (18, 18, 0),
    ('pk2cm', 16, False, 'twice'): (36, 36, 0),
    ('pk2cm', 16, True, 'back1'): (20, 20, 2),
    ('pk2cm', 16, True, 'back5'): (11, 11, 0),
    ('pk2cm', 16, True, 'second_earlier'): (40, 40, 0),
    ('pk2cm', 16, True, 'today'): (20, 20, 0),
    ('pk2cm', 16, True, 'twice'): (40, 40, 0),
    ('pp', 12, False, 'back1'): (1, 1, 1),
    ('pp', 12, False, 'back5'): (1, 1, 1),
    ('pp', 12, False, 'second_earlier'): (2, 2, 1),
    ('pp', 12, False, 'today'): (1, 1, 0),
    ('pp', 12, False, 'twice'): (2, 2, 0),
    ('pp', 12, True, 'back1'): (2, 2, 2),
    ('pp', 12, True, 'back5'): (2, 2, 2),
    ('pp', 12, True, 'second_earlier'): (4, 4, 2),
    ('pp', 12, True, 'today'): (2, 2, 0),
    ('pp', 12, True, 'twice'): (4, 4, 0),
    ('pp', 13, True, 'back1'): (1, 1, 0),
    ('pp', 13, True, 'back5'): (1, 1, 1),
    ('pp', 13, True, 'second_earlier'): (2, 2, 1),
    ('pp', 13, True, 'today'): (1, 1, 0),
    ('pp', 13, True, 'twice'): (2, 2, 0),
    ('pp', 16, False, 'back1'): (2, 2, 0),
    ('pp', 16, False, 'back5'): (1, 1, 1),
    ('pp', 16, False, 'second_earlier'): (4, 4, 0),
    ('pp', 16, False, 'today'): (2, 2, 0),
    ('pp', 16, False, 'twice'): (4, 4, 0),
    ('pp', 16, True, 'back1'): (2, 2, 1),
    ('pp', 16, True, 'back5'): (1, 1, 1),
    ('pp', 16, True, 'second_earlier'): (4, 4, 1),
    ('pp', 16, True, 'today'): (2, 2, 0),
    ('pp', 16, True, 'twice'): (4, 4, 0),
}
VARIANTS = ("today", "back1", "back5", "twice", "second_earlier")


def over_pair(w, mid, day):
    """The excess of the judge right after a write: (the plain world, the world the watch reads)."""
    w.db.expire_all()
    loader = ls.LedgerLoader(w.db, str(w.org.id), day)
    loader.load_facts([mid])
    inp = loader.build_input(mid)
    watch = ri.worlds_of(w.db, w.org.id, [mid], transfers=True)[str(mid)]
    return sum(x.over for x in bl.outflows_over_limit(inp)), sum(x.over for x in bl.outflows_over_limit(watch.inp))


def run_variant(w, mid, day, variant):
    """The refunds of one participation of one variant, each ACCEPTED one measured at once.  Returns [{kind, amount, on, status, over, over_watch}]."""
    ref = SimpleNamespace(id=mid)
    out = []

    def one(kind, amount, on):
        r = refund_on(w, ref, amount, on)
        row = {"kind": kind, "amount": amount, "on": on.isoformat(), "status": r.status_code}
        if r.status_code == 201:
            row["over"], row["over_watch"] = over_pair(w, mid, day)
        out.append(row)
        return r.status_code == 201

    def allowed(on):
        r = refund_on(w, ref, 10_000_000, on, dry=True)
        return r.json()["detail"]["refundable"] if r.status_code == 422 else 0

    if variant == "today":
        a = allowed(day)
        a and one(variant, a, day)
    elif variant in ("back1", "back5"):
        on = day - timedelta(days=1 if variant == "back1" else 5)
        a = allowed(on)
        a and one(variant, a, on)
    elif variant in ("twice", "second_earlier"):
        a = allowed(day)
        half = (a // 2) // 1000 * 1000
        if half and one(variant + "#1", half, day):
            on2 = day if variant == "twice" else day - timedelta(days=3)
            b = allowed(on2)
            b and one(variant + "#2", b, on2)
    return out


def table(name, **head):
    return head


@pytest.mark.slow
@pytest.mark.time_limit(1500)
@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("key", sorted({(c.regime, c.today, c.a2) for c in pairs_by_regime()}), ids=lambda k: f"{k[0]}-d{k[1]}-{'two' if k[2] else 'one'}")
def test_m6_fact_3b532d9_single_read_worlds_excess_right_after_every_accepted_refund(world, fixed_today, key, variant):
    """М6 (С1) over the worlds of ``single_read_world``: every participation the centre lists with «можно вернуть» > 0 gets the refund of the variant (today / backdated 1 and 5 days / two in a row / the second one dated 3 days
    EARLIER); the product accepts or refuses it; for each ACCEPTED refund the excess of the judge is read at once.  The theory: 0 everywhere (С1) - the fact is whatever it is, each number is recorded."""
    regime, today, _a2 = key
    cells = [c for c in pairs_by_regime() if (c.regime, c.today, c.a2) == key]
    built = build_world(world, fixed_today, cells, today=today, regime=regime)
    ref = centre_entries(PaymentService(world.db), str(world.org.id), built.today)
    rows = []
    for mid, entry in sorted(ref.items(), key=lambda kv: str(kv[0])):
        if entry.ledger.refundable > 0:
            rows += [dict(row, mid=str(mid)) for row in run_variant(world, mid, built.today, variant)]
    accepted = [r for r in rows if r["status"] == 201]
    assert (len(rows), len(accepted), len([r for r in accepted if r["over"] > 0 or r["over_watch"] > 0])) == M6_SINGLE_READ[(*key, variant)], M6_SINGLE_READ[(*key, variant)]
    rec("M6", source="single_read", key=list(key), variant=variant, tried=len(rows), accepted=len(accepted), over_gt0=[r for r in accepted if r["over"] > 0 or r["over_watch"] > 0])


# ---- the own worlds: the three regimes, one participation
def _own(w, fixed_today, regime):
    """The three regimes, one participation, «today» 19.11.  cm: 444 000 + 300 000 paid 12.11 (charged 444 000, refundable 300 000).  pp: 1 100 000 paid 12.11 (the personal period 800 000, refundable 300 000).
    pk (packages of 8 lessons): 800 000 paid, the lessons 16.11 and 18.11 held (two of eight are spent: 200 000), refundable 600 000."""
    g = centre(w, fixed_today, personal=(regime == "pp"))
    if regime == "pk":
        settings_block(w, period_mode="lessons", lessons_per_payment=8)
    s = enrol(w, fixed_today, g)
    m = membership(w, s, g)
    if regime == "cm":
        pay(w, m, 744_000, D(2026, 11, 12))
    elif regime == "pp":
        pay(w, m, 1_100_000, D(2026, 11, 12))
    else:
        pay(w, m, 800_000, D(2026, 11, 12))
        for day, lesson in ((D(2026, 11, 16), "mon"), (D(2026, 11, 18), "wed")):
            fixed_today(day)
            mark_many(w, g, {s: "present"}, day, lesson, "12:00")
    fixed_today(D(2026, 11, 19))
    return g, s, m


def _leave(w, g, s, m, day, fixed_today):
    fixed_today(day)
    with clock_at("09:00"):
        r = owner(w).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={"settle": [{"membership_id": str(m.id), "action": "keep"}]})
    assert r.status_code == 200, r.text
    fixed_today(D(2026, 11, 19))


@pytest.mark.slow
@pytest.mark.parametrize("variant", VARIANTS + ("leave_day", "before_leave"))
@pytest.mark.parametrize("regime", ["cm", "pp", "pk"])
def test_m6_fact_3b532d9_own_worlds_excess_right_after_every_accepted_refund(world, fixed_today, regime, variant):
    """М6 (С1), own worlds: the month, the personal period, the packages; the variants of the single-read table plus ``leave_day`` (the student leaves 17.11 keeping the advance, the refund is DATED the day of the leaving)
    and ``before_leave`` (the refund dated 15.11, before the leaving)."""
    g, s, m = _own(world, fixed_today, regime)
    day = D(2026, 11, 19)
    if variant in ("leave_day", "before_leave"):
        _leave(world, g, s, m, D(2026, 11, 17), fixed_today)
        mids = [m.id]
        a_on = D(2026, 11, 17) if variant == "leave_day" else D(2026, 11, 15)
        a = allowed_on(world, m, a_on) if refund_on(world, m, 10_000_000, a_on, dry=True).status_code == 422 else 0
        rows = []
        if a:
            r = refund_on(world, m, a, a_on)
            row = {"kind": variant, "amount": a, "on": a_on.isoformat(), "status": r.status_code}
            if r.status_code == 201:
                row["over"], row["over_watch"] = over_pair(world, m.id, day)
            rows.append(row)
    else:
        rows = run_variant(world, m.id, day, variant)
    accepted = [r for r in rows if r["status"] == 201]
    bad = {r["kind"]: r["over"] for r in accepted if r["over"] > 0 or r["over_watch"] > 0}
    assert bad == ({"before_leave": {"cm": 355_000, "pp": 700_000}[regime]} if variant == "before_leave" and regime != "pk" else {}), bad          # FACT: only the refund DATED BEFORE the leaving has an excess (the judge opens the stay again); the theory (С1): 0
    rec("M6", source="own", regime=regime, variant=variant, rows=rows, tried=len(rows), accepted=len(accepted), over_gt0=[r for r in accepted if r["over"] > 0 or r["over_watch"] > 0])


# ----------------------------------------------------------------------------------------------------------------- М10 (the question of the owner: «пауза, потом уход - вернём все деньги?»)
def _m10_leave(w, g, s, m, day, fixed_today):
    """The leaving the way the window does it: the preview says ``money``; the leaving sends the action «refund» with the numbers shown (nothing to return: «keep»).  Returns the record of the cell."""
    fixed_today(day)
    base = f"{API}/org/groups/{g.id}/students/{s.id}"
    with clock_at("12:30"):
        money = owner(w).get(f"{base}/leave-preview").json()["memberships"][0]["money"]
        item = ({"membership_id": str(m.id), "action": "refund", "method": "cash", "expected_refundable": money["refundable"], "expected_advance": money["advance"]} if money["refundable"] > 0
                else {"membership_id": str(m.id), "action": "keep"})
        r = owner(w).post(f"{base}/leave", json={"settle": [item]})
    after = snap(w, m, day)
    return {"preview": {k: money.get(k) for k in ("refundable", "advance", "debt", "unpaid") if k in money}, "status": r.status_code, "code": code(r) if r.status_code != 200 else None, "text": r.text[:160] if r.status_code != 200 else None,
            "debt_after": after["debt"], "advance_after": after["advance"], "refunded_total": after["refunded"], "over_after": after["over"], "over_watch_after": after["over_watch"]}


def _m10_world(w, ft, cell):
    g = centre(w, ft)
    s = enrol(w, ft, g)
    m = membership(w, s, g)
    pay(w, m, 444_000, D(2026, 11, 12))
    if cell == "e":
        pay(w, m, 800_000, D(2026, 11, 12))
    if cell in ("a", "b", "d", "e"):
        put_pause(w, m, "2026-11-12", "2026-11-20")
    if cell == "b":
        ft(D(2026, 11, 13))
        refund(w, m, 177_000, expected=177_000, expect=201)
    if cell in ("c", "g"):
        put_pause(w, m, "2026-11-20", "2026-11-30")
        for day, lesson in ((D(2026, 11, 16), "mon"), (D(2026, 11, 18), "wed")):
            ft(day)
            mark_many(w, g, {s: "present"}, day, lesson, "12:00")
        if cell == "g":
            ft(D(2026, 11, 20))
            a = allowed_on(w, m, D(2026, 11, 20))
            rec("M10_g_allowed", allowed_on_20_11=a)
            refund(w, m, a, expect=201)
    if cell == "d":
        ft(D(2026, 11, 23))
        mark_many(w, g, {s: "present"}, D(2026, 11, 23), "mon", "12:00")
    return g, s, m


@pytest.mark.parametrize("cell, leave_day, expect", [
    ("a", D(2026, 11, 17), "444 000"), ("b", D(2026, 11, 17), "267 000, debt 0"), ("c", D(2026, 11, 24), "266 000"), ("g", D(2026, 11, 24), "0, debt 0"),
    ("d", D(2026, 11, 24), "355 000"), ("e", D(2026, 11, 17), "1 244 000")], ids=["a", "b", "v", "g", "d", "e"])
def test_m10_fact_3b532d9_leaving_during_or_after_a_pause_the_refund_of_the_leaving(world, fixed_today, cell, leave_day, expect):
    """М10.  A leaving WITH a refund of the advance.  (а) pause 12-20, leaving 17.11 -> 444 000; (б) + 177 000 returned 13.11 -> 267 000, debt 0; (в) lessons 16 18 held, pause 20-30, leaving 24.11 -> 444 000 - 178 000 = 266 000;
    (г) (в) + 266 000 returned 20.11 -> 0; (д) pause 12-20 over, the lesson 23.11 held, leaving 24.11 -> 444 000 - 89 000 = 355 000; (е) (а) + 800 000 of December -> 1 244 000.  The numbers of the fact are in ``facts.jsonl``."""
    g, s, m = _m10_world(world, fixed_today, cell)
    got = _m10_leave(world, g, s, m, leave_day, fixed_today)
    # FACT 3b532d9 = the expectation of the owner's question in (а) (в) (д) (е) and the theory in (б) (г); the only difference: the excess of the judge AFTER a leaving that follows a refund on a pause (б 89 000, г 178 000: the known false excess, Г14-3)
    want = {"a": (444_000, 0, 0), "b": (267_000, 0, 89_000), "c": (266_000, 0, 0), "g": (0, 0, 178_000), "d": (355_000, 0, 0), "e": (1_244_000, 0, 0)}[cell]
    assert (got["preview"]["refundable"], got["debt_after"], got["over_after"]) == want and got["status"] == 200 and got["advance_after"] == 0, got
    rec("M10", cell=cell, leave_day=leave_day, expectation=expect, **got)


# ----------------------------------------------------------------------------------------------------------------- М7
M7_CHANGES = {"period_mode_lessons": {"period_mode": "lessons"}, "billing_day_15": {"billing_day": 15}, "lessons_per_payment_4": {"lessons_per_payment": 4}, "recalc_off": {"centre_cancel_recalc": False}}


@pytest.mark.parametrize("change_day", [D(2026, 11, 12), D(2026, 11, 13)], ids=["same_day", "next_day"])
@pytest.mark.parametrize("name", list(M7_CHANGES))
def test_m7_fact_3b532d9_owner_changes_a_setting_on_the_day_of_the_refund(world, fixed_today, name, change_day):
    """М7 (предел 2).  The world of the honest refund: the deduction is on, 744 000 paid, the lesson 23.11 cancelled in advance (deduction 89 000), the refund 389 000 on 12.11 (the product says so).  The owner changes ONE setting the
    same day (12.11) or the next (13.11); the numbers «можно вернуть» / the excess of the judge before and after.  The theory says (§7.2): it acts from the next period; the effect on the refund of the same day is [не доказано]."""
    g = centre(world, fixed_today)
    centre_recalc(world)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 744_000, D(2026, 11, 12))
    cancel_future(world, g, "2026-11-23")
    refund(world, m, 389_000, expected=389_000, expect=201)
    before = snap(world, m, D(2026, 11, 12))
    fixed_today(change_day)
    mid = snap(world, m, change_day)
    r = owner(world).put(f"{API}/org/settings/payments", json=M7_CHANGES[name])
    after = snap(world, m, change_day)
    assert r.status_code == 200 and (after["refundable"], after["over"], after["over_watch"], after["charged"]) == (mid["refundable"], mid["over"], mid["over_watch"], mid["charged"])          # nothing moves for the refund made today
    rec("M7", setting=name, change_day=change_day, status=r.status_code, text=r.text[:120] if r.status_code != 200 else None, before=before, same_day_before_change=mid, after=after,
        d_refundable=after["refundable"] - mid["refundable"], d_over=after["over"] - mid["over"], d_over_watch=after["over_watch"] - mid["over_watch"], d_charged=after["charged"] - mid["charged"])


# ----------------------------------------------------------------------------------------------------------------- М8
def _due_of(w, m, day):
    w.db.expire_all()
    loader = PaymentService(w.db)._loader(str(w.org.id), day)
    (entry,) = loader.run([m.id])
    due = loader.classify(entry.ledger, entry.student.id, m.id)
    return {"day": day.isoformat(), "debt": entry.ledger.debt, "name": due.name, "overdue_days": due.overdue_days, "due_until": due.due_until,
            "parts": [{"kind": p.kind, "unpaid": p.unpaid, "name": p.name, "overdue": p.overdue_days, "term": p.term, "confirmed_on": p.confirmed_on} for p in due.parts]}


@pytest.mark.parametrize("day", [D(2026, 12, 1), D(2026, 12, 3), D(2026, 12, 7)], ids=["01.12", "03.12", "07.12"])
def test_m8_fact_3b532d9_term_of_a_debt_confirmed_13_11_and_of_the_debt_of_the_new_period(world, fixed_today, day):
    """М8 (П6).  444 000 + 300 000 paid, the refund 300 000 (12.11); 13.11 the payment 300 000 is cancelled and the debt 300 000 CONFIRMED (the line of the journal dated 13.11).  Then December begins (01.12: a new period of
    800 000, unpaid).  The theory: the term of the confirmed 300 000 is ``term_day(13.11)`` = 18.11 -> on 01.12 it is «просрочен» at once, and it takes its sum from the NEWEST period (December), so the debt of the NEW period
    looks overdue too (the right term: the later of the own term of the part (06.12) and the term from the day of the line).  The parts, their names and the days overdue are printed."""
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    pay(world, m, 300_000, D(2026, 11, 12))
    refund(world, m, 300_000, expected=300_000, expect=201)
    fixed_today(D(2026, 11, 13))
    pid = payment_id(world, m, 300_000)
    probe = void_payment(world, pid, dry=True)
    block = probe.json().get("issued")
    r = void_payment(world, pid, confirm=[{"membershipId": d["membershipId"], "debt": d["debt"]} for d in block["debts"]]) if block else void_payment(world, pid)
    fixed_today(day)
    due = _due_of(world, m, day)
    confirmed = [p for p in due["parts"] if p["confirmed_on"]]
    assert r.status_code == 200 and lines_of(world) == [("debt_confirmed_after_correction", 300_000)] and len(confirmed) == 1 and confirmed[0]["unpaid"] == 300_000 and confirmed[0]["name"] == "debt" and confirmed[0]["term"].isoformat() == "2026-11-17"
    assert sum(p["unpaid"] for p in due["parts"] if p["name"] == "debt" and p["overdue"] > 0) >= 600_000          # 300 000 of November (term 20.11) + 300 000 CONFIRMED, taken from the newest period (December): the theory is right, December keeps 500 000 «к оплате до 05.12»
    rec("M8", day=day, void_probe=answer(probe), void_status=r.status_code, journal=lines_of(world), due=_due_of(world, m, day), nov_only=_due_of(world, m, D(2026, 11, 30)))


# ----------------------------------------------------------------------------------------------------------------- М9
@pytest.mark.slow
@pytest.mark.time_limit(900)
@pytest.mark.parametrize("pause", [("2026-11-12", "2026-11-13"), ("2026-11-17", "2026-11-18")], ids=["covers_D", "after_16_11"])
def test_m9_fact_3b532d9_pause_in_group_b_after_the_refund_in_group_a(world, fixed_today, pause):
    """М9 (ALGO-84).  The world of ``single_read_world`` (the common month): a student of Б (Tue + Thu) leaves Б on D=12.11 and is added to А (Mon + Thu), pays 600 000 in А; on 16.11 he is added back to Б.  The owner refunds
    what the product allows in А (the refund is HANDED OUT), then puts a pause in Б (over D = 12-13.11, or ahead 17-18.11): the account of А before / after, the excess of the judge in А, the answer of the product to the pause (the
    probe and the write: a block or a silence).  The theory (ALGO-84): a pause of Б may move the charge of А above the money handed out and nothing asks."""
    from tests.single_read_world import Cell, membership_id_of, valid

    c = Cell(regime="cm", link="manual", mark="absent", bst="active", a_money="paid", pause="none", today=16)
    assert valid(c)
    built = build_world(world, fixed_today, [c], today=16, regime="cm")
    (p,) = built.people
    mid_a = membership_id_of(built, p, built.a)
    mid_b = membership_id_of(built, p, p.group_b)
    day = built.today
    ref_a = SimpleNamespace(id=mid_a)
    start = snap(world, ref_a, day)
    a = start["refundable"]
    r = refund_on(world, ref_a, a, day) if a > 0 else None
    before = snap(world, ref_a, day)
    body = {"first_day": pause[0], "last_day": pause[1], "reason": "Болезнь"}
    probe = owner(world).post(f"{API}/org/memberships/{mid_b}/pauses", params={"dry_run": "true"}, json=body)
    write = owner(world).post(f"{API}/org/memberships/{mid_b}/pauses", json=body)
    after9 = snap(world, ref_a, day)
    assert (a, r.status_code, probe.status_code, write.status_code, after9["debt"], after9["over"], lines_of(world)) == (200_000, 201, 200, 201, 0, 0, [])          # FACT: the pause of Б moves nothing in А in this world (the ALGO-84 shift was NOT reproduced), silent
    rec("M9", pause=pause, refused_while_building=p.refused, a_start=start, refund_in_a=a, refund_status=r.status_code if r is not None else None, a_before_pause=before, probe=answer(probe), write=answer(write),
        text=write.text[:200] if write.status_code >= 400 else None, a_after_pause=snap(world, ref_a, day), journal=lines_of(world))


# ----------------------------------------------------------------------------------------------------------------- М11
def _end_wed(client, g, day="2026-11-25"):
    return client.post(f"{API}/org/schedule/lessons/wed/recurrence/end", json={"effectiveFrom": day, "reason": "Курс закончен", "groupId": str(g.id)})


def _fri_wed(client, g, day="2026-11-25"):
    return client.put(f"{API}/org/schedule/lessons/wed/recurrence", json={"effectiveFrom": day, "dayOfWeek": 5, "reason": "Перенос дня"})


@pytest.mark.parametrize("who", ["teacher", "admin_no_money"])
@pytest.mark.parametrize("entry_kind", ["full_month_01_11", "partial_02_11"])
@pytest.mark.parametrize("variant", ["a_no_refund", "b_refund_89", "c_enter_12_11_refund_89", "d_wed_to_fri_refund_89"])
def test_m11_fact_3b532d9_end_or_change_of_a_weekly_lesson_that_the_centre_cancelled_with_a_deduction(world, fixed_today, variant, who, entry_kind):
    """М11.  The deduction for the lessons the centre cancelled is on.  (а) the student learns ALL November (enters 02.11), 800 000 paid; 20.11 the centre cancels Wed 25.11 («по вине центра»): the deduction 89 000, the advance
    89 000.  Then the weekly lesson of Wednesday is STOPPED from 25.11 (the teacher of the group / an administrator without the money): does the promised deduction go silently (``end_recurring_lesson`` deletes the rows of the cancellation,
    ``lesson_substitutions.py:2043-2054``)?  (б) the same after the refund 89 000 of 20.11 (a debt 89 000?  a window?  a line of the journal?).  (в) the student who entered 12.11 (444 000: the deduction is 89 000 as well): what is left.
    (г) CHANGE of the weekday (Wed -> Fri from 25.11) instead of the stop."""
    g = centre(world, fixed_today)
    centre_recalc(world)
    if variant.startswith("c_") and entry_kind == "partial_02_11":
        pytest.skip("(в) is entered 12.11 whatever the kind")          # one row of (в) is enough
    entry = D(2026, 11, 12) if variant.startswith("c_") else (D(2026, 11, 1) if entry_kind == "full_month_01_11" else D(2026, 11, 2))
    s = enrol(world, fixed_today, g, day=entry)
    m = membership(world, s, g)
    pay(world, m, 444_000 if variant.startswith("c_") else 800_000, entry)
    fixed_today(D(2026, 11, 20))
    from tests.payf_helpers import cancel

    cancel(world, g, "wed", "2026-11-25", kind="centre")
    ref = None
    if variant != "a_no_refund":
        ref = refund(world, m, 89_000, expected=89_000, expect=201)
    before = snap(world, m, D(2026, 11, 20))
    client = make_client(world, user=world.teacher if who == "teacher" else world.admin)
    r = _fri_wed(client, g) if variant.startswith("d_") else _end_wed(client, g)
    after, at26 = snap(world, m, D(2026, 11, 20)), snap(world, m, D(2026, 11, 26))
    rec("M11", entry_kind=entry_kind, variant=variant, who=who, before=before, after=snap(world, m, D(2026, 11, 20)), at_26=snap(world, m, D(2026, 11, 26)), answer=answer(r), text=r.text[:160] if r.status_code >= 400 else None, journal=lines_of(world))
    if entry_kind == "full_month_01_11" and not variant.startswith("c_"):
        full = {"a_no_refund": (800_000, 0, 0, 0), "b_refund_89": (800_000, 89_000, 0, 89_000), "d_wed_to_fri_refund_89": (800_000, 89_000, 0, 89_000)}[variant]
        assert (after["charged"], after["debt"], after["advance"], after["over"]) == full and r.status_code == 200 and lines_of(world) == [] and before["recalc"] == 89_000 and after["recalc"] == 0, (variant, after)
        return          # FACT (the full month, entry 01.11): the deduction 89 000 DISAPPEARS silently: (а) the advance 89 000 -> 0, (б) the debt 89 000, (г) the debt 89 000; no block, no line
    want = {"a_no_refund": (711_000, 0, 89_000, 0, 0), "b_refund_89": (711_000, 0, 0, 0, 0), "c_enter_12_11_refund_89": (356_000, 1_000, 0, 1_000, 1_000), "d_wed_to_fri_refund_89": (800_000, 89_000, 0, 89_000, 89_000)}[variant]
    assert (after["charged"], after["debt"], after["advance"], after["over"], after["over_watch"]) == (want[0], want[1], want[2], want[3], want[4]) and r.status_code == 200 and lines_of(world) == [], (variant, after)          # no block, no line, whoever stops the lesson
    assert at26 == {**after, "day": "2026-11-26"}


# ----------------------------------------------------------------------------------------------------------------- М12
def _step(w, call, m, day, name):
    """One action of a person: the probe, the write; a block is confirmed (the way the window does); the books after."""
    probe = call(True, None)
    pa = answer(probe)
    write = call(False, None)
    wa = answer(write)
    done = None
    if write.status_code == 409 and wa["block"]:
        done = answer(call(False, [{"membershipId": str(m.id), "debt": probe.json()["issued"]["debts"][0]["debt"]}]))
    return {"step": name, "probe": pa, "write": wa, "confirmed": done, "now": snap(w, m, day), "on_21": snap(w, m, D(2026, 11, 21)), "journal": lines_of(w)}


def test_m12_fact_3b532d9_two_step_walk_round_the_confirmation(world, fixed_today):
    """М12.  Payments 300 000 + 144 000, the pause 12-20.11, the refund 177 000 (legal).  13.11: (1) the family pays 800 000; (2) the payment 144 000 is cancelled; (3) the payment 800 000 is cancelled.  On every step: the debt (13.11
    and 21.11), the excess of the judge, the block (probe / write), the line of the journal.  The theory: step (2) alone asks 144 000 (0 now, 144 000 later) - here the 800 000 covers it, so no debt; step (3) takes the cover
    away: the 144 000 is a debt again - does the product see it (the excess of 144 000 stood since the step 2)?"""
    from tests.test_algo72_b6_issued_rule_pg import later_world, replace_payment  # noqa: F401

    g, s, m = later_world(world, fixed_today)
    day = D(2026, 11, 13)
    rows = [{"step": "0 start", "now": snap(world, m, day), "on_21": snap(world, m, D(2026, 11, 21))}]
    pay(world, m, 800_000, day)
    rows.append({"step": "1 pay 800 000", "now": snap(world, m, day), "on_21": snap(world, m, D(2026, 11, 21))})
    p144 = payment_id(world, m, 144_000)
    rows.append(_step(world, lambda dry, conf: void_payment(world, p144, dry=dry, confirm=conf), m, day, "2 void 144 000"))
    p800 = payment_id(world, m, 800_000)
    rows.append(_step(world, lambda dry, conf: void_payment(world, p800, dry=dry, confirm=conf), m, day, "3 void 800 000"))
    s2, s3 = rows[2], rows[3]
    assert s2["probe"]["block"] is None and s2["write"]["status"] == 200 and s2["now"]["over"] == 144_000 and s2["now"]["debt"] == 0 and s2["journal"] == []          # step 2: SILENT, the excess 144 000 stands
    # Д-2а (was: step 3 SILENT, the debt 144 000 came on 21.11 with no window): the cancel of the 800 000 takes the cover away - free money 656 000 -> -144 000, the excess 144 000 is unrecognised: the window asks 144 000, the write
    # without the list is 409, the confirmed write passes and leaves ONE line; the debt 144 000 still comes 21.11.
    assert s3["probe"]["block"]["total"] == 144_000 and s3["write"]["status"] == 409 and s3["confirmed"]["status"] == 200 and s3["on_21"]["debt"] == 144_000 and s3["now"]["debt"] == 0 and s3["journal"] == [("debt_confirmed_after_correction", 144_000)]
    rec("M12", rows=rows)


# ----------------------------------------------------------------------------------------------------------------- М13
def test_m13_fact_3b532d9_refund_dated_30_11_entered_2_12_when_the_advance_is_gone(world, fixed_today):
    """М13.  444 000 on 12.11; 30.11 the family pays December, 800 000; 01.12 the period of December begins (charged 800 000), the advance is gone: today «можно вернуть» 0.  02.12 the owner enters a refund DATED 30.11 (the
    day the advance was there): what the product allows (the theory: it must hold the limit «free today» = 0; the sliced account of 30.11 alone would say 800 000)."""
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    fixed_today(D(2026, 11, 30))
    pay(world, m, 800_000, D(2026, 11, 30))
    on_30 = snap(world, m, D(2026, 11, 30))
    fixed_today(D(2026, 12, 2))
    today = snap(world, m, D(2026, 12, 2))
    r = refund_on(world, m, 10_000_000, D(2026, 11, 30), dry=True)
    r1 = refund_on(world, m, 1_000, D(2026, 11, 30), dry=True)
    assert (r.status_code, r.json()["detail"]["code"], r.json()["detail"]["refundable"], r1.status_code) == (422, "REFUND_EXCEEDS_ADVANCE", 0, 422)          # the limit «free today» holds (the theory: it must): 0
    rec("M13", on_30=on_30, on_02_12=today, huge_dry=answer(r), allowed=r.json()["detail"].get("refundable") if r.status_code == 422 else None, thousand_dry_status=r1.status_code, thousand_text=r1.text[:120])


# ----------------------------------------------------------------------------------------------------------------- М14
def test_m14a_fact_3b532d9_cancel_of_a_planned_price_with_a_delayed_period(world, fixed_today):
    """М14 (а).  The pause 12-20.11, 444 000 paid; the price 600 000 is PLANNED from 21.11 (the delayed period 3 of 9 x 600 000 = 200 000: refundable 244 000); the refund 244 000; then the planned price is cancelled (the
    period costs 267 000 again: refundable 177 000, the excess 67 000, a debt on 21.11?).  The numbers before / after and the answer."""
    from src.models.auth import GroupPrice

    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-20")
    r = owner(world).put(f"{API}/org/groups/{g.id}/price", json={"amount": 600_000, "valid_from": "2026-11-21", "note": "Новая цена"})
    assert r.status_code == 200, r.text
    start = snap(world, m, D(2026, 11, 12))
    refund(world, m, start["refundable"], expected=start["refundable"], expect=201)
    before = snap(world, m, D(2026, 11, 12))
    row = world.db.query(GroupPrice).filter_by(group_id=g.id, valid_from=D(2026, 11, 21)).one()
    r = owner(world).delete(f"{API}/org/groups/{g.id}/prices/{row.id}")
    assert (start["refundable"], before["over"]) == (244_000, 0)
    ac, ac21 = snap(world, m, D(2026, 11, 12)), snap(world, m, D(2026, 11, 21))
    assert answer(r) == {"status": 200, "code": None, "block": None} and (ac["refundable"], ac["over"], ac21["debt"], lines_of(world)) == (0, 67_000, 67_000, [])          # SILENT; the debt 67 000 on 21.11
    rec("M14a", before_refund=start, after_refund=before, cancel=answer(r), text=r.text[:160] if r.status_code >= 400 else None, after_cancel=snap(world, m, D(2026, 11, 12)), after_cancel_21=snap(world, m, D(2026, 11, 21)), journal=lines_of(world))


def test_m14b_fact_3b532d9_personal_period_two_payments_pause_from_the_first_day_refund_cancel_one_payment(world, fixed_today):
    """М14 (б).  The personal period, 800 000 + 800 000 paid 12.11, the pause 12-20.11 from the first day, the refund of what the product allows (the sum is recorded), 13.11 one payment is cancelled: what the account says on 13.11 and
    the debt on 21.11."""
    g = centre(world, fixed_today, personal=True)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 800_000, D(2026, 11, 12))
    pay(world, m, 800_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-20")
    start = snap(world, m, D(2026, 11, 12))
    a = start["refundable"]
    if a > 0:
        refund(world, m, a, expected=a, expect=201)
    fixed_today(D(2026, 11, 13))
    from src.models.auth import StudentPayment

    world.db.expire_all()
    first = world.db.query(StudentPayment).filter_by(membership_id=m.id, voided_at=None).order_by(StudentPayment.created_at).first()
    probe = void_payment(world, first.id, dry=True)
    write = void_payment(world, first.id)
    done = None
    if write.status_code == 409 and write.json()["detail"].get("issued"):
        done = answer(void_payment(world, first.id, confirm=[{"membershipId": d["membershipId"], "debt": d["debt"]} for d in write.json()["detail"]["issued"]["debts"]]))
    # Д-2а (was: SILENT, 200, no line): free money 0 -> -800 000, the excess 800 000 unrecognised: the window asks 800 000, the write without the list is 409, the confirmed write passes, ONE line; the debt comes 21.11
    assert (start["refundable"], a, probe.status_code, write.status_code, probe.json()["issued"]["total"], done["status"], lines_of(world)) == (800_000, 800_000, 200, 409, 800_000, 200, [("debt_confirmed_after_correction", 800_000)])
    assert snap(world, m, D(2026, 11, 13))["over"] == 800_000 and snap(world, m, D(2026, 11, 21))["debt"] == 800_000
    rec("M14b", start=start, refund=a, probe=answer(probe), write=answer(write), confirmed=done, text=write.text[:160] if write.status_code >= 400 else None, on_13=snap(world, m, D(2026, 11, 13)), on_21=snap(world, m, D(2026, 11, 21)), journal=lines_of(world))


def test_m14c_fact_3b532d9_transfer_a_to_b_refund_in_b_transfer_back_the_same_day(world, fixed_today):
    """М14 (в).  The student pays 799 000 in А (charged 444 000, advance 355 000), 13.11 is transferred to Б (the advance travels), in Б the money is given back (what the product allows is recorded), then the student is transferred
    BACK to А the same day: is the leaving undone, the debt in А, a line."""
    from tests.money1b_helpers import set_schedule, slot, transfer
    from tests.pg_world import ensure_billing, give_group_price, make_group

    a = centre(world, fixed_today)
    b = make_group(world.db, world.org, world.teacher, "Б")
    give_group_price(world.db, b, 800_000)
    set_schedule(world, [slot("tue", 2, "2026-10-01"), slot("thu", 4, "2026-10-01")], b)
    ensure_billing(world, b, price=None)
    s = enrol(world, fixed_today, a)
    ma = membership(world, s, a)
    pay(world, ma, 799_000, D(2026, 11, 12))
    fixed_today(D(2026, 11, 13))
    rows = {"a_start": snap(world, ma, D(2026, 11, 13))}
    transfer(world, s, b)
    mb = membership(world, s, b)
    rows["a_after_transfer"], rows["b_after_transfer"] = snap(world, ma, D(2026, 11, 13)), snap(world, mb, D(2026, 11, 13))
    allowed = rows["b_after_transfer"]["refundable"]
    rows["b_allowed"] = allowed
    if allowed > 0:
        r = refund(world, mb, min(allowed, 355_000), expected=allowed)
        rows["b_refund"] = r.status_code
    rows["b_after_refund"] = snap(world, mb, D(2026, 11, 13))
    try:
        back = transfer(world, s, a)
        rows["back"] = "ok"
    except AssertionError as exc:
        rows["back"] = f"refused: {str(exc)[:200]}"
    world.db.expire_all()
    from src.models.auth import StudentGroup

    rows["memberships"] = [(str(x.group_id) == str(a.id), x.is_active) for x in world.db.query(StudentGroup).filter_by(student_id=s.id).all()]
    ma2 = membership(world, s, a)
    rows["a_final"] = snap(world, ma2, D(2026, 11, 13))
    assert (rows["back"], rows["a_final"]["debt"], rows["a_final"]["over"], lines_of(world)) == ("ok", 0, 0, [])
    rec("M14c", **rows, journal=lines_of(world))


def test_m14d_fact_3b532d9_forgiven_debt_then_a_pause_backdated(world, fixed_today):
    """М14 (г).  The student enters 12.11 and pays nothing: the debt 444 000 stands; 12.11 the whole debt is FORGIVEN; then (today 22.11) a pause 12-20.11 is put BACKDATED: what the product answers, «можно вернуть», the debt on
    20.11 and 21.11."""
    from tests.test_pay_tails_money_pg import forgive

    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    forgive(world, s, g)
    start = snap(world, m, D(2026, 11, 12))
    fixed_today(D(2026, 11, 22))
    r = owner(world).post(f"{API}/org/memberships/{m.id}/pauses", json={"first_day": "2026-11-12", "last_day": "2026-11-20", "reason": "Болезнь"})
    assert (r.status_code, snap(world, m, D(2026, 11, 20))["refundable"], snap(world, m, D(2026, 11, 20))["debt"], snap(world, m, D(2026, 11, 21))["debt"]) == (201, 0, 0, 0)
    rec("M14d", start=start, pause=answer(r), text=r.text[:200] if r.status_code >= 400 else None, on_20=snap(world, m, D(2026, 11, 20)), on_21=snap(world, m, D(2026, 11, 21)), journal=lines_of(world))
