"""«Это он или другой?» in the import - the SIMPLE variant (ALGO-80 step 5, SPEC 29, 34): who the student rows of the file are and what each row becomes.

``resolve`` is ONE path for the preview and the write: the same file and the same ``decisions`` give the same counters, skips, list and rows to write.  It does not write.  The order of the work (34.11):
 1. LINKS - the connected components of the rows of the file and the students of the centre joined by ``name_keys.similar``; a class of rule 2 = the rows with one strict key of the name and one phone;
 2. the RULES 1-4 and the default, row by row from the top: 1 one live student of the centre with the same strict key and phone (live ones first, then one archived) = he; 2 a row above with the same strict key and phone
    = the same person; 3 nobody similar (no student in the link, no row above) = a new student; 4 otherwise the person is ASKED (``review``): a student of the link, a row of the link ABOVE, «Новый ученик»;
    the default «Это он» (36.1, 36.2, 38) is the MATCHING of the rows of a link in one group to the students of the link already in it (three steps, no default for any row when there are more rows than students);
 3. the FINAL PERSON of a row (the chain «тот же, что строка N» is followed up to a student of the centre or a new student);
 4. the OUTCOMES in the order of the file: a repeat of a person in one group, an archived student, «already in the group» (before the obstacles of the group), the obstacles of the group, the rule 5 (a student who has
    another living group by then - also the one an earlier row of this file gives him - needs the consent ``add:<his id>``), the enrolment;
 5. ``review``, ``situations`` and the ``plan_token`` (a hash of the file and of the classification of EVERY row WITHOUT the answers; free seats and an open lesson are not in it).
SPEC 43.1: an open lesson and a lack of seats are TEMPORARY obstacles of a group: they are read only in the OUTCOME of a row (the preview and the write alike) and never change who the row is, the list, the options, the defaults or the token.  The only
obstacle that hides a row is the ARCHIVE of its group (permanent).
Every text is the server's (LESSONS 143, ``import_review_texts``)."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from . import import_review_texts as rt
from . import leave_undo
from .business_clock import utc_to_business_wall
from .import_service import SHEET_STUDENTS
from .models import Group, Student, StudentGroup
from .name_keys import name_key, name_key_strict, phone_key, similar
from .ops_schemas import ImportDecisions, ReviewAnswer, ReviewOption, ReviewRow, ReviewSecond, ReviewSecondOption, ReviewSimilar, Situation, SituationAction

NBSP = "\u00a0"
SAME_PERSON_ACTION = "import_same_student"      # the action of the journal row (30 characters at most)
OTHER_PERSON_ACTION = "import_other_student"
Person = Tuple[str, Any]      # ("s", Student) a student of the centre | ("n", "p<row>") a new student named by its first row


def hid(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def show_phone(raw: Optional[str]) -> str:
    """A phone for a person: the nine digits of a number of the country as «+998 90 123 45 67» (no-break spaces), anything else as typed; none = the words."""
    key = phone_key(raw)
    if key is None:
        return "телефон не указан"
    if len(key) == 9:
        return f"+998{NBSP}{key[:2]}{NBSP}{key[2:5]}{NBSP}{key[5:7]}{NBSP}{key[7:]}"
    return (raw or "").strip()


def student_name(student: Student) -> str:
    return f"{student.last_name} {student.first_name}"


def pid(person: Person) -> str:
    return str(person[1].id) if person[0] == "s" else person[1]


@dataclass
class Row:
    """One student row of the file with what the plan knows about it."""

    item: Dict[str, Any]
    row: int
    full: str
    fio: str
    strict: str
    pk: Optional[str]
    gkey: str
    gname: str
    group: Optional[Group]
    target: Optional[Dict[str, Any]]
    link_students: List[Student] = field(default_factory=list)      # the students of the centre of the link, in the order of their cards
    link_rows: List["Row"] = field(default_factory=list)      # the other rows of the link
    mates: List["Row"] = field(default_factory=list)      # the rows of rule 2: the same strict key and the same phone (this row included), by the number of the row
    sure: Optional[Student] = None      # rule 1
    leader: Optional["Row"] = None      # rule 2: the row whose person this row is
    gate: Optional[Tuple[str, Dict[str, Any]]] = None      # the PERMANENT obstacle of the group (its archive): a row that is asked is hidden by it (43.1: a lesson and the seats are read at the outcome only)
    default: Optional[Student] = None      # 36.1: the student the matching gives the row (the person «already in the group»)
    ncompat: int = 0      # the number of the students the row is compatible with in its pair (38.1: a default with ONE may be offered as «строка N»)
    over: bool = False      # the pair has more rows than students (the hint of 36.3 (2))
    similar_in_group: bool = False      # a compatible live student of the link is in the group of the row (the words of 38.6)
    inherits: Optional["Row"] = None      # 38.1 (в): the first row of the class whose default this row took
    link: int = -1
    hidden: bool = False
    options: List[Dict[str, Any]] = field(default_factory=list)      # rule 4: {"key", "student" | "row" | None, "label"}
    person: Optional[Person] = None
    chosen: Optional[str] = None
    chosen_by: Optional[str] = None
    rule: int = 3


@dataclass
class Resolved:
    students: List[Dict[str, Any]] = field(default_factory=list)
    review: List[ReviewRow] = field(default_factory=list)
    situations: List[Situation] = field(default_factory=list)
    plan_token: str = ""
    added_to: Dict[Any, Group] = field(default_factory=dict)
    invalid: Optional[Tuple[int, str]] = None      # the first row whose answer is not one of its options (34.5): the write is ``QUESTIONS_INVALID``


class Resolver:
    def __init__(self, plan: Any, db: Session, org_id: Any, rows: List[Dict[str, Any]], *, org_groups: Dict[str, Group], group_by_key: Dict[str, Dict[str, Any]],
                 occupancy_of, busy_of, file_hash: str, today: date, decisions: Optional[ImportDecisions]) -> None:
        self.plan, self.db, self.org_id = plan, db, org_id
        self.org_groups, self.group_by_key = org_groups, group_by_key
        self.occupancy_of, self.busy_of = occupancy_of, busy_of
        self.file_hash, self.today = file_hash, today
        self.answers: Dict[str, ReviewAnswer] = dict(decisions.answers) if decisions else {}
        self.out = Resolved()
        self.rows = [self._row(item) for item in rows]
        self.by_no = {st.row: st for st in self.rows}
        self.live: Dict[Any, List[Group]] = {}
        self.history: Dict[Tuple[Any, Any], Dict[str, Any]] = {}
        self.moved_out: Set[Any] = set()
        self.archived_group: Dict[Any, str] = {}
        self._returns: Dict[Tuple[Any, Any], Tuple[Optional[str], bool]] = {}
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

    # ------------------------------------------------------------------------------------------------------------------ the directory
    def _row(self, item: Dict[str, Any]) -> Row:
        target = self.group_by_key.get(item["key"])
        group = target["group"] if target else self.org_groups.get(item["key"])
        name = group.name if group is not None else item["group_name"].strip()
        return Row(item=item, row=item["row"], full=f"{item['last']} {item['first']}", fio=name_key(item["last"], item["first"]), strict=name_key_strict(item["last"], item["first"]),
                   pk=phone_key(item["phone"]), gkey=item["key"], gname=name, group=group, target=target)

    def _load_people(self) -> None:
        self.students: List[Student] = self.db.query(Student).filter(Student.org_id == self.org_id).order_by(Student.created_at, Student.id).all()
        self.order = {s.id: i for i, s in enumerate(self.students)}
        self.skey = {s.id: name_key(s.last_name, s.first_name) for s in self.students}
        self.sstrict = {s.id: name_key_strict(s.last_name, s.first_name) for s in self.students}
        self.spk = {s.id: phone_key(s.student_phone) for s in self.students}
        self.by_phone: Dict[str, List[Student]] = defaultdict(list)      # 36.8: the students of one phone, for the calm line PHONE_SHARED
        for s in self.students:
            if self.spk[s.id] is not None:
                self.by_phone[self.spk[s.id]].append(s)

    def _load_state(self, students: List[Student]) -> None:
        """Live groups, the history of each (student, group of the file) and the last archived group of those with none: ONE query each for all the candidates of the file."""
        from .import_ops import _live_groups_of

        ids = [s.id for s in students]
        self.live = _live_groups_of(self.db, self.org_id, ids)
        if not ids:
            return
        group_ids = [st.group.id for st in self.rows if st.group is not None]
        if group_ids:
            for m in self.db.query(StudentGroup).filter(StudentGroup.student_id.in_(ids), StudentGroup.group_id.in_(group_ids), StudentGroup.is_active.is_(False)).all():
                seen = self.history.get((m.student_id, m.group_id))      # the stay that ended LAST (a student who came and left twice has two closed stays)
                if seen is None or (m.left_at is not None and (seen["left_at"] is None or m.left_at > seen["left_at"])):
                    self.history[(m.student_id, m.group_id)] = {"membership": m, "left_at": m.left_at}
            if self.history:
                from src.models.auth import MembershipTransfer

                self.moved_out = {mid for (mid,) in self.db.query(MembershipTransfer.from_membership_id).filter(
                    MembershipTransfer.from_membership_id.in_([h["membership"].id for h in self.history.values()]), MembershipTransfer.voided_at.is_(None)).all()}
        bare = [sid for sid in ids if not self.live.get(sid)]
        if bare:
            best: Dict[Any, Any] = {}
            for sid, name, left_at, joined_at in (self.db.query(StudentGroup.student_id, Group.name, StudentGroup.left_at, StudentGroup.joined_at).join(Group, Group.id == StudentGroup.group_id)
                                                  .filter(StudentGroup.student_id.in_(bare), Group.status != "active").all()):
                moment = left_at or joined_at
                if sid not in best or (moment is not None and (best[sid][0] is None or moment > best[sid][0])):
                    best[sid] = (moment, name)
            self.archived_group = {sid: name for sid, (_m, name) in best.items()}

    def live_ids(self, student: Student) -> List[Any]:
        return sorted((g.id for g in self.live.get(student.id, [])), key=str)

    def in_group(self, student: Student, st: Row) -> bool:
        return st.group is not None and any(g.id == st.group.id for g in self.live.get(student.id, []))

    def others_of(self, student: Student, st: Row) -> List[Group]:
        return sorted((g for g in self.live.get(student.id, []) if st.group is None or g.id != st.group.id), key=lambda g: g.name.casefold())

    def return_kind(self, student: Student, st: Row) -> Tuple[Optional[str], bool]:
        """``(kind, undone)``: the student left the group of the row before: ``today`` (the leave is cancelled by ``leave_undo.would_undo``), ``today_kept`` (it is not), ``transferred_today`` (moved OUT of this group today),
        ``earlier``; ``None`` when he never left it."""
        if st.group is None:
            return None, False
        slot = (student.id, st.group.id)      # ONE answer for a (student, group) pair in a plan
        if slot not in self._returns:
            self._returns[slot] = self._return_kind(student, st)
        return self._returns[slot]

    def _return_kind(self, student: Student, st: Row) -> Tuple[Optional[str], bool]:
        info = self.history.get((student.id, st.group.id))
        if info is None:
            return None, False
        if not leave_undo.left_today(info["left_at"], self.today):
            return "earlier", False
        if info["membership"].id in self.moved_out:      # moved OUT today - the answer of ``would_undo`` is not needed (and not asked)
            return "transferred_today", False
        undone = leave_undo.would_undo(self.db, info["membership"], info["left_at"], self.today, [], False)
        return ("today", True) if undone else ("today_kept", False)

    # ------------------------------------------------------------------------------------------------------------------ 1. links and classes
    def _links(self) -> None:
        n = len(self.rows)
        parent = list(range(n + len(self.students)))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        row_by_key: Dict[str, List[int]] = defaultdict(list)
        row_by_phone: Dict[str, List[int]] = defaultdict(list)
        stu_by_key: Dict[str, List[int]] = defaultdict(list)
        stu_by_phone: Dict[str, List[int]] = defaultdict(list)
        for i, st in enumerate(self.rows):
            row_by_key[st.fio].append(i)
            if st.pk is not None:
                row_by_phone[st.pk].append(i)
        for j, s in enumerate(self.students):
            stu_by_key[self.skey[s.id]].append(j)
            if self.spk[s.id] is not None:
                stu_by_phone[self.spk[s.id]].append(j)
        for i, st in enumerate(self.rows):
            for j in set(row_by_key[st.fio]) | set(row_by_phone.get(st.pk, [])):
                if j != i and similar(st.fio, st.pk, self.rows[j].fio, self.rows[j].pk):
                    parent[find(i)] = find(j)
            for j in set(stu_by_key[st.fio]) | set(stu_by_phone.get(st.pk, [])):
                s = self.students[j]
                if similar(st.fio, st.pk, self.skey[s.id], self.spk[s.id]):
                    parent[find(i)] = find(n + j)
        comp_rows: Dict[int, List[Row]] = defaultdict(list)
        comp_students: Dict[int, List[Student]] = defaultdict(list)
        for i, st in enumerate(self.rows):
            comp_rows[find(i)].append(st)
        for j, s in enumerate(self.students):
            comp_students[find(n + j)].append(s)
        for i, st in enumerate(self.rows):
            root = find(i)
            st.link = root
            st.link_rows = [r for r in comp_rows[root] if r is not st]
            st.link_students = comp_students.get(root, [])

    def _classes(self) -> None:
        """Rule 1 and the classes of rule 2: the same STRICT key of the name and the same non-empty phone (a class is ONE person)."""
        classes: Dict[Tuple[str, str], List[Row]] = defaultdict(list)
        for st in self.rows:
            if st.pk is not None and st.strict:
                classes[(st.strict, st.pk)].append(st)
        centre: Dict[Tuple[str, str], List[Student]] = defaultdict(list)      # 43.4: the students of the centre by (strict key, phone), in the order of their cards - one pass, not «classes × students»
        for s in self.students:
            if self.spk[s.id] is not None and self.sstrict[s.id]:
                centre[(self.sstrict[s.id], self.spk[s.id])].append(s)
        for (strict, pk), members in classes.items():
            same = centre.get((strict, pk), [])
            live = [s for s in same if s.status != "archived"]
            sure = live[0] if len(live) == 1 else (None if live else (same[0] if same else None))      # 34.2: two live ones = the person is asked between them; none live but one archived = he (the row is skipped)
            for st in members:
                st.mates, st.sure = members, sure

    # ------------------------------------------------------------------------------------------------------------------ 2. gates, defaults, who asks
    @staticmethod
    def static_gate(st: Row) -> Optional[Tuple[str, Dict[str, Any]]]:
        """The PERMANENT obstacle of the group a row is hidden by: its archive (43.1: an open lesson and the seats are temporary and are read at the outcome, ``_gate``)."""
        return ("GROUP_ARCHIVED", {}) if st.group is not None and st.group.status != "active" else None

    def compatible(self, st: Row, s: Student) -> bool:
        """36.1 (а, б, в): the phones do not contradict (one side has none, or they are equal); the strict keys are equal or the names differ only by extra words with an equal phone («ё» / «е» / «э» is NOT compatible: a
        question, never a default); the row and the student are similar DIRECTLY."""
        spk = self.spk[s.id]
        if st.pk is not None and spk is not None and st.pk != spk:
            return False
        if not similar(st.fio, st.pk, self.skey[s.id], spk):
            return False
        return st.strict == self.sstrict[s.id] or st.fio != self.skey[s.id]

    def _match(self) -> None:
        """36.1, 36.2, 38.1, 38.2: for every pair (link, group) the rows (the first row of a class of rule 2 only) are matched to the live students of the link who are in the group and not taken by rule 1; no default at all when more rows
        are compatible with someone than there are students; the order of the match gives the most: (1) an equal non-empty phone, (2) the rows with a phone to the students without one, (3) the rows without a phone to any left;
        in a step the equal strict key first, then the earlier card; a row with more than one compatible student and a row of its link in ANOTHER group has no default (the person says who)."""
        pairs: Dict[Tuple[int, Any], List[Row]] = defaultdict(list)
        for st in self.rows:
            if st.group is not None and st.sure is None and self.leads(st):
                pairs[(st.link, st.group.id)].append(st)
        for (link, gid), rows in pairs.items():
            first = rows[0]
            taken = {r.sure.id for r in self.rows if r.link == link and r.group is not None and r.group.id == gid and r.sure is not None}
            pool = [s for s in first.link_students if s.status != "archived" and self.in_group(s, first) and s.id not in taken]
            compat = {r.row: [s for s in pool if self.compatible(r, s)] for r in rows}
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
                    best = min(options, key=lambda s: (r.strict != self.sstrict[s.id], self.order[s.id]))
                    got[r.row] = best
                    free.remove(best)

            for r in rows:
                if r.pk is not None:
                    take(r, lambda s, r=r: self.spk[s.id] == r.pk)
            for r in rows:
                if r.row not in got and r.pk is not None:
                    take(r, lambda s: self.spk[s.id] is None)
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
        lead = next((m for m in st.mates if not (m.gate is not None and not any(s.status != "archived" and self.in_group(s, m) for s in m.link_students))), st.mates[0])
        return lead is st

    @staticmethod
    def first_in_group(r: Row) -> bool:
        """The rows of one class of rule 2 in ONE group are one row of that group (the first of them)."""
        return len(r.mates) <= 1 or next(m for m in r.mates if m.gkey == r.gkey) is r

    @staticmethod
    def offerable(r: Row) -> bool:
        """38.1 (а): a row that holds a default is offered to the other rows as «Тот же, что строка N» only when it has exactly ONE compatible student."""
        return r.default is None or r.ncompat == 1

    def offered(self, st: Row) -> List[Row]:
        """The rows above that the row may be the same person as (the options «Тот же, что строка N»): not a student of the centre by rule 1, not a repeat of a row above (rule 2), not hidden by an archived group, a row with a default only when it has ONE student."""
        return sorted((r for r in st.link_rows if r.row < st.row and r.sure is None and r.leader is None and not r.hidden and self.offerable(r)), key=lambda r: r.row)

    def _over(self, st: Row) -> bool:
        """36.3 (2), SPEC 40.1: the similar rows of the group (a class of rule 2 counts once) are more than the living students of the group the row can be (the ones that rule 1 took count too), OR the row is like
        the students of the group only through another row of the file (no student of the group is similar to it directly)."""
        if st.group is None:
            return False
        sims = [s for s in st.link_students if s.status != "archived" and self.in_group(s, st) and self.compatible(st, s)]
        near = [r for r in [st] + st.link_rows if r.group is not None and r.group.id == st.group.id and (r is st or similar(st.fio, st.pk, r.fio, r.pk)) and self.first_in_group(r)]
        if bool(sims) and len(near) > len(sims):
            return True
        inside = [s for s in st.link_students if s.status != "archived" and self.in_group(s, st)]
        return bool(inside) and not any(similar(st.fio, st.pk, self.skey[s.id], self.spk[s.id]) for s in inside)      # 40.1: the row is like the students of the group only through ANOTHER row of the file

    def _prepare(self) -> None:
        for st in self.rows:
            st.gate = self.static_gate(st)
        for st in self.rows:
            st.over = self._over(st)
            st.similar_in_group = st.group is not None and any(s.status != "archived" and self.in_group(s, st) and self.compatible(st, s) for s in st.link_students)
        self._match()
        for st in self.rows:      # from the top: a row is hidden when it would be asked and its group cannot take it (and the default does not settle it); a class is led by its first row that is not hidden
            asked = bool(st.link_students or self.offered(st))
            st.hidden = st.sure is None and st.gate is not None and st.default is None and asked
            if st.sure is None and len(st.mates) > 1:
                st.leader = next((m for m in st.mates if m.row < st.row and not m.hidden and m.leader is None), None)

    # ------------------------------------------------------------------------------------------------------------------ 3. who the row is
    def _centre_labels(self, st: Row) -> Dict[Any, str]:
        live = [s for s in st.link_students if s.status != "archived"]
        if len(live) <= 1:
            return {s.id: rt.SAME for s in live}
        base = {s.id: rt.same_from([g.name for g in sorted(self.live.get(s.id, []), key=lambda g: g.name.casefold())]) for s in live}
        if len(set(base.values())) == len(base):
            return base
        out = {}
        same_phone = len({self.spk[x.id] for x in live}) == 1
        thens = [self._added(s) if same_phone and s.created_at else show_phone(s.student_phone) for s in live]
        if same_phone and len(set(thens)) < len(thens) and all(s.created_at for s in live):      # 40.2: the same day too - the time (Tashkent) is added
            thens = [self._added(s, True) for s in live]
        for i, (s, then) in enumerate(zip(live, thens), 1):      # 38.5: the number of the student first (when he has one), then the phone, or - when the phones are equal - the day he was added in Tashkent
            out[s.id] = rt.same_numbered(i, ", ".join(x for x in (s.display_id, then) if x))
        return out

    @staticmethod
    def _added(s: Student, with_time: bool = False) -> str:
        if not s.created_at:
            return ""
        wall = utc_to_business_wall(s.created_at)      # Asia/Tashkent
        return f"добавлен {wall.strftime('%d.%m.%Y')}" + (f" {wall.strftime('%H:%M')}" if with_time else "")

    def _hint(self, st: Row, s: Student) -> str:
        """36.3: why the server cannot settle the row without the person, in words, under «Это он» of a student who is in the group (the phones differ / the spelling differs / more rows than students)."""
        if st.group is None or s.status == "archived" or not self.in_group(s, st):
            return ""
        if st.pk is not None and self.spk[s.id] is not None and st.pk != self.spk[s.id]:
            return rt.HINT_PHONES
        if st.fio == self.skey[s.id] and st.strict != self.sstrict[s.id]:
            return rt.HINT_SPELLING
        return rt.HINT_ROWS if st.over else ""

    def _groups_text(self, s: Student) -> str:
        return ", ".join(g.name for g in sorted(self.live.get(s.id, []), key=lambda g: g.name.casefold()))

    def _options(self, st: Row) -> List[Dict[str, Any]]:
        labels = self._centre_labels(st)
        out = [{"key": f"student:{s.id}", "student": s, "label": labels[s.id]} for s in st.link_students if s.status != "archived"]
        out += [{"key": f"student:{s.id}", "student": s, "label": rt.ARCHIVED_OPTION} for s in st.link_students if s.status == "archived"]
        out += [{"key": f"row:{r.row}", "row": r, "label": rt.same_row(r.row) if r.default is None else rt.same_row_now(r.row, student_name(r.default), self._groups_text(r.default))}
                for r in self.offered(st)]
        out.append({"key": "new", "label": rt.NEW})
        return out

    def _person(self, st: Row) -> None:
        if st.sure is not None:
            st.rule, st.person = 1, ("s", st.sure)
            return
        if st.leader is not None:
            st.rule, st.person = 2, st.leader.person
            st.inherits = st.leader if st.leader.chosen_by == "default" else None      # 38.1 (в): the default of the first row of the class
            return
        if st.hidden:
            st.rule = 4
            return
        st.options = self._options(st)
        if len(st.options) == 1:      # nobody similar (rule 3): a new student, no question
            st.rule, st.person = 3, ("n", f"p{st.row}")
            return
        st.rule = 4
        given = self.answers.get(str(st.row))
        who = given.who if given is not None and given.who else None
        keys = {o["key"] for o in st.options}
        if who is not None and who not in keys:
            self._invalid(st)
            who = None
        st.chosen, st.chosen_by = (who, "answer") if who is not None else ((f"student:{st.default.id}", "default") if st.default is not None else (None, None))
        if st.chosen is None:
            return
        picked = next(o for o in st.options if o["key"] == st.chosen)
        st.person = ("s", picked["student"]) if "student" in picked else (picked["row"].person if "row" in picked else ("n", f"p{st.row}"))

    def _invalid(self, st: Row) -> None:
        self.invalid_rows.add(st.row)
        if self.out.invalid is None or st.row < self.out.invalid[0]:
            self.out.invalid = (st.row, rt.invalid_row(st.row))

    # ------------------------------------------------------------------------------------------------------------------ 4. the outcomes
    def _skip(self, st: Row, code: str, text: Optional[str] = None, **ctx: Any) -> str:
        from . import import_ops

        self.plan.skip(st.row, code, text or import_ops.SKIP_TEXT[code].format(group=st.gname, **ctx), st.full, st.gname, **ctx)
        if code == "ALREADY_IN_GROUP":
            self.plan.counts.students_unchanged += 1
        else:
            self.plan.counts.students_skipped += 1
        return code

    def _gate(self, st: Row) -> Optional[Tuple[str, Dict[str, Any]]]:
        """The obstacle of the group of the row NOW: an archive, an open lesson, no seat (the seats the rows above took in this file count)."""
        group = st.group
        if group is not None and group.status != "active":
            return "GROUP_ARCHIVED", {}
        if group is not None and self.busy_of(group.id):
            return "LESSON_IN_PROGRESS", {}
        limit = group.max_students if group is not None else (st.target["max"] if st.target else 30)
        if limit is None:
            return None
        taken = (self.occupancy_of(group.id) if group is not None else 0) + self.planned_seats.get(st.gkey, 0)
        return ("GROUP_FULL", {"limit": limit, "taken": taken}) if taken >= limit else None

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

    def _enrol(self, st: Row, *, mode: str, existing: Optional[Student], person: Optional[str], base: List[Any]) -> Dict[str, Any]:
        self.planned_seats[st.gkey] = self.planned_seats.get(st.gkey, 0) + 1
        if st.group is not None:
            self.out.added_to[st.group.id] = st.group
        self.plan.counts.students_enrolled += 1
        self.enrolled_rows.add(st.row)
        item = {**st.item, "existing": existing, "group_id": st.group.id if st.group is not None else None, "mode": mode, "base": base, "person": person,
                "same_note": existing is not None and self._recognised(st), "other_note": False}
        self.out.students.append(item)
        if st.pk is not None:      # the same phone at a student with ANOTHER name: a calm line, never a question
            names = [student_name(s) for s in self.by_phone.get(st.pk, []) if self.skey[s.id] != st.fio and s not in st.link_students and s.status != "archived"]      # 43.4: an archived student is not named
            if names:
                self.plan.warn(SHEET_STUDENTS, st.row, "Телефон", f"Этот телефон уже указан у {'ученика' if len(names) == 1 else 'учеников'} {rt.quoted(names[:3])}", "PHONE_SHARED")
        return item

    def _outcome(self, st: Row) -> Dict[str, Any]:
        """What happens to the row: ``{"code": "pending" | "wait" | "dup" | "enrol" | <the code of a skip>, ...}``; the counters and the lines of the plan are written here."""
        plan, counts = self.plan, self.plan.counts
        person = st.person
        if st.hidden:      # 38.6: a row that has a compatible student in the group (and no default) is not «no seats»: the student is there
            return {"code": self._skip(st, st.gate[0], rt.GATE_SIMILAR if st.similar_in_group else None, **st.gate[1]), "gate": True, "similar": st.similar_in_group}
        if person is None:
            gate = self._gate(st)
            if gate is not None:      # 43.1: nobody is chosen yet and the group cannot take the row now - the row is skipped by the words of its group; it waits for nothing (the rows that refer to it wait for it)
                return {"code": self._skip(st, gate[0], rt.GATE_SIMILAR if st.similar_in_group else None, **gate[1]), "gate": True, "similar": st.similar_in_group}
            counts.students_pending += 1
            return {"code": "wait"}
        student = person[1] if person[0] == "s" else None
        who = pid(person)
        if student is not None:
            counts.students_existing += 1
        if st.gkey in self.seen[who]:      # a second row of one person in one group: the later one is a repeat
            upper = self.by_no[self.first_row[(who, st.gkey)]]
            self.duplicates[upper.row].append(st.row)
            if student is None and upper.row in self.enrolled_rows and upper.item["opening"] != st.item["opening"]:      # 36.6: the payment and the debt of the UPPER row are written
                self.plan.warn(SHEET_STUDENTS, st.row, "Остаток", rt.opening_from(upper.row), "PERSON_DATA_DIFFERS")
            return {"code": self._skip(st, "DUPLICATE_IN_FILE")}
        self.seen[who].add(st.gkey)
        self.first_row[(who, st.gkey)] = st.row
        if student is not None:
            if student.status == "archived":
                return {"code": self._skip(st, "STUDENT_ARCHIVED")}
            if self.in_group(student, st):      # 34.8: «already in the group» comes before the obstacles of the group
                self.money_unwritten += st.item["opening"] is not None
                return {"code": self._skip(st, "ALREADY_IN_GROUP")}
        gate = self._gate(st)
        if gate is not None:
            return {"code": self._skip(st, gate[0], **gate[1]), "gate": True}
        if student is None:
            follower = bool(self.planned[who])
            item = self._enrol(st, mode="add" if follower else "transfer", existing=None, person=who, base=[])
            item["other_note"] = st.rule == 4 and st.chosen == "new"
            self._new_person(st, who, follower)
            self.planned[who].append(st.gname)
            return {"code": "enrol", "new": True, "twin": self._twin(st)}
        others = [g.name for g in self.others_of(student, st)]      # 36.5: ONLY the groups he has when the file begins; the groups the file itself gives him are no question (TWO_GROUPS_IN_FILE)
        consent: Optional[str] = None
        if others:      # rule 5: the consent bound to him
            consent, bad = self._consent(st, student)
            if bad:
                self._invalid(st)
            if consent is None:
                counts.students_pending += 1
                return {"code": "second_pending", "others": others}
            if consent == "skip":
                return {"code": self._skip(st, "SECOND_GROUP_DECLINED", other="», «".join(others)), "consent": "skip", "others": others}
        elif self.planned[who]:
            self.multi.add(who)
        item = self._enrol(st, mode="add" if (others or self.planned[who]) else "transfer", existing=student, person=None, base=self.live_ids(student))
        self.planned[who].append(st.gname)
        if item.get("opening") is not None:
            plan.warn(SHEET_STUDENTS, st.row, "Остаток", "В файле у него указаны оплата или долг — для уже существующего ученика они не запишутся. Внесите в его карточке")
            item["opening"] = None
        kind, undone = self.return_kind(student, st)
        if kind is not None:
            plan.warn(SHEET_STUDENTS, st.row, "Группа", rt.RETURN_EARLIER if kind == "earlier" else (rt.RETURN_TODAY if undone else rt.RETURN_TODAY_KEPT), "RETURN_TO_GROUP")
        return {"code": "enrol", "consent": consent, "mode": item["mode"], **({"others": others} if others else {})}

    def _twin(self, st: Row) -> bool:
        return any(s.status != "archived" and self.in_group(s, st) for s in st.link_students)

    def _new_person(self, st: Row, who: str, follower: bool) -> None:
        if follower:
            self.multi.add(who)
            first = self.first_enrolled[who]
            if (first.item["class_level"], first.item["comment"]) != (st.item["class_level"], st.item["comment"]):      # the class and the comment are the first row's
                self.plan.warn(SHEET_STUDENTS, st.row, "Класс", f"Класс и комментарий взяты из строки {first.row} — в этой строке они другие", "PERSON_DATA_DIFFERS")
        else:
            self.plan.counts.students_new += 1
            self.first_enrolled[who] = st
        if st.item["opening"] is not None:
            self.plan.counts.openings += 1

    # ------------------------------------------------------------------------------------------------------------------ 5. the list, the situations, the token
    def _where(self, c: Student) -> str:
        if c.status == "archived":
            return "в архиве"
        groups = [g.name for g in sorted(self.live.get(c.id, []), key=lambda g: g.name.casefold())]
        if groups:
            return ", ".join(groups)
        return f"без группы (был в «{self.archived_group[c.id]}», в архиве)" if self.archived_group.get(c.id) else "без группы"

    def _centre_text(self, c: Student, st: Row) -> str:
        """The line of a student of the centre in a comparison: where he is, the phone, the class, when he was added (and his name when it is not the row's)."""
        added = f" · {self._added(c)}" if c.created_at else ""
        klass = f" · {c.class_level} класс" if c.class_level else ""
        name = f"{student_name(c)} · " if self.sstrict[c.id] != st.strict else ""
        return f"{name}{self._where(c)} · {show_phone(c.student_phone)}{klass}{added}"

    def _row_text(self, r: Row, st: Row) -> str:
        klass = f" · {r.item['class_level']} класс" if r.item.get("class_level") else ""
        name = f"{r.full} · " if r.strict != st.strict else ""
        return f"{name}{r.gname} · {show_phone(r.item['phone'])}{klass}"

    @staticmethod
    def _file_line(st: Row) -> str:
        """The row as the file says it: the phone, the class and (36.7) the payment and the debt the row carries, so that the person sees WHICH row he declares a new student."""
        klass = f" · {st.item['class_level']} класс" if st.item.get("class_level") else ""
        opening = st.item.get("opening")
        money = f" · {rt.file_money(opening[0], opening[1])}" if opening is not None else ""
        return f"{show_phone(st.item['phone'])}{klass}{money}"

    def _result(self, st: Row, res: Dict[str, Any]) -> str:
        from . import import_ops

        code = res["code"]
        if st.rule == 4 and st.chosen is None and st.row in self.invalid_rows:
            return rt.invalid_row(st.row)
        if res.get("gate") and res.get("similar"):      # 38.6
            return rt.GATE_SIMILAR
        if st.rule == 4 and st.chosen is None and not res.get("gate"):
            return rt.RESULT_PICK_WHO
        if code == "wait":
            return rt.result_waits(int(st.chosen[4:])) if st.chosen and st.chosen.startswith("row:") else rt.RESULT_PICK_WHO
        if code == "second_pending":
            return rt.invalid_row(st.row) if st.row in self.invalid_rows else rt.result_second_pending(st.gname)
        if code == "DUPLICATE_IN_FILE":
            return rt.RESULT_DUPLICATE
        if code == "ALREADY_IN_GROUP":
            return rt.RESULT_ALREADY
        if code == "STUDENT_ARCHIVED":
            return rt.RESULT_ARCHIVED
        if code == "SECOND_GROUP_DECLINED":
            return rt.result_declined(res["others"])
        if code != "enrol":      # an obstacle of the group
            ctx = next((s for s in self.plan.skipped if s.row == st.row), None)
            return f"Не добавляем — {ctx.reason}" if ctx is not None else ""
        if res.get("new"):
            return rt.RESULT_NEW_TWIN if res["twin"] else rt.RESULT_NEW
        kind, undone = self.return_kind(st.person[1], st)
        tail = {"earlier": rt.RETURN_EARLIER, "today": rt.RETURN_TODAY, "today_kept": rt.RETURN_TODAY_KEPT}.get(kind or "", "")
        return rt.result_added(st.gname, res["mode"] == "add", tail[:1].upper() + tail[1:] if tail else "")

    def _summary(self, st: Row, res: Dict[str, Any]) -> str:
        if st.chosen_by == "default":
            return rt.summary_who(st.full, st.row, "уже в группе, повторно не добавляем")
        if st.chosen_by != "answer" and st.rule == 4:
            return ""
        code = res["code"]
        if st.rule == 4 and st.chosen == "new":
            return rt.summary_who(st.full, st.row, "новый ученик")
        if st.rule == 4 and st.chosen.startswith("row:"):
            return rt.summary_who(st.full, st.row, f"тот же, что строка {st.chosen[4:]}")
        suffix = {"enrol": f", добавим в «{st.gname}»", "ALREADY_IN_GROUP": ", уже в группе", "SECOND_GROUP_DECLINED": f", в «{st.gname}» не добавляем", "STUDENT_ARCHIVED": ", он в архиве"}.get(code, "")
        if st.rule != 4:
            suffix = suffix.lstrip(", ")
            return rt.summary_who(st.full, st.row, suffix) if suffix else ""
        return rt.summary_who(st.full, st.row, "это он" + suffix)

    def _second(self, st: Row, res: Dict[str, Any], short: bool, file_groups: Dict[str, List[str]]) -> ReviewSecond:
        student = st.person[1]
        moved = ""
        kind, _undone = self.return_kind(student, st)
        if kind == "transferred_today":
            moved = rt.moved_today(st.gname, res["others"])
        consent = res.get("consent")
        chosen = {"add": f"add:{student.id}", "skip": "skip"}.get(consent or "")
        return ReviewSecond(question=rt.second_question(res["others"], st.gname, moved, file_groups.get(pid(st.person), [])),
                            options=[ReviewSecondOption(key=f"add:{student.id}", label=rt.ADD if short else rt.ADD_LONG), ReviewSecondOption(key="skip", label=rt.SKIP)], chosen=chosen)

    def _card(self, st: Row, res: Dict[str, Any], file_groups: Dict[str, List[str]]) -> ReviewRow:
        compare = st.rule == 4
        second = self._second(st, res, not compare, file_groups) if "others" in res else None
        required = (compare and st.chosen is None and (not res.get("gate") or st.row in self.needed)) or (second is not None and second.chosen is None)      # 43.1: a row that its group cannot take now waits for nothing - unless a row below refers to it
        result = self._result(st, res)
        if st.row in self.duplicates:
            result = (result if result.endswith(".") else result + ".") + " " + rt.duplicate_note(sorted(self.duplicates[st.row]))
        if compare:
            students = [o for o in st.options if "student" in o]
            lines = [ReviewSimilar(label=rt.centre_n(i, len(students)), text=self._centre_text(o["student"], st)) for i, o in enumerate(students, 1)]
            lines += [ReviewSimilar(label=f"Строка {o['row'].row}", text=self._row_text(o["row"], st)) for o in st.options if "row" in o]
            situation, title = ("already_here", "") if st.chosen_by == "default" else (("similar", rt.SIT_SIMILAR) if st.link_students else ("similar_row", rt.SIT_SIMILAR_ROW))      # 36.8
            return ReviewRow(row=st.row, full_name=st.full, group=st.gname, file_line=self._file_line(st), view="compare", similar=lines, question=rt.QUESTION_STUDENT if students else rt.QUESTION_ROW,
                             options=[ReviewOption(key=o["key"], label=o["label"], hint=self._hint(st, o["student"]) if "student" in o else "") for o in st.options], chosen=st.chosen, chosen_by=st.chosen_by, second=second, required=required, situation=situation,
                             situation_title=title, summary=self._summary(st, res), result=result)
        note = rt.inherited_note(student_name(st.person[1]), st.inherits.row, st.inherits.gname) if st.inherits is not None and st.person[0] == "s" else ""
        return ReviewRow(row=st.row, full_name=st.full, group=st.gname, file_line=f"{', '.join(res['others'])} → {st.gname}", view="short", second=second, required=required, situation="second_group",
                         situation_title=rt.SIT_SECOND, summary=self._summary(st, res) if second.chosen else "", result=result, note=note)

    def _situations(self, review: List[ReviewRow]) -> List[Situation]:
        by: Dict[str, List[ReviewRow]] = defaultdict(list)
        for r in review:
            by[r.situation].append(r)
        out: List[Situation] = []
        for key in ("similar", "similar_row", "second_group", "already_here"):
            rows = by.get(key, [])
            if not rows:
                continue
            n, actions, note = len(rows), [], ""
            if key in ("similar", "similar_row"):
                pick = "student:" if key == "similar" else "row:"
                one = {r.row: [o.key for o in r.options if o.key.startswith(pick) and o.label != rt.ARCHIVED_OPTION] for r in rows}
                ones = [r for r in rows if len(one[r.row]) == 1]
                if ones:
                    actions.append(SituationAction(label="Это они" if key == "similar" else "Это одни и те же", scope_text=rt.scope_some(len(ones), n),
                                                   result_text=rt.result_same_students(len(ones)) if key == "similar" else rt.result_same_rows(len(ones)),
                                                   answers={str(r.row): ReviewAnswer(who=one[r.row][0]) for r in ones}))
                actions.append(SituationAction(label="Новые ученики", scope_text=rt.scope_all(n), result_text=rt.result_new_students(n), answers={str(r.row): ReviewAnswer(who="new") for r in rows}))
                asked = [r for r in rows if r.chosen is not None and r.chosen.startswith("student:") and r.second is not None and r.second.chosen is None]      # 41.2: «Это он» is the answer, the consent of the second group is not
                if asked:
                    k = len(asked)
                    actions.append(SituationAction(label=f"Добавить всех {k}", scope_text=rt.scope_chosen(k), result_text=rt.result_add_all(k),
                                                   answers={str(r.row): ReviewAnswer(who=r.chosen, second_group=r.second.options[0].key) for r in asked}))
                    actions.append(SituationAction(label="Не добавлять никого", scope_text=rt.scope_chosen(k), result_text=rt.result_add_none(k),
                                                   answers={str(r.row): ReviewAnswer(who=r.chosen, second_group="skip") for r in asked}))
            elif key == "second_group":
                note = rt.note_second(any(len(self.cards[r.row][1]["others"]) >= 2 for r in rows))
                actions = [SituationAction(label="Не добавлять никого", scope_text=rt.scope_all(n), result_text=rt.result_add_none(n), answers={str(r.row): ReviewAnswer(second_group="skip") for r in rows}),
                           SituationAction(label=f"Добавить всех {n}", scope_text=rt.scope_all(n), result_text=rt.result_add_all(n), answers={str(r.row): ReviewAnswer(second_group=r.second.options[0].key) for r in rows})]
            else:
                note = rt.NOTE_ALREADY
            title = rt.sit_already(n) if key == "already_here" else rows[0].situation_title
            for r in rows:
                r.situation_title = title
            out.append(Situation(key=key, title=title, note=note, count=n, actions=actions))
        return out

    def _descriptor(self, st: Row) -> List[Any]:
        """What the row is BEFORE any answer: who it may be, what it is offered, the default; the ARCHIVE of its group (it hides the row) - and no lesson, no seat (34.6, 43.1)."""
        above = [r.row for r in self.offered(st)]
        rule = 1 if st.sure is not None else 2 if st.leader is not None else 3 if not (st.link_students or above) else 4
        cands = []
        for s in st.link_students:
            kind, undone = self.return_kind(s, st)
            cands.append([str(s.id), s.status == "archived", [str(i) for i in self.live_ids(s)], self.in_group(s, st), kind in ("today", "transferred_today"), undone])
        return [st.row, rule, str(st.sure.id) if st.sure is not None else None, st.leader.row if st.leader is not None else None, st.hidden, above, cands, str(st.default.id) if st.default is not None else None,
                str(st.group.id) if st.group is not None else st.gkey, st.ncompat, st.over]

    def _finish(self) -> None:
        out, plan = self.out, self.plan
        if self.multi:
            plan.warn(SHEET_STUDENTS, 0, "Группа", rt.TWO_GROUPS_TEXT.format(n=len(self.multi)), "TWO_GROUPS_IN_FILE")
        if self.money_unwritten:      # 36.7: ONE line for the file
            plan.warn(SHEET_STUDENTS, 0, "Остаток", rt.opening_not_written(self.money_unwritten), "OPENING_NOT_WRITTEN")
        file_groups: Dict[str, List[str]] = defaultdict(list)
        for st in self.rows:
            if st.person is not None and st.gname not in file_groups[pid(st.person)]:
                file_groups[pid(st.person)].append(st.gname)
        for st in self.waiting:      # a row that waits for another (its leader of rule 2, or the row it refers to): the chain ends in a row without an answer - that row is a real question
            end = st
            while end.leader is not None or (end.chosen or "").startswith("row:"):
                end = end.leader if end.leader is not None else self.by_no[int(end.chosen[4:])]
            self.needed.add(end.row)
        out.review = [self._card(st, res, file_groups) for st, res in (self.cards[k] for k in sorted(self.cards))]
        out.situations = self._situations(out.review)
        out.plan_token = hid(self.file_hash, self.today.isoformat(), [self._descriptor(st) for st in self.rows])

    def run(self) -> Resolved:
        self._load_people()
        self._links()
        self._classes()
        self._load_state([s for st in self.rows for s in st.link_students])
        self._prepare()
        for st in self.rows:
            self._person(st)
            res = self._outcome(st)
            if res["code"] == "wait":
                self.waiting.append(st)
            if not st.hidden and (st.rule == 4 or "others" in res):
                self.cards[st.row] = (st, res)
        self._finish()
        return self.out


def resolve(plan: Any, db: Session, org_id: Any, rows: List[Dict[str, Any]], **kw: Any) -> Resolved:
    return Resolver(plan, db, org_id, rows, **kw).run()
