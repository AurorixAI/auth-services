"""ALGO-80 step 4, C-A: the form field ``decisions`` of the preview and the write (spec 20.1).  Until the plan asks questions it is READ and CHECKED, never used:
the answer is the same with it and without it; a text that is not the contract is a 422 with words, not a silent default."""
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
def test_c1_decisions_are_accepted_and_change_nothing_yet(w, kind):
    data = book([], FILE)
    plain = post(w, kind, data)
    assert plain.status_code == 200 and plain.json()["counts"]["students_enrolled"] == 1
    if kind == "commit":      # the write is repeated: the student is already in; the preview of both runs says the same
        again = post_decisions(w, kind, data, json.dumps(DECISIONS))
        assert again.status_code == 200 and again.json()["counts"]["students_unchanged"] == 1 and again.json()["questions"] == []
    else:
        with_decisions = post_decisions(w, kind, data, json.dumps(DECISIONS))
        assert with_decisions.status_code == 200 and with_decisions.json() == plain.json()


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
    assert body["plan_token"] == "" and body["questions"] == [] and body["presumed"] == [] and body["presumed_texts"] is None
    assert body["counts"]["students_pending"] == 0
