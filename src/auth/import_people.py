"""«Это он или другой?» in the import - the SIMPLE variant (ALGO-80 step 5, SPEC 29, 34, 43): who the student rows of the file are and what each row becomes.

``resolve`` is ONE path for the preview and the write: the same file and the same ``decisions`` give the same counters, skips, list and rows to write.  It does not write.  The order of the work (34.11, 43.2):
 1. LINKS - the connected components of the rows of the file and the students of the centre joined by ``name_keys.similarity``; a class of rule 2 = the rows with one strict key and one phone;
 2. the ONE STATIC CLASSIFICATION of every row (``_prepare``): rule 1 one live student of the centre with the same strict key and phone (live ones first, then one archived) = he; rule 2 a row above with the same strict
    key and phone = the same person; rule 3 nobody similar (no student in the link, no row above) = a new student; rule 4 otherwise the person is ASKED: a student of the link, a row of the link ABOVE, «Новый ученик»;
    the default «Это он» (36.1, 36.2, 38) is the MATCHING of the rows of a link in one group to the students of the link already in it.  The options, the rule, the default and the token read THIS and nothing else;
    it knows the ARCHIVE of a group (it hides a row) and no lesson, no seat (43.1: they are temporary and are read at the outcome only);
 3. the FINAL PERSON of a row (the chain «тот же, что строка N» is followed up to a student of the centre or a new student; the answer, else the default);
 4. the OUTCOMES in the order of the file (``_outcome`` decides, ``_record`` counts and writes the lines of the plan): a repeat of a person in one group, an archived student, «already in the group» (before the obstacles of
    the group), the obstacles of the group, the rule 5 (a student who has another living group by then - also the one an earlier row of this file gives him - needs the consent ``add:<his id>``), the enrolment;
 5. ``review``, ``situations`` (``import_review_view``) and the ``plan_token`` (a hash of the file and of the classification of EVERY row WITHOUT the answers).
Every text is the server's (LESSONS 143, ``import_review_texts``)."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from . import import_review_texts as rt
from . import issued_check
from .import_centre import Centre
from .import_review_texts import student_name
from .import_review_view import ReviewView
from .import_service import SHEET_STUDENTS
from .models import Group, Student
from .name_keys import SPELLING, Readings, extra_words_only, phone_key, readings
from .ops_schemas import ImportDecisions, ReviewAnswerIn, ReviewRow, Situation

SAME_PERSON_ACTION = "import_same_student"      # the action of the journal row (30 characters at most)
OTHER_PERSON_ACTION = "import_other_student"
Person = Tuple[str, Any]      # ("s", Student) a student of the centre | ("n", "p<row>") a new student named by its first row
Gate = Optional[Tuple[str, Dict[str, Any]]]


def hid(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def agree(phone_a: Optional[str], phone_b: Optional[str], class_a: Optional[int], class_b: Optional[int], gap: int = 1) -> bool:
    """Two people are NOT contradicted by their cells: a phone one side lacks or both have equal, and a class that is missing or differs by ``gap`` at most (theory §5 (б))."""
    return (phone_a is None or phone_b is None or phone_a == phone_b) and (class_a is None or class_b is None or abs(class_a - class_b) <= gap)


@dataclass
class Row:
    """One student row of the file with what the plan knows about it."""

    item: Dict[str, Any]
    row: int
    full: str
    rd: Readings      # the readings of the name (IMPORT_NAMES_THEORY §8): ``name_keys.similarity`` is the ONE rule of «written otherwise»; its ``strict`` is THE strict key of the row
    pk: Optional[str]
    gkey: str
    gname: str
    group: Optional[Group]
    target: Optional[Dict[str, Any]]
    link_students: List[Student] = field(default_factory=list)      # the students of the centre of the link, in the order of their cards
    link_rows: List["Row"] = field(default_factory=list)      # the other rows of the link
    direct: Dict[Any, str] = field(default_factory=dict)      # the students of the centre this row is alike to DIRECTLY (not through a link) -> the degree (``name_keys.SPELLING`` / ``GUESS``)
    direct_rows: Dict[int, str] = field(default_factory=dict)      # the same for the other rows of the file: the number of the row -> the degree
    mates: List["Row"] = field(default_factory=list)      # the rows of rule 2: the same strict key and the same phone (this row included), by the number of the row
    sure: Optional[Student] = None      # rule 1
    leader: Optional["Row"] = None      # rule 2: the row whose person this row is
    gate: Gate = None      # the PERMANENT obstacle of the group (its archive): a row that is asked is hidden by it (43.1: a lesson and the seats are read at the outcome only)
    default: Optional[Student] = None      # 36.1: the student the matching gives the row (the person «already in the group»)
    ncompat: int = 0      # the number of the students the row may take as a DEFAULT in its pair (38.1: a default with ONE may be offered as «строка N»)
    over: bool = False      # the pair has more rows than students (the hint of 36.3 (2))
    similar_in_group: bool = False      # a live student of the link who is alike to the row (a SPELLING, not a guess) and not contradicted by the phone is in the group of the row (the words of 38.6)
    inherits: Optional["Row"] = None      # 38.1 (в): the first row of the class whose default this row took
    link: int = -1
    hidden: bool = False
    options: List[Dict[str, Any]] = field(default_factory=list)      # the options of the row, in the order of the screen: {"key", "student"} | {"key", "row"} | {"key": "new"} (the words are ``import_review_view``'s)
    rule: int = 3      # the static rule 1-4
    person: Optional[Person] = None
    chosen: Optional[str] = None
    chosen_by: Optional[str] = None


@dataclass
class Resolved:
    students: List[Dict[str, Any]] = field(default_factory=list)
    review: List[ReviewRow] = field(default_factory=list)
    situations: List[Situation] = field(default_factory=list)
    plan_token: str = ""
    added_to: Dict[Any, Group] = field(default_factory=dict)
    invalid: Optional[Tuple[int, str]] = None      # the first row whose answer is not one of its options (34.5), or an answer of a row that is not a row of the file (62.1): the write is ``QUESTIONS_INVALID``
    dropped: List[int] = field(default_factory=list)      # 62.1 (2): the rows whose answer carries a stale ``key`` (not the present ``row_key`` of the row) - not counted; the preview says them, the write refuses by them; sorted


class Resolver:
    def __init__(self, plan: Any, db: Session, org_id: Any, rows: List[Dict[str, Any]], *, org_groups: Dict[str, Group], group_by_key: Dict[str, Dict[str, Any]],
                 live_of: Callable[[List[Any]], Dict[Any, List[Group]]], occupancy: Dict[Any, int], busy: Set[Any], file_hash: str, today: date,
                 decisions: Optional[ImportDecisions], money_mode: str) -> None:
        self.plan = plan
        self.org_groups, self.group_by_key = org_groups, group_by_key
        self.occupancy, self.busy = occupancy, busy      # the seats taken by group, the groups with an open lesson (read once for the whole file)
        self.c = Centre(db, org_id, live_of, today)      # the students of the centre: keys, living groups, history
        self.file_hash, self.today, self.money_mode = file_hash, today, money_mode      # 51.4: the right to enter money (read / closed / none) is in the token: the plan reads the cells of the opening only with it
        self.answers: Dict[str, ReviewAnswerIn] = dict(decisions.answers) if decisions else {}      # ``_drop_stale`` leaves only the answers of the versions of their rows that stand
        self.keys: Dict[int, str] = {}      # the ``row_key`` of EVERY row of the file (62.1: not only of the rows of the list), read once after ``_prepare``
        self.descriptors: Dict[int, List[Any]] = {}
        self.out = Resolved()
        self.rows = [self._row(item) for item in rows]
        self.by_no = {st.row: st for st in self.rows}
        self.planned_seats: Dict[str, int] = {}
        self.planned: Dict[str, List[str]] = defaultdict(list)      # person -> the names of the groups the rows of THIS file put him in
        self.seen: Dict[str, Set[str]] = defaultdict(set)      # person -> keys of the groups of the rows already handled
        self.first_row: Dict[Tuple[str, str], int] = {}
        self.duplicates: Dict[int, List[int]] = defaultdict(list)      # the row of a person -> the later rows of the same person and group (their words are in its ``result``)
        self.multi: Set[str] = set()
        self.first_enrolled: Dict[str, Row] = {}      # a new person -> the row that made his card
        self.invalid_rows: Set[int] = set()
        self.enrolled_rows: Set[int] = set()      # the rows that enrolled (36.6: the payment of the upper row of a repeat is written)
        self.money_unwritten = 0      # 36.7: the rows «already in the group» that carry a payment or a debt
        self.cards: Dict[int, Tuple[Row, Dict[str, Any]]] = {}      # the rows of the list with the outcome of each
        self.waiting: List[Row] = []      # the rows that wait for the answer of another row
        self.needed: Set[int] = set()      # 43.1: the rows without an answer that a row waiting for them refers to («Тот же, что строка N»): they stay required though their own group cannot take them now

    @staticmethod
    def pid(person: Person) -> str:
        return str(person[1].id) if person[0] == "s" else person[1]

    # ------------------------------------------------------------------------------------------------------------------ the directory
    def _row(self, item: Dict[str, Any]) -> Row:
        target = self.group_by_key.get(item["key"])
        group = target["group"] if target else self.org_groups.get(item["key"])
        name = group.name if group is not None else item["group_name"].strip()
        return Row(item=item, row=item["row"], full=f"{item['last']} {item['first']}", rd=readings(item["last"], item["first"]),
                   pk=phone_key(item["phone"]), gkey=item["key"], gname=name, group=group, target=target)

    def inside(self, st: Row) -> List[Student]:
        """The LIVING students of the link of the row who are in the group of the row now (43.2: the one place that says it)."""
        return [s for s in st.link_students if s.status != "archived" and self.c.in_group(s, st.group)]

    # ------------------------------------------------------------------------------------------------------------------ 2. the static classification
    def _gate(self, st: Row, *, permanent: bool = False) -> Gate:
        """The obstacle of the group of the row - read in ONE place.  Its archive is PERMANENT (``permanent=True`` stops there: it hides a row); an open lesson and no seat (the seats the rows above took in this file count)
        are TEMPORARY: only the outcome of a row asks for them (43.1)."""
        group = st.group
        if group is not None and group.status != "active":
            return "GROUP_ARCHIVED", {}
        if permanent:
            return None
        if group is not None and group.id in self.busy:
            return "LESSON_IN_PROGRESS", {}
        limit = group.max_students if group is not None else (st.target["max"] if st.target else 30)
        if limit is None:
            return None
        taken = (self.occupancy.get(group.id, 0) if group is not None else 0) + self.planned_seats.get(st.gkey, 0)
        return ("GROUP_FULL", {"limit": limit, "taken": taken}) if taken >= limit else None

    def near(self, st: Row, s: Student) -> bool:
        """The row and the student are alike DIRECTLY (any degree, ``name_keys.similarity``) and the phones do not contradict (one side has none, or they are equal)."""
        spk = self.c.spk[s.id]
        return s.id in st.direct and (st.pk is None or spk is None or st.pk == spk)

    def default_ok(self, st: Row, s: Student) -> bool:
        """36.1 (а, б, в), theory §6: the DEFAULT «это он» only for an equal STRICT key, or for the names that differ only by extra words with an equal non-empty phone; a name written otherwise («ё» / «е» / «э», a patronymic,
        the Latin for the Cyrillic) is a question, never a default."""
        if not self.near(st, s):
            return False
        sstrict = self.c.srd[s.id].strict
        return st.rd.strict == sstrict or (st.pk is not None and st.pk == self.c.spk[s.id] and extra_words_only(st.rd.strict, sstrict))

    # ------------------------------------------------------------------------------------------------------------------ the mass buttons (theory §5)
    def one_child(self, st: Row, other: Row, pk: Optional[str], level: Optional[int]) -> bool:
        """§5 (в): another row of the file that is alike to the same student (or row: ``pk``, ``level`` are HIS phone and class) and still does not make the button a doubt: the rows of rule 2 in ONE group are one row; the same strict key, the same class
        and phones that do not contradict each other AND the student (the class by one at most) in ANOTHER group are one child in two groups of the file."""
        if other in st.mates and other.gkey == st.gkey:
            return True
        return (other.gkey != st.gkey and other.rd.strict == st.rd.strict and other.item["class_level"] == st.item["class_level"] and agree(st.pk, other.pk, None, None)
                and agree(other.pk, pk, other.item["class_level"], level))

    def bulk_student(self, st: Row) -> Optional[Student]:
        """«Это они»: the student the button may put the row on - ONLY when (а) the row is alike to him DIRECTLY and not by a guess, (б) neither the phones nor the classes (by more than one) contradict, (в) no other row of the
        file is alike to him (the confirmed ones, the ones «already in the group» and the ones answered by hand count) and the row has no other alike student (the archived ones count), (г) the person has not answered the row."""
        if st.chosen_by == "answer" or len(st.link_students) != 1:
            return None
        s = st.link_students[0]
        if s.status == "archived" or st.direct.get(s.id) != SPELLING or not agree(st.pk, self.c.spk[s.id], st.item["class_level"], s.class_level):
            return None
        return None if any(not self.one_child(st, r, self.c.spk[s.id], s.class_level) for r in self.c.rows_of[s.id] if r is not st) else s

    def bulk_row(self, st: Row) -> Optional[Row]:
        """«Это одни и те же»: the same conditions, where the «student» is the ONE row above, in ANOTHER group, with the same class; no other row of the file is alike to either of the two."""
        if st.chosen_by == "answer" or st.link_students:
            return None
        above = [o["row"] for o in st.options if "row" in o]
        if len(above) != 1:
            return None
        up = above[0]
        if st.direct_rows.get(up.row) != SPELLING or up.gkey == st.gkey or not agree(st.pk, up.pk, None, None) or st.item["class_level"] != up.item["class_level"]:
            return None
        for mine, other in ((st, up), (up, st)):
            if any(not self.one_child(mine, self.by_no[no], other.pk, other.item["class_level"]) for no in mine.direct_rows if no != other.row):
                return None
        return up

    def _match(self) -> None:
        """36.1, 36.2, 38.1, 38.2: for every pair (link, group) the rows (the first row of a class of rule 2 only) are matched to the live students of the link who are in the group and not taken by rule 1; no default at all when more rows
        may take a default of someone than there are students; the order of the match gives the most: (1) an equal non-empty phone, (2) the rows with a phone to the students without one, (3) the rows without a phone to any left;
        in a step the equal strict key first, then the earlier card; a row that may take more than one student and a row of its link in ANOTHER group has no default (the person says who)."""
        pairs: Dict[Tuple[int, Any], List[Row]] = defaultdict(list)
        for st in self.rows:
            if st.group is not None and st.sure is None and self.leads(st):
                pairs[(st.link, st.group.id)].append(st)
        for (link, gid), rows in pairs.items():
            first = rows[0]
            taken = {r.sure.id for r in self.rows if r.link == link and r.group is not None and r.group.id == gid and r.sure is not None}
            pool = [s for s in self.inside(first) if s.id not in taken]
            compat = {r.row: [s for s in pool if self.default_ok(r, s)] for r in rows}
            for r in rows:
                r.ncompat = len(compat[r.row])
            if sum(1 for c in compat.values() if c) > len(pool):      # more rows than students: every row of the pair asks, and says why (36.3 (2))
                for r in rows:
                    r.over = True
            if not pool or sum(1 for c in compat.values() if c) > len(pool):
                continue
            free = list(pool)
            got: Dict[int, Student] = {}

            def take(r: Row, wanted) -> None:
                options = [s for s in free if s in compat[r.row] and wanted(s)]
                if options:
                    best = min(options, key=lambda s: (r.rd.strict != self.c.srd[s.id].strict, self.c.order[s.id]))
                    got[r.row] = best
                    free.remove(best)

            for r in rows:
                if r.pk is not None:
                    take(r, lambda s, r=r: self.c.spk[s.id] == r.pk)
            for r in rows:
                if r.row not in got and r.pk is not None:
                    take(r, lambda s: self.c.spk[s.id] is None)
            for r in rows:
                if r.row not in got and r.pk is None:
                    take(r, lambda s: True)
            for r in rows:
                if r.row in got and not (r.ncompat > 1 and any(o.gkey != r.gkey for o in r.link_rows)):
                    r.default = got[r.row]

    def leads(self, st: Row) -> bool:
        """38.2: the row of a class of rule 2 that takes part in the matching - the first row of the class; when its group cannot take anybody and has no student of the link inside, the next one."""
        if len(st.mates) <= 1:
            return True
        lead = next((m for m in st.mates if not (m.gate is not None and not self.inside(m))), st.mates[0])
        return lead is st

    @staticmethod
    def first_in_group(r: Row) -> bool:
        """The rows of one class of rule 2 in ONE group are one row of that group (the first of them)."""
        return len(r.mates) <= 1 or next(m for m in r.mates if m.gkey == r.gkey) is r

    @staticmethod
    def offerable(r: Row) -> bool:
        """38.1 (а): a row that holds a default is offered to the other rows as «Тот же, что строка N» only when it has exactly ONE student it may take."""
        return r.default is None or r.ncompat == 1

    def offered(self, st: Row) -> List[Row]:
        """The rows above that the row may be the same person as: not a student of the centre by rule 1, not a repeat of a row above (rule 2), not hidden by an archived group, a row with a default only when it has ONE student."""
        return sorted((r for r in st.link_rows if r.row < st.row and r.sure is None and r.leader is None and not r.hidden and self.offerable(r)), key=lambda r: r.row)

    def _over(self, st: Row) -> bool:
        """36.3 (2), SPEC 40.1: the similar rows of the group (a class of rule 2 counts once) are more than the living students of the group the row can be (the ones that rule 1 took count too), OR the row is like
        the students of the group only through another row of the file (no student of the group is similar to it directly)."""
        if st.group is None:
            return False
        sims = [s for s in self.inside(st) if self.near(st, s)]
        near = [r for r in [st] + st.link_rows if r.group is not None and r.group.id == st.group.id and (r is st or r.row in st.direct_rows) and self.first_in_group(r)]
        if bool(sims) and len(near) > len(sims):
            return True
        inside = self.inside(st)
        return bool(inside) and not any(s.id in st.direct for s in inside)      # 40.1: the row is like the students of the group only through ANOTHER row of the file

    def _option_list(self, st: Row) -> List[Dict[str, Any]]:
        """The options of the row in the order of the screen: the live students of the link, the archived ones, the rows above, «Новый ученик» (the words: ``ReviewView.label``)."""
        out = [{"key": f"student:{s.id}", "student": s} for s in st.link_students if s.status != "archived"]
        out += [{"key": f"student:{s.id}", "student": s} for s in st.link_students if s.status == "archived"]
        return out + [{"key": f"row:{r.row}", "row": r} for r in self.offered(st)] + [{"key": "new"}]

    def _prepare(self) -> None:
        """The STATIC classification, once, from the top: the group obstacle that hides, the matching, then for every row its options, whether it is hidden (it would be asked and its archived group cannot take it, and the default
        does not settle it), the leader of its class (the first row of the class that is not hidden) and its rule.  The token, the options and the person all read this."""
        for st in self.rows:
            st.gate = self._gate(st, permanent=True)
            st.over = self._over(st)
            st.similar_in_group = any(self.near(st, s) and st.direct.get(s.id) == SPELLING for s in self.inside(st))      # a guess (Азиз — Азизжон) is the plain «no seats»: most likely another child
        self._match()
        for st in self.rows:
            st.options = self._option_list(st)
            asked = len(st.options) > 1
            st.hidden = st.sure is None and st.gate is not None and st.default is None and asked
            if st.sure is None and len(st.mates) > 1:
                st.leader = next((m for m in st.mates if m.row < st.row and not m.hidden and m.leader is None), None)
            st.rule = 1 if st.sure is not None else 2 if st.leader is not None else 4 if asked else 3

    # ------------------------------------------------------------------------------------------------------------------ 3. who the row is
    def _person(self, st: Row) -> None:
        if st.rule == 1:
            st.person = ("s", st.sure)
            return
        if st.rule == 2:
            st.person = st.leader.person
            st.inherits = st.leader if st.leader.chosen_by == "default" else None      # 38.1 (в): the default of the first row of the class
            return
        if st.hidden:
            return
        if st.rule == 3:      # nobody similar: a new student, no question
            st.person = ("n", f"p{st.row}")
            return
        given = self.answers.get(str(st.row))
        who = given.who if given is not None and given.who else None
        if who is not None and who not in {o["key"] for o in st.options}:
            self._invalid(st)
            who = None
        st.chosen, st.chosen_by = (who, "answer") if who is not None else ((f"student:{st.default.id}", "default") if st.default is not None else (None, None))
        if st.chosen is None:
            return
        picked = next(o for o in st.options if o["key"] == st.chosen)
        st.person = ("s", picked["student"]) if "student" in picked else (picked["row"].person if "row" in picked else ("n", f"p{st.row}"))

    def _invalid(self, st: Row) -> None:
        self.invalid_rows.add(st.row)
        self._invalid_at(st.row, st.row)

    def _invalid_at(self, order: int, label: Any) -> None:
        """The first (the lowest) row whose answer does not suit names the refusal (``label``: the number of the row, or the text of a key of ``answers`` that is no row)."""
        if self.out.invalid is None or order < self.out.invalid[0]:
            self.out.invalid = (order, rt.invalid_row(label))

    def _drop_stale(self) -> None:
        """SPEC 62.1 - ONE rule for the preview and the write, right after ``_prepare`` and before any person is chosen: (1) a key of ``answers`` that is not a student row of this file is ``QUESTIONS_INVALID`` (the answer is not
        counted); (2) an answer whose ``key`` is not the ``row_key`` of ITS row now - of ANY row of the file, a question or not - is stale: it is not counted and the row is in ``dropped``.  (3) a right key of a row that is no question in
        the plan counted WITH the answers of this request (the question went away by the person's own answer) is simply not read by ``_person`` / ``_consent`` - no refusal, no list; (4) a right key and an answer that is not an
        option of the row is ``QUESTIONS_INVALID`` there (``_person``, ``_consent``).  The keys do not depend on the answers: a key never changes by an answer of the person."""
        kept: Dict[str, ReviewAnswerIn] = {}
        for raw, given in self.answers.items():
            number = int(raw) if raw.isascii() and raw.isdigit() and str(int(raw)) == raw else None
            if number is None or number not in self.by_no:
                self._invalid_at(number if number is not None else 0, raw)
            elif given.key != self.keys[number]:
                self.out.dropped.append(number)
            else:
                kept[raw] = given
        self.out.dropped.sort()
        self.answers = kept

    # ------------------------------------------------------------------------------------------------------------------ 4. the outcomes
    @staticmethod
    def _skip(res: Dict[str, Any], code: str, text: Optional[str] = None, **ctx: Any) -> Dict[str, Any]:
        res.update(code=code, skip=(text, ctx))
        res["count"].append("students_unchanged" if code == "ALREADY_IN_GROUP" else "students_skipped")
        return res

    def _blocked(self, res: Dict[str, Any], st: Row, gate: Tuple[str, Dict[str, Any]]) -> Dict[str, Any]:
        """38.6: a row that has an alike student in the group (any degree, the phone not contradicting; and no default) is not «no seats»: the student is there."""
        return {**self._skip(res, gate[0], rt.GATE_SIMILAR if st.similar_in_group else None, **gate[1]), "gate": True, "similar": st.similar_in_group}

    def _consent(self, st: Row, student: Student) -> Tuple[Optional[str], bool]:
        """``("add" | "skip" | None, invalid)``: the second choice of the row; the consent is bound to THIS student (34.5)."""
        given = self.answers.get(str(st.row))
        value = given.second_group if given is not None else None
        if not value:
            return None, False
        if value == "skip":
            return "skip", False
        if value == f"add:{student.id}":
            return "add", False
        return None, True

    @staticmethod
    def _recognised(st: Row) -> bool:
        """16.10 / 43.4: the person ANSWERED «Это он» (a student, or a row that is one) for this row - or for the row of rule 2 that leads it: the journal of the card says so for each row that puts him in a group."""
        src = st.leader if st.leader is not None else st
        return src.chosen_by == "answer" and src.chosen is not None and src.chosen != "new"

    def _enrol(self, st: Row, res: Dict[str, Any], *, mode: str, existing: Optional[Student], person: Optional[str], base: List[Any]) -> Dict[str, Any]:
        self.planned_seats[st.gkey] = self.planned_seats.get(st.gkey, 0) + 1
        self.enrolled_rows.add(st.row)
        item = {**st.item, "existing": existing, "group_id": st.group.id if st.group is not None else None, "mode": mode, "base": base, "person": person,
                "same_note": existing is not None and self._recognised(st), "other_note": False}
        res["item"] = item
        res["count"].append("students_enrolled")
        if st.pk is not None:      # the same phone at a student with ANOTHER name: a calm line, never a question
            names = [student_name(s) for s in self.c.by_phone.get(st.pk, []) if s not in st.link_students and s.status != "archived"]      # 43.4: an archived student is not named
            if names:
                res["warns"].append(("Телефон", f"Этот телефон уже указан у {'ученика' if len(names) == 1 else 'учеников'} {rt.quoted(names[:3])}", "PHONE_SHARED"))
        return item

    def _new_person(self, st: Row, res: Dict[str, Any], who: str, follower: bool) -> None:
        if follower:
            self.multi.add(who)
            first = self.first_enrolled[who]
            if (first.item["class_level"], first.item["comment"]) != (st.item["class_level"], st.item["comment"]):      # the class and the comment are the first row's
                res["warns"].append(("Класс", f"Класс и комментарий взяты из строки {first.row} — в этой строке они другие", "PERSON_DATA_DIFFERS"))
        else:
            res["count"].append("students_new")
            self.first_enrolled[who] = st
        if st.item["opening"] is not None:
            res["count"].append("openings")

    def _opening_differs(self, student: Student, st: "Row") -> bool:
        """The file carries a payment or a debt that the group's current opening balance of the student does not already say (the date of a debt the file left blank is the server's: equal)."""
        opening = st.item["opening"]
        if opening is None:
            return False
        stored = self.c.opening_of(student, st.group)
        if stored is None:
            return True
        paid, debt, on = opening
        return not (paid == stored[0] and debt == stored[1] and (on == stored[2] or st.item.get("opening_blank_on", False)))

    def _outcome(self, st: Row) -> Dict[str, Any]:
        """DECIDES what happens to the row: ``{"code": "wait" | "second_pending" | "enrol" | <the code of a skip>, ...}``; the decisions of the file (seats, repeats, the groups of a person) are made here, the counters and the
        lines of the plan are only NAMED (``count``, ``skip``, ``warns``, ``item``) and written by ``_record``."""
        res: Dict[str, Any] = {"count": [], "warns": []}
        person = st.person
        if st.hidden:
            return self._blocked(res, st, st.gate)
        if person is None:
            gate = self._gate(st)
            if gate is not None:      # 43.1: nobody is chosen yet and the group cannot take the row now - the row is skipped by the words of its group; it waits for nothing (the rows that refer to it wait for it)
                return self._blocked(res, st, gate)
            res["count"].append("students_pending")
            return {**res, "code": "wait"}
        student = person[1] if person[0] == "s" else None
        who = self.pid(person)
        if student is not None:
            res["count"].append("students_existing")
        if st.gkey in self.seen[who]:      # a second row of one person in one group: the later one is a repeat
            upper = self.by_no[self.first_row[(who, st.gkey)]]
            self.duplicates[upper.row].append(st.row)
            if student is None and upper.row in self.enrolled_rows and upper.item["opening"] != st.item["opening"]:      # 36.6: the payment and the debt of the UPPER row are written
                res["warns"].append(("Остаток", rt.opening_from(upper.row), "PERSON_DATA_DIFFERS"))
            return self._skip(res, "DUPLICATE_IN_FILE")
        self.seen[who].add(st.gkey)
        self.first_row[(who, st.gkey)] = st.row
        if student is not None:
            if student.status == "archived":
                return self._skip(res, "STUDENT_ARCHIVED")
            if self.c.in_group(student, st.group):      # 34.8: «already in the group» comes before the obstacles of the group
                self.money_unwritten += self._opening_differs(student, st)      # REL-7 п.1: only the money of the file that is NOT already the standing opening of THIS participation
                return self._skip(res, "ALREADY_IN_GROUP")
        gate = self._gate(st)
        if gate is not None:
            return {**self._skip(res, gate[0], **gate[1]), "gate": True}
        if student is None:
            follower = bool(self.planned[who])
            item = self._enrol(st, res, mode="add" if follower else "transfer", existing=None, person=who, base=[])
            item["other_note"] = st.rule == 4 and st.chosen == "new"
            self._new_person(st, res, who, follower)
            self.planned[who].append(st.gname)
            return {**res, "code": "enrol", "new": True, "twin": bool(self.inside(st))}
        kind, undone = self.c.return_kind(student, st.group)
        held = self.c.holds_of(student, st.group) if kind == "today" and undone else None
        if held is not None:      # REL-1 68.1 + REL-4 п.2: the money handed out is decided BEFORE the question of a second group - the check says what the write will say (the cancel of the leaving of today over money goes the single road) and asks nothing
            return self._skip(res, "LEAVE_UNDO_SINGLE_ONLY", what=issued_check.held_words(held))
        others = [g.name for g in self.c.others_of(student, st.group)]      # 36.5: ONLY the groups he has when the file begins; the groups the file itself gives him are no question (TWO_GROUPS_IN_FILE)
        consent: Optional[str] = None
        if others:      # rule 5: the consent bound to him
            consent, bad = self._consent(st, student)
            if bad:
                self._invalid(st)
            if consent is None:
                res["count"].append("students_pending")
                return {**res, "code": "second_pending", "others": others}
            if consent == "skip":
                return {**self._skip(res, "SECOND_GROUP_DECLINED", other="», «".join(rt.gname(n) for n in others)), "consent": "skip", "others": others}
        elif self.planned[who]:
            self.multi.add(who)
        item = self._enrol(st, res, mode="add" if (others or self.planned[who]) else "transfer", existing=student, person=None, base=self.c.live_ids(student))
        self.planned[who].append(st.gname)
        if item.get("opening") is not None:
            res["warns"].append(("Остаток", "В файле у него указаны оплата или долг — для уже существующего ученика они не запишутся. Внесите в его карточке", None))
            item["opening"] = None
        if kind is not None:
            res["warns"].append(("Группа", rt.RETURN_EARLIER if kind == "earlier" else (rt.RETURN_TODAY if undone else rt.RETURN_TODAY_KEPT), "RETURN_TO_GROUP"))
        return {**res, "code": "enrol", "consent": consent, "mode": item["mode"], **({"others": others} if others else {})}

    def _record(self, st: Row, res: Dict[str, Any]) -> None:
        """Writes what ``_outcome`` decided: the counters, the line of a skipped row, the row to enrol, the warnings of the row (in the order they were decided)."""
        plan, out = self.plan, self.out
        for name in res["count"]:
            setattr(plan.counts, name, getattr(plan.counts, name) + 1)
        if "skip" in res:
            text, ctx = res["skip"]
            res["reason"] = plan.skip(st.row, res["code"], text or rt.SKIP_TEXT[res["code"]].format(group=rt.gname(st.gname), **ctx), st.full, st.gname, **ctx).reason      # the short words of the skip go with the row to its card (no search in the skipped list)
        if "item" in res:
            if st.group is not None:
                out.added_to[st.group.id] = st.group
            out.students.append(res["item"])
        for field_name, text, code in res["warns"]:
            plan.warn(SHEET_STUDENTS, st.row, field_name, text, code)

    # ------------------------------------------------------------------------------------------------------------------ 5. the list, the situations, the token
    def _descriptor(self, st: Row) -> List[Any]:
        """What the row is BEFORE any answer: who it may be, what it is offered, the default; the ARCHIVE of its group (it hides the row) - and no lesson, no seat (34.6, 43.1); 62.2: the inputs of the compatibility of every
        student of the link and the cells of the row."""
        cands = []
        for s in st.link_students:
            kind, undone = self.c.return_kind(s, st.group)
            cands.append([str(s.id), s.status == "archived", [str(i) for i in self.c.live_ids(s)], self.c.in_group(s, st.group), kind in ("today", "transferred_today"), undone,
                          self.c.srd[s.id].digest, self.c.srd[s.id].strict, self.c.spk[s.id], s.class_level, self.c.holds_of(s, st.group) if kind == "today" and undone else None])      # REL-2 п.2: the money that makes the cancel a skip is in the key and the token; 62.2 (а): the inputs of the compatibility of the student - a phone or a name changed at the card moves the default of the row
        return [st.row, st.rule, str(st.sure.id) if st.sure is not None else None, st.leader.row if st.leader is not None else None, st.hidden, [o["row"].row for o in st.options if "row" in o], cands,
                str(st.default.id) if st.default is not None else None, str(st.group.id) if st.group is not None else st.gkey, st.ncompat, st.over,
                [st.rd.digest, st.rd.strict, st.pk, st.gkey, st.item["class_level"]]]      # 62.2 (б): the cells of the row itself (the name, the phone and the group by their keys) - an answer is not carried to another person at the same number of the row

    def _finish(self) -> None:
        out, plan = self.out, self.plan
        if self.multi:
            plan.warn(SHEET_STUDENTS, 0, "Группа", rt.TWO_GROUPS_TEXT.format(n=len(self.multi)), "TWO_GROUPS_IN_FILE")
        if self.money_unwritten:      # 36.7: ONE line for the file
            plan.warn(SHEET_STUDENTS, 0, "Остаток", rt.opening_not_written(self.money_unwritten), "OPENING_NOT_WRITTEN")
        file_groups: Dict[str, List[str]] = defaultdict(list)
        for st in self.rows:
            if st.person is not None and st.gname not in file_groups[self.pid(st.person)]:
                file_groups[self.pid(st.person)].append(st.gname)
        for st in self.waiting:      # a row that waits for another (its leader of rule 2, or the row it refers to): the chain ends in a row without an answer - that row is a real question
            end = st
            while end.leader is not None or (end.chosen or "").startswith("row:"):
                end = end.leader if end.leader is not None else self.by_no[int(end.chosen[4:])]
            self.needed.add(end.row)
        descriptors = self.descriptors      # 51.1: ONE description of a row (made once after ``_prepare``): the token reads all of them, ``row_key`` of the list and of the ready answers reads its own (no answer is in it)
        view = ReviewView(self)
        out.review = [view.card(st, res, file_groups, self.keys[st.row]) for st, res in (self.cards[k] for k in sorted(self.cards))]
        out.situations = view.situations(out.review, self.cards)
        out.plan_token = hid(self.file_hash, self.today.isoformat(), self.money_mode, [descriptors[st.row] for st in self.rows])

    def run(self) -> Resolved:
        self.c.link(self.rows)
        self.c.classes(self.rows)
        self.c.load_state([s for st in self.rows for s in (*st.link_students, *([st.sure] if st.sure is not None else []))], [st.group.id for st in self.rows if st.group is not None])
        self._prepare()
        self.descriptors = {st.row: self._descriptor(st) for st in self.rows}
        self.keys = {row: hid(d)[:20] for row, d in self.descriptors.items()}
        self._drop_stale()
        for st in self.rows:
            self._person(st)
            res = self._outcome(st)
            self._record(st, res)
            if res["code"] == "wait":
                self.waiting.append(st)
            if not st.hidden and (st.rule == 4 or "others" in res):
                self.cards[st.row] = (st, res)
        self._finish()
        return self.out


def resolve(plan: Any, db: Session, org_id: Any, rows: List[Dict[str, Any]], **kw: Any) -> Resolved:
    return Resolver(plan, db, org_id, rows, **kw).run()
