"""PAY-DUE «Е», second part: the edges of the term and of the packages that had no test (PostgreSQL, through the routes of the product, numbers worked out by hand, the clock is moved explicitly).

World A (``pay_due_helpers.world``): Mon 12.10.2026, «Свой месяц», 600 000 each, Mon / Wed / Fri, term 5 days: A joined 01.10 (D 05.10: a debt), B 06.10 (D 10.10: a debt), C 09.10 (D 13.10: «к оплате»).
World B (packages): ``period_mode = lessons`` of 8 lessons for 600 000 = 75 000 a lesson; the unpaid lessons are the held ones: Fri 02.10, Mon 05.10, Wed 07.10 (3 x 75 000)."""
from datetime import date

from tests.money1b_helpers import add, fresh_student, hold_lessons
from tests.ops_helpers import new_group
from tests.payf_helpers import slots
from tests.pay_due_helpers import API, D, client, put_settings, status_page, summary, world, clock, pg_session, needs_pg  # noqa: F401  (fixtures)
from tests.pg_world import give_group_price

pytestmark = needs_pg


def row_of(page, membership):
    (row,) = [r for r in page["items"] if r["membership_id"] == str(membership.id)]
    return row


def package_world(pg_session, clock, **block):
    w, g, st, ms = world(pg_session, clock, joins=(D(2026, 10, 1),), period_mode="lessons", lessons_per_payment=8, **block)
    hold_lessons(w, st[0], [D(2026, 10, 2), D(2026, 10, 5), D(2026, 10, 7)], group=g)
    return w, g, st, ms


def test_the_term_of_zero_and_of_fourteen_days_move_the_whole_centre_between_the_names(pg_session, clock):
    w, g, st, ms = world(pg_session, clock)
    put_settings(w, pay_due_days=0)                                    # a debt from the first day: C (D would be 13.10) is a debtor too
    s = summary(w)
    assert (s["debtors"], s["due_students"], s["debt_total"], s["due_total"]) == (3, 0, 1_800_000, 0)
    put_settings(w, pay_due_days=14)                                   # A: D = 14.10, B: 19.10, C: 22.10 - nobody owes yet
    s = summary(w)
    assert (s["debtors"], s["due_students"], s["debt_total"], s["due_total"]) == (0, 3, 0, 1_800_000)
    assert s["due_nearest"]["date"] == "2026-10-14"


def test_the_packages_with_m_zero_and_m_four(pg_session, clock):
    w, g, st, ms = package_world(pg_session, clock)
    put_settings(w, pay_due_lessons=0)                                 # M = 0: every unpaid lesson is a debt at once
    a = row_of(status_page(w, "all"), ms[0])
    assert (a["debt_amount"], a["due_amount"], a["state"]) == (225_000, 0, "debt")
    put_settings(w, pay_due_lessons=4)                                 # M = 4: all three are among the newest (the limit of 14 days: 02.10 + 14 = 16.10 has not come)
    a = row_of(status_page(w, "all"), ms[0])
    assert (a["debt_amount"], a["due_amount"], a["due_until"], a["state"]) == (0, 225_000, "2026-10-16", "to_pay")
    assert a["due_sub"] == "до 16.10"                                   # 17.8: 3 of the 4 allowed lessons are used - the day the oldest turns 14 days old
    put_settings(w, pay_due_lessons=2)                                 # M = 2: both allowed lessons are used - the NEXT held lesson makes the oldest of them a debt
    a = row_of(status_page(w, "all"), ms[0])
    assert (a["debt_amount"], a["due_amount"], a["due_sub"]) == (75_000, 150_000, "до следующего урока")
    put_settings(w, pay_due_lessons=4)
    clock.set("2026-10-17 09:00")                                      # the day after 02.10 + 14: the oldest is a debt whatever M says
    a = row_of(status_page(w, "all"), ms[0])
    assert (a["debt_amount"], a["due_amount"]) == (75_000, 150_000)


def test_a_package_participation_that_is_closed_owes_everything_at_once(pg_session, clock):
    w, g, st, ms = package_world(pg_session, clock)
    a = row_of(status_page(w, "all"), ms[0])
    assert (a["debt_amount"], a["due_amount"]) == (75_000, 150_000)    # before leaving: the newest two are «к оплате»
    from tests.waiting_lessons import resolve

    resolve(w)          # LEDGER-FREEZE Б3: the lessons that wait for a mark are resolved by the owner first (the old world never marked them)
    r = client(w, "owner").post(f"{API}/org/groups/{g.id}/students/{st[0].id}/leave", json={})
    assert r.status_code == 200, r.text
    a = row_of(status_page(w, "debtors", scope="all"), ms[0])
    assert (a["debt_amount"], a["due_amount"], a["state"]) == (225_000, 0, "debt")          # the stay is closed: the whole unpaid sum is a debt at once (К3а)


def test_a_transfer_of_a_package_student_makes_the_unpaid_lessons_of_the_old_group_a_debt(pg_session, clock):
    w, g, st, ms = package_world(pg_session, clock)
    other = new_group(w.db, w.org, w.ids, "G1", "Вторая", w.A, slots())
    give_group_price(w.db, other, 600_000, valid_from=D(2026, 1, 1))
    w.db.commit()
    add(w, st[0], group=other, mode="transfer", from_group_id=str(g.id))
    same_day = row_of(status_page(w, "debtors"), ms[0])
    assert (same_day["debt_amount"], same_day["due_amount"]) == (75_000, 150_000)    # the day of the transfer: the old stay lasts through it, the lessons are counted as before
    clock.set("2026-10-13 09:00")                                      # the next day the stay of the old group is closed
    old = row_of(status_page(w, "debtors"), ms[0])                     # the tabs of an unpaid sum read the closed participations too
    assert (old["debt_amount"], old["due_amount"], old["state"]) == (225_000, 0, "debt")     # К3а: the three lessons of a closed package stay are a debt, not «к оплате»


def package_names(w, m):
    """What the package participation says today: (debt, to pay, nearest day of «к оплате») from the list the administrator reads."""
    a = row_of(status_page(w, "all"), m)
    return a["debt_amount"], a["due_amount"], a["due_until"]


def test_a_switch_from_packages_to_the_calendar_makes_the_whole_unpaid_package_a_debt_from_the_day_of_the_save(pg_session, clock):
    """К3б.  A package of 3 lessons for 600 000 (200 000 a lesson), all three held (Fri 02.10, Mon 05.10, Wed 07.10) and unpaid; M = 2 (the default).  The owner switches the centre to the calendar on Mon 12.10 (09:00).
    A change takes effect from the moment of the save (the rule of fix 3, case 10): all the packages ended before the day of the switch (the three lessons are 02.10, 05.10, 07.10) and no lesson is counted on the day
    itself, so the transition is ON the day of the switch (it was the next day).  Right after the save EVERY unpaid lesson of the package is a debt, and the new calendar period (600 000 from 12.10, the term of
    5 days: 12.10 + 5 - 1 = to 16.10) is «к оплате».  The money of the package does not change across the switch (the names only), and the next day nothing changes again."""
    w, g, st, ms = world(pg_session, clock, joins=(D(2026, 10, 1),), period_mode="lessons", lessons_per_payment=3)
    hold_lessons(w, st[0], [D(2026, 10, 2), D(2026, 10, 5), D(2026, 10, 7)], group=g)
    assert package_names(w, ms[0]) == (200_000, 400_000, "2026-10-19")                 # 02.10 is out of the newest two; the oldest of the other two is 05.10: + 14 days
    put_settings(w, period_mode="calendar")                                            # saved on 12.10 09:00: the package window ends before that day, the calendar period starts on it
    assert package_names(w, ms[0]) == (600_000, 600_000, "2026-10-16")                 # was (200 000, 400 000, 19.10) until the next day: 3 lessons x 200 000 are a debt, the calendar 600 000 from 12.10 is due to 16.10
    clock.set("2026-10-12 23:50")
    assert package_names(w, ms[0]) == (600_000, 600_000, "2026-10-16")                 # the last minutes of the day: the same
    clock.set("2026-10-13 00:10")
    assert package_names(w, ms[0]) == (600_000, 600_000, "2026-10-16")                 # the next day nothing changes (the term is counted from the day of the switch, not from the next day)
    s = [r for r in client(w, "owner").get(f"{API}/org/memberships/{ms[0].id}/statement").json()["rows"] if r["type"] == "charge"]
    package, calendar = s
    assert (package["open_name"], package["open_amount"], [(p["name"], p["amount"]) for p in package["open_parts"]]) == ("debt", 600_000, [("debt", 600_000)])      # all three lessons, no «к оплате» part
    assert package["open_sub"] == "срок был 06.10"                                    # the term of the oldest lesson that left the newest two (07.10 - 1 day)
    assert (calendar["open_name"], calendar["open_amount"], calendar["open_sub"]) == ("due", 600_000, "до 16.10")         # the new calendar period: 12.10 + 5 days (the day of the switch is the first)
    total = summary(w)
    assert (total["debt_total"], total["due_total"], total["debtors"]) == (600_000, 600_000, 1)
    a = row_of(status_page(w, "debtors"), ms[0])
    assert (a["debt_amount"], a["due_amount"]) == (600_000, 600_000)                  # one participation, both names, the rows add up to the card
    # 17.2: the lessons are said of the PACKAGE part only; the calendar sum is not «N уроков», and the counters of the lessons do not belong to the whole sum
    assert "урок" in a["debt_text"] and "урок" not in a["due_text"], (a["debt_text"], a["due_text"])
    assert a["debt_lessons"] == 3 and a["due_lessons"] == {"used": 0, "limit": 2}
    assert "урок" not in a["due_also_text"] and "3 урока" in a["debt_also_text"]


def test_a_lesson_marked_after_the_fact_moves_the_names_and_a_held_lesson_cannot_be_cancelled_to_take_them_back(pg_session, clock):
    """Package of 8 lessons for 600 000 (75 000 a lesson), held and unpaid: Fri 02.10, Mon 05.10, Wed 07.10; M = 2, today Mon 12.10.  Through the routes of the product: the teacher opens the journal of Fri 09.10
    backwards and marks the lesson as held three days late - the fourth unpaid lesson pushes 05.10 out of the newest two: debt 150 000 (02.10, 05.10), «к оплате» 150 000 (07.10, 09.10) until 21.10 (07.10 + 14).
    «Урока не было» for the held lesson is refused (409), and nothing moves; a correction of the mark to «excused» does not take the lesson off the package either (the package counts the held lesson, not the
    presence): the product has NO road that returns the names, which is why the marking is the only step that changes them (found 20.11, in the final report)."""
    from tests.payf_helpers import lesson_id_on

    w, g, st, ms = package_world(pg_session, clock)
    before = package_names(w, ms[0])
    assert before == (75_000, 150_000, "2026-10-19")
    friday = D(2026, 10, 9)
    lesson = {"lessonDate": friday.isoformat(), "lessonId": lesson_id_on(friday)}
    opened = client(w, "owner").post(f"{API}/org/groups/{g.id}/attendance/reconcile", json=lesson)           # the day has passed: the journal of a lesson never begun is opened backwards
    assert opened.status_code == 200, opened.text
    assert package_names(w, ms[0]) == before                                            # opened, not held yet: nothing moves
    r = client(w, "owner").post(f"{API}/org/groups/{g.id}/attendance", json={**lesson, "status": "completed", "records": {str(st[0].id): "present"}, "expectedVersion": opened.json()["version"]})
    assert r.status_code == 200, r.text
    assert package_names(w, ms[0]) == (150_000, 150_000, "2026-10-21")
    total = summary(w)
    assert (total["debt_total"], total["due_total"], total["debtors"]) == (150_000, 150_000, 1)
    refused = client(w, "owner").post(f"{API}/org/groups/{g.id}/attendance", json={**lesson, "status": "cancelled", "records": {}, "cancellationReason": "Урока не было", "expectedVersion": r.json()["version"]})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "LESSON_ALREADY_STARTED"            # a held lesson is not cancelled
    assert package_names(w, ms[0]) == (150_000, 150_000, "2026-10-21")                                            # the refusal changed nothing


def test_17_5_the_term_of_zero_the_first_day_is_a_debt_without_overdue_words_and_the_next_day_says_one_day(pg_session, clock):
    w, g, st, ms = world(pg_session, clock, today="2026-10-09", joins=(D(2026, 10, 9),))                  # joined Fri 09.10, today the same day
    put_settings(w, pay_due_days=0)
    a = row_of(status_page(w, "debtors"), ms[0])
    assert (a["state"], a["debt_amount"], a["overdue_days"], a["debt_sub"]) == ("debt", 600_000, None if a["overdue_days"] is None else 0, None), a
    assert a["debt_text"] == "Долг 600\xa0000\xa0сум"
    clock.set("2026-10-10 09:00")
    a = row_of(status_page(w, "debtors"), ms[0])
    assert (a["overdue_days"], a["debt_sub"]) == (1, "просрочено 1 день")
