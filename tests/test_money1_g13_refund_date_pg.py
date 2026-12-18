"""Money-1 / G-13 (N13): a refund dated BEFORE a refund that already exists is judged on the money of its own day and of the days after it - and the refusal says why (PostgreSQL).

Numbers (price 500 000 from 01.01, a group Mon / Wed / Fri at 10:00, joined Tue 15.09, today 21.10): paid 600 000 on 16.09, 500 000 on 25.09, 1 000 000 on 20.10.
MONEY-ISSUED Д-1 / Д-2б rewrite (the judge of the day keeps the stay OPEN, the first period 15.09 - 14.10 is charged whole - 500 000 - from its first day: the student stays): the money that could leave on 20.09 is
600 000 - 500 000 = 100 000 (the old 523 000 = 600 000 - 77 000 counted the student as gone on 20.09, 77 000 = 500 000 x 2 / 13 for the lessons 16, 18).  Today (21.10, the second period 15.10 - 14.11 begun too):
payments 2 100 000 - refunds - charged 1 000 000.
"""
from src.models.auth import StudentRefund
from tests.money1b_helpers import MWF, set_schedule
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, D, fixed_today, give_group_price, membership, owner, seed_payment, settings_block, stay  # noqa: F401

pytestmark = needs_pg
NB = "\u00a0"


def refund(w, m, amount, day, expect=None):
    r = owner(w).post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": amount, "method": "cash", "reason": "ученик ушёл", "effective_on": day})
    assert expect is None or r.status_code == expect, r.text
    return r


def n13_world(w, fixed_today, later_refund=100_000):
    fixed_today(D(2026, 10, 21))
    settings_block(w, accounting_start_date="2026-09-01")
    give_group_price(w.db, w.group, 500_000, valid_from=D(2026, 1, 1))
    set_schedule(w, MWF)             # TRANSFER-PRORATION: the charge of a day is the share by LESSONS of the period; the real schedule (LESSONS 137)
    m = membership(w)
    stay(w, m, D(2026, 9, 15))
    for number, (amount, day) in enumerate(((600_000, D(2026, 9, 16)), (500_000, D(2026, 9, 25)), (1_000_000, D(2026, 10, 20))), start=1):
        seed_payment(w, m, amount, day, receipt_no=number)
    if later_refund:
        refund(w, m, later_refund, "2026-09-20", expect=201)
    return m


def test_g13_a_refund_before_a_later_refund_is_refused_with_the_reason_and_writes_nothing(world, fixed_today):
    """The refund of 100 000 on 20.09 takes ALL that the judge of 20.09 allows (600 000 - 500 000); 16.09 is before it: the judge of 16.09 also says 100 000, but the later refund must keep its money: room 100 000 - 100 000 = 0.
    Было: «можно вернуть» 567 000 (на 16.09) и 600 000 (сегодня), запись проходила до проверки и давала 409 «Сначала отмените возврат: без этой оплаты…» (про оплату, которой никто не трогал)."""
    m = n13_world(world, fixed_today)
    r = refund(world, m, 200_000, "2026-09-16", expect=422)
    detail = r.json()["detail"]
    assert detail["code"] == "REFUND_EXCEEDS_ADVANCE" and detail["refundable"] == 0
    assert detail["message"] == "После этой даты уже есть возврат от 20.09 — выберите дату не раньше"
    assert world.db.query(StudentRefund).filter_by(membership_id=m.id).count() == 1          # nothing was written


def test_g13_a_date_after_the_later_refund_is_judged_as_before(world, fixed_today):
    """21.10: payments 2 100 000 - the refund 100 000 = 2 000 000 of cover, charged 1 000 000 (two periods): 1 000 000 can leave; 200 000 passes."""
    m = n13_world(world, fixed_today)
    assert refund(world, m, 200_000, "2026-10-21", expect=201).json()["refund"]["amount"] == 200_000


def test_g13_a_refund_before_a_later_one_that_still_fits_names_the_limit_and_the_reason(world, fixed_today):
    """The later refund is smaller: 40 000 on 20.09 leaves 60 000 of the 100 000 of that day - 80 000 on 16.09 would break it."""
    m = n13_world(world, fixed_today, later_refund=40_000)
    detail = refund(world, m, 80_000, "2026-09-16", expect=422).json()["detail"]
    assert detail["refundable"] == 60_000
    assert detail["message"] == f"Вернуть на эту дату можно не больше 60{NB}000{NB}сум: после неё уже есть возврат от 20.09 — выберите дату не раньше"
    refund(world, m, 60_000, "2026-09-16", expect=201)


def test_g13_a_refund_dated_back_above_the_judge_names_the_day_and_the_limit_2_11(world, fixed_today):
    """Д-2б 2.11, the sum above zero.  No refund yet: a refund of 150 000 DATED 20.09 - the judge of 20.09 allows 100 000 (600 000 - 500 000), the money today (1 000 000+) allows more: the refusal names the day and the limit."""
    m = n13_world(world, fixed_today, later_refund=0)
    detail = refund(world, m, 150_000, "2026-09-20", expect=422).json()["detail"]
    assert detail["refundable"] == 100_000 and detail["message"] == f"На 20.09 вернуть можно было не больше 100{NB}000{NB}сум"
    refund(world, m, 100_000, "2026-09-20", expect=201)
