"""LESSON-TAILS (no database): the rule «the lesson is over» in ONE function, the title of the dry run of a day off and the sentences of «Отменить выходной» - every expectation worked by hand."""
from datetime import date, datetime, timezone

from src.auth import business_clock as bc
from src.auth.days_off import DayOffLesson, applied_summary, plan_head, void_summary
from src.auth.lesson_substitutions import SubstitutionsBase
from src.auth.lesson_teachers import _has_ended


def at(hh: int, mm: int) -> datetime:
    return datetime(2026, 11, 25, hh, mm, tzinfo=timezone.utc)


def test_a_lesson_is_over_from_the_minute_it_ends_one_function():
    """Hand: the lesson 10:00-11:30 (end 690 minutes) of today.  11:29 = 689 < 690: not over; 11:30 = 690: over; 11:31: over.  A past day: over at 00:00; a day ahead: never; no known end: over
    only on a past day."""
    today, end = date(2026, 11, 25), 11 * 60 + 30
    assert [bc.lesson_has_ended(today, end, at(h, m)) for h, m in ((11, 29), (11, 30), (11, 31), (0, 0))] == [False, True, True, False]
    assert bc.lesson_has_ended(date(2026, 11, 24), end, at(0, 0)) is True
    assert bc.lesson_has_ended(date(2026, 11, 26), end, at(23, 59)) is False
    assert (bc.lesson_has_ended(today, None, at(23, 59)), bc.lesson_has_ended(date(2026, 11, 24), None, at(0, 0))) == (False, True)


def test_the_payer_of_a_past_lesson_asks_the_same_function(monkeypatch):
    """``lesson_teachers._has_ended`` (the payer of a lesson that was not opened) is the same rule on the business clock: at 11:29 not over, at 11:30 over."""
    for hh, mm, expected in ((11, 29, False), (11, 30, True)):
        monkeypatch.setattr(bc, "business_now", lambda hh=hh, mm=mm: datetime(2026, 11, 25, hh, mm))
        assert _has_ended(date(2026, 11, 25), 11 * 60 + 30) is expected


def lessons(n, groups=1):
    return [DayOffLesson(groupId=str(i % groups), groupName=f"Г{i % groups}", lessonId="l", date=date(2026, 11, 30)) for i in range(n)]


def test_the_title_of_the_dry_run_of_a_day_off():
    """Hand: nothing to cancel, one hand cancellation to turn into a holiday -> «Новых отмен не будет»; nothing at all -> «Уроков для отмены нет»; 2 lessons in 1 group -> «Будут отменены 2 урока в 1 группе»
    (the names of the groups are not in the title: the screen takes them from the list of lessons); lessons to cancel AND to convert: the cancel title."""
    assert plan_head([], lessons(1)) == "Новых отмен не будет"
    assert plan_head([], lessons(1), (), 1) == "Новых отмен не будет: 1 ждущая отмена станет праздником"          # DAYOFF-2А С8а: the declension is the server's
    assert [plan_head([], (), (), n) for n in (2, 4, 5, 11, 21, 22)] == [f"Новых отмен не будет: {n} {w} праздником" for n, w in ((2, "ждущие отмены станут"), (4, "ждущие отмены станут"), (5, "ждущих отмен станут"), (11, "ждущих отмен станут"), (21, "ждущая отмена станет"), (22, "ждущие отмены станут"))]
    assert plan_head([], []) == "Уроков для отмены нет"
    assert plan_head(lessons(2), lessons(1)) == "Будут отменены 2 урока в 1 группе"
    assert plan_head(lessons(3, groups=2)) == "Будут отменены 3 урока в 2 группах"


def test_the_kind_change_phrase_never_says_none():
    """СФ1. Hand: a snapshot with both kinds -> «по вине центра → праздник»; a snapshot without the kinds, or with one side only -> ``None`` (the screen shows the line without the words, never «None → None»)."""
    phrase = SubstitutionsBase._kind_change_phrase
    assert phrase({"cancellationKind": {"from": "centre", "to": "holiday"}}) == "по вине центра → праздник"
    assert phrase({}) is None and phrase({"cancellationKind": None}) is None and phrase({"cancellationKind": {"from": "centre"}}) is None and phrase({"cancellationKind": {"to": "holiday"}}) is None


def test_the_sentences_of_the_void_and_of_the_apply():
    """Hand (the numbers are restored / waiting again / still cancelled): zero parts are left out and the first part opens the sentence; 1 урок / 2 урока / 5 уроков / 11 уроков / 21 урок."""
    assert void_summary(1, 1, 1, dry_run=False) == "Выходной отменён. В расписание вернулось: 1 урок; снова ждут решения: 1 урок; остались отменёнными: 1 урок."
    assert void_summary(0, 2, 0, dry_run=False) == "Выходной отменён. Снова ждут решения: 2 урока."
    assert void_summary(5, 0, 11, dry_run=False) == "Выходной отменён. В расписание вернулось: 5 уроков; остались отменёнными: 11 уроков."
    assert void_summary(0, 0, 0, dry_run=False) == "Выходной отменён."
    assert void_summary(21, 2, 1, dry_run=True) == "Вернём в расписание: 21 урок; снова будут ждать решения: 2 урока; останутся отменёнными: 1 урок"
    assert void_summary(0, 0, 0, dry_run=True) == "В расписание не вернётся ни один урок"
    assert applied_summary(3, 0, 0) == "Выходной назначен: отменено уроков 3." and applied_summary(3, 1, 2) == "Выходной назначен: отменено уроков 3, отмена переведена в праздник: 1, не отменены 2."
