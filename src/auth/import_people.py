"""«Это он или другой?» in the import (ALGO-80 step 4, SPEC 16.3, 16.5-16.10, 20): who the student rows of the file are, the questions the person must answer, and what each row becomes.

``resolve`` is ONE path for the preview and the write (SPEC 20.1): the same file and the same ``decisions`` give the same counters, skips, questions and rows to write.  It does not write.
A row becomes one of: a NEW student; an EXISTING student (confirmed by the key of the name AND of the phone, or recognised by an answer); «counted as the same» (``presumed``: he is already in the group of
the row and a phone is missing on a side); a row that WAITS for a required answer; a planned skip.  The rules of the table 16.3 with the corrections 20.5 (а-з) are named at the places that hold them.

Every text of a question is the server's (LESSONS 143).  The id of a question is a hash of what the person is asked about (the file, the rows, the key of the name, the candidates with the archive flag and
their live groups, the group of the row, «the leave of today would be undone», the working day), NOT of free seats or an open lesson (SPEC 20.4); the ``plan_token`` also covers the list «counted as the same».
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from datetime import date
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from . import leave_undo
from .import_service import SHEET_STUDENTS
from .models import Group, Student, StudentGroup
from .name_keys import extra_words_only, name_key, name_key_strict, phone_key
from .ops_schemas import (
    ImportDecisions,
    Presumed,
    PresumedTexts,
    Question,
    QuestionCompareLine,
    QuestionItem,
    QuestionOption,
    QuestionRowChoice,
    QuestionRowOption,
    QuestionSecondStep,
)
from . import import_question_texts as qt
from .import_question_texts import ADD_BOTH, ADD_MANY, FILE_PAIR, IDENTITY, IDENTITY_BULK, ORDINALS, SECOND_GROUP_BULK

NBSP = " "
SAME_PERSON_ACTION = "import_same_student"      # the action of the journal row (30 characters at most)
OTHER_PERSON_ACTION = "import_other_student"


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


def quoted(names: List[str]) -> str:
    return ", ".join(f"«{n}»" for n in names)


def student_name(student: Student) -> str:
    return f"{student.last_name} {student.first_name}"


class Kind(str, Enum):
    """What a row of the file is at this step of the plan."""

    NEW = "new"      # a new student (the first row of him creates the card)
    EXISTING = "existing"      # a student of the centre: confirmed, or recognised by an answer
    PRESUMED = "presumed"      # «counted as the same»: he is already in the group of the row
    PENDING = "pending"      # waits for the answer to a required question of its own
    BULK = "bulk"      # waits for the answer to a common question
    GATED = "gated"      # the group cannot take him now: the planned skip with the reason
    PERSON_PENDING = "person_pending"      # waits for the answer to a question about the rows of one name in the file


@dataclass
class Row:
    """One student row of the file with what the plan knows about it."""

    item: Dict[str, Any]
    row: int
    full: str
    fio: str
    fio_strict: str      # the strict key (21.5): only it, with the phone, CONFIRMS a student
    pk: Optional[str]
    gkey: str
    gname: str
    group: Optional[Group]
    target: Optional[Dict[str, Any]]
    cands: List[Student] = field(default_factory=list)
    kind: Kind = Kind.NEW
    student: Optional[Student] = None
    consent: Optional[bool] = None      # the second group of an existing student: True add, False declined, None waits
    same_note: bool = False
    other_note: bool = False
    gate: Optional[Tuple[str, Dict[str, Any]]] = None
    card_id: str = ""
    card_cands: List[Student] = field(default_factory=list)
    override: bool = False
    presumed_student: Optional[Student] = None
    leftover: bool = False      # a student of the group answers another row of the file already: this row is a second one of the name
    card_listed: bool = False      # the row has a question of its own on the screen
    special: bool = False      # the student was moved OUT of this group today: «Добавить снова?»
    person: Optional[str] = None
    anchor: Optional["Row"] = None
    anchor_hint: Optional["Row"] = None      # a second row of the name: the row of the file that already answers the student of the group


@dataclass
class Resolved:
    students: List[Dict[str, Any]] = field(default_factory=list)
    questions: List[Question] = field(default_factory=list)
    presumed: List[Presumed] = field(default_factory=list)
    presumed_texts: Optional[PresumedTexts] = None
    plan_token: str = ""
    stale: bool = False      # the decisions name an id, a row or a partition this file does not have now (the data changed)
    added_to: Dict[Any, Group] = field(default_factory=dict)
    invalid: Optional[Tuple[int, int]] = None      # 27.2: an answer of a ``file_pair`` makes one student of two rows that cannot be one (the first such pair)


class Resolver:
    def __init__(self, plan: Any, db: Session, org_id: Any, rows: List[Dict[str, Any]], *, org_groups: Dict[str, Group], group_by_key: Dict[str, Dict[str, Any]],
                 occupancy_of, busy_of, file_hash: str, today: date, decisions: Optional[ImportDecisions]) -> None:
        self.plan, self.db, self.org_id = plan, db, org_id
        self.org_groups, self.group_by_key = org_groups, group_by_key
        self.occupancy_of, self.busy_of = occupancy_of, busy_of
        self.file_hash, self.today = file_hash, today
        self.answers = dict(decisions.answers) if decisions else {}
        self.overrides = dict(decisions.overrides) if decisions else {}
        self.out = Resolved()
        self.hidden_ids: Set[str] = set()      # questions that are NOT shown because the group cannot take the row now (a lesson, no seat, the archive): they stay in the token (21.6)
        self.rows = [self._row(item) for item in rows]
        self.live: Dict[Any, List[Group]] = {}
        self.history: Dict[Tuple[Any, Any], Dict[str, Any]] = {}
        self.moved_out: Set[Any] = set()      # the closed stays of the plan that a transfer moved the student OUT of (one query for all)
        self._returns: Dict[Tuple[Any, Any], Tuple[Optional[str], bool]] = {}
        self.archived_group: Dict[Any, str] = {}
        self.planned_seats: Dict[str, int] = {}
        self.student_groups: Dict[Any, Set[str]] = defaultdict(set)      # student id -> keys of the groups of the rows PLANNED to enrol him
        self.rows_of_student: Dict[Any, Set[str]] = defaultdict(set)      # student id -> keys of the groups of every row about him
        self.multi: Set[Any] = set()
        self.bulk_rows: Dict[str, List[Row]] = {SECOND_GROUP_BULK: [], IDENTITY_BULK: []}

    # ------------------------------------------------------------------------------------------------------------------ the directory
    def _row(self, item: Dict[str, Any]) -> Row:
        target = self.group_by_key.get(item["key"])
        group = target["group"] if target else self.org_groups.get(item["key"])
        name = group.name if group is not None else item["group_name"].strip()
        return Row(item=item, row=item["row"], full=f"{item['last']} {item['first']}", fio=name_key(item["last"], item["first"]), fio_strict=name_key_strict(item["last"], item["first"]), pk=phone_key(item["phone"]),
                   gkey=item["key"], gname=name, group=group, target=target)

    def _load_people(self) -> None:
        by_key: Dict[str, List[Student]] = defaultdict(list)
        by_phone: Dict[str, List[Student]] = defaultdict(list)
        self.skey: Dict[Any, str] = {}
        self.skey_strict: Dict[Any, str] = {}
        self.order: Dict[Any, int] = {}
        for index, student in enumerate(self.db.query(Student).filter(Student.org_id == self.org_id).order_by(Student.created_at, Student.id).all()):
            key = name_key(student.last_name, student.first_name)
            self.skey[student.id], self.order[student.id] = key, index
            self.skey_strict[student.id] = name_key_strict(student.last_name, student.first_name)
            by_key[key].append(student)
            pk = phone_key(student.student_phone)
            if pk is not None:
                by_phone[pk].append(student)
        self.by_key, self.by_phone = by_key, by_phone

    def _candidates(self, fio: str, pk: Optional[str]) -> List[Student]:
        out = list(self.by_key.get(fio, []))
        if pk is not None and fio:      # 20.8: the same phone and the names differ only by extra words (a patronymic, «угли»): a candidate WITH a question, never confirmed
            have = {s.id for s in out}
            out += [s for s in self.by_phone.get(pk, []) if s.id not in have and extra_words_only(self.skey[s.id], fio)]
        out.sort(key=lambda s: self.order[s.id])
        return out

    def _confirmed(self, st: Row) -> List[Student]:
        """16.2 / 21.5: the same STRICT key of the name (ё and э are not folded) and the same non-empty key of the phone (live ones first: an archived one only when there is no other)."""
        sure = [c for c in st.cands if st.pk is not None and self.skey_strict[c.id] == st.fio_strict and phone_key(c.student_phone) == st.pk]
        live = [c for c in sure if c.status != "archived"]
        return live or sure[:1]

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
                seen = self.history.get((m.student_id, m.group_id))      # 21.10: the stay that ended LAST (a student who came and left twice has two closed stays)
                if seen is None or (m.left_at is not None and (seen["left_at"] is None or m.left_at > seen["left_at"])):
                    self.history[(m.student_id, m.group_id)] = {"membership": m, "left_at": m.left_at}
            if self.history:
                from src.models.auth import MembershipTransfer

                self.moved_out = {mid for (mid,) in self.db.query(MembershipTransfer.from_membership_id).filter(
                    MembershipTransfer.from_membership_id.in_([h["membership"].id for h in self.history.values()]), MembershipTransfer.voided_at.is_(None)).all()}
        bare = [sid for sid in ids if not self.live.get(sid)]
        if bare:
            rows = (self.db.query(StudentGroup.student_id, Group.name, StudentGroup.left_at, StudentGroup.joined_at).join(Group, Group.id == StudentGroup.group_id)
                    .filter(StudentGroup.student_id.in_(bare), Group.status != "active").all())
            best: Dict[Any, Any] = {}
            for sid, name, left_at, joined_at in rows:
                moment = left_at or joined_at
                if sid not in best or (moment is not None and (best[sid][0] is None or moment > best[sid][0])):
                    best[sid] = (moment, name)
            self.archived_group = {sid: name for sid, (_m, name) in best.items()}

    def live_ids(self, student: Student) -> List[Any]:
        return sorted((g.id for g in self.live.get(student.id, [])), key=str)

    def live_names(self, student: Student) -> List[str]:
        return sorted((g.name for g in self.live.get(student.id, [])), key=str.casefold)

    def in_group(self, student: Student, st: Row) -> bool:
        return st.group is not None and any(g.id == st.group.id for g in self.live.get(student.id, []))

    def others_of(self, student: Student, st: Row) -> List[Group]:
        return sorted((g for g in self.live.get(student.id, []) if st.group is None or g.id != st.group.id), key=lambda g: g.name.casefold())

    def return_kind(self, student: Student, st: Row) -> Tuple[Optional[str], bool]:
        """16.5 / 20.5 з: ``(kind, undone)`` - the student left the group of the row before: ``today`` (the leave is cancelled by ``leave_undo.would_undo``), ``today_kept`` (it is not),
        ``transferred_today`` (he was moved OUT of this group today), ``earlier``; ``None`` when he never left it."""
        if st.group is None:
            return None, False
        slot = (student.id, st.group.id)      # 21.10: ONE answer for a (student, group) pair in a plan - the card, the common question, the line and the text all ask it
        if slot not in self._returns:
            self._returns[slot] = self._return_kind(student, st)
        return self._returns[slot]

    def _return_kind(self, student: Student, st: Row) -> Tuple[Optional[str], bool]:
        info = self.history.get((student.id, st.group.id))
        if info is None:
            return None, False
        if not leave_undo.left_today(info["left_at"], self.today):
            return "earlier", False
        if info["membership"].id in self.moved_out:      # 26.5: moved OUT today - the answer of ``would_undo`` is not needed (and not asked)
            return "transferred_today", False
        undone = leave_undo.would_undo(self.db, info["membership"], info["left_at"], self.today, [], False)
        return ("today", True) if undone else ("today_kept", False)

    # ------------------------------------------------------------------------------------------------------------------ the answers
    def answer(self, qid: str) -> Any:
        return self.answers.get(qid)

    def static_gate(self, st: Row) -> Optional[Tuple[str, Dict[str, Any]]]:
        """The refusal a QUESTION is not asked about (SPEC 20.4: free seats and a lesson do not enter the id): an open lesson, no free seat NOW (the seats of this file are counted at the outcome)."""
        group = st.group
        if group is None:
            return None
        if group.status != "active":
            return "GROUP_ARCHIVED", {}
        if self.busy_of(group.id):
            return "LESSON_IN_PROGRESS", {}
        limit = group.max_students
        taken = self.occupancy_of(group.id)
        if limit is not None and taken >= limit:
            return "GROUP_FULL", {"limit": limit, "taken": taken}
        return None

    # ------------------------------------------------------------------------------------------------------------------ the run
    def run(self) -> Resolved:
        self._load_people()
        for st in self.rows:
            st.cands = self._candidates(st.fio, st.pk)
        self._load_state([c for st in self.rows for c in st.cands])
        self._classify()
        self._bulk_answers()
        self._pools()
        self._outcomes()
        self._finish()
        return self.out

    # ------------------------------------------------------------------------------------------------------------------ phase 1: who is the row
    def _classify(self) -> None:
        consumed: Dict[Any, Set[Any]] = defaultdict(set)      # group id -> students taken by a row of the file («the same», confirmed)
        owner: Dict[Tuple[Any, Any], Row] = {}      # (group id, student id) -> the row that took him: the ANCHOR of a later or an earlier row of the same name (21.2)
        unsure: List[Row] = []
        bulk_taken: Set[Tuple[Any, Any]] = set()      # (student, group) of the rows already in the common question «are they the same?»
        for st in self.rows:
            if not st.cands:
                st.kind = Kind.NEW
                continue
            sure = self._confirmed(st)
            if len(sure) >= 2:      # 20.5 д: two confirmed in the centre (a double already) - between them
                st.card_cands = sure
                self._card(st)
            elif sure:
                st.student, st.kind = sure[0], Kind.EXISTING
                if st.group is not None:
                    consumed[st.group.id].add(sure[0].id)
                    owner.setdefault((st.group.id, sure[0].id), st)
                self._existing_second_group(st)
            else:
                unsure.append(st)
        for st in unsure:      # 20.5 а: «counted as the same» only when he is in the group of the row AND a phone is missing on a side; each student of the group answers ONE row
            live = [c for c in st.cands if c.status != "archived"]
            eligible = []
            if st.group is not None:
                eligible = [c for c in live if self.in_group(c, st) and (st.pk is None or phone_key(c.student_phone) is None)]
            free = [c for c in eligible if c.id not in consumed[st.group.id]] if eligible else []
            rivals = sum(1 for o in unsure if o.group is st.group and o.fio == st.fio)      # the rows of the file that compete for the students of this name in this group
            if len(free) >= 2 and rivals < len(free):      # 27.3: more students of the centre of this name in the group than rows, nothing tells them apart: the person chooses (never «the first by date»); with as many rows as students each row answers ONE of them and the outcome does not depend on who is who (a repeat of the same file asks nothing)
                st.card_cands = live
                self._card(st)
                continue
            if free:
                pick = free[0]
                consumed[st.group.id].add(pick.id)
                owner[(st.group.id, pick.id)] = st
                st.student, st.kind, st.presumed_student = pick, Kind.PRESUMED, pick
                if self.overrides.get(str(st.row)) == "other":
                    st.kind, st.override, st.other_note, st.student = Kind.NEW, True, True, None
                    consumed[st.group.id].discard(pick.id)      # 21.3: «another student» does not hold the candidate - the next row of the name is asked about him
                    owner.pop((st.group.id, pick.id), None)
                continue
            if eligible:      # every such student answers another row: this is the second row of the name in the group (16.3 Г, 20.5 в)
                st.kind, st.leftover = Kind.NEW, True
                st.anchor_hint = next((owner[(st.group.id, c.id)] for c in eligible if (st.group.id, c.id) in owner), None)      # 21.2: the row that took him, ABOVE or below this one
                continue
            if st.pk is None and len(st.cands) == 1 and live and phone_key(live[0].student_phone) is None and self.others_of(live[0], st) \
                    and self.return_kind(live[0], st)[0] != "transferred_today":      # 20.5 з: moved out of this group today - a card of his own, not the common question
                st.card_cands = live
                if st.group is not None and (live[0].id, st.group.id) in bulk_taken:      # 27.4: the SECOND row of the name of one group is never a member of the common question («Да, это они» would make it a repeat the person did not see): a card of its own
                    self._card(st)
                    continue
                if st.group is not None:
                    bulk_taken.add((live[0].id, st.group.id))
                self._identity_bulk_member(st)
                continue
            st.card_cands = live or st.cands
            self._card(st)
        rows_by_no = {str(st.row): st for st in self.rows}
        for key in self.overrides:      # 20.4 / 26.2: a switch of a row that is not in the file or has no candidate of its name is a stale state; a row that has a candidate but is not «counted as the same» NOW
            row = rows_by_no.get(key)      # (the person gave the neighbour row back) simply does not apply: the plan goes on, the answer is not lost
            if row is None or not row.cands:
                self.out.stale = True

    def _card_id(self, st: Row, cands: List[Student]) -> str:
        undo = []
        for c in cands:
            kind, undone = self.return_kind(c, st)
            undo.append([str(c.id), kind in ("today", "transferred_today"), undone])
        return hid(self.file_hash, IDENTITY, st.row, st.fio, [[str(c.id), c.status == "archived", [str(i) for i in self.live_ids(c)]] for c in cands], st.gkey,
                   str(st.group.id) if st.group else "", undo, self.today.isoformat())

    def _card(self, st: Row) -> None:
        """A required question about one row (SPEC 16.3 В, 20.5 д): the candidates of the card, the answer, the second step when the chosen one has other groups."""
        gate = self.static_gate(st)
        st.card_id = self._card_id(st, st.card_cands)
        if gate is not None and not any(self.in_group(c, st) for c in st.card_cands):      # nothing can be done in this group: no question on the screen, the reason of the skip at the outcome (21.6)
            st.kind, st.gate = Kind.GATED, gate
            self.hidden_ids.add(st.card_id)
            return
        st.card_listed = True
        ans = self.answer(st.card_id)
        st.kind = Kind.PENDING
        if ans is None or not ans.choice:
            return
        by_key = {"same" if len(st.card_cands) == 1 else str(c.id): c for c in st.card_cands}
        if ans.choice == "other":
            st.kind, st.other_note = Kind.NEW, True
            return
        chosen = by_key.get(ans.choice)
        if chosen is None:
            self.out.stale = True
            return
        st.student, st.same_note = chosen, True
        self._existing_second_group(st, step=ans.second_step)

    def _existing_second_group(self, st: Row, step: Optional[str] = None) -> None:
        """The student of the row is known; when he is in OTHER live groups the row needs the person's consent for a second group (one common question for the confirmed, a step of the card for the rest)."""
        student = st.student
        assert student is not None
        if student.status == "archived" or self.in_group(student, st) or not self.others_of(student, st):
            st.kind = Kind.EXISTING
            return
        kind, _undone = self.return_kind(student, st)
        if st.card_id:      # a card: its own second step
            if step in ("add", "skip"):
                st.kind, st.consent = Kind.EXISTING, step == "add"
            else:
                st.kind = Kind.PENDING
            return
        if kind == "transferred_today":      # 20.5 з: moved OUT of this group today - a card of its own
            st.card_cands, st.special = [student], True
            st.card_id = self._card_id(st, [student])
            gate = self.static_gate(st)
            if gate is not None:
                st.kind, st.gate = Kind.GATED, gate
                self.hidden_ids.add(st.card_id)
                return
            st.card_listed = True
            ans = self.answer(st.card_id)
            st.kind = Kind.PENDING
            if ans is not None and ans.choice in ("add", "skip"):
                st.kind, st.consent = Kind.EXISTING, ans.choice == "add"
            elif ans is not None and ans.choice:
                self.out.stale = True
            return
        st.gate = self.static_gate(st)      # 21.6: a row of a group that cannot take him stays in the common question (its id), and is skipped with the reason at the outcome
        st.kind = Kind.BULK
        self.bulk_rows[SECOND_GROUP_BULK].append(st)

    def _identity_bulk_member(self, st: Row) -> None:
        st.card_id = self._card_id(st, st.card_cands)      # the card of the row: it appears when the person chooses «по одному»
        st.gate = self.static_gate(st)
        st.kind = Kind.BULK
        self.bulk_rows[IDENTITY_BULK].append(st)

    # ------------------------------------------------------------------------------------------------------------------ the common questions
    def _bulk_id(self, kind: str, members: List[Row]) -> str:
        return hid(self.file_hash, kind, [[m.row, str(m.cands[0].id) if kind == IDENTITY_BULK else str(m.student.id), [str(i) for i in self.live_ids(m.student or m.cands[0])], m.gkey,
                                           self.return_kind(m.student or m.cands[0], m)[0]] for m in members], self.today.isoformat())

    def _bulk_answers(self) -> None:
        """The common questions.  ``members`` = every row of the kind (the id and the allowed rows of «по одному» are counted over ALL of them, 21.6); the person sees and the answer moves only the rows whose group
        can take them now - a row of a group with a lesson is skipped with the reason at the outcome, whatever the answer."""
        self.bulk_info: Dict[str, Dict[str, Any]] = {}
        for kind, members in self.bulk_rows.items():
            if not members:
                continue
            qid = self._bulk_id(kind, members)
            visible = [m for m in members if m.gate is None]
            for m in members:
                if m.gate is not None:
                    m.kind = Kind.GATED
            if not visible:
                self.hidden_ids.add(qid)
                continue
            ans = self.answer(qid)
            info = {"id": qid, "members": visible, "choice": None, "selected": None}
            self.bulk_info[kind] = info
            if ans is None or not ans.choice:
                for m in visible:
                    m.kind = Kind.PENDING
                continue
            choice = ans.choice
            if choice not in (("all", "none", "by_one") if kind == SECOND_GROUP_BULK else ("add", "skip", "other", "by_one")):
                self.out.stale = True
                for m in visible:
                    m.kind = Kind.PENDING
                continue
            info["choice"] = choice
            if choice == "by_one":
                selected = sorted({int(r) for r in (ans.selected_rows or [])})
                if kind == SECOND_GROUP_BULK:
                    allowed = {m.row for m in members}
                    if not selected or any(r not in allowed for r in selected):
                        self.out.stale = self.out.stale or bool(selected)
                        for m in visible:
                            m.kind = Kind.PENDING
                        info["selected"] = []
                        continue
                    shown = {m.row for m in visible}
                    info["selected"] = [r for r in selected if r in shown]
                    for m in visible:
                        m.consent, m.kind = m.row in selected, Kind.EXISTING
                else:      # identity_bulk: the rows become ordinary cards
                    info["selected"] = selected
                    for m in visible:
                        self._bulk_to_card(m)
                continue
            if kind == SECOND_GROUP_BULK:
                for m in visible:
                    m.consent, m.kind = choice == "all", Kind.EXISTING
            else:
                for m in visible:
                    if choice == "other":
                        m.kind, m.other_note, m.student = Kind.NEW, True, None
                    else:      # add / skip: «Да, это они»
                        m.student, m.same_note, m.consent, m.kind = m.cands[0], True, choice == "add", Kind.EXISTING

    def _bulk_to_card(self, st: Row) -> None:
        st.card_listed = True
        ans = self.answer(st.card_id)
        st.kind = Kind.PENDING
        if ans is None or not ans.choice:
            return
        if ans.choice == "other":
            st.kind, st.other_note = Kind.NEW, True
        elif ans.choice == "same":
            st.student, st.same_note = st.cands[0], True
            self._existing_second_group(st, step=ans.second_step)
        else:
            self.out.stale = True

    # ------------------------------------------------------------------------------------------------------------------ phase 2: the same name inside the file
    def _pools(self) -> None:
        """SPEC 16.3 Г, 20.5 в/г, 26.1: ONE set per SOFT key of the name - every row that became a NEW student, whatever its group - and the ANCHORS: one per group, the row that already holds the student of the centre
        in the group of a second row of the name (that second row is a repeat of him or another student).  Rows with equal non-empty phones (and the same strict name) are ONE student without a question; anything else
        that may be one person - two rows without phones, different phones, a second row against its anchor - is asked in ONE ``file_pair`` question that holds all of the set, anchors included (the answer is a partition).
        An anchor and a row can be one person only when the row is a second row of THE group of the anchor (a row of another group answered «another student» about the same student of the centre, 26.1)."""
        self.pairs: List[Dict[str, Any]] = []
        pools: Dict[str, List[Row]] = defaultdict(list)
        for st in self.rows:
            if st.kind == Kind.NEW:
                pools[st.fio].append(st)
        for fio, rows in self._merged(pools).items():
            anchors: Dict[str, Row] = {}
            for st in rows:
                hint = st.anchor_hint
                if st.leftover and hint is not None and hint.student is not None and hint.kind != Kind.NEW:
                    anchors.setdefault(st.gkey, hint)
            anchor_entity: Dict[str, List[Row]] = {gkey: [a] for gkey, a in anchors.items()}
            by_anchor_pk: Dict[Tuple[str, str, str], List[Row]] = {(gkey, a.pk, a.fio_strict): anchor_entity[gkey] for gkey, a in anchors.items() if a.pk is not None}      # the equal phone of a second row of the group of an anchor
            free: List[List[Row]] = []
            by_pk: Dict[Tuple[str, str, str], List[Row]] = {}      # 21.5: one phone joins rows of ONE strict name only; 26.1: the rows of a group that has an anchor are joined by a phone only INSIDE the group
            for st in rows:      # (a row of an anchored group and a row of another group with one phone are NOT merged in silence - they are asked)
                if st.leftover and st.pk is not None and (st.gkey, st.pk, st.fio_strict) in by_anchor_pk:
                    by_anchor_pk[(st.gkey, st.pk, st.fio_strict)].append(st)
                    continue
                scope = (st.pk, st.fio_strict, st.gkey if st.gkey in anchors else "")
                if st.pk is not None and scope in by_pk:
                    by_pk[scope].append(st)
                    continue
                free.append([st])
                if st.pk is not None:
                    by_pk[scope] = free[-1]
            attached = [gkey for gkey in anchors if any(self._joins_anchor(e, gkey) for e in free)]      # an anchor with no row that may be him is not part of the question
            if len(free) >= 2 or attached:      # 21.1: two students of one name in the file are never told apart or joined in silence
                self._pair_question(fio, [anchor_entity[g] for g in attached] + free, {anchors[g].row for g in attached})
            else:
                for e in free:
                    self._person(e, None)
            for gkey, e in anchor_entity.items():
                if gkey not in attached and len(e) > 1:      # rows of the same name and the same phone as an anchor that is not asked about: his repeats
                    self._person(e, anchors[gkey])

    @staticmethod
    def _merged(pools: Dict[str, List[Row]]) -> Dict[str, List[Row]]:
        """27.1: two sets whose names differ only by extra words (a patronymic, «угли») and that have rows with ONE phone are ONE set: the strict keys of such rows differ, so they stay separate students and are asked in ONE
        ``file_pair`` question (the same rule as 20.8 against the students of the centre).  A set that is alone keeps its key (and the id of its question)."""
        keys = sorted(pools)
        parent = {k: k for k in keys}

        def find(k: str) -> str:
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        phones = {k: {r.pk for r in pools[k] if r.pk is not None} for k in keys}
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                if phones[a] & phones[b] and extra_words_only(a, b):
                    parent[find(b)] = find(a)
        groups: Dict[str, List[str]] = defaultdict(list)
        for k in keys:
            groups[find(k)].append(k)
        out: Dict[str, List[Row]] = {}
        for members in groups.values():
            out[" | ".join(members) if len(members) > 1 else members[0]] = sorted((r for k in members for r in pools[k]), key=lambda r: r.row)
        return out

    @staticmethod
    def _joins_anchor(entity: List[Row], gkey: str) -> bool:
        """The rows of an entity may be the student held by the anchor of the group ``gkey`` only when each is a second row of the name in THAT group."""
        return all(r.leftover and r.gkey == gkey for r in entity)

    @staticmethod
    def _person(entity: List[Row], anchor: Optional[Row]) -> None:
        """A set of rows that is ONE student: the first of them creates him, the rest are his other groups or a repeat; with an anchor the student is the existing one."""
        rows = [r for r in sorted(entity, key=lambda r: r.row) if r.kind in (Kind.NEW, Kind.PERSON_PENDING)]
        if not rows:
            return
        for r in rows:
            r.person = f"p{rows[0].row}"
            r.anchor = anchor

    def _pair_question(self, fio: str, entities: List[List[Row]], anchors: Set[int]) -> None:
        reps = [e[0] for e in entities]
        qrows = sorted(r.row for r in reps)
        qid = hid(self.file_hash, FILE_PAIR, fio, [[r.row, r.gkey, r.pk or "", str(r.student.id) if r.row in anchors and r.student is not None else ""] for r in reps], self.today.isoformat())
        by_row = {e[0].row: e for e in entities}
        ans = self.answer(qid)
        partition, draft = None, None
        if ans is not None:
            partition = ans.partition
            if partition is None and ans.choice in ("same", "different") and len(qrows) == 2:
                partition = [qrows] if ans.choice == "same" else [[r] for r in qrows]
            flat = [r for part in (partition or []) for r in part]
            if partition is None or any(not part for part in partition) or len(flat) != len(set(flat)) or not set(flat) <= set(qrows):
                self.out.stale = self.out.stale or partition is not None or bool(ans.choice)      # a row the question does not have, a row twice, an empty student, an answer of another shape
                partition = None
            elif sorted(flat) != qrows:      # 27.2 а: the rows answered so far (the person is on his way): NOT an error - the options of the rest are worked out from them, the question stays open
                partition, draft = None, partition
            else:
                conflict = self._conflict(partition, by_row, anchors)
                if conflict is not None:      # 27.2 б: the whole answer is there, but one student of it is forbidden: nothing is written, the person is told which two rows cannot be one student
                    self.out.invalid = self.out.invalid or conflict
                    partition = None
        self.pairs.append({"id": qid, "reps": reps, "partition": partition, "draft": draft, "anchors": anchors, "by_row": by_row})
        if partition is None:
            for e in entities:
                for r in e:
                    if r.row not in anchors:
                        r.kind = Kind.PERSON_PENDING
            return
        for part in partition:
            held = next((by_row[row][0] for row in part if row in anchors), None)
            self._person([r for row in part for r in by_row[row]], held)

    def _conflict(self, partition: List[List[int]], by_row: Dict[int, List[Row]], anchors: Set[int]) -> Optional[Tuple[int, int]]:
        """The first two rows that cannot be ONE student in the answer, or ``None`` (27.2): the ONE rule, ``_part_holds``, for every student of the answer."""
        for part in partition:
            pair = self._broken(part, by_row, anchors)
            if pair is not None:
                return pair
        return None

    def _broken(self, part: List[int], by_row: Dict[int, List[Row]], anchors: Set[int]) -> Optional[Tuple[int, int]]:
        """26.1: a student of the centre is one person with at most ONE anchor, and only with the second rows of the name of THE group of that anchor; the pair of rows that breaks it, or ``None``."""
        held = [row for row in sorted(part) if row in anchors]
        if len(held) > 1:
            return held[0], held[1]
        if held:
            gkey = by_row[held[0]][0].gkey
            bad = next((row for row in sorted(part) if row != held[0] and not self._joins_anchor(by_row[row], gkey)), None)
            if bad is not None:
                return held[0], bad
        return None

    def _part_holds(self, part: List[int], by_row: Dict[int, List[Row]], anchors: Set[int]) -> bool:
        return self._broken(part, by_row, anchors) is None

    # ------------------------------------------------------------------------------------------------------------------ phase 3: what happens to each row
    def _skip(self, st: Row, code: str, **ctx: Any) -> None:
        ops = _ops()
        self.plan.skip(st.row, code, ops.SKIP_TEXT[code].format(group=st.gname, **ctx), st.full, st.gname, **ctx)
        if code == "ALREADY_IN_GROUP":
            self.plan.counts.students_unchanged += 1
        else:
            self.plan.counts.students_skipped += 1

    def _refusal(self, st: Row) -> Optional[Tuple[str, Dict[str, Any]]]:
        group = st.group
        if group is not None and self.busy_of(group.id):
            return "LESSON_IN_PROGRESS", {}
        limit = group.max_students if group is not None else (st.target["max"] if st.target else 30)
        if limit is None:
            return None
        taken = (self.occupancy_of(group.id) if group is not None else 0) + self.planned_seats.get(st.gkey, 0)
        if taken >= limit:
            return "GROUP_FULL", {"limit": limit, "taken": taken}
        return None

    def _outcomes(self) -> None:
        counts = self.plan.counts
        self.person_groups: Dict[str, Set[str]] = defaultdict(set)
        self.person_first: Dict[str, Row] = {}
        for st in self.rows:
            group = st.group
            if group is not None and group.status != "active":
                self._skip(st, "GROUP_ARCHIVED")
                if st.student is not None:
                    counts.students_existing += 1
                continue
            if st.kind == Kind.GATED:
                self._skip(st, st.gate[0], **st.gate[1])
                continue
            if st.kind in (Kind.PENDING, Kind.BULK, Kind.PERSON_PENDING):
                counts.students_pending += 1
                counts.students_existing += 1 if st.student is not None else 0      # the student of the centre is known (a confirmed one in other groups)
                continue
            if st.presumed_student is not None:
                self.out.presumed.append(Presumed(row=st.row, full_name=st.full, group=st.gname, student_id=str(st.presumed_student.id), state_text="— создадим новую карточку" if st.override else ""))
            if st.kind == Kind.PRESUMED:
                counts.students_existing += 1
                self._skip(st, "ALREADY_IN_GROUP")
            elif st.student is not None:
                self._existing_row(st)
            else:
                self._new_row(st)
        self.out.presumed.sort(key=lambda p: p.row)

    def _enrol(self, st: Row, *, mode: str, existing: Optional[Student], person: Optional[str], base: List[Any]) -> Optional[Dict[str, Any]]:
        refusal = self._refusal(st)
        if refusal is not None:
            self._skip(st, refusal[0], **refusal[1])
            return None
        self.planned_seats[st.gkey] = self.planned_seats.get(st.gkey, 0) + 1
        if st.group is not None:
            self.out.added_to[st.group.id] = st.group
        self.plan.counts.students_enrolled += 1
        item = {**st.item, "existing": existing, "group_id": st.group.id if st.group is not None else None, "mode": mode, "base": base, "person": person,
                "same_note": st.same_note, "other_note": st.other_note}
        self.out.students.append(item)
        if st.pk is not None:      # 16.6: the same phone at a student with ANOTHER name: a calm line, never a question
            names = [student_name(s) for s in self.by_phone.get(st.pk, []) if self.skey[s.id] != st.fio and s not in st.cands]
            if names:
                self.plan.warn(SHEET_STUDENTS, st.row, "Телефон", f"Этот телефон уже указан у {'ученика' if len(names) == 1 else 'учеников'} {quoted(names[:3])}", "PHONE_SHARED")
        return item

    def _existing_row(self, st: Row) -> None:
        plan, student = self.plan, st.student
        plan.counts.students_existing += 1
        seen = self.rows_of_student[student.id]      # the groups of the earlier rows of the file about the same student (16.3 Г: the second row of the same group is a repeat)
        if st.gkey in seen:
            self._skip(st, "DUPLICATE_IN_FILE")
            return
        seen.add(st.gkey)
        if student.status == "archived":
            self._skip(st, "STUDENT_ARCHIVED")
            return
        if self.in_group(student, st):
            self._skip(st, "ALREADY_IN_GROUP")
            return
        prior = self.student_groups[student.id]
        others = self.others_of(student, st)
        if others and st.consent is not True:
            if st.consent is False:
                self._skip(st, "SECOND_GROUP_DECLINED", other="», «".join(g.name for g in others))
            else:
                plan.counts.students_pending += 1
            return
        item = self._enrol(st, mode="add" if (others or prior) else "transfer", existing=student, person=None, base=self.live_ids(student))
        if item is None:
            return
        if prior:
            self.multi.add(student.id)
        prior.add(st.gkey)
        if item.get("opening") is not None:
            plan.warn(SHEET_STUDENTS, st.row, "Остаток", "В файле у него указаны оплата или долг — для уже существующего ученика они не запишутся. Внесите в его карточке")
            item["opening"] = None
        kind, undone = self.return_kind(student, st)
        if kind is not None:
            plan.warn(SHEET_STUDENTS, st.row, "Группа", qt.RETURN_EARLIER if kind == "earlier" else (qt.RETURN_TODAY if undone else qt.RETURN_TODAY_KEPT), "RETURN_TO_GROUP")

    def _new_row(self, st: Row) -> None:
        plan = self.plan
        person = st.person or f"p{st.row}"
        if st.anchor is not None:      # the same student as the earlier row that is an existing one: the repeat of a row
            self._skip(st, "DUPLICATE_IN_FILE")
            return
        prior = self.person_groups[person]
        if st.gkey in prior:
            self._skip(st, "DUPLICATE_IN_FILE")
            return
        follower = bool(prior)
        if self._enrol(st, mode="add" if follower else "transfer", existing=None, person=person, base=[]) is None:
            return
        if follower:
            self.multi.add(person)
            first = self.person_first[person]
            if (first.item["class_level"], first.item["comment"]) != (st.item["class_level"], st.item["comment"]):      # 16.4: the class and the comment are the first row's
                plan.warn(SHEET_STUDENTS, st.row, "Класс", f"Класс и комментарий взяты из строки {first.row} — в этой строке они другие", "PERSON_DATA_DIFFERS")
        else:
            plan.counts.students_new += 1
            self.person_first[person] = st
        prior.add(st.gkey)
        if st.item["opening"] is not None:
            plan.counts.openings += 1

    # ------------------------------------------------------------------------------------------------------------------ the questions and the token
    def _finish(self) -> None:
        out, plan = self.out, self.plan
        if self.multi:
            plan.warn(SHEET_STUDENTS, 0, "Группа", qt.TWO_GROUPS_TEXT.format(n=len(self.multi)), "TWO_GROUPS_IN_FILE")
        questions = [self._card_question(st) for st in self.rows if st.card_listed]
        questions += [self._bulk_question(kind, info) for kind, info in self.bulk_info.items()]
        questions += [self._pair_out(info) for info in self.pairs]
        questions.sort(key=lambda q: (min(q.rows), q.kind))
        out.questions = questions
        if out.presumed:
            out.presumed_texts = PresumedTexts(title=qt.presumed_title(len(out.presumed)), caption=qt.PRESUMED_CAPTION, note=qt.PRESUMED_NOTE)
        out.plan_token = hid(self.file_hash, sorted({q.id for q in questions} | self.hidden_ids), [[p.row, p.student_id] for p in out.presumed])

    # --- the cards
    def _where(self, c: Student) -> str:
        if c.status == "archived":
            return "в архиве"
        groups = self.live_names(c)
        if groups:
            return ", ".join(groups)
        if self.archived_group.get(c.id):
            return f"без группы (был в «{self.archived_group[c.id]}», в архиве)"
        return "без группы"

    def _centre_text(self, c: Student) -> str:
        """The line of a student of the centre in a comparison: where he is, the phone, the class, when he was added."""
        added = f" · добавлен {c.created_at.strftime('%d.%m.%Y')}" if c.created_at else ""
        klass = f" · {c.class_level} класс" if c.class_level else ""
        return f"{self._where(c)} · {show_phone(c.student_phone)}{klass}{added}"

    def _compare(self, st: Row, cands: List[Student]) -> List[QuestionCompareLine]:
        cls = f" · {st.item['class_level']} класс" if st.item.get("class_level") else ""
        lines = [QuestionCompareLine(label="В файле", text=f"{st.gname} · {show_phone(st.item['phone'])}{cls}")]
        for i, c in enumerate(cands):
            lines.append(QuestionCompareLine(label="В центре" if len(cands) == 1 else f"В центре {i + 1}", text=self._centre_text(c)))
        if any(c.status == "archived" for c in st.cands) and any(c.status != "archived" for c in cands):
            lines.append(QuestionCompareLine(label="В центре", text="Есть также ученик с таким именем в архиве"))
        return lines

    def _return_phrase(self, c: Student, st: Row) -> str:
        kind, undone = self.return_kind(c, st)
        if kind == "earlier":
            return " Он возвращается в группу — оплата с ближайшего занятия."
        if kind == "today":
            return " Он ушёл из группы сегодня — уход отменим, вернётся как был."
        if kind in ("today_kept", "transferred_today"):
            return " Он ушёл из группы сегодня, но уход не отменяется — оплата с ближайшего занятия."
        return ""

    def _card_question(self, st: Row) -> Question:
        cands, title = st.card_cands, st.full
        single = len(cands) == 1
        ans = self.answers.get(st.card_id)
        if st.special:
            others = self.others_of(cands[0], st)      # 26.4: ALL the current groups of the student, not the first
            where, one = quoted([g.name for g in others]), len(others) == 1
            return Question(
                id=st.card_id, kind=IDENTITY, rows=[st.row], title=title, subtitle=f"строка {st.row}",
                question=f"Сегодня его перевели из «{st.gname}» в {where}. Добавить снова в «{st.gname}»?", compare=self._compare(st, cands),
                options=[QuestionOption(key="add", label=ADD_BOTH if one else ADD_MANY.format(group=st.gname)), QuestionOption(key="skip", label=qt.SKIP_KEEP_AS_IS)],
                result_lines={"add": (f"Добавим его снова в «{st.gname}». В {where} он остаётся, оплата пойдёт в обеих группах" if one
                                      else f"Добавим его снова в «{st.gname}». В остальных группах он остаётся, оплата пойдёт в каждой"), "skip": "Оставим его как есть. Строку пропустим"},
                summary={"add": f"{title} — добавим снова в «{st.gname}», оплата в обеих группах" if one else f"{title} — добавим снова в «{st.gname}», оплата в каждой группе",
                         "skip": f"{title} — оставим как есть"},
                answered=st.kind != Kind.PENDING)
        opts: List[QuestionOption] = []
        steps: List[QuestionSecondStep] = []
        result: Dict[str, str] = {}
        notes: Dict[str, str] = {}
        summary: Dict[str, str] = {}
        has_opening = st.item.get("opening") is not None
        for i, c in enumerate(cands):
            key = "same" if single else str(c.id)
            if single:
                label = "Да, это он" + (" — он в архиве: верните его в карточке, строку пропустим" if c.status == "archived" else "")
            else:
                label = f"Да, {ORDINALS[i] if i < len(ORDINALS) else f'{i + 1}-й'} — {self._where(c)}, {show_phone(c.student_phone)}"
            opts.append(QuestionOption(key=key, label=label))
            others = self.others_of(c, st)
            phrase = self._return_phrase(c, st)
            if c.status == "archived":
                result[key], summary[key] = "Он в архиве — строку пропустим", f"{title} — это он, он в архиве: строку пропустим"
            elif self.in_group(c, st):
                result[key], summary[key] = "Он уже в этой группе — ничего не меняем", f"{title} — это он, он уже в этой группе"
            elif not others:
                result[key] = f"Добавим его в «{st.gname}». Новая карточка не создаётся" + ("." + phrase if phrase else "")
                summary[key] = f"{title} — это он, добавим в «{st.gname}»"
                if has_opening:
                    notes[key] = qt.OPENING_NOTE
            else:
                where, one = quoted([g.name for g in others]), len(others) == 1
                steps.append(QuestionSecondStep(
                    after=[key], question=(f"Сегодня его перевели из «{st.gname}» в {where}. Добавить снова в «{st.gname}»?" if self.return_kind(c, st)[0] == "transferred_today"
                                           else f"Он уже ходит в {where}. Добавить его и в «{st.gname}»?"),
                    options=[QuestionOption(key="add", label=ADD_BOTH if one else ADD_MANY.format(group=st.gname)),
                             QuestionOption(key="skip", label=f"Нет — оставить только в {where}" if one else qt.SKIP_ADD_ONE_STEP)]))
                result[f"{key}:add"] = (f"Добавим его и в «{st.gname}». В {where} он остаётся, оплата пойдёт в обеих группах" if one
                                        else f"Добавим его и в «{st.gname}». В остальных группах он остаётся, оплата пойдёт в каждой") + ("." + phrase if phrase else "")
                result[f"{key}:skip"] = f"Оставим его только в {where}. Строку пропустим" if one else "Оставим его как есть. Строку пропустим"
                summary[f"{key}:add"] = f"{title} — это он, будет ходить в обе группы" if one else f"{title} — это он, будет ходить и в «{st.gname}»"
                summary[f"{key}:skip"] = f"{title} — это он, оставим только в {where}" if one else f"{title} — это он, оставим как есть"
                if has_opening:
                    notes[f"{key}:add"] = qt.OPENING_NOTE
        opts.append(QuestionOption(key="other", label="Нет, это другой ученик", hint="Создадим для него новую карточку"))
        result["other"], summary["other"] = "Создадим новую карточку", f"{title} — другой ученик, создадим новую карточку"
        if any(self.in_group(c, st) for c in st.cands):
            notes["other"] = qt.PERSON_NOTE
        return Question(id=st.card_id, kind=IDENTITY, rows=[st.row], title=title, subtitle=f"строка {st.row}", question="Это один и тот же ученик?" if single else "Это кто-то из них?",
                        compare=self._compare(st, cands), options=opts, second_steps=steps, result_lines=result, note_lines=notes, summary=summary, answered=st.kind != Kind.PENDING and ans is not None)

    # --- the common questions
    def _bulk_question(self, kind: str, info: Dict[str, Any]) -> Question:
        members: List[Row] = info["members"]
        n = len(members)
        items = [QuestionItem(row=m.row, full_name=m.full, from_groups=self.live_names(m.student or m.cands[0]), to_group=m.gname) for m in members]
        choice, selected = info["choice"], info["selected"] or []
        if kind == SECOND_GROUP_BULK:
            k = len(selected)
            t = qt.second_group_bulk(n, k)
            opts = [QuestionOption(key="all", label=t["all"]), QuestionOption(key="none", label=t["none"])]
            if n > 1:
                opts.append(QuestionOption(key="by_one", label=t["by_one"]))
            return Question(id=info["id"], kind=SECOND_GROUP_BULK, rows=[m.row for m in members], title=t["title"], question=t["question"], options=opts, items=items, summary=t["summary"],
                            state_text=qt.selected_text(k, n) if choice == "by_one" else "", answered=choice in ("all", "none") or (choice == "by_one" and bool(selected)))
        t = qt.identity_bulk(n)
        return Question(
            id=info["id"], kind=IDENTITY_BULK, rows=[m.row for m in members], title=t["title"], question=t["question"],
            options=[QuestionOption(key=key, label=t[key]) for key in ("add", "skip", "other", "by_one")], items=items, answered=choice is not None, summary=t["summary"])

    # --- the pairs
    def _pair_out(self, info: Dict[str, Any]) -> Question:
        reps: List[Row] = sorted(info["reps"], key=lambda r: r.row)
        n, full, partition = len(reps), reps[0].full, info["partition"]
        title = qt.pair_title(full, n)
        anchors: Set[int] = info["anchors"]
        compare = [QuestionCompareLine(label="В центре", text=self._centre_text(r.student)) if r.row in anchors and r.student is not None
                   else QuestionCompareLine(label=f"Строка {r.row}", text=f"{r.gname} · {show_phone(r.item['phone']) if r.pk is not None else 'телефона нет'}") for r in reps]      # 27.5: an anchor is a student of the centre, not a row to choose
        if n == 2:
            a, b = reps[0].row, reps[1].row
            same_group = reps[0].gkey == reps[1].gkey
            q = Question(
                id=info["id"], kind=FILE_PAIR, rows=[a, b], title=title, question="Это один и тот же ученик?", compare=compare,
                options=[QuestionOption(key="same", label="Да, один ученик", partition=[[a, b]]), QuestionOption(key="different", label="Нет, это разные ученики", hint="Создадим обоих", partition=[[a], [b]])],
                result_lines={"same": "Вторую строку не учитываем" if same_group else "Запишем его в обе группы", "different": "Создадим обоих"},
                summary={"same": f"{full} — один ученик, " + ("вторую строку не учитываем" if same_group else "запишем в обе группы"), "different": f"{full} — разные ученики, создадим обоих"})
        else:
            choices = []
            parts = info["draft"] or partition or []      # 27.2 а: what the person has answered so far - the options of a row are worked out against it by the SAME rule as the check of the answer
            part_of = lambda row: next((set(part) for part in parts if row in part), {row})
            for i, r in enumerate(reps):
                if r.row in anchors or i == 0:      # the first row is «student 1»; an anchor is a student of the centre - neither has a choice
                    continue
                mine = {x for x in part_of(r.row) if x >= r.row}      # the row and the later rows that follow it
                options = [QuestionRowOption(key=f"same_as:{p.row}", label=f"Тот же, что ученик центра — {self._where(p.student)}" if p.row in anchors and p.student is not None else f"Тот же, что в строке {p.row}", joins_row=p.row) for p in reps[:i]
                           if self._part_holds(sorted(part_of(p.row) | mine), info["by_row"], info["anchors"])]      # 26.1: a student of the centre of one group is not offered as «the same» to a row of another group; 27.2: nor one that makes a forbidden student with the answers given
                options.insert(min(1, len(options)), QuestionRowOption(key="other", label="Другой ученик", joins_row=None))
                choices.append(QuestionRowChoice(row=r.row, label=f"Строка {r.row}", options=options))
            q = Question(id=info["id"], kind=FILE_PAIR, rows=[r.row for r in reps], title=title, question="Это один и тот же ученик?", compare=compare, options=[], row_choices=choices,
                         summary={"partition": f"{full} — {qt.partition_text(partition)}" if partition else f"{full} — разбейте строки на учеников"})
        if partition:
            q.answered = True
            if n > 2:
                q.state_text = qt.partition_state(partition)
        return q


def _ops():
    from . import import_ops

    return import_ops


def resolve(plan: Any, db: Session, org_id: Any, rows: List[Dict[str, Any]], **kw: Any) -> Resolved:
    return Resolver(plan, db, org_id, rows, **kw).run()
