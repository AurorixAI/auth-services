"""UZ-С3 А3 through the doors: a cancellation confirmed over the reason of a teacher, read back in the journal «Замены» by an Uzbek owner and by a Russian one."""
import json
import os
import re

import pytest

from tests.lesson_rules_helpers import PAST_MON, set_kind, teacher_cancels, world as rules_world
from tests.ops_helpers import client, clock  # noqa: F401  (fixture)
from tests.payf_helpers import API
from tests.pg_world import needs_pg, pg_session  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300), pytest.mark.skipif(os.environ.get("ALGO_UZ_TEXTS") != "1", reason="the processed modules exist only with ALGO_UZ_TEXTS=1")]
CYR = re.compile("[\u0400-\u04ff]")


def strings(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from strings(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from strings(v, f"{path}[{i}]")
    elif isinstance(node, str):
        yield path, node


def test_the_journal_of_the_lesson_in_uzbek_keeps_the_words_of_a_person_and_has_no_key(pg_session, clock):
    from src.core.uz.outgoing import UzOutgoing, load_fields
    from tests.uz_e2e import uz_client

    load_fields()
    w, group, *_ = rules_world(pg_session, clock)
    teacher_cancels(w, group, reason="Заболел преподаватель")
    c = client(w, "owner")
    c.app.add_middleware(UzOutgoing)
    r = c.put(f"{API}/org/groups/{group.id}/attendance/cancellation-kind", json={"lessonDate": PAST_MON, "lessonId": "lesson-mon", "cancellationKind": "centre", "expectedKind": "unconfirmed"})
    assert r.status_code == 200, r.text
    ru_list = client(w, "owner").get(f"{API}/org/substitutions", params={"status": "all", "days": 90})
    assert ru_list.status_code == 200, ru_list.text[:300]
    items = ru_list.json().get("items") or []
    assert items, ru_list.text[:400]
    ids = [i["id"] for i in items]
    ru = {i: client(w, "owner").get(f"{API}/org/substitutions/{i}").json() for i in ids}
    uz = {i: uz_client(client(w, "owner")).get(f"{API}/org/substitutions/{i}").json() for i in ids}
    ru_text, uz_text = json.dumps(ru, ensure_ascii=False), json.dumps(uz, ensure_ascii=False)
    assert "uz_pairs" not in ru_text + uz_text
    assert "Заболел преподаватель" in ru_text and "Заболел преподаватель" in uz_text                      # the words of the teacher stay his, in both languages
    left = [s for s in strings(uz) if CYR.search(s[1]) and "Заболел" not in s[1]]
    assert not [s for s in left if s[0].rsplit("/", 1)[-1] in ("comment", "reason", "cancellationReason", "closedReasonText")], left[:8]          # no phrase of ours is left in a field of the kinds text / pair
