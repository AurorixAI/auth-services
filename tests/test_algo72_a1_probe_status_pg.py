"""ALGO-72 А1 + В11: a PROBE (``?dry_run=true``) answers 200, the WRITE answers 201 - the six routes that are declared ``status_code=201``: the payment, its correction, its restoring, the forgiveness, the refund, the pause.
The body of a probe says ``dry_run: true`` (the screen compares no status; the people who read the contract and the logs see the truth).  Every probe writes nothing (the number of rows is the same after it).

World of ``test_algo72_b2_pause_first_day_refund_pg`` (the common month 800 000, Mon + Wed, the student of 12.11).
"""
from datetime import date

import pytest

from src.models.auth import MembershipPause, StudentPayment, StudentRefund, StudentWriteoff
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, no_exams  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = needs_pg
D = date


def count(w, model):
    w.db.expire_all()
    return w.db.query(model).filter_by(org_id=w.org.id).count()


def post(w, url, body, *, dry):
    return owner(w).post(f"{API}{url}", params={"dry_run": "true"} if dry else None, json=body)


def world_of(world, fixed_today, paid=None):
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    if paid:
        assert post(world, f"/org/memberships/{m.id}/payments", {"amount": paid, "paid_on": "2026-11-12", "method": "cash"}, dry=False).status_code == 201
    return m


def test_the_payment_probe_is_200_the_write_is_201(world, fixed_today):
    m = world_of(world, fixed_today)
    body = {"amount": 100_000, "paid_on": "2026-11-12", "method": "cash"}
    r = post(world, f"/org/memberships/{m.id}/payments", body, dry=True)
    assert r.status_code == 200 and r.json()["dry_run"] is True and count(world, StudentPayment) == 0
    assert post(world, f"/org/memberships/{m.id}/payments", body, dry=False).status_code == 201 and count(world, StudentPayment) == 1


def test_the_correction_and_the_restoring_of_a_payment_probe_200_write_201(world, fixed_today):
    m = world_of(world, fixed_today)
    for amount in (400_000, 44_000):
        assert post(world, f"/org/memberships/{m.id}/payments", {"amount": amount, "paid_on": "2026-11-12", "method": "cash"}, dry=False).status_code == 201
    world.db.expire_all()
    first, second = world.db.query(StudentPayment).filter_by(org_id=world.org.id).order_by(StudentPayment.amount.desc()).all()
    body = {"amount": 390_000, "paid_on": "2026-11-12", "method": "cash", "reason": "Опечатка в сумме"}
    r = post(world, f"/org/payments/{first.id}/replace", body, dry=True)
    assert r.status_code == 200 and r.json()["dry_run"] is True and count(world, StudentPayment) == 2
    assert post(world, f"/org/payments/{first.id}/replace", body, dry=False).status_code == 201
    assert post(world, f"/org/payments/{second.id}/void", {"reason": "Отменили по ошибке"}, dry=False).status_code == 200
    r = post(world, f"/org/payments/{second.id}/restore", {"reason": "Отменили по ошибке"}, dry=True)
    assert r.status_code == 200 and r.json()["dry_run"] is True
    assert post(world, f"/org/payments/{second.id}/restore", {"reason": "Отменили по ошибке"}, dry=False).status_code == 201


def test_the_forgiveness_probe_is_200_the_write_is_201(world, fixed_today):
    m = world_of(world, fixed_today)
    fixed_today(D(2026, 11, 13))
    body = {"amount": 100_000, "reason": "Договорённость с родителем"}
    r = post(world, f"/org/memberships/{m.id}/writeoffs", body, dry=True)
    assert r.status_code == 200 and r.json()["dry_run"] is True and count(world, StudentWriteoff) == 0
    assert post(world, f"/org/memberships/{m.id}/writeoffs", body, dry=False).status_code == 201 and count(world, StudentWriteoff) == 1


def test_the_refund_probe_is_200_the_write_is_201(world, fixed_today):
    m = world_of(world, fixed_today, paid=1_000_000)          # 444 000 charged from 12.11, advance 556 000
    body = {"amount": 100_000, "method": "cash", "reason": "Ученик не придёт"}
    r = post(world, f"/org/memberships/{m.id}/refunds", body, dry=True)
    assert r.status_code == 200 and r.json()["dry_run"] is True and count(world, StudentRefund) == 0
    assert post(world, f"/org/memberships/{m.id}/refunds", body, dry=False).status_code == 201 and count(world, StudentRefund) == 1


def test_the_pause_probe_is_200_the_write_is_201(world, fixed_today):
    m = world_of(world, fixed_today)
    body = {"first_day": "2026-11-16", "last_day": "2026-11-17", "reason": "Болезнь"}
    r = post(world, f"/org/memberships/{m.id}/pauses", body, dry=True)
    assert r.status_code == 200 and r.json()["dry_run"] is True and count(world, MembershipPause) == 0
    assert post(world, f"/org/memberships/{m.id}/pauses", body, dry=False).status_code == 201 and count(world, MembershipPause) == 1


def test_the_contract_declares_both_codes_of_the_six_routes():
    from fastapi import FastAPI

    from src.auth.payments_router import router

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    spec = app.openapi()["paths"]
    for path in ("/api/v1/auth/org/memberships/{membership_id}/payments", "/api/v1/auth/org/payments/{payment_id}/replace", "/api/v1/auth/org/payments/{payment_id}/restore",
                 "/api/v1/auth/org/memberships/{membership_id}/writeoffs", "/api/v1/auth/org/memberships/{membership_id}/refunds", "/api/v1/auth/org/memberships/{membership_id}/pauses"):
        codes = spec[path]["post"]["responses"]
        assert "200" in codes and "201" in codes, (path, sorted(codes))
