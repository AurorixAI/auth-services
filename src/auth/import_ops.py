"""Excel import by the rules of the interface (LOGIC-B O9, SPEC 1 "O9" and 4.7; ALGO-80).

The legacy ``import_service.preview / commit`` wrote groups and students straight into the tables (no seat limit, archived groups accepted, any
role as a teacher, no audit, status "new").  This module plans and writes the same workbook through the SAME service methods the interface uses:

* a new group = ``AuthService.create_group`` (audit ``created`` with ``source: "import"``); a student is enrolled by ``AuthService.add_student_to_group`` (seat limit under the group lock, archived group refused,
  membership period, ``status = active``, ``display_id``): ``transfer`` for a student who has no group (an import never moves paid days), ``add`` for a SECOND group the person agreed to and for the second row of one
  student of the file.  A new student is created without commit and enrolled in the same transaction: a refusal rolls the row back, no orphan stays;
* row by row, one transaction each; a second run changes nothing (existing groups / students are recognised);
* blocking errors (structure and teachers) refuse the whole file: a wrong class, an empty name, an unknown group, ``TEACHER_NOT_FOUND`` / ``TEACHER_NOT_TEACHER`` / ``TEACHER_INACTIVE``, ``max_students`` outside 1..100;
* WHO a row is (a new student / one of the centre) and the rows of the list «Проверьте совпадения» the person must answer live in ``import_people`` (one path ``build_plan(decisions)`` for the preview and the write);
  a write without all the answers, with answers that are not the options of their rows, or with a list the centre no longer matches, writes nothing (``QUESTIONS_PENDING`` / ``QUESTIONS_INVALID`` / ``QUESTIONS_CHANGED``);
* refusals by STATE skip the row with a code in ``skipped``: ``GROUP_FULL``, ``GROUP_ARCHIVED``, ``LESSON_IN_PROGRESS``, ``IN_OTHER_GROUP``, ``STUDENT_ARCHIVED``, ``DUPLICATE_IN_FILE``, ``SECOND_GROUP_DECLINED``
  (information: ``ALREADY_IN_GROUP``); a rule that says no is ``ROW_REFUSED``; every skipped row carries a ``kind`` and a short ``reason`` for the screen;
* one key of a phone (``phone_key``) and one key of a group name (``match_key``) and one key of a person's name (``name_keys.name_key_strict``) and ONE rule of likeness (``name_keys.similarity``) for every match; the lines of the group level (no price, seats differ, groups made bare) and the one line of the openings that are not read;
* a row with a payment or a debt of the file goes through the check of the money handed out (``issued_check.IssuedWatch``), as the same adding by hand does;
* one import per centre at a time (advisory lock): a parallel one gets 409 ``IMPORT_IN_PROGRESS``.
"""
from __future__ import annotations

import hashlib
import logging
import re
from collections import defaultdict
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from sqlalchemy import func, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from . import import_review_texts as qt
from . import import_service as legacy
from .models import Group, GroupAudit, OrganizationMember, Student, StudentGroup, User
from .lesson_teachers import can_lead
from .name_keys import phone_key
from .ops_rules import ERROR_CATALOGUE, conflict
from .ops_schemas import (
    CreatedGroup,
    ImportCommitResponseB,
    ImportCountsB,
    ImportDecisions,
    ImportIssueB,
    ImportPreviewResponseB,
    ImportSkipped,
    ISSUE_QUESTIONS_CHANGED,
    ISSUE_QUESTIONS_INVALID,
    ISSUE_QUESTIONS_PENDING,
)

logger = logging.getLogger(__name__)

ROLE_RU = {"owner": "владелец", "admin": "администратор", "teacher": "преподаватель"}
SKIP_TEXT = qt.SKIP_TEXT      # the words of the skipped rows live with the other words of the import (``import_review_texts``): ``import_people`` reads them without importing this module
REASON_TEXT = qt.REASON_TEXT      # the short reasons of a skipped row (12.11) live with the other words of the import
FAILED_CODES = ("ROW_ERROR", "ROW_LOCKED")


def skipped_row(row: int, code: str, message: str, student: str, group: str, **ctx: Any) -> ImportSkipped:
    """One skipped row for the answer: ``kind`` = info (already there) / failed (a fault, repeat the file) / refused (a rule); ``reason`` = the short words for the screen."""
    kind = "info" if code == "ALREADY_IN_GROUP" else ("failed" if code in FAILED_CODES else "refused")
    return ImportSkipped(sheet=legacy.SHEET_STUDENTS, row=row, code=code, message=message, student=student, group=group, kind=kind,
                         reason=REASON_TEXT[code].format(**ctx))


# ------------------------------------------------------------------------------------------------- plan
class _Plan:
    def __init__(self) -> None:
        self.issues: List[ImportIssueB] = []
        self.groups: List[Dict[str, Any]] = []        # {row, name, class_level, teacher_id, teacher_email, max, action, id}
        self.students: List[Dict[str, Any]] = []      # {row, last, first, class_level, phone, comment, group_name, parsed}
        self.skipped: List[ImportSkipped] = []
        self.counts = ImportCountsB()
        self.review: List[Any] = []      # the list «Проверьте совпадения» (SPEC 30)
        self.situations: List[Any] = []
        self.plan_token = ""
        self.dropped_rows: List[int] = []      # 62.1: the rows whose answer carries a stale key
        self.invalid: Optional[Tuple[int, str]] = None      # 34.5: the first row whose answer is not one of its options

    @property
    def has_errors(self) -> bool:
        return any(i.level == "error" for i in self.issues)

    def err(self, sheet: str, row: int, field: Optional[str], msg: str, code: Optional[str] = None) -> None:
        self.issues.append(ImportIssueB(sheet=sheet, row=row, field=field, level="error", message=msg, code=code))

    def warn(self, sheet: str, row: int, field: Optional[str], msg: str, code: Optional[str] = None) -> None:
        self.issues.append(ImportIssueB(sheet=sheet, row=row, field=field, level="warning", message=msg, code=code))

    def skip(self, row: int, code: str, message: str, student: str, group: str, **ctx: Any) -> ImportSkipped:
        item = skipped_row(row, code, message, student, group, **ctx)
        self.skipped.append(item)
        return item


def _org_staff(db: Session, org_id: Any) -> Dict[str, Tuple[User, OrganizationMember]]:
    out: Dict[str, Tuple[User, OrganizationMember]] = {}
    rows = (
        db.query(User, OrganizationMember)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .filter(OrganizationMember.org_id == org_id)
        .all()
    )
    for user, member in rows:
        if user.email:
            out[user.email.lower()] = (user, member)
    return out


def _live_groups_of(db: Session, org_id: Any, student_ids: List[Any]) -> Dict[Any, List[Group]]:
    """Student id -> the live groups he is in now."""
    result: Dict[Any, List[Group]] = {}
    if not student_ids:
        return result
    rows = (
        db.query(StudentGroup.student_id, Group)
        .join(Group, Group.id == StudentGroup.group_id)
        .filter(StudentGroup.student_id.in_(student_ids), StudentGroup.is_active.is_(True), Group.org_id == org_id, Group.status == "active")
        .all()
    )
    for student_id, group in rows:
        result.setdefault(student_id, []).append(group)
    return result


def _occupancy(db: Session, group_ids: List[Any]) -> Dict[Any, int]:
    """The seats taken now in each of the groups (ONE grouped query for all the groups of the file); the SAME condition as ``add_student_to_group`` (``AuthService._seat_criteria``)."""
    if not group_ids:
        return {}
    from .service import AuthService

    rows = (
        db.query(StudentGroup.group_id, func.count(StudentGroup.id))
        .filter(*AuthService._seat_criteria(group_ids))
        .group_by(StudentGroup.group_id)
        .all()
    )
    return {group_id: count for group_id, count in rows}


_DASHES = ("\u2010", "\u2011", "\u2012", "\u2013", "\u2212")      # hyphen, no-break hyphen, figure dash, en dash, minus: what a copied «7-Б» may come with


def clean_group_name(name: Optional[str]) -> str:
    """58.3: ONE way to bring a group name to the plain signs: every dash (``_DASHES``) is the hyphen, the no-break space is a space, the edges are cut.  ``match_key`` goes through it, and so does the name
    of a group the import creates (a «9‑В» copied from the report must not become a group the search with the plain hyphen cannot find).  The names already in the base are not touched."""
    text_ = (name or "").replace("\u00a0", " ")
    for dash in _DASHES:      # 55.4 (а): a name copied from the report or the screen carries the no-break hyphen (U+2011) or another dash: they are the hyphen
        text_ = text_.replace(dash, "-")
    return text_.strip()


def match_key(name: Optional[str]) -> str:
    """ONE key of a group name for the sheets and the centre (sample: ``regime_preview.name_key``): ``clean_group_name``, inner runs of spaces are one, ``casefold``, «ё» is «е».
    Both sides of every match (the sheet of groups, the student rows, the groups of the centre) go through it."""
    return " ".join(clean_group_name(name).split()).casefold().replace("ё", "е")


def _groups_by_key(db: Session, org_id: Any) -> Tuple[Dict[str, Group], Dict[str, List[str]]]:
    """The groups of the centre by ``match_key(name)`` (keyed in Python, ONE query); when two groups share a key the active, then the older one wins.
    The second value: the keys carried by MORE THAN ONE ACTIVE group (the file cannot say which one it means) with the names of those groups AS THEY ARE IN THE BASE (58.4)."""
    out: Dict[str, Group] = {}
    active_names: Dict[str, List[str]] = {}
    ambiguous: Dict[str, List[str]] = {}
    rows = db.query(Group).filter(Group.org_id == org_id).order_by((Group.status != "active"), Group.created_at, Group.id).all()
    for group in rows:
        key = match_key(group.name)
        out.setdefault(key, group)
        if group.status == "active":
            active_names.setdefault(key, []).append(group.name)
            if len(active_names[key]) > 1:
                ambiguous[key] = active_names[key]
    return out, ambiguous


_PHONE_SEPARATORS = re.compile(r"[,;/\r\n]+")
MAX_NAME_LEN, MAX_GROUP_NAME_LEN, MAX_PHONE_LEN = 100, 200, 30      # the columns of ``students`` / ``groups``: a longer value must stop at the CHECK of the file, not at the write


def ambiguous_group_text(names: List[str]) -> str:
    """58.4: the words of the file that meets two active groups of one key: when the two names differ ONLY by the kind of the dash («7-Б» and «7–Б») they say so and name both AS THEY ARE IN THE BASE
    (no ``gname``: it would turn the hyphens into no-break ones and the two names could look the same); else the old words."""
    if len(names) == 2 and names[0] != names[1] and clean_group_name(names[0]) == clean_group_name(names[1]):
        first, second = sorted(names)      # a fixed order (the plain hyphen first), not the order of creation: the same words every time
        return SKIP_TEXT["DUPLICATE_ACTIVE_GROUP_DASH"].format(a=first, b=second)
    return SKIP_TEXT["DUPLICATE_ACTIVE_GROUP"].format(name=qt.gname(sorted(names)[0].strip()))      # a fixed one of the names, not the first by the order of creation (69.1)


def several_phones(raw: Optional[str]) -> List[str]:
    """15.1: a cell with several numbers («90 123 45 67, 93 111 22 33», a line break, ``;``, ``/``): the parts when there are two or more and EVERY part has 9 digits at least;
    otherwise an empty list (a slash or a comma inside one number is not a list)."""
    parts = [p.strip() for p in _PHONE_SEPARATORS.split(raw or "") if p.strip()]
    if len(parts) >= 2 and all(sum(ch.isdigit() for ch in p) >= 9 for p in parts):
        return parts
    return []


_EXPONENT_PHONE = re.compile(r"^\s*\d+(?:[.,]\d+)?\s*[eE]\s*[+-]?\s*\d+\s*$")


def phone_unreadable(raw: Optional[str]) -> bool:
    """A phone that Excel turned into a number in the exponent form («9,98901E+11»): the digits are lost, the cell cannot be read."""
    return bool(raw) and _EXPONENT_PHONE.match(raw) is not None


OPENINGS_IGNORED_TEXT = {      # the name of the screen is the title of the openings page of the front (``OPENINGS_TITLE``, lib/openings.ts:429)
    "no_right": "Оплата и долг из файла не будут записаны: у вас нет права на деньги. Их может внести владелец или администратор с доступом к деньгам — в карточках учеников "
                "или в таблице «Остатки на начало». Повторная загрузка файла их не запишет.",
    "closed": "Оплата и долг из файла не будут записаны: учёт уже запущен, их вносит только владелец — в карточках учеников или в таблице «Остатки на начало». "
              "Повторная загрузка файла их не запишет.",
}


def build_plan(org_id: Any, parsed: "legacy.ParsedWorkbook", db: Session, *, money: bool, opening_closed: bool, file_hash: str = "",
               decisions: Optional[ImportDecisions] = None) -> _Plan:
    """``money``: the caller may enter money (owner / an admin with the switch).  LOGIC-A: without it the opening-balance columns G-I are
    ignored with a warning."""
    from .payments_service import PaymentService

    plan = _Plan()
    plan.counts.students_total = len(parsed.students)
    staff = _org_staff(db, org_id)
    accounting_start = PaymentService(db)._loader(org_id).settings.accounting_start
    enrol_day = legacy._today()

    # DM-001: the lookups of the plan are dictionaries filled by a few queries, not a query per row (a 2000-row file used to cost thousands)
    org_groups, ambiguous_groups = _groups_by_key(db, org_id)

    # ---- groups
    known_names: set = set()
    seen: set = set()
    group_by_key: Dict[str, Dict[str, Any]] = {}
    for r in parsed.groups:
        d = r.data
        name = (d.get(legacy.K_GROUP_NAME, "") or "").strip()
        if not name:
            plan.err(legacy.SHEET_GROUPS, r.row, "Название", "Название группы обязательно.")
            continue
        if len(name) > MAX_GROUP_NAME_LEN:
            plan.err(legacy.SHEET_GROUPS, r.row, "Название", f"Название группы — не длиннее {MAX_GROUP_NAME_LEN} знаков.")
            continue
        key = match_key(name)
        if key in seen:
            plan.warn(legacy.SHEET_GROUPS, r.row, "Название", f"Группа '{name}' повторяется — строка пропущена.")
            continue
        seen.add(key)
        known_names.add(key)
        if key in ambiguous_groups:
            plan.err(legacy.SHEET_GROUPS, r.row, "Название", ambiguous_group_text(ambiguous_groups[key]), "GROUP_NAME_AMBIGUOUS")
            continue
        class_raw = d.get(legacy.K_CLASS, "")
        class_level = legacy._parse_class_level(class_raw)
        if class_raw and class_level is None:
            plan.err(legacy.SHEET_GROUPS, r.row, "Класс", f"Класс должен быть числом 1–11: '{class_raw}'")
            continue
        if class_level is not None and not (1 <= class_level <= 11):
            plan.err(legacy.SHEET_GROUPS, r.row, "Класс", f"Класс вне диапазона 1–11: {class_level}")
            continue
        max_raw = d.get(legacy.K_MAX_STUDENTS, "")
        max_students = 30
        if max_raw:
            max_students = legacy._parse_class_level(max_raw)
            if max_students is None or not (1 <= max_students <= 100):
                plan.err(legacy.SHEET_GROUPS, r.row, "Макс. учеников", f"Максимум учеников должен быть числом 1–100: '{max_raw}'", "MAX_STUDENTS_RANGE")
                continue
        email = d.get(legacy.K_TEACHER_EMAIL, "").lower()
        teacher_id = None
        if email:
            entry = staff.get(email)
            if entry is None:
                plan.err(legacy.SHEET_GROUPS, r.row, "Почта учителя",
                         f"Преподаватель {email} не найден в центре. Добавьте его через интерфейс.", "TEACHER_NOT_FOUND")
                continue
            user, member = entry
            if not can_lead(member.org_role):
                plan.err(legacy.SHEET_GROUPS, r.row, "Почта учителя",
                         f"{email} — не преподаватель (роль: {ROLE_RU.get(member.org_role, member.org_role)})", "TEACHER_NOT_TEACHER")
                continue
            if not member.is_active or user.is_active is False:
                plan.err(legacy.SHEET_GROUPS, r.row, "Почта учителя", f"{email} больше не работает в центре", "TEACHER_INACTIVE")
                continue
            teacher_id = user.id
        existing = org_groups.get(key)
        entry_plan = {
            "row": r.row, "name": clean_group_name(name), "class_level": class_level, "teacher_id": teacher_id, "teacher_email": email,
            "max": max_students, "max_given": max_students if max_raw else None, "action": "existing" if existing else "create", "id": str(existing.id) if existing else None,
            "group": existing, "key": key,
        }
        if existing is not None:
            plan.counts.groups_existing += 1
            if teacher_id is not None and existing.teacher_id != teacher_id:
                plan.warn(legacy.SHEET_GROUPS, r.row, "Почта учителя",
                          f"Преподаватель группы «{existing.name}» в файле отличается от текущего — изменений нет.", "TEACHER_DIFFERS")
        else:
            plan.counts.groups_new += 1
        plan.groups.append(entry_plan)
        group_by_key[key] = entry_plan

    # ---- students (structure first)
    rows: List[Dict[str, Any]] = []
    openings_ignored = False
    for r in parsed.students:
        d = r.data
        last, first = d.get(legacy.K_LAST, ""), d.get(legacy.K_FIRST, "")
        if not last or not first:
            plan.err(legacy.SHEET_STUDENTS, r.row, "Фамилия/Имя", "Фамилия и имя обязательны.")
            continue
        if len(last) > MAX_NAME_LEN or len(first) > MAX_NAME_LEN:
            plan.err(legacy.SHEET_STUDENTS, r.row, "Фамилия/Имя", f"Фамилия и имя — не длиннее {MAX_NAME_LEN} знаков каждое.")
            continue
        class_level = legacy._parse_class_level(d.get(legacy.K_STUDENT_CLASS, ""))
        if class_level is None:
            plan.err(legacy.SHEET_STUDENTS, r.row, "Класс", "Класс обязателен и должен быть числом 1–11.")
            continue
        if not (1 <= class_level <= 11):
            plan.err(legacy.SHEET_STUDENTS, r.row, "Класс", f"Класс вне диапазона 1–11: {class_level}")
            continue
        raw_phone = d.get(legacy.K_PHONE, "")
        phone = raw_phone or None
        phones = several_phones(raw_phone)
        if phones:      # 15.1: the first number is taken, the person is told which
            phone = phones[0]
        if phone is not None and len(phone) > MAX_PHONE_LEN:
            plan.err(legacy.SHEET_STUDENTS, r.row, "Телефон", f"Телефон длиннее {MAX_PHONE_LEN} знаков")
            continue
        if phones:
            plan.warn(legacy.SHEET_STUDENTS, r.row, "Телефон", f"В ячейке несколько номеров — взят первый: {phone}", "PHONE_SEVERAL")
        if phone_unreadable(raw_phone):
            plan.warn(legacy.SHEET_STUDENTS, r.row, "Телефон", "Телефон не распознан — введите его текстом, например +998901234567", "PHONE_UNREADABLE")
            phone = None
        elif phone is not None and phone_key(phone) is None:      # «-», «нет»: no digits = no phone
            phone = None
        group_name = d.get(legacy.K_GROUP, "")
        if not group_name:
            plan.err(legacy.SHEET_STUDENTS, r.row, "Группа", "Группа обязательна")
            continue
        gk = match_key(group_name)
        if gk in ambiguous_groups:
            plan.err(legacy.SHEET_STUDENTS, r.row, "Группа", ambiguous_group_text(ambiguous_groups[gk]), "GROUP_NAME_AMBIGUOUS")
            continue
        in_db = org_groups.get(gk)
        if gk not in known_names and in_db is None:
            plan.err(legacy.SHEET_STUDENTS, r.row, "Группа", f"Группа '{qt.gname(group_name)}' не найдена во вкладке «Группы» и не существует.")
            continue
        if not money:      # 12.7: the cells of the opening are NOT read (a typo in an ignored cell does not stop the file): only «something is filled»
            if any(d.get(k) for k in (legacy.K_PAID_UNTIL, legacy.K_DEBT, legacy.K_DEBT_ON)):
                openings_ignored = True
            ok, paid_until, debt_amount, debt_on = True, None, None, None
        else:
            ok, paid_until, debt_amount, debt_on = legacy.parse_opening(
                d, r.row, accounting_start=accounting_start, enrol_day=enrol_day, err=plan.err, warn=plan.warn)
        if not ok:
            continue
        rows.append({"row": r.row, "last": last, "first": first, "class_level": class_level, "phone": phone,
                     "comment": d.get(legacy.K_COMMENT, ""), "group_name": group_name, "key": gk, "data": r,
                     "opening": (paid_until, debt_amount, debt_on) if (paid_until or debt_amount) else None})
    if plan.has_errors:
        return plan  # the enrolment is simulated only for a file that can be written
    if openings_ignored:      # 9.5 / 12.7: ONE line for the file, the reason is the one the caller can read in the screen of the openings
        plan.warn(legacy.SHEET_STUDENTS, 0, "Остаток", OPENINGS_IGNORED_TEXT["closed" if opening_closed else "no_right"], "OPENINGS_IGNORED")

    # ---- students: who each row is and what happens to it (ONE path for the preview and the write: ``import_people.resolve``)
    from .import_people import resolve

    group_rows = [org_groups.get(item["key"]) for item in rows]
    file_group_ids = list({g.id for g in group_rows if g is not None})
    occupancy = _occupancy(db, file_group_ids)
    from .service import AuthService

    busy_groups = AuthService(db).open_lesson_group_ids(org_id, file_group_ids)      # ONE query for every group of the file: a lesson is open there now
    resolved = resolve(plan, db, org_id, rows, org_groups=org_groups, group_by_key=group_by_key, live_of=lambda ids: _live_groups_of(db, org_id, ids), occupancy=occupancy, busy=busy_groups,
                       file_hash=file_hash, today=enrol_day, decisions=decisions,
                       money_mode="read" if money else ("closed" if opening_closed else "none"))
    plan.students, plan.review, plan.situations, plan.plan_token, plan.invalid = resolved.students, resolved.review, resolved.situations, resolved.plan_token, resolved.invalid
    plan.dropped_rows = resolved.dropped
    _group_warnings(db, plan, resolved.added_to, group_by_key)
    created = [g["name"] for g in plan.groups if g["action"] != "existing"]
    if created:      # 12.6: a group the file creates has neither a price nor a schedule: the owner is told once
        names = qt.quoted_groups(created)
        text_ = (f"Группа {names} создаётся без цены и расписания. Задайте их в карточке группы" if len(created) == 1
                 else f"Группы {names} создаются без цены и расписания. Задайте их в карточках групп") + " — оплата не считается, пока цена не задана"
        plan.warn(legacy.SHEET_GROUPS, 0, "Название", text_, "GROUPS_CREATED_BARE")
    plan.skipped.sort(key=lambda s: s.row)
    return plan


def _group_warnings(db: Session, plan: _Plan, added_to: Dict[Any, Group], group_by_key: Dict[str, Dict[str, Any]]) -> None:
    """9.4: ONE warning per EXISTING group this file adds somebody to (the groups the file creates have their own line).  The prices of all these groups are read by ONE call of
    ``pricing.load_books``; the rule «the group has no price» is ``pricing.group_has_no_price`` (the same answer as the one query of ``money_effects.teacher_share_text``; ``openings_service`` asks another question and keeps its own)."""
    from .pricing import group_has_no_price, load_books

    if not added_to:
        return
    books = load_books(db, list(added_to), [])
    sheet_row = {g["group"].id: g for g in group_by_key.values() if g["group"] is not None}
    row = 0      # 15.6: the lines of the group level belong to the file, not to a row of the sheet
    for group_id, group in sorted(added_to.items(), key=lambda kv: kv[1].name):
        on_sheet = sheet_row.get(group_id)
        if group_has_no_price(books, group_id):
            plan.warn(legacy.SHEET_GROUPS, row, "Название", f"{group.name}: у группы нет цены — оплата не считается, пока цена не задана", "GROUP_NO_PRICE")
        given = on_sheet["max_given"] if on_sheet else None
        if given is not None and given != group.max_students:
            if group.max_students is None:
                text_ = f"{group.name}: в группе мест без предела, в файле {given} — действует без предела"
            else:
                text_ = f"{group.name}: в группе мест {group.max_students}, в файле {given} — действует {group.max_students}"
            plan.warn(legacy.SHEET_GROUPS, row, "Макс. учеников", text_, "GROUP_SEATS_DIFFER")


# ---------------------------------------------------------------------------------------- public API
def _fatal(parsed) -> ImportPreviewResponseB:
    return ImportPreviewResponseB(
        ok=False, counts=ImportCountsB(), issues=[ImportIssueB(sheet="-", row=0, level="error", message=parsed.fatal)]
    )


def _questions_part(plan: _Plan) -> Dict[str, Any]:
    return {"plan_token": plan.plan_token, "review": plan.review, "situations": plan.situations}


def preview(org_id: Any, data: bytes, db: Session, *, money: bool, opening_closed: bool, decisions: Optional[ImportDecisions] = None) -> ImportPreviewResponseB:
    parsed = legacy.parse_workbook(data)
    if parsed.fatal:
        return _fatal(parsed)
    plan = build_plan(org_id, parsed, db, money=money, opening_closed=opening_closed, file_hash=hashlib.sha256(data).hexdigest(), decisions=decisions)
    issues = list(plan.issues)
    return ImportPreviewResponseB(
        ok=not plan.has_errors,
        counts=plan.counts,
        issues=issues,
        skipped=plan.skipped,
        groups_preview=[
            {"name": g["name"], "class_level": g["class_level"], "teacher_email": g["teacher_email"], "action": g["action"]} for g in plan.groups[:50]
        ],
        students_preview=[
            {"name": f"{s['last']} {s['first']}", "class_level": s["class_level"], "phone": s["phone"], "group": s["group_name"],
             "action": "existing" if s["existing"] is not None else "create"} for s in plan.students[:50]
        ],
        import_running=_import_running(db, org_id),
        dropped_rows=plan.dropped_rows,
        **_questions_part(plan),
    )


def _lock_connection(db: Session):
    """The connection of the lock of the import: DEDICATED (the row transactions of the session commit and may change connection) and in AUTOCOMMIT (51.4: no transaction stays open under the lock)."""
    return db.get_bind().connect().execution_options(isolation_level="AUTOCOMMIT")


_LOCK_KEY = text("SELECT hashtextextended(:k, 0)")


# 55.6: the sign «a write goes on» LOOKS at ``pg_locks``, it never takes the lock (a write that began in the same millisecond used to find the lock taken by the look and was refused with a false 409).  The row of the lock:
# an advisory lock of a bigint key is ``classid`` = the high 32 bits, ``objid`` = the low 32 bits, ``objsubid`` = 1, in the database of the connection; the key is the one ``_org_lock`` takes, ``hashtextextended('import:<org>', 0)`` -
# a key of ANOTHER centre is another pair of numbers, so another centre's write is never «this centre's write».
_LOCK_HELD = text(
    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted AND objsubid = 1"
    " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    " AND classid::bigint = ((:i)::bigint >> 32) & 4294967295 AND objid::bigint = (:i)::bigint & 4294967295)"
)


def _import_running(db: Session, org_id: Any) -> bool:
    """51.2 (б) / 55.6: a write of THIS centre is going on now - the advisory lock of ``_org_lock`` is held (seen in ``pg_locks``, not taken)."""
    lock_id = db.execute(_LOCK_KEY, {"k": f"import:{org_id}"}).scalar()
    return bool(db.execute(_LOCK_HELD, {"i": lock_id}).scalar())


@contextmanager
def _org_lock(db: Session, org_id: Any):
    """One import per centre at a time: a session-level advisory lock on a DEDICATED connection."""
    conn = _lock_connection(db)
    try:
        lock_id = conn.execute(_LOCK_KEY, {"k": f"import:{org_id}"}).scalar()
        if not conn.execute(text("SELECT pg_try_advisory_lock(:i)"), {"i": lock_id}).scalar():
            raise conflict("IMPORT_IN_PROGRESS", ERROR_CATALOGUE["IMPORT_IN_PROGRESS"][1])
        try:
            yield
        finally:
            try:
                conn.execute(text("SELECT pg_advisory_unlock(:i)"), {"i": lock_id})
            except Exception:  # noqa: BLE001 - the lock is a SESSION lock: a connection that could not let it go must not return to the pool with it (55.6); closing the database session frees it
                logger.exception("import: the lock of the centre was not let go, the connection is dropped")
                conn.invalidate()
    finally:
        conn.close()


def _questions_stop(plan: _Plan, decisions: Optional[ImportDecisions]) -> Optional[ImportCommitResponseB]:
    """SPEC 30, 62.1, 62.3: the write stops, writes NOTHING and answers with the list as it is now.  The ORDER of the codes: ``QUESTIONS_CHANGED`` (an answer whose ``key`` is not the present ``row_key`` of its row - ``changed_rows``
    are those rows; or another ``plan_token``: the file or the centre changed since the preview, the list may be empty; or no token while the list of questions is not empty - «check the file first») -> ``QUESTIONS_INVALID`` (an
    answer that is not one of the options of its row, a consent for another student, a key of ``answers`` that is no row of the file) -> ``QUESTIONS_PENDING`` (a row that still needs an answer)."""
    token = decisions.plan_token if decisions is not None else ""
    changed = bool(plan.dropped_rows) or (token != plan.plan_token if token else bool(plan.review))
    if changed:
        code, message = ISSUE_QUESTIONS_CHANGED, qt.CHANGED_TEXT if token else qt.EMPTY_TOKEN_TEXT      # no token at all is «check the file first», not «the data changed»
    elif plan.invalid is not None:
        code, message = ISSUE_QUESTIONS_INVALID, plan.invalid[1]
    elif plan.counts.students_pending > 0:
        code, message = ISSUE_QUESTIONS_PENDING, qt.PENDING_TEXT
    else:
        return None
    return ImportCommitResponseB(ok=False, counts=plan.counts, issues=[ImportIssueB(sheet="-", row=0, level="error", message=message, code=code)],
                                 skipped=plan.skipped, changed_rows=plan.dropped_rows if code == ISSUE_QUESTIONS_CHANGED else [], **_questions_part(plan))


def commit(org_id: Any, creator_id: Any, data: bytes, db: Session, *, money: bool, opening_closed: bool, decisions: Optional[ImportDecisions] = None) -> ImportCommitResponseB:
    from .service import AuthService

    parsed = legacy.parse_workbook(data)
    if parsed.fatal:
        return ImportCommitResponseB(ok=False, counts=ImportCountsB(),
                                     issues=[ImportIssueB(sheet="-", row=0, level="error", message=parsed.fatal)])
    with _org_lock(db, org_id):
        plan = build_plan(org_id, parsed, db, money=money, opening_closed=opening_closed, file_hash=hashlib.sha256(data).hexdigest(), decisions=decisions)
        if plan.has_errors:
            return ImportCommitResponseB(ok=False, counts=plan.counts, issues=plan.issues, skipped=plan.skipped)
        stop = _questions_stop(plan, decisions)
        if stop is not None:
            return stop
        create_keys = {g["key"] for g in plan.groups if g["action"] != "existing"}
        for item in plan.students:      # before ANY write: a row without a group is a fault of the plan, the file stops whole
            if item["group_id"] is None and item["key"] not in create_keys:
                logger.error("import: row %s has no group in the plan (key %r)", item.get("row"), item["key"])
                return ImportCommitResponseB(
                    ok=False, counts=ImportCountsB(),
                    issues=[ImportIssueB(sheet="-", row=0, level="error",
                                         message=f"Импорт не выполнен: не удалось определить группу для {qt.row_no(item['row'], 'строки')}. Загрузите файл снова.")],
                )
        svc = AuthService(db)
        svc._billing_cache = {}      # 9.7 / 12.9: the first lesson of a group and the accounting start are read ONCE for the whole file, as in a bulk adding (``add_students_to_group``); taken off in ``finally``.
        # Accepted risk (as in the bulk adding): a lesson cancelled or a schedule changed WHILE this long import runs is not seen by it until it ends.
        try:
            has_money_right = money or opening_closed      # the router splits «has the right» into these two flags (``_import_money_flags``): open now / closed for this role; together they ARE the right
            return _write(db, svc, plan, org_id, creator_id, money_right=has_money_right)
        finally:
            svc._billing_cache = None


def _write(db: Session, svc, plan: _Plan, org_id: Any, creator_id: Any, *, money_right: bool) -> ImportCommitResponseB:
    """The groups of the plan, then the student rows one transaction each (under the lock of ``commit``)."""
    from .schemas import GroupCreateRequest

    actor_role = svc._org_role_of(org_id, creator_id)          # W1 S15: the role of the live membership, never a default
    created: List[CreatedGroup] = []
    group_ids: Dict[str, Any] = {}
    try:
        for g in plan.groups:
            if g["action"] == "existing":
                group_ids[g["key"]] = UUID(g["id"])
                continue
            request = GroupCreateRequest(
                name=g["name"], class_level=g["class_level"], teacher_id=str(g["teacher_id"]) if g["teacher_id"] else None,
                max_students=g["max"], lesson_type="group",
            )
            response = svc.create_group(str(org_id), request, actor_id=str(creator_id), is_org_admin=True, actor_role=actor_role)
            audit = (
                db.query(GroupAudit).filter(GroupAudit.group_id == UUID(response.id), GroupAudit.action == "created")
                .order_by(GroupAudit.created_at.desc()).first()
            )
            if audit is not None:
                audit.snapshot = {**(audit.snapshot or {}), "source": "import"}
                db.commit()
            group_ids[g["key"]] = UUID(response.id)
            created.append(CreatedGroup(id=response.id, name=response.name))
    except Exception as exc:  # noqa: BLE001 - a group that cannot be created stops the file before any student is touched
        db.rollback()
        logger.exception("import: creating the groups failed")
        # DM-050: a refusal with its own Russian text (ValueError / PermissionError of the group service) is shown; anything else (SQL/ORM) only to the log
        reason = str(exc) if isinstance(exc, (ValueError, PermissionError)) and str(exc) else "внутренняя ошибка"
        return ImportCommitResponseB(
            ok=False, counts=ImportCountsB(), issues=[ImportIssueB(sheet="-", row=0, level="error", message=f"Импорт не выполнен: {reason}")],
            created_groups=created,
        )
    result = ImportCountsB(**plan.counts.model_dump())
    result.students_new = result.students_enrolled = result.students_skipped = result.students_unchanged = result.openings = result.students_failed = result.students_pending = 0
    skipped: List[ImportSkipped] = list(plan.skipped)
    state: Dict[str, Any] = {"created": {}, "added": defaultdict(set)}      # the student a file person became; the groups this write has put each student into
    for item in plan.students:
        try:
            outcome = _enrol(db, svc, org_id, creator_id, actor_role, item, item["group_id"] or group_ids[item["key"]], state, money_right)
        except Exception as exc:  # noqa: BLE001 - one bad row must not end the file with a 500
            db.rollback()
            logger.exception("import: row %s failed", item.get("row"))
            outcome = ("skipped", "ROW_ERROR", SKIP_TEXT["ROW_ERROR"].format(reason="внутренняя ошибка"), item["group_name"], {})
        full = f"{item['last']} {item['first']}"
        if outcome[0] == "enrolled":
            result.students_enrolled += 1
            if outcome[1]:
                result.students_new += 1
            if item["existing"] is None and item.get("opening") is not None:
                result.openings += 1
            continue
        code, message, group_name, ctx = outcome[1], outcome[2], outcome[3], (outcome[4] if len(outcome) > 4 else {})
        skipped.append(skipped_row(item["row"], code, message, full, group_name, **ctx))
        if code == "ALREADY_IN_GROUP":
            result.students_unchanged += 1
        else:
            result.students_skipped += 1
            if code in FAILED_CODES:
                result.students_failed += 1
    # the planned skips (DUPLICATE_IN_FILE, SECOND_GROUP_DECLINED, ...) are counted by the plan
    result.students_skipped += sum(1 for s in plan.skipped if s.code not in ("ALREADY_IN_GROUP",))
    result.students_unchanged += sum(1 for s in plan.skipped if s.code == "ALREADY_IN_GROUP")
    skipped.sort(key=lambda s: s.row)
    return ImportCommitResponseB(ok=True, counts=result, issues=plan.issues, skipped=skipped, created_groups=created, **_questions_part(plan))


def _where(names: List[str]) -> str:
    """«группе «A»» / «группах «A», «B»» for the words of a skip."""
    return ("группе " if len(names) == 1 else "группах ") + qt.quoted_groups(names)


# REL-3 п.3 (the ``ISSUED_*`` codes and the watch of ``_add_to_group`` are KEPT, on purpose): an opening is written only to a student the file itself made (``item["existing"] is None``: the new one, or the one the first row of the same
# person made a moment ago) - an import writes no refund and no transfer, so in the normal run such a student holds nothing handed out and the watch is not built (``test_i...`` of ``test_import_matches_pg``: no watch at all).  What cannot be
# PROVED away is a person of the centre who pays out / moves the money of that student BETWEEN two rows of one file (each row commits alone) - the row is then judged by the same check as the adding by hand, and its refusal is
# the refusal of THIS row.  Cutting the branch would let an import move a debt over money already handed out unseen; the cost of keeping it is one statement per row with an opening.
ROW_REFUSED_CODES = ("LEAVE_UNDO_MISMATCH", "LEAVE_UNDO_NO_START", "SOURCE_ONLY_FOR_TRANSFER", "ISSUED_NEEDS_MONEY_RIGHT", "ISSUED_DEBTS_REQUIRED", "ISSUED_DEBTS_CHANGED")


def _add_to_group(db: Session, svc, org_id: Any, creator_id: Any, actor_role: str, group_id: UUID, student_id: Any, mode: str, opening: Any, money_right: bool) -> None:
    """The enrolment of a row.  A row with PAYMENT OR DEBT of the file is a correction of the past like the same adding by hand: it goes through ``IssuedWatch`` (``router.add_student_to_group``), and a
    refusal of the check (a debt over money already handed out that nobody confirmed, no right) is the refusal of THIS row."""
    def add() -> Any:
        return svc.add_student_to_group(str(org_id), str(group_id), str(student_id), mode=mode, actor_id=str(creator_id), opening_balance=opening, opening_source="import", money_right=False)

    if opening is None:
        add()
        return
    from . import issued_check

    if not issued_check.holds_of_students(db, org_id, [student_id]):          # REL-2 п.6: an opening is written to a NEW student (an existing one gets none): nothing of his is handed out, so there is nothing to measure - no lock of the group, no account of its students, and no «снято» of another student under the words of this row
        add()
        return
    mine = [m for (m,) in db.query(StudentGroup.id).filter(StudentGroup.student_id == student_id).all()]          # (a student that holds money handed out): the watch reads HIS participations only
    watch = issued_check.IssuedWatch(db, org_id, actor_id=creator_id, money_right=money_right, memberships=mine, lock_groups=[group_id], actor_role=actor_role,
                                     what="ученик добавлен с остатком на начало", source={"kind": "import", "groupId": str(group_id)})
    watch.around(add)()


def _enrol(db: Session, svc, org_id: Any, creator_id: Any, actor_role: str, item: Dict[str, Any], group_id: UUID, state: Dict[str, Any], money_right: bool) -> Tuple[Any, ...]:
    """One student row in one transaction: ``("enrolled", created)`` or ``("skipped", code, message, group_name, ctx)`` (``ctx``: the numbers / names the short reason of the screen needs).
    The student of a row is the existing one, or the one this write already made for the same person of the file (the second group of a pair), or a new one."""
    from . import student_edit
    from .import_people import OTHER_PERSON_ACTION, SAME_PERSON_ACTION
    from .ops_rules import GroupArchivedForEnrolment, GroupFull, LessonInProgressForRoster, OpsError, StudentArchivedForEnrolment
    from .payments_service import ConcurrentEdit, PaymentError
    from .service import MembershipConflict

    group = db.query(Group).filter(Group.id == group_id).first()
    name = group.name if group else item["group_name"]
    student = item["existing"]
    person = item.get("person")
    if student is None and person in state["created"]:
        student = db.query(Student).filter(Student.id == state["created"][person]).first()
    created = False
    try:
        if student is not None:
            student = db.query(Student).filter(Student.id == student.id).with_for_update().first()
            if student.status == "archived":
                db.rollback()
                return ("skipped", "STUDENT_ARCHIVED", SKIP_TEXT["STUDENT_ARCHIVED"], name, {})
            now_groups = _live_groups_of(db, org_id, [student.id]).get(student.id, [])
            now_ids = {g.id for g in now_groups}
            if group_id in now_ids:
                db.rollback()
                return ("skipped", "ALREADY_IN_GROUP", SKIP_TEXT["ALREADY_IN_GROUP"], name, {})
            if now_ids - state["added"][student.id] != set(item["base"]):      # 20.6: the groups of the student are not the ones the person was asked about: an adding is not made on a guess
                db.rollback()
                names = sorted((g.name for g in now_groups), key=str.casefold)
                if not names:
                    text_ = "Группы ученика изменились после проверки файла — загрузите файл ещё раз"
                    return ("skipped", "ROW_REFUSED", text_, name, {"reason": text_})
                where = _where(names)
                return ("skipped", "IN_OTHER_GROUP", SKIP_TEXT["IN_OTHER_GROUP"].format(other=where), name, {"other": where})
        else:
            student = Student(
                org_id=org_id, first_name=item["first"], last_name=item["last"], class_level=item["class_level"],
                student_phone=item["phone"], comment=item["comment"] or None, status="new", created_by=creator_id,
            )
            db.add(student)
            db.flush()
            created = True
        # LOGIC-A (owner decision 1): the opening balance of a NEW student goes INTO the enrolment (same transaction, same commit): when A refuses it the
        # whole row is rolled back, the student does not stay behind without the balance he was imported with
        opening = None
        if item["existing"] is None and item.get("opening") is not None:
            from .payments_schemas import OpeningIn

            paid_until, debt_amount, debt_on = item["opening"]
            opening = OpeningIn(paid_until=paid_until, debt_amount=debt_amount, debt_on=debt_on)
        # a transfer is never made by an import (it carries paid days, rule 123): a row of «transfer» only enrols a student who has no group, a second group is ``add``
        _add_to_group(db, svc, org_id, creator_id, actor_role, group_id, student.id, item["mode"], opening, money_right)
        if item.get("same_note") and not created:      # 16.10 / 20.9: the trace of the answer, in the journal of the card
            student_edit.note(db, org_id, student.id, creator_id, actor_role, SAME_PERSON_ACTION, f"Импорт: признан тем же учеником (строка {item['row']} файла)", row=item["row"])
        if item.get("other_note") and created:
            student_edit.note(db, org_id, student.id, creator_id, actor_role, OTHER_PERSON_ACTION, "Импорт: создан как другой ученик при совпадении имени", row=item["row"])
        db.commit()
        state["added"][student.id].add(group_id)
        if person is not None and created:
            state["created"][person] = student.id
        return ("enrolled", created)
    except GroupArchivedForEnrolment:
        db.rollback()
        return ("skipped", "GROUP_ARCHIVED", SKIP_TEXT["GROUP_ARCHIVED"].format(group=qt.gname(name)), name, {})
    except GroupFull as full:     # DM-043: by the type of the refusal, never by a word of its message
        db.rollback()
        limit, taken = full.limit, full.taken      # the refusal of the group always carries both numbers (service.py: ``GroupFull(group.max_students, active_count)``)
        return ("skipped", "GROUP_FULL", SKIP_TEXT["GROUP_FULL"].format(group=qt.gname(name), limit=limit, taken=taken), name, {"limit": limit, "taken": taken})
    except StudentArchivedForEnrolment:
        db.rollback()
        return ("skipped", "STUDENT_ARCHIVED", SKIP_TEXT["STUDENT_ARCHIVED"], name, {})
    except LessonInProgressForRoster:      # a lesson was opened between the plan and the row: the same code and words as the plan's
        db.rollback()
        return ("skipped", "LESSON_IN_PROGRESS", SKIP_TEXT["LESSON_IN_PROGRESS"].format(group=qt.gname(name)), name, {})
    except MembershipConflict:      # 20.6: «add» into a group the student is in already (another person put him there a moment ago)
        db.rollback()
        return ("skipped", "ALREADY_IN_GROUP", SKIP_TEXT["ALREADY_IN_GROUP"], name, {})
    except OpsError as exc:
        db.rollback()
        if exc.code == "LEAVE_UNDO_SINGLE_ONLY":          # Д-2а 2.6: an import measures nothing - the cancel of a leaving of today over money handed out goes the single road; the row is skipped, the file goes on
            return ("skipped", "LEAVE_UNDO_SINGLE_ONLY", exc.message, name, {"what": exc.extra["what"]})          # Д-4 п.5: the words of the service - they say what KIND of money stands over it (a refund / a transfer into a group)
        if exc.code in ("MONEY_RIGHT_REQUIRED", "TRANSFER_SOURCE_REQUIRED"):      # the student joined another group between the check above and the enrolment: his transfer is money (and an import names no source), an import does not make it
            others = sorted((g.name for g in _live_groups_of(db, org_id, [student.id]).get(student.id, [])), key=str.casefold) or ["другой"]
            where = _where(others)
            return ("skipped", "IN_OTHER_GROUP", SKIP_TEXT["IN_OTHER_GROUP"].format(other=where), name, {"other": where})
        if exc.code not in ROW_REFUSED_CODES:
            raise
        text_ = (exc.message or "ошибка данных")[:200]      # 20.6 / 3б: a refusal of a rule of the enrolment or of the check of the money handed out: the line of THIS row
        return ("skipped", "ROW_REFUSED", SKIP_TEXT["ROW_REFUSED"].format(reason=text_), name, {"reason": text_})
    except ConcurrentEdit as exc:      # a deadlock with another edit of the same group: the row can be repeated
        db.rollback()
        logger.warning("import: row %s skipped, concurrent edit: %s", item.get("row"), exc.__class__.__name__)
        return ("skipped", "ROW_LOCKED", SKIP_TEXT["ROW_LOCKED"], name, {})
    except (ValueError, PaymentError) as exc:      # 15.2: a rule said no (a refusal of the enrolment, an opening out of its range): the row's line in its own words, NOT a fault; only an unknown exception is ROW_ERROR (``_write``)
        db.rollback()
        text_ = (exc.message if isinstance(exc, PaymentError) else str(exc))[:200] or "ошибка данных"
        return ("skipped", "ROW_REFUSED", SKIP_TEXT["ROW_REFUSED"].format(reason=text_), name, {"reason": text_})
    except OperationalError as exc:  # a lock timeout / a deadlock victim: the row can be repeated
        db.rollback()
        logger.warning("import: row %s skipped, database busy: %s", item.get("row"), exc.__class__.__name__)
        return ("skipped", "ROW_LOCKED", SKIP_TEXT["ROW_LOCKED"], name, {})
