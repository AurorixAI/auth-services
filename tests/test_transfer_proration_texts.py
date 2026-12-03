"""TRANSFER-PRORATION А8 (the words, no database): the line under a transfer row of the old and of the new group, with a debt of the account and for a caller without the right to money.  Every number is by hand (LESSONS 224)."""
from datetime import date

from src.auth import payments_texts as tx
from src.auth.ledger_service import TransferExplained

NB = " "


def explained(**kw):
    base = dict(paid_amount=700_000, kept_amount=485_000, carried_amount=215_000, debt_amount=0, part_from=date(2026, 11, 11), part_to=date(2026, 12, 2), lessons_in_part=9, lessons_in_period=13,
                days_in_part=None, days_in_period=None, part_amount=485_000, price=700_000, from_group_name="Группа нац.сертификат", to_group_name="Лицей-1")
    return TransferExplained(**{**base, **kw})


def test_the_old_side_says_the_lessons_the_share_and_where_the_money_went():
    # 9 of 13 lessons of 700 000 = 485 000; 700 000 - 485 000 = 215 000 went
    assert tx.transfer_out_sub(explained()) == f"Прошло 9 уроков из 13 · начислено 485{NB}000 из 700{NB}000 · перешло 215{NB}000 в «Лицей-1»"


def test_the_new_side_says_what_was_paid_what_was_charged_and_what_came():
    assert tx.transfer_in_sub(explained()) == f"Из «Группа нац.сертификат»: оплачено 700{NB}000, начислено 485{NB}000 (9 уроков из 13), перешло 215{NB}000"


def test_a_group_with_no_schedule_says_the_days():
    e = explained(lessons_in_part=None, lessons_in_period=None, days_in_part=15, days_in_period=30, part_amount=350_000, kept_amount=350_000, carried_amount=350_000)
    assert tx.transfer_out_sub(e).startswith("Прошло 15 дней из 30 · начислено 350")
    assert "(15 дней из 30)" in tx.transfer_in_sub(e)


def test_a_debt_of_the_account_is_named_on_both_sides_and_nothing_is_carried():
    # paid 400 000, kept 520 000: 120 000 are owed, 0 go
    e = explained(paid_amount=400_000, kept_amount=520_000, carried_amount=0, debt_amount=120_000)
    assert tx.transfer_out_sub(e).endswith(f"перешло 0 в «Лицей-1» · долг 120{NB}000 остался в «Группа нац.сертификат»")
    assert tx.transfer_in_sub(e).endswith(f"перешло 0; долг 120{NB}000 остался в «Группа нац.сертификат»")


def test_without_the_right_to_money_no_sum_is_said():
    for text in (tx.transfer_out_sub(explained(), False), tx.transfer_in_sub(explained(), False)):
        assert not any(ch.isdigit() for ch in text.replace("9", "").replace("13", "")) or "000" not in text
    assert tx.transfer_out_sub(explained(), False) == "Прошло 9 уроков из 13 · деньги перешли в «Лицей-1»"
    assert tx.transfer_in_sub(explained(), False) == "Из «Группа нац.сертификат»: прошло 9 уроков из 13"
