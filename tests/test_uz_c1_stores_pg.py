"""UZ-С1 tests 8 and 9: the shared calculations (the index of «Оплаты», the cached summaries) keep the Uzbek pairs with the result, whatever language counted.

Needs the processed modules: runs in the suite with ALGO_UZ_TEXTS=1.  The money word of the code is replaced by a plain one for the test (the twin of the sum
is a later step), so that the phrase «вперёд оплачено …» has a pair of its own: ``вперёд оплачено {0}`` is in the dictionary here.
"""
import os
import threading
import uuid

import pytest
from sqlalchemy.orm import Session

from src.auth import payments_index as pi
from src.auth import payments_service as svc
from src.auth import payments_texts
from src.auth.payments_service import PaymentService
from src.core import redis_client
from tests.ledger_redis_helpers import shared_redis  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, world, pg_session  # noqa: F401  (fixtures)
from tests.test_payments_p22_pg import setup_mwf
from tests.test_payments_service_pg import API, mid, owner, pay
from tests.test_payments_store_pg import STATUS, calls, co, shared_on  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300), pytest.mark.skipif(os.environ.get("ALGO_UZ_TEXTS") != "1", reason="the processed modules exist only with ALGO_UZ_TEXTS=1")]

AHEAD = {"ru": "вперёд оплачено {0}", "uz": "{0} oldindan toʻlangan", "places": ["auth/payments_texts.py:paid_forward_text"]}
PHRASE = "вперёд оплачено "


@pytest.fixture
def uzworld(world, monkeypatch):
    from src.core.uz import catalog, registry

    saved = list(catalog.ENTRIES)
    catalog.set_entries([AHEAD])
    registry.rebind_all()
    monkeypatch.setattr(payments_texts, "money", lambda amount: f"{amount}UZS")          # a sum without the words of the code: this test is about the stores
    setup_mwf(world)
    pay(world, amount=450000)
    yield world
    catalog.set_entries(saved)
    registry.rebind_all()


def client(w, lang):
    from src.core.uz.outgoing import UzOutgoing, load_fields

    load_fields()
    c = owner(w)
    if lang:
        c.app.add_middleware(UzOutgoing)
        c.headers["X-Lang"] = lang
    return c


def ahead(answer):
    return [r["state_sub"] for r in answer["items"] if (r.get("state_sub") or "").startswith(PHRASE) or (r.get("state_sub") or "").endswith(" oldindan toʻlangan")]


def status(c):
    r = c.get(f"{STATUS}?bucket=all&limit=50")
    assert r.status_code == 200, r.text
    return r.json()


def test_8_russian_counts_then_uzbek_reads_and_back_with_one_calculation(uzworld, co, calls):
    ru, uz = client(uzworld, None), client(uzworld, "uz")
    first = ahead(status(ru))
    assert first and all(t.startswith(PHRASE) for t in first)
    second = ahead(status(uz))
    assert len(calls) == 1 and co.served_from_store >= 1                                # one calculation, the kept one served
    assert second and all(t.endswith(" oldindan toʻlangan") for t in second), second
    assert ahead(status(ru)) == first and ahead(status(uz)) == second and len(calls) == 1


def test_8_uzbek_counts_then_russian_reads_and_the_Russian_answer_is_untouched(uzworld, co, calls):
    ru, uz = client(uzworld, None), client(uzworld, "uz")
    uzb = ahead(status(uz))
    rus = ahead(status(ru))
    assert uzb and all("oldindan" in t for t in uzb) and rus and all(t.startswith(PHRASE) for t in rus) and len(calls) == 1


def test_8_a_reader_of_another_language_who_joined_the_calculation_gets_its_pairs(uzworld, monkeypatch):
    from src.core.uz import runtime

    fresh = pi.CentreCoalescer(token_reader=lambda org: None)                           # no token: nothing is kept, the joining alone is under test
    monkeypatch.setattr(pi, "COALESCER", fresh)
    gate, joined, out = threading.Event(), threading.Event(), {}
    reached = threading.Event()

    def hold():
        reached.set()
        assert gate.wait(30)

    fresh.points["before_token"], fresh.points["joined"] = hold, joined.set

    def reader(key, lang):
        def run():
            reg = {} if lang else None
            token = runtime.REG.set(reg)
            try:
                with Session(bind=uzworld.db.get_bind(), autoflush=False) as s:
                    page = PaymentService(s).status_page(str(uzworld.org.id), bucket="all", age=None, use_index=True, limit=50)
                out[key] = (reg, page)
            except BaseException as exc:                                                # noqa: BLE001
                out[key] = ("error", exc)
            finally:
                runtime.REG.reset(token)

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    first = reader("ru", None)                                                          # a Russian reader leads the calculation
    assert reached.wait(30)
    second = reader("uz", "uz")                                                         # an Uzbek one joins it
    assert joined.wait(30)
    gate.set()
    for t in (first, second):
        t.join(60)
        assert not t.is_alive()
    reg, page = out["uz"]
    assert reg != "error", page
    assert fresh.calculations == 1
    words = [r.state_sub for r in page.items if (r.state_sub or "").startswith(PHRASE)]
    assert words and all(reg.get(w) and reg[w].endswith(" oldindan toʻlangan") for w in words)
    assert out["ru"][0] is None


@pytest.mark.parametrize("how", ["ttl_zero", "no_redis", "too_big"])
def test_8_the_pairs_are_there_when_nothing_is_kept(uzworld, co, calls, monkeypatch, how):
    if how == "ttl_zero":
        monkeypatch.setattr(pi, "STORE_TTL_SECONDS", 0)
    elif how == "no_redis":
        from tests.ledger_redis_helpers import BrokenRedis

        monkeypatch.setattr(redis_client, "get_redis", lambda: BrokenRedis())
    else:
        monkeypatch.setattr(pi, "STORE_MAX_BYTES", 10)
    ru, uz = client(uzworld, None), client(uzworld, "uz")
    status(ru)
    words = ahead(status(uz))
    assert len(calls) == 2 and co.kept_orgs == [] and words and all(w.endswith(" oldindan toʻlangan") for w in words)      # nothing kept: the second reader counted for himself


def test_8_the_pairs_are_part_of_the_size_of_a_result(uzworld):
    import dataclasses

    result = PaymentService(uzworld.db)._indexed(str(uzworld.org.id), fresh=True)
    assert result.pairs and any(PHRASE in ru for ru in result.pairs)
    assert result.size - dataclasses.replace(result, pairs=None).size >= sum(2 * len(k) for k in result.pairs)


def test_8_the_cached_summaries_keep_the_pairs_beside_the_answer(uzworld, shared_redis, monkeypatch):
    from src.auth import openings_service as osvc
    from src.core.uz import runtime

    monkeypatch.setenv("PAYMENTS_INDEX", "0")
    monkeypatch.setattr(svc, "SUMMARY_TTL_SECONDS", 15.0)
    monkeypatch.setattr(svc, "OPENINGS_SUMMARY_TTL_SECONDS", 15.0)
    svc._SUMMARY_CACHE.clear()
    svc._OPENINGS_SUMMARY_CACHE.clear()
    real = PaymentService._summary_of

    def writing(self, *a, **k):                                                          # a phrase of the calculation with a pair of its own
        runtime.put(runtime.REG.get(), "Сводка посчитана", "Hisobot tayyor")
        return real(self, *a, **k)

    monkeypatch.setattr(PaymentService, "_summary_of", writing)
    org = str(uzworld.org.id)
    PaymentService(uzworld.db).summary(org, use_cache=True)                              # a RUSSIAN reader counts (no list of his own)
    assert svc._SUMMARY_CACHE[org][3]["Сводка посчитана"] == "Hisobot tayyor"
    reg, token = {}, None
    token = runtime.REG.set(reg)
    try:
        PaymentService(uzworld.db).summary(org, use_cache=True)                          # an Uzbek reader is served from the cache and takes the pairs
    finally:
        runtime.REG.reset(token)
    assert reg["Сводка посчитана"] == "Hisobot tayyor"
    osvc.OpeningsService(uzworld.db).summary(org, use_cache=True)
    assert isinstance(svc._OPENINGS_SUMMARY_CACHE[org][3], dict)


def test_9_a_double_click_of_a_payment_in_uzbek_is_one_record(uzworld):
    from src.models.auth import StudentPayment

    c = client(uzworld, "uz")
    key = str(uuid.uuid4())
    body = {"amount": 100000, "paid_on": "2026-12-05", "method": "cash"}
    membership = mid(uzworld)
    before = uzworld.db.query(StudentPayment).filter_by(org_id=uzworld.org.id).count()
    one = c.post(f"{API}/org/memberships/{membership}/payments", json=body, headers={"Idempotency-Key": key})
    two = c.post(f"{API}/org/memberships/{membership}/payments", json=body, headers={"Idempotency-Key": key})
    uzworld.db.expire_all()
    assert one.status_code == 201 and two.status_code == 409 and two.json()["detail"]["code"] == "DUPLICATE_PAYMENT"
    assert uzworld.db.query(StudentPayment).filter_by(org_id=uzworld.org.id).count() == before + 1
