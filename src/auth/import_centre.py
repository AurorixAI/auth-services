"""The students of the centre as the import reads them (ALGO-80 step 5, SPEC 34, 36, 43.2): the keys of their names and phones, how the rows of the file meet them (``link``: the links; ``classes``: rule 1 and the classes of
rule 2), their living groups, the history of each (student, group of the file), the last archived group of those with none, and what a student who left a group before is (``return_kind``).  Read once for a file: ONE query
each for all the candidates; nothing here writes."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from . import leave_undo
from src.models.auth import Group, MembershipOpeningBalance, MembershipTransfer, Student, StudentGroup

from .import_review_texts import gname
from .name_keys import phone_key, readings, similarity

if TYPE_CHECKING:
    from .import_people import Row


class Centre:
    def __init__(self, db: Session, org_id: Any, live_of: Callable[[List[Any]], Dict[Any, List[Group]]], today: date) -> None:
        self.db, self.live_of, self.today, self.org_id = db, live_of, today, org_id
        self._facts: Any = None
        self.students: List[Student] = db.query(Student).filter(Student.org_id == org_id).order_by(Student.created_at, Student.id).all()
        self.order = {s.id: i for i, s in enumerate(self.students)}
        self.srd = {s.id: readings(s.last_name, s.first_name) for s in self.students}      # the readings of the names (IMPORT_NAMES_THEORY §8): the ONE degree of likeness is ``name_keys.similarity``
        self.spk = {s.id: phone_key(s.student_phone) for s in self.students}
        self.rows_of: Dict[Any, List["Row"]] = defaultdict(list)      # a student -> the rows of the file that are alike to him DIRECTLY (any degree), read by the mass buttons (SPEC 70.1, theory §5)
        self.by_phone: Dict[str, List[Student]] = defaultdict(list)      # 36.8: the students of one phone, for the calm line PHONE_SHARED
        for s in self.students:
            if self.spk[s.id] is not None:
                self.by_phone[self.spk[s.id]].append(s)
        self.live: Dict[Any, List[Group]] = {}
        self.history: Dict[Tuple[Any, Any], Dict[str, Any]] = {}
        self.moved_out: Dict[Any, str] = {}      # the participation that ended by a transfer today -> the NAME of the group the transfer went to (REL-5 п.1)
        self.archived_group: Dict[Any, str] = {}
        self._returns: Dict[Tuple[Any, Any], Tuple[Optional[str], bool]] = {}
        self._openings: Optional[Dict[Tuple[Any, Any], Tuple[Any, Any, Any]]] = None

    def link(self, rows: List["Row"]) -> None:
        """The LINKS (34.1): the connected components of the rows of the file and the students of the centre joined by ``name_keys.similarity`` (any degree); every row learns its link, the other rows and the students of it, and
        the rows and the students it is alike to DIRECTLY with the degree of each (``direct_rows``, ``direct``).  The candidates are found by the readings they share (``Readings.buckets``), then asked ONE rule."""
        n = len(rows)
        parent = list(range(n + len(self.students)))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        by_reading: Dict[str, List[int]] = defaultdict(list)      # a reading -> the rows (0..n-1) and the students (n..) that have it
        by_phone: Dict[str, List[int]] = defaultdict(list)      # a phone -> the same (names that differ only by extra words are alike with an equal phone, 20.8)
        for i, st in enumerate(rows):
            for reading in st.rd.buckets:
                by_reading[reading].append(i)
            if st.pk is not None:
                by_phone[st.pk].append(i)
        for j, s in enumerate(self.students):
            for reading in self.srd[s.id].buckets:
                by_reading[reading].append(n + j)
            if self.spk[s.id] is not None:
                by_phone[self.spk[s.id]].append(n + j)
        for i, st in enumerate(rows):
            for k in ({k for reading in st.rd.buckets for k in by_reading[reading]} | set(by_phone.get(st.pk, []))) - {i}:
                if k < n:
                    degree = similarity(st.rd, rows[k].rd, st.pk is not None and st.pk == rows[k].pk)
                    if degree is not None:
                        parent[find(i)] = find(k)
                        st.direct_rows[rows[k].row] = degree
                else:
                    s = self.students[k - n]
                    degree = similarity(st.rd, self.srd[s.id], st.pk is not None and st.pk == self.spk[s.id])
                    if degree is not None:
                        parent[find(i)] = find(k)
                        st.direct[s.id] = degree
                        self.rows_of[s.id].append(st)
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
            if st.pk is not None and st.rd.strict:
                classes[(st.rd.strict, st.pk)].append(st)
        centre: Dict[Tuple[str, str], List[Student]] = defaultdict(list)      # 43.4: the students of the centre by (strict key, phone), in the order of their cards - one pass, not «classes × students»
        for s in self.students:
            if self.spk[s.id] is not None and self.srd[s.id].strict:
                centre[(self.srd[s.id].strict, self.spk[s.id])].append(s)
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
                left = {h["membership"].id: h["left_at"] for h in self.history.values()}
                moved_to = self.db.query(MembershipTransfer.from_membership_id, MembershipTransfer.at, Group.name).join(StudentGroup, StudentGroup.id == MembershipTransfer.to_membership_id).join(Group, Group.id == StudentGroup.group_id).filter(
                    MembershipTransfer.from_membership_id.in_(list(left)), MembershipTransfer.voided_at.is_(None)).order_by(MembershipTransfer.at, MembershipTransfer.id).all()      # the same ONE query, now with the name of the group the transfer went to
                self.moved_out = {mid: name for mid, at, name in moved_to if left[mid] is not None and at >= leave_undo.naive_utc(left[mid])}      # REL-4 п.1: a transfer counts when it ENDED the stay the student is out of (``at >= left_at``, the rule of ``leave_undo._blocker``), not any transfer of the participation's whole life; the LAST one names the group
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

    def opening_of(self, student: Student, group: Optional[Group]) -> Optional[Tuple[Any, Any, Any]]:
        """REL-7 п.1: ``(paid_until, debt_amount, debt_on)`` of the LIVE opening balance of the CURRENT participation of the student in THIS group, ``None`` when it has none.
        Read ONCE for the file (one query for every student that has a live group), never per row."""
        if self._openings is None:
            ids = [sid for sid, groups in self.live.items() if groups]
            rows = (self.db.query(StudentGroup.student_id, StudentGroup.group_id, MembershipOpeningBalance.paid_until, MembershipOpeningBalance.debt_amount, MembershipOpeningBalance.debt_on)
                    .join(StudentGroup, StudentGroup.id == MembershipOpeningBalance.membership_id)
                    .filter(StudentGroup.student_id.in_(ids), StudentGroup.is_active.is_(True), MembershipOpeningBalance.voided_at.is_(None)).all()) if ids else []
            self._openings = {(sid, gid): (paid, debt, on) for sid, gid, paid, debt, on in rows}
        return self._openings.get((student.id, group.id)) if group is not None else None

    def others_of(self, student: Student, group: Optional[Group]) -> List[Group]:
        return sorted((g for g in self.live.get(student.id, []) if group is None or g.id != group.id), key=lambda g: g.name.casefold())

    def holds_of(self, student: Student, group: Optional[Group]) -> Optional[Tuple[str, Optional[str]]]:
        """The money handed out that stands over THIS row's cancel of the leaving of today - what the write says (``issued_check.student_holds`` with ``undone_from`` = the participation THIS row restores): ``("refund", None)`` /
        ``("transfer", group)`` / ``None``.  The facts are read ONCE for a file, for every student that left a group of the file TODAY, in three queries (none at all when nobody did); the decision is the same pure function
        as the write's, per row (REL-3 п.2: a student that left two groups today is judged by the group of the row, not by any of them)."""
        info = self.history.get((student.id, group.id)) if group is not None else None
        if info is None:
            return None
        from . import issued_check

        if self._facts is None:
            today = {sid for (sid, _gid), seen in self.history.items() if leave_undo.left_today(seen["left_at"], self.today)}
            self._facts = issued_check.money_facts(self.db, self.org_id, sorted(today, key=str))
        return self._facts.holds(student.id, issued_check.not_counted(info["membership"].id, ()))      # a bare import has no ``closing``: its mode is «add» or a transfer from nowhere (``undone_into`` is empty, as in the write)

    def return_kind(self, student: Student, group: Optional[Group]) -> Tuple[Optional[str], bool]:
        """``(kind, undone)``: the student left the group before: ``today`` (the leave is cancelled by ``leave_undo.would_undo``), ``today_kept`` (it is not), ``transferred_today`` (moved OUT of this group today), ``earlier``;
        ``None`` when he never left it.  ONE answer for a (student, group) pair in a plan."""
        if group is None:
            return None, False
        slot = (student.id, group.id)
        if slot not in self._returns:
            self._returns[slot] = self._return_kind(student, group)
        return self._returns[slot]

    def moved_to(self, student: Student, group: Group) -> str:
        """REL-5 п.1: the NAME of the group the transfer of today went to, for the stay of ``group`` the student is out of (``return_kind`` said «transferred_today»)."""
        return self.moved_out.get(self.history[(student.id, group.id)]["membership"].id, "")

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
