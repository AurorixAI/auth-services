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
    """18.01 -> 13.01: the month 369 000 -> 492 000 (6 -> 8 lessons of 13); the probe writes nothing, the write answers the same; 800 000 are paid, the lessons 13 and 15 are covered: «Преподавателю за них платят»."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay=800_000)
    assert january(world, s, g) == (369_000, "lessons", 6, 13) and sums(world, s, g) == (369_000, 0, 431_000)
    fixed_today(D(2027, 1, 14))
    r = put(world, s, g, "2027-01-13", "2027-01-18", dry=True)
    assert r.status_code == 200, r.text
    probe = r.json()
    assert probe["dryRun"] is True and probe["date"] == "2027-01-13" and probe["issued"] is None and probe["savedText"] == "Оплата с 13.01"
    assert probe["money"] == [{"title": "Сумма за январь:", "rows": [{"label": "Ученик Лола", "was": 369_000, "will": 492_000}], "notes": []}]
    assert probe["datesText"] == "Добавятся уроки: ср 13.01, пт 15.01. Их можно будет отметить. Преподавателю за них платят."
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
    assert probe["datesText"] == "Не оплачиваются: пн 11.01, ср 13.01, пт 15.01. На 2 уроках до 18.01 стоит «был» — они бесплатные. Преподавателю за них платят."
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
    assert r.json()["datesText"].startswith("Добавятся уроки: ср 13.01, пт 15.01. Их можно будет отметить. 11.01 уже отмечен без него: добавьте отметку в журнале."), r.json()["datesText"]
    assert r.json()["money"][0]["rows"] == [{"label": "Ученик Лола", "was": 369_000, "will": 554_000}]


def test_t05_a_long_list_of_lessons_is_one_phrase(world, fixed_today):
    """More than six lessons: «12 уроков с 11.01 по 05.02» (from 01.01 to 15.01: Fri 1, Mon 4, Wed 6, Fri 8, Mon 11, Wed 13, Fri 15 - seven lessons)."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-18", added=D(2027, 1, 14))
    fixed_today(D(2027, 1, 14))
    r = put(world, s, g, "2027-01-01", "2027-01-18", dry=True)
    assert r.status_code == 200, r.text
    assert r.json()["datesText"].startswith("Добавятся уроки: 7 уроков с 01.01 по 15.01. Их можно будет отметить."), r.json()["datesText"]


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


def test_t07_another_personal_price_between_the_places_is_a_refusal(world, fixed_today):
    """500 000 from 11.01 and 600 000 from 15.01 (set later): forward to 18.01 would price the stay by the second one behind his back - 409 PAY_FROM_PRICE, nothing written."""
    g = jan_group(world, fixed_today)
    s = enrol(world, fixed_today, g, "Лола", pay_from="2027-01-11", added=D(2027, 1, 11), price_override={"amount": 500_000, "reason": "Договорённость"})
    fixed_today(D(2027, 1, 12))
    with clock_at("11:00"):
        r = owner(world).put(f"{API}/org/memberships/{membership(world, s, g).id}/price-override", json={"amount": 600_000, "valid_from": "2027-01-15", "reason": "Новая цена"})
    assert r.status_code == 200, r.text
    before = rows_of(world, s)
    for dry in (True, False):
        r = put(world, s, g, "2027-01-18", "2027-01-11", dry=dry)
        assert r.status_code == 409 and code_of(r) == "PAY_FROM_PRICE" and "С 15.01 стоит другая цена: 600\u00a0000\u00a0сум" in r.json()["detail"]["message"], r.text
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
