"""UZ-С4 В1: the journal of the rules of the lessons («Правило: было → стало») has its Uzbek: ONE function with a twin writes the line, the arrow is no longer a joint the layer cannot read.

Through the routes of the product: the owner changes two rules (Russian request), both languages read the journal; in the Uzbek answer no Cyrillic is left except the names of people."""
import re

import pytest

from tests.ops_helpers import client, clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API
from tests.uz_e2e import needs_uz, uz_client

pytestmark = [needs_pg, needs_uz, pytest.mark.time_limit(300)]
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


def test_the_journal_of_the_rules_of_the_lessons_has_no_cyrillic_in_uzbek_but_the_names(pg_session, clock):
    from tests.lesson_rules_helpers import world as rules_world

    w, *_ = rules_world(pg_session, clock, recalc=False)
    from src.core.uz.outgoing import UzOutgoing, load_fields

    load_fields()
    owner = client(w, "owner")
    owner.app.add_middleware(UzOutgoing)                                                 # the layer of the real application: a write of a Russian request keeps the pairs of its lines
    assert owner.put(f"{API}/org/settings/lessons", json={"past_cancel_needs_confirmation": False}).status_code == 200
    assert owner.put(f"{API}/org/settings/lessons", json={"past_cancel_needs_confirmation": True}).status_code == 200
    ru = client(w, "owner").get(f"{API}/org/settings/lessons/history")
    uz = uz_client(client(w, "owner")).get(f"{API}/org/settings/lessons/history")
    assert ru.status_code == uz.status_code == 200
    ru_items, uz_items = ru.json()["items"], uz.json()["items"]
    assert len(ru_items) == len(uz_items) >= 2
    arrows = [i["text"] for i in ru_items if " → " in i["text"]]
    assert arrows and all(re.fullmatch(r".+: (да|нет) → (да|нет)", line) for line in arrows), arrows            # the Russian line is as it was: «Правило: да → нет»
    left = [(p, s) for p, s in strings(uz_items) if CYR.search(s) and not p.endswith("/actor_name") and not p.endswith("/by")]
    assert not left, left[:6]
    assert [i["text"] for i in uz_items if " → " in i["text"]] == [i["text"] for i in uz_items if i["key"] == "past_cancel_needs_confirmation"] and all(i["text"] != r["text"] for i, r in zip(uz_items, ru_items))
