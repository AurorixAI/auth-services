"""Excel import by the rules of the interface (LOGIC-B O9, SPEC 1 "O9" and 4.7).

The legacy ``import_service.preview / commit`` wrote groups and students straight into the tables (no seat limit, archived groups accepted, any
role as a teacher, no audit, status "new").  This module plans and writes the same workbook through the SAME service methods the interface uses:

* a new group = ``AuthService.create_group`` (audit ``created`` with ``source: "import"``); a student is enrolled by
  ``AuthService.add_student_to_group(mode="transfer")`` (seat limit under the group lock, archived group refused, membership period, ``status = active``,
  ``display_id``).  A new student is created without commit and enrolled in the same transaction: a refusal rolls the row back, no orphan stays;
* row by row, one transaction each; a second run changes nothing (existing groups / students are recognised);
* blocking errors (structure and teachers) refuse the whole file: a wrong class, an empty name, an unknown group, ``TEACHER_NOT_FOUND`` /
  ``TEACHER_NOT_TEACHER`` / ``TEACHER_INACTIVE``, ``max_students`` outside 1..100;
* refusals by STATE skip the row with a code in ``skipped``: ``GROUP_FULL``, ``GROUP_ARCHIVED``, ``LESSON_IN_PROGRESS``, ``IN_OTHER_GROUP``, ``STUDENT_ARCHIVED``,
  ``HOMONYM_NO_PHONE``, ``HOMONYM_PHONE_MISSING``, ``DUPLICATE_IN_FILE``, ``DUPLICATE_OTHER_GROUP`` (information: ``ALREADY_IN_GROUP``); every skipped row carries a ``kind`` and a short ``reason`` for the screen;
* one key of a phone (``phone_key``) and one key of a name (``match_key`` for a group and a person) for every match; the lines of the group level (no price, seats differ, groups made bare) and the one line of the openings that are not read;
* one import per centre at a time (advisory lock): a parallel one gets 409 ``IMPORT_IN_PROGRESS``.
"""
from __future__ import annotations

import logging
import re
from datetime import date
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from sqlalchemy import func, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from . import import_service as legacy
from .models import Group, GroupAudit, OrganizationMember, Student, StudentGroup, User
from .lesson_teachers import can_lead
from .ops_rules import ERROR_CATALOGUE, conflict
from .ops_schemas import (
    CreatedGroup,
    ImportCommitResponseB,
    ImportCountsB,
    ImportIssueB,
    ImportPreviewResponseB,
    ImportSkipped,
)

logger = logging.getLogger(__name__)

ROLE_RU = {"owner": "владелец", "admin": "администратор", "teacher": "преподаватель"}
SKIP_TEXT = {
    "GROUP_ARCHIVED": "Группа «{group}» в архиве. Верните её из архива или выберите другую",
    "IN_OTHER_GROUP": "Ученик уже есть в центре и состоит в группе «{other}». Перевод выполните вручную — при переводе переносятся оплаты",
    "STUDENT_ARCHIVED": "Ученик в архиве. Верните его из архива в карточке",
    "HOMONYM_NO_PHONE": "В центре уже есть ученик с таким ФИО без телефона. Если это тёзка, добавьте вручную",
    "HOMONYM_PHONE_MISSING": "В центре уже есть ученик с таким ФИО без телефона. Если это он — добавьте телефон в его карточке и загрузите файл снова; если тёзка — добавьте вручную",
    "DUPLICATE_IN_FILE": "Строка повторяется в файле",
    "DUPLICATE_OTHER_GROUP": "Ученик уже указан в строке {row} (группа «{group}»). В файле — одна строка на ученика",
    "ALREADY_IN_GROUP": "Уже в этой группе",
    "GROUP_FULL": "В группе «{group}» нет мест: лимит {limit}, занято {taken}",
    "ROW_ERROR": "Строку не удалось обработать: {reason}",
    "DUPLICATE_ACTIVE_GROUP": "В центре несколько активных групп с названием «{name}». Переименуйте одну из них или отправьте лишнюю в архив.",
    "LESSON_IN_PROGRESS": "В группе «{group}» идёт урок — загрузите файл после урока.",
    "ROW_LOCKED": "Группа или ученик заняты другой операцией. Загрузите файл ещё раз — уже добавленные строки пропустятся",
    "ROW_REFUSED": "{reason}",      # 15.2: the refusal of a rule of the enrolment, in its own words (a fault of the row is ROW_ERROR)
    "SECOND_GROUP_DECLINED": "Ученик уже ходит в «{other}» — вы решили не добавлять его в «{group}»",
}
# 12.11: the short reason of a skipped row for the line «{group} — {reason} · N» of the screen (no student, no group of the row in it)
REASON_TEXT = {
    "GROUP_ARCHIVED": "группа в архиве",
    "IN_OTHER_GROUP": "ученик уже состоит в группе «{other}»; перевод выполните вручную — при переводе переносятся оплаты",
    "STUDENT_ARCHIVED": "ученик в архиве, верните его из архива в карточке",
    "HOMONYM_NO_PHONE": "в файле нет телефона, а в центре есть ученик с таким ФИО",
    "HOMONYM_PHONE_MISSING": "в центре есть ученик с таким ФИО без телефона",
    "DUPLICATE_IN_FILE": "строка повторяется в файле",
    "DUPLICATE_OTHER_GROUP": "ученик уже указан в файле в другой группе",
    "ALREADY_IN_GROUP": "уже в этой группе",
    "GROUP_FULL": "нет мест (лимит {limit}, занято {taken})",
    "ROW_ERROR": "сбой при обработке, загрузите файл ещё раз — уже добавленные ученики пропустятся",
    "LESSON_IN_PROGRESS": "идёт урок, загрузите файл после урока",
    "ROW_LOCKED": "группа или ученик заняты другой операцией, загрузите файл ещё раз",
    "ROW_REFUSED": "{reason}",
    "SECOND_GROUP_DECLINED": "вы решили не добавлять: уже ходит в «{other}»",
}
# the lines of the write that stop it for the questions (SPEC 16.8 / 20.4); the code is the ``code`` of the one issue of the answer
QUESTION_ISSUE_TEXT = {
    "QUESTIONS_PENDING": "Ответьте на все вопросы по файлу — ничего не записано",
    "QUESTIONS_CHANGED": "Данные в центре изменились — ответьте ещё раз",
}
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

    @property
    def has_errors(self) -> bool:
        return any(i.level == "error" for i in self.issues)

    def err(self, sheet: str, row: int, field: Optional[str], msg: str, code: Optional[str] = None) -> None:
        self.issues.append(ImportIssueB(sheet=sheet, row=row, field=field, level="error", message=msg, code=code))

    def warn(self, sheet: str, row: int, field: Optional[str], msg: str, code: Optional[str] = None) -> None:
        self.issues.append(ImportIssueB(sheet=sheet, row=row, field=field, level="warning", message=msg, code=code))

    def skip(self, row: int, code: str, message: str, student: str, group: str, **ctx: Any) -> None:
        self.skipped.append(skipped_row(row, code, message, student, group, **ctx))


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


def match_key(name: Optional[str]) -> str:
    """ONE key of a group name for the sheets and the centre (sample: ``regime_preview.name_key``): no-break space is a space, the edges are cut,
    inner runs of spaces are one, ``casefold``, «ё» is «е».  Both sides of every match (the sheet of groups, the student rows, the groups of the centre) go through it."""
    return " ".join((name or "").replace("\u00a0", " ").split()).casefold().replace("ё", "е")


def _groups_by_key(db: Session, org_id: Any) -> Tuple[Dict[str, Group], set]:
    """The groups of the centre by ``match_key(name)`` (keyed in Python, ONE query); when two groups share a key the active, then the older one wins.
    The second value: the keys carried by MORE THAN ONE ACTIVE group (the file cannot say which one it means)."""
    out: Dict[str, Group] = {}
    active_seen: set = set()
    ambiguous: set = set()
    rows = db.query(Group).filter(Group.org_id == org_id).order_by((Group.status != "active"), Group.created_at, Group.id).all()
    for group in rows:
        key = match_key(group.name)
        out.setdefault(key, group)
        if group.status == "active":
            if key in active_seen:
                ambiguous.add(key)
            active_seen.add(key)
    return out, ambiguous


def phone_key(raw: Optional[str]) -> Optional[str]:
    """ONE key of a phone for the students of the centre and the rows of the file (12.1): only the digits; 12 digits from 998 -> the last 9; 10 digits from 8 or 0 -> the last 9;
    9 digits as they are; 11 digits from 7 or 8 -> the last 10; otherwise all the digits.  No digits («-», «нет») = no phone (``None``).  Equal keys = one phone; «one is the end of the other» is NOT a rule (not transitive).
    (``demo_requests.normalise_phone`` answers another question - «is it a number we can call, in the +998 form» - and is left alone: its tests pin its words.)"""
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if not digits:
        return None
    if len(digits) == 12 and digits.startswith("998"):
        return digits[-9:]
    if len(digits) == 10 and digits[0] in "08":      # 15.3: «0 90 123 45 67» (a national form with the trunk 0) is the same number as «8 90 …»
        return digits[-9:]
    if len(digits) == 11 and digits[0] in "78":
        return digits[-10:]
    return digits


_PHONE_SEPARATORS = re.compile(r"[,;/\r\n]+")
MAX_NAME_LEN, MAX_GROUP_NAME_LEN, MAX_PHONE_LEN = 100, 200, 30      # the columns of ``students`` / ``groups``: a longer value must stop at the CHECK of the file, not at the write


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


def fio_key(last: Optional[str], first: Optional[str]) -> Tuple[str, str]:
    """The key of a name of a person: the same normaliser as of a group name (spaces, ``casefold``, «ё» is «е»)."""
    return match_key(last), match_key(first)


def _students_by_fio(db: Session, org_id: Any) -> Dict[Tuple[str, str], List[Student]]:
    """The students of the centre by ``fio_key`` (ONE query, keyed in Python: no SQL ``lower``)."""
    out: Dict[Tuple[str, str], List[Student]] = {}
    for student in db.query(Student).filter(Student.org_id == org_id).order_by(Student.created_at, Student.id).all():
        out.setdefault(fio_key(student.last_name, student.first_name), []).append(student)
    return out


OPENINGS_IGNORED_TEXT = {      # the name of the screen is the title of the openings page of the front (``OPENINGS_TITLE``, lib/openings.ts:429)
    "no_right": "Оплата и долг из файла не будут записаны: у вас нет права на деньги. Их может внести владелец или администратор с доступом к деньгам — в карточках учеников "
                "или в таблице «Остатки на начало». Повторная загрузка файла их не запишет.",
    "closed": "Оплата и долг из файла не будут записаны: учёт уже запущен, их вносит только владелец — в карточках учеников или в таблице «Остатки на начало». "
              "Повторная загрузка файла их не запишет.",
}


def build_plan(org_id: Any, parsed: "legacy.ParsedWorkbook", db: Session, *, money: bool = True, opening_closed: bool = False) -> _Plan:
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
            plan.err(legacy.SHEET_GROUPS, r.row, "Название", SKIP_TEXT["DUPLICATE_ACTIVE_GROUP"].format(name=name), "GROUP_NAME_AMBIGUOUS")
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
            "row": r.row, "name": name, "class_level": class_level, "teacher_id": teacher_id, "teacher_email": email,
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
            plan.err(legacy.SHEET_STUDENTS, r.row, "Группа", SKIP_TEXT["DUPLICATE_ACTIVE_GROUP"].format(name=group_name.strip()), "GROUP_NAME_AMBIGUOUS")
            continue
        in_db = org_groups.get(gk)
        if gk not in known_names and in_db is None:
            plan.err(legacy.SHEET_STUDENTS, r.row, "Группа", f"Группа '{group_name}' не найдена во вкладке «Группы» и не существует.")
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

    # ---- students: what happens to each row (state refusals)
    people = _students_by_fio(db, org_id)
    planned_seats: Dict[str, int] = {}
    first_rows: Dict[Tuple[Tuple[str, str], Optional[str]], Tuple[int, str]] = {}
    first_group_name: Dict[int, str] = {}
    pending: List[Tuple[Dict[str, Any], Optional[Student], Optional[Student], str]] = []
    for item in rows:
        full = f"{item['last']} {item['first']}"
        pk = phone_key(item["phone"])
        fio = fio_key(item["last"], item["first"])
        dedup = (fio, pk)
        if dedup in first_rows:
            first_row, first_group = first_rows[dedup]
            if first_group == item["key"]:
                plan.skip(item["row"], "DUPLICATE_IN_FILE", SKIP_TEXT["DUPLICATE_IN_FILE"], full, item["group_name"])
            else:
                plan.skip(item["row"], "DUPLICATE_OTHER_GROUP", SKIP_TEXT["DUPLICATE_OTHER_GROUP"].format(row=first_row, group=first_group_name[first_row]), full, item["group_name"])
            plan.counts.students_skipped += 1
            continue
        first_rows[dedup] = (item["row"], item["key"])
        first_group_name[item["row"]] = item["group_name"].strip()
        matches = people.get(fio, [])
        found: Optional[Student] = None
        proxy: Optional[Student] = None      # 12.2: the one namesake who may be this very person (no phone on one side): decided by his group below
        proxy_code = ""
        if pk is not None:
            found = next((s for s in matches if phone_key(s.student_phone) == pk), None)
            if found is None:
                bare = [s for s in matches if phone_key(s.student_phone) is None]
                if len(bare) == 1:
                    proxy, proxy_code = bare[0], "HOMONYM_PHONE_MISSING"
                elif bare:
                    plan.skip(item["row"], "HOMONYM_PHONE_MISSING", SKIP_TEXT["HOMONYM_PHONE_MISSING"], full, item["group_name"])
                    plan.counts.students_skipped += 1
                    continue
        else:
            found = next((s for s in matches if phone_key(s.student_phone) is None), None)
            if found is None and matches:
                if len(matches) == 1:
                    proxy, proxy_code = matches[0], "HOMONYM_NO_PHONE"
                else:
                    plan.skip(item["row"], "HOMONYM_NO_PHONE", SKIP_TEXT["HOMONYM_NO_PHONE"], full, item["group_name"])
                    plan.counts.students_skipped += 1
                    continue
        pending.append((item, found, proxy, proxy_code))
    live = _live_groups_of(db, org_id, [s.id for _i, f, p, _c in pending for s in (f, p) if s is not None])
    from .service import AuthService

    file_group_ids: set = set()
    for item, _found, _proxy, _code in pending:
        target = group_by_key.get(item["key"])
        known = target["group"] if target else org_groups.get(item["key"])
        if known is not None:
            file_group_ids.add(known.id)
    occupancy = _occupancy(db, list(file_group_ids))
    busy_groups = AuthService(db).open_lesson_group_ids(org_id, list(file_group_ids))      # ONE query for every group of the file: a lesson is open there now
    added_to: Dict[Any, Group] = {}      # the EXISTING groups this file adds somebody to (the warnings of the group level)
    for item, found, proxy, proxy_code in pending:
        full = f"{item['last']} {item['first']}"
        target = group_by_key.get(item["key"])
        group = target["group"] if target else org_groups.get(item["key"])
        name = group.name if group is not None else item["group_name"]
        if group is not None and group.status != "active":
            plan.skip(item["row"], "GROUP_ARCHIVED", SKIP_TEXT["GROUP_ARCHIVED"].format(group=name), full, name)
            plan.counts.students_skipped += 1
            if found is not None:
                plan.counts.students_existing += 1
            continue
        if found is None and proxy is not None:      # 12.2: the group says whether the namesake is he
            groups_now = live.get(proxy.id, [])
            if group is not None and any(g.id == group.id for g in groups_now):
                plan.skip(item["row"], "ALREADY_IN_GROUP", SKIP_TEXT["ALREADY_IN_GROUP"], full, name)
                plan.counts.students_unchanged += 1
                plan.counts.students_existing += 1
            elif groups_now:
                plan.skip(item["row"], "IN_OTHER_GROUP", SKIP_TEXT["IN_OTHER_GROUP"].format(other=groups_now[0].name), full, name, other=groups_now[0].name)
                plan.counts.students_skipped += 1
                plan.counts.students_existing += 1
            else:
                plan.skip(item["row"], proxy_code, SKIP_TEXT[proxy_code], full, name)
                plan.counts.students_skipped += 1
            continue
        if found is not None:
            plan.counts.students_existing += 1
            if found.status == "archived":
                plan.skip(item["row"], "STUDENT_ARCHIVED", SKIP_TEXT["STUDENT_ARCHIVED"], full, name)
                plan.counts.students_skipped += 1
                continue
            groups_now = live.get(found.id, [])
            if group is not None and any(g.id == group.id for g in groups_now):
                plan.skip(item["row"], "ALREADY_IN_GROUP", SKIP_TEXT["ALREADY_IN_GROUP"], full, name)
                plan.counts.students_unchanged += 1
                continue
            if groups_now:
                plan.skip(item["row"], "IN_OTHER_GROUP", SKIP_TEXT["IN_OTHER_GROUP"].format(other=groups_now[0].name), full, name, other=groups_now[0].name)
                plan.counts.students_skipped += 1
                continue
        if group is not None and group.id in busy_groups:      # the roster is frozen while a lesson is open: the row is not written (after the refusals above, which name the real reason)
            plan.skip(item["row"], "LESSON_IN_PROGRESS", SKIP_TEXT["LESSON_IN_PROGRESS"].format(group=name), full, name)
            plan.counts.students_skipped += 1
            continue
        # an existing group has its own limit and ``max_students is None`` = no limit (as ``add_student_to_group``, service.py:2854); the file's "max" only applies to a group the file creates
        limit = group.max_students if group is not None else (target["max"] if target else 30)
        taken = 0
        if limit is not None:
            taken = (occupancy.get(group.id, 0) if group is not None else 0) + planned_seats.get(item["key"], 0)
        if limit is not None and taken >= limit:
            plan.skip(item["row"], "GROUP_FULL", SKIP_TEXT["GROUP_FULL"].format(group=name, limit=limit, taken=taken), full, name, limit=limit, taken=taken)
            plan.counts.students_skipped += 1
            continue
        planned_seats[item["key"]] = planned_seats.get(item["key"], 0) + 1
        if group is not None:
            added_to[group.id] = group
        plan.counts.students_enrolled += 1
        if found is None:
            plan.counts.students_new += 1
            if item["opening"] is not None:
                plan.counts.openings += 1
        elif item["opening"] is not None:
            plan.warn(legacy.SHEET_STUDENTS, item["row"], "Остаток", "В файле у него указаны оплата или долг — для уже существующего ученика они не запишутся. Внесите в его карточке")
            item = {**item, "opening": None}
        plan.students.append({**item, "existing": found, "group_id": group.id if group is not None else None})
    _group_warnings(db, plan, added_to, group_by_key)
    created = [g["name"] for g in plan.groups if g["action"] != "existing"]
    if created:      # 12.6: a group the file creates has neither a price nor a schedule: the owner is told once
        names = ", ".join(f"«{n}»" for n in created)
        text_ = (f"Группа {names} создаётся без цены и расписания. Задайте их в карточке группы" if len(created) == 1
                 else f"Группы {names} создаются без цены и расписания. Задайте их в карточках групп") + " — оплата не считается, пока цена не задана"
        plan.warn(legacy.SHEET_GROUPS, 0, "Название", text_, "GROUPS_CREATED_BARE")
    plan.skipped.sort(key=lambda s: s.row)
    return plan


def _group_warnings(db: Session, plan: _Plan, added_to: Dict[Any, Group], group_by_key: Dict[str, Dict[str, Any]]) -> None:
    """9.4: ONE warning per EXISTING group this file adds somebody to (the groups the file creates have their own line).  The prices of all these groups are read by ONE call of
    ``pricing.load_books`` (two copies of the rule «a group has no price» exist already: ``money_effects.teacher_share_text`` and ``openings_service`` ``NO_PRICE``; this is the one that reads in bulk)."""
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


def preview(org_id: Any, data: bytes, db: Session, *, money: bool = True, opening_closed: bool = False) -> ImportPreviewResponseB:
    parsed = legacy.parse_workbook(data)
    if parsed.fatal:
        return _fatal(parsed)
    plan = build_plan(org_id, parsed, db, money=money, opening_closed=opening_closed)
    return ImportPreviewResponseB(
        ok=not plan.has_errors,
        counts=plan.counts,
        issues=plan.issues,
        skipped=plan.skipped,
        groups_preview=[
            {"name": g["name"], "class_level": g["class_level"], "teacher_email": g["teacher_email"], "action": g["action"]} for g in plan.groups[:50]
        ],
        students_preview=[
            {"name": f"{s['last']} {s['first']}", "class_level": s["class_level"], "phone": s["phone"], "group": s["group_name"],
             "action": "existing" if s["existing"] is not None else "create"} for s in plan.students[:50]
        ],
    )


@contextmanager
def _org_lock(db: Session, org_id: Any):
    """One import per centre at a time: a session-level advisory lock on a DEDICATED connection (the row transactions of the session
    commit and may change connection)."""
    conn = db.get_bind().connect()
    key = text("SELECT hashtextextended(:k, 0)")
    try:
        lock_id = conn.execute(key, {"k": f"import:{org_id}"}).scalar()
        if not conn.execute(text("SELECT pg_try_advisory_lock(:i)"), {"i": lock_id}).scalar():
            raise conflict("IMPORT_IN_PROGRESS", ERROR_CATALOGUE["IMPORT_IN_PROGRESS"][1])
        try:
            yield
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:i)"), {"i": lock_id})
    finally:
        conn.close()


def commit(org_id: Any, creator_id: Any, data: bytes, db: Session, *, money: bool = True, opening_closed: bool = False) -> ImportCommitResponseB:
    from .service import AuthService

    parsed = legacy.parse_workbook(data)
    if parsed.fatal:
        return ImportCommitResponseB(ok=False, counts=ImportCountsB(),
                                     issues=[ImportIssueB(sheet="-", row=0, level="error", message=parsed.fatal)])
    with _org_lock(db, org_id):
        plan = build_plan(org_id, parsed, db, money=money, opening_closed=opening_closed)
        if plan.has_errors:
            return ImportCommitResponseB(ok=False, counts=plan.counts, issues=plan.issues, skipped=plan.skipped)
        create_keys = {g["key"] for g in plan.groups if g["action"] != "existing"}
        for item in plan.students:      # before ANY write: a row without a group is a fault of the plan, the file stops whole
            if item["group_id"] is None and item["key"] not in create_keys:
                logger.error("import: row %s has no group in the plan (key %r)", item.get("row"), item["key"])
                return ImportCommitResponseB(
                    ok=False, counts=ImportCountsB(),
                    issues=[ImportIssueB(sheet="-", row=0, level="error",
                                         message=f"Импорт не выполнен: не удалось определить группу для строки {item['row']}. Загрузите файл снова.")],
                )
        svc = AuthService(db)
        svc._billing_cache = {}      # 9.7 / 12.9: the first lesson of a group and the accounting start are read ONCE for the whole file, as in a bulk adding (``add_students_to_group``); taken off in ``finally``.
        # Accepted risk (as in the bulk adding): a lesson cancelled or a schedule changed WHILE this long import runs is not seen by it until it ends.
        try:
            return _write(db, svc, plan, org_id, creator_id)
        finally:
            svc._billing_cache = None


def _write(db: Session, svc, plan: _Plan, org_id: Any, creator_id: Any) -> ImportCommitResponseB:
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
    result.students_new = result.students_enrolled = result.students_skipped = result.students_unchanged = result.openings = result.students_failed = 0
    skipped: List[ImportSkipped] = list(plan.skipped)
    for item in plan.students:
        try:
            outcome = _enrol(db, svc, org_id, creator_id, item, item["group_id"] or group_ids[item["key"]])
        except Exception as exc:  # noqa: BLE001 - one bad row must not end the file with a 500
            db.rollback()
            logger.exception("import: row %s failed", item.get("row"))
            outcome = ("skipped", "ROW_ERROR", SKIP_TEXT["ROW_ERROR"].format(reason="внутренняя ошибка"), item["group_name"], {})
        full = f"{item['last']} {item['first']}"
        if outcome[0] == "enrolled":
            result.students_enrolled += 1
            if item["existing"] is None:
                result.students_new += 1
                if item.get("opening") is not None:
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
    # the planned skips (DUPLICATE_IN_FILE, HOMONYM, ...) are counted by the plan
    result.students_skipped += sum(1 for s in plan.skipped if s.code not in ("ALREADY_IN_GROUP",))
    result.students_unchanged += sum(1 for s in plan.skipped if s.code == "ALREADY_IN_GROUP")
    skipped.sort(key=lambda s: s.row)
    return ImportCommitResponseB(ok=True, counts=result, issues=plan.issues, skipped=skipped, created_groups=created)


def _enrol(db: Session, svc, org_id: Any, creator_id: Any, item: Dict[str, Any], group_id: UUID) -> Tuple[str, ...]:
    """One student row in one transaction: ``("enrolled",)`` or ``("skipped", code, message, group_name, ctx)`` (``ctx``: the numbers / names the short reason of the screen needs)."""
    from .ops_rules import GroupArchivedForEnrolment, GroupFull, LessonInProgressForRoster, OpsError, StudentArchivedForEnrolment
    from .payments_service import PaymentError

    group = db.query(Group).filter(Group.id == group_id).first()
    name = group.name if group else item["group_name"]
    student = item["existing"]
    try:
        if student is not None:
            student = db.query(Student).filter(Student.id == student.id).with_for_update().first()
            if student.status == "archived":
                db.rollback()
                return ("skipped", "STUDENT_ARCHIVED", SKIP_TEXT["STUDENT_ARCHIVED"], name, {})
            now_groups = _live_groups_of(db, org_id, [student.id]).get(student.id, [])
            if any(g.id == group_id for g in now_groups):
                db.rollback()
                return ("skipped", "ALREADY_IN_GROUP", SKIP_TEXT["ALREADY_IN_GROUP"], name, {})
            if now_groups:
                other = now_groups[0].name
                db.rollback()
                return ("skipped", "IN_OTHER_GROUP", SKIP_TEXT["IN_OTHER_GROUP"].format(other=other), name, {"other": other})
        else:
            student = Student(
                org_id=org_id, first_name=item["first"], last_name=item["last"], class_level=item["class_level"],
                student_phone=item["phone"], comment=item["comment"] or None, status="new", created_by=creator_id,
            )
            db.add(student)
            db.flush()
        # LOGIC-A (owner decision 1): the opening balance of a NEW student goes INTO the enrolment (same transaction, same commit): when A refuses it the
        # whole row is rolled back, the student does not stay behind without the balance he was imported with
        opening = None
        if item["existing"] is None and item.get("opening") is not None:
            from .payments_schemas import OpeningIn

            paid_until, debt_amount, debt_on = item["opening"]
            opening = OpeningIn(paid_until=paid_until, debt_amount=debt_amount, debt_on=debt_on)
        svc.add_student_to_group(str(org_id), str(group_id), str(student.id), mode="transfer", actor_id=str(creator_id),
                                 opening_balance=opening, opening_source="import", money_right=False)       # an import never transfers: a transfer carries paid days (rule 123)
        db.commit()
        return ("enrolled",)
    except GroupArchivedForEnrolment:
        db.rollback()
        return ("skipped", "GROUP_ARCHIVED", SKIP_TEXT["GROUP_ARCHIVED"].format(group=name), name, {})
    except GroupFull as full:     # DM-043: by the type of the refusal, never by a word of its message
        db.rollback()
        limit, taken = full.limit, full.taken      # the refusal of the group always carries both numbers (service.py: ``GroupFull(group.max_students, active_count)``)
        return ("skipped", "GROUP_FULL", SKIP_TEXT["GROUP_FULL"].format(group=name, limit=limit, taken=taken), name, {"limit": limit, "taken": taken})
    except StudentArchivedForEnrolment:
        db.rollback()
        return ("skipped", "STUDENT_ARCHIVED", SKIP_TEXT["STUDENT_ARCHIVED"], name, {})
    except LessonInProgressForRoster:      # a lesson was opened between the plan and the row: the same code and words as the plan's
        db.rollback()
        return ("skipped", "LESSON_IN_PROGRESS", SKIP_TEXT["LESSON_IN_PROGRESS"].format(group=name), name, {})
    except OpsError as exc:      # the student joined another group between the check above and the enrolment: his transfer is money (and an import names no source), an import does not make it - the row's line, never the file's end
        db.rollback()
        if exc.code not in ("MONEY_RIGHT_REQUIRED", "TRANSFER_SOURCE_REQUIRED"):
            raise
        other = next(iter(_live_groups_of(db, org_id, [student.id]).get(student.id, [])), None)
        other_name = other.name if other else "другой"
        return ("skipped", "IN_OTHER_GROUP", SKIP_TEXT["IN_OTHER_GROUP"].format(other=other_name), name, {"other": other_name})
    except (ValueError, PaymentError) as exc:      # 15.2: a rule said no (a refusal of the enrolment, an opening out of its range): the row's line in its own words, NOT a fault; only an unknown exception is ROW_ERROR (``_write``)
        db.rollback()
        text_ = (exc.message if isinstance(exc, PaymentError) else str(exc))[:200] or "ошибка данных"
        return ("skipped", "ROW_REFUSED", SKIP_TEXT["ROW_REFUSED"].format(reason=text_), name, {"reason": text_})
    except OperationalError as exc:  # a lock timeout / a deadlock victim: the row can be repeated
        db.rollback()
        logger.warning("import: row %s skipped, database busy: %s", item.get("row"), exc.__class__.__name__)
        return ("skipped", "ROW_LOCKED", SKIP_TEXT["ROW_LOCKED"], name, {})
