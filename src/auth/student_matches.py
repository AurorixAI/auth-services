"""Who in the centre may be the student that is being typed (ALGO-80 step 4, SPEC 17): the page «Новый ученик» asks it before creating, and ``POST /org/students`` asks it again, so the rule
is held by the server and not only by the screen.  The people are compared by ``name_keys`` (the same functions as the import): a CANDIDATE has the same key of the name (the same set of words, in any script and
order), or - with the SAME phone - a name that differs only by extra words (a patronymic, «угли», 20.8).  ``exact`` = a candidate whose STRICT key of the name (ё and э not folded) and phone are the same (16.2, 21.5, 21.8): extra words with the same phone are a candidate, never ``exact``.
``phone_shared`` = students with ANOTHER name and the same phone (a brother, a sister, a parent): a calm line, never a block."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from . import payment_status as ps
from .models import Group, Student, StudentGroup
from .name_keys import extra_words_only, name_key, name_key_of, name_key_strict, name_key_strict_of, phone_key
from .ops_schemas import PhoneSharedStudent, StudentMatchCandidate, StudentMatchesOut

MAX_PHONE_SHARED = 5      # a phone of a family: more than this is not shown


def _groups_of(db: Session, student_ids: List[Any]) -> Dict[Any, Dict[str, Any]]:
    """Per student: the live groups (by the alphabet) and, when he has none, the last archived group he was in.  ONE query for all of them."""
    out: Dict[Any, Dict[str, Any]] = {sid: {"live": [], "archived": None, "archived_at": None} for sid in student_ids}
    if not student_ids:
        return out
    rows = (
        db.query(StudentGroup.student_id, Group.name, Group.status, StudentGroup.is_active, StudentGroup.left_at, StudentGroup.joined_at)
        .join(Group, Group.id == StudentGroup.group_id)
        .filter(StudentGroup.student_id.in_(student_ids))
        .all()
    )
    for student_id, name, status, is_active, left_at, joined_at in rows:
        entry = out[student_id]
        if is_active and status == "active":
            entry["live"].append(name)
        elif status != "active":
            moment = left_at or joined_at
            if entry["archived_at"] is None or (moment is not None and moment > entry["archived_at"]):
                entry["archived"], entry["archived_at"] = name, moment
    for entry in out.values():
        entry["live"].sort(key=str.casefold)
    return out


def find(db: Session, org_id: Any, *, key: str, strict_key: str, phone: Optional[str]) -> StudentMatchesOut:
    """The candidates, ``exact`` and ``phone_shared`` for a name key (``name_keys.name_key*``) and a phone as typed."""
    pk = phone_key(phone)
    if not key and pk is None:
        return StudentMatchesOut()
    rows = (
        db.query(Student.id, Student.first_name, Student.last_name, Student.student_phone, Student.class_level, Student.status, Student.created_at)
        .filter(Student.org_id == org_id)
        .order_by(Student.created_at, Student.id)
        .all()
    )
    candidates, shared, exact_ids = [], [], set()
    for row in rows:
        row_key, row_phone = name_key(row.last_name, row.first_name), phone_key(row.student_phone)
        phone_equal = pk is not None and row_phone == pk
        if key and (row_key == key or (phone_equal and extra_words_only(row_key, key))):
            candidates.append((row, phone_equal))
            if phone_equal and name_key_strict(row.last_name, row.first_name) == strict_key:
                exact_ids.add(row.id)
        elif phone_equal:
            shared.append(row)
    groups = _groups_of(db, [row.id for row, _ in candidates] + [row.id for row in shared[:MAX_PHONE_SHARED]])
    out = StudentMatchesOut(
        candidates=[
            StudentMatchCandidate(
                student_id=str(row.id), full_name=f"{row.last_name} {row.first_name}", groups=groups[row.id]["live"],
                archived_group=None if groups[row.id]["live"] else groups[row.id]["archived"], phone=row.student_phone, class_level=row.class_level,
                created_on=ps.business_date(row.created_at).isoformat() if row.created_at else "", archived=row.status == "archived", phone_match=phone_equal,
            )
            for row, phone_equal in candidates
        ],
        phone_shared=[PhoneSharedStudent(full_name=f"{row.last_name} {row.first_name}", groups=groups[row.id]["live"]) for row in shared[:MAX_PHONE_SHARED]],
    )
    out.exact = bool(exact_ids)
    return out


def find_typed(db: Session, org_id: Any, *, full_name: str, phone: Optional[str]) -> StudentMatchesOut:
    """The page asks with one string (``Имя Фамилия`` in the order of the form)."""
    return find(db, org_id, key=name_key_of(full_name), strict_key=name_key_strict_of(full_name), phone=phone)


def lock_name(db: Session, org_id: Any, *, first_name: str, last_name: str) -> None:
    """21.9: two creations of one name in one centre in the same second wait for each other (a transaction lock on the centre and the SOFT key of the name), so the second one SEES the first one as a candidate.
    Released with the transaction (the creation commits).  An import against a creation by hand in the same second is a known gap (the import has its own lock)."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"student-name:{org_id}:{name_key(last_name, first_name)}"})


def find_for_create(db: Session, org_id: Any, *, first_name: str, last_name: str, phone: Optional[str]) -> StudentMatchesOut:
    return find(db, org_id, key=name_key(last_name, first_name), strict_key=name_key_strict(last_name, first_name), phone=phone)
