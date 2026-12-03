"""REGIME-PREVIEW правка 3, А5: the ONE classifier of the state of a lesson (``lesson_state``) that the profile of the payroll of a teacher and the window of the change of the way of paying both use."""
from types import SimpleNamespace

from src.auth import lesson_state as st


def row(status):
    return SimpleNamespace(status=status)


def test_the_state_of_a_lesson_is_cancelled_completed_or_open():
    assert st.of_row(None) == st.OPEN and st.of_row(row("in_progress")) == st.OPEN and st.of_row(row("scheduled")) == st.OPEN
    assert st.of_row(row("completed")) == st.COMPLETED and st.of_row(row("cancelled")) == st.CANCELLED
