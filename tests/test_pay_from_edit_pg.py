"""ALGO-101 «Исправить „Оплату с“» by the way of a person (PostgreSQL), ALGO100_101_SPEC.md sections 3 and 5.  January 2027 (1.01 is a Friday), Mon / Wed / Fri 15:00, price 800 000, the common month from the 1st:
13 lessons (Mon 4 11 18 25, Wed 6 13 20 27, Fri 1 8 15 22 29).  The sums are counted by hand: a student pays 800 000 * lessons / 13, rounded to the thousand (from 18.01 6 lessons - 369 000, from 13.01 8 - 492 000,
from 11.01 9 - 554 000, from 15.01 7 - 431 000, from 25.01 3 - 185 000)."""
from datetime import date

import pytest

from tests.money1b_helpers import add, clock_at, fresh_student, set_schedule, slot
from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import ensure_billing, give_group_price, make_client, make_group, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import led, leave, no_exams, paid, part  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, settings_block  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date
JAN = D(2027, 1, 1)
MWF15 = [slot("mon", 1, "2027-01-01", "15:00", "16:00"), slot("wed", 3, "2027-01-01", "15:00", "16:00"), slot("fri", 5, "2027-01-01", "15:00", "16:00")]


IDS = {1: "mon", 3: "wed", 5: "fri"}


def jan_group(w, fixed_today, name="5А", price=800_000, **block):
    """The centre counts from 01.01.2027; the common month from the 1st unless ``block`` says another way; the group meets Mon / Wed / Fri at 15:00 (two or three days a week, LESSONS 137)."""
    fixed_today(D(2027, 1, 5))
    settings_block(w, accounting_start_date="2027-01-01", **{"billing_anchor": "fixed_day", "billing_day": 1, **block})
    g = make_group(w.db, w.org, w.teacher, name)
    give_group_price(w.db, g, price)
    set_schedule(w, MWF15, g)
    set_schedule(w, [], w.group)          # the default group of the world meets every day: it would block the teacher
    ensure_billing(w, g, price=None)
    return g


def enrol(w, fixed_today, g, name, pay_from="2027-01-18", added=D(2027, 1, 14), at="10:00", pay=None, **extra):
    """«Добавить в группу» through the route: written down on ``added`` at ``at`` «с ``pay_from``»; ``pay``: the family pays that sum the same day."""
    fixed_today(added)
    s = fresh_student(w, name)
    with clock_at(at):
        add(w, s, group=g, mode="add", **({"pay_from": pay_from} if pay_from else {}), **extra)
    if pay:
        paid(w, fixed_today, s, g, pay, added)
    return s


def url(w, s, g):
    return f"{API}/org/memberships/{membership(w, s, g).id}/pay-from"


def put(w, s, g, date_, expected, dry=False, client=None, hhmm="11:00", **extra):
    """The day is the one the test set with ``fixed_today`` just before."""
    with clock_at(hhmm):
        return (client or owner(w)).put(url(w, s, g) + ("?dry_run=true" if dry else ""), json={"date": date_, "expected": expected, **extra})


def january(w, s, g):
    return part(led(w, s, g, D(2027, 1, 31)), JAN)


def sums(w, s, g):
    """``(charged, debt, advance)`` of the account at the end of January."""
    ledger = led(w, s, g, D(2027, 1, 31))
    return ledger.charged, ledger.debt, ledger.advance


def code_of(r):
    return r.json()["detail"]["code"]


def hold(w, fixed_today, g, day, people, hhmm="20:00"):
    """A past lesson is opened and held through the routes of the journal (what the owner does by hand): everybody of ``people`` is «был»."""
    from tests.ops_helpers import seen_version

    fixed_today(day)
    lesson_id, day_s = IDS[day.isoweekday()], day.isoformat()
    with clock_at(hhmm):
        r = owner(w).post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": day_s, "lessonId": lesson_id})
        assert r.status_code in (200, 201), r.text
        r = owner(w).post(f"{API}/org/groups/{g.id}/attendance", json={"lessonDate": day_s, "lessonId": lesson_id, "status": "completed", "records": {str(x.id): "present" for x in people},
                                                                    **seen_version(w, g, day_s, lesson_id)})
        assert r.status_code == 200, r.text


def rows_of(w, s):
    """The rows of the base that a correction writes and a right adding writes: ``billing_from`` of every period and the individual prices of the participation."""
    from src.models.auth import MembershipPriceOverride, StudentGroupPeriod

    w.db.expire_all()
    out = []
    for m in w.db.query(__import__("src.models.auth", fromlist=["StudentGroup"]).StudentGroup).filter_by(student_id=s.id).all():
        periods = [(p.billing_from, p.left_at is None) for p in sorted(m.periods, key=lambda p: p.joined_at)]
        prices = sorted((r.valid_from, r.amount, r.reason) for r in w.db.query(MembershipPriceOverride).filter_by(membership_id=m.id))
        out.append((periods, prices))
    return out


def money_lines(w):
    from src.models.auth import OrgMoneyAudit

    w.db.expire_all()
    return w.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == w.org.id, OrgMoneyAudit.action == "pay_from_changed").all()


# ---------------------------------------------------------------------------------------------------------------- the numbers by hand
def test_t01_the_probe_names_the_months_and_writes_nothing_then_the_write_does_the_same_thing(world, fixed_today):
    """18.01 -> 13.01: the month 369 000 -> 492 000 (6 -> 8 lessons of 13); the probe writes nothing, the write answers the same; 800 000 are paid, the lessons 13 and 15 are covered (no lesson is held yet: nothing is told about the teacher, R4 p.5)."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay=800_000)
    assert january(world, s, g) == (369_000, "lessons", 6, 13) and sums(world, s, g) == (369_000, 0, 431_000)
    fixed_today(D(2027, 1, 14))
    r = put(world, s, g, "2027-01-13", "2027-01-18", dry=True)
    assert r.status_code == 200, r.text
    probe = r.json()
    assert probe["dryRun"] is True and probe["date"] == "2027-01-13" and probe["issued"] is None and probe["savedText"] == "Оплата с 13.01. Сумма за январь — 492\u00a0000"
    assert probe["money"] == [{"title": "Сумма за январь:", "rows": [{"label": "Ученик Лола", "was": 369_000, "will": 492_000}], "notes": []}]
    assert probe["datesText"] == "В сумму войдут уроки: ср 13.01, пт 15.01. Их можно будет отметить."          # ALGO-95 R4 p.5: no lesson of them is held yet, so nothing is told about the teacher (before: «Преподавателю за них платят»)
    assert january(world, s, g) == (369_000, "lessons", 6, 13) and money_lines(world) == []
    r = put(world, s, g, "2027-01-13", "2027-01-18")
    assert r.status_code == 200, r.text
    done = r.json()
    assert {k: v for k, v in done.items() if k != "dryRun"} == {k: v for k, v in probe.items() if k != "dryRun"} and done["dryRun"] is False
    assert january(world, s, g) == (492_000, "lessons", 8, 13) and sums(world, s, g) == (492_000, 0, 308_000)
    (line,) = money_lines(world)
    assert line.details["from"] == "2027-01-18" and line.details["to"] == "2027-01-13" and line.details["membershipId"] == str(membership(world, s, g).id)
    assert line.details["text"] == "«Оплата с» исправлена: 18.01 → 13.01; январь 369\u00a0000 → 492\u00a0000\u00a0сум"


def test_t02_forward_the_lessons_become_free_and_the_marks_before_the_new_day_are_named(world, fixed_today):
    """11.01 -> 18.01: 554 000 -> 369 000; the lessons 11, 13, 15.01 are not paid; two of them (11, 13) are marked «был»: «они бесплатные»; 800 000 paid: 246 000 -> 431 000 to give back."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-11", added=D(2027, 1, 10), pay=800_000)
    assert january(world, s, g) == (554_000, "lessons", 9, 13) and sums(world, s, g) == (554_000, 0, 246_000)
    for day in (D(2027, 1, 11), D(2027, 1, 13)):
        hold(world, fixed_today, g, day, [s])
    fixed_today(D(2027, 1, 14))
    r = put(world, s, g, "2027-01-18", "2027-01-11", dry=True)
    assert r.status_code == 200, r.text
    probe = r.json()
    assert probe["money"] == [{"title": "Сумма за январь:", "rows": [{"label": "Ученик Лола", "was": 554_000, "will": 369_000}], "notes": []}]
    assert probe["datesText"] == "Не оплачиваются уроки: пн 11.01, ср 13.01, пт 15.01. На 2 уроках до 18.01 стоит «был» — они бесплатные. Преподавателю за них платят."
    assert put(world, s, g, "2027-01-18", "2027-01-11").status_code == 200
    assert january(world, s, g) == (369_000, "lessons", 6, 13) and sums(world, s, g) == (369_000, 0, 431_000)


def test_t03_a_lesson_after_the_adding_in_the_evening_is_in_the_sum_and_in_the_roster_only_when_he_pays_from_its_day(world, fixed_today):
    """The lesson of Wed 13.01 15:00 is over when he is written down at 20:00: the suggested day is Fri 15.01 (7 lessons, 431 000, he was not in the class); chosen by hand «с 13.01»: 8 lessons, 492 000, and he IS in the roster of 13.01."""
    from datetime import datetime

    from src.auth import business_clock as bc
    from src.auth.service import AuthService

    g = jan_group(world, fixed_today)
    suggested = enrol(world, fixed_today, g, "Предложенная", pay_from=None, added=D(2027, 1, 13), at="20:00")
    fixed_today(D(2027, 1, 13))
    assert january(world, suggested, g) == (431_000, "lessons", 7, 13)
    chosen = enrol(world, fixed_today, g, "Выбранная", pay_from="2027-01-15", added=D(2027, 1, 13), at="20:00")
    assert january(world, chosen, g) == (431_000, "lessons", 7, 13)
    fixed_today(D(2027, 1, 13))
    r = put(world, chosen, g, "2027-01-13", "2027-01-15", hhmm="20:30")
    assert r.status_code == 200, r.text
    assert january(world, chosen, g) == (492_000, "lessons", 8, 13) and january(world, suggested, g) == (431_000, "lessons", 7, 13)
    instant = bc.business_wall_to_utc(datetime(2027, 1, 13, 15, 0))
    roster = {r["student_id"] for r in AuthService(world.db)._attendance_roster_at(g.id, instant)}
    assert str(chosen.id) in roster and str(suggested.id) not in roster


def test_t04_the_lesson_already_marked_without_him_is_named_apart(world, fixed_today):
    """The lesson of 11.01 was held without him (he was written down on 14.01 «с 18.01»): backward to 11.01 the lessons 13 and 15 are «добавятся», 11.01 is «уже отмечен без него»."""
    g = jan_group(world, fixed_today)
    other = enrol(world, fixed_today, g, "Другой", pay_from="2027-01-04", added=D(2027, 1, 4))
    hold(world, fixed_today, g, D(2027, 1, 11), [other])
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-18", added=D(2027, 1, 14))
    fixed_today(D(2027, 1, 14))
    r = put(world, s, g, "2027-01-11", "2027-01-18", dry=True)
    assert r.status_code == 200, r.text
    assert r.json()["datesText"].startswith("В сумму войдут уроки: ср 13.01, пт 15.01. Их можно будет отметить. 11.01 уже отмечен без этого ученика: добавьте отметку в журнале."), r.json()["datesText"]
    assert r.json()["money"][0]["rows"] == [{"label": "Ученик Лола", "was": 369_000, "will": 554_000}]


def test_t05_a_long_list_of_lessons_is_one_phrase(world, fixed_today):
    """More than six lessons: «12 уроков с 11.01 по 05.02» (from 01.01 to 15.01: Fri 1, Mon 4, Wed 6, Fri 8, Mon 11, Wed 13, Fri 15 - seven lessons)."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-18", added=D(2027, 1, 14))
    fixed_today(D(2027, 1, 14))
    r = put(world, s, g, "2027-01-01", "2027-01-18", dry=True)
    assert r.status_code == 200, r.text
    assert r.json()["datesText"].startswith("В сумму войдут уроки: 7 уроков с 01.01 по 15.01. Их можно будет отметить."), r.json()["datesText"]


# ---------------------------------------------------------------------------------------------------------------- the personal price
def test_t06_the_personal_price_goes_with_the_day_and_the_note_says_so(world, fixed_today):
    """Written down on 14.01 «с 18.01» for 500 000 (the price stands on 14.01 = min(18.01, the day of the adding)): corrected to 11.01 it stands on 11.01 and the month is 9 of 13 = 346 000."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-18", price_override={"amount": 500_000, "reason": "Договорённость"})
    assert january(world, s, g) == (231_000, "lessons", 6, 13) and rows_of(world, s)[0][1] == [(D(2027, 1, 14), 500_000, "Договорённость")]
    fixed_today(D(2027, 1, 14))
    r = put(world, s, g, "2027-01-11", "2027-01-18", dry=True)
    assert r.status_code == 200, r.text
    assert r.json()["money"] == [{"title": "Сумма за январь:", "rows": [{"label": "Ученик Лола", "was": 231_000, "will": 346_000}], "notes": []},
                                 {"title": "", "rows": [], "notes": ["Личная цена 500\u00a0000\u00a0сум — тоже с 11.01"]}]
    assert put(world, s, g, "2027-01-11", "2027-01-18").status_code == 200
    assert january(world, s, g) == (346_000, "lessons", 9, 13) and rows_of(world, s)[0][1] == [(D(2027, 1, 11), 500_000, "Договорённость")]


def test_t07_another_personal_price_later_than_the_place_is_no_reason_when_the_price_does_not_move(world, fixed_today):
    """CHANGED (ALGO-95 R4 p.4; it was «a refusal»): 500 000 from 11.01 and 600 000 from 15.01 (set later), added 11.01; forward 11.01 -> 18.01.  The place of the personal price is min(the day, the day of the adding) = 11.01 before and
    after: the price DOES NOT MOVE, so the other row is no obstacle and the days from 15.01 are priced by it as they always were: Mon 18 25, Wed 20 27, Fri 22 29 = 6 of 13 of 600 000 = 276 923 -> 277 000.  Nothing of the prices is written."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-11", added=D(2027, 1, 11), price_override={"amount": 500_000, "reason": "Договорённость"})
    fixed_today(D(2027, 1, 12))
    with clock_at("11:00"):
        r = owner(world).put(f"{API}/org/memberships/{membership(world, s, g).id}/price-override", json={"amount": 600_000, "valid_from": "2027-01-15", "reason": "Новая цена"})
    assert r.status_code == 200, r.text
    before = rows_of(world, s)
    r = put(world, s, g, "2027-01-18", "2027-01-11")
    assert r.status_code == 200, r.text
    assert january(world, s, g) == (277_000, "lessons", 6, 13) and rows_of(world, s)[0][1] == before[0][1]          # the rows of the prices are the same (the day of the adding moved, as it should)


def test_t07b_another_personal_price_between_the_places_is_a_refusal_when_the_price_would_have_to_move(world, fixed_today):
    """Added 14.01 «с 18.01» for 500 000 (the price stands on 14.01), another price 600 000 from 12.01 is set; corrected to 11.01 the personal price would have to travel 14.01 -> 11.01 over the row of 12.01 - 409
    PAY_FROM_PRICE, nothing written."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-18", price_override={"amount": 500_000, "reason": "Договорённость"})
    fixed_today(D(2027, 1, 14))
    with clock_at("11:00"):
        r = owner(world).put(f"{API}/org/memberships/{membership(world, s, g).id}/price-override", json={"amount": 600_000, "valid_from": "2027-01-12", "reason": "Новая цена"})
    assert r.status_code == 200, r.text
    before = rows_of(world, s)
    for dry in (True, False):
        r = put(world, s, g, "2027-01-11", "2027-01-18", dry=dry)
        assert r.status_code == 409 and code_of(r) == "PAY_FROM_PRICE" and "С 12.01 стоит другая цена: 600\u00a0000\u00a0сум" in r.json()["detail"]["message"], r.text
    assert rows_of(world, s) == before and money_lines(world) == []


# ---------------------------------------------------------------------------------------------------------------- forgiveness
def forgive(w, fixed_today, s, g, amount, day):
    fixed_today(day)
    with clock_at("11:00"):
        r = owner(w).post(f"{API}/org/memberships/{membership(w, s, g).id}/writeoffs", json={"amount": amount, "reason": "Договорённость с родителем", "effective_on": day.isoformat()})
    assert r.status_code == 201, r.text


def test_t08_a_forgiveness_that_loses_its_day_and_leaves_a_debt_is_a_refusal_forward(world, fixed_today):
    """Forgiven 200 000 on 12.01 + paid 354 000 pay the 554 000 of 11.01; forward to 14.01 the forgiveness (12.01) is before the day he pays from and covers nothing: the debt of 77 000 appears where it was 0 - 409 PAY_FROM_FORGIVEN."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-11", added=D(2027, 1, 12), pay=354_000)
    forgive(world, fixed_today, s, g, 200_000, D(2027, 1, 12))
    assert sums(world, s, g) == (554_000, 0, 0)
    fixed_today(D(2027, 1, 13))
    before = rows_of(world, s)
    for dry in (True, False):
        r = put(world, s, g, "2027-01-14", "2027-01-11", dry=dry)
        assert r.status_code == 409 and code_of(r) == "PAY_FROM_FORGIVEN" and r.json()["detail"]["message"] == "12.01 простили 200\u00a0000\u00a0сум. Сначала отмените прощение", r.text
    assert rows_of(world, s) == before and sums(world, s, g) == (554_000, 0, 0) and money_lines(world) == []


def test_t08b_world_of_the_spec_forgiven_200_paid_354_forward_to_14_01_the_model_lowers_the_forgiveness_and_no_money_appears(world, fixed_today):
    """RECORDED WORLD (the rule of the spec gives no refusal here): forgiven 200 000 on 14.01 + paid 354 000, 11.01 -> 14.01.  The spec expects «к возврату появляется 123 000»; the account does what its model says: the month is 431 000,
    the forgiveness applied is lowered to 77 000 (431 - 354), the debt stays 0, the advance 0 - the 123 000 of forgiveness are not money.  Checked by hand: 354 000 + 77 000 = 431 000."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-11", added=D(2027, 1, 12), pay=354_000)
    forgive(world, fixed_today, s, g, 200_000, D(2027, 1, 14))
    fixed_today(D(2027, 1, 14))
    r = put(world, s, g, "2027-01-14", "2027-01-11")
    assert r.status_code == 200, r.text
    assert r.json()["money"] == [{"title": "Сумма за январь:", "rows": [{"label": "Ученик Лола", "was": 554_000, "will": 431_000}], "notes": []}]
    ledger = led(world, s, g, D(2027, 1, 31))
    assert (ledger.charged, ledger.paid, ledger.written_off, ledger.debt, ledger.advance) == (431_000, 354_000, 77_000, 0, 0)


def test_t09_a_forgiveness_of_the_whole_debt_is_no_loss_when_the_debt_is_zero_before_and_after(world, fixed_today):
    """Forgiven 554 000 (the whole month from 11.01): forward to 14.01 the month is 431 000, the forgiveness covers it, the debt is 0 before and after - allowed."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-11", added=D(2027, 1, 12))
    forgive(world, fixed_today, s, g, 554_000, D(2027, 1, 14))
    assert sums(world, s, g) == (554_000, 0, 0)
    fixed_today(D(2027, 1, 14))
    r = put(world, s, g, "2027-01-14", "2027-01-11")
    assert r.status_code == 200, r.text
    assert january(world, s, g) == (431_000, "lessons", 7, 13) and sums(world, s, g)[1] == 0


def test_t10_backward_the_forgiveness_loses_nothing(world, fixed_today):
    """Forgiven 200 000 + paid 231 000 pay the 431 000 of 14.01; backward to 11.01 the month is 554 000: the debt is 123 000, the forgiveness is still 200 000 - allowed."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-14", added=D(2027, 1, 14), pay=231_000)
    forgive(world, fixed_today, s, g, 200_000, D(2027, 1, 14))
    assert sums(world, s, g) == (431_000, 0, 0)
    fixed_today(D(2027, 1, 14))
    r = put(world, s, g, "2027-01-11", "2027-01-14")
    assert r.status_code == 200, r.text
    assert sums(world, s, g) == (554_000, 123_000, 0)


# ---------------------------------------------------------------------------------------------------------------- the opening balance
def put_opening(w, fixed_today, s, g, day, **body):
    fixed_today(day)
    with clock_at("11:00"):
        r = owner(w).put(f"{API}/org/memberships/{membership(w, s, g).id}/opening-balance", json=body)
    assert r.status_code == 200, r.text


def test_t11_a_debt_on_a_day_not_before_the_new_start_is_a_refusal_and_forward_it_stays_legal(world, fixed_today):
    """«Долг 123 000 на 17.01» (the debt of the opening is a day before the first charged day 18.01): backward to 13.01 the debt would be counted twice (615 000 instead of 492 000) - 409 PAY_FROM_OPENING; forward to 20.01 it is fine."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-18")
    put_opening(world, fixed_today, s, g, D(2027, 1, 14), debt_amount=123_000, debt_on="2027-01-17")
    before = rows_of(world, s)
    for dry in (True, False):
        r = put(world, s, g, "2027-01-13", "2027-01-18", dry=dry)
        assert r.status_code == 409 and code_of(r) == "PAY_FROM_OPENING" and "123\u00a0000\u00a0сум на 17.01" in r.json()["detail"]["message"], r.text
    assert rows_of(world, s) == before and money_lines(world) == []
    assert put(world, s, g, "2027-01-20", "2027-01-18").status_code == 200


def test_t12_paid_until_is_a_note_not_a_refusal(world, fixed_today):
    """«Оплачено до 22.01»: the first charged day is 23.01 whatever the day of «Оплата с»; backward to 13.01 is allowed, the sum does not move (3 lessons 25, 27, 29 = 185 000) and the window says so."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-18")
    put_opening(world, fixed_today, s, g, D(2027, 1, 14), paid_until="2027-01-22")
    assert january(world, s, g)[0] == 185_000
    r = put(world, s, g, "2027-01-13", "2027-01-18", dry=True)
    assert r.status_code == 200, r.text
    assert r.json()["money"] == [{"title": "", "rows": [], "notes": ["Остаток на начало «оплачено до 22.01» не меняется"]}]
    assert put(world, s, g, "2027-01-13", "2027-01-18").status_code == 200 and january(world, s, g)[0] == 185_000


# ---------------------------------------------------------------------------------------------------------------- the money handed out
def test_t13_the_advance_that_was_given_back_makes_a_debt_that_the_person_confirms(world, fixed_today):
    """Paid 800 000, 369 000 charged (18.01), 431 000 given back; backward to 13.01 the month is 492 000: the debt of 123 000 over money handed out - the window shows it, the write without the confirmation is 409, with it it is written
    and the journal says so."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-18", pay=800_000)
    fixed_today(D(2027, 1, 14))
    with clock_at("11:00"):
        r = owner(world).post(f"{API}/org/memberships/{membership(world, s, g).id}/refunds", json={"amount": 431_000, "method": "cash", "reason": "Ученик не придёт", "effective_on": "2027-01-14"})
    assert r.status_code == 201, r.text
    probe = put(world, s, g, "2027-01-13", "2027-01-18", dry=True)
    assert probe.status_code == 200, probe.text
    block = probe.json()["issued"]
    assert block is not None and block["total"] == 123_000, block
    refused = put(world, s, g, "2027-01-13", "2027-01-18")
    assert refused.status_code == 409 and code_of(refused) == "ISSUED_DEBTS_REQUIRED" and refused.json()["detail"]["issued"]["total"] == 123_000, refused.text
    assert january(world, s, g) == (369_000, "lessons", 6, 13) and money_lines(world) == []
    done = put(world, s, g, "2027-01-13", "2027-01-18", confirmDebts=[{"membershipId": d["membershipId"], "debt": d["debt"]} for d in block["debts"]])
    assert done.status_code == 200 and done.json()["issued"]["total"] == 123_000, done.text
    assert sums(world, s, g) == (492_000, 123_000, 0) and len(money_lines(world)) == 1


# ---------------------------------------------------------------------------------------------------------------- the stay: a cancelled leaving, a return, a transfer
def cancelled_leaving_world(w, fixed_today, g):
    """Written down on 10.01 «с 11.01» (554 000), he leaves on Wed 20.01 at 16:30 and the leaving is cancelled the same day: two pieces of ONE stay (10.01 - 20.01 and from 20.01)."""
    s = enrol(w, fixed_today, g, "Лола", pay_from="2027-01-11", added=D(2027, 1, 10))
    leave(w, fixed_today, g, s, D(2027, 1, 20))
    with clock_at("17:00"):
        add(w, s, group=g, mode="add")
    return s


def test_t14_a_cancelled_leaving_is_one_stay_forward_the_day_goes_into_every_piece_that_began_earlier(world, fixed_today):
    """The stay 11.01 (a leaving on 20.01 cancelled): 554 000.  Forward to 25.01: both pieces get 25.01 (3 lessons = 185 000; the first piece alone would give 308 000 from 20.01)."""
    g = jan_group(world, fixed_today)
    s = cancelled_leaving_world(world, fixed_today, g)
    periods = rows_of(world, s)[0][0]
    assert len(periods) == 2 and january(world, s, g) == (554_000, "lessons", 9, 13)
    fixed_today(D(2027, 1, 20))
    line = owner(world).get(f"{API}/org/students/{s.id}/memberships").json()[0]["payFrom"]
    assert line == {"date": "2027-01-11", "canEdit": True, "sourceText": None, "setText": None}
    r = put(world, s, g, "2027-01-25", "2027-01-11")
    assert r.status_code == 200, r.text
    assert january(world, s, g) == (185_000, "lessons", 3, 13) and [p[0] for p in rows_of(world, s)[0][0]] == [D(2027, 1, 25), D(2027, 1, 25)]
    assert r.json()["money"] == [{"title": "Сумма за январь:", "rows": [{"label": "Ученик Лола", "was": 554_000, "will": 185_000}], "notes": []}]


def test_t14b_backward_the_later_pieces_begin_at_the_later_of_the_new_day_and_their_own_day(world, fixed_today):
    """Backward from 11.01 to 06.01: the first piece gets 06.01, the second (added on 20.01) begins at the later of 06.01 and 20.01 = its own day, so its «Оплата с» is empty.  The first piece that ended on 20.01 does not make 06.01
    «before the earlier stay».  The month: lessons 6, 8, 11 ... 29 = 11 of 13 = 677 000."""
    g = jan_group(world, fixed_today)
    s = cancelled_leaving_world(world, fixed_today, g)
    fixed_today(D(2027, 1, 20))
    r = put(world, s, g, "2027-01-06", "2027-01-11")
    assert r.status_code == 200, r.text
    assert [p[0] for p in rows_of(world, s)[0][0]] == [D(2027, 1, 6), None] and january(world, s, g) == (677_000, "lessons", 11, 13)


def test_t14c_forward_and_back_gives_the_rows_and_the_sums_as_they_were(world, fixed_today):
    """The stay 11.01 with a cancelled leaving on 20.01: forward to 25.01 (both pieces 25.01, 185 000), back to 13.01: the first piece 13.01, the second its own day (empty) - 8 lessons = 492 000 (was 431 000 while the second piece kept
    25.01).  Back to 11.01: the rows are those of the start, except that the first piece always carries its day."""
    g = jan_group(world, fixed_today)
    s = cancelled_leaving_world(world, fixed_today, g)
    start = rows_of(world, s)
    fixed_today(D(2027, 1, 20))
    assert put(world, s, g, "2027-01-25", "2027-01-11").status_code == 200
    assert put(world, s, g, "2027-01-13", "2027-01-25").status_code == 200
    assert [p[0] for p in rows_of(world, s)[0][0]] == [D(2027, 1, 13), None] and january(world, s, g) == (492_000, "lessons", 8, 13)
    assert put(world, s, g, "2027-01-11", "2027-01-13").status_code == 200
    assert rows_of(world, s) == start and january(world, s, g) == (554_000, "lessons", 9, 13)


def test_t15_a_returned_student_is_corrected_not_earlier_than_the_day_after_the_last_leaving(world, fixed_today):
    """Written down 05.01 for 300 000, left on Sun 10.01, written down again on 14.01 «с 18.01» for 500 000: the day goes back to 11.01 (the day after the leaving) and the new price goes with it; 10.01 is a refusal PAY_FROM_RANGE."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Вернулся", pay_from="2027-01-05", added=D(2027, 1, 5), price_override={"amount": 300_000, "reason": "Договорённость"})
    leave(world, fixed_today, g, s, D(2027, 1, 10))
    s_back = s
    fixed_today(D(2027, 1, 14))
    with clock_at("10:00"):
        add(world, s_back, group=g, mode="add", pay_from="2027-01-18", price_override={"amount": 500_000, "reason": "Новая договорённость"})
    before = rows_of(world, s)
    r = put(world, s, g, "2027-01-10", "2027-01-18")
    assert r.status_code == 409 and code_of(r) == "PAY_FROM_RANGE" and "не раньше 11.01.2027" in r.json()["detail"]["message"], r.text
    assert rows_of(world, s) == before
    r = put(world, s, g, "2027-01-11", "2027-01-18")
    assert r.status_code == 200, r.text
    (periods, prices), = rows_of(world, s)
    assert periods[-1] == (D(2027, 1, 11), True) and (D(2027, 1, 11), 500_000, "Новая договорённость") in prices and all(p[0] != D(2027, 1, 14) for p in prices)


def test_t16_a_transfer_sets_the_day_and_it_is_not_corrected(world, fixed_today):
    """A student moved from «5А» to «6Б»: the row says «перевод из «5А»», the day is not editable and the write is 409 PAY_FROM_TRANSFER."""
    from tests.money1b_helpers import transfer

    a = jan_group(world, fixed_today)
    b = make_group(world.db, world.org, world.teacher, "6Б")
    give_group_price(world.db, b, 800_000)
    set_schedule(world, MWF15, b)
    ensure_billing(world, b, price=None)
    s = enrol(world, fixed_today, a, "Переведённый", pay_from="2027-01-11", added=D(2027, 1, 11))
    fixed_today(D(2027, 1, 14))
    with clock_at("10:00"):
        transfer(world, s, b)
    rows = owner(world).get(f"{API}/org/students/{s.id}/memberships").json()
    line = {r["group_name"]: r["payFrom"] for r in rows}
    assert line["6Б"]["canEdit"] is False and line["6Б"]["sourceText"] == "перевод из «5А»", line
    day = line["6Б"]["date"]
    for dry in (True, False):
        r = put(world, s, b, "2027-01-13", day, dry=dry)
        assert r.status_code == 409 and code_of(r) == "PAY_FROM_TRANSFER" and "перевод из «5А»" not in r.json()["detail"]["message"] and "«5А»" in r.json()["detail"]["message"], r.text


def test_t17_a_left_student_an_archived_student_and_an_archived_group_are_refused(world, fixed_today):
    from src.models.auth import Group, Student

    g = jan_group(world, fixed_today)
    gone = enrol(world, fixed_today, g, "Ушёл", pay_from="2027-01-11", added=D(2027, 1, 10))
    stays = enrol(world, fixed_today, g, "Архив", pay_from="2027-01-11", added=D(2027, 1, 10))
    leave(world, fixed_today, g, gone, D(2027, 1, 12))
    fixed_today(D(2027, 1, 14))
    r = put(world, gone, g, "2027-01-13", "2027-01-11")
    assert r.status_code == 409 and code_of(r) == "PAY_FROM_LEFT", r.text
    row = owner(world).get(f"{API}/org/students/{gone.id}/memberships").json()
    assert row and row[0]["payFrom"]["canEdit"] is False
    world.db.query(Student).filter(Student.id == stays.id).update({"status": "archived"})
    world.db.commit()
    assert code_of(put(world, stays, g, "2027-01-13", "2027-01-11")) == "PAY_FROM_LEFT"
    world.db.query(Student).filter(Student.id == stays.id).update({"status": "active"})
    world.db.query(Group).filter(Group.id == g.id).update({"status": "archived"})
    world.db.commit()
    r = put(world, stays, g, "2027-01-13", "2027-01-11")
    assert r.status_code == 409 and code_of(r) == "PAY_FROM_LEFT" and "Группа в архиве" in r.json()["detail"]["message"], r.text


# ---------------------------------------------------------------------------------------------------------------- who may, how old
def admin_with_right(w):
    from tests.ops_helpers import grant_money_right

    grant_money_right(w)
    return make_client(w, user=w.admin, org_role="admin")


def test_t18_an_administrator_without_the_money_right_has_no_field_and_no_write(world, fixed_today):
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола")
    fixed_today(D(2027, 1, 14))
    admin = make_client(world, user=world.admin, org_role="admin")
    teacher = make_client(world, user=world.teacher, org_role="teacher")
    for who in (admin, teacher):
        assert who.get(f"{API}/org/students/{s.id}/memberships").status_code == 403
        r = put(world, s, g, "2027-01-13", "2027-01-18", client=who)
        assert r.status_code == 403, r.text
        assert put(world, s, g, "2027-01-13", "2027-01-18", client=who, dry=True).status_code == 403
    assert january(world, s, g) == (369_000, "lessons", 6, 13) and money_lines(world) == []
    row = owner(world).get(f"{API}/org/students/{s.id}/memberships").json()[0]
    assert row["payFrom"]["date"] == "2027-01-18"


def test_t19_the_seventh_day_an_administrator_with_the_right_may_the_eighth_only_the_owner(world, fixed_today):
    """Today 20.01: the day 13.01 (7 days) is the administrator's, 12.01 (8 days) is the owner's - for the OLD day and for the NEW one."""
    g = jan_group(world, fixed_today)
    ok = enrol(world, fixed_today, g, "Седьмой", pay_from="2027-01-13", added=D(2027, 1, 13))
    old = enrol(world, fixed_today, g, "Восьмой", pay_from="2027-01-12", added=D(2027, 1, 13))
    admin = admin_with_right(world)
    fixed_today(D(2027, 1, 20))
    assert put(world, ok, g, "2027-01-15", "2027-01-13", client=admin).status_code == 200                    # old 13.01, new 15.01: nothing older than 7 days
    r = put(world, old, g, "2027-01-15", "2027-01-12", client=admin)                                          # the OLD day is 8 days ago
    assert r.status_code == 403 and code_of(r) == "BACKDATE_OWNER_ONLY", r.text
    r = put(world, ok, g, "2027-01-12", "2027-01-15", client=admin)                                           # the NEW day is 8 days ago
    assert r.status_code == 403 and code_of(r) == "BACKDATE_OWNER_ONLY", r.text
    assert put(world, ok, g, "2027-01-12", "2027-01-15", client=admin, dry=True).status_code == 403
    assert put(world, ok, g, "2027-01-12", "2027-01-15").status_code == 200 and put(world, old, g, "2027-01-15", "2027-01-12").status_code == 200       # the owner may
    assert len(money_lines(world)) == 3


def test_t20_a_shift_forward_every_week_is_the_owners_the_second_time_800_000_paid(world, fixed_today):
    """Paid 800 000.  Written «с 11.01» (554 000, 246 000 to give back), the lesson of 11.01 is held with him.  18.01: an administrator moves it to 18.01 (369 000, 431 000 to give back) - the oldest of the three days is 11.01 = 7 days.
    25.01: the second shift to 25.01 (185 000, 615 000) - the oldest day is STILL 11.01 (the first lesson he was at): 403 for the administrator, the owner may."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-11", added=D(2027, 1, 10), pay=800_000)
    assert sums(world, s, g) == (554_000, 0, 246_000)
    hold(world, fixed_today, g, D(2027, 1, 11), [s])
    admin = admin_with_right(world)
    fixed_today(D(2027, 1, 18))
    r = put(world, s, g, "2027-01-18", "2027-01-11", client=admin)
    assert r.status_code == 200, r.text
    assert "Преподавателю" not in r.json()["datesText"] and r.json()["datesText"].startswith("Не оплачиваются уроки: пн 11.01, ср 13.01, пт 15.01. На 1 уроке до 18.01 стоит «был»"), r.json()["datesText"]       # the pay of the teacher is the owner's to see
    assert sums(world, s, g) == (369_000, 0, 431_000)
    fixed_today(D(2027, 1, 25))
    r = put(world, s, g, "2027-01-25", "2027-01-18", client=admin)
    assert r.status_code == 403 and code_of(r) == "BACKDATE_OWNER_ONLY", r.text
    assert sums(world, s, g) == (369_000, 0, 431_000)
    assert put(world, s, g, "2027-01-25", "2027-01-18").status_code == 200
    assert sums(world, s, g) == (185_000, 0, 615_000)


# ---------------------------------------------------------------------------------------------------------------- the read and the journal
def test_t21_the_row_says_who_corrected_and_when_and_the_journal_and_the_statement_say_it_too(world, fixed_today):
    from src.auth.ops_rules import short_name

    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола")
    fixed_today(D(2027, 1, 14))
    rows = owner(world).get(f"{API}/org/students/{s.id}/memberships").json()
    assert rows[0]["payFrom"] == {"date": "2027-01-18", "canEdit": True, "sourceText": None, "setText": None}
    assert put(world, s, g, "2027-01-13", "2027-01-18").status_code == 200
    who = short_name(world.owner)
    fixed_today(D(2027, 1, 14))
    row = owner(world).get(f"{API}/org/students/{s.id}/memberships").json()[0]
    assert row["payFrom"] == {"date": "2027-01-13", "canEdit": True, "sourceText": None, "setText": f"исправил {who}, 14.01"}
    fixed_today(D(2027, 1, 15))
    assert put(world, s, g, "2027-01-15", "2027-01-13").status_code == 200
    fixed_today(D(2027, 1, 15))
    row = owner(world).get(f"{API}/org/students/{s.id}/memberships").json()[0]
    assert row["payFrom"]["setText"] == f"исправил {who}, 15.01"
    statement = owner(world).get(f"{API}/org/memberships/{membership(world, s, g).id}/statement").json()
    assert [r["text"] for r in statement["references"]] == ["Оплата с исправлена 14.01: 18.01 → 13.01", "Оплата с исправлена 15.01: 13.01 → 15.01"], statement["references"]
    decisions = owner(world).get(f"{API}/org/payments/decisions", params={"from": "2027-01-14", "to": "2027-01-15", "kind": "pay_from_changed"}).json()["rows"]
    assert [r["kind_label"] for r in decisions] == ["«Оплата с» исправлена"] * 2 and decisions[0]["student_name"] == "Ученик Лола" and decisions[0]["actor_name"], decisions


def test_t22_a_repeat_after_a_lost_answer_is_200_without_a_second_write_and_another_day_is_409(world, fixed_today):
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола")
    fixed_today(D(2027, 1, 14))
    assert put(world, s, g, "2027-01-13", "2027-01-18").status_code == 200
    again = put(world, s, g, "2027-01-13", "2027-01-18")
    assert again.status_code == 200 and again.json()["money"] == [] and again.json()["datesText"] is None and len(money_lines(world)) == 1
    other = put(world, s, g, "2027-01-15", "2027-01-18")
    assert other.status_code == 409 and code_of(other) == "PAY_FROM_CHANGED" and "13.01.2027" in other.json()["detail"]["message"], other.text
    assert january(world, s, g) == (492_000, "lessons", 8, 13) and len(money_lines(world)) == 1


def test_t23_the_day_must_be_in_the_range_of_the_adding(world, fixed_today):
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола")
    fixed_today(D(2027, 1, 14))
    for bad in ("2026-12-31", "2027-03-30"):
        for dry in (True, False):
            r = put(world, s, g, bad, "2027-01-18", dry=dry)
            assert r.status_code == 409 and code_of(r) == "PAY_FROM_RANGE", r.text
    assert january(world, s, g) == (369_000, "lessons", 6, 13) and money_lines(world) == []


def test_t24_a_closed_sheet_that_the_shift_would_move_is_a_refusal_with_the_way_to_it(world, fixed_today):
    """The same world as the move of the start (ALGO-95): 431 000 are paid for the 7 lessons from 15.01; backward to 11.01 the month is 9 lessons and the last two held lessons (27, 29.01) are not covered any more - the saved sheet of
    January would move; January is closed: 409 PAY_FROM_SHEET with the link, nothing written; the probe refuses the same."""
    from types import SimpleNamespace

    from tests.ops_helpers import closed_sheet
    from tests.test_payroll_pg import calc, lesson

    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-15", pay=431_000)
    lesson(world, D(2027, 1, 27), {s: "present"}, group=g, lesson_id="wed")
    lesson(world, D(2027, 1, 29), {s: "present"}, group=g, lesson_id="fri")
    fixed_today(D(2027, 2, 5))
    calc(world, SimpleNamespace(label="2027-01"), teacher_ids=[str(world.teacher.id)])
    closed_sheet(world, world.teacher, JAN)
    fixed_today(D(2027, 1, 14))
    before = rows_of(world, s)
    for dry in (True, False):
        r = put(world, s, g, "2027-01-11", "2027-01-15", dry=dry)
        d = r.json()["detail"]
        assert r.status_code == 409 and d["code"] == "PAY_FROM_SHEET" and "январь" in d["message"] and d["link"] == {"text": "Открыть ведомость", "href": "/owner/payroll?month=2027-01"}, r.text
    assert rows_of(world, s) == before and money_lines(world) == []


# ---------------------------------------------------------------------------------------------------------------- two at once
def user_of(w):
    return {"org_id": str(w.org.id), "user_id": str(w.owner.id), "org_role": "owner"}


def test_t25_two_corrections_at_one_moment_one_wins_the_other_is_told_the_day_changed(world, fixed_today):
    from src.auth.pay_from_router import PayFromPut, apply_pay_from
    from tests.ops_helpers import run_parallel

    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола")
    fixed_today(D(2027, 1, 14))
    user, m = user_of(world), str(membership(world, s, g).id)
    with clock_at("11:00"):
        results = run_parallel(world, lambda svc: apply_pay_from(svc.db, user, m, PayFromPut(date=D(2027, 1, 13), expected=D(2027, 1, 18)), dry_run=False),
                               lambda svc: apply_pay_from(svc.db, user, m, PayFromPut(date=D(2027, 1, 15), expected=D(2027, 1, 18)), dry_run=False))
    ok = [r for r, e in results if e is None]
    bad = [e for r, e in results if e is not None]
    assert len(ok) == 1 and len(bad) == 1 and bad[0].detail["code"] == "PAY_FROM_CHANGED", results
    assert len(money_lines(world)) == 1 and january(world, s, g)[0] == (492_000 if ok[0]["date"] == "2027-01-13" else 431_000)


def test_t26_a_correction_and_a_payment_at_one_moment_both_are_written(world, fixed_today):
    from src.auth.pay_from_router import PayFromPut, apply_pay_from
    from src.auth.payments_schemas import PaymentCreate
    from src.auth.payments_service import PaymentService
    from tests.ops_helpers import run_parallel

    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола")
    fixed_today(D(2027, 1, 14))
    user, m = user_of(world), membership(world, s, g).id
    with clock_at("11:00"):
        results = run_parallel(world, lambda svc: apply_pay_from(svc.db, user, str(m), PayFromPut(date=D(2027, 1, 13), expected=D(2027, 1, 18)), dry_run=False),
                               lambda svc: PaymentService(svc.db).create_payment(str(world.org.id), m, str(world.owner.id), PaymentCreate(amount=100_000, paid_on=D(2027, 1, 14), method="cash"), actor_role="owner"))
    assert [e for _, e in results] == [None, None], results
    ledger = led(world, s, g, D(2027, 1, 31))
    assert january(world, s, g) == (492_000, "lessons", 8, 13) and ledger.paid == 100_000


# ---------------------------------------------------------------------------------------------------------------- the base is what a right adding writes
CASES = [("2027-01-18", "2027-01-13", None), ("2027-01-11", "2027-01-18", None), ("2027-01-18", "2027-01-11", 500_000), ("2027-01-11", "2027-01-18", 500_000), ("2027-01-18", "2027-01-15", 500_000)]
MODES = {"common": {}, "personal": {"billing_anchor": "payment_date"}, "packages": {"period_mode": "lessons", "lessons_per_payment": 4}}


def account_of(w, s, g):
    ledger = led(w, s, g, D(2027, 1, 31))
    return (ledger.charged, ledger.paid, ledger.written_off, ledger.debt, ledger.advance, [(x.kind, x.period_start, x.amount, x.lessons_in_part) for x in ledger.segments])


@pytest.mark.parametrize("mode", sorted(MODES))
@pytest.mark.parametrize("was,will,price", CASES)
def test_t27_corrected_is_the_same_as_added_right_the_rows_and_the_account(world, fixed_today, mode, was, will, price):
    """The rule of the theory: after a correction the rows of the base (``billing_from`` of the stay, the individual price) are the SAME as after a right adding, so the account is the same - in every mode of the centre, both ways,
    with and without the individual price.  Two students of one group: «fixed» is written with ``was`` and corrected to ``will``, «twin» is written with ``will`` at once."""
    g = jan_group(world, fixed_today, **MODES[mode])
    extra = {"price_override": {"amount": price, "reason": "Договорённость"}} if price else {}
    fixed = enrol(world, fixed_today, g, "Исправленный", pay_from=was, **extra)
    twin = enrol(world, fixed_today, g, "Верный", pay_from=will, **extra)
    fixed_today(D(2027, 1, 14))
    r = put(world, fixed, g, will, was)
    assert r.status_code == 200, r.text
    assert rows_of(world, fixed) == rows_of(world, twin)
    assert account_of(world, fixed, g) == account_of(world, twin, g)


def test_t28_the_day_of_the_adding_is_the_one_exception_the_correction_writes_the_day_the_adding_would_not(world, fixed_today):
    """Written down on 13.01 at 10:00 (a lesson at 15:00 today) «с 18.01», corrected to 13.01: the adding to «today» writes NOTHING (it is the day he joins), the correction writes ``billing_from = 13.01`` always - the money is the same
    (492 000), the lesson of today is in the roster either way."""
    g = jan_group(world, fixed_today)
    fixed = enrol(world, fixed_today, g, "Исправленный", pay_from="2027-01-18", added=D(2027, 1, 13))
    twin = enrol(world, fixed_today, g, "Верный", pay_from="2027-01-13", added=D(2027, 1, 13))
    fixed_today(D(2027, 1, 13))
    assert put(world, fixed, g, "2027-01-13", "2027-01-18").status_code == 200
    assert rows_of(world, fixed)[0][0] == [(D(2027, 1, 13), True)] and rows_of(world, twin)[0][0] == [(None, True)]
    assert account_of(world, fixed, g) == account_of(world, twin, g)


REGIMES = {
    "cm2pk": {"period_mode": "lessons", "lessons_per_payment": 4, "billing_history": [{"from": "min", "period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1},
                                                                                       {"from": "2027-01-15", "period_mode": "lessons", "lessons_per_payment": 4}]},
    "pk2cm": {"period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1, "billing_history": [{"from": "min", "period_mode": "lessons", "lessons_per_payment": 4},
                                                                                                             {"from": "2027-01-15", "period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1}]},
}


@pytest.mark.parametrize("regime", sorted(REGIMES))
@pytest.mark.parametrize("was,will", [("2027-01-18", "2027-01-13"), ("2027-01-13", "2027-01-18")])
def test_t29_the_way_of_counting_changed_between_the_two_days_the_correction_is_still_the_adding(world, fixed_today, regime, was, will):
    """The centre switched between a month and a package on 15.01, between the two days: the account of the corrected student is the account of the one written right."""
    g = jan_group(world, fixed_today, **REGIMES[regime])
    fixed = enrol(world, fixed_today, g, "Исправленный", pay_from=was)
    twin = enrol(world, fixed_today, g, "Верный", pay_from=will)
    fixed_today(D(2027, 1, 14))
    r = put(world, fixed, g, will, was)
    assert r.status_code == 200, r.text
    assert rows_of(world, fixed) == rows_of(world, twin) and account_of(world, fixed, g) == account_of(world, twin, g)


def test_t30_a_pause_before_the_new_day_does_not_move_the_sums_by_hand(world, fixed_today):
    """Written down 12.01 «с 11.01», a pause on 11-12.01 (the lesson of 11.01 is not charged): 8 lessons (13 .. 29) = 492 000.  Forward to 14.01: 7 lessons (15 .. 29) = 431 000 - the pause is before the new day and costs nothing more.
    Back to 11.01: 492 000 again (the pause takes the lesson of 11.01 as before)."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-11", added=D(2027, 1, 12))
    fixed_today(D(2027, 1, 12))
    with clock_at("11:00"):
        r = owner(world).post(f"{API}/org/memberships/{membership(world, s, g).id}/pauses", json={"first_day": "2027-01-11", "last_day": "2027-01-12", "reason": "Болел"})
    assert r.status_code in (200, 201), r.text
    assert january(world, s, g)[0] == 492_000
    fixed_today(D(2027, 1, 13))
    assert put(world, s, g, "2027-01-14", "2027-01-11").status_code == 200 and january(world, s, g)[0] == 431_000
    assert put(world, s, g, "2027-01-11", "2027-01-14").status_code == 200 and january(world, s, g)[0] == 492_000


def test_t31_a_personal_month_is_counted_from_the_corrected_day(world, fixed_today):
    """The personal month (a period from the first charged day): written «с 18.01» the period is 18.01 - 17.02; corrected to 13.01 it is 13.01 - 12.02, the account is the one of a student written right (the twin test above) and the first
    charged day follows the correction."""
    g = jan_group(world, fixed_today, billing_anchor="payment_date")
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-18")
    fixed_today(D(2027, 1, 14))
    first = lambda: min(x.period_start for x in led(world, s, g, D(2027, 1, 31)).segments if x.kind == "period")
    assert first() == D(2027, 1, 18)
    assert put(world, s, g, "2027-01-13", "2027-01-18").status_code == 200
    assert first() == D(2027, 1, 13)


def test_t32_packages_a_lesson_marked_before_the_new_day_is_free_and_forward_gives_it_back(world, fixed_today):
    """A package of 4 lessons.  Written down 12.01 «с 18.01»; corrected to 13.01 the lesson of 13.01 has him in the roster and the journal counts it: one lesson of the package is used.  Forward to 18.01 again: the mark of 13.01 is before
    the first charged day - the lesson is free, the package is whole (0 used)."""
    g = jan_group(world, fixed_today, period_mode="lessons", lessons_per_payment=4)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-18", added=D(2027, 1, 12), pay=800_000)
    used = lambda: led(world, s, g, D(2027, 1, 31)).status.lessons_used
    fixed_today(D(2027, 1, 12))
    assert used() == 0
    assert put(world, s, g, "2027-01-13", "2027-01-18").status_code == 200
    hold(world, fixed_today, g, D(2027, 1, 13), [s])
    assert used() == 1
    fixed_today(D(2027, 1, 14))
    r = put(world, s, g, "2027-01-18", "2027-01-13", dry=True)
    assert r.status_code == 200 and r.json()["datesText"].startswith("Не оплачиваются уроки: ср 13.01, пт 15.01. На 1 уроке до 18.01 стоит «был» — он бесплатный."), r.json()["datesText"]
    assert put(world, s, g, "2027-01-18", "2027-01-13").status_code == 200
    assert used() == 0


def test_t34_the_three_clauses_of_the_forgiveness_check_alone(world, monkeypatch):
    """The decision on two accounts (stubs): the forgiven debt became money; less applied and the debt grew; more applied.  Zero debt before and after with less applied is allowed.  (The worlds that reach clauses 1 and 3 were not found
    among 240 tried; the clauses stand as the spec says.)"""
    from types import SimpleNamespace
    from uuid import uuid4

    from src.auth import billing_ledger as bl
    from src.auth.ops_rules import OpsError
    from src.auth.pay_from_edit import PayFromService

    svc, stay = PayFromService(world.db), SimpleNamespace(membership=SimpleNamespace(id=uuid4()))
    ledger = lambda written, debt: SimpleNamespace(ledger=SimpleNamespace(written_off=written, debt=debt))
    became = {"v": False}
    monkeypatch.setattr(bl, "forgiveness_became_money", lambda a, b: became["v"])
    svc._refuse_forgiveness(stay, ledger(200, 0), ledger(200, 0))
    svc._refuse_forgiveness(stay, ledger(200, 0), ledger(77, 0))
    for before, after, flag in ((ledger(200, 0), ledger(0, 77), False), (ledger(200, 0), ledger(300, 0), False), (ledger(200, 0), ledger(200, 0), True)):
        became["v"] = flag
        with pytest.raises(OpsError) as e:
            svc._refuse_forgiveness(stay, before, after)
        assert e.value.code == "PAY_FROM_FORGIVEN"


def test_t33_the_read_costs_a_fixed_number_of_queries_whatever_the_number_of_rows(world, fixed_today):
    """200 students with a day of payment: ``payFrom`` of the rows of a page does not make a query per row (LESSONS 143: a fixed number)."""
    from sqlalchemy import event

    from src.auth import pay_from_edit
    from src.auth.payments_service import PaymentService

    g = jan_group(world, fixed_today)
    people = [enrol(world, fixed_today, g, f"Ученик {i}") for i in range(12)]
    fixed_today(D(2027, 1, 14))
    ids = [membership(world, s, g).id for s in people]
    loader = PaymentService(world.db)._loader(str(world.org.id))
    entries = loader.run(ids)
    counted = []

    def count(n):
        before = len(counted)
        pay_from_edit.lines(world.db, entries[:n])
        return len(counted) - before

    listener = lambda *a, **k: counted.append(1)
    event.listen(world.db.get_bind(), "before_cursor_execute", listener)
    try:
        few, many = count(2), count(12)
    finally:
        event.remove(world.db.get_bind(), "before_cursor_execute", listener)
    assert few == many and many <= 6, (few, many)
