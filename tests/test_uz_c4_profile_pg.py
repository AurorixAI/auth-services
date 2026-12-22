"""UZ-С4: «Моя зарплата» — the line under the numbers of a month that is not saved is a field of its own (``summary_line``); the screen no longer cuts «Предварительно:» off the text.

The same month, the same route, in both languages: the flag ``preliminary`` and the line say the same thing; in Russian the line is the text without its lead, as the screen made it."""
import json
import os

import pytest

from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, client
from tests.payroll_profile_world import build_world
from tests.uz_e2e import needs_uz, uz_client

pytestmark = [needs_pg, needs_uz, pytest.mark.time_limit(600)]
PROFILE = f"{API}/org/me/payroll/profile"


def dump(name, lang, body):
    folder = os.environ.get("C4_DUMP")
    if folder:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, f"{name}.{lang}.json"), "w", encoding="utf-8") as f:
            json.dump(body, f, ensure_ascii=False, indent=1)


def test_the_line_under_the_numbers_is_a_field_the_text_with_its_lead_stays_as_it_was(pg_session, clock):
    w = build_world(pg_session, clock, "held")
    got = {}
    for lang in ("ru", "uz"):
        c = client(w, "A")
        c = uz_client(c) if lang == "uz" else c
        r = c.get(PROFILE, params={"month": "2026-11"})
        assert r.status_code == 200, r.text
        got[lang] = r.json()
        dump("profile_going", lang, r.json())
    ru, uz = got["ru"], got["uz"]
    assert ru["state"] == uz["state"] == "going" and ru["preliminary"] is True and uz["preliminary"] is True
    assert ru["text"] == "Предварительно: сумма может измениться до сохранения зарплаты"      # the Russian text is as it was
    assert ru["summary_line"] == "Сумма может измениться до сохранения зарплаты" and ru["text"].endswith(ru["summary_line"][1:])
    assert uz["summary_line"] and uz["summary_line"] != ru["summary_line"] and not any("\u0400" <= ch <= "\u04ff" for ch in uz["summary_line"])
    assert uz["summary_line"] not in uz["text"] or uz["text"] != uz["summary_line"]
    # a month that is not saved and has no lead: the line is the text itself (a finished month)
    clock.set("2026-12-02 12:00")
    r = client(w, "A").get(PROFILE, params={"month": "2026-11"})
    assert r.status_code == 200 and r.json()["state"] == "ended_unsaved" and r.json()["summary_line"] == r.json()["text"] == "Зарплата за месяц ещё не сохранена"
