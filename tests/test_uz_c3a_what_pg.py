"""UZ-С3 А, test 2 of the spec: the lines «Долг после …» of the journal of money are written by RUSSIAN requests of the product (the scenarios of ``test_ledger_freeze_b_pg`` run as they are, every application carries the layer
of the exit); in the line the Uzbek of ``what`` and of ``text`` is whole: no Cyrillic but the reason and the names; the sums and the Russian text are the ones the scenario expects."""
import os
import re

import pytest

from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import fixed_today  # noqa: F401  (fixture)
from tests import test_ledger_freeze_b_pg as lf

pytestmark = [needs_pg, pytest.mark.time_limit(300), pytest.mark.skipif(os.environ.get("ALGO_UZ_TEXTS") != "1", reason="the processed modules exist only with ALGO_UZ_TEXTS=1")]
CYR = re.compile("[\u0400-\u04ff]+")
SCENARIOS = ["test_b1_a_pause_taken_off_over_a_refund_asks_the_debt_to_be_confirmed", "test_b3_a_price_corrected_backwards_over_a_refund_asks_the_debt_to_be_confirmed",
             "test_b1_a_mark_that_leaves_a_debt_over_a_refund_is_written_as_a_fact_with_a_line_for_the_roles_that_may_correct_it", "test_b5_a_correction_taken_back_writes_the_opposite_line_and_the_same_debt_again_keeps_the_day_of_its_first_line"]


@pytest.fixture
def layered(monkeypatch):
    """Every application the clients of the tests make carries the exit layer, as the real one does when the texts are on."""
    from fastapi import FastAPI

    from src.core.uz.outgoing import UzOutgoing, load_fields

    load_fields()
    original = FastAPI.__init__

    def init(self, *a, **k):
        original(self, *a, **k)
        self.add_middleware(UzOutgoing)

    monkeypatch.setattr(FastAPI, "__init__", init)


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_the_lines_written_by_a_russian_request_hold_a_whole_uzbek_pair(world, fixed_today, layered, scenario):
    from src.models.auth import OrgMoneyAudit

    getattr(lf, scenario)(world, fixed_today, *(["owner"] if "mark_that_leaves" in scenario else []))
    world.db.expire_all()
    rows = [r.details for r in world.db.query(OrgMoneyAudit).filter_by(org_id=world.org.id).all() if (r.details or {}).get("what")]
    assert rows, "the scenario wrote no line with ``what``"
    for d in rows:
        pairs = d.get("uz_pairs") or {}
        assert CYR.search(d["what"]) and CYR.search(d["text"]), d                          # the Russian text is as it was
        for key in ("what", "text"):
            uz = pairs.get(d[key])
            assert uz, (key, d[key], sorted(pairs))
            names = set(re.findall(r"«([^»]+)»", d[key])) | {w for n in re.findall(r"[А-ЯЁ][а-яё]+(?: [А-ЯЁ]\.)?", d[key]) for w in n.split()}
            assert not [w for w in CYR.findall(uz) if w not in names], (d[key], uz)         # no Russian word but a name
        assert re.findall(r"\d+", d["text"].replace("\u00a0", "")) == re.findall(r"\d+", pairs[d["text"]].replace("\u00a0", ""))          # the sums and the dates are the same


def test_the_page_of_the_decisions_shows_a_russian_line_of_the_journal_in_uzbek(world, fixed_today, layered):
    """Opus С3 №5: the pair was frozen and «Решения» never read it: «пауза 12.11–19.11 снята» stood among the Uzbek labels.  Written by a RUSSIAN request, read by an Uzbek one; the sums are the same."""
    lf.test_b1_a_pause_taken_off_over_a_refund_asks_the_debt_to_be_confirmed(world, fixed_today)
    params = {"from": "2026-12-01", "to": "2026-12-31"}
    ask = lambda headers: lf.owner(world).get(f"{lf.API}/org/payments/decisions", params=params, headers=headers).json()["rows"]      # noqa: E731
    russian, uzbek = ask({}), ask({"X-Lang": "uz"})
    assert russian and len(russian) == len(uzbek)
    words = 0
    for ru, uz in zip(russian, uzbek):
        assert (ru["id"], ru.get("amount"), ru.get("debt_before"), ru.get("debt_after")) == (uz["id"], uz.get("amount"), uz.get("debt_before"), uz.get("debt_after"))
        for key in ("line", "text", "kind_label"):
            if ru.get(key):
                words += 1
                assert CYR.search(ru[key]) and not CYR.search(re.sub(r"«[^»]+»", "", uz[key])), (key, ru[key], uz[key])
    assert words >= 2
