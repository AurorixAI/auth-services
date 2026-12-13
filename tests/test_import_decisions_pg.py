"""ALGO-80 step 4: the form field ``decisions`` of the preview and the write (spec 20.1): READ and CHECKED (a text that is not the contract is a 422 with words, not a silent default), and used by the plan
(the answers are in ``test_import_questions_pg.py``); an empty field is no decisions."""
import json

import pytest

from tests.ops_helpers import new_group, new_student  # noqa: F401
from tests.test_import_existing_group_pg import (  # noqa: F401  (fixtures and helpers of the matrix)
    IMP, MIME, active_memberships, book, build_d0, clock, client, needs_pg, pg_session, post, w,
)

pytestmark = needs_pg
FILE = [["Новиков", "Ильдар", 7, None, "7-Б"]]
DECISIONS = {"plan_token": "x" * 64, "answers": {"a" * 64: {"choice": "same", "second_step": "add"}, "b" * 64: {"choice": "by_one", "selected_rows": [4, 5]}, "c" * 64: {"partition": [[2, 5], [9]]}}, "overrides": {"12": "other"}}


def post_decisions(w, kind, data, raw):
    return client(w, "admin").post(f"{IMP}/{kind}", files={"file": ("import.xlsx", data, MIME)}, data={"decisions": raw})


@pytest.mark.parametrize("kind", ["preview", "commit"])
def test_c1_decisions_that_name_nothing_the_file_asks_are_a_changed_state(w, kind):
    """The file asks nothing; the decisions answer ids it does not have (the centre changed since the screen asked): the preview shows the questions as they are now and says so with a warning, the write
    stops with ``QUESTIONS_CHANGED`` and writes nothing (SPEC 20.4)."""
    data = book([], FILE)
    plain = post(w, "preview", data)
    assert plain.status_code == 200 and plain.json()["counts"]["students_enrolled"] == 1
    before = active_memberships(w)
    r = post_decisions(w, kind, data, json.dumps(DECISIONS))
    assert r.status_code == 200
    body = r.json()
    if kind == "preview":
        assert body["ok"] is True and body["counts"] == plain.json()["counts"]
        assert [i["code"] for i in body["issues"] if i["code"] == "QUESTIONS_CHANGED"] == ["QUESTIONS_CHANGED"]
    else:
        assert body["ok"] is False and [(i["code"], i["level"]) for i in body["issues"]] == [("QUESTIONS_CHANGED", "error")] and active_memberships(w) == before


@pytest.mark.parametrize("raw", ["", "   ", json.dumps({})])
def test_c2_an_empty_decisions_field_is_no_decisions(w, raw):
    r = post_decisions(w, "preview", book([], FILE), raw)
    assert r.status_code == 200 and r.json()["counts"]["students_enrolled"] == 1


@pytest.mark.parametrize("raw", ["not json", "[]", json.dumps({"answers": {"q": "same"}}), json.dumps({"overrides": {"3": "same"}}), json.dumps({"answers": {"q": {"partition": "2,3"}}})])
def test_c3_decisions_that_are_not_the_contract_are_refused_and_nothing_is_written(w, raw):
    before = active_memberships(w)
    for kind in ("preview", "commit"):
        r = post_decisions(w, kind, book([], FILE), raw)
        assert r.status_code == 422 and "Ответы на вопросы" in r.json()["detail"], r.text
    assert active_memberships(w) == before


def test_c4_the_answers_of_the_questions_have_the_counters_and_the_defaults_of_the_contract(w):
    body = post(w, "preview", book([], FILE)).json()
    assert len(body["plan_token"]) == 64 and body["questions"] == [] and body["presumed"] == [] and body["presumed_texts"] is None
    assert body["counts"]["students_pending"] == 0
