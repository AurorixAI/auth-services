"""UZ-С2 part A, test 3 of the spec: a request of the money areas with ``X-Lang: uz`` answers with no Cyrillic text in the fields of the kind ``text`` (data is data: names stay as they are).
Needs the processed modules, so it runs in the suite with ALGO_UZ_TEXTS=1.  The dictionary is the file of the tree plus ``tests/data/uz_c2_money_new.json`` (the entries of the places that moved with the functions taken out;
the lead merges them into ``uz.json`` and the file here may go)."""
import json
import os
import pathlib
import re

import pytest

from tests.income2_helpers import income2_world
from tests.pg_world import needs_pg, world, pg_session  # noqa: F401  (fixtures)
from tests.test_income2_pg import income
from tests.test_pay2_api_pg import API, fixed_today, owner  # noqa: F401
from tests.test_payments_service_pg import mid, pay
from tests.test_payments_p22_pg import setup_mwf

pytestmark = [needs_pg, pytest.mark.time_limit(240), pytest.mark.skipif(os.environ.get("ALGO_UZ_TEXTS") != "1", reason="the processed modules exist only with ALGO_UZ_TEXTS=1")]
CYR = re.compile("[\u0400-\u04ff]")


@pytest.fixture(autouse=True)
def dictionary():
    from src.core.uz import catalog, registry

    saved = list(catalog.ENTRIES)
    new = json.loads((pathlib.Path(__file__).parent / "data" / "uz_c2_money_new.json").read_text(encoding="utf-8"))
    gone = {(e["ru"], p) for e in new for p in e["places"]}
    kept = [{**e, "places": [p for p in e["places"] if (e["ru"], p) not in gone]} for e in saved]
    catalog.set_entries([e for e in kept if e["places"]] + new)
    registry.rebind_all()
    yield
    catalog.set_entries(saved)
    registry.rebind_all()


def uz_client(w):
    from src.core.uz.outgoing import UzOutgoing, load_fields

    load_fields()
    c = owner(w)
    c.app.add_middleware(UzOutgoing)
    c.headers["X-Lang"] = "uz"
    return c


def russian_texts(node, path="", route="", parent=""):
    """The strings with Cyrillic in the fields of the kind ``text`` (and the fields without a kind: they are an error of the guard, not of this test)."""
    from src.core.uz.outgoing import kind_of

    found = []
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, str) and CYR.search(value) and kind_of(key, route, parent) == "text":
                found.append(f"{path}/{key}: {value[:90]}")
            else:
                found += russian_texts(value, f"{path}/{key}", route, key)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            found += russian_texts(value, f"{path}[{i}]", route, parent)
    return found


def test_the_income_page_in_uzbek_has_no_russian_text_and_the_Russian_page_is_not_changed(world, fixed_today):
    income2_world(world)
    ru = income(world, "2026-10-01", "2026-10-31")
    c = uz_client(world)
    for first, last in (("2026-10-01", "2026-10-31"), ("2026-09-01", "2026-09-30"), ("2026-10-21", "2026-10-21"), ("2026-10-20", "2026-10-20"), ("2026-10-12", "2026-10-18"), ("2026-10-15", "2026-10-21")):
        r = c.get(f"{API}/org/payments/income", params={"from": first, "to": last})
        assert r.status_code == 200, r.text
        left = russian_texts(r.json(), route="GET /org/payments/income")
        assert not left, left
    again = income(world, "2026-10-01", "2026-10-31")
    assert again == ru                                              # the Russian answer is what it was, the Uzbek request changed nothing in the data
    uzb = c.get(f"{API}/org/payments/income", params={"from": "2026-10-01", "to": "2026-10-31"}).json()
    assert uzb["summary_text"].startswith("Oktabrda (21-sanagacha)") and "soʻm tushdi" in uzb["summary_text"], uzb["summary_text"]
    assert uzb["cash"] is None or uzb["cash"]["label"].startswith("Kassadagi")


def test_a_payment_in_uzbek_has_no_russian_text_in_the_answer_the_window_and_the_statement(world):
    setup_mwf(world)
    c = uz_client(world)
    answer = pay(world, client=c, amount=450000)
    assert not russian_texts(answer, route="POST /org/memberships/{membership_id}/payments"), russian_texts(answer)
    statement = c.get(f"{API}/org/memberships/{mid(world)}/statement")
    assert statement.status_code == 200
    assert not russian_texts(statement.json(), route="GET /org/memberships/{membership_id}/statement"), russian_texts(statement.json())
    listing = c.get(f"{API}/org/memberships/{mid(world)}/payments")
    assert listing.status_code == 200 and not russian_texts(listing.json(), route="GET /org/memberships/{membership_id}/payments"), russian_texts(listing.json())
