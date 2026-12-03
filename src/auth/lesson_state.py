"""THE one classifier of the state of a lesson of the schedule (REGIME-PREVIEW правка 3, А5).

A lesson of the schedule is in ONE of three states by its attendance row: CANCELLED (the row says so, whatever the kind), COMPLETED (a closed attendance) or OPEN (no row, or a row that is not closed: «без отметки» /
«урок начат и не закрыт»).  The profile of the payroll of a teacher and the window of the change of the way of paying (lessons that wait for a mark) never judge the same lesson twice in two ways.  The words and the reason codes
of the profile («Не вошли в зарплату») are the profile's own (``my_payroll_profile``)."""
from __future__ import annotations

from typing import Any

# the state of a lesson by its row
CANCELLED, COMPLETED, OPEN = "cancelled", "completed", "open"


def of_row(row: Any) -> str:
    """The state of a lesson by its attendance row (``None`` = there is no row: the lesson was not opened)."""
    status = getattr(row, "status", None)
    if status == "cancelled":
        return CANCELLED
    if status == "completed":
        return COMPLETED
    return OPEN
