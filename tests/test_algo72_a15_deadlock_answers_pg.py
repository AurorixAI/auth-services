"""ALGO-72 А15: two entrances that had no answer for a deadlock of the database (PostgreSQL SQLSTATE 40P01) get the ready one: the change of the settings of the payments without the branch of the check of the money handed
out (``PaymentService.update_settings``) and the creation of a day off (``DaysOffService.create``).  The person sees 409 «Операция совпала с другой правкой. Повторите.» (never 500) and the transaction is rolled back; an
OperationalError that is NOT a deadlock goes on as before (nothing hides another failure).  The deadlock is put in by a replaced step of the road (the same way ``test_dayoff2a_pg`` does it): the real two-connection
deadlocks of the neighbouring roads are ``test_algo72_a16_*``."""
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from src.auth.days_off import DaysOffService
from src.auth.payments_service import CONCURRENT_EDIT_MESSAGE, PaymentService
from src.models.auth import OrgDayOff
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, owner  # noqa: F401  (fixtures)

pytestmark = needs_pg


def failure(code):
    return OperationalError("SELECT ... FOR UPDATE", {}, SimpleNamespace(pgcode=code))


@pytest.fixture
def rollbacks(monkeypatch):
    """The number of rollbacks of the session of the request."""
    seen = []
    real = Session.rollback

    def counted(self):
        seen.append(1)
        return real(self)

    monkeypatch.setattr(Session, "rollback", counted)
    return seen


def test_the_settings_of_the_payments_a_deadlock_is_409_and_rolled_back(world, fixed_today, monkeypatch, rollbacks):
    def boom(self, *a, **k):
        raise failure("40P01")

    monkeypatch.setattr(PaymentService, "_safe_pay_due_impact", boom)
    r = owner(world).put(f"{API}/org/settings/payments", json={"expiring_days": 5})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "CONCURRENT_EDIT" and r.json()["detail"]["message"] == CONCURRENT_EDIT_MESSAGE
    assert rollbacks, "the transaction was not rolled back"
    world.db.expire_all()
    assert (world.org.settings or {}).get("payments", {}).get("expiring_days") != 5          # nothing was written


def test_the_settings_of_the_payments_another_failure_goes_on_as_before(world, fixed_today, monkeypatch):
    def boom(self, *a, **k):
        raise failure("57014")          # query_canceled: not a deadlock

    monkeypatch.setattr(PaymentService, "_safe_pay_due_impact", boom)
    with pytest.raises(OperationalError):
        owner(world).put(f"{API}/org/settings/payments", json={"expiring_days": 5})


def test_the_creation_of_a_day_off_a_deadlock_is_409_and_rolled_back(world, fixed_today, monkeypatch, rollbacks):
    def boom(self, *a, **k):
        raise failure("40P01")

    monkeypatch.setattr(DaysOffService, "_live_row", boom)
    r = owner(world).post(f"{API}/org/days-off", json={"dateFrom": "2026-12-10", "dateTo": "2026-12-10", "reason": "Праздник"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "CONCURRENT_EDIT" and r.json()["detail"]["message"] == CONCURRENT_EDIT_MESSAGE
    assert rollbacks
    world.db.expire_all()
    assert world.db.query(OrgDayOff).filter_by(org_id=world.org.id).count() == 0


def test_the_creation_of_a_day_off_another_failure_goes_on_as_before(world, fixed_today, monkeypatch):
    def boom(self, *a, **k):
        raise failure("57014")

    monkeypatch.setattr(DaysOffService, "_live_row", boom)
    with pytest.raises(OperationalError):
        owner(world).post(f"{API}/org/days-off", json={"dateFrom": "2026-12-10", "dateTo": "2026-12-10", "reason": "Праздник"})
