"""UZ-С1 test 3: a payment posted in Uzbek never depends on the Uzbek side.  Needs the processed modules, so it runs in the suite with ALGO_UZ_TEXTS=1."""
import json
import os
import re

import pytest

from tests.pg_world import needs_pg, world, pg_session  # noqa: F401  (fixtures)
from tests.test_payments_p22_pg import setup_mwf
from tests.test_payments_service_pg import API, mid, owner, pay

pytestmark = [needs_pg, pytest.mark.time_limit(240), pytest.mark.skipif(os.environ.get("ALGO_UZ_TEXTS") != "1", reason="the processed modules exist only with ALGO_UZ_TEXTS=1")]

PLACE = "auth/payments_texts.py:allocation_label"
GOOD = [{"ru": "На текущий период {0}", "uz": "Joriy davr {0}", "places": [PLACE], "same": True}, {"ru": "Аванс на {0}", "uz": "{0} uchun oldindan toʻlov", "places": [PLACE], "same": True}]
BROKEN = [dict(e, uz=e["uz"].replace("{0}", "{nomi}")) for e in GOOD]


@pytest.fixture
def dictionary():
    from src.core.uz import catalog, registry

    saved = list(catalog.ENTRIES)

    def use(entries):
        catalog.set_entries(entries)
        registry.rebind_all()

    yield use
    catalog.set_entries(saved)
    registry.rebind_all()


def uz_client(w):
    from src.core.uz.outgoing import UzOutgoing, load_fields

    load_fields()
    c = owner(w)
    c.app.add_middleware(UzOutgoing)
    c.headers["X-Lang"] = "uz"
    return c


def stored(w):
    from src.models.auth import StudentPayment

    w.db.expire_all()
    rows = w.db.query(StudentPayment).filter_by(org_id=w.org.id).all()
    return rows, " ".join(json.dumps({c.name: str(getattr(r, c.name)) for c in r.__table__.columns}, ensure_ascii=False) for r in rows)


def labels(answer):
    return [i["label"] for i in answer["allocation"]["items"]]


def test_3_a_good_entry_gives_uzbek_in_the_answer_and_nothing_else_changes(world, dictionary):
    setup_mwf(world)
    dictionary(GOOD)
    answer = pay(world, client=uz_client(world), amount=450000)
    first, second = labels(answer)
    assert re.fullmatch(r"Joriy davr \d\d\.\d\d–\d\d\.\d\d", first) and re.fullmatch(r"\d\d\.\d\d–\d\d\.\d\d uchun oldindan toʻlov", second), labels(answer)
    rows, text = stored(world)
    assert len(rows) == 1 and "Joriy" not in text and "oldindan" not in text             # the database keeps no Uzbek
    ru = owner(world).get(f"{API}/org/memberships/{mid(world)}/payments").json()
    assert all("Joriy" not in i["label"] for p in ru for i in (p.get("allocation") or {}).get("items", []))


def test_3_a_broken_dictionary_gives_a_good_payment_with_a_russian_answer(world, dictionary):
    setup_mwf(world)
    dictionary(BROKEN)
    answer = pay(world, client=uz_client(world), amount=450000)         # 201, one payment
    assert all(label.startswith(("На текущий период", "Аванс на")) for label in labels(answer)), labels(answer)
    rows, text = stored(world)
    assert len(rows) == 1 and "nomi" not in text and "На текущий период" in json.dumps(answer, ensure_ascii=False)
    from src.core.uz import runtime

    assert runtime.COUNTS["failure"] >= 1
