"""REGIME-PREVIEW правка 3, хвост 1 (03.12.2026): the time of a lesson by the schedule is read in ONE place (``ledger_service.occurrence_start``); the order of hand-out, the book of the saving and the lessons that
wait for a mark all read it from there.  A lesson whose time cannot be read has NO start (the callers count it as «before any moment»)."""
import re
from datetime import date, datetime
from pathlib import Path

from src.auth import ledger_service as ls

SRC = Path(__file__).resolve().parent.parent / "src" / "auth"
DAY = date(2026, 12, 7)


def test_the_start_is_the_tashkent_wall_time_as_naive_utc():
    assert ls.occurrence_start(DAY, {"id": "mon", "startTime": "15:00", "endTime": "16:00"}) == datetime(2026, 12, 7, 10, 0)
    assert ls.occurrence_start(DAY, {"id": "mon", "startTime": "00:30", "endTime": "01:30"}) == datetime(2026, 12, 6, 19, 30)      # before midnight in UTC


def test_a_lesson_whose_time_cannot_be_read_has_no_start_and_is_left_out_of_the_map():
    broken = [{"id": "a", "startTime": None, "endTime": None}, {"id": "b", "startTime": "xx", "endTime": "yy"}, {"id": "c", "startTime": "18:00", "endTime": "17:00"}]
    ok = {"id": "d", "startTime": "09:00", "endTime": "10:00"}
    assert [ls.occurrence_start(DAY, o) for o in broken] == [None, None, None]
    assert ls.starts_in(DAY, [*broken, ok]) == {"d": datetime(2026, 12, 7, 4, 0)}


def test_the_time_of_a_lesson_is_parsed_in_one_place_only():
    parsers = {name: len(re.findall(r"_validate_lesson_time_range|lesson_start_as_naive_utc", (SRC / f"{name}.py").read_text(encoding="utf-8"))) for name in ("payments_service", "ledger_service", "regime_preview")}
    assert parsers == {"payments_service": 0, "ledger_service": 1, "regime_preview": 0}, parsers      # the ones that need a start ask ``ledger_service.occurrence_start``
