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
from datetime import date
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from . import leave_undo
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
from .payments_texts import plural

NBSP = " "
PERSON_NOTE = "В группе будет два ученика с одинаковым именем. На экзамене они вводят свой ID ученика"
OPENING_NOTE = "Оплата и долг из файла для уже существующего ученика не записываются. Внесите их в его карточке"
PRESUMED_NOTE = ("Если это другой ученик — отметьте его, создадим новую карточку. В группе будет два ученика с одинаковым именем; "
                 "на экзамене они вводят свой ID ученика")
ADD_BOTH = "Да — будет ходить в обе группы и платить за обе"
ORDINALS = ("первый", "второй", "третий", "четвёртый", "пятый", "шестой", "седьмой", "восьмой", "девятый", "десятый")
TWO_GROUPS_TEXT = "Учеников в двух группах: {n} — платить будут за каждую группу"
RETURN_TODAY = "ушёл из группы сегодня — уход отменим, вернётся как был"
RETURN_EARLIER = "возвращается в группу — оплата с ближайшего занятия"
RETURN_TODAY_KEPT = "ушёл из группы сегодня, но уход не отменяется (после ухода был возврат аванса, прощение долга или перевод) — оплата с ближайшего занятия"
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
    kind: str = ""      # new | existing | presumed | pending | dup | gated | person_pending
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
        self.bulk_rows: Dict[str, List[Row]] = {"second_group_bulk": [], "identity_bulk": []}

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
        moved = info["membership"].id in self.moved_out
        undone = leave_undo.would_undo(self.db, info["membership"], info["left_at"], self.today, [], False)
        if moved:
            return "transferred_today", False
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
        for st in self.rows:
            if not st.cands:
                st.kind = "new"
                continue
            sure = self._confirmed(st)
            if len(sure) >= 2:      # 20.5 д: two confirmed in the centre (a double already) - between them
                st.card_cands = sure
                self._card(st)
            elif sure:
                st.student, st.kind = sure[0], "existing"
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
            if free:
                pick = free[0]
                consumed[st.group.id].add(pick.id)
                owner[(st.group.id, pick.id)] = st
                st.student, st.kind, st.presumed_student = pick, "presumed", pick
                if self.overrides.get(str(st.row)) == "other":
                    st.kind, st.override, st.other_note, st.student = "new", True, True, None
                    consumed[st.group.id].discard(pick.id)      # 21.3: «another student» does not hold the candidate - the next row of the name is asked about him
                    owner.pop((st.group.id, pick.id), None)
                continue
            if eligible:      # every such student answers another row: this is the second row of the name in the group (16.3 Г, 20.5 в)
                st.kind, st.leftover = "new", True
                st.anchor_hint = next((owner[(st.group.id, c.id)] for c in eligible if (st.group.id, c.id) in owner), None)      # 21.2: the row that took him, ABOVE or below this one
                continue
            if st.pk is None and len(st.cands) == 1 and live and phone_key(live[0].student_phone) is None and self.others_of(live[0], st) \
                    and self.return_kind(live[0], st)[0] != "transferred_today":      # 20.5 з: moved out of this group today - a card of his own, not the common question
                st.card_cands = live
                self._identity_bulk_member(st)
                continue
            st.card_cands = live or st.cands
            self._card(st)
        rows_by_no = {str(st.row): st for st in self.rows}
        for key in self.overrides:      # 20.4: a switch of a row that is not in the list «counted as the same» is a stale state
            row = rows_by_no.get(key)
            if row is None or row.presumed_student is None:
                self.out.stale = True

    def _card_id(self, st: Row, cands: List[Student]) -> str:
        undo = []
        for c in cands:
            kind, undone = self.return_kind(c, st)
            undo.append([str(c.id), kind in ("today", "transferred_today"), undone])
        return hid(self.file_hash, "identity", st.row, st.fio, [[str(c.id), c.status == "archived", [str(i) for i in self.live_ids(c)]] for c in cands], st.gkey,
                   str(st.group.id) if st.group else "", undo, self.today.isoformat())

    def _card(self, st: Row) -> None:
        """A required question about one row (SPEC 16.3 В, 20.5 д): the candidates of the card, the answer, the second step when the chosen one has other groups."""
        gate = self.static_gate(st)
        st.card_id = self._card_id(st, st.card_cands)
        if gate is not None and not any(self.in_group(c, st) for c in st.card_cands):      # nothing can be done in this group: no question on the screen, the reason of the skip at the outcome (21.6)
            st.kind, st.gate = "gated", gate
            self.hidden_ids.add(st.card_id)
            return
        st.card_listed = True
        ans = self.answer(st.card_id)
        st.kind = "pending"
        if ans is None or not ans.choice:
            return
        by_key = {"same" if len(st.card_cands) == 1 else str(c.id): c for c in st.card_cands}
        if ans.choice == "other":
            st.kind, st.other_note = "new", True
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
            st.kind = "existing"
            return
        kind, _undone = self.return_kind(student, st)
        if st.card_id:      # a card: its own second step
            if step in ("add", "skip"):
                st.kind, st.consent = "existing", step == "add"
            else:
                st.kind = "pending"
            return
        if kind == "transferred_today":      # 20.5 з: moved OUT of this group today - a card of its own
            st.card_cands, st.special = [student], True
            st.card_id = self._card_id(st, [student])
            gate = self.static_gate(st)
            if gate is not None:
                st.kind, st.gate = "gated", gate
                self.hidden_ids.add(st.card_id)
                return
            st.card_listed = True
            ans = self.answer(st.card_id)
            st.kind = "pending"
            if ans is not None and ans.choice in ("add", "skip"):
                st.kind, st.consent = "existing", ans.choice == "add"
            elif ans is not None and ans.choice:
                self.out.stale = True
            return
        st.gate = self.static_gate(st)      # 21.6: a row of a group that cannot take him stays in the common question (its id), and is skipped with the reason at the outcome
        st.kind = "bulk"
        self.bulk_rows["second_group_bulk"].append(st)

    def _identity_bulk_member(self, st: Row) -> None:
        st.card_id = self._card_id(st, st.card_cands)      # the card of the row: it appears when the person chooses «по одному»
        st.gate = self.static_gate(st)
        st.kind = "bulk"
        self.bulk_rows["identity_bulk"].append(st)

    # ------------------------------------------------------------------------------------------------------------------ the common questions
    def _bulk_id(self, kind: str, members: List[Row]) -> str:
        return hid(self.file_hash, kind, [[m.row, str(m.cands[0].id) if kind == "identity_bulk" else str(m.student.id), [str(i) for i in self.live_ids(m.student or m.cands[0])], m.gkey,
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
                    m.kind = "gated"
            if not visible:
                self.hidden_ids.add(qid)
                continue
            ans = self.answer(qid)
            info = {"id": qid, "members": visible, "choice": None, "selected": None}
            self.bulk_info[kind] = info
            if ans is None or not ans.choice:
                for m in visible:
                    m.kind = "pending"
                continue
            choice = ans.choice
            if choice not in (("all", "none", "by_one") if kind == "second_group_bulk" else ("add", "skip", "other", "by_one")):
                self.out.stale = True
                for m in visible:
                    m.kind = "pending"
                continue
            info["choice"] = choice
            if choice == "by_one":
                selected = sorted({int(r) for r in (ans.selected_rows or [])})
                if kind == "second_group_bulk":
                    allowed = {m.row for m in members}
                    if not selected or any(r not in allowed for r in selected):
                        self.out.stale = self.out.stale or bool(selected)
                        for m in visible:
                            m.kind = "pending"
                        info["selected"] = []
                        continue
                    shown = {m.row for m in visible}
                    info["selected"] = [r for r in selected if r in shown]
                    for m in visible:
                        m.consent, m.kind = m.row in selected, "existing"
                else:      # identity_bulk: the rows become ordinary cards
                    info["selected"] = selected
                    for m in visible:
                        self._bulk_to_card(m)
                continue
            if kind == "second_group_bulk":
                for m in visible:
                    m.consent, m.kind = choice == "all", "existing"
            else:
                for m in visible:
                    if choice == "other":
                        m.kind, m.other_note, m.student = "new", True, None
                    else:      # add / skip: «Да, это они»
                        m.student, m.same_note, m.consent, m.kind = m.cands[0], True, choice == "add", "existing"

    def _bulk_to_card(self, st: Row) -> None:
        st.card_listed = True
        ans = self.answer(st.card_id)
        st.kind = "pending"
        if ans is None or not ans.choice:
            return
        if ans.choice == "other":
            st.kind, st.other_note = "new", True
        elif ans.choice == "same":
            st.student, st.same_note = st.cands[0], True
            self._existing_second_group(st, step=ans.second_step)
        else:
            self.out.stale = True

    # ------------------------------------------------------------------------------------------------------------------ phase 2: the same name inside the file
    def _pools(self) -> None:
        """SPEC 16.3 Г and 20.5 в/г: rows that became a NEW student and carry the same name are one person when their phones are equal and not empty; a row without a phone cannot be told from them -
        one question for the whole set (the answer is a partition of the rows into students).  A second row of a name in the group where an earlier row is already an existing student asks the same question."""
        self.pairs: List[Dict[str, Any]] = []
        pools: Dict[Tuple[str, str], List[Row]] = defaultdict(list)
        anchored = {(st.fio, st.gkey) for st in self.rows if st.kind == "new" and st.leftover}      # a name with a second row in a group of the file: its rows are asked with the row that holds the student
        for st in self.rows:
            if st.kind == "new":
                pools[(st.fio, st.gkey) if (st.fio, st.gkey) in anchored else (st.fio, "")].append(st)
        for (fio, _gkey), rows in pools.items():
            anchor = next((st.anchor_hint for st in rows if st.leftover and st.anchor_hint is not None and st.anchor_hint.student is not None and st.anchor_hint.kind != "new"), None)
            entities: List[List[Row]] = [[anchor]] if anchor is not None else []
            by_pk: Dict[Tuple[str, str], List[Row]] = {(anchor.pk, anchor.fio_strict): entities[0]} if anchor is not None and anchor.pk is not None else {}      # 21.5: one phone joins rows of ONE strict name only
            for st in rows:
                if st.pk is not None and (st.pk, st.fio_strict) in by_pk:
                    by_pk[(st.pk, st.fio_strict)].append(st)
                    continue
                entities.append([st])
                if st.pk is not None:
                    by_pk[(st.pk, st.fio_strict)] = entities[-1]
            if len(entities) >= 2:      # 21.1: two students of one name in the file are never told apart or joined in silence - equal phones are ONE student, anything else is asked
                self._pair_question(fio, entities, anchor)
            else:
                for e in entities:
                    self._person(e, anchor if anchor is not None and e[0] is anchor else None)

    @staticmethod
    def _person(entity: List[Row], anchor: Optional[Row]) -> None:
        """A set of rows that is ONE student: the first of them creates him, the rest are his other groups or a repeat; with an anchor the student is the existing one."""
        rows = [r for r in sorted(entity, key=lambda r: r.row) if r.kind in ("new", "person_pending")]
        if not rows:
            return
        for r in rows:
            r.person = f"p{rows[0].row}"
            r.anchor = anchor

    def _pair_question(self, fio: str, entities: List[List[Row]], anchor: Optional[Row]) -> None:
        reps = [e[0] for e in entities]
        qrows = sorted(r.row for r in reps)
        qid = hid(self.file_hash, "file_pair", fio, [[r.row, r.gkey, r.pk or "", str(r.student.id) if r is anchor and r.student is not None else ""] for r in reps], self.today.isoformat())
        ans = self.answer(qid)
        partition = None
        if ans is not None:
            partition = ans.partition
            if partition is None and ans.choice in ("same", "different") and len(qrows) == 2:
                partition = [qrows] if ans.choice == "same" else [[r] for r in qrows]
            flat = sorted(r for part in (partition or []) for r in part)
            if partition is None or flat != qrows or any(not part for part in partition):
                self.out.stale = self.out.stale or partition is not None or bool(ans.choice)
                partition = None
        self.pairs.append({"id": qid, "reps": reps, "partition": partition, "anchor": anchor})
        if partition is None:
            for e in entities:
                for r in e:
                    if r is not anchor:
                        r.kind = "person_pending"
            return
        by_row = {e[0].row: e for e in entities}
        for part in partition:
            entity = [r for row in part for r in by_row[row]]
            self._person(entity, anchor if anchor is not None and anchor.row in part else None)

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
            if st.kind == "gated":
                self._skip(st, st.gate[0], **st.gate[1])
                continue
            if st.kind in ("pending", "bulk", "person_pending"):
                counts.students_pending += 1
                counts.students_existing += 1 if st.student is not None else 0      # the student of the centre is known (a confirmed one in other groups)
                continue
            if st.presumed_student is not None:
                self.out.presumed.append(Presumed(row=st.row, full_name=st.full, group=st.gname, student_id=str(st.presumed_student.id), state_text="— создадим новую карточку" if st.override else ""))
            if st.kind == "presumed":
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
                self.plan.warn("Ученики", st.row, "Телефон", f"Этот телефон уже указан у {'ученика' if len(names) == 1 else 'учеников'} {quoted(names[:3])}", "PHONE_SHARED")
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
            plan.warn("Ученики", st.row, "Остаток", "В файле у него указаны оплата или долг — для уже существующего ученика они не запишутся. Внесите в его карточке")
            item["opening"] = None
        kind, undone = self.return_kind(student, st)
        if kind is not None:
            plan.warn("Ученики", st.row, "Группа", RETURN_EARLIER if kind == "earlier" else (RETURN_TODAY if undone else RETURN_TODAY_KEPT), "RETURN_TO_GROUP")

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
                plan.warn("Ученики", st.row, "Класс", f"Класс и комментарий взяты из строки {first.row} — в этой строке они другие", "PERSON_DATA_DIFFERS")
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
            plan.warn("Ученики", 0, "Группа", TWO_GROUPS_TEXT.format(n=len(self.multi)), "TWO_GROUPS_IN_FILE")
        questions = [self._card_question(st) for st in self.rows if st.card_listed]
        questions += [self._bulk_question(kind, info) for kind, info in self.bulk_info.items()]
        questions += [self._pair_out(info) for info in self.pairs]
        questions.sort(key=lambda q: (min(q.rows), q.kind))
        out.questions = questions
        if out.presumed:
            out.presumed_texts = PresumedTexts(title=f"Считаем теми же учениками: {len(out.presumed)}", caption="совпало имя, они уже в этой группе", note=PRESUMED_NOTE)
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

    def _compare(self, st: Row, cands: List[Student]) -> List[QuestionCompareLine]:
        cls = f" · {st.item['class_level']} класс" if st.item.get("class_level") else ""
        lines = [QuestionCompareLine(label="В файле", text=f"{st.gname} · {show_phone(st.item['phone'])}{cls}")]
        for i, c in enumerate(cands):
            added = f" · добавлен {c.created_at.strftime('%d.%m.%Y')}" if c.created_at else ""
            klass = f" · {c.class_level} класс" if c.class_level else ""
            lines.append(QuestionCompareLine(label="В центре" if len(cands) == 1 else f"В центре {i + 1}", text=f"{self._where(c)} · {show_phone(c.student_phone)}{klass}{added}"))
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
            other = self.others_of(cands[0], st)[0].name
            return Question(
                id=st.card_id, kind="identity", rows=[st.row], title=title, subtitle=f"строка {st.row}",
                question=f"Сегодня его перевели из «{st.gname}» в «{other}». Добавить снова в «{st.gname}»?", compare=self._compare(st, cands),
                options=[QuestionOption(key="add", label=ADD_BOTH), QuestionOption(key="skip", label=f"Нет — оставить только в «{other}»")],
                result_lines={"add": f"Добавим его снова в «{st.gname}». В «{other}» он остаётся, оплата пойдёт в обеих группах", "skip": f"Оставим его только в «{other}». Строку пропустим"},
                summary={"add": f"{title} — добавим снова в «{st.gname}», оплата в обеих группах", "skip": f"{title} — оставим только в «{other}»"},
                answered=st.kind != "pending")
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
                    notes[key] = OPENING_NOTE
            else:
                where, one = quoted([g.name for g in others]), len(others) == 1
                steps.append(QuestionSecondStep(
                    after=[key], question=(f"Сегодня его перевели из «{st.gname}» в {where}. Добавить снова в «{st.gname}»?" if self.return_kind(c, st)[0] == "transferred_today"
                                           else f"Он уже ходит в {where}. Добавить его и в «{st.gname}»?"),
                    options=[QuestionOption(key="add", label=ADD_BOTH if one else "Да — будет ходить во все эти группы и платить за каждую"),
                             QuestionOption(key="skip", label=f"Нет — оставить только в {where}" if one else "Нет — оставить как есть")]))
                result[f"{key}:add"] = (f"Добавим его и в «{st.gname}». В {where} он остаётся, оплата пойдёт в обеих группах" if one
                                        else f"Добавим его и в «{st.gname}». В остальных группах он остаётся, оплата пойдёт в каждой") + ("." + phrase if phrase else "")
                result[f"{key}:skip"] = f"Оставим его только в {where}. Строку пропустим" if one else "Оставим его как есть. Строку пропустим"
                summary[f"{key}:add"] = f"{title} — это он, будет ходить в обе группы" if one else f"{title} — это он, будет ходить и в «{st.gname}»"
                summary[f"{key}:skip"] = f"{title} — это он, оставим только в {where}" if one else f"{title} — это он, оставим как есть"
                if has_opening:
                    notes[f"{key}:add"] = OPENING_NOTE
        opts.append(QuestionOption(key="other", label="Нет, это другой ученик", hint="Создадим для него новую карточку"))
        result["other"], summary["other"] = "Создадим новую карточку", f"{title} — другой ученик, создадим новую карточку"
        if any(self.in_group(c, st) for c in st.cands):
            notes["other"] = PERSON_NOTE
        return Question(id=st.card_id, kind="identity", rows=[st.row], title=title, subtitle=f"строка {st.row}", question="Это один и тот же ученик?" if single else "Это кто-то из них?",
                        compare=self._compare(st, cands), options=opts, second_steps=steps, result_lines=result, note_lines=notes, summary=summary, answered=st.kind != "pending" and ans is not None)

    # --- the common questions
    def _bulk_question(self, kind: str, info: Dict[str, Any]) -> Question:
        members: List[Row] = info["members"]
        n = len(members)
        items = [QuestionItem(row=m.row, full_name=m.full, from_groups=self.live_names(m.student or m.cands[0]), to_group=m.gname) for m in members]
        choice, selected = info["choice"], info["selected"] or []
        if kind == "second_group_bulk":
            who = plural(n, "ученик из файла уже ходит", "ученика из файла уже ходят", "учеников из файла уже ходят")
            k = len(selected)
            opts = [QuestionOption(key="all", label="Да, всех — каждый будет ходить в обе группы и платить за обе" if n > 1 else ADD_BOTH),
                    QuestionOption(key="none", label="Нет, никого не добавлять" if n > 1 else "Нет, не добавлять")]
            if n > 1:
                opts.append(QuestionOption(key="by_one", label="Выбрать по одному"))
            summary = {"all": f"Добавим всех {n} учеников и в группы из файла — оплата в каждой группе" if n > 1 else "Добавим его и в группу из файла — оплата в каждой группе",
                       "none": f"Никого не добавляем — {n} {plural(n, 'строку', 'строки', 'строк')} пропустим" if n > 1 else "Не добавляем — строку пропустим",
                       "by_one": f"Добавим {k} из {n} учеников и в группы из файла; остальные {n - k} пропустим" if k else f"Решили по одному: добавим 0 из {n}"}
            return Question(id=info["id"], kind="second_group_bulk", rows=[m.row for m in members], title=f"{n} {who} в {'другую группу' if n == 1 else 'другие группы'}",
                            question="Добавить их и в группы из файла?" if n > 1 else "Добавить его и в группу из файла?", options=opts, items=items, summary=summary,
                            state_text=self._selected_text(k, n) if choice == "by_one" else "", answered=choice in ("all", "none") or (choice == "by_one" and bool(selected)))
        title = (f"{n} {plural(n, 'ученик', 'ученика', 'учеников')} из файла {plural(n, 'совпал', 'совпали', 'совпали')} по имени с {'учеником' if n == 1 else 'учениками'} центра "
                 f"из {'другой группы' if n == 1 else 'других групп'}")
        return Question(
            id=info["id"], kind="identity_bulk", rows=[m.row for m in members], title=title, question="Это одни и те же ученики?" if n > 1 else "Это один и тот же ученик?",
            options=[QuestionOption(key="add", label="Да, это они — будут ходить в обе группы и платить за обе"), QuestionOption(key="skip", label="Да, это они — в группы из файла не добавлять"),
                     QuestionOption(key="other", label="Нет, это другие ученики — создадим новые карточки"), QuestionOption(key="by_one", label="Решить по одному")],
            items=items, answered=choice is not None,
            summary={"add": f"Это они — добавим {n} {plural(n, 'ученика', 'ученика', 'учеников')} и в группы из файла", "skip": "Это они — в группы из файла не добавляем",
                     "other": f"Другие ученики — создадим {n} {plural(n, 'новую карточку', 'новые карточки', 'новых карточек')}", "by_one": "Решим по одному"})

    @staticmethod
    def _selected_text(k: int, n: int) -> str:
        tail = "будут ходить в обе группы и платить за обе"
        if k == 0:
            return f"Выбрано 0 из {n}"
        if k == 1:
            return f"Выбран 1 из {n} — он будет ходить в обе группы и платить за обе"
        who = {2: "двое", 3: "трое", 4: "четверо"}.get(k, f"{k} {plural(k, 'ученик', 'ученика', 'учеников')}")
        return f"Выбрано {k} из {n} — {who} {tail}"

    # --- the pairs
    def _pair_out(self, info: Dict[str, Any]) -> Question:
        reps: List[Row] = sorted(info["reps"], key=lambda r: r.row)
        n, full, partition = len(reps), reps[0].full, info["partition"]
        title = f"{full} указан в файле " + ("дважды" if n == 2 else f"{n} {plural(n, 'раз', 'раза', 'раз')}")
        compare = [QuestionCompareLine(label=f"Строка {r.row}", text=f"{r.gname} · {show_phone(r.item['phone']) if r.pk is not None else 'телефона нет'}") for r in reps]
        if n == 2:
            a, b = reps[0].row, reps[1].row
            same_group = reps[0].gkey == reps[1].gkey
            q = Question(
                id=info["id"], kind="file_pair", rows=[a, b], title=title, question="Это один и тот же ученик?", compare=compare,
                options=[QuestionOption(key="same", label="Да, один ученик", partition=[[a, b]]), QuestionOption(key="different", label="Нет, это разные ученики", hint="Создадим обоих", partition=[[a], [b]])],
                result_lines={"same": "Вторую строку не учитываем" if same_group else "Запишем его в обе группы", "different": "Создадим обоих"},
                summary={"same": f"{full} — один ученик, " + ("вторую строку не учитываем" if same_group else "запишем в обе группы"), "different": f"{full} — разные ученики, создадим обоих"})
        else:
            choices = []
            for i, r in enumerate(reps[1:], start=1):
                options = [QuestionRowOption(key=f"same_as:{p.row}", label=f"Тот же, что в строке {p.row}", joins_row=p.row) for p in reps[:i]]
                options.insert(1, QuestionRowOption(key="other", label="Другой ученик", joins_row=None))
                choices.append(QuestionRowChoice(row=r.row, label=f"Строка {r.row}", options=options))
            q = Question(id=info["id"], kind="file_pair", rows=[r.row for r in reps], title=title, question="Это один и тот же ученик?", compare=compare, options=[], row_choices=choices,
                         summary={"partition": f"{full} — {self._partition_text(partition)}" if partition else f"{full} — разбейте строки на учеников"})
        if partition:
            q.answered = True
            if n > 2:
                q.state_text = f"{self._partition_text(partition).capitalize()}: создадим {len(partition)} {plural(len(partition), 'ученика', 'ученика', 'учеников')}"
        return q

    @staticmethod
    def _partition_text(partition: List[List[int]]) -> str:
        parts = []
        for i, part in enumerate(sorted(partition, key=min)):
            rows = sorted(part)
            parts.append(f"строка {rows[0]} — {'другой' if i else 'один'} ученик" if len(rows) == 1 else f"строки {' и '.join(str(r) for r in rows) if len(rows) == 2 else ', '.join(str(r) for r in rows)} — один ученик")
        return ", ".join(parts)


def _ops():
    from . import import_ops

    return import_ops


def resolve(plan: Any, db: Session, org_id: Any, rows: List[Dict[str, Any]], **kw: Any) -> Resolved:
    return Resolver(plan, db, org_id, rows, **kw).run()
