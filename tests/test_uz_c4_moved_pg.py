"""UZ-С4: the reason of a MOVED lesson comes apart from its wrapper («Перенесён на 29.10, 16:00–17:30: причина») in ``movedReasons`` of the attendance answer, the same in both languages.

The screen of a moved lesson says the move itself («Урок перенесён на чт, 29.10, 16:00») and the reason alone; it used to cut the wrapper by its Russian words, and an Uzbek wrapper is another text."""
import json
import os

import pytest

from src.auth import stored_texts as st

from tests.test_lesson_move_direct_pg import BODY, L, move  # noqa: F401
from tests.b2_helpers import API, build_d2, client, clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.test_ops_b2_decide_pg import one, sync, w  # noqa: F401  (fixtures)
from tests.uz_e2e import needs_uz, uz_client

pytestmark = [needs_pg, needs_uz, pytest.mark.time_limit(300)]


def dump(name, lang, body):
    folder = os.environ.get("C4_DUMP")
    if folder:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, f"{name}.{lang}.json"), "w", encoding="utf-8") as f:
            json.dump(body, f, ensure_ascii=False, indent=1)


def attendance(w, group, lang):
    c = client(w, "admin")
    c = uz_client(c) if lang == "uz" else c
    r = c.get(f"{API}/org/groups/{group.id}/attendance", params={"date_from": "2026-10-01", "date_to": "2026-10-31"})
    assert r.status_code == 200, r.text[:300]
    return r.json()


def test_the_reason_of_a_move_is_a_field_in_both_languages_and_a_person_sentence_that_only_looks_like_the_wrapper_is_not_cut(w, sync):
    assert move(w).status_code == 200
    g, lesson, _ = L(w, "L2", "2026-10-28")
    got = {lang: attendance(w, g, lang) for lang in ("ru", "uz")}
    for lang, body in got.items():
        dump("attendance_moved", lang, body)
    key = "2026-10-28_" + lesson
    ru, uz = got["ru"], got["uz"]
    assert ru["cancellationReasons"][key] == "Перенесён на 29.10, 16:00–17:30: Перенос по просьбе центра"      # the Russian text is as it was
    assert ru["movedReasons"] == {key: "Перенос по просьбе центра"} and uz["movedReasons"] == {key: "Перенос по просьбе центра"}          # the words of the person: the same in both
    assert uz["cancellationReasons"][key] != ru["cancellationReasons"][key] and uz["cancellationReasons"][key].endswith("Перенос по просьбе центра")
    assert uz["cancellationReasons"][key] != uz["movedReasons"][key]


def test_moved_reason_of_reads_only_what_moved_text_wrote():
    text = st.moved_text("29.10", "16:00", "17:30", "Личные обстоятельства")
    assert st.moved_reason_of(text) == "Личные обстоятельства"
    assert st.moved_reason_of(st.moved_text("29.10", "16:00", "17:30", "Один: два\nтри")) == "Один: два\nтри"
    long = st.moved_text("29.10", "16:00", "17:30", "я" * 600)                                    # the writer cuts at 500 (the row of the base holds the cut text)
    assert len(long[:500]) == 500 and st.moved_reason_of(long[:500]) == "я" * (500 - len(text) + len("Личные обстоятельства"))
    for other in ("Перенесён на завтра: болею", "Перенесён на 29.10, 16:00: без конца", "Заболел преподаватель", "", None, "перенесён на 29.10, 16:00–17:30: x"):
        assert st.moved_reason_of(other) is None, other
