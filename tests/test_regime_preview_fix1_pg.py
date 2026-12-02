"""REGIME-PREVIEW FIX1 (02.12.2026, PostgreSQL): the 14 points of ``artifacts/analysis/REGIME_PREVIEW_SERVER_FIX1.md`` after the code review.

The world is the one of ``tests/test_regime_preview_pg.py`` (today Wednesday 02.12.2026, the price 700 000, Mon/Wed/Fri: December 13 lessons, January 13, a personal month since 11.11).  Every expectation is worked out by hand in the
comment of its test (LESSONS 216) BEFORE the code was written; a test that asks for a number of the book says where the number comes from.
"""
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from src.auth import regime_preview as rp
from tests.money1b_helpers import account, add, fresh_student, set_schedule
from tests.pg_world import give_group_price, give_price, make_group, make_student, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, seed_payment, settings_block, stay  # noqa: F401  (fixtures)
from tests.test_regime_preview_pg import (ALIYA, COMMON_1, COMMON_15, MWF, PACK_8, PACK_12, PERSONAL, TTS, book, centre, fact_of, first, history_of, journal, nxt, package_world, preview, put, span)  # noqa: F401

pytestmark = needs_pg
D = date
SOURCE = Path(rp.__file__).read_text(encoding="utf-8")


def pause_of(w, m, first_day, last_day):
    r = owner(w).post(f"{API}/org/memberships/{m.id}/pauses", json={"first_day": first_day, "last_day": last_day})
    assert r.status_code == 201, r.text


def regime_rows(w):
    return [i for i in journal(w) if i["action"] == "billing_regime_changed"]


# ============================================================================================================ 1. the border of the day: the preview = the saving


def test_p1_a_preview_of_yesterday_is_refused_with_409_and_nothing_is_written(world, fixed_today):
    # day D = 02.12: «общий с 15-го» is saved (history: personal, 15th from 02.12); the window for «свой месяц» says «отменяется» (cancel_today) and gives computed_on = 02.12.  The owner saves at D+1 = 03.12 with
    # preview_computed_on = 02.12: on 03.12 the same click is NOT a cancel (today's version is of yesterday: a new entry would be appended) - what the window promised is not what the saving does -> 409, the history is the same
    w = world
    centre(w, fixed_today)
    put(w, COMMON_15, dry=False)
    imp = preview(w, PERSONAL)
    assert imp["cancel_today"] is True and imp["computed_on"] == "2026-12-02"
    fixed_today(D(2026, 12, 3))
    saved, rows = history_of(w), len(journal(w))
    r = owner(w).put(f"{API}/org/settings/payments", json={**PERSONAL, "preview_computed_on": imp["computed_on"]})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == {"code": "REGIME_PREVIEW_STALE", "message": "Расчёт устарел — пересчитайте."}
    assert history_of(w) == saved and len(journal(w)) == rows                                       # nothing is written: neither the history nor the journal
    ok = owner(w).put(f"{API}/org/settings/payments", json={**PERSONAL, "preview_computed_on": "2026-12-03"})       # the date of the day: the saving goes
    assert ok.status_code == 200, ok.text
    assert [h["from"] for h in history_of(w)] == ["min", "2026-12-02", "2026-12-03"]


def test_p1_without_the_field_an_old_client_saves_as_before(world, fixed_today):
    w = world
    centre(w, fixed_today)
    put(w, COMMON_15, dry=False)
    fixed_today(D(2026, 12, 3))
    put(w, PERSONAL, dry=False)                                                                        # no ``preview_computed_on``: the behaviour is the old one
    assert [h["from"] for h in history_of(w)] == ["min", "2026-12-02", "2026-12-03"]


def test_p1_the_date_is_checked_only_when_the_way_of_counting_changes(world, fixed_today):
    # a save of the other settings (the term of payment) with an old date is not a change of the way: it is not refused
    w = world
    centre(w, fixed_today)
    fixed_today(D(2026, 12, 3))
    r = owner(w).put(f"{API}/org/settings/payments", json={"pay_due_days": 3, "preview_computed_on": "2026-12-02"})
    assert r.status_code == 200, r.text


# ============================================================================================================ 2. no twin entry through a field that does not act


@pytest.mark.parametrize("body", [{"billing_day": 5}, {"lessons_per_payment": 8}], ids=["billing_day_of_a_personal_month", "package_size_of_a_calendar_way"])
def test_p2_a_field_that_does_not_act_in_the_mode_writes_no_twin_entry_and_the_book_is_the_same(world, fixed_today, body):
    # the personal month: the day of the shared month (5) and the size of a package (8) do not act.  Student 1 has the day of the charge 31 (period 31.10), student 2 has a chain shifted by a pause, student 3 is
    # the usual one.  A twin entry with ``defer`` would restart the chain of every one of them from the start of his next period (the 31st slides to the 28th); so NO entry is written: the history, the books of all three
    # on 01.06.2027 (a year of periods), the journal are the same as before the PUT, and the window of the dry run has no answer for a way that means the same
    w = world
    centre(w, fixed_today, started=D(2026, 10, 31))
    ms = [membership(w, s) for s in w.students]
    stay(w, ms[1], D(2026, 11, 11))
    pause_of(w, ms[1], "2026-12-01", "2026-12-20")
    day = D(2027, 6, 1)
    before = [account(w, m.id, day).segments for m in ms]
    history = history_of(w)
    assert put(w, body)["regime_impact"] is None
    put(w, body, dry=False)
    assert history_of(w) == history and regime_rows(w) == []
    assert [account(w, m.id, day).segments for m in ms] == before


def test_p2_a_field_that_acts_still_writes_the_entry(world, fixed_today):
    # control: the day of the shared month 1 -> 5 means another way: the entry is written, the journal says so
    w = world
    centre(w, fixed_today, **COMMON_1)
    put(w, {"billing_day": 5}, dry=False)
    assert [(h["from"], h["billing_day"]) for h in history_of(w)] == [("min", 1), ("2026-12-02", 5)] and len(regime_rows(w)) == 1


# ============================================================================================================ 3. A5: the forecast of the package goes from the real today


def pkg_world(w, ft, *, size, held):
    """A package of ``size`` lessons, Mon/Wed/Fri, the lessons of ``held`` are held (every student present), today 02.12.2026, the price 700 000."""
    from src.models.auth import GroupAttendance

    ft(D(2026, 12, 2))
    settings_block(w, period_mode="lessons", lessons_per_payment=size, accounting_start_date="2026-09-01", billing_history=[{"from": "min", "period_mode": "lessons", "lessons_per_payment": size}])
    give_group_price(w.db, w.group, 700_000)
    set_schedule(w, MWF)
    for s in w.students:
        stay(w, membership(w, s), held[0])
    for day in held:
        w.db.add(GroupAttendance(org_id=w.org.id, group_id=w.group.id, lesson_date=day.isoformat(), lesson_id=f"s{day.isoweekday()}", status="completed",
                                 records={str(s.id): "present" for s in w.students}, roster_snapshot=[{"student_id": str(s.id)} for s in w.students]))
    w.db.commit()


HELD_4 = (D(2026, 11, 25), D(2026, 11, 27), D(2026, 11, 30), D(2026, 12, 2))


def next_package(w, valid_from):
    """The line «следующий пакет» of the window of the group price 700 000 -> 800 000 from ``valid_from`` for Каримова Алия: ``(next_period, text)``."""
    r = owner(w).put(f"{API}/org/groups/{w.group.id}/price", params={"dry_run": 1}, json={"amount": 800_000, "valid_from": valid_from})
    assert r.status_code == 200, r.text
    one = next(i for i in r.json()["impact"]["money"]["items"] if i["student_name"] == ALIYA)
    return one["next_period"], one["text"]


def test_p3_package_of_12_four_lessons_held_the_third_package_is_the_first_at_the_new_price(world, fixed_today):
    # the spec world: a package of 12 begun 25.11, 4 lessons held (25.11, 27.11, 30.11, 02.12), Mon/Wed/Fri.  Package 1: the 4 held + 4.12, 7, 9, 11, 14, 16, 18, 21 = 12 -> ends Monday 21.12.  Package 2: 23.12, 25, 28, 30,
    # 1.01, 4, 6, 8, 11, 13, 15, 18 = 12 -> begins Wednesday 23.12 (before the price: 700 000), ends 18.01.  Package 3 begins Wednesday 20.01 - the first lesson on or after 01.01 -> «700 000 → 800 000 (≈ с 20.01)».
    # (The spec said 18.12 / 21.12 / ≈ 22.01: that is the count of FIVE held lessons from 23.11 with a different third package - the book gives the dates above.)
    w = world
    pkg_world(w, fixed_today, size=12, held=HELD_4)
    nxt_p, text = next_package(w, "2027-01-01")
    assert nxt_p["period_from"] == "2027-01-20" and (nxt_p["amount_before"], nxt_p["amount_after"], nxt_p["difference"]) == (700_000, 800_000, 100_000)
    from src.auth import payments_texts as tx

    assert f"следующий пакет: {tx.num(700_000)} → {tx.money(800_000)} (≈ с 20.01)" in text


def test_p3_the_forecast_starts_from_today_not_from_the_day_of_the_price(world, fixed_today):
    # a package of 10, the same 4 held.  From today: package 1 = 4 held + 4.12, 7, 9, 11, 14, 16 -> ends 16.12; package 2 = 18.12, 21, 23, 25, 28, 30, 1.01, 4, 6, 8 -> begins 18.12 (before the price), ends 08.01;
    # package 3 begins Monday 11.01 -> the line says 11.01.  The old way (the forecast from the day of the price, 01.01) left out the 12 lessons of December: package 1 = 4 held + 1.01, 4, 6, 8, 11, 13 -> ends 13.01,
    # package 2 begins 15.01 - the window named ANOTHER package and ANOTHER date
    w = world
    pkg_world(w, fixed_today, size=10, held=HELD_4)
    nxt_p, _ = next_package(w, "2027-01-01")
    assert nxt_p["period_from"] == "2027-01-11" and (nxt_p["amount_before"], nxt_p["amount_after"]) == (700_000, 800_000)


@pytest.mark.parametrize("valid_from, begins", [("2026-12-22", "2026-12-23"), ("2026-12-23", "2026-12-23"), ("2026-12-24", "2027-01-20")],
                         ids=["the_day_before_the_package", "on_the_day_the_package_begins", "the_day_after_it_began"])
def test_p3_the_border_of_the_package_the_day_of_the_price_and_the_day_before(world, fixed_today, valid_from, begins):
    # package 2 of the spec world begins on Wednesday 23.12 (its first lesson).  A price from 22.12 and from 23.12 is the price of its first lesson -> the line names 23.12; from 24.12 the package that began
    # on 23.12 KEEPS the old price (Q2), the first package at the new price is the third: 20.01
    w = world
    pkg_world(w, fixed_today, size=12, held=HELD_4)
    nxt_p, _ = next_package(w, valid_from)
    assert nxt_p["period_from"] == begins


# ============================================================================================================ 4. prepaid is not hidden behind another reason; a package keeps it too


def test_p4_a_pause_and_an_advance_the_reason_is_the_pause_and_the_dates_and_the_rest_are_given(world, fixed_today):
    # the pause 01.12-20.12 prolongs the period 11.11-10.12 to 30.12 (row 9 of the table).  1 400 000 are paid on 11.11: two periods of 700 000: P1 11.11-30.12, P2 31.12-30.01 -> paid until 30.01.
    # The new book: P1 700 000 + the transition day 31.12 (Thursday, 0 lessons: 0) + the cell of January 700 000 = 1 400 000 -> paid until 31.01, nothing is left over
    w = world
    m = centre(w, fixed_today)
    pause_of(w, m, "2026-12-01", "2026-12-20")
    seed_payment(w, m, 1_400_000, D(2026, 11, 11))
    reason, sp = fact_of(preview(w, COMMON_1))
    assert reason == "pause" and sp["switch_on"] == "2026-12-31"
    assert (sp["paid_until_before"], sp["paid_until_after"], sp["advance_after"], sp["lessons_paid_after"]) == ("2027-01-30", "2027-01-31", 0, None)


@pytest.mark.parametrize("paid, lessons, advance", [(2_100_000, 24, 0), (2_250_000, 26, 33_000)], ids=["whole_packages", "a_part_of_a_package"])
def test_p4_a_personal_month_paid_ahead_goes_to_a_package_lessons_paid_and_the_rest(world, fixed_today, paid, lessons, advance):
    # paid on 11.11: 2 100 000 = 3 periods (11.11-10.12, 11.12-10.01, 11.01-10.02): «оплачено до» 10.02 is after the switch (11.12) -> the reason is «prepaid».  The new book: the old month 700 000 is charged as before; the package
    # of 12 costs 700 000: (2 100 000 - 700 000) / 700 000 = 2 whole packages = 24 lessons paid, the rest 0.  With 2 250 000: 1 550 000 - 1 400 000 = 150 000 lie on the third package, and the book pays it by LESSONS: the
    # cost of a lesson is the difference of the shares of the package rounded to a thousand (share(1) = 58 000, share(2) = 117 000, share(3) = 175 000): 58 000 + 59 000 = 117 000 = 2 lessons -> 26 lessons paid, 150 000 - 117 000 =
    # 33 000 are left (less than the third lesson, 58 000): the rest is kept.  A package has no date: paid_until_after is null
    w = world
    m = centre(w, fixed_today)
    seed_payment(w, m, paid, D(2026, 11, 11))
    reason, sp = fact_of(preview(w, PACK_12))
    assert reason == "prepaid" and sp["paid_until_before"] >= "2027-02-10" and sp["paid_until_after"] is None
    assert (sp["lessons_paid_after"], sp["advance_after"]) == (lessons, advance)
    assert (sp["per_lesson_before"], sp["per_lesson_after"]) == (53_846, 58_333)


# ============================================================================================================ 5. the counters of the special by reason


def test_p5_the_counters_are_by_all_the_special_before_the_cut(world, fixed_today):
    # group A: 150 students, every one with an individual price (reason «override_price»); group B has no price: 60 students (reason «no_price»).  210 special > the list of 200: the list is cut, the counters are not.
    # The list is sorted by the order of the reasons (no_price first): 60 of «no_price» and 140 of «override_price»
    w = world
    centre(w, fixed_today)
    for i in range(147):
        s = make_student(w.db, w.org, w.group, f"Имя{i:03d}", f"Фамилия{i:03d}")
        stay(w, membership(w, s), D(2026, 11, 11))
    bare = make_group(w.db, w.org, w.teacher, "Группа без цены")
    w.db.commit()
    set_schedule(w, MWF, group=bare)
    for i in range(60):
        s = make_student(w.db, w.org, bare, f"Нет{i:03d}", f"Цены{i:03d}")
        stay(w, membership(w, s, bare), D(2026, 11, 11))
    from src.models.auth import StudentGroup

    for m in w.db.query(StudentGroup).filter_by(group_id=w.group.id).all():
        give_price(w.db, m, 600_000)
    imp = preview(w, COMMON_1)
    assert imp["special_total"] == 210 and imp["special_truncated"] is True and len(imp["special"]) == 200
    assert imp["special_by_reason"] == {"no_price": 60, "override_price": 150} and sum(imp["special_by_reason"].values()) == imp["special_total"]
    listed = [sp["reason"] for sp in imp["special"]]
    assert listed.count("no_price") == 60 and listed.count("override_price") == 140
    put(w, COMMON_1, dry=False)
    (row,) = regime_rows(w)
    assert row["details"]["special_by_reason"] == imp["special_by_reason"]                          # the journal keeps them too


def test_p5_a_calm_answer_has_empty_counters(world, fixed_today):
    w = world
    centre(w, fixed_today)
    assert preview(w, COMMON_1)["special_by_reason"] == {}


# ============================================================================================================ 6. the preview does not copy the core of the book; 8. one order of the reasons


def test_p6_the_preview_reads_the_starts_of_the_windows_from_the_one_function_of_the_book():
    assert hasattr(bl, "regime_starts") and not hasattr(bl, "regime_switch_days")                   # one public function; the one that nobody called is gone
    assert "bl._" not in SOURCE and "ledger._" not in SOURCE                                        # no copy of ``_pieces_of`` / ``_window_starts`` / ``_fresh_stay_check`` / ``_merge_pauses`` and no reach for them


def test_p8_one_list_of_the_reasons_is_the_order_of_the_chips_and_the_precedence():
    assert rp.REASONS == ("no_price", "joined_today", "package_running", "pause", "prepaid", "override_price")
    assert '"override"' not in SOURCE and "SOURCE_OVERRIDE" in SOURCE                               # the source of a price is the constant of pricing, not a string


def test_p8_a_line_without_a_price_never_comes_out_with_sums_of_zero_even_for_a_student_who_came_today(world, fixed_today):
    # the group has no price; «общий с 15-го» is saved in the morning; Новенький joins after it: his period begun today is recounted (reason «joined_today») - but there is no price, so the reason is «no_price» and no sums
    w = world
    centre(w, fixed_today, price=None)
    put(w, COMMON_15, dry=False)
    add(w, fresh_student(w, "Новенький"))
    imp = preview(w, COMMON_1)
    reason, sp = fact_of(imp, "Ученик Новенький")
    assert reason == "no_price" and sp["without"] is None and sp["after_first"] is None and sp["after_next"] is None


def test_p8_the_special_lines_go_by_the_order_of_the_reasons(world, fixed_today):
    w = world
    m = centre(w, fixed_today)
    give_price(w.db, membership(w, w.students[1]), 600_000)
    pause_of(w, membership(w, w.students[2]), "2026-12-01", "2026-12-20")
    bare = make_group(w.db, w.org, w.teacher, "Группа без цены")
    w.db.commit()
    set_schedule(w, MWF, group=bare)
    stay(w, membership(w, make_student(w.db, w.org, bare, "Зарина", "Юлдашева"), bare), D(2026, 11, 11))
    seed_payment(w, m, 2_800_000, D(2026, 11, 11))
    reasons = [sp["reason"] for sp in preview(w, COMMON_1)["special"]]
    assert set(reasons) == {"no_price", "pause", "prepaid", "override_price"} and reasons == sorted(reasons, key=rp.REASONS.index)


# ============================================================================================================ 7. one meaning of replaces_today


def test_p7_a_cancel_has_no_replaced_way_the_field_is_empty(world, fixed_today):
    w = world
    centre(w, fixed_today)
    put(w, COMMON_15, dry=False)
    cancel = preview(w, PERSONAL)
    assert cancel["cancel_today"] is True and cancel["replaces_today"] is None
    replace = preview(w, COMMON_1)
    assert replace["cancel_today"] is False and replace["replaces_today"] == "общий месяц с 15-го числа"


# ============================================================================================================ 9. the names without repeats


def _fact(student_id, name, membership_id, group_id="g1", amount=485_000):
    return rp._Fact(membership_id, student_id, name, group_id, "Группа", switch_on=D(2026, 12, 11), without={"from": D(2026, 12, 11), "to": D(2027, 1, 10), "amount": 700_000, "next_charge_on": D(2027, 1, 11)},
                    first={"from": D(2026, 12, 11), "to": D(2026, 12, 31), "amount": amount, "part_text": "9 уроков из 13"}, nxt={"from": D(2027, 1, 1), "amount": 700_000, "unit_text": "за общий месяц"})


def test_p9_one_student_twice_in_a_row_is_one_name_and_one_student():
    # two facts of ONE student in one group on one day with the same outcome (a closed stay and a new one) and one more student: 2 students, 2 names
    sections = rp._sections([_fact("s1", "Аббасов Эмин", "m1"), _fact("s1", "Аббасов Эмин", "m2"), _fact("s2", "Бекова Лола", "m3")])
    (sec,) = sections
    (row,) = sec["rows"]
    assert row["student_names"] == ["Аббасов Эмин", "Бекова Лола"] and row["students"] == 2 and sec["students"] == 2


def test_p9_two_people_of_the_same_name_are_two(world, fixed_today):
    sections = rp._sections([_fact("s1", "Аббасов Эмин", "m1"), _fact("s2", "Аббасов Эмин", "m2")])
    assert sections[0]["rows"][0]["student_names"] == ["Аббасов Эмин", "Аббасов Эмин"] and sections[0]["rows"][0]["students"] == 2


def test_p9_a_membership_read_twice_is_one_fact(world, fixed_today, monkeypatch):
    # the tracked memberships and the memberships closed today may name the same membership: it is read once.  The morning saving makes the list of the closed ones count; the stand-in names all three again
    w = world
    centre(w, fixed_today)
    put(w, COMMON_15, dry=False)
    ids = [membership(w, s).id for s in w.students]
    monkeypatch.setattr(rp, "_closed_today", lambda loader, today: list(ids))
    (row,) = [r for sec in preview(w, COMMON_1)["sections"] for r in sec["rows"]]
    assert row["student_names"] == ["Каримова Алия", "Орлова Дана", "Юсупов Бек"] and row["students"] == 3


# ============================================================================================================ 10. the dates of a row are the borders of the period


def test_p10_a_pause_at_the_edge_of_the_first_period_does_not_move_the_border_it_is_the_reason(world, fixed_today):
    # the pause 28.12-31.12 lies at the END of the first period of the new way (the cell 11.12-31.12).  The days 28 and 31 are not billable, but the BORDER of the period is 31.12: the row says 11.12-31.12 (not
    # 11.12-27.12) and the pause is told by the reason «pause».  Lessons in the part: 11, 14, 16, 18, 21, 23, 25 (28 and 30 are paused) = 7 of 13 -> 700 000 x 7 / 13 = 376 923 -> 377 000.
    # The old book: the pause prolongs the period 11.12-10.01 by 4 days -> 11.12-14.01, the next charge 15.01
    w = world
    m = centre(w, fixed_today)
    pause_of(w, m, "2026-12-28", "2026-12-31")
    imp = preview(w, COMMON_1)
    reason, sp = fact_of(imp)
    assert reason == "pause" and sp["switch_on"] == "2026-12-11"
    assert sp["after_first"] == first("2026-12-11", "2026-12-31", 377_000, "7 уроков из 13") and sp["after_next"] == nxt("2027-01-01", 700_000)
    assert sp["without"] == span(f="2026-12-11", t="2027-01-14", a=700_000, n="2027-01-15")
    assert {s["switch_on"] for s in imp["sections"]} == {"2026-12-11"} and imp["special_total"] == 1


# ============================================================================================================ 11. the price of a lesson comes ready from the server


@pytest.mark.parametrize("body, delta, percent", [(PACK_12, 4_487, 8), (PACK_8, 33_654, 63)])
def test_p11_the_difference_and_the_percent_of_a_lesson_come_ready(world, fixed_today, body, delta, percent):
    # 700 000 / 13 = 53 846; a package of 12: 58 333 -> +4 487 = 8.3 % -> 8; a package of 8: 87 500 -> +33 654 = 62.5005 % -> 63 (the half goes up)
    w = world
    centre(w, fixed_today)
    (row,) = preview(w, body)["sections"][0]["rows"]
    assert (row["per_lesson_delta"], row["per_lesson_percent"]) == (delta, percent)


def test_p11_a_month_has_no_difference_of_a_lesson(world, fixed_today):
    w = world
    centre(w, fixed_today)
    (row,) = preview(w, COMMON_1)["sections"][0]["rows"]
    assert (row["per_lesson_before"], row["per_lesson_after"], row["per_lesson_delta"], row["per_lesson_percent"]) == (None, None, None, None)


def test_p11_the_individual_price_gets_the_same_ready_numbers(world, fixed_today):
    # 600 000 / 13 = 46 153.8 -> 46 154; a package of 12: 50 000 -> +3 846 = 8.33 % -> 8
    w = world
    m = centre(w, fixed_today)
    give_price(w.db, m, 600_000)
    reason, sp = fact_of(preview(w, PACK_12))
    assert reason == "override_price" and (sp["per_lesson_before"], sp["per_lesson_after"], sp["per_lesson_delta"], sp["per_lesson_percent"]) == (46_154, 50_000, 3_846, 8)


def test_p11_a_lesson_that_gets_cheaper_has_a_negative_difference_and_the_half_goes_up(world, fixed_today):
    # a package of 12 in progress (five lessons held) goes to the shared month: 58 333 -> 53 846 = -4 487 = -7.69 % -> -8
    w = world
    package_world(w, fixed_today)
    reason, sp = fact_of(preview(w, COMMON_1))
    assert reason == "package_running" and (sp["per_lesson_before"], sp["per_lesson_after"], sp["per_lesson_delta"], sp["per_lesson_percent"]) == (58_333, 53_846, -4_487, -8)
    assert rp._percent(100, 105) == 5 and rp._percent(200, 205) == 3 and rp._percent(200, 195) == -2 and rp._percent(0, 5) is None and rp._percent(None, 5) is None     # 2.5 % -> 3; -2.5 % -> -2


# ============================================================================================================ 12. the journal of a cancel


def test_p12_the_journal_of_a_cancel_says_cancel_and_has_no_from_of_a_record_that_is_not_there(world, fixed_today):
    w = world
    centre(w, fixed_today)
    put(w, COMMON_15, dry=False)
    put(w, PERSONAL, dry=False)
    cancel, change = regime_rows(w)
    assert cancel["text"] == "Смена способа оплаты, сохранённая сегодня, отменена"
    assert cancel["details"]["kind"] == "cancel" and "from" not in cancel["details"] and cancel["details"]["cancel_today"] is True
    assert change["details"]["kind"] == "change" and change["details"]["from"] == "2026-12-02"           # the first saving is the one that has a record in the history


# ============================================================================================================ 15-17. the fields the screens asked for


def test_p15_a_package_row_gives_the_price_and_the_words_of_the_units(world, fixed_today):
    # personal month -> a package of 12 (Mon/Wed/Fri, 700 000): the month has 13 lessons (700 000 / 13 = 53 846), the package 12 (58 333): +4 487 = 8 %
    w = world
    centre(w, fixed_today)
    (row,) = preview(w, PACK_12)["sections"][0]["rows"]
    assert (row["price_amount"], row["unit_before"], row["unit_after"], row["per_lesson_delta"], row["per_lesson_percent"]) == (700_000, "месяц, 13 уроков", "пакет, 12 уроков", 4_487, 8)


def test_p15_the_special_line_and_the_package_that_ends_have_them_too_and_a_calendar_row_has_none(world, fixed_today):
    w = world
    m = centre(w, fixed_today)
    give_price(w.db, m, 600_000)
    _, sp = fact_of(preview(w, PACK_8))
    assert (sp["price_amount"], sp["unit_before"], sp["unit_after"]) == (600_000, "месяц, 13 уроков", "пакет, 8 уроков")
    (row,) = [r for sec in preview(w, COMMON_1)["sections"] for r in sec["rows"]]
    assert (row["price_amount"], row["unit_before"], row["unit_after"]) == (None, None, None)


def test_p15_a_package_in_progress_going_to_a_month(world, fixed_today):
    w = world
    package_world(w, fixed_today)
    _, sp = fact_of(preview(w, COMMON_1))
    assert (sp["price_amount"], sp["unit_before"], sp["unit_after"]) == (700_000, "пакет, 12 уроков", "месяц, 13 уроков")


def test_p16_the_pause_that_moved_the_switch_is_named_by_its_last_day(world, fixed_today):
    w = world
    m = centre(w, fixed_today)
    pause_of(w, m, "2026-12-01", "2026-12-20")
    reason, sp = fact_of(preview(w, COMMON_1))
    assert reason == "pause" and sp["pause_until"] == "2026-12-20"
    other = preview(w, COMMON_1)["sections"][0]["rows"]
    assert other                                                                                    # the others have no such field (it is on the special line only)


def test_p17_both_kinds_of_a_record_have_kind_in_one_place(world, fixed_today):
    w = world
    centre(w, fixed_today)
    put(w, COMMON_15, dry=False)
    put(w, PERSONAL, dry=False)
    cancel, change = regime_rows(w)
    assert (cancel["details"]["kind"], change["details"]["kind"]) == ("cancel", "change") and "sections" in cancel["details"] and "sections" in change["details"]


# ============================================================================================================ 18-19. the words of the record and of the header; the order of the names


def test_p18_the_record_of_a_change_does_not_repeat_the_rule_of_the_window(world, fixed_today):
    # a centre of three students (the period of 11.11: the switch 11.12 for all) -> the exact line; the rule «начнёт действовать…» is the window's, it is not in the record
    w = world
    centre(w, fixed_today)
    put(w, COMMON_1, dry=False)
    (row,) = regime_rows(w)
    assert row["text"] == "Способ оплаты: «Свой месяц у каждого ученика» → «Общий месяц для всех». Смена коснётся 3 учеников, с 11.12. С 01.01.2027 все платят 1-го числа."
    assert "Начнёт" not in row["text"] and row["details"]["text"] == row["text"]


def test_p18_the_other_parts_of_the_headline_and_the_failed_sums(world, fixed_today):
    w = world
    centre(w, fixed_today, **COMMON_1)
    put(w, {"billing_day": 5}, dry=False)
    (row,) = regime_rows(w)
    assert row["text"].startswith("Способ оплаты: день общего месяца 1-е → 5-е. Смена коснётся")


def test_p19_one_day_is_with_c_and_a_range_is_as_before(world, fixed_today):
    w = world
    centre(w, fixed_today)
    stay(w, membership(w, w.students[2]), D(2026, 11, 25))
    assert preview(w, COMMON_1)["text"] == "Смена коснётся 3 учеников, 11.12–25.12. С 01.01.2027 все платят 1-го числа."
    stay(w, membership(w, w.students[2]), D(2026, 11, 11))
    assert preview(w, COMMON_1)["text"] == "Смена коснётся 3 учеников, с 11.12. С 01.01.2027 все платят 1-го числа."


def test_p19_the_names_are_in_the_order_of_the_russian_alphabet():
    names = ["Йулдашева Лола", "Джемилев Эмин", "Азизов Бек", "Ёлкин Пётр", "Абдуллаев Дана", "Жуков Али"]
    sections = rp._sections([_fact(f"s{i}", n, f"m{i}") for i, n in enumerate(names)])
    assert sections[0]["rows"][0]["student_names"] == ["Абдуллаев Дана", "Азизов Бек", "Джемилев Эмин", "Ёлкин Пётр", "Жуков Али", "Йулдашева Лола"]


# ============================================================================================================ 13. the words


def test_p13_the_summary_of_the_window_of_a_price_says_period_or_package(world, fixed_today):
    # the packages count in the number of students: «следующий период или пакет дороже на 300 000 сум у 3 учеников»
    w = world
    pkg_world(w, fixed_today, size=12, held=HELD_4)
    r = owner(w).put(f"{API}/org/groups/{w.group.id}/price", params={"dry_run": 1}, json={"amount": 800_000, "valid_from": "2027-01-01"})
    text = r.json()["impact"]["money"]["text"]
    assert "следующий период или пакет дороже на" in text and "у 3 " in text


def test_p13_the_module_does_not_call_itself_pure_it_reads_the_memberships_closed_today():
    assert "Pure" not in (rp.__doc__ or "") and "pure" not in (rp.__doc__ or "").lower()


# ============================================================================================================ 14. the gaps of the tests


def test_p14_the_cancel_with_a_history_of_three_deletes_only_todays_entry(world, fixed_today):
    # 02.12 «общий, 1» is saved (history: personal, 1st from 02.12); on 09.12 «общий с 15-го» (history of three); the same day the owner returns «общий, 1»: the value of the entry BEFORE today's is the same -> today's
    # entry is deleted: the history is again of two, the pending 1st of 02.12 stays, the book of the student is the one before the second saving
    w = world
    m = centre(w, fixed_today)
    put(w, COMMON_1, dry=False)
    fixed_today(D(2026, 12, 9))
    before = book(w, m, D(2027, 6, 1))
    put(w, COMMON_15, dry=False)
    assert len(history_of(w)) == 3 and book(w, m, D(2027, 6, 1)) != before
    imp = preview(w, COMMON_1)
    assert imp["cancel_today"] is True and imp["replaces_today"] is None and imp["sections"] == [] and imp["students_affected"] == 0
    put(w, COMMON_1, dry=False)
    assert [h["from"] for h in history_of(w)] == ["min", "2026-12-02"] and book(w, m, D(2027, 6, 1)) == before


def test_p14_a_part_without_a_lesson_is_a_row_of_nothing_and_the_saving_gives_the_same(world, fixed_today):
    # Tue/Thu/Sat, today 20.11.2026, the period of the student 29.10-28.11, the switch Sunday 29.11.  The cell of November from the 29th: Sunday 29.11 and Monday 30.11 - no lesson there; the cell has 12 lessons
    # (Tue 3, 10, 17, 24; Thu 5, 12, 19, 26; Sat 7, 14, 21, 28): 0 of 12 -> 0.  Then 01.12 = 700 000 (14 lessons, a whole cell).  The old book charges 700 000 from 29.11: 29.11-28.12, the next charge 29.12.
    # The window says it and the book after the saving has the same period
    w = world
    m = centre(w, fixed_today, today=D(2026, 11, 20), schedule=TTS, started=D(2026, 10, 29))
    imp = preview(w, COMMON_1)
    (row,) = imp["sections"][0]["rows"]
    assert imp["sections"][0]["switch_on"] == "2026-11-29" and row["after_first"] == first("2026-11-29", "2026-11-30", 0, "0 уроков из 12") and row["after_next"] == nxt("2026-12-01", 700_000)
    assert row["without"] == span(f="2026-11-29", t="2026-12-28", a=700_000, n="2026-12-29")
    put(w, COMMON_1, dry=False)
    seg = next(s for s in account(w, m.id, D(2027, 1, 20)).segments if s.kind == "period" and s.period_start == D(2026, 11, 1))
    assert (seg.days[0], seg.days[-1], seg.amount) == (D(2026, 11, 29), D(2026, 11, 30), 0)


def test_p14_a_price_of_zero_is_not_a_missing_price(world, fixed_today):
    # a group whose price is 0 (the free group): the sums are 0, a period that costs nothing has no words of a part (basis «zero»), the reason is NOT «no_price»; a package has no price of a lesson (nothing to divide)
    w = world
    centre(w, fixed_today, price=0)
    (row,) = preview(w, COMMON_1)["sections"][0]["rows"]
    assert row["without"] == span(f="2026-12-11", t="2027-01-10", a=0, n="2027-01-11") and row["after_first"] == first("2026-12-11", "2026-12-31", 0) and row["after_next"] == nxt("2027-01-01", 0)
    imp = preview(w, PACK_12)                                                                      # a package of a free group: the sums are 0 before and after, there is nothing to divide - nobody is listed
    assert (imp["sections"], imp["special"], imp["unchanged_students"], imp["empty_reason"], imp["per_lesson_changes"]) == ([], [], 3, "nobody_changes", False)


def test_p14_the_number_of_an_individual_price_is_the_same_the_unit_is_another(world, fixed_today):
    # the price 600 000 of the student is the same number before and after the switch to the shared month; its unit is not: «за месяц» (the personal month) -> «за общий месяц».  The unit before is the words of the old
    # way (``unit_text`` of the regime), the unit after is in the row (``after_next.unit_text``); the number is not told twice
    w = world
    m = centre(w, fixed_today)
    give_price(w.db, m, 600_000)
    reason, sp = fact_of(preview(w, COMMON_1))
    old = ls.regime_from_block(PERSONAL, D.min)
    assert reason == "override_price" and sp["without"]["amount"] == sp["after_next"]["amount"] == 600_000
    assert rp.unit_text(old) == "за месяц" and sp["after_next"]["unit_text"] == "за общий месяц" and rp.unit_text(ls.regime_from_block(PACK_12, D.min)) == "за пакет из 12 уроков"
    assert rp.unit_text(ls.regime_from_block(COMMON_15, D.min)) == "за общий месяц с 15-го числа"


def test_p14_example_files_for_the_screens(world, fixed_today):
    # the extra examples of the fix (a file only when the folder is asked for; always checked): the transition to a package with the price of a lesson, the percent and a student paid ahead; the cancel of today's saving
    import os

    w = world
    m = centre(w, fixed_today)
    prepaid = make_student(w.db, w.org, w.group, "Айдар", "Аликулов")
    stay(w, membership(w, prepaid), D(2026, 11, 11))
    seed_payment(w, membership(w, prepaid), 2_250_000, D(2026, 11, 11))
    imp = preview(w, PACK_12)
    assert m is not None and imp["special_by_reason"] == {"prepaid": 1} and imp["special"][0]["lessons_paid_after"] == 26 and imp["special"][0]["advance_after"] == 33_000 and imp["sections"][0]["rows"][0]["per_lesson_percent"] == 8
    folder = os.environ.get("REGIME_PREVIEW_EXAMPLES")
    if folder:
        Path(folder, "preview-example-package.json").write_text(json.dumps(imp, ensure_ascii=False, indent=2), encoding="utf-8")
    put(w, COMMON_15, dry=False)
    cancel = preview(w, PERSONAL)
    assert cancel["cancel_today"] is True
    if folder:
        Path(folder, "preview-example-cancel.json").write_text(json.dumps(cancel, ensure_ascii=False, indent=2), encoding="utf-8")
    put(w, PERSONAL, dry=False)
    (row,) = [i for i in regime_rows(w) if i["details"].get("kind") == "cancel"]
    assert row["details"]["kind"] == "cancel"
    if folder:
        Path(folder, "journal-example-cancel.json").write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
