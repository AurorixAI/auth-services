"""MONEY-ISSUED Д-4 (PostgreSQL, through the routes of the product, the expectation counted by hand BEFORE the call): the corrections after the full check of the money packs - one test (or more) per item of the spec.

Worlds are those of Д-2б (``test_money_issued_d2b_pg``): November 2026, 800 000 a month, Mon + Wed, one lesson = 89 000 (800 000 / 9 = 88 889), pause 12-20.11 -> the held period counts from 21.11."""
import pytest

from tests.pg_world import make_client, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import needs_pg  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_money_issued_d2b_pg import makeup_world, one_offs
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]


# ----------------------------------------------------------------------------------------------------------------- item 1: the probe of an extra lesson writes nothing
@pytest.mark.parametrize("extra", [{"purpose": "extra", "money": "none"}])
def test_item1_the_probe_of_an_extra_lesson_writes_nothing(world, fixed_today, extra):
    """An extra lesson (no money of the family moves): the probe (``dry_run``) is 200, ``issued`` is null and NO lesson is created; the ordinary creation without ``dry_run`` is 201 and creates ONE."""
    g, s, m = makeup_world(world, fixed_today)
    body = {"groupId": str(g.id), "lessonDate": "2026-11-24", "startTime": "15:00", "endTime": "16:00", **extra}
    c = owner(world)
    before = one_offs(world, g)
    probe = c.post(f"{API}/org/schedule/occurrences", params={"dry_run": "true"}, json=body)
    assert probe.status_code == 200 and probe.json()["issued"] is None, probe.text
    assert one_offs(world, g) == before, "the probe created a lesson"
    made = c.post(f"{API}/org/schedule/occurrences", json=body)
    assert made.status_code == 201, made.text
    assert one_offs(world, g) == before + 1


def test_item1_the_probe_of_a_lesson_without_purpose_is_the_refusal_of_the_write_and_writes_nothing(world, fixed_today):
    """No ``purpose``: 422 ``PURPOSE_REQUIRED`` at the probe as at the write, nothing created."""
    g, s, m = makeup_world(world, fixed_today)
    body = {"groupId": str(g.id), "lessonDate": "2026-11-24", "startTime": "15:00", "endTime": "16:00"}
    before = one_offs(world, g)
    for params in ({"dry_run": "true"}, None):
        r = owner(world).post(f"{API}/org/schedule/occurrences", params=params, json=body)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "PURPOSE_REQUIRED", r.text
    assert one_offs(world, g) == before
