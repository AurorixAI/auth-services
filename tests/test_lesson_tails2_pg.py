"""LESSON-TAILS-2 С1 / С2 (PostgreSQL): «замена была снята и не вернулась» is said only about the substitution THIS cancellation took off, and the text names the true cause.

The rule has one place - ``DaysOffService.lost_substitution`` (readers: both days-off answers, the mark in the journal «Замены», the hand return of a lesson)."""
from datetime import timedelta

import pytest

from src.auth.ops_rules import short_name
from src.models.auth import LessonSubstitutionEvent
from tests.b2_helpers import build_d2, clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.ops_helpers import client
from tests.test_w1_cancel_pg import restore, sheet
from tests.test_w1b_pg import DAYS
from tests.test_w1r3_pg import put_teacher

pytestmark = needs_pg
DAY, LESSON = "2026-10-28", "lesson-l2"
NOT_BACK = "не вернулась — назначьте её заново"


@pytest.fixture
def w(pg_session, clock):
    clock.set("2026-10-21 14:00")
    world = build_d2(pg_session)
    world.clock = clock
    return world


def later(w, minutes=10):
    w.clock.set((w.clock.state["now"] + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M"))


def day_off(w):
    r = client(w, "owner").post(DAYS, json={"dateFrom": DAY, "dateTo": DAY, "reason": "Хайит"})
    assert r.status_code in (200, 201), r.text
    return r.json()


def void(w, made):
    r = client(w, "owner").post(f"{DAYS}/{made['dayOff']['id']}/void")
    assert r.status_code == 200, r.text
    return r.json()


def marks(w):
    w.db.expire_all()
    return w.db.query(LessonSubstitutionEvent).filter_by(org_id=w.org.id, action="day_off_voided").count()


def test_a_day_off_took_the_substitute_off_and_gave_it_back_empty_the_warning_names_the_day_off(w):
    put_teacher(w, w.G1, LESSON, DAY, w.D)
    later(w)
    out = void(w, day_off(w))
    (warning,) = out["warnings"]
    assert warning["substituteName"] == short_name(w.D) and "была снята выходным" in warning["message"] and warning["message"].endswith(NOT_BACK)


def test_b_the_second_day_off_of_the_same_owner_does_not_blame_the_first_ones_cancellation(w):
    put_teacher(w, w.G1, LESSON, DAY, w.D)
    later(w)
    assert len(void(w, day_off(w))["warnings"]) == 1
    first = marks(w)
    later(w)
    made = day_off(w)                                         # the lesson has no substitute now: the second day off takes nothing off it
    later(w)
    out = void(w, made)
    assert out["warnings"] == [] and [x["lessonId"] for x in out["restored"]] == [LESSON]
    assert marks(w) == first                                  # «Замены»: no second mark


def test_c_assigned_again_between_the_day_offs_the_second_one_takes_that_one_off_and_says_who(w):
    put_teacher(w, w.G1, LESSON, DAY, w.D)
    later(w)
    void(w, day_off(w))
    later(w)
    put_teacher(w, w.G1, LESSON, DAY, w.C)
    later(w)
    made = day_off(w)
    later(w)
    (warning,) = void(w, made)["warnings"]
    assert warning["substituteName"] == short_name(w.C) and f"({short_name(w.C)})" in warning["message"]


def test_d_the_hand_cancellation_given_back_and_cancelled_again_warns_only_for_what_the_last_one_took(w):
    put_teacher(w, w.G1, "lesson-l1", "2026-10-26", w.D)
    sheet(w, "admin", w.G1, "lesson-l1", "2026-10-26")
    later(w)
    (first,) = restore(w, "admin", w.G1, "lesson-l1", "2026-10-26").json()["warnings"]
    assert first["code"] == "SUBSTITUTE_NOT_RESTORED" and "была снята при отмене урока" in first["message"] and first["message"].endswith(NOT_BACK)      # С2: the true cause
    assert "выходным" not in first["message"]
    later(w)
    sheet(w, "admin", w.G1, "lesson-l1", "2026-10-26")        # the same administrator cancels again: there is nothing to take off
    later(w)
    assert restore(w, "admin", w.G1, "lesson-l1", "2026-10-26").json()["warnings"] == []


def test_e_a_substitution_taken_off_by_hand_before_the_cancellation_is_not_this_cancellations_loss(w):
    put_teacher(w, w.G1, "lesson-l1", "2026-10-26", w.D)
    put_teacher(w, w.G1, "lesson-l1", "2026-10-26", w.A)             # back to the group's own teacher = the assignment is taken off by hand
    later(w)
    sheet(w, "admin", w.G1, "lesson-l1", "2026-10-26")
    later(w)
    assert restore(w, "admin", w.G1, "lesson-l1", "2026-10-26").json()["warnings"] == []
