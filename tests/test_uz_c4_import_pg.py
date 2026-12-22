"""UZ-С4 Б1 (server half): the line «У группы нет цены» of the import report has the group and its tail as FIELDS of the issue, the same in Russian and in Uzbek, so the screen folds many of them
into «У N групп нет цены — …» by the code and the fields and never cuts the name out of the sentence.  The sample of the screens' tests is the real answer of the route."""
import json
import os

import pytest

from tests.import_q_helpers import IMP, MIME
from tests.ops_helpers import client, new_group
from tests.test_import_existing_group_pg import book, clock, needs_pg, pg_session, students_of, w  # noqa: F401  (fixtures and helpers of the matrix)
from tests.uz_e2e import needs_uz, uz_client

pytestmark = [needs_pg, needs_uz, pytest.mark.time_limit(300)]


def test_a_group_without_a_price_names_itself_and_its_tail_in_a_field_in_both_languages(w):
    new_group(w.db, w.org, w.ids, "np2", "6-Г", w.A, [], class_level=7)                 # a second group of the centre with no price (the world has «7-Б» only)
    data = book([], students_of(2, "Нов", "7-Б") + students_of(2, "Ков", "6-Г"))
    got = {}
    for lang in ("ru", "uz"):
        c = client(w, "admin")
        c = uz_client(c) if lang == "uz" else c
        r = c.post(f"{IMP}/preview", files={"file": ("import.xlsx", data, MIME)})
        assert r.status_code == 200, r.text[:300]
        got[lang] = [i for i in r.json()["issues"] if i["code"] == "GROUP_NO_PRICE"]
        folder = os.environ.get("C4_DUMP")
        if folder:
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, f"import_no_price.{lang}.json"), "w", encoding="utf-8") as f:
                json.dump(r.json(), f, ensure_ascii=False, indent=1)
    ru, uz = got["ru"], got["uz"]
    assert sorted(i["group"] for i in ru) == sorted(i["group"] for i in uz) == ["6-Г", "7-Б"]                 # the names of the groups are data: the same in both
    assert all(i["row"] == 0 and i["tail_text"] == "оплата не считается, пока цена не задана" for i in ru)
    assert ru[0]["message"] == f"{ru[0]['group']}: у группы нет цены — {ru[0]['tail_text']}"                  # the Russian sentence is exactly as it was
    assert all(i["tail_text"] and not any("\u0400" <= ch <= "\u04ff" for ch in i["tail_text"]) for i in uz) and uz[0]["tail_text"] != ru[0]["tail_text"]
    assert all(i["message"].startswith(i["group"] + ": ") and i["message"].endswith(i["tail_text"]) for i in uz)
