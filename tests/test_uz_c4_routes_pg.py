"""UZ-С4 (server half of the codes): the answers that the screens used to read by the beginning of a Russian sentence now carry a CODE or a field of their own, the SAME in Russian and in Uzbek.

Each case goes through the route of the product twice: ``X-Lang: ru`` and ``X-Lang: uz`` (the texts on).  The code / field / flag must be equal; the words may differ (LESSONS 351: the answer is the
real one).  With ``C4_DUMP=<folder>`` the real answers are written down there: the tests of the screens take their samples from those files."""
import json
import os
import re
from datetime import date

import pytest

from src.core.request_lang import RequestLanguage

from tests.money1_helpers import lesson, now_4_nov  # noqa: F401  (fixtures)
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
API = "/api/v1/auth/org/groups"
CYR = re.compile("[А-Яа-яЁё]")


@pytest.fixture(autouse=True)
def texts_on(monkeypatch):
    monkeypatch.setenv("ALGO_UZ_TEXTS", "1")


def person(w, user, lang):
    c = make_client(w, user=user)
    c.app.add_middleware(RequestLanguage)
    c.headers.update({"X-Lang": lang})
    return c


def dump(name, lang, body):
    folder = os.environ.get("C4_DUMP")
    if folder:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, f"{name}.{lang}.json"), "w", encoding="utf-8") as f:
            json.dump(body, f, ensure_ascii=False, indent=1)


def open_lesson(w, day):
    from src.auth.schemas import StartAttendanceRequest

    day, lid = lesson(day)
    w.svc.reconcile_missed_group_attendance(str(w.org.id), str(w.group.id), StartAttendanceRequest(lessonDate=day, lessonId=lid), reconciled_by=str(w.admin.id), is_org_admin=True, money_right=True)
    return day, lid


def test_nobody_came_has_its_question_apart_and_the_message_is_the_title_plus_the_question(world, now_4_nov):
    day, lid = open_lesson(world, date(2026, 10, 29))
    got = {}
    for lang in ("ru", "uz"):
        body = {"lessonDate": day.isoformat(), "lessonId": lid, "status": "completed", "records": {str(s.id): "absent" for s in world.students}, "expectedVersion": 1, "confirmNobodyCame": False}
        r = person(world, world.owner, lang).post(f"{API}/{world.group.id}/attendance", json=body)
        assert r.status_code == 409, r.text
        got[lang] = r.json()["detail"]
        dump("nobody_came", lang, r.json())
        assert got[lang]["code"] == "NOBODY_CAME" and got[lang]["question"] and got[lang]["message"].endswith(got[lang]["question"])
    ru, uz = got["ru"], got["uz"]
    assert ru["message"] == f"Никто не пришёл. {ru['question']}"                      # the Russian words are exactly as they were
    assert not CYR.search(uz["question"]) and not CYR.search(uz["message"]) and uz["question"] != ru["question"]
    assert uz["message"].endswith(uz["question"]) and uz["message"] != uz["question"]


def test_an_excused_mark_without_a_reason_is_a_400_with_its_own_code_in_both_languages(world, now_4_nov):
    day, lid = open_lesson(world, date(2026, 10, 29))
    s1, s2, s3 = world.students
    for lang in ("ru", "uz"):
        body = {"lessonDate": day.isoformat(), "lessonId": lid, "status": "in_progress", "records": {str(s1.id): "excused", str(s2.id): "present", str(s3.id): "present"}, "expectedVersion": 1}
        r = person(world, world.owner, lang).post(f"{API}/{world.group.id}/attendance", json=body)
        assert r.status_code == 400, r.text
        dump("excuse_reason", lang, r.json())
        assert r.json()["detail"]["code"] == "EXCUSE_REASON_REQUIRED" and r.json()["detail"]["message"]
        if lang == "ru":
            assert r.json()["detail"]["message"] == "Укажите причину уважительного пропуска"
        else:
            assert not CYR.search(r.json()["detail"]["message"])
    # a reason that is too short is another refusal: a plain 400 with no code (the screen shows its words)
    body = {"lessonDate": day.isoformat(), "lessonId": lid, "status": "in_progress", "records": {str(s1.id): "excused", str(s2.id): "present", str(s3.id): "present"}, "expectedVersion": 1, "excuseReasons": {str(s1.id): "x"}}
    r = person(world, world.owner, "ru").post(f"{API}/{world.group.id}/attendance", json=body)
    assert r.status_code == 400 and r.json()["detail"] == "Причина должна содержать от 3 до 500 символов"


def test_a_role_without_the_money_right_is_refused_with_a_code_the_card_is_the_screens_own_words(world):
    for lang in ("ru", "uz"):
        r = person(world, world.admin, lang).get("/api/v1/auth/org/opening-balances")
        assert r.status_code == 403, r.text
        dump("money_denied", lang, r.json())
        assert r.json()["detail"]["code"] == "MONEY_ACCESS_DENIED"
        assert r.json()["detail"]["message"] == "Нет доступа к оплатам" if lang == "ru" else not CYR.search(r.json()["detail"]["message"])
