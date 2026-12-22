"""UZ-С4 (server half of the codes): the answers that the screens used to read by the beginning of a Russian sentence now carry a CODE or a field of their own, the SAME in Russian and in Uzbek.

Each case goes through the route of the product twice: ``X-Lang: ru`` and ``X-Lang: uz`` (the texts on).  The code / field / flag must be equal; the words may differ (LESSONS 351: the answer is the
real one).  With ``C4_DUMP=<folder>`` the real answers are written down there: the tests of the screens take their samples from those files."""
import json
import os
import re
from datetime import date

import pytest

from tests.money1_helpers import lesson, now_4_nov  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import fixed_today  # noqa: F401  (fixture)
from tests.test_student_archive_pg import two  # noqa: F401  (fixture)
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.uz_e2e import needs_uz, uz_client

pytestmark = [needs_pg, needs_uz, pytest.mark.time_limit(300)]
API = "/api/v1/auth/org/groups"
CYR = re.compile("[А-Яа-яЁё]")


def person(w, user, lang):
    c = make_client(w, user=user)
    return uz_client(c) if lang == "uz" else c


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
    assert r.status_code == 400 and r.json()["detail"] == "Причина должна содержать от 3 до 300 символов"


def test_a_role_without_the_money_right_is_refused_with_a_code_the_card_is_the_screens_own_words(world):
    for lang in ("ru", "uz"):
        r = person(world, world.admin, lang).get("/api/v1/auth/org/opening-balances")
        assert r.status_code == 403, r.text
        dump("money_denied", lang, r.json())
        assert r.json()["detail"]["code"] == "MONEY_ACCESS_DENIED"
        assert r.json()["detail"]["message"] == "Нет доступа к оплатам" if lang == "ru" else not CYR.search(r.json()["detail"]["message"])


# ----------------------------------------------------------------------------------------------------------------------------------------------- student archive (409 codes)
def test_the_archive_conflicts_of_a_student_have_codes_the_card_out_of_date_is_read_by_the_code(two):
    from tests.test_student_archive_pg import STUDENTS, archive

    s = two.student
    ru_again = []
    for lang in ("ru", "uz"):
        r = person(two, two.admin, lang).post(f"{STUDENTS}/{s.id}/restore", json={"group_ids": [str(two.second.id)]})
        assert r.status_code == 409 and r.json()["detail"]["code"] == "STUDENT_NOT_ARCHIVED", r.text
        dump("archive_not_archived", lang, r.json())
        assert (r.json()["detail"]["message"] == "Ученик не в архиве") == (lang == "ru") and (not CYR.search(r.json()["detail"]["message"])) == (lang == "uz")
    archive(two, s)
    for lang in ("ru", "uz"):
        r = person(two, two.owner, lang).post(f"{STUDENTS}/{s.id}/archive", json={"reason": "Второй раз"})
        assert r.status_code == 409 and r.json()["detail"]["code"] == "STUDENT_ALREADY_ARCHIVED", r.text
        dump("archive_already", lang, r.json())
        ru_again.append(r.json()["detail"]["message"])
    assert ru_again[0] == "Ученик уже в архиве" and not CYR.search(ru_again[1])
    # a refusal that is not about the state of the card (a diagnostic link for an archived student) stays a plain sentence: no code, the dialog stays open
    r = person(two, two.admin, "ru").post(f"{STUDENTS}/{s.id}/archive", json=None)
    assert r.status_code == 409


# ----------------------------------------------------------------------------------------------------------------------------------------------- the day of «Оплата с» (a reason apart)
def test_the_day_of_the_charge_has_its_reason_apart_the_sentence_of_a_return_has_none(world, fixed_today):
    from tests.money1b_helpers import add, fresh_student, opening_world
    from tests.test_pay2_api_pg import API as PAY_API

    opening_world(world, fixed_today)
    ru = person(world, world.owner, "ru").get(f"{PAY_API}/org/groups/{world.group.id}/pay-from-default").json()
    uz = person(world, world.owner, "uz").get(f"{PAY_API}/org/groups/{world.group.id}/pay-from-default").json()
    dump("pay_from_default", "ru", ru)
    dump("pay_from_default", "uz", uz)
    assert ru["text"] == f"Оплата с {date.fromisoformat(ru['default_pay_from']).strftime('%d.%m.%Y')} — {ru['day_reason']}"          # the sentence is the lead and the reason, the Russian words are as they were
    assert ru["day_reason"] and not CYR.search(uz["day_reason"]) and uz["day_reason"] != ru["day_reason"] and uz["default_pay_from"] == ru["default_pay_from"]
    assert not CYR.search(uz["text"]) and uz["text"].endswith(uz["day_reason"])
    # the answer of adding: the sentence of the day «Оплата считается с …» has the reason, in both languages
    for lang in ("ru", "uz"):
        s = fresh_student(world, f"Новенький-{lang}")
        done = add(world, s, client=person(world, world.admin, lang))
        dump("pay_from_add", lang, done["billing"])
        assert done["billing"]["day_reason"] and done["billing"]["text"].endswith(done["billing"]["day_reason"]) if lang == "ru" else done["billing"]["day_reason"] and not CYR.search(done["billing"]["text"])


# ----------------------------------------------------------------------------------------------------------------------------------------------- «Поступления» in Uzbek (the screen reads no word of it)
def test_the_income_answers_in_uzbek_are_complete_sentences_the_screen_has_nothing_to_fold(world, fixed_today):
    from tests.income2_helpers import income2_world
    from tests.test_pay2_api_pg import API as PAY_API

    income2_world(world)
    got = {}
    for lang in ("ru", "uz"):
        c = person(world, world.owner, lang)
        overview = c.get(f"{PAY_API}/org/payments/income", params={"from": "2026-10-01", "to": "2026-10-31"})
        journal = c.get(f"{PAY_API}/org/payments/journal", params={"from": "2026-10-01", "to": "2026-10-31"})
        assert overview.status_code == 200 and journal.status_code == 200
        dump("income_overview", lang, overview.json())
        dump("income_journal", lang, journal.json())
        got[lang] = (overview.json(), journal.json())
    (ru_o, ru_j), (uz_o, uz_j) = got["ru"], got["uz"]
    assert ru_o["delta_text"] and uz_o["delta_text"] and ru_o["delta_pct"] == uz_o["delta_pct"] and ru_o["delta_direction"] == uz_o["delta_direction"]
    assert ru_o["delta_text"].endswith(f" к {ru_o['previous_label']}") or ru_o["delta_text"].endswith(f" к {ru_o['previous_hint']}") or " к " in ru_o["delta_text"]
    lines = [i["allocation_text"] for i in uz_j["items"] if i.get("allocation_text")]
    assert lines and all(part.rstrip().endswith("soʻm") for line in lines for part in line.split(" · ")), lines[:3]      # every Uzbek line says its unit itself: nothing to complete
