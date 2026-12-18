"""THE LIBRARY of the sweep (the eight files ``test_import_identity_sweep_p1..p8_pg.py`` run its parts, SPEC 51.5; each part is its own worker under ``--dist loadfile``).

ALGO-80 step 5 / SPEC 34.12 and 36.9: the machine search of combinations against the rules of the owner on «is it the same student?» for the SIMPLE variant of the check of the matches (SPEC 29, 34).

A generator with a fixed seed builds scenarios from a small space: 1-4 rows of the file (a name of {the main one, the main + a patronymic, the main one in Latin, another one, «Семёнов» and «Семенов»}, a phone of {none, P, Q},
a group of {А, Б, В}), 0-2 students of the centre with the same name (a phone of {none, P, Q}; in А / in Б / in В / no group / archived; two of one name in one group), a lesson that is open in А, group В is full (3 of 3).
For every scenario the walk is: the preview, then for EVERY required row EVERY offered option (and the second choice of the row) down to a path with no required row, plus a path that changes a default; on each path
the file is written in a world of its own and the rules are checked.

The test sees ONLY what a person (and the screen) sees: the preview and the write through the same ways as the other import tests, and the database (cards, memberships) - never the internal functions of the parsing.
What a row of the file may be is decided by the ORACLE of this file (the names of the space are chosen so that the relations are known by construction), not by the code under test.
The oracle of the DEFAULT is written from SPEC 36.1-36.2 (the matching of the rows to the students already in the group in three steps, the rule «more rows than students - no default for any row», the rule of 36.2 (б)).

Rules (the letters are those of 28.5, 34.12 and 36.9):
 (а) no lost row: ``students_total`` = every row of the file = enrolled + unchanged + skipped (+ pending only before the write); no row is in the list of skips twice; the memberships of the database grew by
     ``students_enrolled``, the new cards are as many as ``students_new``;
 (б) no silent decision about a person: a row became a student of the centre only by rule 1 (the same strict key and the same phone), by rule 2 to such a row, by the answer of the person or by the default
     (36.1-36.2 and ONLY them: the default is given to the rows the oracle matches, to the very student the oracle names, and to no other row); a row became a NEW student with a candidate beside it (a student of
     the centre or a row above) only by the answer; no row is offered as «Тот же, что строка N» when that row holds a default (36.2 (а));
 (в) no second group without consent: a student who HAD a living group when the file began gains a group only with an explicit ``add:<his id>`` of the row (a student without groups whom the file puts in
     several groups needs none: ``TWO_GROUPS_IN_FILE``, 36.5);
 (г) the preview with the answers = the write (all the counters, the pairs «row, code»); an option the server OFFERS is never refused by the same server; a write without all the answers writes nothing
     (``QUESTIONS_PENDING``); a changed candidate between the preview and the write is ``QUESTIONS_CHANGED`` (or the same outcome); a changed ``who`` with a consent left for another student is ``QUESTIONS_INVALID``
     and writes nothing; every action of ``situations`` is accepted;
 (д) the same file again after EVERY path asks a required question only of the five kinds of 36.3 (the phones of the row and of all similar students in the group differ; more similar rows in the group than students;
     a row the first upload did not write; «ё» / «е» / «э» differ; the case of 36.2 (б)); the oracle of 36.1 decides every other row, which has to be a default;
 (д2) the repeat changes nothing (36.4): with the defaults and the answers «as in the centre» the write of the repeat leaves the students, the memberships and the journal as they were;
 (е) the order of the rows of the file does not change the SET of the reachable outcomes (every row answered in every way, defaults included) while the seats are enough for every row (36.6); the rule
     «the row above is the main one» is checked on every path: the last free seat goes to the upper row (a lower row is «no seats» only when no row below it took a seat of that group), and for the rows of one person
     in one group the payment and the debt of the upper row are written and a different payment or debt of a lower row is told by ``PERSON_DATA_DIFFERS`` «Оплата и долг взяты из строки N»; one warning of the file
     counts the rows «already in the group» that carry a payment or a debt (36.7);
 (ж) the person of a row in the database after the write = the person of the preview (``chosen`` of the row, its ``result``);
 (з) the races (43.1, 43.3): between the preview with all the answers and the write ONE thing changes - a lesson begins in a group of the file, the last seat of a group is taken, a group of the file is archived, a candidate is
     archived, a candidate is moved to another group.  A lesson and the seats are TEMPORARY: the token does not move, the write is not refused, every row of ANOTHER group has the outcome the preview showed and a row of the changed group
     is as it was or is skipped with the reason of ITS group; an archived group and a changed candidate give the same outcome or ``QUESTIONS_CHANGED`` with nothing written; never ``QUESTIONS_INVALID`` / ``QUESTIONS_PENDING``.
WHICH CHECKS ARE INDEPENDENT OF THE CODE (the expectation is made by the rules of the owner, not by the logic of the server): (а), (в), (г), (ж), (д2) and (з) - they count rows, memberships, consents, the equality of the preview and the
write, the database after a repeat, the outcome of the rows of the other groups.  WHICH ONES REPEAT ITS LOGIC (the oracle is a second writing of the same rule of the owner, so a wrong rule is in both): the default in (б) (the matching
of 36.1-36.2) and the kinds of the questions of a repeat in (д) (36.3).  After SPEC 43.1 the oracle knows no «hidden» row: a lesson or a full group does not take a row out of the list or out of the options of the rows below.
(и) the obstacle that is GONE (51.3, 49 (3)): between the preview with all the answers and the write the lesson of a group of the file ends / a seat of a full group is freed (a student of it is moved out by the route of the transfer).  The token does not move; if a row
     of that group needs an answer now (nobody answered it: it was folded as optional) the write is ``QUESTIONS_PENDING`` for the whole file, nothing is written, and only rows of THAT group and the rows they refer to are newly required; otherwise the write goes on, equals the preview made after the
     change, the rows of the other groups keep their outcome and the memberships grew by what the write says it enrolled.
(к) every preview, on every path: a row that WAITS for the row it refers to («Тот же, что строка N», its result says «Зависит от строки N») makes the end of the chain required while it has no answer (48.10); a referring row that its own group cannot take now waits for nothing
     (the reference is read when the obstacle is gone, 49 (3) - the rule (и)); an optional row without an answer is folded with a summary (48.10).
(л) the repeat WITH THE ANSWERS THE SCREEN KEEPS (55.3 а): after the write the same file is checked again with the answers of the person; the screen keeps an answer only for a row whose ``row_key`` is the same as on the list the answer was given on; the rest is
     answered «as in the centre»; the write with the fresh token creates NO second card of a row of the file (a card says its row by the class: the class of a row is its number, so one class is never on two cards) and adds a membership or a card only for a row
     that the first write skipped for a TEMPORARY obstacle (a full group, a lesson that goes on, a row that was locked).  The expectation is from the world of the scenario (the numbers of the rows, the cards and the memberships of the database), not from any function of the server.
A violation prints the whole scenario (rows, students of the centre, the answers).  The run is deterministic.  ``IDENTITY_SWEEP_REPORT_DIR=<folder>`` makes each part write its numbers and violations there (``part<n>.json``)."""
import json
import os
import random
import re
import time
from collections import defaultdict, namedtuple
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from src.models.auth import Group, GroupAttendance, MembershipOpeningBalance, Student, StudentAudit, StudentGroup
from tests.import_q_helpers import COUNT_FIELDS, pairs, send as _send
from tests.ops_helpers import build_d0, build_org, new_student
from tests.test_import_existing_group_pg import book, open_lesson

SEED = 20261213
SCENARIOS = int(os.environ.get("IDENTITY_SWEEP_SCENARIOS", "400"))      # the sample of the space (the space is far wider); at least 300 (28.5)
LEAVES_PER_SCENARIO = 14      # the walk of one scenario stops after so many complete paths (the options are tried in a shuffled order, so the first leaves are not the same variant)
MAX_DEPTH = 14
PERMUTED = int(os.environ.get("IDENTITY_SWEEP_PERMUTED", "36"))      # scenarios of the rule (е): every row answered in every way, in the order of the file and in the reverse order
PERMUTED_LEAVES = 120
PARTS = 12      # 51.5 / 55.12 / S-V2: the scenarios are split into eight parts (six: with the rule (м) of 62.4 one part was 706 s under the load; four: 585 s; the rule of the CI is 500 s) by the number of the scenario; each part is its own file (its own worker), the size of the sweep is the sum

NAMES = {"M": ("Саидов", "Азиз"), "L": ("Saidov", "Aziz"), "P": ("Саидов", "Азиз Рустамович"), "O": ("Рашидов", "Бахром"), "E": ("Семёнов", "Пётр"), "F": ("Семенов", "Петр"),
         "G": ("Соидов", "Азиз"), "R": ("Саидов", "Азиз Бахтиёрович"), "T": ("Рахимов", "Хасан"), "U": ("Рахимов", "Хусан"),
         "Y": ("Поляков", "Иван"), "Z": ("Polyakov", "Ivan"), "J": ("Saidov", "Azizjon"), "K": ("Saidov", "Aziz Rustam")}      # S-V6 (73.2): Y / Z - «ля» in the Cyrillic and in the Latin (an equal strict key, a spelling); J - a GUESS (the ending -жон on one side), K - a GUESS (an extra word after the name)
SOFT = {"M": "m", "L": "m", "G": "m", "P": "p", "R": "r", "O": "o", "E": "e", "F": "e", "T": "t", "U": "u", "Y": "y", "Z": "y", "J": "m", "K": "m"}      # the oracle (theory «похожие имена»): M and L are one name (Latin), G is the same name written otherwise (о = а), P / R are M + a patronymic (one side only: alike; two different ones: not alike),
# E and F differ by «ё» / «е» (written otherwise, never a confirmation), T and U are twins (Хасан / Хусан: NOT alike)
STRICT_WORDS = {"M": {"саидов", "азиз"}, "L": {"саидов", "азиз"}, "G": {"соидов", "азиз"}, "P": {"саидов", "азиз", "рустамович"}, "R": {"саидов", "азиз", "бахтиёрович"}, "O": {"рашидов", "бахром"}, "E": {"семёнов", "пётр"}, "F": {"семенов", "петр"},
                "T": {"рахимов", "хасан"}, "U": {"рахимов", "хусан"}, "Y": {"поляков", "иван"}, "Z": {"поляков", "иван"}, "J": {"саидов", "азизжон"}, "K": {"саидов", "азиз", "рустам"}}      # the words of the STRICT key (the oracle of the default by the extra words)
PHONES = {None: None, "P": "+998 90 777 88 99", "Q": "+998 91 000 00 01"}
SIMILAR_IN_GROUP = "Похожий ученик уже в группе; новых группа сейчас не принимает"      # the words of the server (theory §6): the row of a group that takes nobody now has a spelling-alike student in it
GROUPS = {"A": "7-Б", "B": "8-В", "C": "9-А"}      # C is full: 3 of 3 (the data set D0); a lesson is open in A in some scenarios
BY_NAME = {v: k for k, v in GROUPS.items()}
PHONES_BACK = {v: k for k, v in PHONES.items() if v is not None}
PHONE_SHOWN = {k: v for k, v in PHONES.items()}


M_TABLES = ("groups", "students", "student_groups", "student_group_periods", "student_audit", "group_audit", "student_payments", "student_writeoffs", "membership_opening_balances", "org_money_audit")      # 62.4 (2): the rows of these tables are counted before and after a refused write
RACE_KINDS = ("lesson", "seats", "group_archived", "candidate_archived", "candidate_moved")      # 43.3
TEMPORARY_CODES = ("GROUP_FULL", "LESSON_IN_PROGRESS", "ROW_LOCKED")      # the skips that are temporary: the obstacle may go (55.3 а)
GONE_KINDS = ("lesson", "seat")      # 51.3: the obstacle that goes between the preview and the write


def send(w, kind: str, data: bytes, decisions: Optional[Dict[str, Any]] = None, who: str = "admin"):
    """SPEC 62.1: the sweep is a person with a screen - EVERY answer it sends carries the ``key`` of the row it was given on (the helper of the other tests puts a key in for an answer that has none; here that would hide the very thing the rule (м) looks at)."""
    if decisions is not None:
        missing = sorted(r for r, a in decisions["answers"].items() if "key" not in a)
        assert not missing, f"the sweep sent answers of the rows {missing} without a key"
    return _send(w, kind, data, decisions, who)


def preview(w, data: bytes, decisions: Optional[Dict[str, Any]] = None, who: str = "admin") -> Dict[str, Any]:
    r = send(w, "preview", data, decisions, who)
    assert r.status_code == 200, r.text
    return r.json()


def send_transfer(w, student_id, to_group_id, from_group_id) -> int:
    """The transfer of a student to another group through the route of the product (a candidate moved by somebody else between the preview and the write)."""
    from tests.ops_helpers import client

    return client(w, "owner").post(f"/api/v1/auth/org/groups/{to_group_id}/students/{student_id}", params={"mode": "transfer"}, json={"from_group_id": str(from_group_id)}).status_code


# ------------------------------------------------------------------------------------------------------------------ the oracle (written from the rules of the owner, not from the code)
SECOND_SENTENCE = ". Платить будет за каждую группу"


def second_sentence_gone(was: Dict[str, Any], now: Optional[Dict[str, Any]], mates: List[int], skipped_now: set, others: List[int], in_other_group: bool) -> bool:
    """S-V8 (78) + REL-2 п.8: the sentence about the SECOND group of a row may legitimately be gone after a temporary obstacle (43.1) - and ONLY then.  The row says the same without it (``required`` and ``chosen`` are the same), and
    (1) the other row of the same person in the changed group (``mates``) is REALLY skipped now (``skipped_now``: the rows the preview after the change names) - a neighbour that is still written keeps the second group;
    (2) the person has NO other live group (``in_other_group``) and NO other written row (``others``: rows of the same person outside the changed group that are not skipped) - he would still be paying for every group, and the
    sentence must stay."""
    if now is None or not mates or in_other_group or any(q not in skipped_now for q in mates) or any(q not in skipped_now for q in others):
        return False
    return SECOND_SENTENCE in was["result"] and now["result"] == was["result"].replace(SECOND_SENTENCE, "") and (now["required"], now["chosen"]) == (was["required"], was["chosen"])


def strict_eq(a: str, b: str) -> bool:
    return a == b or {a, b} in ({"M", "L"}, {"Y", "Z"})      # M and L: no «ё», no «э», no leading «e»: equal strict keys; E and F are NOT


def related(a: str, pa: Optional[str], b: str, pb: Optional[str]) -> bool:
    """Two names are alike (a question, never a merge): one name written in another way, or a patronymic on one side only (the phone does not matter)."""
    if {a, b} == {"J", "K"}:      # a guess is read only against the plain reading of the other side: a guess with a guess is never a likeness (theory §4)
        return False
    return SOFT[a] == SOFT[b] or {SOFT[a], SOFT[b]} in ({"m", "p"}, {"m", "r"})


def is_guess(a: str, b: str) -> bool:
    """The pair is alike only by a GUESS (the ending -жон, an extra word): one of the two names is J / K and they are not the same name (S-V6)."""
    return a != b and related(a, None, b, None) and (a in "JK" or b in "JK")


def extra_only(a: str, b: str) -> bool:
    """The strict keys differ ONLY by extra words (20.8): one set holds the other, at least two common words, one or two extra."""
    small, big = sorted((STRICT_WORDS[a], STRICT_WORDS[b]), key=len)
    return len(small) >= 2 and small < big and len(big - small) <= 2


def confirms(a: str, pa: Optional[str], b: str, pb: Optional[str]) -> bool:
    """The only silent proof: the same strict key of the name and the same non-empty phone."""
    return pa is not None and pa == pb and strict_eq(a, b)


Stu = namedtuple("Stu", "id name phone groups arch")      # a student of the centre as the oracle sees him: the names of the space, the phone, the LIVE groups (letters), archived or not; the list is in the order of the cards


def compatible(name: str, phone: Optional[str], s: Stu) -> bool:
    """36.1 (а, б, в): the phones do not contradict (one side has none, or they are equal); the strict keys are equal, or the names differ only by extra words with an equal non-empty phone («ё» / «е» is NOT compatible);
    the row and the student are similar DIRECTLY."""
    if phone is not None and s.phone is not None and phone != s.phone:
        return False
    if not related(name, phone, s.name, s.phone):
        return False
    return strict_eq(name, s.name) or (phone is not None and phone == s.phone and extra_only(name, s.name))      # the DEFAULT: an equal strict key, or extra words with an equal phone; a name written otherwise is a question


class Facts:
    """What the oracle knows about the rows of the file against the students of the centre (the state AT THE START of an upload)."""

    def __init__(self, rows: List[Tuple[int, str, Optional[str], str]], studs: List[Stu]) -> None:
        self.rows, self.studs = rows, studs
        n, m = len(rows), len(studs)
        parent = list(range(n + m))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i, (_r, a, pa, _g) in enumerate(rows):
            for j in range(i + 1, n):
                if related(a, pa, rows[j][1], rows[j][2]):
                    parent[find(i)] = find(j)
            for j, s in enumerate(studs):
                if related(a, pa, s.name, s.phone):
                    parent[find(i)] = find(n + j)
        self.link = {rows[i][0]: find(i) for i in range(n)}
        self.slink = {s.id: find(n + j) for j, s in enumerate(studs)}
        self.sure: Dict[int, Optional[Stu]] = {}
        for r, a, pa, _g in rows:
            live = [s for s in studs if not s.arch and confirms(a, pa, s.name, s.phone)]
            dead = [s for s in studs if s.arch and confirms(a, pa, s.name, s.phone)]
            self.sure[r] = live[0] if len(live) == 1 else (None if live else (dead[0] if dead else None))
        self.overflow: set = set()      # the pairs (link, group) with more compatible rows than students: no default, every row asks
        self.pairs: Dict[Tuple[int, str], Dict[str, Any]] = {}
        self.default: Dict[int, Stu] = {}
        self.ncompat: Dict[int, int] = {}      # the number of the students the row is compatible with (36.1) in its pair
        for L in set(self.link.values()):
            for g in "ABC":
                self._pair(L, g)

    def mates(self, r: int) -> List[int]:
        _r, a, pa, _g = next(x for x in self.rows if x[0] == r)
        return [q for q, qa, qp, _qg in self.rows if confirms(a, pa, qa, qp)]

    def lead(self, r: int) -> int:
        """38.2 with 43.1: the row of the class of rule 2 that takes part in the matching is the FIRST one - a lesson or a full group is a temporary obstacle and changes nothing here (the sweep has no archived group)."""
        return min(self.mates(r) or [r])

    def first_in_group(self, r: int) -> int:
        """The rows of one class of rule 2 in ONE group are one row of that group (the first of them)."""
        grp = {q: g for q, _a, _p, g in self.rows}
        return min(m for m in (self.mates(r) or [r]) if grp[m] == grp[r])

    def other_group_row(self, r: int) -> bool:
        """38.1 (б): the link of the row holds a row in ANOTHER group (the same person by rule 2, or only a similar row)."""
        grp = {q: g for q, _a, _p, g in self.rows}
        return any(grp[q] != grp[r] for q in grp if q != r and self.link[q] == self.link[r])

    def _pair(self, L: int, g: str) -> None:
        rows = [x for x in self.rows if self.link[x[0]] == L and x[3] == g and self.sure[x[0]] is None and self.lead(x[0]) == x[0]]      # a repeat of a person is one row (rule 2: the first one leads)
        occupied = {self.sure[x[0]].id for x in self.rows if self.link[x[0]] == L and x[3] == g and self.sure[x[0]] is not None}
        pool = [s for s in self.studs if self.slink[s.id] == L and not s.arch and g in s.groups and s.id not in occupied]
        info = {"rows": [x[0] for x in rows], "pool": [s.id for s in pool]}
        self.pairs[(L, g)] = info
        if not rows or not pool:
            return
        compat = {x[0]: [s for s in pool if compatible(x[1], x[2], s)] for x in rows}
        self.ncompat.update({r: len(c) for r, c in compat.items()})
        if sum(1 for r in compat if compat[r]) > len(pool):      # more rows than students: NO default for any row of the pair
            self.overflow.add((L, g))
            return
        free = list(pool)
        got: Dict[int, Stu] = {}

        def take(r: int, name: str, phone: Optional[str], wanted) -> None:
            options = [s for s in free if s in compat[r] and wanted(s)]
            if options:
                best = sorted(options, key=lambda s: (not strict_eq(name, s.name), self.studs.index(s)))[0]
                got[r] = best
                free.remove(best)

        for r, a, pa, _g in rows:      # 1) an equal non-empty phone
            if pa is not None:
                take(r, a, pa, lambda s: s.phone == pa)
        for r, a, pa, _g in rows:      # 2) the rows that have a phone -> the students that have none
            if r not in got and pa is not None:
                take(r, a, pa, lambda s: s.phone is None)
        for r, a, pa, _g in rows:      # 3) the rows without a phone -> any that is left
            if r not in got and pa is None:
                take(r, a, pa, lambda s: True)
        for r, s in got.items():
            if len(compat[r]) > 1 and self.other_group_row(r):      # 38.1 (б)
                continue
            self.default[r] = s

    def chain_only(self, r: int) -> bool:
        """The row is joined to the students of its group only by a CHAIN of similar names (no student of the group is similar to it directly)."""
        _r, a, pa, g = next(x for x in self.rows if x[0] == r)
        L = self.link[r]
        inside = [s for s in self.studs if self.slink[s.id] == L and not s.arch and g in s.groups]
        return bool(inside) and not any(related(a, pa, s.name, s.phone) for s in inside)

    def kinds(self, r: int) -> List[str]:
        """The five kinds of 36.3 that make a question of this row right on a repeat (the kind 3, «not written the last time», is judged by the caller)."""
        _r, a, pa, g = next(x for x in self.rows if x[0] == r)
        L = self.link[r]
        sims = [s for s in self.studs if self.slink[s.id] == L and not s.arch and g in s.groups and compatible(a, pa, s)]      # the students of the group the row can be (the phones do not contradict)
        simil = [s for s in self.studs if self.slink[s.id] == L and not s.arch and g in s.groups and related(a, pa, s.name, s.phone)]
        out = []
        if simil and pa is not None and all(s.phone is not None and s.phone != pa for s in simil):
            out.append("1 phones differ")
        group_rows = [q for q, qa, qp, qg in self.rows if qg == g and self.link[q] == L and (q == r or related(a, pa, qa, qp)) and self.first_in_group(q) == q]
        if (L, g) in self.overflow or self.chain_only(r) or (sims and len(group_rows) > len(sims)):      # 36.3 (2) with 40.1: more rows than students (in the pair, or among the rows similar to this one and the students it can be - the ones that rule 1 took count too), or the row is like the students of the group only through another row
            out.append("2 more rows than students")
        if any(not strict_eq(a, s.name) for s in simil):
            out.append("4 written otherwise")
        candidates = [s for s in self.studs if self.slink[s.id] == L and not s.arch and compatible(a, pa, s)]      # 64: the candidates of the row are those of its LINK (the students of every group of the link), not of the group of the row alone
        if len(candidates) > 1 and self.other_group_row(r):
            out.append("5 two students and the person in another group")
        return out



class Scenario:
    def __init__(self, rows: List[Tuple[str, Optional[str], str]], centre: List[Tuple[str, Optional[str], str]], lesson: bool = False, seat: bool = False, money: bool = False, fresh: bool = False, lv: Tuple[int, ...] = (), flat: bool = False) -> None:
        self.rows, self.centre, self.lesson = rows, centre, lesson
        self.lv = tuple(lv)      # S-V6 (73.2): the CLASS of every card of the centre (the class of a row is its number 1..4: so a card of the class k is EQUAL to the row k, ±1 to its neighbours, far from the others); empty = all far (10)
        self.flat = flat      # S-V6: every row of the file has ONE class (5): the rows are then alike by the class and the button «Это одни и те же» may work; the cards of the rows are no more told by the class (the checks of the numbers of the cards by class are off for such a scenario)
        self.fresh = fresh      # S-V5 (а): the centre has NO groups: the sheet «Группы» of the file creates 7-Б and 8-В (rows only in A and B, nobody of the centre is in a group, no lesson, no seat, no payment)      # rows: (name, phone, group); centre: (name, phone, where) where in A / B / C / none / arch
        self.seat, self.money = seat, money      # seat: group B has ONE free seat (36.6); money: every row carries its own «paid until» and the file is read by the owner (36.6, 36.7)

    def row_level(self, row: int) -> int:
        """The class of the row of the file number ``row`` (2..): its number less one, or 5 in a flat scenario."""
        return 5 if self.flat else row - 1

    def card_level(self, i: int) -> int:
        return self.lv[i] if i < len(self.lv) else 10

    def sig(self) -> Tuple:
        return (tuple(self.rows), tuple(self.centre), self.lesson, self.seat, self.money, self.fresh, self.lv, self.flat)

    def paid(self, i: int) -> date:
        return date(2026, 10, 25) + timedelta(days=i)      # the payment of the row i (0-based): every row has its own

    def dump(self) -> str:
        rows = "; ".join(f"стр.{i + 2}: {NAMES[n][0]} {NAMES[n][1]} · тел {p or '-'} · {GROUPS[g]}" for i, (n, p, g) in enumerate(self.rows))
        centre = "; ".join(f"{NAMES[n][0]} {NAMES[n][1]} · тел {p or '-'} · {GROUPS.get(wh, 'без группы' if wh == 'none' else 'в архиве')}" for n, p, wh in self.centre) or "никого"
        return f"файл [{rows}]; в центре [{centre}]{'; в 7-Б идёт урок' if self.lesson else ''}{'; в 8-В одно свободное место' if self.seat else ''}{'; в строках оплата' if self.money else ''}{'; групп в центре нет, лист «Группы» создаёт 7-Б и 8-В' if self.fresh else ''}{'; классы карточек ' + ', '.join(str(x) for x in self.lv) if self.lv else ''}{'; у всех строк класс 5' if self.flat else ''}"

    def reversed(self) -> "Scenario":
        return Scenario(list(reversed(self.rows)), list(self.centre), self.lesson, self.seat, self.money, self.fresh, self.lv, self.flat)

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
        Scenario([("M", "P", "B"), ("M", "P", "A")], [("M", "P", "none")]),      # a student of the centre without groups in two groups of the file: no question (36.5)
        Scenario([("M", None, "B"), ("M", None, "A")], [("M", None, "none")]),      # the same without the phone: each row asks who he is, then both groups are given
        Scenario([("M", None, "A"), ("M", None, "A"), ("M", None, "A")], [("M", None, "A"), ("M", None, "A")]),      # 3 rows, 2 students: no default for any row (36.1)
        Scenario([("M", None, "A"), ("M", None, "A")], [("M", None, "A"), ("M", None, "A")]),      # 2 rows, 2 students: both defaults, each row its own student
        Scenario([("M", "P", "A"), ("M", "P", "B")], [("M", None, "A"), ("M", None, "A")]),      # THE CRITICAL CASE through rule 2: two students without phone in A, the same person in A and B
        Scenario([("M", None, "A"), ("M", None, "B")], [("M", None, "A"), ("M", None, "A")]),      # THE CRITICAL CASE through «строка N»: the row of B must not inherit the default of the row of A
        Scenario([("M", "P", "A"), ("M", "P", "B")], [("M", None, "A"), ("M", None, "B")]),      # two students without phone, one in each group, the same person in both groups of the file
        Scenario([("E", "P", "A")], [("F", "P", "A")]),      # «ё» / «е» with one phone in the group: a question, never a default
        Scenario([("E", None, "A"), ("F", "P", "A")], [("F", "P", "A"), ("E", None, "A")]),
        Scenario([("M", None, "A"), ("O", None, "A")], [("M", None, "none")]),      # a student without groups, one row of his and a stranger
        Scenario([("M", None, "A"), ("M", None, "B")], [("M", None, "A")]),      # the default of row 2 is switched to «Новый», row 3 of the same child in B refers to row 2: ONE new card, not two (38.1 (а))
        Scenario([("M", None, "A"), ("M", None, "B"), ("M", None, "A")], [("M", None, "A"), ("M", None, "B")]),
        Scenario([("M", "P", "A"), ("M", "P", "B")], [("M", None, "A")]),      # a row of the class of rule 2 inherits the default of the first row of the class: ONE compatible student (38.1 (в))
        Scenario([("M", None, "B"), ("M", None, "B")], [], seat=True),      # ONE seat for two rows (36.6): the upper row gets it
        Scenario([("M", "P", "B"), ("O", None, "B")], [], seat=True),
        Scenario([("M", "P", "A"), ("M", "P", "A")], [], money=True),      # a repeat of a person with different payments (36.6): the upper row is written, the warning names it
        Scenario([("M", "P", "A"), ("M", "P", "B"), ("M", "P", "A")], [], money=True),
        Scenario([("M", "P", "A"), ("M", "P", "A")], [("M", "P", "A")], money=True),      # already in the group with a payment in the file (36.7): one line for the file
        Scenario([("M", None, "A"), ("M", None, "A")], [("M", None, "A")], money=True),
    ]
    # theory «похожие имена»: the pairs of writings, the patronymic, the twins; and twelve scenarios (twelve places in a row: one for every part) where the answer «Новый» of a row of a FULL group survives the write
    # (the row is skipped for the temporary obstacle, its key does not move: the rule (л) keeps the answer - the counter «л_kept_new» of every part is not zero)
    fixed += [
        Scenario([("G", None, "A")], [("M", None, "none")]), Scenario([("P", None, "A")], [("M", None, "A")]), Scenario([("M", "P", "A"), ("R", "P", "A")], [("P", "P", "A")]),
        Scenario([("T", "P", "A"), ("U", "P", "A")], [("T", "P", "none")]), Scenario([("L", None, "A"), ("G", None, "B")], []), Scenario([("R", None, "A")], [("P", "Q", "none"), ("M", None, "A")]),
    ]
    for name in ("M", "L", "P", "G", "R", "O", "T", "U", "E", "F", "M", "L"):
        fixed.append(Scenario([(name, None, "C"), ("O", None, "A")], [(name, None, "C")]))      # the card of the same name is already in the FULL group C: the default is «he» (already there); the person says «Новый», row 2 is skipped for no seats and nothing else is written, so its key stays - the repeat keeps the answer
    fixed += [Scenario(rows, centre, fresh=True) for rows, centre in (      # S-V5 (а): twelve scenarios (one for every part) where the file CREATES its groups
        ([("M", None, "A"), ("M", None, "B")], []), ([("M", "P", "A"), ("L", "P", "B")], []), ([("M", None, "A"), ("G", None, "B")], [("M", None, "none")]), ([("P", None, "A")], [("M", "P", "arch")]),
        ([("T", "P", "A"), ("U", "P", "B")], []), ([("E", None, "A"), ("F", None, "A"), ("E", None, "B")], []), ([("M", "P", "A"), ("O", None, "A"), ("M", "P", "B")], []), ([("M", None, "A")], [("M", None, "none"), ("M", None, "none")]),
        ([("R", "Q", "A"), ("P", "Q", "B")], [("M", "Q", "none")]), ([("L", "P", "A"), ("M", "P", "A")], []), ([("G", None, "B"), ("M", None, "B"), ("L", None, "A")], [("M", None, "none")]), ([("M", None, "A"), ("M", None, "A"), ("M", None, "B")], []))]
    fixed += [Scenario(rows, centre, lv=lv, flat=flat) for rows, centre, lv, flat in (      # S-V6 (73.2): twelve scenarios (one for every part): «ля», the guesses, the cards of an EQUAL / ±1 / far class and the rows of one class - the mass buttons are pressed on them
        ([("Z", None, "A")], [("Y", None, "none")], (1,), False), ([("Z", "P", "A")], [("Y", "P", "B")], (1,), False), ([("Z", None, "A"), ("Z", None, "B")], [("Y", None, "none")], (5,), True),
        ([("J", None, "A")], [("M", None, "none")], (1,), False), ([("K", None, "A")], [("M", None, "none")], (2,), False), ([("K", "P", "A")], [("M", "P", "A")], (1,), False),
        ([("J", "P", "A"), ("K", "P", "A")], [("M", "P", "none")], (1,), False), ([("Z", None, "A"), ("Y", None, "B")], [], (), True), ([("Z", None, "C"), ("O", None, "A")], [("Y", None, "C")], (1,), False),
        ([("J", None, "C"), ("O", None, "A")], [("M", None, "C")], (1,), False), ([("Z", None, "A"), ("Z", None, "B")], [("Y", None, "A")], (4,), True), ([("Y", "P", "A"), ("Z", None, "B")], [("Y", None, "none"), ("Z", "Q", "none")], (2, 6), True))]
    pairs_of_names = (("Z", "Y"), ("L", "M"), ("G", "M"), ("P", "M"), ("R", "M"), ("Y", "Z"), ("M", "L"), ("M", "G"), ("M", "P"), ("L", "G"), ("Z", "Y"), ("L", "P"))
    fixed += [Scenario([(a, None, "A")], [(b, None, "none")], lv=((5, 4, 6)[i % 3],), flat=True) for i, (a, b) in enumerate(pairs_of_names)]      # S-V6: twelve (one for every part): a row and a card written in another way, the row of the class 5 and the card of the class 5 / 4 / 6: «Это они» takes the row
    fixed += [Scenario([(a, None, "A"), (b, None, "B")], [], flat=True) for a, b in pairs_of_names]      # S-V6: twelve (one for every part): the same child written in two ways in two groups of the file, the same class: «Это одни и те же»
    fixed += [Scenario([("M", "P", "A"), ("G", None, "A")], [("M", "P", "none")], lv=(1,)),      # S-V6: a row CONFIRMED by the phone and a row written otherwise in one group: the button never puts the second on the card of the first (theory §5 (в))
              Scenario([("G", None, "A")], [("M", None, "none"), ("M", None, "arch")], lv=(5, 5), flat=True)]      # S-V6: the row is alike to a live card AND to an archived one: no button (theory §5 (в))
    poly, said = (("Z", "Y"), ("Y", "Z")), (("L", "M"), ("G", "M"), ("M", "L"), ("P", "M"))      # (the name of a row, the name of the card it is alike to): two DIFFERENT children
    fixed += [Scenario([(poly[i % 2][0], None, "A"), (said[i % 4][0], None, "A")] if i < 6 else [(said[i % 4][0], None, "A"), (poly[i % 2][0], None, "A")], [(poly[i % 2][1], None, "none"), (said[i % 4][1], None, "none")], lv=(1, 2) if i < 6 else (2, 1))
              for i in range(12)]      # S-V7 (76.5): TWO rows, each alike to ITS OWN card of an equal class: «Это они» may carry both; the person has answered one of them by hand: the button never carries it (rule (г) of §5)
    fixed += [Scenario([(said[i % 4][0], None, "A"), (said[i % 4][0], "Q", "B")] if i < 6 else [(said[i % 4][0], "Q", "A"), (said[i % 4][0], None, "B")], [(said[i % 4][1], "P", "none")], lv=(5,), flat=True)
              for i in range(12)]      # S-V7 (76.5): the child in two groups of the file, one row with the phone Q, the card with the phone P (§5 (б), (в), 73.4): the row without a phone is NOT one child with the other, the button takes neither
    for sc in fixed:
        seen.add(sc.sig())
        out.append(sc)
    while len(out) < count:
        n = rng.choices([1, 2, 3, 4], weights=[8, 32, 32, 28])[0]
        rows = [(rng.choices(["M", "P", "L", "O", "E", "F", "G", "R", "T", "U"], weights=[5, 3, 2, 1, 1, 1, 2, 1, 1, 1])[0], rng.choice([None, "P", "Q"]), rng.choices(["A", "B", "C"], weights=[5, 5, 1])[0]) for _ in range(n)]
        names = [r[0] for r in rows]
        pool = ["M", "M", "L", "G"] + (["E", "F"] if "E" in names or "F" in names else []) + (["T", "U"] if "T" in names or "U" in names else []) + (["P", "R"] if "P" in names or "R" in names else [])
        centre = [(rng.choice(pool), rng.choice([None, "P", "Q"]), rng.choices(["A", "B", "C", "none", "arch"], weights=[4, 4, 1, 2, 2])[0]) for _ in range(rng.choice([0, 1, 1, 2]))]
        rows = [(random.Random(f"{SEED}:g:{len(out)}:{i}").choice("JK") if nm in "ML" and random.Random(f"{SEED}:gp:{len(out)}:{i}").random() < 0.15 else nm, ph, g) for i, (nm, ph, g) in enumerate(rows)]      # S-V6: some rows are written with a GUESS (-жон, an extra word); the keyed generators leave the draws of the others as they were
        if rng.random() < 0.06:      # the file creates its groups (S-V5 (а))
            rows = [(nm, ph, "A" if g == "C" else g) for nm, ph, g in rows]
            centre = [(nm, ph, "arch" if wh == "arch" else "none") for nm, ph, wh in centre]
            sc = Scenario(rows, centre, fresh=True)
        else:
            sc = Scenario(rows, centre, lesson=rng.random() < 0.12, seat=rng.random() < 0.08, money=rng.random() < 0.15)
        sc.flat = random.Random(f"{SEED}:flat:{len(out)}").random() < 0.3      # S-V6: a third of the scenarios have rows of ONE class
        sc.lv = tuple(random.Random(f"{SEED}:lv:{len(out)}:{i}").choice((10, 10, 5, 4, 6) if sc.flat else (10, 10, 1, 2, 3, 4)) for i in range(len(centre)))      # S-V6: far, or equal / ±1 to some row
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


class _Crash(BaseException):
    """The process dies in the middle of a write: no ``except Exception`` of the product catches it."""


class Walker:
    """What the person does: puts the answers of the rows in ``decisions`` and repeats the preview.  ``todo(body)`` = the next thing to answer (a required row, or - in the mode ``all`` - every row in every way)."""

    def __init__(self, w, data: bytes, report) -> None:
        self.w, self.data, self.report = w, data, report
        self.uploader = "admin"      # the one who uploads: the owner when the rows carry money (only he reads the payment and the debt of a file)
        self.stats: Dict[str, int] = defaultdict(int)
        self.bulk_seen: set = set()      # 41.2: the kinds of the actions of the second step already walked in this scenario

    def prev(self, decisions: Dict[str, Any]) -> Dict[str, Any]:
        self.stats["previews"] += 1
        body = preview(self.w, self.data, decisions, self.uploader)
        self.check_references(body, decisions)
        return body

    def check_references(self, body: Dict[str, Any], decisions: Dict[str, Any]) -> None:
        """(к) 48.10 on EVERY preview: the row an answer refers to and that has no answer is required; an optional row without an answer is folded (it has a summary, it is not asked)."""
        shown = {e["row"]: e for e in body["review"]}
        for e in body["review"]:
            if e["result"].startswith("Зависит от"):      # the row WAITS for the row it refers to (a referring row that its own group cannot take now waits for nothing: the reference is read when the obstacle is gone, 49 (3))
                end = e
                while (end["chosen"] or "").startswith("row:") and int(end["chosen"][4:]) in shown:
                    end = shown[int(end["chosen"][4:])]
                if end["chosen"] is None and not end["required"]:
                    self.report("к", f"row {e['row']} waits for row {end['row']} that has no answer and is not required", [])
            if e["view"] == "compare" and e["chosen"] is None and not e["required"] and not e["summary"]:
                self.report("к", f"row {e['row']} is optional without an answer and has no summary to fold by", [])

    @staticmethod
    def todo(body: Dict[str, Any], decisions: Dict[str, Any], mode: str) -> Optional[Tuple[Dict[str, Any], str]]:
        """``(row, part)``: ``who`` or ``second`` of the first row that waits (mode ``req``: required rows only; ``all``: every row, every part, once)."""
        for e in body["review"]:
            given = decisions["answers"].get(str(e["row"]), {})
            if mode == "req":
                if not e["required"]:
                    continue
                if e["chosen"] is None and not e["options"] and e["second"] is not None:      # the row is the same person as an earlier row of the file: nobody to choose, only the consent to the second group
                    return e, "second"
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
    def put(decisions: Dict[str, Any], row: int, part: str, key: str, row_key: str) -> Dict[str, Any]:
        """The answer of a row with the ``row_key`` of the row on the list the person answered on (SPEC 61.1: the key stays with the answer and is not rewritten when the list is made again)."""
        answers = {k: dict(v) for k, v in decisions["answers"].items()}
        given = answers.setdefault(str(row), {})
        given["who" if part == "who" else "second_group"] = key
        given.setdefault("key", row_key)
        return {**decisions, "answers": answers}

    def walk(self, decisions: Dict[str, Any], path: List[Tuple[int, str, str]], out: List[List[Tuple[int, str, str]]], rng: random.Random, mode: str, cap: int) -> None:
        if len(out) >= cap:
            return
        body = self.prev(decisions)
        if body["dropped_rows"]:      # 69.2: the world is NOT changed between the previews of the walk, every answer carries the key it was given on: the server names NO row as stale - a stale row here is a key that moved by an answer of the person
            self.report("м", f"dropped_rows {body['dropped_rows']} in a world that did not change: a key moved by an answer of the person (the walk stops here)", path)
            return
        decisions = {**decisions, "plan_token": body["plan_token"]}
        step = self.todo(body, decisions, mode)
        if step is None:
            if any((i["code"] or "").startswith("QUESTIONS_") for i in body["issues"]) or any(e["required"] for e in body["review"]):
                self.report("г", f"the preview with all the answers given still has a required row: {[e['row'] for e in body['review'] if e['required']]}", path)
            else:
                out.append(path)
            return
        if len(path) >= MAX_DEPTH:
            self.report("г", "the rows never settle: an option that was offered does not answer its row", path)
            return
        if mode == "req":
            self.bulk_branches(body, decisions, path, out, rng, mode)
        e, part = step
        options = self.choices(e, part)
        rng.shuffle(options)
        for label, key in options:
            self.walk(self.put(decisions, e["row"], part, key, e["row_key"]), path + [(e["row"], part, label)], out, rng, mode, cap)

    def bulk_branches(self, body: Dict[str, Any], decisions: Dict[str, Any], path, out, rng, mode: str) -> None:
        """41.2: the actions of the SECOND step («Добавить всех N» / «Не добавлять никого») are pressed once of each kind in a scenario.  The map has to hold only rows with «Это он» chosen and the consent not given, the consent has to be
        for the student of the SAME row (в), the rows have to take it with no «Ответ ... не подходит» (г), the token does not move; then the walk goes on from there to one complete path (replayed and written by the ordinary checks)."""
        for situation in body["situations"]:
            for action in situation["actions"]:
                kind = "add" if action["label"].startswith("Добавить всех") else "skip" if action["label"] == "Не добавлять никого" else None
                if kind is None or "у кого выбрано" not in action["scope_text"] or kind in self.bulk_seen:
                    continue
                self.bulk_seen.add(kind)
                review = {e["row"]: e for e in body["review"]}
                steps, answers = [], {k: dict(v) for k, v in decisions["answers"].items()}
                if action["scope_text"] != f"Для {len(action['answers'])}, у кого выбрано «Это он»:":
                    self.report("г", f"the scope of «{action['label']}» does not count its map: «{action['scope_text']}» for {len(action['answers'])} rows", path)
                for row, a in action["answers"].items():
                    e = review[int(row)]
                    given = decisions["answers"].get(row, {})
                    if not (e["chosen"] or "").startswith("student:") or e["second"] is None or e["second"]["chosen"] is not None or given.get("second_group"):
                        self.report("г", f"the action «{action['label']}» holds row {row} that has no chosen student or has the consent already (chosen {e['chosen']})", path)
                    if a.get("who") != e["chosen"]:
                        self.report("в", f"the action «{action['label']}»: row {row} keeps «{a.get('who')}», the row holds «{e['chosen']}»", path)
                    if kind == "add" and a.get("second_group") != "add:" + (a.get("who") or "").split(":")[-1]:
                        self.report("в", f"the action «{action['label']}»: the consent of row {row} «{a.get('second_group')}» is not for the student of the row «{a.get('who')}»", path)
                    if kind == "skip" and a.get("second_group") != "skip":
                        self.report("г", f"the action «{action['label']}»: row {row} has «{a.get('second_group')}»", path)
                    answers.setdefault(row, {}).update({k: v for k, v in a.items() if v is not None})
                    if e["chosen_by"] != "default" and not given.get("who"):
                        steps.append((int(row), "who", option_label(e, a["who"])))
                    steps.append((int(row), "second", kind))
                after = self.prev({**decisions, "answers": answers})
                if after["plan_token"] != body["plan_token"]:
                    self.report("г", f"the token moved after the answers of «{action['label']}»", path)
                for row, a in action["answers"].items():
                    e = next((x for x in after["review"] if x["row"] == int(row)), None)
                    if e is None or e["chosen"] != a["who"] or e["second"] is None or e["second"]["chosen"] != a["second_group"] or e["result"].startswith("Ответ на строку"):
                        self.report("г", f"the action «{action['label']}»: row {row} did not take its answer (chosen {e and e['chosen']}, second {e and e['second'] and e['second']['chosen']})", path)
                self.walk({**decisions, "answers": answers}, path + steps, out, rng, mode, len(out) + 1)

    def replay(self, path: List[Tuple[int, str, str]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        decisions: Dict[str, Any] = {"plan_token": "", "answers": {}}
        for row, part, label in path:
            body = self.prev(decisions)
            decisions["plan_token"] = body["plan_token"]
            e = next(x for x in body["review"] if x["row"] == row)
            key = label_key(e, label) if part == "who" else next(o["key"] for o in e["second"]["options"] if o["key"].split(":")[0] == label)
            decisions = self.put(decisions, row, part, key, e["row_key"])
        body = self.prev(decisions)
        decisions["plan_token"] = body["plan_token"]
        return decisions, body


# ------------------------------------------------------------------------------------------------------------------ the world of a scenario
class World(Walker):
    """One world of a scenario.  The walk only PREVIEWS (a preview writes nothing); every complete path is then REPLAYED in a world of its own by the LABELS of the answers."""

    def __init__(self, db: Session, sc: Scenario, salt: str, violations: List[Dict[str, Any]], stats: Dict[str, int]) -> None:
        self.db, self.sc, self.violations = db, sc, violations
        w = build_org(db, salt) if sc.fresh else build_d0(db, salt, with_history=False)
        self.reported: set = set()
        super().__init__(w, b"", self.report)
        self.stats = stats
        self.uploader = "owner" if sc.money else "admin"
        for i, (name, phone, where) in enumerate(sc.centre):
            last, first = NAMES[name]
            group = None if sc.fresh else {"A": w.G2, "B": w.G3, "C": w.G1}.get(where)
            s = new_student(db, w.org, w.ids, f"c{i}", last, first, group, phone=PHONES[phone], class_level=sc.card_level(i), status="archived" if where == "arch" else "active")
            s.created_at = datetime(2026, 9, 1, 3, i)
        db.commit()
        if sc.lesson and not sc.fresh:
            open_lesson(w, w.G2)
        if sc.seat and not sc.fresh:      # 36.6: ONE free seat in 8-В
            taken = db.query(StudentGroup).filter(StudentGroup.group_id == w.G3.id, StudentGroup.is_active.is_(True)).count()
            w.G3.max_students = taken + 1
            db.commit()
        self.facts0 = Facts([(i + 2, n, p, g) for i, (n, p, g) in enumerate(sc.rows)],
                            [Stu(str(w.ids(f"c{i}")), name, phone, {where} if where in GROUPS else set(), where == "arch") for i, (name, phone, where) in enumerate(sc.centre)])      # the state at the start of the upload, for the oracle of the default
        self.data = book([["7-Б", 9, None, 30], ["8-В", 8, None, 30]] if sc.fresh else [], [[NAMES[n][0], NAMES[n][1], sc.row_level(i + 2) if sc.flat else i + 1, PHONES[p], GROUPS[g], None, sc.paid(i) if sc.money else None] for i, (n, p, g) in enumerate(sc.rows)])      # the class of a row is its number: a new card says which row made it
        self.rng = random.Random(f"{SEED}:{salt}")
        self.probes = 0
        self.centre_ids = {w.ids(f"c{i}") for i in range(len(sc.centre))}      # the cards of the centre are told from the cards of the rows by the id (a card of the centre may have any class, S-V6)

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
        """``row -> ("S", index of the student of the centre) | ("N", the row that names the new student) | None`` (None: two live students of the name and phone and the class is not answered yet): from ``chosen`` of the review, else from the rules 1-3."""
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
            elif len(live) >= 2:      # two live students of one name and phone: the person of the first row of the class is asked; the rows of the class below follow it (rule 2)
                mates = [q for q, qn, qp, qg in rows if q < r and confirms(nm, ph, qn, qp)]
                out[r] = out.get(mates[0]) if mates else None
            else:
                mates = [q for q, qn, qp, qg in rows if q < r and confirms(nm, ph, qn, qp)]      # the class is led by its first row (43.1: a lesson or a full group hides nobody)
                out[r] = out.get(mates[0]) if mates else ("N", r)
        return out

    def silent_new_ok(self, row: int) -> bool:
        """A NEW student without an answer is right only when no student of the centre and no earlier row is in the link of the row (43.1: a lesson or a full group hides no row)."""
        sc = self.sc
        comp = sc.links()
        i, n = row - 2, len(sc.rows)
        same = [j for j in range(n + len(sc.centre)) if j != i and comp[j] == comp[i]]
        for j in same:
            if j >= n:
                return False
            if j < i and not confirms(sc.rows[i][0], sc.rows[i][1], sc.rows[j][0], sc.rows[j][1]):
                return False
        return True

    # ---------------------------------------------------------------------------------------------------------- the rules
    def check(self, decisions: Dict[str, Any], pv: Dict[str, Any], path) -> None:
        sc, n = self.sc, len(self.sc.rows)
        persons = self.persons(pv)
        self.probe_buttons(decisions, path)
        before = self.snapshot()
        cm = send(self.w, "commit", self.data, decisions, self.uploader).json()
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
        new_people = {p for r, p in persons.items() if p is not None and p[0] == "N" and r not in set(skipped_rows)}      # 76.4: the EXPECTATION is the persons of the oracle, not the answer of the server
        if len(new_ids) != len(new_people):
            self.report("а", f"the persons of the rows say {len(new_people)} new students ({sorted(new_people)}), the database has {len(new_ids)} new cards", path)
        self.check_defaults(pv, decisions["answers"], self.facts0, "б", path)
        self.check_similar_gate(cm, decisions, path)
        self.who(decisions, pv, cm, persons, before, after, new_ids, path)
        self.seats_and_money(cm, persons, after, new_ids, path)
        self.again(cm, decisions, path, pv)

    def check_similar_gate(self, cm: Dict[str, Any], decisions: Dict[str, Any], path) -> None:
        """S-V7 (76.5), theory §6: a row that the group does not take now (no seats, a lesson) says «Похожий ученик уже в группе» ONLY when the person has NOT answered it (an answer «Новый» is the plain «no seats») and a live student of that group is alike to it by a SPELLING (not a guess) and his phone does not contradict;
        else it is the plain «no seats» / «lesson».  The expectation is from the world of the scenario (the names, the phones, the groups of the cards), not from the server."""
        for item in cm["skipped"]:
            if item["code"] not in ("GROUP_FULL", "LESSON_IN_PROGRESS"):
                continue
            name, phone, group = self.sc.rows[item["row"] - 2]
            want = not decisions["answers"].get(str(item["row"]), {}).get("who") and any(wh == group and related(name, phone, cn, cp) and not is_guess(name, cn) and not (phone and cp and phone != cp) for cn, cp, wh in self.sc.centre)
            if (item["message"] == SIMILAR_IN_GROUP) != want:
                self.report("б", f"row {item['row']} is skipped «{item['code']}» with «{item['message']}»: a similar student by a spelling is {'' if want else 'NOT '}in the group", path)
            self.stats["б_gate_similar" if want else "б_gate_plain"] += 1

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
        want_sets = sorted(tuple(sorted(groups)) for groups in new_groups.values())      # 76.4: the groups of the new cards = the groups of the new persons (no class needed: it holds in the scenarios of ONE class too)
        got_sets = sorted(tuple(sorted(after[k][2])) for k in new_ids)
        if want_sets != got_sets:
            self.report("ж", f"the groups of the new cards {got_sets} are not the groups of the new persons {want_sets}", path)
        for person, groups in new_groups.items():      # a new person: ONE card of all his enrolled groups, made by his first enrolled row
            rows_of = [i + 2 for i in range(n) if persons.get(i + 2) == person and i + 2 not in skipped]
            card = card_of.get(min(rows_of) - 1)
            if self.sc.flat:
                continue      # the rows have one class: the card does not say its row (the number of the new cards is checked above)
            if card is None or set(after[card][2]) != groups:
                self.report("ж", f"the new person of rows {rows_of} has to be ONE card of {sorted(groups)}; the card of its first row holds {sorted(after[card][2]) if card else 'nothing'}", path)
        for k, groups in gained.items():      # (в) the second group only with an explicit consent for THIS student
            if groups and before[k][2]:
                if not any(a.get("second_group") == f"add:{k}" for a in decisions["answers"].values()):
                    self.report("в", f"a student of the centre who was in {sorted(before[k][2]) or 'no group'} gained {sorted(groups)} and the answers hold no «add:» of his own", path)

    def check_defaults(self, body: Dict[str, Any], answers: Dict[str, Any], facts: Facts, rule: str, path) -> None:
        """36.1-36.2: the rows with ``chosen_by == default`` are EXACTLY those the oracle matches (to the very student it names); no row is offered as «Тот же, что строка N» when it holds a default."""
        review = {e["row"]: e for e in body["review"]}
        want = {r: str(s.id) for r, s in facts.default.items()}
        for r, sid in sorted(want.items()):
            e = review.get(r)
            if answers.get(str(r), {}).get("who"):
                continue
            if e is None or e["chosen_by"] != "default":
                self.report(rule, f"row {r}: the oracle of 36.1 matches it to a student already in the group and the server {'does not list the row' if e is None else 'does not give the default'} (chosen_by {e and e['chosen_by']})", path)
            elif e["chosen"] != f"student:{sid}":
                self.report(rule, f"row {r}: the default is {e['chosen']}, the oracle of 36.1 says student:{sid}", path)
        for r, e in sorted(review.items()):
            if e["chosen_by"] == "default" and r not in want:
                self.report(rule, f"row {r} got the default «{e['chosen']}» but the matching of 36.1-36.2 gives it none", path)
            for o in e["options"]:      # 38.1 (а): a row with a default is offered only when it has exactly ONE compatible student, and the label names him
                if o["key"].startswith("row:"):
                    n = int(o["key"][4:])
                    if (n in want or (review.get(n) or {}).get("chosen_by") == "default") and (facts.ncompat.get(n) != 1 or not o["label"].startswith(f"Тот же, что строка\u00a0{n} — сейчас: ")):
                        self.report("б", f"row {r} is offered «{o['label']}» but row {n} holds a default with {facts.ncompat.get(n)} compatible students (38.1 (а))", path)
            if e["view"] == "compare":
                for n in sorted(want):
                    if n < r and facts.ncompat.get(n) == 1 and facts.link[n] == facts.link[r] and not any(o["key"] == f"row:{n}" for o in e["options"]):
                        self.report("б", f"row {r} is not offered «Тот же, что строка {n}» though row {n} holds a default with ONE compatible student (38.1 (а))", path)

    def state(self) -> List[Stu]:
        """The students of the database in the order of their cards, as the oracle sees them (a card of a name that is not of the space is not in the list)."""
        self.db.expire_all()
        by_key = {v: k for k, v in NAMES.items()}
        out = []
        for st in self.db.query(Student).filter(Student.org_id == self.w.org.id).order_by(Student.created_at, Student.id).all():
            key = by_key.get((st.last_name, st.first_name))
            if key is None:
                continue
            groups = {BY_NAME[g] for (g,) in self.db.query(Group.name).join(StudentGroup, StudentGroup.group_id == Group.id).filter(StudentGroup.student_id == st.id, StudentGroup.is_active.is_(True)).all()}
            out.append(Stu(str(st.id), key, PHONES_BACK.get(st.student_phone), groups, st.status == "archived"))
        return out

    def totals(self) -> Tuple[Any, ...]:
        """Everything a repeat must leave as it was (36.4): the students with their groups, every membership ever made, the journal of the cards."""
        self.db.expire_all()
        return (self.snapshot(), self.db.query(StudentGroup).join(Group, Group.id == StudentGroup.group_id).filter(Group.org_id == self.w.org.id).count(),
                self.db.query(StudentAudit).filter(StudentAudit.org_id == self.w.org.id).count())

    def seats_and_money(self, cm: Dict[str, Any], persons, after, new_ids, path) -> None:
        """36.6: the upper row is the main one - the last free seat, the payment and the debt of a person's rows in one group; 36.7: one line for the rows «already in the group» that carry a payment or a debt."""
        sc, n = self.sc, len(self.sc.rows)
        skipped = {s["row"]: s["code"] for s in cm["skipped"]}
        for r, code in skipped.items():
            if code == "GROUP_FULL" and sc.rows[r - 2][2] == "B":
                for q in range(r + 1, n + 2):
                    if sc.rows[q - 2][2] == "B" and q not in skipped:
                        self.report("е", f"row {r} is «no seats» in 8-В while the lower row {q} got a seat of the same group (the last free seat goes to the upper row)", path)
        if not sc.money:
            return
        issues = [i for i in cm["issues"] if i["code"] == "PERSON_DATA_DIFFERS" and i["message"].startswith("Оплата и долг")]
        card_of = {after[k][0]: k for k in new_ids}
        for d, code in skipped.items():
            if code != "DUPLICATE_IN_FILE" or persons.get(d) is None or persons[d][0] != "N":
                continue
            twin = [q for q in range(2, d) if persons.get(q) == persons[d] and sc.rows[q - 2][2] == sc.rows[d - 2][2]]
            if not twin or min(twin) in skipped:
                continue
            f = min(twin)
            told = [i for i in issues if i["row"] == d]
            if [i["message"] for i in told] != [f"Оплата и долг взяты из строки\u00a0{f}"]:
                self.report("е", f"row {d} repeats row {f} (one person, one group) with another payment: the warning has to be «Оплата и долг взяты из строки\u00a0{f}» (a no-break space, 48.11), the write says {[i['message'] for i in told]}", path)
            card = card_of.get(f - 1)
            if card is None:
                continue
            paid = {o.paid_until for o in self.db.query(MembershipOpeningBalance).join(StudentGroup, StudentGroup.id == MembershipOpeningBalance.membership_id)
                    .filter(StudentGroup.student_id == card, StudentGroup.group_id == {"A": self.w.G2, "B": self.w.G3, "C": self.w.G1}[sc.rows[f - 2][2]].id, MembershipOpeningBalance.voided_at.is_(None)).all()}
            if paid != {sc.paid(f - 2)}:
                self.report("е", f"the payment of the person of rows {f}, {d} is {sorted(paid)}, the upper row {f} says {sc.paid(f - 2)}", path)
        already = [r for r, code in skipped.items() if code == "ALREADY_IN_GROUP"]
        told = [i["message"] for i in cm["issues"] if re.fullmatch(r"У \d+ (строки|строк), где ученик уже в группе, указаны оплата или долг — они не записываются", i["message"])]
        if already and [int(re.search(r"\d+", m).group()) for m in told] != [len(already)]:
            self.report("е", f"{len(already)} rows are «already in the group» with a payment or a debt: ONE warning with that number is expected, the write says {told}", path)
        if not already and told:
            self.report("е", f"no row is «already in the group» but the write says {told}", path)

    def again(self, cm: Dict[str, Any], decisions: Dict[str, Any], path, pv: Dict[str, Any]) -> None:
        """(д) the same file again after the write asks a REQUIRED question only of the five kinds of 36.3; (д2) the repeat answered «as in the centre» changes nothing (36.4)."""
        first = decisions["answers"]
        n = len(self.sc.rows)
        self.m_write("lost", decisions, path, room=n - cm["counts"]["students_enrolled"], persons=self.persons(pv))      # (м): the answer of the write was lost: the same answers with the same keys go again
        repeat = self.prev({"plan_token": "", "answers": {}})
        facts = Facts([(i + 2, n, p, g) for i, (n, p, g) in enumerate(self.sc.rows)], self.state())
        self.check_defaults(repeat, {}, facts, "д", path)
        not_written = {s["row"] for s in cm["skipped"] if s["code"] not in ("ALREADY_IN_GROUP", "DUPLICATE_IN_FILE")}
        reason_groups = {self.sc.rows[r - 2][2] for r in not_written}
        dups = {s["row"] for s in cm["skipped"] if s["code"] == "DUPLICATE_IN_FILE"}
        for e in repeat["review"]:
            r = e["row"]
            if not e["required"] or r in not_written or (r in dups and self.sc.rows[r - 2][2] in reason_groups) or facts.kinds(r):
                continue      # the kind 3 (the row was not written), or one of the kinds 1, 2, 4, 5
            self.report("д", f"[{'chain only: no student of the group is similar to the row directly' if facts.chain_only(r) else 'other'}] the same file again asks row {r} ({e['situation_title']}) and it is none of the five kinds of 36.3 (the first upload: {'already in the group' if r in {s['row'] for s in cm['skipped'] if s['code'] == 'ALREADY_IN_GROUP'} else 'added'})", path)
        self.repeat_changes_nothing(repeat, first, facts, path)
        temporary = sum(1 for s in cm["skipped"] if s["code"] in TEMPORARY_CODES)
        self.repeat_with_kept_answers(decisions, pv, path, temporary, f"the first write skipped {temporary} rows for a temporary obstacle")

    def settle_as_in_the_centre(self, body: Dict[str, Any], decisions: Dict[str, Any], first: Dict[str, Any], facts: Facts) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
        """Answer the rows that wait the way the centre already is (the student who is in the group; else the earlier answer) until none waits; ``(decisions, the last preview)`` or ``None`` when the rows do not settle."""
        by_id = {s.id: s for s in facts.studs}
        for _ in range(8):
            waiting = [e for e in body["review"] if e["required"]]
            if not waiting:
                return decisions, body
            for e in waiting:
                answer = dict(decisions["answers"].get(str(e["row"]), {}))
                answer.setdefault("key", e["row_key"])
                group = self.sc.rows[e["row"] - 2][2]
                if e["view"] == "compare" and e["chosen"] is None:
                    keys = [o["key"] for o in e["options"]]
                    inside = [k for k in keys if k.startswith("student:") and k[8:] in by_id and group in by_id[k[8:]].groups and not by_id[k[8:]].arch]
                    nm, ph, _g = self.sc.rows[e["row"] - 2]
                    mate_groups = {g for n2, p2, g in self.sc.rows if confirms(nm, ph, n2, p2)}      # 43.1: a row of a group that cannot take it is asked when a row of the same person below follows it: the centre says who he is by the groups of the rows of that person
                    inside += [k for k in keys if k.startswith("student:") and k[8:] in by_id and by_id[k[8:]].groups & mate_groups and not by_id[k[8:]].arch and k not in inside]
                    earlier = first.get(str(e["row"]), {}).get("who")
                    anyone = [k for k in keys if k.startswith("student:") and k[8:] in by_id and not by_id[k[8:]].arch]
                    answer["who"] = (inside or ([earlier] if earlier in keys else []) or anyone or ["new"])[0]
                if e["second"] is not None and e["second"]["chosen"] is None:
                    options = [o["key"] for o in e["second"]["options"]]
                    earlier = first.get(str(e["row"]), {}).get("second_group")
                    answer["second_group"] = earlier if earlier in options else "skip"
                decisions["answers"][str(e["row"])] = answer
            body = self.prev(decisions)
            decisions["plan_token"] = body["plan_token"]
        return (decisions, body) if not any(e["required"] for e in body["review"]) else None

    def repeat_changes_nothing(self, repeat: Dict[str, Any], first: Dict[str, Any], facts: Facts, path) -> None:
        """(д2): answer the rows that wait the way the centre already is (the student who is in the group; else the earlier answer), write, compare."""
        settled = self.settle_as_in_the_centre(repeat, {"plan_token": repeat["plan_token"], "answers": {}}, first, facts)
        if settled is None:
            self.report("д2", "the repeat does not settle with the answers «as in the centre»", path)
            return
        decisions, body = settled
        before = self.totals()
        cm = send(self.w, "commit", self.data, decisions, self.uploader).json()
        if cm["ok"] is not True:
            self.report("д2", f"the write of the repeat is refused: {[(i['code'], i['message']) for i in cm['issues']][:2]}", path)
            return
        if self.totals() != before:
            self.report("д2", f"the repeat with the defaults and the answers «as in the centre» CHANGED the centre: enrolled {cm['counts']['students_enrolled']}, new {cm['counts']['students_new']}, skipped {pairs(cm['skipped'])}", path)

    def repeat_with_kept_answers(self, decisions: Dict[str, Any], pv: Dict[str, Any], path, room: int, why: str) -> None:
        """(л) 55.3 (а), 62.5: the file again after the write, the way the SCREEN does it now: it sends ALL the answers it has WITH the keys they were given on, the SERVER names the rows it does not count (``dropped_rows``) and the
        screen takes off exactly those (no rule of its own); the rest is answered «as in the centre» and the write goes with the fresh token.  The expectation is from the world of the scenario: a row the server names is not counted (its
        card does not say «answer»); a row it does not name keeps its answer when that answer is an option of the row; a card says its row by the class (the class of a row is its number) - no class on two cards; the cards and the
        memberships grew only by the rows the first write skipped for a TEMPORARY obstacle (``GROUP_FULL``, ``LESSON_IN_PROGRESS``, ``ROW_LOCKED``) or did not reach (a write cut in half, 58.1): ``room`` of them, ``why`` says so in
        the words of the report.  (The rule (м) is the other side: nobody takes the answers off, the server alone keeps the centre whole.)"""
        first = decisions["answers"]
        shown = self.prev(decisions)      # what the screen does after a cut connection: the same file with the answers it has, every one with its key
        dropped = shown["dropped_rows"]
        if dropped != sorted(set(dropped)) or not set(dropped) <= set(range(2, len(self.sc.rows) + 2)):
            self.report("л", f"dropped_rows {dropped} is not a sorted list of rows of the file", path)
        review = {e["row"]: e for e in shown["review"]}
        for r in dropped:      # a row the server names is NOT counted
            if r in review and review[r]["chosen_by"] == "answer":
                self.report("л", f"row {r} is named in dropped_rows but the list counts its answer ({review[r]['chosen']})", path)
        for r, a in first.items():      # a row the server does not name keeps its answer when it is an option of the row
            e = review.get(int(r))
            if int(r) not in dropped and e is not None and a.get("who") in {o["key"] for o in e["options"]} and e["chosen"] != a["who"]:
                self.report("л", f"row {r} is not in dropped_rows and keeps its answer «{a['who']}», the list says «{e['chosen']}»", path)
        self.key_stays_with_the_row(pv, shown, path)
        kept = {r: dict(a) for r, a in first.items() if int(r) not in dropped}
        facts = Facts([(i + 2, n, p, g) for i, (n, p, g) in enumerate(self.sc.rows)], self.state())
        body = self.prev({"plan_token": shown["plan_token"], "answers": kept})
        settled = self.settle_as_in_the_centre(body, {"plan_token": body["plan_token"], "answers": kept}, first, facts)
        if settled is None:
            self.report("л", "the repeat with the kept answers does not settle", path)
            return
        again, _body = settled
        for r, a in kept.items():      # 58.1 (а): how many kept answers really reach the write of the repeat (the rule is empty when none does)
            if again["answers"].get(r, {}).get("who") == a.get("who"):
                self.stats["л_kept_new" if a.get("who") == "new" else "л_kept_row" if str(a.get("who", "")).startswith("row:") else "л_kept_other"] += 1
        before = self.snapshot()
        out = send(self.w, "commit", self.data, again, self.uploader).json()
        self.stats["commits"] += 1
        if out["ok"] is not True:
            self.report("л", f"the write of the repeat with the kept answers is refused: {[(i['code'], i['message']) for i in out['issues']][:2]}", path)
            return
        after = self.snapshot()
        new_cards = [k for k in after if k not in before]
        grew = sum(len(v[2]) for v in after.values()) - sum(len(v[2]) for v in before.values())
        if len(new_cards) > room or grew > room:
            self.report("л", f"the repeat with the kept answers made {len(new_cards)} new cards and {grew} new memberships; {why} (the answers kept: {sorted(kept, key=int)})", path)
        classes = [after[k][0] for k in after if after[k][0] <= len(self.sc.rows) and k not in self.centre_ids]      # the cards of the rows of the file (the cards of the centre are of the class 10)
        twice = sorted({c for c in classes if classes.count(c) > 1})
        if twice:
            self.report("л", f"row {[c + 1 for c in twice]} of the file made two cards (the answer of the first write was kept: {sorted(kept, key=int)})", path)

    def key_stays_with_the_row(self, pv: Dict[str, Any], shown: Dict[str, Any], path) -> None:
        """58.1 (а): the reason of ``row_key``: an answer the screen KEEPS is the answer of a row whose key did not move, so a row whose key did not move must be THE SAME row - the same words of its result, the same
        student it points to, the same «waits for an answer» - with the same answers.  A key that stays while the row changes keeps a stale answer (the expectation is the world's, not the code's)."""
        was = {e["row"]: e for e in pv["review"]}
        for e in shown["review"]:
            old = was.get(e["row"])
            temporary = lambda row: row["result"].startswith(("Не добавляем — нет мест", "Не добавляем — идёт урок"))      # 43.1: the seats and a lesson are TEMPORARY, they are outside the key by design (a neighbour may take the last seat between two previews)
            same = (old["chosen"], old["required"]) == (e["chosen"], e["required"]) and (old["result"] == e["result"] or temporary(old) or temporary(e)) if old is not None else True
            if old is not None and old["row_key"] == e["row_key"] and not same:
                self.report("л", f"row {e['row']}: its key did not move but the row is not the same now: was «{old['result']}» {old['chosen']} required={old['required']}, is «{e['result']}» {e['chosen']} required={e['required']}", path)
                return

    def probe_neighbour(self, decisions: Dict[str, Any], pv: Dict[str, Any], path) -> None:
        """58.1 (а): a neighbour moves a student of the centre between the groups of the file (the file is not written), the screen asks again with the answers it has: the keys of the rows that changed must have moved."""
        letter = {"A": self.w.G2, "B": self.w.G3}
        for i, (_n, _p, where) in enumerate(self.sc.centre):
            if where not in letter:
                continue
            target = "B" if where == "A" else "A"
            if send_transfer(self.w, self.w.ids(f"c{i}"), letter[target].id, letter[where].id) != 200:
                continue
            self.stats["л_neighbour"] += 1
            self.key_stays_with_the_row(pv, self.prev(decisions), path)
            self.m_write("moved", decisions, path, persons=self.persons(pv))      # (м): a candidate was moved to another group by a colleague: the old answers go to the write
            return

    def probe_cut(self, decisions: Dict[str, Any], pv: Dict[str, Any], path, after_rows: int) -> None:
        """58.1 (а): a write CUT after ``after_rows`` rows (the process dies: ``BaseException``; every row is its own transaction, so the first rows stay), then the rule (л): the rows that were not reached keep their
        answers (their ``row_key`` did not move), and the repeat must not make a second card for a row of the file."""
        from src.auth import import_ops

        real, done, cut_now = import_ops._enrol, [], []

        def cut(*a, **kw):
            if len(done) >= after_rows:
                cut_now.append(1)
                raise _Crash()
            out = real(*a, **kw)
            done.append(out)
            return out

        import_ops._enrol = cut
        try:
            send(self.w, "commit", self.data, decisions, self.uploader)
        except BaseException as exc:      # noqa: BLE001 - the cut is the point; anything else is a real failure of the write
            if not isinstance(exc, _Crash) and "_Crash" not in repr(exc):
                raise
            self.stats["л_cut"] += 1
        finally:
            import_ops._enrol = real
            self.db.rollback()
        left = len(self.sc.rows) - len(done)
        if cut_now:      # 62.4: a path «the write was cut» is a write that WAS cut: the cut point is reached only when the write enrols more than ``after_rows`` rows; a write that enrolled fewer (rows skipped by words of their group, rows that make no card) was not cut and is counted apart, never as a cut of (л) or of (м)
            self.m_write("cut", decisions, path, room=left, persons=self.persons(pv))      # (м): the write was cut, the old answers go again with the fresh token
        else:
            self.stats["л_cut_missed"] += 1
            self.stats["л_cut_missed_first" if after_rows == 0 else "л_cut_missed_later"] += 1      # at the point 0 the write enrolled NOTHING (all the rows are skipped or wait); later - it enrolled fewer rows than the point
        self.repeat_with_kept_answers(decisions, pv, path, left, f"the write was cut after {len(done)} rows, {left} rows were not reached")

    def probe_cut_groups(self, decisions: Dict[str, Any], pv: Dict[str, Any], path, after_groups: int) -> None:
        """S-V5 (а): the write is CUT while the groups of the file are made (the process dies after ``after_groups`` groups): nobody is enrolled yet, then the old answers go again with the fresh token (м): every group of the file stands
        ONCE (by its name), nobody is written twice."""
        from src.auth.service import AuthService

        real, done = AuthService.create_group, []

        def cut(this, *a, **kw):
            if len(done) >= after_groups:
                raise _Crash()
            out = real(this, *a, **kw)
            done.append(out)
            return out

        AuthService.create_group = cut
        try:
            send(self.w, "commit", self.data, decisions, self.uploader)
        except BaseException as exc:      # noqa: BLE001 - the cut is the point
            if not isinstance(exc, _Crash) and "_Crash" not in repr(exc):
                raise
        finally:
            AuthService.create_group = real
            self.db.rollback()
        self.db.expire_all()
        if self.db.query(Student).filter(Student.org_id == self.w.org.id, Student.class_level <= len(self.sc.rows), Student.id.notin_(self.centre_ids)).count():
            self.report("м", f"a write cut while the groups are made (after {after_groups}) already wrote a student", path)
        self.m_write("cut_groups", decisions, path, room=len(self.sc.rows), persons=self.persons(pv))

    # ---------------------------------------------------------------------------------------------------------- the rule (м): a write with the OLD answers and their OLD keys (SPEC 61.4, 62.4)
    def deep(self) -> Tuple[Any, ...]:
        """Everything a refused write must leave as it was (62.4 (2)): the students and their groups, and the number of rows of every table the import writes (memberships, periods = the charges, payments, openings, the journals)."""
        self.db.expire_all()
        return (self.snapshot(), tuple(self.db.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in M_TABLES))

    def m_write(self, kind: str, decisions: Dict[str, Any], path, *, room: Optional[int] = None, persons=None) -> None:
        """The screen FORGOT to take the old answers off (61.4): after the change of the world ALL the old answers go to the write with their OLD keys and the FRESH token (the old token would refuse by itself: only the key stands between
        the old answers and the centre)."""
        fresh = self.prev({"plan_token": "", "answers": {}})["plan_token"]
        sent = {"plan_token": fresh, "answers": {r: dict(a) for r, a in decisions["answers"].items()}}
        before = self.deep()
        response = send(self.w, "commit", self.data, sent, self.uploader)
        self.stats["commits"] += 1
        self.m_account(kind, response, before, sent, path, fresh=True, room=room, persons=persons)

    def m_account(self, kind: str, response, before, sent: Dict[str, Any], path, *, fresh: bool, room: Optional[int] = None, persons=None, allow_changed: bool = True) -> None:
        """The checks of the rule (м), made from the WORLD of the scenario (the cards and the memberships of the database, their numbers) and not from any function of the server: (1) a person of the file has at most one card, a pair
        «person + group» at most one membership; (2) a refusal changes nothing; (3) an accepted write writes only rows the first write did not write (``room``); (4) the two counters (``м_refused``, ``м_accepted``) are exact (``check_big_enough``)."""
        self.stats["м_writes"] += 1
        self.stats["м_" + kind] += 1
        with_new = any(a.get("who") == "new" for a in sent["answers"].values())      # 268: how many writes of (м) carry an answer «Новый» (not pinned: the rule (л) reaches «Новый» seldom since 62.2, this counter says how often (м) does)
        self.stats["м_with_new"] += with_new
        if response.status_code != 200:
            self.report("м", f"{kind}: the write with the old answers answered HTTP {response.status_code}", path)
            return
        cm = response.json()
        after = self.deep()
        codes = [i["code"] for i in cm["issues"]]
        if cm["ok"] is not True:
            self.stats["м_refused"] += 1
            self.stats["м_with_new_refused"] += with_new
            rows = cm["changed_rows"]
            if codes[:1] not in (["QUESTIONS_CHANGED"], ["QUESTIONS_PENDING"]) or (codes[:1] == ["QUESTIONS_CHANGED"] and not allow_changed):
                self.report("м", f"{kind}: the write with the old answers (every one with the key it was given on) is refused with {codes[:2]}: only QUESTIONS_CHANGED (a stale answer) or QUESTIONS_PENDING (a row waits) may be", path)
            if codes[:1] == ["QUESTIONS_CHANGED"] and (rows != sorted(set(rows)) or not set(rows) <= {int(r) for r in sent["answers"]} or (fresh and not rows)):
                self.report("м", f"{kind}: QUESTIONS_CHANGED with the fresh token names {rows} as the stale rows; they must be a sorted, not empty list of the rows that were answered ({sorted(int(r) for r in sent['answers'])})", path)
            if codes[:1] != ["QUESTIONS_CHANGED"] and rows:
                self.report("м", f"{kind}: changed_rows {rows} without QUESTIONS_CHANGED ({codes[:2]})", path)
            if after != before:
                self.report("м", f"{kind}: a REFUSED write ({codes[:1]}) CHANGED the centre", path)
            return
        self.stats["м_accepted"] += 1
        n = len(self.sc.rows)
        self.db.expire_all()
        cards = [st.class_level for st in self.db.query(Student).filter(Student.org_id == self.w.org.id).all() if st.class_level <= n and st.id not in self.centre_ids]      # the cards of the rows of the file (the class of a card is the number of its row less one; the cards of the centre are of the class 10)
        twice = sorted({c for c in cards if cards.count(c) > 1})
        if twice:
            self.report("м", f"{kind}: row(s) {[c + 1 for c in twice]} of the file made two cards - the write with the old answers was accepted", path)
        by_person: Dict[Any, set] = defaultdict(set)
        for r, person in (persons or {}).items():
            if person is not None and person[0] == "N":
                by_person[person].add(r - 1)
        names = [g for (g,) in self.db.query(Group.name).filter(Group.org_id == self.w.org.id).all()]
        if len(names) != len(set(names)):
            self.report("м", f"{kind}: a group of the file stands twice: {sorted(n for n in set(names) if names.count(n) > 1)}", path)
        skipped = {x["row"]: x["code"] for x in cm["skipped"]}
        for r, a in sent["answers"].items():      # 62.4 (3): WHO is enrolled, not only how many cards: a row answered «Это он» (a student) either is skipped for a reason or the student stands in the group of the row
            who = a.get("who", "")
            if who.startswith("student:") and skipped.get(int(r), "ALREADY_IN_GROUP") == "ALREADY_IN_GROUP" and kind != "undo":
                got = next((v for k, v in after[0].items() if str(k) == who[8:]), None)
                if got is None or self.sc.rows[int(r) - 2][2] not in got[2]:
                    self.report("м", f"{kind}: row {r} answered «{who[:16]}» was written but that student is not in the group of the row ({got and sorted(got[2])})", path)
        had = [v[0] for k, v in before[0].items() if v[0] <= n and k not in self.centre_ids]      # the cards that were there BEFORE this write (a neighbour who wrote the same file with his own answers made some: they are his, not the fault of this write)
        for person, classes in by_person.items():
            made = sum(cards.count(c) - had.count(c) for c in classes)      # the cards of the person this write made: one at most, and none when a card of one of his rows stood already
            if made > (0 if sum(had.count(c) for c in classes) else 1):
                self.report("м", f"{kind}: ONE new person (the row {person[1]} and the rows that are the same person) has {sum(cards.count(c) for c in classes)} cards, this write made {made}", path)
        if room is not None and cm["counts"]["students_enrolled"] > room:
            self.report("м", f"{kind}: the accepted write with the old answers enrolled {cm['counts']['students_enrolled']} rows, the first write left {room} rows unwritten", path)

    def probe_edit(self, decisions: Dict[str, Any], pv: Dict[str, Any], path, which: str) -> None:
        """62.2: a colleague edits the CARD of a student of the centre (the phone or the name, by the route of the product); the old answers and their keys go to the write."""
        for i, (name, phone, where) in enumerate(self.sc.centre):
            if where == "arch":
                continue
            body = {"student_phone": PHONES["Q"] if PHONES[phone] is None else None} if which == "phone" else {"first_name": NAMES[name][1] + " Иванович"}
            from tests.ops_helpers import client

            if client(self.w, "owner").put(f"/api/v1/auth/org/students/{self.w.ids(f'c{i}')}", json=body).status_code != 200:
                continue
            self.m_write("edit_" + which, decisions, path, persons=self.persons(pv))
            return
        self.stats["м_na_edit"] += 1

    def probe_same_file(self, decisions: Dict[str, Any], pv: Dict[str, Any], path, other_path, other_decisions: Dict[str, Any]) -> None:
        """A neighbour writes the SAME file (with his answers), then the old answers of this person go to the write: and then the state before the last answer (a mass action and «Отменить» gave the old answers back, with their old keys)."""
        n = len(self.sc.rows)
        done = send(self.w, "commit", self.data, other_decisions, self.uploader).json()
        self.stats["commits"] += 1
        if done["ok"] is not True:
            self.stats["м_na_same"] += 1
            return
        room = n - done["counts"]["students_enrolled"]
        persons = self.persons(pv)
        self.m_write("same", decisions, path, room=room, persons=persons)
        if path:
            row, part, _label = path[-1]
            undone = {r: dict(a) for r, a in decisions["answers"].items()}
            undone.get(str(row), {}).pop("who" if part == "who" else "second_group", None)
            if not any(k in undone.get(str(row), {}) for k in ("who", "second_group")):
                undone.pop(str(row), None)
            self.m_write("undo", {**decisions, "answers": undone}, path, room=room, persons=persons)

    def probe_own_answer(self, decisions: Dict[str, Any], pv: Dict[str, Any], path) -> None:
        """62.1 (3): the person changes one answer «this is the student X» to «Новый» and keeps all the others (a consent of a row that follows may go away by that): a key never moves by an answer of the person, so the preview names NO row
        and the write is not QUESTIONS_CHANGED / QUESTIONS_INVALID (it goes on, or a row waits for its answer)."""
        for row, a in sorted(decisions["answers"].items(), key=lambda kv: int(kv[0])):
            if not str(a.get("who", "")).startswith(("student:", "row:")):
                continue
            changed = {**decisions, "answers": {**decisions["answers"], row: {**a, "who": "new"}}}
            body = self.prev(changed)
            if body["dropped_rows"]:
                self.report("м", f"own answer: row {row} was changed to «Новый» and the preview names {body['dropped_rows']} as stale - a key must not move by an answer of the person", path)
            before = self.deep()
            sent = {**changed, "plan_token": body["plan_token"]}
            response = send(self.w, "commit", self.data, sent, self.uploader)
            self.stats["commits"] += 1
            self.m_account("own", response, before, sent, path, fresh=True, allow_changed=False)
            return
        self.stats["м_na_own"] += 1

    # ---------------------------------------------------------------------------------------------------------- the probes of the rule (г)
    def probe_pending(self, decisions: Dict[str, Any], path) -> None:
        """A write without all the answers writes nothing."""
        if self.probes >= 2:
            return
        self.probes += 1
        before = self.snapshot()
        r = send(self.w, "commit", self.data, decisions, self.uploader).json()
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
        cm = send(self.w, "commit", self.data, decisions, self.uploader).json()
        if cm["ok"] is False:
            if [i["code"] for i in cm["issues"]][:1] != ["QUESTIONS_CHANGED"]:
                self.report("г", f"a candidate appeared between the preview and the write: the write is refused with {[i['code'] for i in cm['issues']]}, not QUESTIONS_CHANGED", path)
            if self.snapshot() != before:
                self.report("г", "a refused write (a candidate appeared) CHANGED the database", path)
            self.m_write("late", decisions, path, persons=self.persons(pv))      # (м): a colleague wrote another file with a similar student: the old answers with the fresh token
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
            changed = {**decisions, "answers": {**decisions["answers"], str(e["row"]): {"who": others[0], "second_group": given["second_group"], "key": given["key"]}}}
            body = self.prev(changed)
            row = next((x for x in body["review"] if x["row"] == e["row"]), None)
            if row is not None and row["second"] is not None and row["second"]["chosen"] is not None:
                self.report("г", f"row {e['row']}: the consent «{given['second_group']}» stays chosen after «who» became another student", path)
            if row is None or row["second"] is None:
                return      # the other student needs no consent: the old «add» is not asked about
            before = self.snapshot()
            cm = send(self.w, "commit", self.data, {**changed, "plan_token": body["plan_token"]}, self.uploader).json()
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

    def probe_buttons(self, decisions: Dict[str, Any], path) -> None:
        """(г) theory §5: the mass buttons of the similar situations («Это они», «Это одни и те же», «Новые ученики») are pressed on a list where the person has answered SOME rows by hand (every answer but the last one of the path):
        (1) a button never carries a row the person answered, (2) the answer of the person is the same after the press, (3) after «Это они» / «Это одни и те же» no two rows of ONE group stand on one person unless they are one person by
        rule 2 (the same strict key and the same non-empty phone), a row of the button being one of the two."""
        if not path:
            return
        row, part, _label = path[-1]
        partial = {r: dict(a) for r, a in decisions["answers"].items()}
        partial.get(str(row), {}).pop("who" if part == "who" else "second_group", None)
        if not any(k in partial.get(str(row), {}) for k in ("who", "second_group")):
            partial.pop(str(row), None)
        body = self.prev({"plan_token": "", "answers": partial})
        manual = {r: a["who"] for r, a in partial.items() if a.get("who")}
        rows = [(i + 2, *self.sc.rows[i]) for i in range(len(self.sc.rows))]
        for situation in body["situations"]:
            for action in situation["actions"]:
                if action["label"] not in ("Это они", "Это одни и те же", "Новые ученики"):
                    continue
                self.stats["г_buttons"] += 1
                self.stats["г_btn_" + {"Это они": "they", "Это одни и те же": "same", "Новые ученики": "new"}[action["label"]]] += 1      # S-V6: every button is counted apart, each of them is not zero in every part
                clash = sorted(set(action["answers"]) & set(manual), key=int)
                if clash:
                    self.report("г", f"the button «{action['label']}» carries the rows {clash} the person answered by hand", path)
                merged = {r: dict(a) for r, a in partial.items()}
                for r, a in action["answers"].items():
                    merged.setdefault(r, {}).update({k: v for k, v in a.items() if v is not None})
                after = self.prev({"plan_token": "", "answers": merged})
                for r, who in manual.items():
                    e = next((x for x in after["review"] if x["row"] == int(r)), None)
                    if e is not None and e["chosen"] != who:
                        self.report("г", f"the button «{action['label']}» changed the answer of the person on row {r}: «{who[:16]}» -> «{e['chosen']}»", path)
                if action["label"] == "Новые ученики":
                    continue
                persons, seen = self.persons(after), {}
                self.button_joins(action, persons, path)
                for r, nm, ph, g in rows:
                    person = persons.get(r)
                    if person is None:
                        continue
                    other = seen.setdefault((person, g), r)
                    if other != r and (str(other) in action["answers"] or str(r) in action["answers"]) and not confirms(nm, ph, self.sc.rows[other - 2][0], self.sc.rows[other - 2][1]):
                        self.report("г", f"after «{action['label']}» the rows {other} and {r} of one group stand on one person {person} and are not one person by rule 2", path)

    def button_joins(self, action: Dict[str, Any], persons: Dict[int, Any], path) -> None:
        """(г) theory §5 (б), S-V6: a row a mass button put on a card (or on a row) must not CONTRADICT it - the phones are not two different ones, the classes differ by one at most - and the same for every other row of the file on that person, in the
        SAME or in ANOTHER group, unless the two are one person by rule 2.  The class of a row is its number (1..4), the class of a card is ``Scenario.lv``: both are the world's numbers, not the server's."""
        rows = {i + 2: (nm, ph, g) for i, (nm, ph, g) in enumerate(self.sc.rows)}
        for r in sorted(int(x) for x in action["answers"]):
            person = persons.get(r)
            if person is None:
                continue
            nm, ph, _g = rows[r]
            if person[0] == "S":
                cname, cphone, _wh = self.sc.centre[person[1]]
                for j, (on, op, _ow) in enumerate(self.sc.centre):
                    if j != person[1] and related(nm, ph, on, op):
                        self.report("г", f"after «{action['label']}» row {r} stands on a card while ANOTHER student of the centre ({NAMES[on][0]} {NAMES[on][1]}{', in the archive' if _ow == 'arch' else ''}) is alike to it: the button needs exactly one", path)
                if is_guess(nm, cname):
                    self.report("г", f"after «{action['label']}» row {r} stands on a card that it is alike to only by a GUESS ({NAMES[nm][0]} {NAMES[nm][1]} / {NAMES[cname][0]} {NAMES[cname][1]}): a button never takes a guess", path)
                if ph is not None and cphone is not None and ph != cphone:
                    self.report("г", f"after «{action['label']}» row {r} stands on a card with ANOTHER phone ({PHONES[ph]} against {PHONES[cphone]})", path)
                if abs(self.sc.row_level(r) - self.sc.card_level(person[1])) > 1:
                    self.report("г", f"after «{action['label']}» row {r} (class {self.sc.row_level(r)}) stands on a card of the class {self.sc.card_level(person[1])}: more than one apart", path)
                for q, (qn, qp, qg) in rows.items():      # S-V7 (76.5), theory §5 (в): no OTHER row of the file is alike to the card, unless it is ONE child with the row (rule 2 in one group; in another group the same strict key, the same class, no two phones that differ)
                    if q == r or not related(qn, qp, cname, cphone):
                        continue
                    one_child = (qg == rows[r][2] and confirms(nm, ph, qn, qp)) or (qg != rows[r][2] and strict_eq(nm, qn) and self.sc.row_level(r) == self.sc.row_level(q) and not (ph and qp and ph != qp)
                                                                                      and not (qp and cphone and qp != cphone) and abs(self.sc.row_level(q) - self.sc.card_level(person[1])) <= 1)
                    if not one_child:
                        self.report("г", f"after «{action['label']}» row {r} stands on a card while ANOTHER row {q} ({NAMES[qn][0]} {NAMES[qn][1]}, {GROUPS[qg]}) is alike to it and is not one child with the row: the button needs exactly one", path)
            for q, (qn, qp, _qg) in rows.items():
                if q == r or persons.get(q) != person or confirms(nm, ph, qn, qp):
                    continue
                if is_guess(nm, qn):
                    self.report("г", f"after «{action['label']}» rows {r} and {q} stand on ONE person and are alike only by a GUESS", path)
                if abs(self.sc.row_level(r) - self.sc.row_level(q)) > 1 or (ph is not None and qp is not None and ph != qp):
                    self.report("г", f"after «{action['label']}» rows {r} and {q} stand on ONE person {person} and contradict each other (classes {self.sc.row_level(r)} and {self.sc.row_level(q)}, phones {PHONES[ph]} and {PHONES[qp]})", path)

    # ---------------------------------------------------------------------------------------------------------- the races (43.3, rule з)
    def probe_race(self, kind: str, decisions: Dict[str, Any], pv: Dict[str, Any], path) -> None:
        """43.3: ONE thing changes between the preview with all the answers and the write: a lesson begins in a group of the file / the last seat of a group is taken / a group of the file is archived / a candidate (a student of the
        centre of the name of the rows) is archived / a candidate is moved to another group.  The expectation (from 43.1 and 43.3, not from the code): a lesson and the seats are TEMPORARY - the token does not move, nothing is
        refused, every row of ANOTHER group has the outcome the preview showed and a row of the changed group has its own outcome or is skipped with the reason of ITS group; an archived group and a changed candidate are
        either the same outcome or ``QUESTIONS_CHANGED`` with nothing written; never ``QUESTIONS_INVALID`` / ``QUESTIONS_PENDING`` and never a row of another group that differs from the preview."""
        sc, w, db = self.sc, self.w, self.db
        letter = {"A": w.G2, "B": w.G3, "C": w.G1}
        reason = {"lesson": "LESSON_IN_PROGRESS", "seats": "GROUP_FULL", "group_archived": "GROUP_ARCHIVED"}.get(kind)
        hit: Optional[str] = None
        allowed: Dict[str, set] = {}      # group letter -> the changes of the outcome of a row of it that the change explains: (the preview, the write)
        if reason is not None:
            options = []
            for g in sorted({g for _n, _p, g in sc.rows}):
                grp = letter[g]
                db.expire_all()
                taken = db.query(StudentGroup).filter(StudentGroup.group_id == grp.id, StudentGroup.is_active.is_(True)).count()
                if (kind == "lesson" and g == "A" and sc.lesson) or (kind == "seats" and grp.max_students is not None and taken >= grp.max_students):
                    continue      # the obstacle is there already: nothing changes between the preview and the write
                options.append((g, taken))
            if not options:
                return
            hit, taken = self.rng.choice(options)
            came_from = {"lesson": ("ENROLLED", "GROUP_FULL", "SECOND_GROUP_DECLINED"), "seats": ("ENROLLED", "SECOND_GROUP_DECLINED"), "group_archived": ("ENROLLED", "GROUP_FULL", "LESSON_IN_PROGRESS", "SECOND_GROUP_DECLINED")}[kind]
            allowed[hit] = {(a, reason) for a in came_from}      # S-V6 (73.2): NARROWED to what the order of the obstacles explains - the archive before everything, then a lesson, then the seats, then the consent of the second group: a lesson never takes the place of the lesson and the seats never of a lesson; a skip for another reason (ALREADY_IN_GROUP, a duplicate, an archived student) never changes
            grp = letter[hit]
            if kind == "lesson":
                open_lesson(w, grp, lesson_id="race-open")
            elif kind == "seats":
                grp.max_students = taken      # the last seat is taken by somebody else
                db.commit()
            else:
                grp.status = "archived"
                db.commit()
        else:
            candidates = [(i, wh) for i, (_n, _p, wh) in enumerate(sc.centre) if (wh != "arch" if kind == "candidate_archived" else wh in ("A", "B"))]
            if not candidates:
                return
            i, wh = self.rng.choice(candidates)
            student = db.get(Student, w.ids(f"c{i}"))
            if kind == "candidate_archived":
                student.status = "archived"
                db.commit()
            else:
                target = "B" if wh == "A" else "A"
                moved = send_transfer(w, student.id, letter[target].id, letter[wh].id)
                if moved != 200:
                    return      # the transfer itself was refused (a lesson of the group...): no race to look at
                allowed = {target: {("ENROLLED", "GROUP_FULL")}, wh: {("GROUP_FULL", "ENROLLED")}}      # he took a seat of the new group and freed one of the old
        self.stats["race_" + kind] += 1
        n = len(sc.rows)
        before = self.snapshot()
        now = self.prev(decisions)      # the preview a screen repeats with the SAME answers
        if any(e["result"].startswith("Ответ на строку") for e in now["review"]) and reason in ("LESSON_IN_PROGRESS", "GROUP_FULL"):
            self.report("з", f"{kind}: after the change a row of the list says its answer does not fit", path)
        if reason in ("LESSON_IN_PROGRESS", "GROUP_FULL"):
            if now["plan_token"] != pv["plan_token"]:
                self.report("з", f"{kind}: the plan_token moved - a lesson and the seats of a group are not in the classification (43.1)", path)
            if now["counts"]["students_pending"] != pv["counts"]["students_pending"]:
                self.report("з", f"{kind}: the preview with the same answers waits for {now['counts']['students_pending']} rows, before the change {pv['counts']['students_pending']}", path)
        if reason in ("LESSON_IN_PROGRESS", "GROUP_FULL"):      # S-V6: the words of a row of ANOTHER group are the same without the words of the obstacle (a row that refers to a row of the changed group may say it)
            was_rows, now_rows = {e["row"]: e for e in pv["review"]}, {e["row"]: e for e in now["review"]}
            for r_no, e in was_rows.items():
                other = now_rows.get(r_no)
                refers = (e["chosen"] or "").startswith("row:") and sc.rows[int(e["chosen"][4:]) - 2][2] == hit
                chosen = e["chosen"] or ""
                mates = [q for q, qe in was_rows.items() if q != r_no and qe["group"] == GROUPS[hit] and qe["chosen"] and qe["chosen"] == e["chosen"]]      # S-V8 (78): the sentence about the SECOND group is the outcome of ANOTHER row of the same person in the changed group
                others = [q for q, qe in was_rows.items() if q != r_no and qe["chosen"] and qe["chosen"] == e["chosen"] and q not in mates]      # REL-2 п.8: the rows of the same person outside the changed group
                in_other_group = chosen.startswith("student:") and db.query(StudentGroup).filter(StudentGroup.student_id == UUID(chosen.split(":", 1)[1]), StudentGroup.is_active.is_(True)).count() > 0
                lost_second = second_sentence_gone(e, other, mates, {x["row"] for x in now["skipped"]}, others, in_other_group)
                if other is not None and e["group"] != GROUPS[hit] and not refers and not lost_second and (other["result"], other["required"], other["chosen"]) != (e["result"], e["required"], e["chosen"]):
                    self.report("з", f"{kind}: row {r_no} of {e['group']} says «{e['result']}» in the preview and «{other['result']}» after the change of {GROUPS[hit]}", path)
        deep_before = self.deep()
        resp = send(self.w, "commit", self.data, {**decisions, "plan_token": decisions["plan_token"]}, self.uploader)
        cm = resp.json()
        self.stats["commits"] += 1
        after = self.snapshot()
        codes = [i["code"] for i in cm["issues"]]
        self.m_account("race", resp, deep_before, decisions, path, fresh=False)      # (м): the write is one with the answers and the keys of the list before the change
        if cm["ok"] is not True:
            if codes[:1] != ["QUESTIONS_CHANGED"] or reason in ("LESSON_IN_PROGRESS", "GROUP_FULL"):
                self.report("з", f"{kind}: the write is refused with {codes[:2]} (only a changed candidate or an archived group may be QUESTIONS_CHANGED)", path)
            if after != before:
                self.report("з", f"{kind}: a refused write CHANGED the database", path)
            self.m_write("race", decisions, path)      # (м): the same old answers with the FRESH token: only the keys stand between them and the centre
            return
        was = {s["row"]: s["code"] for s in pv["skipped"]}
        got = {s["row"]: s["code"] for s in cm["skipped"]}
        for r in range(2, n + 2):
            a, b = was.get(r, "ENROLLED"), got.get(r, "ENROLLED")
            if a == b:
                continue
            if (a, b) in allowed.get(sc.rows[r - 2][2], set()):
                continue      # a row of the changed group: skipped with the reason of ITS group
            self.report("з", f"{kind}: row {r} ({GROUPS[sc.rows[r - 2][2]]}) was «{a}» in the preview and is «{b}» in the write" + (f" (the changed group: {', '.join(GROUPS[g] for g in allowed)})" if allowed else ""), path)
        c = cm["counts"]
        if c["students_total"] != n or c["students_total"] != c["students_enrolled"] + c["students_unchanged"] + c["students_skipped"] or c["students_pending"] != 0:
            self.report("з", f"{kind}: the rows do not add up after the change: {c}", path)
        if hit is not None and reason in ("LESSON_IN_PROGRESS", "GROUP_ARCHIVED"):
            gained = sum(1 for k, v in after.items() if hit in v[2] and (k not in before or hit not in before[k][2]))
            if gained:
                self.report("з", f"{kind}: {gained} students were put in {GROUPS[hit]} though it cannot take them", path)

    # ---------------------------------------------------------------------------------------------------------- the obstacle that is gone (51.3, rule и)
    def probe_gone(self, kind: str, decisions: Dict[str, Any], pv: Dict[str, Any], path) -> None:
        """The lesson of the group A ends / a seat of the full group C is freed between the preview with all the answers and the write (the opposite of ``probe_race``).  The expectation is made from 43.1 and 49 (3), not from the code:
        the token does not move; a row of THAT group that was folded without an answer is required now, so the write is ``QUESTIONS_PENDING`` with nothing written and only rows of that group are newly required; without such a row the write goes on,
        equals the preview made after the change, the rows of the other groups keep their outcome, the memberships grew by what the write says it enrolled."""
        sc, w, db = self.sc, self.w, self.db
        hit = "A" if kind == "lesson" else "C"
        if not any(g == hit for _n, _p, g in sc.rows) or (kind == "lesson" and not sc.lesson):
            return
        if kind == "lesson":
            db.query(GroupAttendance).filter_by(group_id=w.G2.id).delete()
            db.commit()
        else:
            db.expire_all()
            if db.query(StudentGroup).filter(StudentGroup.group_id == w.G1.id, StudentGroup.is_active.is_(True)).count() < (w.G1.max_students or 0):
                return      # a seat is free already
            targets = [w.G2] + ([] if sc.seat else [w.G3])
            if not any(send_transfer(w, w.s1.id, g.id, w.G1.id) == 200 for g in targets):
                return      # the transfer was refused: no seat is freed
        self.stats["gone_" + kind] += 1
        was_required = {e["row"]: e["required"] for e in pv["review"]}
        before = self.snapshot()
        free = max(0, (w.G1.max_students or 0) - db.query(StudentGroup).filter(StudentGroup.group_id == w.G1.id, StudentGroup.is_active.is_(True)).count()) if kind == "seat" else 0      # the seats that are REALLY free now (a student of the centre may stand in the group over the limit: one transfer frees none)
        now = self.prev(decisions)      # the preview a screen repeats with the SAME answers, after the change
        folded = [e["row"] for e in pv["review"] if e["group"] == GROUPS[hit] and e["view"] == "compare" and e["chosen"] is None and not e["required"]]      # S-V6: «optional» rows of the changed group that nobody answered (folded, 48.10)
        takers = sum(1 for _n, _p, g in sc.rows if g == hit) - len(folded)      # the rows of the group that are NOT folded take a freed seat first (a default, a new student): the folded ones are required only when a seat is left for them
        if folded and (kind == "lesson" or free > takers):
            self.stats["и_opt_to_req"] += 1
            if not any(e["row"] in folded and (e["required"] or e["chosen"] is not None) for e in now["review"]):
                self.report("и", f"gone {kind}: rows {folded} of {GROUPS[hit]} were optional without an answer, the place is free now and none of them is required", path)
        if now["plan_token"] != pv["plan_token"]:
            self.report("и", f"gone {kind}: the plan_token moved - a lesson and the seats are not in the classification (43.1)", path)
        deep_before = self.deep()
        resp = send(w, "commit", self.data, decisions, self.uploader)
        cm = resp.json()
        self.stats["commits"] += 1
        after = self.snapshot()
        codes = [i["code"] for i in cm["issues"]]
        self.m_account("gone", resp, deep_before, decisions, path, fresh=False)      # (м): the obstacle is gone, the keys did not move: the old answers are right - the write is accepted (or a row waits for its answer)
        if now["counts"]["students_pending"] > 0:
            if cm["ok"] is not False or codes[:1] != ["QUESTIONS_PENDING"]:
                self.report("и", f"gone {kind}: a row waits for its answer now but the write answered ok={cm['ok']} {codes[:2]}, not QUESTIONS_PENDING", path)
            if after != before:
                self.report("и", f"gone {kind}: the write that asks for an answer CHANGED the database", path)
            shown = {e["row"]: e for e in cm["review"]}
            allowed = {e["row"] for e in cm["review"] if e["group"] == GROUPS[hit]}      # the rows of the changed group and the rows they refer to («Тот же, что строка N», up to the end of the chain)
            for e in cm["review"]:
                end = e
                while e["group"] == GROUPS[hit] and (end["chosen"] or "").startswith("row:") and int(end["chosen"][4:]) in shown:
                    end = shown[int(end["chosen"][4:])]
                    allowed.add(end["row"])
            for e in cm["review"]:
                if e["required"] and not was_required.get(e["row"]) and e["row"] not in allowed:
                    self.report("и", f"gone {kind}: row {e['row']} of {e['group']} is newly required - only rows of {GROUPS[hit]} and the rows they refer to may be", path)
            if not any(e["required"] and not was_required.get(e["row"]) for e in cm["review"]) and not any(e["second"] is not None and e["second"]["chosen"] is None for e in cm["review"]):
                self.report("и", f"gone {kind}: the write is QUESTIONS_PENDING and no row of the list says what it waits for", path)
            return
        if cm["ok"] is not True:
            self.report("и", f"gone {kind}: nothing waits for an answer, the write is refused with {codes[:2]}", path)
            return
        for field in COUNT_FIELDS:
            if now["counts"][field] != cm["counts"][field]:
                self.report("и", f"gone {kind}: the counter {field} of the preview after the change {now['counts'][field]} is {cm['counts'][field]} in the write", path)
        if pairs(now["skipped"]) != pairs(cm["skipped"]):
            self.report("и", f"gone {kind}: the skipped rows of the preview after the change differ from the write's", path)
        was = {s["row"]: s["code"] for s in pv["skipped"]}
        got = {s["row"]: s["code"] for s in cm["skipped"]}
        for r in range(2, len(sc.rows) + 2):
            a, b = was.get(r, "ENROLLED"), got.get(r, "ENROLLED")
            if sc.rows[r - 2][2] != hit and a != b:
                self.report("и", f"gone {kind}: row {r} of another group was «{a}» in the preview and is «{b}» in the write", path)
            if kind == "lesson" and sc.rows[r - 2][2] == hit and b == "LESSON_IN_PROGRESS":
                self.report("и", f"gone {kind}: row {r} is still skipped for a lesson that ended", path)
        grew = sum(len(v[2]) for v in after.values()) - sum(len(v[2]) for v in before.values())
        if grew != cm["counts"]["students_enrolled"]:
            self.report("и", f"gone {kind}: the memberships grew by {grew}, the write says it enrolled {cm['counts']['students_enrolled']}", path)
        if kind == "seat":      # 55.3 (в): the freed seat is TAKEN - a row of the full group that was «no seats» in the preview and has the seat now is enrolled (a membership of the database), the others stay «no seats»
            full_rows = [r for r in range(2, len(sc.rows) + 2) if sc.rows[r - 2][2] == "C" and was.get(r) == "GROUP_FULL"]
            took = [r for r in full_rows if r not in got]
            in_c = lambda snap: sum(1 for v in snap.values() if "C" in v[2])      # noqa: E731
            if in_c(after) - in_c(before) != len(took):
                self.report("и", f"gone seat: rows {took} of 9-А are enrolled but the memberships of 9-А grew by {in_c(after) - in_c(before)}", path)
            if full_rows and free > 0 and not took:
                self.report("и", f"gone seat: {free} seat(s) of 9-А are free, rows {full_rows} were «no seats» in the preview and none of them is enrolled now (they are {sorted((r, got.get(r)) for r in full_rows)})", path)
            if len(took) > free:
                self.report("и", f"gone seat: {free} seat(s) of 9-А are free and {len(took)} rows of 9-А are enrolled: {took}", path)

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
def gone_kinds(sc: Scenario) -> List[str]:
    """58.2: the kinds of «the obstacle that is gone» a scenario can show: the lesson of 7-Б ends (the lesson is open and the file has a row of 7-Б), a seat of the full 9-А is freed (the file has a row of 9-А)."""
    if sc.fresh:
        return []
    return (["lesson"] if sc.lesson and any(g == "A" for _n, _p, g in sc.rows) else []) + (["seat"] if any(g == "C" for _n, _p, g in sc.rows) else [])


def race_possible(sc: Scenario, kind: str) -> bool:
    """58.2: from the scenario alone: can the race of this kind be made in its world?  A lesson - there is a group of the file where none is open (A has one when the scenario says so); the seats - a group of the file that is not the full 9-А (C is
    3 of 3); an archived group - any row; a candidate archived - a student of the centre who is not archived; a candidate moved - a student of the centre who is in 7-Б or 8-В."""
    groups = {g for _n, _p, g in sc.rows}
    if not sc.rows or sc.fresh:      # a world without groups has no race (the groups of the file do not exist yet)
        return False
    return {"lesson": any(not (g == "A" and sc.lesson) for g in groups), "seats": bool(groups & {"A", "B"}), "group_archived": True,
            "candidate_archived": any(wh != "arch" for _n, _p, wh in sc.centre), "candidate_moved": any(wh in ("A", "B") for _n, _p, wh in sc.centre)}[kind]


M_KINDS = ("lost", "cut", "moved", "late", "edit_phone", "edit_name", "race", "gone", "same", "undo", "own", "cut_groups")      # the kinds of the writes of the rule (м)


def expected_cases(part: int) -> Dict[str, int]:
    """58.2: from the generator alone (the seed is fixed, the base is not read): how many cases of every kind THIS part must account for.  ``race_<kind>``: the scenarios whose number has the remainder of that kind (``index % 5``) - ALL of
    them; ``race_possible_<kind>``: of them, those where the race can be made in the world (``race_possible``); ``gone_<kind>``: the scenarios that have the kind of the obstacle that is gone.  The test: made + not possible + refused is the
    first number, and what was made is exactly the possible ones less the refused ones (a refusal of the product's own transfer is counted, never silent)."""
    out: Dict[str, int] = defaultdict(int)
    for index, sc in enumerate(generate(random.Random(SEED), SCENARIOS)):
        if index % PARTS != part - 1:
            continue
        kind = RACE_KINDS[index % len(RACE_KINDS)]
        out["race_" + kind] += 1
        out["race_possible_" + kind] += int(race_possible(sc, kind))
        for gone in gone_kinds(sc):
            out["gone_" + gone] += 1
    return dict(out)


def run_sweep(pg_session, part: int) -> Dict[str, Any]:
    """One PART of the sweep (1..PARTS): the scenarios whose number has the remainder ``part - 1`` of ``PARTS``; the sample of all the parts is the one ``generate`` makes from the seed."""
    started = time.time()
    scenarios = generate(random.Random(SEED), SCENARIOS)
    violations: List[Dict[str, Any]] = []
    stats: Dict[str, int] = defaultdict(int)
    for index, sc in enumerate(scenarios):
        if index % PARTS != part - 1:
            continue
        t0 = time.time()
        walker = World(pg_session, sc, f"sw{index}", violations, stats)
        paths: List[List[Tuple[int, str, str]]] = []
        root = {"plan_token": "", "answers": {}}
        walker.walk(root, [], paths, walker.rng, "req", LEAVES_PER_SCENARIO)
        body = walker.prev(root)
        walker.check_defaults(body, {}, walker.facts0, "б", [])
        walker.probe_actions(body, {**root, "plan_token": body["plan_token"]}, [])
        if body["counts"]["students_pending"] > 0:      # 43.1: a row in a group that cannot take it now is listed and required but waits for nothing - the write skips it by the words of its group; only a row that really waits stops the write
            walker.probe_pending({**root, "plan_token": body["plan_token"]}, [])
        defaults = [e for e in body["review"] if e["chosen_by"] == "default" and len(e["options"]) > 1]
        if defaults and paths:      # a path that changes a default: the person may always say «another student»
            e = defaults[0]
            for o in e["options"]:
                if o["key"] != e["chosen"]:
                    walker.walk(Walker.put({**root, "plan_token": body["plan_token"]}, e["row"], "who", o["key"], e["row_key"]), [(e["row"], "who", option_label(e, o["key"]))], paths, walker.rng, "req", LEAVES_PER_SCENARIO + 2)
                    break
        stats["t_walk"] += int((time.time() - t0) * 1000)
        if not paths:      # a scenario the walk gives no path: counted, and the test of the part requires none (58.2: every case of the generator is made or counted)
            stats["no_paths"] += 1
        race_kind = RACE_KINDS[index % len(RACE_KINDS)]
        race_path = (index // len(RACE_KINDS)) % len(paths) if paths else -1
        gone_path = min(1, len(paths) - 1) if paths else -1
        for k, path in enumerate(paths):
            t0 = time.time()
            world = World(pg_session, sc, f"sw{index}p{k}", violations, stats)      # the same file in a world of its own
            world.reported = walker.reported
            decisions, pv = world.replay(path)
            stats["paths"] += 1
            world.check(decisions, pv, path)
            stats["t_path"] += int((time.time() - t0) * 1000)
            t0 = time.time()
            if k % 9 == 2 and sc.rows and not sc.fresh:
                other = World(pg_session, sc, f"sw{index}c{k}", violations, stats)
                other.reported = walker.reported
                d2, pv2 = other.replay(path)
                other.probe_changed(d2, pv2, path)
            if k % 4 == 1 and sc.centre and not sc.fresh:      # 58.1 (а): a neighbour moves a student of the centre: the keys of the rows that changed must move
                other = World(pg_session, sc, f"sw{index}n{k}", violations, stats)
                other.reported = walker.reported
                d2, pv2 = other.replay(path)
                other.probe_neighbour(d2, pv2, path)
            if k % 6 == 3 and sc.rows:      # 58.1 (а): a write cut in half and the rule (л): the answers of the rows that were not reached survive
                other = World(pg_session, sc, f"sw{index}x{k}", violations, stats)
                other.reported = walker.reported
                d2, pv2 = other.replay(path)
                stats["л_cut_planned"] += 1
                spots = sorted({0, len(sc.rows) // 2, len(sc.rows) - 1})      # 62.4: the write is cut before the first row, in the middle, before the last
                other.probe_cut(d2, pv2, path, spots[k // 6 % len(spots)])
            if k == race_path and sc.fresh:
                stats["race_na_" + race_kind] += 1
            if k == race_path and not sc.fresh:      # 43.3: the race between the preview and the write; ONE kind a scenario (58.2: the number of the cases is counted from the generator, without the base)
                other = World(pg_session, sc, f"sw{index}r{k}", violations, stats)
                other.reported = walker.reported
                d2, pv2 = other.replay(path)
                was = stats["race_" + race_kind]
                other.probe_race(race_kind, d2, pv2, path)
                if stats["race_" + race_kind] == was:      # not made: either the world does not allow it (``race_possible``) or the product refused the change itself - counted both ways, never silent
                    stats["race_refused_" + race_kind if race_possible(sc, race_kind) else "race_na_" + race_kind] += 1
            if k == gone_path:      # 51.3: the obstacle that is gone, once for every kind the scenario has
                for kind in gone_kinds(sc):
                    other = World(pg_session, sc, f"sw{index}g{k}{kind}", violations, stats)
                    other.reported = walker.reported
                    d2, pv2 = other.replay(path)
                    was = stats["gone_" + kind]
                    other.probe_gone(kind, d2, pv2, path)
                    stats["gone_refused_" + kind] += int(stats["gone_" + kind] == was)      # the freeing was refused by the product (the transfer): counted, never silent
            if k % 8 == 1 and not sc.fresh:
                other = World(pg_session, sc, f"sw{index}w{k}", violations, stats)
                other.reported = walker.reported
                d2, pv2 = other.replay(path)
                other.probe_who_changed(d2, pv2, path)
                if sc.centre:      # 62.2: the card of a student of the centre is edited (the phone, then the name): the old answers go to the write; the world is as the previous probe left it (a refused write changes nothing)
                    other.probe_edit(d2, pv2, path, "phone" if k % 16 == 1 else "name")
            if sc.fresh and k == 0:      # S-V5 (а): the write is cut while the groups of the file are made (after none, after the first)
                for after_groups in (0, 1):
                    other = World(pg_session, sc, f"sw{index}q{k}{after_groups}", violations, stats)
                    other.reported = walker.reported
                    d2, pv2 = other.replay(path)
                    other.probe_cut_groups(d2, pv2, path, after_groups)
            if k % 8 == 5:      # 62.4: a neighbour writes the SAME file (with the answers of another path), then the old answers and the state before «Отменить»
                other = World(pg_session, sc, f"sw{index}s{k}", violations, stats)
                other.reported = walker.reported
                d2, pv2 = other.replay(path)
                other_path = paths[(k + 1) % len(paths)]
                od, _opv = other.replay(other_path)
                other.probe_same_file(d2, pv2, path, other_path, od)
            if k % 8 == 3:      # 62.1 (3): the person changes his own answer and the question of a row that follows goes away
                other = World(pg_session, sc, f"sw{index}o{k}", violations, stats)
                other.reported = walker.reported
                d2, pv2 = other.replay(path)
                other.probe_own_answer(d2, pv2, path)
            stats["t_probe"] += int((time.time() - t0) * 1000)
        stats["scenarios"] += 1
    # (е) the order of the rows does not change the set of the reachable outcomes
    small = [sc for sc in scenarios if 2 <= len(sc.rows) <= 3 and not sc.seat and not sc.money][:PERMUTED]      # a seat for two rows and the payments of the rows are decided by the order on purpose (36.6): they have their own checks
    for index, sc in enumerate(small):
        if index % PARTS != part - 1:
            continue
        forward, backward = World(pg_session, sc, f"pf{index}", violations, stats), World(pg_session, sc.reversed(), f"pb{index}", violations, stats)
        a, b = forward.outcomes(PERMUTED_LEAVES), backward.outcomes(PERMUTED_LEAVES)
        stats["permuted"] += 1
        if a is None or b is None:
            stats["permuted_capped"] += 1
            continue
        if a != b:
            forward.report("е", f"the set of the reachable outcomes changes with the order of the rows: {len(a)} outcomes, {len(b)} in the reverse order; only in the file order {sorted(a - b, key=repr)[:2]}; only in the reverse order {sorted(b - a, key=repr)[:2]}", [])
    races, kinds = sum(stats["race_" + k] for k in RACE_KINDS), ", ".join(k + " " + str(stats["race_" + k]) for k in RACE_KINDS)
    stats["seconds"] = int(time.time() - started)
    gone = ", ".join(f"{k} {stats['gone_' + k]} из {stats['gone_' + k] + stats['gone_refused_' + k]}" for k in GONE_KINDS)
    summary = f"часть {part} из {PARTS}: сценариев {stats['scenarios']}, путей (сценарий × ответы) {stats['paths']}, записей {stats['commits']}, предпросмотров {stats['previews']}, перестановок {stats['permuted']} (не сошлось по размеру {stats['permuted_capped']}), гонок {races} ({kinds}), препятствие исчезло {sum(stats['gone_' + k] for k in GONE_KINDS)} ({gone}), без пути ответов {stats['no_paths']}, обрыв записи {stats['л_cut']}, сосед сдвинул ученика {stats['л_neighbour']}, «л»: ответ «Новый» дошёл до повторной записи {stats['л_kept_new']}, «строка N» {stats['л_kept_row']}, секунд {time.time() - started:.0f} (обход {stats['t_walk'] // 1000}, пути {stats['t_path'] // 1000}, пробы {stats['t_probe'] // 1000})"
    report = os.environ.get("IDENTITY_SWEEP_REPORT_DIR")      # the parts are separate processes: each leaves its own file, ``scripts/identity_sweep_report.py`` collects them into one report
    if report:
        os.makedirs(report, exist_ok=True)
        with open(os.path.join(report, f"part{part}.json"), "w", encoding="utf-8") as f:
            json.dump({"part": part, "head": head_of_tree(), "summary": summary, "stats": dict(stats), "violations": [{k: v for k, v in x.items() if k != "sig"} for x in violations]}, f, ensure_ascii=False, indent=1)
    return {"violations": violations, "stats": dict(stats), "summary": summary}


def head_of_tree() -> str:
    """The head the part was run on (+ ``dirty`` when the tree has changes): the numbers of a part belong to ONE commit (S-V6)."""
    import subprocess

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        run = lambda *a: subprocess.run(["git", "-C", root, *a], capture_output=True, text=True, timeout=20, check=True).stdout.strip()      # noqa: E731
        return run("rev-parse", "HEAD") + ("+dirty" if run("status", "--porcelain", "--untracked-files=no") else "")
    except Exception:  # noqa: BLE001 - a build without git: the part still runs
        return "unknown"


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


RESULTS: Dict[int, Dict[str, Any]] = {}


def swept(part: int, pg_session, clock) -> Dict[str, Any]:
    """The part runs ONCE per process: the tests of a part (the size and one per rule) read the same result."""
    if part not in RESULTS:
        clock.set("2026-10-21 14:00")
        RESULTS[part] = run_sweep(pg_session, part)
    return RESULTS[part]


# 58.1, 58.2: the numbers of a part are EXACT - the seed is fixed and the product is deterministic, so a case that disappears (the generator, the walk or a probe stopped giving it) turns the test red.  ``(л)``: how many times a kept
# answer «Новый» / «строка N» reaches the write of the repeat, how many writes were cut, how many times a neighbour moved a student; ``refused``: the cases the world allows but the product's own change (the transfer) refused;
# 64: there is no ``held`` counter any more - a question of a repeat that the rule (д) does not name is a violation on every path (the candidates of a row are those of its LINK, 64).
# S-V (62.2): the numbers are of EIGHT parts (400 scenarios, 2289 paths).  Against the six parts of S-T (the sums «Новый» 36, «строка N» 220) the sums are «Новый» 8, «строка N» 207: the key of a row now carries the inputs of the whole link and the cells of the row (62.2), the server drops
# every answer whose key moved (62.1), so a kept answer reaches the repeat less often; «Новый» (a row with a link, whose key moves with the first write) suffers most.  The cases of «Новый» are held by (м): its writes send every old answer with its old key.  The counters of (м): ``м_refused`` / ``м_accepted`` and the kinds of the writes.
PINNED: Dict[int, Dict[str, int]] = {
    1: {'race_refused_candidate_moved': 0, 'л_kept_new': 3, 'л_kept_row': 28, 'л_cut': 19, 'л_cut_missed': 11, 'л_neighbour': 35, 'м_refused': 323, 'м_accepted': 119, 'м_late': 28, 'м_edit_phone': 21, 'м_edit_name': 8, 'м_race': 38, 'м_gone': 9, 'м_same': 24, 'м_undo': 24, 'м_own': 24, 'м_na_own': 5, 'м_na_edit': 4, 'м_with_new': 233, 'г_buttons': 140, 'г_btn_they': 8, 'г_btn_same': 2, 'г_btn_new': 130, 'и_opt_to_req': 3},
    2: {'race_refused_candidate_moved': 0, 'л_kept_new': 3, 'л_kept_row': 17, 'л_cut': 23, 'л_cut_missed': 5, 'л_neighbour': 22, 'м_refused': 303, 'м_accepted': 102, 'м_late': 23, 'м_edit_phone': 22, 'м_edit_name': 5, 'м_race': 40, 'м_gone': 9, 'м_same': 21, 'м_undo': 21, 'м_own': 20, 'м_na_own': 6, 'м_na_edit': 0, 'м_with_new': 222, 'г_buttons': 200, 'г_btn_they': 16, 'г_btn_same': 10, 'г_btn_new': 174, 'и_opt_to_req': 4},
    3: {'race_refused_candidate_moved': 1, 'л_kept_new': 1, 'л_kept_row': 10, 'л_cut': 14, 'л_cut_missed': 4, 'л_neighbour': 17, 'м_refused': 217, 'м_accepted': 83, 'м_late': 16, 'м_edit_phone': 19, 'м_edit_name': 3, 'м_race': 34, 'м_gone': 10, 'м_same': 13, 'м_undo': 13, 'м_own': 14, 'м_na_own': 2, 'м_na_edit': 3, 'м_with_new': 172, 'г_buttons': 145, 'г_btn_they': 10, 'г_btn_same': 4, 'г_btn_new': 131, 'и_opt_to_req': 6},
    4: {'race_refused_candidate_moved': 1, 'л_kept_new': 3, 'л_kept_row': 26, 'л_cut': 22, 'л_cut_missed': 8, 'л_neighbour': 35, 'м_refused': 316, 'м_accepted': 126, 'м_late': 28, 'м_edit_phone': 24, 'м_edit_name': 8, 'м_race': 38, 'м_gone': 10, 'м_same': 22, 'м_undo': 22, 'м_own': 27, 'м_na_own': 2, 'м_na_edit': 1, 'м_with_new': 240, 'г_buttons': 172, 'г_btn_they': 6, 'г_btn_same': 2, 'г_btn_new': 164, 'и_opt_to_req': 4},
    5: {'race_refused_candidate_moved': 0, 'л_kept_new': 2, 'л_kept_row': 19, 'л_cut': 22, 'л_cut_missed': 7, 'л_neighbour': 40, 'м_refused': 343, 'м_accepted': 104, 'м_late': 26, 'м_edit_phone': 23, 'м_edit_name': 11, 'м_race': 39, 'м_gone': 9, 'м_same': 22, 'м_undo': 22, 'м_own': 24, 'м_na_own': 1, 'м_na_edit': 0, 'м_with_new': 270, 'г_buttons': 166, 'г_btn_they': 6, 'г_btn_same': 2, 'г_btn_new': 158, 'и_opt_to_req': 3},
    6: {'race_refused_candidate_moved': 0, 'л_kept_new': 4, 'л_kept_row': 18, 'л_cut': 20, 'л_cut_missed': 12, 'л_neighbour': 37, 'м_refused': 358, 'м_accepted': 90, 'м_late': 25, 'м_edit_phone': 19, 'м_edit_name': 9, 'м_race': 41, 'м_gone': 7, 'м_same': 23, 'м_undo': 23, 'м_own': 26, 'м_na_own': 1, 'м_na_edit': 4, 'м_with_new': 265, 'г_buttons': 195, 'г_btn_they': 9, 'г_btn_same': 4, 'г_btn_new': 182, 'и_opt_to_req': 2},
    7: {'race_refused_candidate_moved': 1, 'л_kept_new': 3, 'л_kept_row': 16, 'л_cut': 23, 'л_cut_missed': 5, 'л_neighbour': 24, 'м_refused': 304, 'м_accepted': 104, 'м_late': 27, 'м_edit_phone': 19, 'м_edit_name': 7, 'м_race': 34, 'м_gone': 8, 'м_same': 21, 'м_undo': 21, 'м_own': 25, 'м_na_own': 2, 'м_na_edit': 2, 'м_with_new': 245, 'г_buttons': 197, 'г_btn_they': 9, 'г_btn_same': 4, 'г_btn_new': 184, 'и_opt_to_req': 2},
    8: {'race_refused_candidate_moved': 0, 'л_kept_new': 2, 'л_kept_row': 20, 'л_cut': 18, 'л_cut_missed': 7, 'л_neighbour': 27, 'м_refused': 301, 'м_accepted': 100, 'м_late': 24, 'м_edit_phone': 19, 'м_edit_name': 9, 'м_race': 34, 'м_gone': 7, 'м_same': 20, 'м_undo': 20, 'м_own': 23, 'м_na_own': 1, 'м_na_edit': 2, 'м_with_new': 238, 'г_buttons': 157, 'г_btn_they': 10, 'г_btn_same': 4, 'г_btn_new': 143, 'и_opt_to_req': 3},
    9: {'race_refused_candidate_moved': 0, 'л_kept_new': 1, 'л_kept_row': 17, 'л_cut': 17, 'л_cut_missed': 6, 'л_neighbour': 22, 'м_refused': 259, 'м_accepted': 98, 'м_late': 23, 'м_edit_phone': 18, 'м_edit_name': 7, 'м_race': 33, 'м_gone': 8, 'м_same': 17, 'м_undo': 17, 'м_own': 20, 'м_na_own': 2, 'м_na_edit': 0, 'м_with_new': 198, 'г_buttons': 159, 'г_btn_they': 11, 'г_btn_same': 2, 'г_btn_new': 146, 'и_opt_to_req': 5},
    10: {'race_refused_candidate_moved': 0, 'л_kept_new': 2, 'л_kept_row': 21, 'л_cut': 25, 'л_cut_missed': 10, 'л_neighbour': 40, 'м_refused': 384, 'м_accepted': 116, 'м_late': 30, 'м_edit_phone': 23, 'м_edit_name': 13, 'м_race': 39, 'м_gone': 10, 'м_same': 26, 'м_undo': 26, 'м_own': 28, 'м_na_own': 3, 'м_na_edit': 2, 'м_with_new': 311, 'г_buttons': 220, 'г_btn_they': 12, 'г_btn_same': 2, 'г_btn_new': 206, 'и_opt_to_req': 3},
    11: {'race_refused_candidate_moved': 0, 'л_kept_new': 4, 'л_kept_row': 22, 'л_cut': 20, 'л_cut_missed': 7, 'л_neighbour': 23, 'м_refused': 254, 'м_accepted': 120, 'м_late': 23, 'м_edit_phone': 19, 'м_edit_name': 6, 'м_race': 34, 'м_gone': 6, 'м_same': 14, 'м_undo': 14, 'м_own': 24, 'м_na_own': 1, 'м_na_edit': 1, 'м_with_new': 176, 'г_buttons': 137, 'г_btn_they': 7, 'г_btn_same': 2, 'г_btn_new': 128, 'и_opt_to_req': 2},
    12: {'race_refused_candidate_moved': 0, 'л_kept_new': 2, 'л_kept_row': 22, 'л_cut': 7, 'л_cut_missed': 12, 'л_neighbour': 26, 'м_refused': 210, 'м_accepted': 99, 'м_late': 17, 'м_edit_phone': 18, 'м_edit_name': 5, 'м_race': 40, 'м_gone': 12, 'м_same': 13, 'м_undo': 13, 'м_own': 16, 'м_na_own': 1, 'м_na_edit': 0, 'м_with_new': 144, 'г_buttons': 82, 'г_btn_they': 10, 'г_btn_same': 2, 'г_btn_new': 70, 'и_opt_to_req': 5},
}      # S-V6 / REL-2 п.9: the numbers are pinned from the long run ``runC`` of the lead on ef213521 (twelve parts; the counters of the parts 2-4 were checked on fa5cdbc3: the same; the scenarios of S-V7 are in them), not from 6a021b1 (the failure of ``check_big_enough`` prints the numbers of the part it ran)


def check_big_enough(part: int, pg_session, clock) -> None:
    """A part holds its eighth of the sample: at least 75 % of its scenarios and its share of the paths (the whole: 300 scenarios and 1500 paths, 28.5), 3 permuted files (24 of all), and (58.2) EXACTLY the cases the generator promises:
    ``expected_cases`` counts them from the seed without the base; of every kind of the races of 43.3 (one scenario - one race of the kind of its number) the made ones + the refused ones are exactly the scenarios where the world allows the
    race (``race_possible``) and the others are counted as not possible; the obstacle that is gone (51.3) is made for every scenario that has it; no scenario is without a path of answers."""
    r = swept(part, pg_session, clock)
    st, promised = r["stats"], expected_cases(part)
    assert st["scenarios"] >= SCENARIOS // PARTS * 3 // 4 and st["paths"] >= 1500 // PARTS, r["summary"]
    assert st["permuted"] >= 3 and st["permuted_capped"] <= st["permuted"] // 2, r["summary"]
    assert st.get("no_paths", 0) == 0, f"{st.get('no_paths', 0)} scenarios have no path of answers: {r['summary']}"
    for kind in RACE_KINDS:
        want, possible = promised.get("race_" + kind, 0), promised.get("race_possible_" + kind, 0)
        made, refused, na = st.get("race_" + kind, 0), st.get("race_refused_" + kind, 0), st.get("race_na_" + kind, 0)
        assert made + refused == possible and na == want - possible, f"race {kind}: the generator promises {want} cases, {possible} possible; made {made}, refused {refused}, not possible {na}: {r['summary']}"
    for kind in GONE_KINDS:
        want, made, refused = promised.get("gone_" + kind, 0), st.get("gone_" + kind, 0), st.get("gone_refused_" + kind, 0)
        assert made + refused == want, f"gone {kind}: the generator promises {want} cases; made {made}, refused {refused}: {r['summary']}"
    assert all(st.get(key, 0) == 0 for key in st if key.split("_")[0] in ("race", "gone") and key.split("_")[1] not in ("na", "refused") and key[key.index("_") + 1:] not in RACE_KINDS + GONE_KINDS), r["summary"]      # no case of a kind nobody promised
    kinds = {k: st.get("м_" + k, 0) for k in M_KINDS}      # 62.4 (4): the cases of the rule (м) are counted EXACTLY: the numbers that the other counters of the same part promise (a write after the write that was lost = every path; the cut writes = the cut writes of (л); the moved
    assert kinds["lost"] == st["paths"] and kinds["cut"] == st.get("л_cut", 0) and kinds["moved"] == st.get("л_neighbour", 0), f"the cases of (м) do not match the cases they ride on: {kinds}; paths {st['paths']}, cut {st.get('л_cut', 0)}, moved {st.get('л_neighbour', 0)}: {r['summary']}"      # the moved ones of (л) are the moved candidates of (м)
    assert st.get("л_cut", 0) + st.get("л_cut_missed", 0) == st.get("л_cut_planned", 0), f"the cuts: made {st.get('л_cut', 0)} + the cut point not reached {st.get('л_cut_missed', 0)} are not the planned {st.get('л_cut_planned', 0)}: {r['summary']}"      # 62.4: a cut is a write that WAS cut; the write that enrolled fewer rows than the cut point is counted apart
    assert all(kinds[k] > 0 for k in M_KINDS), f"a kind of the writes of (м) is not made in the part: {kinds}: {r['summary']}"
    assert st.get("м_writes", 0) == sum(kinds.values()) == st.get("м_refused", 0) + st.get("м_accepted", 0), f"the writes of (м) {st.get('м_writes', 0)} are not refused {st.get('м_refused', 0)} + accepted {st.get('м_accepted', 0)} = the sum of the kinds {sum(kinds.values())}: {r['summary']}"
    assert st.get("м_with_new", 0) > 0 and st.get("л_kept_new", 0) > 0, f"a write of (м) with the answer «Новый» ({st.get('м_with_new', 0)}) and a kept «Новый» of (л) ({st.get('л_kept_new', 0)}) must be in EVERY part: {r['summary']}"      # 268: not zero in any part
    assert st.get("г_buttons", 0) > 0, f"the mass buttons were not pressed in the part: {r['summary']}"
    assert all(st.get(k, 0) > 0 for k in ("г_btn_they", "г_btn_same", "г_btn_new")), f"each mass button («Это они», «Это одни и те же», «Новые ученики») must be pressed in EVERY part: {dict((k, st.get(k, 0)) for k in ('г_btn_they', 'г_btn_same', 'г_btn_new'))}: {r['summary']}"      # S-V6 (73.2)
    pinned = PINNED.get(part)      # S-V6: the numbers are NOT pinned yet - the lead pins them after the long run of the twelve parts (the sweep changed: the cards of the centre have classes, the guesses, «ля», the narrowed obstacles); ``PINNED`` empty = only the promises above
    if pinned is not None:
        got = {k: st.get(k, 0) for k in pinned}
        assert got == pinned, f"the exact numbers of part {part} moved: {got} instead of {pinned}: {r['summary']}"


RULES = ["а", "б", "в", "г", "д", "д2", "е", "ж", "з", "и", "к", "л", "м"]


def check_rule(part: int, rule: str, pg_session, clock) -> None:
    r = swept(part, pg_session, clock)
    found = [v for v in r["violations"] if v["rule"] == rule]
    assert not found, f"\n{r['summary']}\n" + render(found)
