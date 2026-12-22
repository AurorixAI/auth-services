"""UZ-С3 А3: a Russian sentence the server wrote into a column is recognised and built again by the SAME Russian function; the pair comes from the mechanism of С1.  Needs the processed modules (``ALGO_UZ_TEXTS=1``).
No database: the functions of the code are called in a request with a list of pairs of its own."""
import asyncio
import contextlib
import json
import os
import re
from types import SimpleNamespace

import pytest

pytestmark = [pytest.mark.time_limit(120), pytest.mark.skipif(os.environ.get("ALGO_UZ_TEXTS") != "1", reason="the processed modules exist only with ALGO_UZ_TEXTS=1")]
CYR = re.compile("[\u0400-\u04ff]")


@contextlib.contextmanager
def request(uz=True):
    from src.core.uz import runtime

    reg = {}
    tokens = (runtime.REG.set(reg), runtime.STORED.set({} if uz else None))
    try:
        yield reg
    finally:
        runtime.REG.reset(tokens[0])
        runtime.STORED.reset(tokens[1])


def pair_written_by_the_writer(make):
    with request() as reg:
        text = make()
    return text, reg.get(text)


def pair_made_by_the_reader(kind, text):
    from src.core.uz import stored

    with request() as reg:
        assert stored.read(kind, text) == text                     # the text goes out as it is
    return reg.get(text, "none")


def cases():
    from src.auth import days_off, stored_texts as st

    return {
        "day off": lambda: days_off.lesson_reason_text("Хайит"),
        "moved": lambda: st.moved_text("05.11", "10:00", "11:30", "по просьбе родителей"),
        "released-1": lambda: st.day_off_released_text("Хайит", st.ENDING_STAYS_HOLIDAY),
        "released-2": lambda: st.day_off_released_text("Хайит", st.ENDING_KEPT_HOLIDAY_PAYROLL_CLOSED),
        "released-3": lambda: st.day_off_released_text("Хайит", st.ENDING_CENTRE_AGAIN),
        "released-4": lambda: st.day_off_released_text("Хайит", st.ENDING_WAITS_AGAIN),
        "released-5": lambda: st.day_off_released_text("Хайит", st.ENDING_CONFIRM_AGAIN),
        "converted": lambda: st.day_off_converted_text("Хайит"),
        "returned": lambda: st.day_off_returned_text("Хайит"),
        "gone-1": lambda: st.substitute_gone_text("Рахимов А.", st.WHY_NOT_TEACHING),
        "gone-2": lambda: st.substitute_gone_text("Рахимов А.", st.WHY_LEFT_CENTRE),
    }


@pytest.mark.parametrize("name", list(cases()))
def test_the_reader_makes_the_very_pair_the_writer_made(name):
    """The pair of the reader (a request that only READS the column) equals the pair of the code that wrote it: one Russian function, one Uzbek text; the reason is the person's, the rest is Uzbek."""
    text, written = pair_written_by_the_writer(cases()[name])
    assert isinstance(written, str) and CYR.search(text), (name, written)
    read = pair_made_by_the_reader("cancellation_reason", text)
    assert read == written, (name, read, written)
    assert [w for w in re.findall(r"[А-Яа-яЁё]+", read)] in (["Хайит"], ["Рахимов", "А"], [], ["по", "просьбе", "родителей"]), read


@pytest.mark.parametrize("text", [
    "Перенесён на 31.02, 10:00–11:30: причина", "Перенесён на 05.13, 10:00–11:30: причина", "Перенесён на 05.11, 25:00–11:30: причина", "Перенесён на 05.11, 10:00–11:60: причина",
    "Перенесён на 5.11, 10:00–11:30: причина", "Перенесён на 05.11, 10:00–11:30: ", "Выходной ()", "Выходной «» отменён: ждущая отмена снова ждёт решения",
    "Выходной «X» отменён: что-то другое", "Заменяющий Y больше не дышит. Нужно новое решение.", "Заболел, температура", "Урок отменён", "Хайит", "Выходной (Хайит) и ещё слова",
])
def test_what_is_not_recognised_stays_a_russian_text_with_no_pair(text):
    assert pair_made_by_the_reader("comment", text) == "none"


def test_a_person_who_wrote_the_words_of_the_dictionary_keeps_them():
    """«Урок отменён» is a constant of the dictionary; a person's reason with the same words is NOT looked up among the constants (the closed set is four placeholders)."""
    assert pair_made_by_the_reader("cancellation_reason", "Урок отменён") == "none"
    assert pair_made_by_the_reader("cancellation_reason", "Урок уже отменён") == "none"


@pytest.mark.parametrize("text,uz", [("Отмена подтверждена", "Bekor qilish tasdiqlandi"), ("Преподаватель отозвал отмену", "Oʻqituvchi bekor qilishni qaytarib oldi"),
                                      ("Автор отмены отозвал её", "Bekor qilish muallifi uni qaytarib oldi")])
def test_the_placeholder_reasons_the_code_writes_are_known_by_their_text(text, uz):
    assert pair_made_by_the_reader("cancellation_reason", text) == uz


@pytest.mark.parametrize("reason", ['Хайит «Новый» год', "Хайит (1) (2)", "Хайит: 5", "Х» отменён: ждущая отмена снова ждёт решения", "Х» отменён: урок вернулся. Нужно новое решение.", "а\nб"])
def test_a_reason_with_quotes_brackets_a_colon_or_the_words_of_the_ending_is_whole_uzbek_or_whole_russian(reason):
    """Test 5 of the spec: every text the writer can make is read back to the SAME pair the writer made (or no pair at all): never a mixture."""
    from src.auth import stored_texts as st

    for make in (lambda: st.day_off_released_text(reason, st.ENDING_WAITS_AGAIN), lambda: st.day_off_returned_text(reason), lambda: st.day_off_converted_text(reason)):
        text, written = pair_written_by_the_writer(make)
        read = pair_made_by_the_reader("correction_reason", text)
        assert read in (written, "none"), (text, read, written)
        if isinstance(read, str) and read != "none":
            assert not re.findall(r"[А-Яа-я]+ [А-Яа-я]+ (?:отмена|урок)", read), read          # none of the words of the sentence is left Russian


def test_a_russian_request_reads_nothing():
    from src.core.uz import stored

    with request(uz=False) as reg:
        stored.read("comment", "Отмена подтверждена")
        assert reg == {}


def test_a_reason_cut_at_500_signs_is_not_recognised():
    from src.auth import stored_texts as st

    text = st.day_off_released_text("Х" * 600, st.ENDING_WAITS_AGAIN)[:500]
    assert pair_made_by_the_reader("correction_reason", text) == "none"


def test_the_line_of_the_history_glues_the_reason_after_it_is_read():
    """``entry_text``: «Отметки исправлены: Выходной (Хайит)» is whole Uzbek; with a person's reason it is a pair with the reason as he wrote it; the Russian text is the same as before."""
    from src.auth import substitution_lists as sl

    row = SimpleNamespace(kind=sl.CORRECTED, reason="Выходной (Хайит)")
    with request() as reg:
        ru = sl.entry_text(row)
    assert ru == "Отметки исправлены: Выходной (Хайит)"
    assert reg[ru] == "Belgilar tuzatilgan: Dam olish kuni (Хайит)", reg.get(ru)
    assert sl.entry_text(row) == ru                                            # a Russian request: the same text, no list
    with request() as reg:
        both = sl.entry_text(SimpleNamespace(kind=sl.CORRECTED, reason="болел"))
    assert both == "Отметки исправлены: болел" and reg[both] == "Belgilar tuzatilgan: болел"


def run_exit(body, route_fields, reg_setup=lambda: None):
    from src.core.uz import outgoing, runtime

    async def app(scope, receive, send):
        reg_setup()
        raw = json.dumps(body, ensure_ascii=False).encode()
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": raw})

    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        sent.append(m)

    outgoing.load_fields()
    asyncio.run(outgoing.UzOutgoing(app)({"type": "http", "method": "GET", "path": "/x", "headers": [(b"x-lang", b"uz")]}, receive, send))
    return json.loads(sent[1]["body"])


def test_the_exit_translates_the_fields_of_the_kind_pair_by_the_stored_sentences_only():
    """``cancellationReasons`` is a dictionary by the number of a lesson: its values take the kind of the dictionary; a person's reason and a phrase of the dictionary typed by a person stay as they are."""
    from src.core.uz import outgoing

    assert outgoing.kind_of("cancellationReasons", "GET /x") == "pair" and outgoing.kind_of("comment", "GET /x") == "pair"
    out = run_exit({"cancellationReasons": {"12": "Выходной (Хайит)", "13": "Отмена подтверждена", "14": "болел", "15": "Урок отменён"}, "comment": "Заменяющий Рахимов А. больше не ведёт уроки. Нужно новое решение.",
                    "previous": {"cancellationReason": "Отмена подтверждена"}, "reason": "Перенесён на 05.11, 10:00–11:30: болел", "name": "Выходной (Хайит)"}, None)
    assert out["cancellationReasons"] == {"12": "Dam olish kuni (Хайит)", "13": "Bekor qilish tasdiqlandi", "14": "болел", "15": "Урок отменён"}
    assert out["comment"] == "Almashtiruvchi Рахимов А. endi dars oʻtmaydi. Yangi qaror kerak."
    assert out["previous"]["cancellationReason"] == "Bekor qilish tasdiqlandi" and out["reason"].startswith("05.11 sanasiga koʻchirildi, 10:00–11:30")
    assert out["name"] == "Выходной (Хайит)"                                    # a field of the kind data is never touched


@pytest.mark.parametrize("ru,place", [
    ("отработка за {0} назначена на {1}", "auth/router.py:create_one_off_lesson"), ("отметка урока {0}", "auth/router.py:_mark_watch"),
    ("пауза {0}–{1} поставлена", "auth/logica_router.py:create_pause"), ("пауза{0} изменена", "auth/logica_router.py:patch_pause"), ("пауза{0} снята", "auth/logica_router.py:void_pause"),
    ("урок {0} возвращён на отметку", "auth/lesson_return_router.py:return_held_lesson"), ("урок {0} отменён", "auth/lesson_cancel.py:LessonCancelMixin._cancel_locked"),
    ("урок {0}, урок возвращён", "auth/lesson_cancel.py:LessonCancelMixin._restore_locked")])
def test_every_dynamic_what_of_the_journal_has_its_entry_in_the_dictionary(ru, place):
    """The ``what`` of the lines of the journal (spec: router.py, logica_router.py, lesson_return_router.py, lesson_cancel.py): the template has its entry at its place, so the pair is written when the line is."""
    from src.core.uz import catalog

    entry, why = catalog.resolve(ru, place)
    assert entry is not None and "{0}" in entry["uz"], (ru, place, why)


def test_the_reasons_of_lessons_are_translated_under_their_real_keys():
    """Opus С3 №3: the key of a lesson begins with a date («2026-10-28_lesson-l2») and was read as a day of a calendar: no reason was ever translated."""
    out = run_exit({"cancellationReasons": {"2026-10-28_lesson-l2": "Перенесён на 29.10, 16:00–17:30: болел", "2026-10-29_lesson-l3": "Выходной (Хайит)", "2026-10-30_lesson-l4": "болел", "2026-10-31_l5": "Исправлено"}}, None)
    assert out["cancellationReasons"] == {"2026-10-28_lesson-l2": "29.10 sanasiga koʻchirildi, 16:00–17:30: болел", "2026-10-29_lesson-l3": "Dam olish kuni (Хайит)", "2026-10-30_lesson-l4": "болел", "2026-10-31_l5": "Исправлено"}


def test_a_translation_by_the_text_does_not_depend_on_what_was_opened_before():
    """Opus С3 №7: «Оплачено до» had one translation until the first opening of «Остатки» loaded ``openings_excel``.  After the start of the service no module of ``src.auth`` is left to load."""
    from tests.test_uz_c1_core import child

    left = child("""
        import json, pkgutil, sys
        import src.api.main_v2
        import src.auth
        print(json.dumps([m.name for m in pkgutil.walk_packages(src.auth.__path__, "src.auth.") if m.name not in sys.modules]))
    """, True)
    assert left == []
