"""LEDGER-FREEZE, тексты 09.12 (сервер) through the routes of the product: T1 (the line of the day when the dates differ), T3 (the words of the window «Убрать ученика из группы?» in the states: debt, refund, nothing to settle, a role
without the right) and T5 П3 (a decision for a series whose slot is no more in the schedule measures the whole book).

World of ``test_ledger_freeze_a_pg``: November 2026, the group «5А» Tue + Thu 15:00, 800 000 a month (8 lessons: 100 000 each), the common month; the student comes 28.10; he leaves Thu 12.11 at 16:30 (the lessons 3, 5, 10, 12 = 4 of 8)."""
import pytest

from tests.test_ledger_freeze_a_pg import D, TT, THU, TUE, led, no_exams, paid, stand, student  # noqa: F401
from tests.test_ledger_freeze_v_pg import add_series, alia_world, decide, row_of
from tests.test_ledger_freeze_review_fix_p3_pg import december_world, reopen_december, save_month, sheet_of, total_of
from tests.money1b_helpers import clock_at, set_schedule
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
NB = "\u00a0"
WORDS = ("debtLine", "keepLabel", "keepHint", "forgiveLabel")


def window(w, g, s, who=None):
    with clock_at("16:30"):
        r = (who or owner(w)).get(f"{API}/org/groups/{g.id}/students/{s.id}/leave-preview")
    assert r.status_code == 200, r.text
    return r.json()["memberships"][0]


def test_t1_the_dates_differ_the_day_line_counts_the_students_without_dates(world, fixed_today):
    """T1: the common month, Alia (11.11) and the student of the whole month; the pause of «Полный» 24.11-26.11 takes his Wednesday 25.11 away: Alia has 18.11 and 25.11, he has 18.11 -> the dates are NOT the same ->
    ``sameDates`` false, ``dayLine`` «2 ученика — даты у них разные», the title is the same one; the money role has the line of the calculation, the teacher has no sum."""
    g, alia, full = alia_world(world, fixed_today)
    fixed_today(D(2026, 11, 12))
    r = owner(world).post(f"{API}/org/memberships/{membership(world, full, g).id}/pauses", json={"first_day": "2026-11-24", "last_day": "2026-11-26", "reason": "Болезнь"})
    assert r.status_code == 201, r.text
    probe = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", dry=True)["newLessons"]
    assert probe["sameDates"] is False and probe["students"] == 2
    assert probe["headline"] == "Этим ученикам месяц уже начислен — новые уроки в него не вошли" and probe["dayLine"] == f"2{NB}ученика{NB}— даты у них разные"
    taught = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", dry=True, who=make_client(world, user=world.teacher))["newLessons"]
    assert taught["dayLine"] == probe["dayLine"] and not {"calcText", "calcTextDay", "paidLabel"} & set(taught)


def preview_world(world, fixed_today, *, paid_sum=None, individual=None, pause=False):
    """«5А», the student of 28.10; ``paid_sum`` paid 03.11; ``individual``: his price since 01.11; ``pause``: a pause 16.11-18.11 (after the day of leaving)."""
    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Тимур", D(2026, 10, 28))
    if paid_sum:
        paid(world, fixed_today, s, g, paid_sum, D(2026, 11, 3))
    fixed_today(D(2026, 11, 4))
    if individual:
        r = owner(world).put(f"{API}/org/memberships/{membership(world, s, g).id}/price-override", json={"amount": individual, "valid_from": "2026-11-01", "reason": "По договорённости", "confirm_unusual": True})
        assert r.status_code == 200, r.text
    if pause:
        r = owner(world).post(f"{API}/org/memberships/{membership(world, s, g).id}/pauses", json={"first_day": "2026-11-16", "last_day": "2026-11-18", "reason": "Болезнь"})
        assert r.status_code == 201, r.text
    fixed_today(D(2026, 11, 12))
    return g, s


def recalc_texts(m):
    """The lines of the recalculation of the month as the screen gets them now (``recalc.lines[].text``): they go FIRST in ``details``, word for word; none - none."""
    return [x["text"] for x in (m["recalc"] or {}).get("lines", [])]


def test_t3_1_the_debt_state_words_and_details(world, fixed_today):
    """T3, debt.  Nothing paid; the price of the student 600 000 since 01.11 (a month of 8 lessons: 75 000 a lesson); leaving Thu 12.11 16:30 = 4 lessons x 75 000 = 300 000 unpaid -> «Останется долг 300 000 сум», «Оставить долг» (the whole
    unpaid sum is a debt), «оплатить можно и после ухода», «Простить 300 000 сум»; the reference lines: «Индивидуальная цена 600 000 сум», «Пауза 16.11–18.11»; the prior fields stay."""
    g, s = preview_world(world, fixed_today, individual=600_000, pause=True)
    m = window(world, g, s)
    assert m["money"]["unpaid"] == 300_000 and m["money"]["debt_amount"] == 300_000
    assert m["debtLine"] == f"Останется долг 300{NB}000{NB}сум" and m["keepLabel"] == "Оставить долг" and m["keepHint"] == "оплатить можно и после ухода" and m["forgiveLabel"] == f"Простить 300{NB}000{NB}сум"
    assert m["recalc"] and m["recalc"]["lines"] and "→" in m["recalc"]["lines"][0]["text"]          # the debt world has a recalculation of November
    assert m["details"] == [*recalc_texts(m), f"Индивидуальная цена 600{NB}000{NB}сум", "Пауза 16.11–18.11"] and m["details"][0] == m["recalc"]["lines"][0]["text"]
    assert m["allowed"] == ["keep", "writeoff"] and m["has_open_balance"] is True and m["effects"]["stays"][0]["code"] == "debt"          # the old fields are the same


def test_t3_2_the_refund_state_has_no_words_of_a_debt_and_keeps_the_details(world, fixed_today):
    """T3, refund.  Paid the whole month 800 000, leaving after 4 of 8 lessons = 400 000 charged -> 400 000 to refund, no debt: no ``debtLine`` / ``keepLabel`` / ``keepHint`` / ``forgiveLabel`` (null); the pause
    stays in ``details``."""
    g, s = preview_world(world, fixed_today, paid_sum=800_000, pause=True)
    m = window(world, g, s)
    assert m["money"]["refundable"] == 400_000 and m["money"]["unpaid"] == 0
    assert {k: m[k] for k in WORDS} == {k: None for k in WORDS} and m["details"] == [*recalc_texts(m), "Пауза 16.11–18.11"]


def test_t3_3_nothing_to_settle_gives_no_words_and_an_empty_list(world, fixed_today):
    """T3, no money.  Paid exactly what the 4 lessons cost (400 000): no debt, no advance, no pause -> no words and ``details`` is an empty list."""
    g, s = preview_world(world, fixed_today, paid_sum=400_000)
    m = window(world, g, s)
    assert m["money"]["unpaid"] == 0 and m["money"]["refundable"] == 0
    assert {k: m[k] for k in WORDS} == {k: None for k in WORDS} and m["details"] == recalc_texts(m) and len(m["details"]) == 1


def test_t3_4_a_role_without_the_right_gets_no_sum_in_any_word(world, fixed_today):
    """T3, the role without the money right (an admin without the switch).  The same debt world: ``money`` is null, the four words are null, the reference lines carry no sum («Индивидуальная цена», the pause)."""
    g, s = preview_world(world, fixed_today, individual=600_000, pause=True)
    m = window(world, g, s, who=make_client(world, user=world.admin))
    assert m["money"] is None and {k: m[k] for k in WORDS} == {k: None for k in WORDS}
    assert m["recalc"] is None and m["details"] == ["Индивидуальная цена", "Пауза 16.11–18.11"] and "000" not in str(m["details"])


def test_t5_p3_a_slot_that_is_not_in_the_schedule_measures_the_whole_book(world, fixed_today):
    """T5 П3.  The world of П3-1 (the sheet of December saved 02.01, CLOSED).  The day the series begins: the slot is in the schedule -> its ``validFrom`` 18.11 (the measure starts in November); the slot is taken out of the
    schedule (the record of the decision stays) -> ``None`` (the whole book: the old «today» = 05.01 would skip December).  The decision over the vanished slot then goes through the road of the product: the state is checked
    in BOTH outcomes against the state AFTER the slot went (the removal itself moved December): 200 (the vanished slot has no lessons: nothing moves further) or 409 PERIOD_CLOSED (it moved: the decision stays «платно»)."""
    from datetime import date

    from src.auth.series_decisions import SeriesDecisions
    from src.auth.service import AuthService
    from src.models.auth import Group

    g, alia, wed = december_world(world, fixed_today, "paid")
    save_month(world, "2026-12")
    sd = SeriesDecisions(AuthService(world.db))
    group = world.db.get(Group, g.id)
    assert sd._first_day(group, wed) == date(2026, 11, 18)
    set_schedule(world, TT, g)
    world.db.expire_all()
    assert sd._first_day(world.db.get(Group, g.id), wed) is None
    fixed_today(D(2027, 1, 5))
    was = (total_of(world, "2026-12"), sheet_of(world, "2026-12")["stale"])          # taking the slot out of the schedule moved December itself (the lessons of the slot are gone): the decision is judged against THAT state
    r = owner(world).post(f"{API}/org/groups/{g.id}/series/{wed}/decision", json={"students": "free"})
    if r.status_code == 200:
        assert row_of(world, g, wed).students == "free" and (total_of(world, "2026-12"), sheet_of(world, "2026-12")["stale"]) == was
    else:
        assert r.status_code == 409 and r.json()["detail"]["code"] == "PERIOD_CLOSED" and r.json()["detail"]["month"] == "2026-12"
        assert row_of(world, g, wed).students == "paid" and (total_of(world, "2026-12"), sheet_of(world, "2026-12")["stale"]) == was


def test_t3_5_the_probe_of_the_archive_gives_the_same_words(world, fixed_today):
    """T3, the archive of a student (the same block of the screen): ``GET /org/students/{id}/archive-preview`` goes through the same ``_preview`` (kind «archive») -> the same debt world gives the same five fields and the
    same ``details`` (the recalculation first); a role without the right: no words."""
    g, s = preview_world(world, fixed_today, individual=600_000, pause=True)
    leave_m = window(world, g, s)
    with clock_at("16:30"):
        arch = owner(world).get(f"{API}/org/students/{s.id}/archive-preview")
        plain = make_client(world, user=world.admin).get(f"{API}/org/students/{s.id}/archive-preview")
    assert arch.status_code == 200 and plain.status_code == 200, arch.text
    m = arch.json()["memberships"][0]
    assert {k: m[k] for k in (*WORDS, "details")} == {k: leave_m[k] for k in (*WORDS, "details")} and m["debtLine"]
    p = plain.json()["memberships"][0]
    assert {k: p[k] for k in WORDS} == {k: None for k in WORDS} and "000" not in str(p["details"])
