"""N13 P2: who may touch money, and that money never leaks into other payloads (PostgreSQL)."""
import json
from datetime import date, timedelta

import pytest

from src.auth.schemas import GroupResponse, StudentResponse, UserResponse
from src.models.auth import Organization, StudentGroup, StudentPayment

from tests.pg_world import (  # noqa: F401  (fixtures)
    business_today, give_group_price, make_client, make_member, make_user, needs_pg, pg_session, world,
)

pytestmark = needs_pg

API = "/api/v1/auth"
SECRET_AMOUNT = 7654321           # recognisable in any JSON
SECRET_FEE = 8765432


@pytest.fixture
def money(world):
    """A price of the group and a payment in the first group; ids for the parametrised URLs."""
    m = world.db.query(StudentGroup).filter_by(student_id=world.students[0].id, group_id=world.group.id).one()
    give_group_price(world.db, world.group, SECRET_FEE)
    r = make_client(world, user=world.owner).post(
        f"{API}/org/memberships/{m.id}/payments",
        json={"amount": SECRET_AMOUNT, "paid_on": business_today().isoformat(), "method": "cash"},
    )
    assert r.status_code == 201, r.text
    world.membership_id = str(m.id)
    world.payment_id = r.json()["payment"]["id"]
    return world


def allow_admin(w, flag=True):
    w.db.query(Organization).filter_by(id=w.org.id).update({"settings": {"payments": {"admin_can_manage": flag}}})
    w.db.commit()


# (method, path, body, success status, owner_only)
def endpoints(w):
    today = business_today().isoformat()
    m, p = w.membership_id, w.payment_id
    return [
        ("GET", f"{API}/org/settings/payments", None, 200, True),
        ("PUT", f"{API}/org/settings/payments", {"expiring_days": 4}, 200, True),
        ("GET", f"{API}/org/payments/summary", None, 200, False),
        ("GET", f"{API}/org/payments/status", None, 200, False),
        ("GET", f"{API}/org/students/{w.students[0].id}/memberships", None, 200, False),
        ("PUT", f"{API}/org/memberships/{m}/fee", {"monthly_fee": 1}, 410, False),     # retired by #105
        ("GET", f"{API}/org/groups/{w.group.id}/prices", None, 200, False),
        ("PUT", f"{API}/org/groups/{w.group.id}/price", {"amount": 600000, "confirm_unusual": True}, 200, False),      # rule V3 (a price in times is asked again); the aim of this test is the rights
        ("PUT", f"{API}/org/groups/{w.group.id}/price?dry_run=1", {"amount": 600000}, 200, False),
        ("GET", f"{API}/org/memberships/{m}/price-override", None, 200, False),
        ("PUT", f"{API}/org/memberships/{m}/price-override", {"amount": 1, "reason": "проверка прав", "confirm_unusual": True}, 200, False),      # rule V3, the aim of this test is the rights
        ("GET", f"{API}/org/memberships/{m}/payments", None, 200, False),
        ("POST", f"{API}/org/memberships/{m}/payments", {"amount": 5, "paid_on": today, "method": "cash"}, 201, False),
        ("POST", f"{API}/org/payments/{p}/replace", {"amount": 6, "paid_on": today, "reason": "проверка прав", "method": "cash"}, 201, False),
        ("POST", f"{API}/org/payments/{p}/void", {"reason": "проверка прав"}, 200, False),
    ]


IDS = ["settings-get", "settings-put", "summary", "status", "memberships", "fee", "group-prices", "group-price-put",
       "group-price-dry-run", "override-get", "override-put", "payments-list",
       "payment-create", "payment-replace", "payment-void"]


def call(client, method, path, body):
    return client.request(method, path, json=body) if body is not None else client.request(method, path)


@pytest.mark.parametrize("index", range(len(IDS)), ids=IDS)
class TestEveryMoneyEndpoint:
    def spec(self, money, index):
        return endpoints(money)[index]

    def test_teacher_is_always_403(self, money, index):
        method, path, body, _, _ = self.spec(money, index)
        allow_admin(money)  # even with the admin switch on
        assert call(make_client(money, user=money.teacher), method, path, body).status_code == 403

    def test_admin_is_403_while_the_switch_is_off(self, money, index):
        method, path, body, _, _ = self.spec(money, index)
        assert call(make_client(money, user=money.admin), method, path, body).status_code == 403
        allow_admin(money, False)
        assert call(make_client(money, user=money.admin), method, path, body).status_code == 403
        allow_admin(money, "true")     # only a real boolean true counts
        assert call(make_client(money, user=money.admin), method, path, body).status_code == 403

    def test_admin_with_the_switch_on(self, money, index):
        method, path, body, ok, owner_only = self.spec(money, index)
        allow_admin(money)
        r = call(make_client(money, user=money.admin), method, path, body)
        assert r.status_code == (403 if owner_only else ok), r.text   # settings stay owner-only

    def test_owner_is_always_allowed(self, money, index):
        method, path, body, ok, _ = self.spec(money, index)
        assert call(make_client(money, user=money.owner), method, path, body).status_code == ok
        allow_admin(money, False)       # and the switch does not matter to the owner
        assert call(make_client(money, user=money.owner), method, path, body).status_code in (ok, 409)

    def test_no_organisation_is_403(self, money, index):
        method, path, body, _, _ = self.spec(money, index)
        loner0 = make_user(money.db, "admin")
        money.db.commit()
        client = make_client(money, user=loner0, org=None, role="admin")
        r = call(client, method, path, body)
        assert r.status_code == 403
        # a member of nothing at all is refused as well
        loner = make_user(money.db, "admin")
        money.db.commit()
        assert call(make_client(money, user=loner, org=None), method, path, body).status_code == 403

    def test_admin_of_another_organisation_cannot_use_the_switch_of_this_one(self, money, index):
        method, path, body, _, _ = self.spec(money, index)
        allow_admin(money)
        foreign = make_client(money, user=money.foreign_admin, org="other")
        assert call(foreign, method, path, body).status_code in (403, 404)


def test_admin_with_the_switch_can_do_the_whole_flow_and_is_recorded(money):
    allow_admin(money)
    admin = make_client(money, user=money.admin)
    r = admin.post(f"{API}/org/memberships/{money.membership_id}/payments",
                   json={"amount": 100, "paid_on": business_today().isoformat(), "method": "cash", "valid_to": (business_today() + timedelta(days=365)).isoformat()})
    assert r.status_code == 201 and r.json()["payment"]["created_by"] == str(money.admin.id)


def test_an_individual_price_when_adding_a_student_needs_the_right(money):
    from tests.pg_world import make_group
    target = make_group(money.db, money.org, money.teacher2, "Вторая")
    money.db.commit()
    url = f"{API}/org/groups/{target.id}/students/{money.students[1].id}?mode=add"
    body = {"price_override": {"amount": 1000, "reason": "скидка"}}
    assert make_client(money, user=money.admin).post(url, json=body).status_code == 403
    assert make_client(money, user=money.teacher).post(url, json=body).status_code == 403
    allow_admin(money)
    assert make_client(money, user=money.admin).post(url, json=body).status_code == 200


# ---- money never leaks ---------------------------------------------------------------

MONEY_WORDS = ("fee", "amount", "payment", "paid", "price", "salary", "currency", "money", "balance", "debt")


@pytest.mark.parametrize("model", [StudentResponse, GroupResponse, UserResponse])
def test_response_schemas_have_no_money_fields(model):
    # ``payments_access`` (UserResponse) is a yes/no permission flag for the menu, not an amount: it carries no money
    leaked = [name for name in model.model_fields if any(word in name.lower() for word in MONEY_WORDS) and name != "payments_access"]
    assert leaked == []


def test_no_money_in_student_profile_group_roster_lists_or_me(money):
    second = money.students[1]
    urls = [
        f"{API}/org/students",
        f"{API}/org/students/{money.students[0].id}",
        f"{API}/org/students/{money.students[0].id}/profile",
        f"{API}/org/groups",
        f"{API}/org/groups/{money.group.id}",
        f"{API}/org/groups/{money.group.id}/stats",
        f"{API}/org/groups/{money.group.id}/attendance?date_from=2026-01-01&date_to=2026-01-31",
        f"{API}/me",
        f"{API}/org",
    ]
    for user in (money.owner, money.admin, money.teacher):
        client = make_client(money, user=user)
        for url in urls:
            r = client.get(url)
            if user is money.owner and "attendance" not in url:
                assert r.status_code == 200, (url, r.status_code, r.text[:200])   # the check below must really run
            if r.status_code != 200:
                assert r.status_code in (403, 404, 422), (url, r.status_code)
                continue
            body = r.json()
            if user is money.owner and url.rstrip("/").endswith(("/groups", str(money.group.id))):
                # #105: the group list and card carry ``price_current`` for the money roles - and only that
                rows = body if isinstance(body, list) else [body]
                assert all(set(row) & {"price_current"} for row in rows)
                for row in rows:
                    row.pop("price_current")
            else:
                assert "price_current" not in json.dumps(body), (user.role, url)
            text = json.dumps(body, ensure_ascii=False)
            assert str(SECRET_AMOUNT) not in text and str(SECRET_FEE) not in text, (user.role, url)
            assert "monthly_fee" not in text and '"amount"' not in text, (user.role, url)
    # enrolment answers (PAY-TAILS Б1.4 «Начисление с …» + LEDGER-FREEZE, LESSONS 151): the sum of the forecast of a charge that has not begun is money - only the role with the right to money gets it,
    # and only inside ``billing.upcoming``; an administrator without the right and a teacher get the date of the charge or nothing at all, never the number.
    from tests.pg_world import make_group
    target = make_group(money.db, money.org, money.teacher2, "Вторая")
    give_group_price(money.db, target, SECRET_FEE)
    third = make_group(money.db, money.org, money.teacher2, "Третья")
    give_group_price(money.db, third, SECRET_FEE)
    money.db.commit()
    r = make_client(money, user=money.owner).post(
        f"{API}/org/groups/{target.id}/students/{second.id}?mode=add",
        json={"price_override": {"amount": SECRET_FEE, "reason": "договорённость"}},
    )
    assert r.status_code == 200 and "monthly_fee" not in r.text
    owner_block = (r.json().get("billing") or {}).get("upcoming")
    assert owner_block is not None and owner_block["amount"] == SECRET_FEE and "8\u00a0765\u00a0432" in owner_block["text"]      # the owner sees the sum - in the block of the forecast and nowhere else
    assert str(SECRET_FEE) not in json.dumps({**r.json(), "billing": {**r.json()["billing"], "upcoming": None}})
    admin = make_client(money, user=money.admin)         # the switch «admin_can_manage» is off in this world: no right to money
    r = admin.post(f"{API}/org/groups/{third.id}/students/{second.id}?mode=add")
    assert r.status_code == 200, r.text
    assert str(SECRET_FEE) not in r.text and "8\u00a0765\u00a0432" not in r.text and "8765432" not in r.text and "monthly_fee" not in r.text and '"amount":' not in json.dumps(r.json()["billing"], ensure_ascii=False).replace('"amount": null', '')
    up = (r.json().get("billing") or {}).get("upcoming")
    assert up is None or (up["amount"] is None and up["text"] is None and up["sub"] is None and up["due_until"] is None)
    assert make_client(money, user=money.teacher).post(f"{API}/org/groups/{third.id}/students/{money.students[2].id}?mode=add").status_code == 403
