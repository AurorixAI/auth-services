"""REL-4 п.7 (PostgreSQL, through the routes of the product): the class of the mistake «the import × the money handed out» has a standing test - random one-student chains «enrolled - moved - removed - money given back» in three groups,
then ONE file that puts every student into one, two or three groups, rows in a random order (the seed is fixed: the world is the same every run).  Two laws, per row:

  (а) the check is the write: the number, the code and the words of every skipped row and the counters are the same in the preview and in the commit;
  (б) after the answers to ALL the questions (every proposed answer in its turn: «add to the second group» and «do not add») nothing is required and ``students_pending`` is 0 - else ONE row closes the write of the whole file.

The world is small on purpose (the long walk of 120 students lives in the probe of the checker, outside the gate).  The coverage is asserted: the chains of the two mistakes REL-4 п.1 (a transfer of an EARLIER stay + a leaving of today) and п.2 (money handed
out + another live group + a leaving of today) are in the world, so the test falls on the old code by both laws."""
import random
from collections import Counter

import pytest

from src.auth import business_clock as bc
from src.models.auth import StudentGroup
from tests.import_q_helpers import send
from tests.pg_world import make_client, make_student, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.rel4_import_world import API, NAMES, answer_all, at, book, groups_of, nothing_asked, pairs_words, same_per_row

pytestmark = [needs_pg, pytest.mark.time_limit(240)]
SEED = 7
STUDENTS = 24
SLOTS = [(2, 12, 0), (3, 12, 0), (4, 10, 0), (4, 11, 0), (4, 12, 0)]          # the last step is «today»: out of one or of all the groups
TODAY = (4, 13)


def _name(i: int):
    cons, vow = "БВГДЖЗКЛМНПРСТФХЦЧШ", "аоуи"

    def word(n: int, k: int) -> str:
        out = ""
        for _ in range(k):
            out += cons[n % 19] + vow[(n // 19) % 4]
            n = n * 7 + 13
        return out.capitalize()

    return word(i * 31 + 5, 4), word(i * 17 + 3, 3)


@pytest.fixture
def chains(world):
    """STUDENTS students of «Альфа», each paid 2 000 000, then a random chain of the steps of a person (route of the product each); ``kinds`` says which mistakes of REL-4 the world holds."""
    w = world
    rnd = random.Random(SEED)
    groups = groups_of(w, 3)
    ids = {k: g.id for k, g in groups.items()}
    people = []
    namesake = make_student(w.db, w.org, groups["A"], _name(0)[1], _name(0)[0], "R4S-NS")          # REL-5 п.5: the namesake of the first student - the same name, ANOTHER phone, no steps
    namesake.student_phone = "+998909999999"
    for i in range(STUDENTS):
        last, first = _name(i)
        s = make_student(w.db, w.org, groups["A"], first, last, f"R4S-{i:03d}")
        s.student_phone = f"+99890{1000000 + i * 137:07d}"
        people.append({"id": s.id, "last": last, "first": first, "phone": s.student_phone, "steps": []})
    w.db.commit()
    at(1, 12)
    c = make_client(w, user=w.owner)
    for p in people:
        m = w.db.query(StudentGroup).filter_by(student_id=p["id"], group_id=ids["A"]).one()
        assert c.post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 2_000_000, "paid_on": "2026-11-01", "method": "cash"}).status_code == 201
    for slot in SLOTS:
        at(*slot)
        for p in people:
            w.db.expire_all()
            live = {k for k, gid in ids.items() if w.db.query(StudentGroup.id).filter_by(student_id=p["id"], group_id=gid, is_active=True).first()}
            if slot == SLOTS[-1]:
                if live and rnd.random() < 0.8:
                    for x in sorted(live) if rnd.random() < 0.75 else sorted(live)[:1]:
                        if c.post(f"{API}/org/groups/{ids[x]}/students/{p['id']}/leave", json={}).status_code < 300:
                            p["steps"].append(f"L{x}")
                continue
            ops = ["none"] + [f"T{x}{y}" for x in sorted(live) for y in "ABC" if y not in live] * 2 + [f"L{x}" for x in sorted(live)] * 2 + [f"+{y}" for y in "ABC" if y not in live] + [f"R{x}" for x in "ABC"]
            op = rnd.choice(ops)
            if op == "none":
                continue
            if op[0] == "T":
                r = c.post(f"{API}/org/groups/{ids[op[2]]}/students/{p['id']}", params={"mode": "transfer"}, json={"from_group_id": str(ids[op[1]])})
                if r.status_code == 409 and "ISSUED" in r.text:          # the window asks to confirm a debt over the money handed out: the person confirms what the window shows
                    dry = c.post(f"{API}/org/groups/{ids[op[2]]}/students/{p['id']}", params={"mode": "transfer", "dry_run": "true"}, json={"from_group_id": str(ids[op[1]])}).json()
                    r = c.post(f"{API}/org/groups/{ids[op[2]]}/students/{p['id']}", params={"mode": "transfer"},
                               json={"from_group_id": str(ids[op[1]]), "confirmDebts": [{"membershipId": d["membershipId"], "debt": d["debt"]} for d in dry["issued"]["debts"]]})
            elif op[0] == "L":
                r = c.post(f"{API}/org/groups/{ids[op[1]]}/students/{p['id']}/leave", json={})
            elif op[0] == "+":
                r = c.post(f"{API}/org/groups/{ids[op[1]]}/students/{p['id']}", params={"mode": "add"}, json={})
            else:
                m = w.db.query(StudentGroup).filter_by(student_id=p["id"], group_id=ids[op[1]]).first()
                if m is None:
                    continue
                r = c.post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": 10_000, "method": "cash", "reason": "вернули деньги"})
            if r.status_code < 300:
                p["steps"].append(f"{slot[0]:02d}.{slot[1]} {op}")
    at(*TODAY)
    w.db.expire_all()
    yield people, ids, rnd, namesake
    bc.set_clock(None)


def _file(people, rnd):
    rows, who = [], []
    for p in people:
        keys = ["A", "B", "C"]
        rnd.shuffle(keys)
        for k in keys[: rnd.choice([1, 2, 3])]:
            rows.append([p["last"], p["first"], 9, p["phone"], NAMES[k]])
            who.append((p, k))
    order = list(range(len(rows)))
    rnd.shuffle(order)
    return [rows[i] for i in order], [who[i] for i in order]


def test_the_check_is_the_write_and_nothing_stays_required_after_the_answers(world, chains):
    people, ids, rnd, _namesake = chains
    w = world
    rows, who = _file(people, rnd)
    data = book(rows)
    w.db.expire_all()
    broken = []          # the laws that fail, by name: both are checked before the test says anything

    def law(name, check, *args):
        try:
            check(*args)
        except AssertionError as exc:
            broken.append((name, str(exc)[:300]))

    decisions_skip, pv_skip = answer_all(w, data, "skip")          # law (б) for the answer «do not add to the second group»
    law("b (skip)", nothing_asked, pv_skip)
    decisions, pv = answer_all(w, data, "add")          # law (б) for the answer «add»
    law("b (add)", nothing_asked, pv)
    held_rows = {n for n, (c, _m) in pairs_words(pv["skipped"]).items() if c == "LEAVE_UNDO_SINGLE_ONLY"}
    kinds = Counter(pairs_words(pv["skipped"]).get(n, ("enrol",))[0] for n in range(2, len(rows) + 2))
    r = send(w, "commit", data, decisions, "owner")
    assert r.status_code == 200 and r.json()["ok"], r.text[:400]
    cm = r.json()
    law("a (the check is the write)", same_per_row, pv, cm)          # law (а): the number, the code, the words, the counters
    assert not broken, broken
    assert kinds["LEAVE_UNDO_SINGLE_ONLY"] >= 3 and kinds["enrol"] >= 10, kinds          # the world holds the rows of the two mistakes: the money over a leaving of today, and plain returns
    assert held_rows and all(not any(e["row"] == n and e["required"] for e in pv["review"]) for n in held_rows)          # a row skipped for the money is never asked about


def _walk(who: str, second: str):
    """The rule of a person: «who is this» - the first student of that name, the namesake (the last offered) or a new one; the second group - ``second``."""
    def rule(e):
        if e["view"] == "compare" and e["chosen"] is None:
            students = [o["key"] for o in e["options"] if o["key"].startswith("student:")]
            assert len(students) == 2, [o["key"] for o in e["options"]]          # both people of that name are offered
            return {"who": {"first": students[0], "namesake": students[1], "new": "new"}[who]}
        if e["second"] is not None and e["second"]["chosen"] is None:
            return {"second_group": next(o["key"] for o in e["second"]["options"] if o["key"].split(":")[0] == second)}
        return None
    return rule


def test_a_namesake_with_another_phone_every_answer_to_who_is_this_leaves_nothing_asked(world, chains):
    """REL-5 п.5, law (б) with a namesake: the first student and a namesake (the same name, another phone) live in the centre; the file names the first one WITHOUT a phone in the three groups, so «кто это?» is asked for every row.
    By hand: whatever the person answers (the first student, the namesake, a new one) and whatever he says about the second group (add, skip), after the answers nothing is required and nothing is pending; law (а): the write
    of each walk says the same as its check (every walk is written in its own turn, the preview of the next one sees the world as the write left it, and nothing may be asked there either)."""
    people, _ids, _rnd, _namesake = chains
    w = world
    first = people[0]
    data = book([[first["last"], first["first"], 9, None, NAMES[k]] for k in "ABC"])
    for who in ("first", "namesake", "new"):
        for second in ("add", "skip"):
            w.db.expire_all()
            decisions, pv = answer_all(w, data, rule=_walk(who, second))
            assert [e for e in pv["review"] if e["view"] == "compare"], "the namesake is not asked about"
            nothing_asked(pv)
            r = send(w, "commit", data, decisions, "owner")
            assert r.status_code == 200 and r.json()["ok"], (who, second, r.text[:300])
            same_per_row(pv, r.json())
