"""ALGO-80 step 5 / SPEC 34.12: the machine search of combinations against the rules of the owner on «is it the same student?» for the SIMPLE variant of the check of the matches (SPEC 29, 34).

A generator with a fixed seed builds scenarios from a small space: 1-4 rows of the file (a name of {the main one, the main + a patronymic, the main one in Latin, another one, «Семёнов» and «Семенов»}, a phone of {none, P, Q},
a group of {А, Б, В}), 0-2 students of the centre with the same name (a phone of {none, P, Q}; in А / in Б / in В / no group / archived; two of one name in one group), a lesson that is open in А, group В is full (3 of 3).
For every scenario the walk is: the preview, then for EVERY required row EVERY offered option (and the second choice of the row) down to a path with no required row, plus a path that changes a default; on each path
the file is written in a world of its own and the rules are checked.

The test sees ONLY what a person (and the screen) sees: the preview and the write through the same ways as the other import tests, and the database (cards, memberships) - never the internal functions of the parsing.
What a row of the file may be is decided by the ORACLE of this file (the names of the space are chosen so that the relations are known by construction), not by the code under test.

Rules (the letters are those of 28.5 and 34.12):
 (а) no lost row: ``students_total`` = every row of the file = enrolled + unchanged + skipped (+ pending only before the write); no row is in the list of skips twice; the memberships of the database grew by
     ``students_enrolled``, the new cards are as many as ``students_new``;
 (б) no silent decision about a person: a row became a student of the centre only by rule 1 (the same strict key and the same phone), by rule 2 to such a row, by the answer of the person or by the default (the conditions of
     34.3); a row became a NEW student with a candidate beside it (a student of the centre or a row above) only by the answer;
 (в) no second group without consent: a student who was in a group (or is put in two groups by one file) gains a group only with an explicit ``add:<his id>`` of the row;
 (г) the preview with the answers = the write (all the counters, the pairs «row, code»); an option the server OFFERS is never refused by the same server; a write without all the answers writes nothing
     (``QUESTIONS_PENDING``); a changed candidate between the preview and the write is ``QUESTIONS_CHANGED`` (or the same outcome); a changed ``who`` with a consent left for another student is ``QUESTIONS_INVALID``
     and writes nothing; every action of ``situations`` is accepted;
 (д) the same file again after EVERY path: a row written by the first upload (added or already in the group) needs no answer (34.7);
 (е) the order of the rows of the file does not change the SET of the reachable outcomes (every row answered in every way, defaults included);
 (ж) the person of a row in the database after the write = the person of the preview (``chosen`` of the row, its ``result``).
A violation prints the whole scenario (rows, students of the centre, the answers).  The run is deterministic.  ``IDENTITY_SWEEP_REPORT=<file>`` writes the list of violations to the file."""
import os
import random
import time
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pytest
from sqlalchemy.orm import Session

from src.models.auth import Group, Student, StudentGroup
from tests.import_q_helpers import pairs, preview, send
from tests.ops_helpers import build_d0, clock, needs_pg, new_student, pg_session  # noqa: F401  (fixtures)
from tests.test_import_existing_group_pg import book, open_lesson

pytestmark = [needs_pg, pytest.mark.time_limit(2400)]

SEED = 20261213
SCENARIOS = int(os.environ.get("IDENTITY_SWEEP_SCENARIOS", "400"))      # the sample of the space (the space is far wider); at least 300 (28.5)
LEAVES_PER_SCENARIO = 14      # the walk of one scenario stops after so many complete paths (the options are tried in a shuffled order, so the first leaves are not the same variant)
MAX_DEPTH = 14
PERMUTED = int(os.environ.get("IDENTITY_SWEEP_PERMUTED", "24"))      # scenarios of the rule (е): every row answered in every way, in the order of the file and in the reverse order
PERMUTED_LEAVES = 120

NAMES = {"M": ("Саидов", "Азиз"), "L": ("Saidov", "Aziz"), "P": ("Саидов", "Азиз Рустамович"), "O": ("Рашидов", "Бахром"), "E": ("Семёнов", "Пётр"), "F": ("Семенов", "Петр")}
SOFT = {"M": "m", "L": "m", "P": "p", "O": "o", "E": "e", "F": "e"}      # the oracle: M and L are one name (Latin), P is M + a patronymic, E and F differ by «ё» / «е» (a soft match, never a confirmation)
PHONES = {None: None, "P": "+998 90 777 88 99", "Q": "+998 91 000 00 01"}
GROUPS = {"A": "7-Б", "B": "8-В", "C": "9-А"}      # C is full: 3 of 3 (the data set D0); a lesson is open in A in some scenarios
BY_NAME = {v: k for k, v in GROUPS.items()}
PHONES_BACK = {v: k for k, v in PHONES.items() if v is not None}
PHONE_SHOWN = {k: v for k, v in PHONES.items()}


# ------------------------------------------------------------------------------------------------------------------ the oracle (written from the rules of the owner, not from the code)
def strict_eq(a: str, b: str) -> bool:
    return a == b or {a, b} == {"M", "L"}      # M and L: no «ё», no «э», no leading «e»: equal strict keys; E and F are NOT


def related(a: str, pa: Optional[str], b: str, pb: Optional[str]) -> bool:
    """Two names may be one person: one soft key, or only extra words + one non-empty phone."""
    if SOFT[a] == SOFT[b]:
        return True
    return {SOFT[a], SOFT[b]} == {"m", "p"} and pa is not None and pa == pb


def confirms(a: str, pa: Optional[str], b: str, pb: Optional[str]) -> bool:
    """The only silent proof: the same strict key of the name and the same non-empty phone."""
    return pa is not None and pa == pb and strict_eq(a, b)


class Scenario:
    def __init__(self, rows: List[Tuple[str, Optional[str], str]], centre: List[Tuple[str, Optional[str], str]], lesson: bool = False) -> None:
        self.rows, self.centre, self.lesson = rows, centre, lesson      # rows: (name, phone, group); centre: (name, phone, where) where in A / B / C / none / arch

    def sig(self) -> Tuple:
        return (tuple(self.rows), tuple(self.centre), self.lesson)

    def blocked(self, group: str) -> bool:
        return group == "C" or (group == "A" and self.lesson)

    def dump(self) -> str:
        rows = "; ".join(f"стр.{i + 2}: {NAMES[n][0]} {NAMES[n][1]} · тел {p or '-'} · {GROUPS[g]}" for i, (n, p, g) in enumerate(self.rows))
        centre = "; ".join(f"{NAMES[n][0]} {NAMES[n][1]} · тел {p or '-'} · {GROUPS.get(wh, 'без группы' if wh == 'none' else 'в архиве')}" for n, p, wh in self.centre) or "никого"
        return f"файл [{rows}]; в центре [{centre}]{'; в 7-Б идёт урок' if self.lesson else ''}"

    def reversed(self) -> "Scenario":
        return Scenario(list(reversed(self.rows)), list(self.centre), self.lesson)

    def links(self) -> List[int]:
        """The link of every row: the component of the rows and the students of the centre joined by «related» (written here from the rule 34.1, not taken from the code)."""
        n, m = len(self.rows), len(self.centre)
        parent = list(range(n + m))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i, (a, pa, _g) in enumerate(self.rows):
            for j, (b, pb, _h) in enumerate(self.rows):
                if i < j and related(a, pa, b, pb):
                    parent[find(i)] = find(j)
            for j, (b, pb, _w) in enumerate(self.centre):
                if related(a, pa, b, pb):
                    parent[find(i)] = find(n + j)
        return [find(i) for i in range(n)] + [find(n + j) for j in range(m)]


def generate(rng: random.Random, count: int) -> List[Scenario]:
    seen, out = set(), []
    fixed = [      # the paths of the findings of the earlier readings first
        Scenario([("M", None, "A"), ("M", None, "A"), ("M", "P", "A")], [("M", "P", "A")]),
        Scenario([("M", "P", "A"), ("P", "P", "A")], [("M", None, "A")]),
        Scenario([("M", "P", "A"), ("P", "P", "B"), ("L", "P", "A")], []),
        Scenario([("M", None, "A"), ("M", None, "A")], [("M", None, "A"), ("M", None, "A")]),      # two students of one name in one group
        Scenario([("E", "P", "A"), ("F", "P", "A")], [("F", "P", "A")]),      # «ё» / «е» with one phone: a candidate, never a confirmation
        Scenario([("M", "P", "B"), ("M", "P", "A")], []),      # one student of the file in two groups, no question
        Scenario([("M", "P", "B"), ("M", "P", "A")], [("M", "P", "none")]),      # a student of the centre without groups in two groups of the file: the second row is a consent
    ]
    for sc in fixed:
        seen.add(sc.sig())
        out.append(sc)
    while len(out) < count:
        n = rng.choices([1, 2, 3, 4], weights=[8, 32, 32, 28])[0]
        rows = [(rng.choices(["M", "P", "L", "O", "E", "F"], weights=[5, 3, 2, 1, 1, 1])[0], rng.choice([None, "P", "Q"]), rng.choices(["A", "B", "C"], weights=[5, 5, 1])[0]) for _ in range(n)]
        names = [r[0] for r in rows]
        pool = ["M", "M", "L"] + (["E", "F"] if "E" in names or "F" in names else [])
        centre = [(rng.choice(pool), rng.choice([None, "P", "Q"]), rng.choices(["A", "B", "C", "none", "arch"], weights=[4, 4, 1, 2, 2])[0]) for _ in range(rng.choice([0, 1, 1, 2]))]
        sc = Scenario(rows, centre, lesson=rng.random() < 0.12)
        if sc.sig() in seen:
            continue
        seen.add(sc.sig())
        out.append(sc)
    return out


# ------------------------------------------------------------------------------------------------------------------ the walker of the answers (the ONLY part that knows the shape of ``review``)
def option_label(e: Dict[str, Any], key: str) -> str:
    """The label of an option that is the same in every world (the ids of the students are not): ``S<k>`` the k-th student of the options, ``R<n>`` a row, ``new``."""
    if key == "new" or key.startswith("row:"):
        return "new" if key == "new" else "R" + key[4:]
    students = [o["key"] for o in e["options"] if o["key"].startswith("student:")]
    return f"S{students.index(key)}"


def label_key(e: Dict[str, Any], label: str) -> str:
    if label == "new":
        return "new"
    if label.startswith("R"):
        return "row:" + label[1:]
    return [o["key"] for o in e["options"] if o["key"].startswith("student:")][int(label[1:])]


class Walker:
    """What the person does: puts the answers of the rows in ``decisions`` and repeats the preview.  ``todo(body)`` = the next thing to answer (a required row, or - in the mode ``all`` - every row in every way)."""

    def __init__(self, w, data: bytes, report) -> None:
        self.w, self.data, self.report = w, data, report
        self.stats: Dict[str, int] = defaultdict(int)

    def prev(self, decisions: Dict[str, Any]) -> Dict[str, Any]:
        self.stats["previews"] += 1
        return preview(self.w, self.data, decisions)

    @staticmethod
    def todo(body: Dict[str, Any], decisions: Dict[str, Any], mode: str) -> Optional[Tuple[Dict[str, Any], str]]:
        """``(row, part)``: ``who`` or ``second`` of the first row that waits (mode ``req``: required rows only; ``all``: every row, every part, once)."""
        for e in body["review"]:
            given = decisions["answers"].get(str(e["row"]), {})
            if mode == "req":
                if not e["required"]:
                    continue
                return (e, "who") if e["chosen"] is None else (e, "second")
            if e["view"] == "compare" and not given.get("who") and e["options"]:
                return e, "who"
            if e["second"] is not None and not given.get("second_group"):
                return e, "second"
        return None

    @staticmethod
    def choices(e: Dict[str, Any], part: str) -> List[Tuple[str, str]]:
        """``[(label, key)]`` of the options of the part."""
        if part == "who":
            return [(option_label(e, o["key"]), o["key"]) for o in e["options"]]
        return [(o["key"].split(":")[0], o["key"]) for o in e["second"]["options"]]

    @staticmethod
    def put(decisions: Dict[str, Any], row: int, part: str, key: str) -> Dict[str, Any]:
        answers = {k: dict(v) for k, v in decisions["answers"].items()}
        answers.setdefault(str(row), {})["who" if part == "who" else "second_group"] = key
        return {**decisions, "answers": answers}

    def walk(self, decisions: Dict[str, Any], path: List[Tuple[int, str, str]], out: List[List[Tuple[int, str, str]]], rng: random.Random, mode: str, cap: int) -> None:
        if len(out) >= cap:
            return
        body = self.prev(decisions)
        decisions = {**decisions, "plan_token": body["plan_token"]}
        step = self.todo(body, decisions, mode)
        if step is None:
            if any(i["code"].startswith("QUESTIONS_") for i in body["issues"]) or any(e["required"] for e in body["review"]):
                self.report("г", f"the preview with all the answers given still has a required row: {[e['row'] for e in body['review'] if e['required']]}", path)
            else:
                out.append(path)
            return
        if len(path) >= MAX_DEPTH:
            self.report("г", "the rows never settle: an option that was offered does not answer its row", path)
            return
        e, part = step
        options = self.choices(e, part)
        rng.shuffle(options)
        for label, key in options:
            self.walk(self.put(decisions, e["row"], part, key), path + [(e["row"], part, label)], out, rng, mode, cap)

    def replay(self, path: List[Tuple[int, str, str]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        decisions: Dict[str, Any] = {"plan_token": "", "answers": {}}
        for row, part, label in path:
            body = self.prev(decisions)
            decisions["plan_token"] = body["plan_token"]
            e = next(x for x in body["review"] if x["row"] == row)
            key = label_key(e, label) if part == "who" else next(o["key"] for o in e["second"]["options"] if o["key"].split(":")[0] == label)
            decisions = self.put(decisions, row, part, key)
        body = self.prev(decisions)
        decisions["plan_token"] = body["plan_token"]
        return decisions, body


# ------------------------------------------------------------------------------------------------------------------ the world of a scenario
class World(Walker):
    """One world of a scenario.  The walk only PREVIEWS (a preview writes nothing); every complete path is then REPLAYED in a world of its own by the LABELS of the answers."""

    def __init__(self, db: Session, sc: Scenario, salt: str, violations: List[Dict[str, Any]], stats: Dict[str, int]) -> None:
        self.db, self.sc, self.violations = db, sc, violations
        w = build_d0(db, salt, with_history=False)
        self.reported: set = set()
        super().__init__(w, b"", self.report)
        self.stats = stats
        for i, (name, phone, where) in enumerate(sc.centre):
            last, first = NAMES[name]
            group = {"A": w.G2, "B": w.G3, "C": w.G1}.get(where)
            s = new_student(db, w.org, w.ids, f"c{i}", last, first, group, phone=PHONES[phone], class_level=10, status="archived" if where == "arch" else "active")
            s.created_at = datetime(2026, 9, 1, 3, i)
        db.commit()
        if sc.lesson:
            open_lesson(w, w.G2)
        self.data = book([], [[NAMES[n][0], NAMES[n][1], i + 1, PHONES[p], GROUPS[g]] for i, (n, p, g) in enumerate(sc.rows)])      # the class of a row is its number: a new card says which row made it
        self.rng = random.Random(f"{SEED}:{salt}")
        self.probes = 0

    # ---------------------------------------------------------------------------------------------------------- reporting
    def report(self, rule: str, text: str, path) -> None:
        key = (rule, text, tuple(path))
        if key in self.reported:
            return
        self.reported.add(key)
        self.violations.append({"rule": rule, "text": text, "scenario": self.sc.dump(), "path": " → ".join(f"стр.{r} {p}:{a}" for r, p, a in path) or "(без ответов)", "sig": self.sc.sig()})

    # ---------------------------------------------------------------------------------------------------------- the database as a person sees it
    def snapshot(self) -> Dict[Any, Tuple[int, str, frozenset]]:
        self.db.expire_all()
        groups = defaultdict(set)
        for sid, gname in self.db.query(StudentGroup.student_id, Group.name).join(Group, Group.id == StudentGroup.group_id).filter(Group.org_id == self.w.org.id, StudentGroup.is_active.is_(True)).all():
            groups[sid].add(BY_NAME.get(gname, gname))
        return {s.id: (s.class_level, s.status, frozenset(groups[s.id])) for s in self.db.query(Student).filter(Student.org_id == self.w.org.id).all()}

    # ---------------------------------------------------------------------------------------------------------- the persons of the rows (the oracle)
    def persons(self, body: Dict[str, Any]) -> Dict[int, Optional[Tuple[str, int]]]:
        """``row -> ("S", index of the student of the centre) | ("N", the row that names the new student) | None`` (a row the oracle cannot name: a hidden one): from ``chosen`` of the review, else from the rules 1-3."""
        sc = self.sc
        rows = [(i + 2, *sc.rows[i]) for i in range(len(sc.rows))]
        by_id = {str(self.w.ids(f"c{i}")): i for i in range(len(sc.centre))}
        review = {e["row"]: e for e in body["review"]}
        out: Dict[int, Optional[Tuple[str, int]]] = {}
        for r, nm, ph, _g in rows:
            e = review.get(r)
            if e is not None and e["chosen"] is not None:
                key = e["chosen"]
                out[r] = ("N", r) if key == "new" else out.get(int(key[4:])) if key.startswith("row:") else ("S", by_id[key.split(":", 1)[1]])
                continue
            live = [i for i, (cn, cp, wh) in enumerate(sc.centre) if wh != "arch" and confirms(nm, ph, cn, cp)]
            arch = [i for i, (cn, cp, wh) in enumerate(sc.centre) if wh == "arch" and confirms(nm, ph, cn, cp)]
            if len(live) == 1:
                out[r] = ("S", live[0])
            elif not live and arch:
                out[r] = ("S", arch[0])
            elif len(live) >= 2:
                out[r] = None
            else:
                mates = [q for q, qn, qp, qg in rows if q < r and confirms(nm, ph, qn, qp) and not sc.blocked(qg)]      # the class is led by its first row whose group can take it
                out[r] = out.get(mates[0]) if mates else ("N", r)
        return out

    def silent_new_ok(self, row: int) -> bool:
        """A NEW student without an answer is right only when no student of the centre and no earlier row is in the link of the row (blocked groups hide a row: the oracle does not judge a link that holds one)."""
        sc = self.sc
        comp = sc.links()
        i, n = row - 2, len(sc.rows)
        same = [j for j in range(n + len(sc.centre)) if j != i and comp[j] == comp[i]]
        for j in same:
            if j >= n:
                return False
            if j < i and not sc.blocked(sc.rows[j][2]) and not confirms(sc.rows[i][0], sc.rows[i][1], sc.rows[j][0], sc.rows[j][1]):
                return False
        return True

    def default_ok(self, row: int) -> bool:
        """34.3: the default «Это он» only when exactly one LIVE student of the link is in the group of the row, the phones do not contradict, no other row of the link is in the same group (but the rows of rule 2)."""
        sc = self.sc
        comp, n = sc.links(), len(sc.rows)
        i = row - 2
        name, phone, group = sc.rows[i]
        live_in = [j for j in range(len(sc.centre)) if comp[n + j] == comp[i] and sc.centre[j][2] != "arch" and sc.centre[j][2] == group]
        if len(live_in) != 1:
            return False
        sn, sp, _w = sc.centre[live_in[0]]
        if phone is not None and sp is not None and phone != sp:      # the phones contradict: both are there and they differ (equal phones do not contradict)
            return False
        others = [j for j in range(n) if j != i and comp[j] == comp[i] and sc.rows[j][2] == group and not confirms(name, phone, sc.rows[j][0], sc.rows[j][1])]
        return not others

    # ---------------------------------------------------------------------------------------------------------- the rules
    def check(self, decisions: Dict[str, Any], pv: Dict[str, Any], path) -> None:
        sc, n = self.sc, len(self.sc.rows)
        persons = self.persons(pv)
        before = self.snapshot()
        cm = send(self.w, "commit", self.data, decisions).json()
        self.stats["commits"] += 1
        after = self.snapshot()
        if cm["ok"] is not True:
            self.report("г", f"the write with all the answers is refused: {[(i['code'], i['message']) for i in cm['issues']][:2]}", path)
            return
        c, pc = cm["counts"], pv["counts"]
        for field in ("students_total", "students_new", "students_enrolled", "students_skipped", "students_unchanged", "students_pending", "openings"):      # (г) the preview with the answers = the write
            if pc[field] != c[field]:
                self.report("г", f"the preview and the write differ in {field}: {pc[field]} against {c[field]}", path)
        if pairs(pv["skipped"]) != pairs(cm["skipped"]):
            self.report("г", f"the preview and the write differ in the skipped rows: {pairs(pv['skipped'])} against {pairs(cm['skipped'])}", path)
        if c["students_total"] != n or c["students_total"] != c["students_enrolled"] + c["students_unchanged"] + c["students_skipped"] or c["students_pending"] != 0:      # (а) no lost row
            self.report("а", f"the rows do not add up: file {n}, total {c['students_total']}, enrolled {c['students_enrolled']} + unchanged {c['students_unchanged']} + skipped {c['students_skipped']} + pending {c['students_pending']}", path)
        skipped_rows = [s["row"] for s in cm["skipped"]]
        if len(skipped_rows) != len(set(skipped_rows)) or any(r < 2 or r >= n + 2 for r in skipped_rows):
            self.report("а", f"a row is in the list of the skips twice or the row is not of the file: {skipped_rows}", path)
        grown = sum(len(v[2]) for v in after.values()) - sum(len(v[2]) for v in before.values())
        if grown != c["students_enrolled"]:
            self.report("а", f"the memberships grew by {grown}, the write says enrolled {c['students_enrolled']}", path)
        new_ids = [k for k in after if k not in before]
        if len(new_ids) != c["students_new"]:
            self.report("а", f"the write says {c['students_new']} new students, the database has {len(new_ids)} new cards", path)
        self.who(decisions, pv, cm, persons, before, after, new_ids, path)
        self.again(cm, path)

    def who(self, decisions, pv, cm, persons, before, after, new_ids, path) -> None:
        sc, n = self.sc, len(self.sc.rows)
        review = {e["row"]: e for e in pv["review"]}
        skipped = {s["row"]: s["code"] for s in cm["skipped"]}
        centre_id = [self.w.ids(f"c{i}") for i in range(len(sc.centre))]
        card_of = {x[0]: k for k, x in after.items() if k in new_ids}      # the class of a new card = the number of the row that made it (1..n)
        gained: Dict[Any, set] = defaultdict(set)
        for k, v in after.items():
            if k in before:
                gained[k] = set(v[2]) - set(before[k][2])
        new_groups: Dict[Tuple[str, int], set] = defaultdict(set)
        for i in range(n):
            r = i + 2
            person, group = persons.get(r), sc.rows[i][2]
            e = review.get(r)
            # (б) the silent decisions
            if person is None and r not in skipped:
                self.report("б", f"row {r} has two LIVE students of the centre confirmed by name and phone and was not asked", path)
                continue
            if person == ("N", r) and e is None and r not in skipped and not self.silent_new_ok(r):
                self.report("б", f"row {r} became a NEW student with a candidate beside it (a student of the centre or a row above) and was not asked", path)
            if e is not None and e["chosen_by"] == "default" and not self.default_ok(r):
                self.report("б", f"row {r} got the default «{e['chosen']}» but the conditions of 34.3 do not hold", path)
            if r in skipped and skipped[r] == "DUPLICATE_IN_FILE":
                twin = [q + 2 for q in range(i) if persons.get(q + 2) == person and sc.rows[q][2] == group]
                if not twin:
                    self.report("ж", f"row {r} is skipped as DUPLICATE_IN_FILE but no earlier row of the same person and group exists", path)
                continue
            if person is None:
                continue
            # (ж) the person of the row in the database = the person of the preview
            if person[0] == "S":
                k = centre_id[person[1]]
                if r in skipped:
                    code = skipped[r]
                    if code == "ALREADY_IN_GROUP" and group not in before[k][2]:
                        self.report("ж", f"row {r} is «already in the group» but the student of the preview was not in {GROUPS[group]}", path)
                    if code == "STUDENT_ARCHIVED" and before[k][1] != "archived":
                        self.report("ж", f"row {r} is «archived» but the student of the preview is not", path)
                    if code == "SECOND_GROUP_DECLINED" and decisions["answers"].get(str(r), {}).get("second_group") != "skip":
                        self.report("в", f"row {r} is «second group declined» without a «skip» of the row", path)
                else:
                    if group not in after[k][2] or group in before[k][2]:
                        self.report("ж", f"row {r} is enrolled but the student of its preview did not gain {GROUPS[group]} (before {sorted(before[k][2])}, after {sorted(after[k][2])})", path)
                    if before[k][1] == "archived":
                        self.report("б", f"row {r}: an archived student was put in a group", path)
            elif r not in skipped:
                new_groups[person].add(group)
        for person, groups in new_groups.items():      # a new person: ONE card of all his enrolled groups, made by his first enrolled row
            rows_of = [i + 2 for i in range(n) if persons.get(i + 2) == person and i + 2 not in skipped]
            card = card_of.get(min(rows_of) - 1)
            if card is None or set(after[card][2]) != groups:
                self.report("ж", f"the new person of rows {rows_of} has to be ONE card of {sorted(groups)}; the card of its first row holds {sorted(after[card][2]) if card else 'nothing'}", path)
        for k, groups in gained.items():      # (в) the second group only with an explicit consent for THIS student
            if groups and (before[k][2] or len(groups) >= 2):
                if not any(a.get("second_group") == f"add:{k}" for a in decisions["answers"].values()):
                    self.report("в", f"a student of the centre who was in {sorted(before[k][2]) or 'no group'} gained {sorted(groups)} and the answers hold no «add:» of his own", path)

    def again(self, cm: Dict[str, Any], path) -> None:
        """(д) the same file again after the write: a row the first upload wrote (added or already in the group) needs no answer (34.7)."""
        left = [e for e in preview(self.w, self.data)["review"] if e["required"]]
        done = {s["row"] for s in cm["skipped"] if s["code"] in ("ALREADY_IN_GROUP", "DUPLICATE_IN_FILE")}
        skipped_by_reason = {s["row"] for s in cm["skipped"] if s["code"] not in ("ALREADY_IN_GROUP", "DUPLICATE_IN_FILE")}
        reason_groups = {self.sc.rows[r - 2][2] for r in skipped_by_reason}
        dups = {s["row"] for s in cm["skipped"] if s["code"] == "DUPLICATE_IN_FILE"}
        for e in left:
            if e["row"] in skipped_by_reason or (e["row"] in dups and self.sc.rows[e["row"] - 2][2] in reason_groups):
                continue      # skipped by a choice or a reason (34.7), or a repeat of a row that was: may ask again
            self.report("д", f"[{self.why_asked(e['row'])}] the same file again asks row {e['row']} ({e['situation_title']}) though the first upload wrote it ({'already in the group' if e['row'] in done else 'added'})", path)

    def why_asked(self, row: int) -> str:
        """The condition of the default (34.3) that does not hold for a row of the repeated file: named so that the corners of the SPEC are counted apart from a fault.  The link is that of the file and the students of the database AFTER
        the write (the cards the first upload made are in it): the rows are joined with the students by «related», the students of the centre by their names."""
        sc, n, i = self.sc, len(self.sc.rows), row - 2
        name, phone, group = sc.rows[i]
        by_key = {v: k for k, v in NAMES.items()}
        self.db.expire_all()
        cards = []
        for s in self.db.query(Student).filter(Student.org_id == self.w.org.id).all():
            key = by_key.get((s.last_name, s.first_name))
            if key is None:
                continue
            groups = {g for (g,) in self.db.query(Group.name).join(StudentGroup, StudentGroup.group_id == Group.id).filter(StudentGroup.student_id == s.id, StudentGroup.is_active.is_(True)).all()}
            cards.append((key, PHONES_BACK.get(s.student_phone), GROUPS[group] in groups and s.status != "archived"))      # an archived student joins the link but never counts as «in the group»
        # the link of the row among the rows of the file and the cards (a small union-find written here)
        nodes = [(k, p) for k, p, _g in [(r[0], r[1], 0) for r in sc.rows]] + [(k, p) for k, p, _g in cards]
        parent = list(range(len(nodes)))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for a in range(len(nodes)):
            for b in range(a + 1, len(nodes)):
                if (a < n or b < n) and related(nodes[a][0], nodes[a][1], nodes[b][0], nodes[b][1]):
                    parent[find(a)] = find(b)
        mine = find(i)
        inside = [cards[c][1] for c in range(len(cards)) if find(n + c) == mine and cards[c][2]]
        twins = [j for j in range(n) if j != i and find(j) == mine and sc.rows[j][2] == group and not confirms(name, phone, sc.rows[j][0], sc.rows[j][1])]
        if len(inside) >= 2:
            return "two similar students of the link are in the group (34.3 (1))"
        if len(inside) == 1 and phone is not None and inside[0] is not None and inside[0] != phone:
            return "the phones of the row and of the student contradict (34.3 (2))"
        if twins:
            return "another similar row of the link is in the same group (34.3 (3))"
        if not inside:
            return "no similar student of the link is in the group any more"
        return "UNEXPLAINED"

    # ---------------------------------------------------------------------------------------------------------- the probes of the rule (г)
    def probe_pending(self, decisions: Dict[str, Any], path) -> None:
        """A write without all the answers writes nothing."""
        if self.probes >= 2:
            return
        self.probes += 1
        before = self.snapshot()
        r = send(self.w, "commit", self.data, decisions).json()
        if r["ok"] is not False or [i["code"] for i in r["issues"]][:1] != ["QUESTIONS_PENDING"]:
            self.report("г", f"a write without all the answers did not answer QUESTIONS_PENDING: ok={r['ok']} issues={[i['code'] for i in r['issues']]}", path)
        if self.snapshot() != before:
            self.report("г", "a write without all the answers CHANGED the database", path)

    def probe_changed(self, decisions: Dict[str, Any], pv: Dict[str, Any], path) -> None:
        """A candidate that appeared between the preview and the write: ``QUESTIONS_CHANGED`` (nothing written) or the same outcome."""
        name, _phone, group = self.sc.rows[0]
        last, first = NAMES[name]
        s = new_student(self.db, self.w.org, self.w.ids, "late", last, first, {"A": self.w.G2, "B": self.w.G3}.get(group), class_level=10)
        s.created_at = datetime(2026, 9, 2, 3, 0)
        self.db.commit()
        before = self.snapshot()
        cm = send(self.w, "commit", self.data, decisions).json()
        if cm["ok"] is False:
            if [i["code"] for i in cm["issues"]][:1] != ["QUESTIONS_CHANGED"]:
                self.report("г", f"a candidate appeared between the preview and the write: the write is refused with {[i['code'] for i in cm['issues']]}, not QUESTIONS_CHANGED", path)
            if self.snapshot() != before:
                self.report("г", "a refused write (a candidate appeared) CHANGED the database", path)
        elif cm["counts"]["students_enrolled"] != pv["counts"]["students_enrolled"] or pairs(cm["skipped"]) != pairs(pv["skipped"]):
            self.report("г", "a candidate appeared between the preview and the write: the write went on and its outcome is not the preview's", path)

    def probe_who_changed(self, decisions: Dict[str, Any], pv: Dict[str, Any], path) -> None:
        """A row with a consent «add:X» whose ``who`` is changed to another student Y: the preview shows no choice of the second part and the write is ``QUESTIONS_INVALID`` (nothing written)."""
        for e in pv["review"]:
            given = decisions["answers"].get(str(e["row"]), {})
            if e["view"] != "compare" or not given.get("second_group", "").startswith("add:") or not given.get("who", "").startswith("student:"):
                continue
            others = [o["key"] for o in e["options"] if o["key"].startswith("student:") and o["key"] != given.get("who") and "архиве" not in o["label"]]
            if not others:
                continue
            changed = {**decisions, "answers": {**decisions["answers"], str(e["row"]): {"who": others[0], "second_group": given["second_group"]}}}
            body = self.prev(changed)
            row = next((x for x in body["review"] if x["row"] == e["row"]), None)
            if row is not None and row["second"] is not None and row["second"]["chosen"] is not None:
                self.report("г", f"row {e['row']}: the consent «{given['second_group']}» stays chosen after «who» became another student", path)
            if row is None or row["second"] is None:
                return      # the other student needs no consent: the old «add» is not asked about
            before = self.snapshot()
            cm = send(self.w, "commit", self.data, {**changed, "plan_token": body["plan_token"]}).json()
            if cm["ok"] is not False or [i["code"] for i in cm["issues"]][:1] not in (["QUESTIONS_INVALID"], ["QUESTIONS_PENDING"]):
                self.report("г", f"row {e['row']}: «who» changed with a consent left for another student: the write answered {cm['ok']} {[i['code'] for i in cm['issues']]}", path)
            if self.snapshot() != before:
                self.report("г", "a refused write (a consent for another student) CHANGED the database", path)
            return

    def probe_actions(self, body: Dict[str, Any], decisions: Dict[str, Any], path) -> None:
        """(г) every action of ``situations`` puts answers the server takes: after it the rows hold the chosen keys and none says the answer does not fit."""
        for situation in body["situations"]:
            for action in situation["actions"]:
                answers = {k: dict(v) for k, v in decisions["answers"].items()}
                for row, a in action["answers"].items():
                    answers.setdefault(row, {}).update({k: v for k, v in a.items() if v is not None})
                after = self.prev({**decisions, "answers": answers})
                for row, a in action["answers"].items():
                    e = next((x for x in after["review"] if x["row"] == int(row)), None)
                    if e is None:
                        continue
                    if a.get("who") and e["chosen"] != a["who"]:
                        self.report("г", f"the action «{action['label']}» of «{situation['title']}»: row {row} did not take «{a['who']}» (chosen {e['chosen']})", path)
                    if a.get("second_group") and e["second"] is not None and e["second"]["chosen"] != a["second_group"]:
                        self.report("г", f"the action «{action['label']}» of «{situation['title']}»: row {row} did not take the consent «{a['second_group']}»", path)
                    if e["result"].startswith("Ответ на строку"):
                        self.report("г", f"the action «{action['label']}» of «{situation['title']}»: row {row} says its answer does not fit", path)

    # ---------------------------------------------------------------------------------------------------------- the rule (е)
    def outcomes(self, cap: int) -> Optional[set]:
        """The set of the outcomes of the file, every row answered in every way: an outcome = the persons with their groups and the codes of the skipped rows, written so that the order of the rows does not show."""
        paths: List[List[Tuple[int, str, str]]] = []
        self.walk({"plan_token": "", "answers": {}}, [], paths, random.Random(1), "all", cap)
        if len(paths) >= cap:
            return None
        found = set()
        for path in paths:
            decisions, body = self.replay(path)
            persons = self.persons(body)
            skipped = {s["row"]: s["code"] for s in body["skipped"]}
            pending = {e["row"] for e in body["review"] if e["required"]}
            by_person: Dict[Any, List[str]] = defaultdict(list)
            for i, (nm, ph, g) in enumerate(self.sc.rows):
                r = i + 2
                person = persons.get(r)
                if person is None or r in pending:
                    continue
                code = skipped.get(r, "ENROLLED")
                key = ("S", person[1]) if person[0] == "S" else ("N",)
                by_person[(key, person)].append((g, code, NAMES[nm][0], ph))
            canon = []
            for (key, person), items in by_person.items():
                if key[0] == "S":
                    canon.append(("S", person[1], tuple(sorted((g, c) for g, c, _n, _p in items))))
                else:
                    canon.append(("N", tuple(sorted((n, p or "") for _g, _c, n, p in items)), tuple(sorted((g, c) for g, c, _n, _p in items))))
            found.add(tuple(sorted(canon, key=repr)))
        return found


# ------------------------------------------------------------------------------------------------------------------ the sweep
RESULT: Dict[str, Any] = {}


def run_sweep(pg_session) -> Dict[str, Any]:
    started = time.time()
    scenarios = generate(random.Random(SEED), SCENARIOS)
    violations: List[Dict[str, Any]] = []
    stats: Dict[str, int] = defaultdict(int)
    for index, sc in enumerate(scenarios):
        t0 = time.time()
        walker = World(pg_session, sc, f"sw{index}", violations, stats)
        paths: List[List[Tuple[int, str, str]]] = []
        root = {"plan_token": "", "answers": {}}
        walker.walk(root, [], paths, walker.rng, "req", LEAVES_PER_SCENARIO)
        body = walker.prev(root)
        walker.probe_actions(body, {**root, "plan_token": body["plan_token"]}, [])
        waiting = [e for e in body["review"] if e["required"]]
        if waiting:
            walker.probe_pending({**root, "plan_token": body["plan_token"]}, [])
        defaults = [e for e in body["review"] if e["chosen_by"] == "default" and len(e["options"]) > 1]
        if defaults and paths:      # a path that changes a default: the person may always say «another student»
            e = defaults[0]
            for o in e["options"]:
                if o["key"] != e["chosen"]:
                    walker.walk(Walker.put({**root, "plan_token": body["plan_token"]}, e["row"], "who", o["key"]), [(e["row"], "who", option_label(e, o["key"]))], paths, walker.rng, "req", LEAVES_PER_SCENARIO + 2)
                    break
        stats["t_walk"] += int((time.time() - t0) * 1000)
        for k, path in enumerate(paths):
            t0 = time.time()
            world = World(pg_session, sc, f"sw{index}p{k}", violations, stats)      # the same file in a world of its own
            world.reported = walker.reported
            decisions, pv = world.replay(path)
            stats["paths"] += 1
            world.check(decisions, pv, path)
            stats["t_path"] += int((time.time() - t0) * 1000)
            t0 = time.time()
            if k % 9 == 2 and sc.rows:
                other = World(pg_session, sc, f"sw{index}c{k}", violations, stats)
                other.reported = walker.reported
                d2, pv2 = other.replay(path)
                other.probe_changed(d2, pv2, path)
            if k % 8 == 1:
                other = World(pg_session, sc, f"sw{index}w{k}", violations, stats)
                other.reported = walker.reported
                d2, pv2 = other.replay(path)
                other.probe_who_changed(d2, pv2, path)
            stats["t_probe"] += int((time.time() - t0) * 1000)
        stats["scenarios"] += 1
    # (е) the order of the rows does not change the set of the reachable outcomes
    small = [sc for sc in scenarios if 2 <= len(sc.rows) <= 3][:PERMUTED]
    for index, sc in enumerate(small):
        forward, backward = World(pg_session, sc, f"pf{index}", violations, stats), World(pg_session, sc.reversed(), f"pb{index}", violations, stats)
        a, b = forward.outcomes(PERMUTED_LEAVES), backward.outcomes(PERMUTED_LEAVES)
        stats["permuted"] += 1
        if a is None or b is None:
            stats["permuted_capped"] += 1
            continue
        if a != b:
            forward.report("е", f"the set of the reachable outcomes changes with the order of the rows: {len(a)} outcomes, {len(b)} in the reverse order; only in the file order {sorted(a - b, key=repr)[:2]}; only in the reverse order {sorted(b - a, key=repr)[:2]}", [])
    summary = f"сценариев {stats['scenarios']}, путей (сценарий × ответы) {stats['paths']}, записей {stats['commits']}, предпросмотров {stats['previews']}, перестановок {stats['permuted']} (не сошлось по размеру {stats['permuted_capped']}), секунд {time.time() - started:.0f} (обход {stats['t_walk'] // 1000}, пути {stats['t_path'] // 1000}, пробы {stats['t_probe'] // 1000})"
    report = os.environ.get("IDENTITY_SWEEP_REPORT")
    if report:
        with open(report, "w", encoding="utf-8") as f:
            f.write(summary + "\n" + render(violations) + "\n")
    return {"violations": violations, "stats": dict(stats), "summary": summary}


def render(violations: List[Dict[str, Any]]) -> str:
    by_rule = defaultdict(list)
    for v in violations:
        by_rule[v["rule"]].append(v)
    lines = []
    for rule in sorted(by_rule):
        lines.append(f"=== правило ({rule}): {len(by_rule[rule])} нарушений")
        for v in by_rule[rule]:
            lines += [f"- {v['text']}", f"    сценарий: {v['scenario']}", f"    ответы: {v['path']}"]
    return "\n".join(lines)


def swept(pg_session, clock) -> Dict[str, Any]:
    if not RESULT:
        clock.set("2026-10-21 14:00")
        RESULT.update(run_sweep(pg_session))
    return RESULT


def test_sweep_is_big_enough(pg_session, clock):
    """The sample holds at least 300 scenarios and 1500 paths «scenario × answers» (28.5); the search ran the rule (е) on the permuted files."""
    r = swept(pg_session, clock)
    assert r["stats"]["scenarios"] >= 300 and r["stats"]["paths"] >= 1500, r["summary"]
    assert r["stats"]["permuted"] >= 20 and r["stats"]["permuted_capped"] <= r["stats"]["permuted"] // 2, r["summary"]


# The two rules the SPEC itself cannot keep together are NOT weakened and NOT bypassed: the tests stay red on them with the exact description (the lead decides which rule of 29 / 34 changes).
OPEN_QUESTIONS = {
    "д": ("34.7 «a row written by the first upload needs no answer on the repeat» against the conditions of the default 34.3: after the first upload the default does not hold for a row when (1) two similar students of the link are "
          "already in the group, (3) another similar row of the link is in the same group, (2) the phones of the row and of the student are both there and differ.  The repeat then asks a row the first upload wrote."),
    "е": ("34.4 «a student without groups whom the file puts in two groups: the first row is the enrolment, the second is the consent»: the first row cannot be declined, so the set of outcomes depends on the order of the rows "
          "(the group of the first row is always given, the group of the second only with the consent)."),
}


@pytest.mark.parametrize("rule", ["а", "б", "в", "г", "д", "е", "ж"])
def test_no_path_of_answers_breaks_the_rule(rule, pg_session, clock):
    r = swept(pg_session, clock)
    found = [v for v in r["violations"] if v["rule"] == rule]
    note = f"\nOPEN QUESTION FOR THE LEAD: {OPEN_QUESTIONS[rule]}" if found and rule in OPEN_QUESTIONS else ""
    assert not found, f"\n{r['summary']}{note}\n" + render(found)
