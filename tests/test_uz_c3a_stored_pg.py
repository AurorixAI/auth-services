"""UZ-С3 part A (A1, A2) through the doors of the product: a phrase stored by a RUSSIAN request is read by an Uzbek one in Uzbek, in a Russian one byte for byte as before, with the same numbers;
the key ``uz_pairs`` never goes out of a journal; without ``ALGO_UZ_TEXTS`` nothing is read, written or counted more.  The test writes nothing into the database (the clients are the product's own)."""
import json
import os
import re

import pytest

from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import count_queries, needs_pg, world, pg_session  # noqa: F401  (fixtures)
from tests.test_payments_p22_pg import setup_mwf
from tests.test_payments_service_pg import API, day, mid, owner, pay
from tests.test_pay2_api_pg import fixed_today  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
ON = os.environ.get("ALGO_UZ_TEXTS") == "1"
CYR = re.compile("[\u0400-\u04ff]")
needs_uz = pytest.mark.skipif(not ON, reason="the processed modules exist only with ALGO_UZ_TEXTS=1")


def russian(c):
    """The layer of the application in front of a Russian client (the real application has it whenever the variable is set)."""
    if ON:
        from src.core.uz.outgoing import UzOutgoing, load_fields

        load_fields()
        c.app.add_middleware(UzOutgoing)
    return c


def uzbek(c):
    from tests.uz_e2e import uz_client

    return uz_client(c)


def leaves(node, path=""):
    """Every leaf of a JSON with its path."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from leaves(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from leaves(v, f"{path}[{i}]")
    else:
        yield path, node


def numbers_only(node):
    return {p: v for p, v in leaves(node) if not isinstance(v, str)}


def snapshot_of(w, payment_id):
    from src.models.auth import PaymentReceiptSnapshot

    w.db.expire_all()
    return w.db.query(PaymentReceiptSnapshot.snapshot).filter(PaymentReceiptSnapshot.payment_id == payment_id).scalar()


@needs_uz
def test_a_receipt_paid_in_russian_is_read_in_uzbek_whole_and_in_russian_as_before(world):
    """A1 + A2 (tests 1 of the spec): the labels of the receipt are built by the RUSSIAN request; the Uzbek reader gets them in Uzbek, the sums, the dates and the number are the same."""
    setup_mwf(world)
    made = pay(world, client=russian(owner(world)), amount=450000)
    payment = made["payment"]["id"]
    ru_labels = [i["label"] for i in made["allocation"]["items"]]
    assert all(CYR.search(x) for x in ru_labels)
    snap = snapshot_of(world, payment)
    assert snap["uz_pairs"] and set(snap["uz_pairs"]) >= set(ru_labels)          # the pairs lie next to the Russian text in the same JSON, the Russian text is as it was
    assert [a["label"] for a in snap["allocations"]] == ru_labels
    ru_receipt = russian(owner(world)).get(f"{API}/org/payments/{payment}/receipt")
    uz_receipt = uzbek(owner(world)).get(f"{API}/org/payments/{payment}/receipt")
    assert ru_receipt.status_code == uz_receipt.status_code == 200
    ru, uz = ru_receipt.json(), uz_receipt.json()
    assert "uz_pairs" not in ru_receipt.text and "uz_pairs" not in uz_receipt.text
    assert [a["label"] for a in ru["allocations"]] == ru_labels                  # the Russian reader: the very words that were stored
    labels = [a["label"] for a in uz["allocations"]]
    assert labels and not any(CYR.search(x) for x in labels), labels              # the Uzbek reader: whole Uzbek, no mixture
    assert re.fullmatch(r"Joriy davr uchun \(\d\d\.\d\d–\d\d\.\d\d\)", labels[0])
    assert numbers_only(ru) == numbers_only(uz) or {p: v for p, v in numbers_only(ru).items() if "issued_at" not in p} == {p: v for p, v in numbers_only(uz).items() if "issued_at" not in p}
    assert ru["receipt_no"] == uz["receipt_no"] and ru["amount"] == uz["amount"] == 450000


@needs_uz
def test_the_print_of_a_receipt_keeps_the_pairs_of_the_state_and_the_old_ones(world):
    """``_keep_issue_state`` MERGES: the pairs of the payment stay, the pair of the state line is added; the copy read in Uzbek shows the state in Uzbek."""
    setup_mwf(world)
    payment = pay(world, client=russian(owner(world)), amount=450000)["payment"]["id"]
    before = dict(snapshot_of(world, payment)["uz_pairs"])
    printed = russian(owner(world)).post(f"{API}/org/payments/{payment}/receipt/print")
    assert printed.status_code == 200, printed.text
    after = snapshot_of(world, payment)
    state_text = after["issue_state"]["text"]
    assert CYR.search(state_text) and set(before.items()) <= set(after["uz_pairs"].items()) and state_text in after["uz_pairs"]
    again = uzbek(owner(world)).get(f"{API}/org/payments/{payment}/receipt").json()          # a COPY shows the state kept at the first print
    assert again["is_copy"] and again["receipt_state_text"] and not CYR.search(again["receipt_state_text"]), again["receipt_state_text"]
    assert not any(CYR.search(a["label"]) for a in again["allocations"])


@needs_uz
def test_no_journal_of_money_or_rules_hands_the_key_over_and_each_reads_its_line_in_uzbek(pg_session, clock):
    """A2: ``uz_pairs`` is in no answer of the three journals (the settings of the payments, the rules of the lessons, the choice of the payroll basis), in Russian or in Uzbek."""
    from tests.lesson_rules_helpers import world as rules_world
    from tests.payroll_b1_helpers import ORG, choose

    w, *_ = rules_world(pg_session, clock, recalc=False)
    from tests.ops_helpers import client

    c = russian(client(w, "owner"))
    assert c.put(f"{API}/org/settings/payments", json={"centre_cancel_recalc": True}).status_code == 200
    assert c.put(f"{API}/org/settings/lessons", json={"past_cancel_needs_confirmation": False}).status_code == 200
    choose(w, "held")
    stored = [r.details for r in w.db.query(__import__("src.models.auth", fromlist=["OrgMoneyAudit"]).OrgMoneyAudit).filter_by(org_id=w.org.id).all()]
    assert any("uz_pairs" in (d or {}) for d in stored), "the writers froze no pairs"
    routes = (f"{API}/org/settings/payments/history", f"{API}/org/settings/lessons/history", f"{ORG}/payroll/basis/history")
    for route in routes:
        for who in (russian(client(w, "owner")), uzbek(client(w, "owner"))):
            r = who.get(route)
            assert r.status_code == 200 and r.json()["items"], route
            assert "uz_pairs" not in r.text, route
    uz_items = uzbek(client(w, "owner")).get(f"{API}/org/settings/payments/history").json()["items"]
    line = next(i["text"] for i in uz_items if i["action"] == "centre_cancel_recalc_changed")
    assert not CYR.search(line), line


@needs_uz
def test_a_failing_helper_does_not_stop_the_money(world, monkeypatch):
    """Test 3 of the spec: the helper breaks (an exception in the list of pairs itself); the payment is written, the receipt is the Russian one."""
    from src.core.uz import frozen

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(frozen, "_strings", boom)
    setup_mwf(world)
    made = pay(world, client=russian(owner(world)), amount=450000)
    snap = snapshot_of(world, made["payment"]["id"])
    assert snap and "uz_pairs" not in snap and all(CYR.search(a["label"]) for a in snap["allocations"])
    from src.models.auth import StudentPayment

    assert world.db.query(StudentPayment).filter(StudentPayment.id == made["payment"]["id"]).count() == 1 and made["payment"]["amount"] == 450000


# ---- the same four writes cost the queries they cost before the key existed, and their Russian bodies are the same (ALGO_UZ_TEXTS set or not) ------------------------------------------------------
# BEFORE = the number of SQL statements of the request measured on d3f5d086 (the head before UZ-С3 А); ``UZ_C3A_RECORD=<file>`` writes the numbers of the tree the test runs in
BEFORE = {"payment": 159, "void": 198, "lesson_cancel": 44, "regime": 34}


def check_cost(name, n, body):
    record = os.environ.get("UZ_C3A_RECORD")
    if record:
        with open(record, "a", encoding="utf-8") as f:
            f.write(f"{name} {n}\n")
        return
    assert n == BEFORE[name], f"{name}: {n} statements, {BEFORE[name]} before the key"
    assert "uz_pairs" not in body


def test_cost_of_a_payment(world):
    setup_mwf(world)
    c = russian(owner(world))
    n, made = count_queries(world.db, lambda: pay(world, client=c, amount=450000))
    check_cost("payment", n, json.dumps(made, ensure_ascii=False))
    snap = snapshot_of(world, made["payment"]["id"])
    assert ("uz_pairs" in snap) == ON           # the key is written exactly when the texts are on


def test_cost_of_a_cancelled_receipt(world):
    setup_mwf(world)
    c = russian(owner(world))
    p = pay(world, client=c, amount=450000)["payment"]["id"]
    n, r = count_queries(world.db, lambda: c.post(f"{API}/org/payments/{p}/void", json={"reason": "Внесено дважды"}))
    assert r.status_code == 200, r.text
    check_cost("void", n, r.text)


def test_cost_of_a_cancelled_lesson(pg_session, clock):
    from tests.lesson_rules_helpers import PAST_MON, world as rules_world, teacher_cancels  # noqa: F401
    from tests.ops_helpers import client

    w, group, *_ = rules_world(pg_session, clock)
    c = russian(client(w, "A"))
    from tests.payf_helpers import API as PAPI

    n, r = count_queries(w.db, lambda: c.post(f"{PAPI}/org/groups/{group.id}/attendance/reconcile/cancel", json={"lessonDate": PAST_MON, "lessonId": "lesson-mon", "cancellationReason": "Урока не было"}))
    assert r.status_code == 200, r.text
    check_cost("lesson_cancel", n, r.text)


def test_cost_of_a_change_of_the_regime(world, fixed_today):
    from tests.test_regime_preview_pg import COMMON_1, centre, put

    centre(world, fixed_today)
    c = russian(owner(world))
    n, made = count_queries(world.db, lambda: put(world, COMMON_1, dry=False, client=c))
    check_cost("regime", n, json.dumps(made, ensure_ascii=False))


@needs_uz
def test_the_nightly_reconciliation_is_the_same_with_the_key_in_the_records(world):
    """Test 4 of the spec: records that carry ``uz_pairs`` (a receipt, a line of the settings journal) raise no finding; the key is not an input of any invariant."""
    from src.auth import money_reconcile as mr
    from src.models.auth import OrgMoneyAudit

    setup_mwf(world)
    c = russian(owner(world))
    payment = pay(world, client=c, amount=450000)["payment"]["id"]
    assert c.put(f"{API}/org/settings/payments", json={"centre_cancel_recalc": True}).status_code == 200
    assert c.post(f"{API}/org/payments/{payment}/receipt/print").status_code == 200
    world.db.expire_all()
    assert snapshot_of(world, payment)["uz_pairs"] and any("uz_pairs" in (r.details or {}) for r in world.db.query(OrgMoneyAudit).filter_by(org_id=world.org.id))
    first = mr.run(world.db, apply=False, only=[world.org.id])
    mine = [i for i in first["items"] if i["org"] == str(world.org.id)]
    assert mine == [], mine


@needs_uz
def test_the_biggest_record_of_a_change_of_the_regime_keeps_the_pair_of_its_main_text(world, fixed_today):
    """A2: the record of a change of the way of counting in a centre of 500 students (every student with a price of his own: the special lines are many): the pair of the main ``text`` is there and the pairs are inside 32 KB."""
    from src.core.uz import frozen
    from src.models.auth import OrgMoneyAudit
    from tests.money1b_helpers import fresh_student
    from tests.test_regime_preview_pg import COMMON_1, centre, put

    centre(world, fixed_today)
    c = russian(owner(world))
    n = int(os.environ.get("UZ_C3A_STUDENTS", "500"))
    group_id = world.group.id
    ids = [fresh_student(world, f"Ученик{i:04d}") for i in range(n)]
    for start in range(0, n, 500):
        r = owner(world).post(f"{API}/org/groups/{group_id}/students/bulk", params={"mode": "add"}, json={"student_ids": [str(s.id) for s in ids[start:start + 500]]})
        assert r.status_code == 200, r.text[:200]
    put(world, COMMON_1, dry=False, client=c)
    world.db.expire_all()
    rows = [r.details for r in world.db.query(OrgMoneyAudit).filter_by(org_id=world.org.id).all() if r.details.get("uz_pairs")]
    assert rows
    biggest = max(rows, key=lambda d: len(json.dumps(d, ensure_ascii=False).encode()))
    size, pairs = len(json.dumps(biggest, ensure_ascii=False).encode()), len(json.dumps(biggest["uz_pairs"], ensure_ascii=False).encode())
    record = os.environ.get("UZ_C3A_RECORD")
    if record:
        open(record, "a", encoding="utf-8").write(f"biggest record: {size} bytes, pairs {pairs} bytes, {len(biggest['uz_pairs'])} pairs, students {n}\n")
    assert biggest["text"] in biggest["uz_pairs"] and pairs <= frozen.LIMIT_BYTES
