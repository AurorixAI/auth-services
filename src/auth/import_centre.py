"""The students of the centre as the import reads them (ALGO-80 step 5, SPEC 34, 36, 43.2): the keys of their names and phones, how the rows of the file meet them (``link``: the links; ``classes``: rule 1 and the classes of
rule 2), their living groups, the history of each (student, group of the file), the last archived group of those with none, and what a student who left a group before is (``return_kind``).  Read once for a file: ONE query
each for all the candidates; nothing here writes."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from . import leave_undo
from .import_review_texts import gname
from .models import Group, Student, StudentGroup
from .name_keys import name_key, name_key_strict, phone_key, similar

if TYPE_CHECKING:
    from .import_people import Row


class Centre:
    def __init__(self, db: Session, org_id: Any, live_of: Callable[[List[Any]], Dict[Any, List[Group]]], today: date) -> None:
        self.db, self.live_of, self.today = db, live_of, today
        self.students: List[Student] = db.query(Student).filter(Student.org_id == org_id).order_by(Student.created_at, Student.id).all()
        self.order = {s.id: i for i, s in enumerate(self.students)}
        self.skey = {s.id: name_key(s.last_name, s.first_name) for s in self.students}
        self.sstrict = {s.id: name_key_strict(s.last_name, s.first_name) for s in self.students}
        self.spk = {s.id: phone_key(s.student_phone) for s in self.students}
        self.by_phone: Dict[str, List[Student]] = defaultdict(list)      # 36.8: the students of one phone, for the calm line PHONE_SHARED
        for s in self.students:
            if self.spk[s.id] is not None:
                self.by_phone[self.spk[s.id]].append(s)
        self.live: Dict[Any, List[Group]] = {}
        self.history: Dict[Tuple[Any, Any], Dict[str, Any]] = {}
        self.moved_out: Set[Any] = set()
        self.archived_group: Dict[Any, str] = {}
        self._returns: Dict[Tuple[Any, Any], Tuple[Optional[str], bool]] = {}

    def link(self, rows: List["Row"]) -> None:
        """The LINKS (34.1): the connected components of the rows of the file and the students of the centre joined by ``name_keys.similar``; every row learns its link, the other rows and the students of it."""
        n = len(rows)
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
        for i, st in enumerate(rows):
            row_by_key[st.fio].append(i)
            if st.pk is not None:
                row_by_phone[st.pk].append(i)
        for j, s in enumerate(self.students):
            stu_by_key[self.skey[s.id]].append(j)
            if self.spk[s.id] is not None:
                stu_by_phone[self.spk[s.id]].append(j)
        for i, st in enumerate(rows):
            for j in set(row_by_key[st.fio]) | set(row_by_phone.get(st.pk, [])):
                if j != i and similar(st.fio, st.pk, rows[j].fio, rows[j].pk):
                    parent[find(i)] = find(j)
            for j in set(stu_by_key[st.fio]) | set(stu_by_phone.get(st.pk, [])):
                s = self.students[j]
                if similar(st.fio, st.pk, self.skey[s.id], self.spk[s.id]):
                    parent[find(i)] = find(n + j)
        comp_rows: Dict[int, List[Row]] = defaultdict(list)
        comp_students: Dict[int, List[Student]] = defaultdict(list)
        for i, st in enumerate(rows):
            comp_rows[find(i)].append(st)
        for j, s in enumerate(self.students):
            comp_students[find(n + j)].append(s)
        for i, st in enumerate(rows):
            root = find(i)
            st.link = root
            st.link_rows = [r for r in comp_rows[root] if r is not st]
            st.link_students = comp_students.get(root, [])

    def classes(self, rows: List["Row"]) -> None:
        """Rule 1 and the classes of rule 2: the same STRICT key of the name and the same non-empty phone (a class is ONE person)."""
        classes: Dict[Tuple[str, str], List[Row]] = defaultdict(list)
        for st in rows:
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

    def load_state(self, students: List[Student], group_ids: List[Any]) -> None:
        """Live groups, the history of each (student, group of the file) and the last archived group of those with none, for the candidates of the file."""
        ids = [s.id for s in students]
        self.live = self.live_of(ids)
        if not ids:
            return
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

    def groups_text(self, student: Student) -> str:
        return ", ".join(gname(g.name) for g in sorted(self.live.get(student.id, []), key=lambda g: g.name.casefold()))

    def in_group(self, student: Student, group: Optional[Group]) -> bool:
        return group is not None and any(g.id == group.id for g in self.live.get(student.id, []))

    def others_of(self, student: Student, group: Optional[Group]) -> List[Group]:
        return sorted((g for g in self.live.get(student.id, []) if group is None or g.id != group.id), key=lambda g: g.name.casefold())

    def return_kind(self, student: Student, group: Optional[Group]) -> Tuple[Optional[str], bool]:
        """``(kind, undone)``: the student left the group before: ``today`` (the leave is cancelled by ``leave_undo.would_undo``), ``today_kept`` (it is not), ``transferred_today`` (moved OUT of this group today), ``earlier``;
        ``None`` when he never left it.  ONE answer for a (student, group) pair in a plan."""
        if group is None:
            return None, False
        slot = (student.id, group.id)
        if slot not in self._returns:
            self._returns[slot] = self._return_kind(student, group)
        return self._returns[slot]

    def _return_kind(self, student: Student, group: Group) -> Tuple[Optional[str], bool]:
        info = self.history.get((student.id, group.id))
        if info is None:
            return None, False
        if not leave_undo.left_today(info["left_at"], self.today):
            return "earlier", False
        if info["membership"].id in self.moved_out:      # moved OUT today - the answer of ``would_undo`` is not needed (and not asked)
            return "transferred_today", False
        undone = leave_undo.would_undo(self.db, info["membership"], info["left_at"], self.today, [], False)
        return ("today", True) if undone else ("today_kept", False)
