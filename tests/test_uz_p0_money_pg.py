"""UZ-P0 (server, PostgreSQL, through the routes of the product): the three money decisions that used to read a Russian sentence now read a code or the data.

Each case runs with ANOTHER text where the old code compared words: the sums must not move.  Numbers worked out by hand (the worlds are those of the tests they repeat).
"""
import pytest

from tests.money1b_helpers import add, fresh_student
from tests.payroll_b1_helpers import build, calc, choose, line_of, clock, pg_session, client  # noqa: F401  (fixtures)
from tests.payf_helpers import D, pay as pay_payroll
from tests.pg_world import needs_pg, world  # noqa: F401  (fixtures)
from tests.test_money2_sameday_pg import numbers, three
from tests.test_money2_stage2fix_pg import forgive as forgive_stay, leave as leave_stay, writeoffs_of
from tests.test_pay2_api_pg import API, fixed_today, morning, owner  # noqa: F401  (fixtures)
from tests.test_pay_tails_money_pg import forgive, om, pay
from tests.test_pay_tails_recalc_pg import preview
from tests.test_payroll_price_base_pg import choose_base, held_november, override

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def test_c1_the_cancel_of_a_leaving_gives_back_the_forgiveness_the_closing_cancelled_whatever_its_words_say(world, fixed_today, morning, monkeypatch):
    """Tue 17.11.2026, B = Tue/Thu/Sat, 450 000 a month: recorded today, forgiven 38 000 (one lesson, the way the stage-3 world counts it), taken out the same day -> the closing cancels the forgiveness.
    The words of the cancel are ANOTHER sentence; coming back the same day: the answer still says «forgiveness_cancelled: 38 000» and the old forgiveness is not restored (the debt of the open stay, 225 000, is there again)."""
    from src.auth import leave_service
    from src.models.auth import GroupAudit

    a, b, c = three(world, fixed_today)
    s = fresh_student(world, "Простили и убрали")
    add(world, s, group=b, mode="add")
    m, wid = forgive_stay(world, s, b)
    with monkeypatch.context() as other_words:          # ANOTHER sentence only while the leaving closes the stay; it is the old one again when the leaving is cancelled (a code that compares words sees the mismatch)
        other_words.setattr(leave_service, "EMPTY_STAY_REASON", "Qabul kuni yopildi - qarz yo'q")
        leave_stay(world, s, b)
    assert leave_service.EMPTY_STAY_REASON != "Qabul kuni yopildi - qarz yo'q"
    (row,) = writeoffs_of(world, m)
    assert row.voided_at is not None and row.void_reason == "Qabul kuni yopildi - qarz yo'q"          # cancelled by the closing, in the OTHER words
    undo = add(world, s, group=b, mode="add")["leave_undo"]
    assert undo["undone"] is True and undo["forgiveness_cancelled"] == {"amount": 38_000}, undo
    assert [r.voided_at is not None for r in writeoffs_of(world, m)] == [True]
    assert numbers(world, s, b)[3] == 225_000
    (line,) = [l for l in world.db.query(GroupAudit).filter(GroupAudit.org_id == world.org.id, GroupAudit.action == "student_left_group").all() if (l.snapshot or {}).get("event") == "leave_undone"]
    assert line.snapshot["forgiveness_cancelled"] == 38_000


def test_c1_a_forgiveness_cancelled_by_hand_with_the_same_words_is_not_taken_for_the_cancel_of_the_closing(world, fixed_today, morning):
    """The old words alone mean nothing: the forgiveness is cancelled BY HAND with exactly the sentence of the closing (before the stay ends), the stay ends with no forgiveness alive - coming back says nothing about a cancelled forgiveness."""
    from src.auth.leave_service import EMPTY_STAY_REASON

    a, b, c = three(world, fixed_today)
    s = fresh_student(world, "Отменил сам")
    add(world, s, group=b, mode="add")
    m, wid = forgive_stay(world, s, b)
    r = owner(world).post(f"{API}/org/writeoffs/{wid}/void", json={"reason": EMPTY_STAY_REASON})
    assert r.status_code == 200, r.text
    leave_stay(world, s, b)
    undo = add(world, s, group=b, mode="add")["leave_undo"]
    assert undo["undone"] is True and undo["forgiveness_cancelled"] is None, undo


def test_c2_a_payroll_line_of_a_group_without_a_price_keeps_its_flag_and_its_250000_with_another_sentence(pg_session, clock, monkeypatch):
    """The group has no price, the student has his own 500 000 for the whole month, the rate 50 %, divisor 12, 12 lessons: 12 x 500 000 x 50 % / 12 = 250 000 in both bases; «от цены группы» says so (flag and line)."""
    from src.auth import payroll_service
    from src.models.auth import GroupPrice

    monkeypatch.setattr(payroll_service, "price_student_text", lambda line, price_base: "Guruh narxi belgilanmagan")          # the WHOLE sentence of the line is another text; the flag must not follow the words
    w, g, people, members = build(pg_session, clock, students=1, payers=[])
    pg_session.query(GroupPrice).filter(GroupPrice.group_id == g.id).delete()
    pg_session.commit()
    override(w, members[0], 500_000)
    pay_payroll(w, members[0], 500_000, D(2026, 11, 1))
    choose(w, "held")
    choose_base(w, clock, "group")
    clock.set("2026-11-27 18:00")
    held_november(w, g, people)
    line = line_of(calc(w), people[0])
    assert (calc(w)["total_amount"], line.get("group_price_missing", False), line.get("price_student_text"), line["price_source"]) == (250_000, True, "Guruh narxi belgilanmagan", "override")


def test_c9_the_forgiven_line_of_a_leaving_carries_the_kind_and_the_sums_are_the_hand_ones(world, fixed_today):
    """ОМ 600 000, 12 lessons of 50 000; paid 300 000 + forgiven 300 000; leaving 11.11 after four lessons (200 000): the charge 600 000 -> 200 000, the forgiveness 300 000 -> 0 (it is used up with the charge), the money 300 000 - 200 000 = 100 000 stays an advance."""
    g, s = om(world, fixed_today)
    pay(world, s, g, amount=300_000, paid_on=D(2026, 11, 3))
    forgive(world, s, g, 300_000)
    fixed_today(D(2026, 11, 11))
    _, m = preview(world, g, s)
    charge, forgiven = m["recalc"]["lines"]
    assert (charge["before"], charge["after"], charge["kind"]) == (600_000, 200_000, "charge")
    assert (forgiven["before"], forgiven["after"], forgiven["kind"]) == (300_000, 0, "forgiven")
    assert {x["code"]: x for x in m["effects"]["stays"]}["advance"]["amount"] == 100_000
