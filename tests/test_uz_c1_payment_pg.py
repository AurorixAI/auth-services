"""UZ-С1 test 3: a payment posted in Uzbek never depends on the Uzbek side.  Needs the processed modules, so it runs in the suite with ALGO_UZ_TEXTS=1."""
import json
import os
import re

import pytest

from tests.pg_world import needs_pg, world, pg_session  # noqa: F401  (fixtures)
from tests.test_payments_p22_pg import setup_mwf
from tests.test_payments_service_pg import API, mid, owner, pay

pytestmark = [needs_pg, pytest.mark.time_limit(240), pytest.mark.skipif(os.environ.get("ALGO_UZ_TEXTS") != "1", reason="the processed modules exist only with ALGO_UZ_TEXTS=1")]

TWIN = "payments_texts.allocation_label"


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


def test_3_a_payment_in_uzbek_gives_uzbek_in_the_answer_and_nothing_else_changes(world):
    setup_mwf(world)
    answer = pay(world, client=uz_client(world), amount=450000)
    first, second = labels(answer)
    assert re.fullmatch(r"Joriy davr uchun \(\d\d\.\d\d–\d\d\.\d\d\)", first) and re.fullmatch(r"\d\d\.\d\d–\d\d\.\d\d uchun oldindan toʻlov", second), labels(answer)
    assert re.fullmatch(r"\d\d\.\d\d gacha toʻlangan", answer["row"]["state_text"]), answer["row"]["state_text"]
    rows, text = stored(world)
    assert len(rows) == 1 and "Joriy" not in text and "oldindan" not in text             # the database keeps no Uzbek
    ru = owner(world).get(f"{API}/org/memberships/{mid(world)}/payments").json()
    assert all("Joriy" not in i["label"] for p in ru for i in (p.get("allocation") or {}).get("items", []))


@pytest.mark.parametrize("how", ["raises", "broken_template", "changes_the_numbers"])
def test_3_a_broken_uzbek_side_gives_a_good_payment_with_a_russian_answer(world, monkeypatch, how):
    """The dictionary of the twin is broken (``{nomi}`` where ``{0}`` stands), the twin falls over, or it changes a number: the payment is 201, one record, the answer is Russian."""
    from src.core.uz import runtime
    from src.core.uz.registry import TWINS

    def raises(**k):
        raise KeyError("nomi")

    broken = {"raises": raises, "broken_template": lambda **k: "{nomi} uchun".format(**{"0": 1}), "changes_the_numbers": lambda **k: "99.99 uchun toʻlov"}[how]
    for name in (TWIN, "payments_texts.cover_text", "payments_texts.paid_forward_text"):
        monkeypatch.setattr(TWINS[name], "fn", broken if name == TWIN else (lambda *a, **k: "{nomi}".format(x=1)))
    setup_mwf(world)
    monkeypatch.setitem(runtime.STATS, "on", True)
    runtime.COUNTS.clear()
    answer = pay(world, client=uz_client(world), amount=450000)         # 201, one payment
    assert all(label.startswith(("На текущий период", "Аванс на")) for label in labels(answer)), labels(answer)
    assert answer["row"]["state_text"].startswith("Оплачено до")
    rows, text = stored(world)
    assert len(rows) == 1 and "nomi" not in text and "uchun" not in text
    assert runtime.COUNTS["failure"] + runtime.COUNTS["numbers"] >= 1
