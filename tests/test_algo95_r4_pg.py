"""«Начало занятий» - the fixes after the final review of the code (ALGO95_R4_SPEC): worlds with numbers worked out by hand, red before the fix.  January 2027 (1.01 is a Friday), Mon / Wed / Fri 15:00 / 16:00 / 17:00, price 800 000."""
from datetime import date

import pytest

from tests.money1b_helpers import clock_at
from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo95_r3_pg import charged, early_intake, money_of_start  # noqa: F401
from tests.test_ledger_freeze_a_pg import led, no_exams, paid, part, stand  # noqa: F401  (fixtures)
from tests.test_lessons_start_pg import SLOTS, card, lines, put, schedule_of, summary  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date


def revise(world, g, lesson, weekday, at="10:00"):
    """Monday <-> Tuesday from 11.01 (the day of the first lesson of the group is corrected before it is held)."""
    with clock_at(at):
        r = owner(world).put(f"{API}/org/schedule/lessons/{lesson}/recurrence", json={"effectiveFrom": "2027-01-11", "dayOfWeek": weekday, "startTime": "15:00", "endTime": "16:00", "reason": "Перенос дня", "groupId": str(g.id)})
    assert r.status_code == 200, r.text


# ================================================================================================ p.1: one rule of the confirmation
def test_r4_1_yes_from_a_day_confirms_that_day_and_everybody_pays_from_it(world, fixed_today):
    """Added 28.11, 10.12, 03.01, the days from 11.01.  «Да, с 08.01» (Fri): 10 lessons of 13 (Fri 8 15 22 29, Mon 11 18 25, Wed 13 20 27) = 615 385 -> 615 000 for each, December 0, no question: two lines, the move and the
    confirmation of 08.01."""
    g, people = early_intake(world, fixed_today)
    r = put(world, g, "2027-01-08", "2027-01-11", answer="yes")
    assert r.status_code == 200 and r.json()["date"] == "2027-01-08", r.text
    assert charged(world, people, g) == [615_000, 615_000, 615_000]
    c = card(world, g)
    assert c["date"] == "2027-01-08" and c["confirmed"] is True and c["question"] is None
    assert len(lines(world, g, "lessons_start_set")) == 1 and [x.snapshot["date"] for x in lines(world, g, "lessons_start_confirmed")] == ["2027-01-08"]
    assert "lessonsStartOpen" not in summary(world)


def test_r4_1_a_plain_change_confirms_nothing_the_question_stands_and_the_answer_counts_from_the_new_start(world, fixed_today):
    """«Нет» on 11.01, then «Изменить» (no answer) to 13.01: the confirmation of 11.01 is not the start now - the question is on the card and in the list of the payments; «Нет» on 13.01: Wed 13 20 27, Fri 15 22 29, Mon 18 25
    = 8 of 13 = 492 308 -> 492 000 for each."""
    g, people = early_intake(world, fixed_today)
    assert put(world, g, "2027-01-11", "2027-01-11", answer="no").status_code == 200
    assert card(world, g)["confirmed"] is True and charged(world, people, g) == [554_000] * 3
    with clock_at("12:00"):
        r = put(world, g, "2027-01-13", "2027-01-11")
    assert r.status_code == 200, r.text
    c = card(world, g)
    assert c["date"] == "2027-01-13" and c["confirmed"] is False and c["question"] is not None and summary(world)["lessonsStartOpen"]["count"] == 1
    with clock_at("13:00"):
        assert put(world, g, "2027-01-13", "2027-01-13", answer="no").status_code == 200
    assert charged(world, people, g) == [492_000] * 3 and card(world, g)["confirmed"] is True and "lessonsStartOpen" not in summary(world)


def test_r4_1_there_and_back_the_last_confirmation_is_not_the_start_any_more(world, fixed_today):
    """«Нет» on 11.01; Monday becomes Tuesday (the start is Tue 12.01); «Нет» on 12.01; Tuesday becomes Monday again (the start is Mon 11.01): the LAST confirmation is 12.01, so 11.01 is not confirmed - the question again (it was
    «confirmed» by the older line of 11.01)."""
    g, people = early_intake(world, fixed_today)
    fixed_today(D(2027, 1, 6))
    with clock_at("09:00"):
        assert put(world, g, "2027-01-11", "2027-01-11", answer="no").status_code == 200
    revise(world, g, SLOTS[1], 2, "10:00")
    assert card(world, g)["date"] == "2027-01-12"
    with clock_at("11:00"):
        assert owner(world).put(f"{API}/org/groups/{g.id}/lessons-start", json={"date": "2027-01-12", "expected": "2027-01-12", "answer": "no"}).status_code == 200
    assert card(world, g)["confirmed"] is True
    revise(world, g, SLOTS[1], 1, "12:00")
    c = card(world, g)
    assert c["date"] == "2027-01-11" and c["confirmed"] is False and c["question"] is not None and summary(world)["lessonsStartOpen"]["count"] == 1
