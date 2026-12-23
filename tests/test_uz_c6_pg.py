"""UZ-С6 on the real application: the windows of leaving and of archiving say every line under «Подробнее» in Uzbek, the button «Простить» of the archive of a group too, a receipt has its sum in Uzbek words.
The Russian answers are the same as before (the tests of these windows hold them); here the two languages stand side by side."""
import re

import pytest

from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.money1b_helpers import clock_at
from tests.test_ledger_freeze_wording_pg import preview_world
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_algo72_b6_issued_rule_pg import payment_id
from tests.test_pay2_api_pg import API, fixed_today, membership  # noqa: F401  (fixture)
from tests.uz_e2e import needs_uz, uz_client

pytestmark = [needs_pg, needs_uz, pytest.mark.time_limit(300)]
CYR = re.compile("[А-Яа-яЁё]")


def both(w, path):
    out = []
    for lang in ("ru", "uz"):
        c = make_client(w, user=w.owner)
        with clock_at("16:30"):
            r = (uz_client(c) if lang == "uz" else c).get(f"{API}{path}")
        assert r.status_code == 200, r.text
        out.append(r.json())
    return out


def flat(lines):
    return [x.replace("\u00a0", " ") for x in lines]


def test_the_lines_under_details_are_uzbek_in_the_window_of_leaving_and_of_the_archive(world, fixed_today):
    """Hand (``test_t3_1``): the price 600 000 since 01.11, 8 lessons = 75 000 a lesson, leaving on 12.11 after 4 lessons: 600 000 -> 300 000 stays unpaid; the pause 16-18.11."""
    g, s = preview_world(world, fixed_today, individual=600_000, pause=True)
    for path in (f"/org/groups/{g.id}/students/{s.id}/leave-preview", f"/org/students/{s.id}/archive-preview"):
        ru, uz = (x["memberships"][0] for x in both(world, path))
        assert flat(ru["details"])[1:] == ["Индивидуальная цена 600 000 сум", "Пауза 16.11–18.11"]
        assert flat(ru["details"])[0].endswith("→ 300 000 сум") and flat(uz["details"])[0].endswith("→ 300 000 soʻm")
        assert len(uz["details"]) == 3 and not [x for x in uz["details"] if CYR.search(x)], uz["details"]
        assert flat(uz["details"])[0] == flat([uz["recalc"]["lines"][0]["text"]])[0]          # the very text of the recalculation above it
        assert flat([uz["forgiveLabel"]]) == ["Kechirish: 300 000 soʻm"]


def test_the_archive_of_a_group_names_the_sum_to_forgive_in_uzbek(world, fixed_today):
    g, s = preview_world(world, fixed_today, individual=600_000)
    ru, uz = both(world, f"/org/groups/{g.id}/archive-impact")

    def labels(body):
        found = []

        def walk(x):
            if isinstance(x, dict):
                if x.get("code") in ("writeoff", "payment", "refund") and "label" in x:
                    found.append(x["label"])
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)

        walk(body)
        return flat(found)

    assert labels(ru)[0] == "Принять оплату" and labels(ru)[1].startswith("Простить ") and labels(ru)[1].endswith(" сум")
    assert labels(uz)[1] == labels(ru)[1].replace("Простить", "Kechirish:").replace("сум", "soʻm") and not [x for x in labels(uz) if CYR.search(x)]


def test_a_receipt_has_its_sum_in_uzbek_words(world, fixed_today):
    g, s = preview_world(world, fixed_today, paid_sum=800_000)
    pid = payment_id(world, membership(world, s, g), 800_000)
    ru, uz = both(world, f"/org/payments/{pid}/receipt")
    assert ru["amount_words"] == "Восемьсот тысяч сум" and uz["amount_words"] == "Sakkiz yuz ming soʻm"
