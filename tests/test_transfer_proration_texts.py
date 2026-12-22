"""TRANSFER-PRORATION А8 / FIX1 Ф7-Ф10 (the words, no database): the quiet line of the row of the NEW group (the old group has none), the line of a cut charge, the line of the window.  Every number is by hand (LESSONS 224)."""
from datetime import date

from src.auth import payments_texts as tx
from src.auth.ledger_service import TransferExplained

NB = "\u00a0"


def explained(**kw):
    base = dict(paid_amount=700_000, kept_amount=485_000, carried_amount=215_000, debt_amount=0, part_from=date(2026, 11, 11), part_to=date(2026, 12, 2), lessons_in_part=9, lessons_in_period=13,
                days_in_part=None, days_in_period=None, part_amount=485_000, price=700_000, from_group_name="Группа нац.сертификат", to_group_name="Лицей-1")
    return TransferExplained(**{**base, **kw})


def test_the_new_side_says_what_was_paid_what_the_share_of_the_period_cost_and_what_came():
    # the period 11.11-10.12: 13 lessons, 9 began before the moment: 700 000 x 9 / 13 = 484 615 -> 485 000; 700 000 - 485 000 = 215 000
    assert tx.transfer_in_sub(explained()) == f"оплачено 700{NB}000 · за 9 уроков из 13 начислено 485{NB}000 · перешло 215{NB}000"


def test_a_group_with_no_schedule_says_the_days():
    e = explained(lessons_in_part=None, lessons_in_period=None, days_in_part=15, days_in_period=30, part_amount=350_000, kept_amount=350_000, carried_amount=350_000)
    assert tx.transfer_in_sub(e) == f"оплачено 700{NB}000 · за 15 дней из 30 начислено 350{NB}000 · перешло 350{NB}000"


def test_what_the_old_group_kept_is_named_by_parts_when_it_is_more_than_the_share():
    # the lesson of 18.11 was cancelled by the centre: 700 000 / 13 = 53 846 -> 54 000 off the 485 000: kept 431 000, carried 269 000
    e = explained(kept_amount=431_000, carried_amount=269_000, recalc_amount=54_000)
    assert tx.transfer_in_sub(e) == f"оплачено 700{NB}000 · удержано 431{NB}000: за 9 уроков из 13 — 485{NB}000, перерасчёт −54{NB}000 · перешло 269{NB}000"
    # the third month: 2 earlier periods of 700 000 and the cut share 485 000 are kept out of 2 100 000: 2 100 000 - 1 885 000 = 215 000
    e = explained(paid_amount=2_100_000, kept_amount=1_885_000, carried_amount=215_000, past_amount=1_400_000)
    assert tx.transfer_in_sub(e) == f"оплачено 2{NB}100{NB}000 · удержано 1{NB}885{NB}000: за 9 уроков из 13 — 485{NB}000, прошлые периоды 1{NB}400{NB}000 · перешло 215{NB}000"
    # paid 400 000 and 300 000 forgiven: 485 000 - 300 000 = 185 000 kept, 400 000 - 185 000 = 215 000 carried
    e = explained(paid_amount=400_000, kept_amount=185_000, carried_amount=215_000, forgiven_amount=300_000)
    assert tx.transfer_in_sub(e) == f"оплачено 400{NB}000 · удержано 185{NB}000: за 9 уроков из 13 — 485{NB}000, прощено −300{NB}000 · перешло 215{NB}000"


def test_a_part_paid_account_names_the_debt_and_carries_nothing():
    # paid 400 000, kept 520 000: 120 000 are owed, 0 go
    e = explained(paid_amount=400_000, kept_amount=520_000, carried_amount=0, debt_amount=120_000, part_amount=520_000)
    assert tx.transfer_in_sub(e) == f"оплачено 400{NB}000 · за 9 уроков из 13 начислено 520{NB}000 · долг 120{NB}000 остаётся в прежней группе"


def test_the_charge_of_a_cut_period_says_the_share_once():
    assert tx.cut_period_sub(lessons_in_part=9, lessons_in_period=13, days_in_part=22, days_in_period=30, price=700_000) == f"за 9 уроков из 13 · цена периода 700{NB}000"
    assert tx.cut_period_sub(lessons_in_part=None, lessons_in_period=None, days_in_part=15, days_in_period=30, price=700_000) == f"за 15 дней из 30 · цена периода 700{NB}000"


def test_the_window_of_a_transfer_into_a_new_group_is_one_line_by_the_day_it_first_charges():
    assert tx.transfer_new_group_text("Физика 9", date(2026, 12, 3), 700_000, 485_000) == f"В «Физика 9» с 03.12: 700{NB}000, к оплате 485{NB}000"
    assert tx.transfer_new_group_text("Физика 9", date(2026, 12, 3), 700_000, 700_000) == f"В «Физика 9» с 03.12: 700{NB}000, к оплате 700{NB}000"
    assert tx.transfer_new_group_text("Физика 9", date(2026, 11, 6), 350_000, 0) == f"В «Физика 9» с 06.11: 350{NB}000, оплачено перешедшими деньгами"
    assert tx.transfer_new_group_text("Физика 9", date(2026, 12, 4), 700_000, 700_000, period=(date(2026, 11, 11), date(2026, 12, 14))) == f"В «Физика 9» остаток периода 11.11–14.12: 700{NB}000, к оплате 700{NB}000"      # a bridge: the dates of the running period
    assert tx.transfer_new_group_text("Физика 9", date(2026, 12, 4), 269_000, 0, period=(date(2026, 11, 11), date(2026, 12, 13))) == "В «Физика 9» остаток периода 11.11–13.12: 269\u00a0000, оплачено перешедшими деньгами"      # a bridge, the money covers the rest of the period (В3: the sum is the REST, not the price of the period)


def test_a_membership_closed_by_a_transfer_says_moved_not_left():
    assert tx.moved_text(date(2026, 12, 2)) == "переведён 02.12" and tx.left_text(date(2026, 12, 2)) == "ушёл 02.12"
