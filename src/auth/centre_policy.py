"""LESSON-RULES С0: the rules of a centre - ONE mechanism of the settings a centre chooses for itself (the owner's decision 26.11: «гибкая система, которая поддержит разные решения»).

Every rule is a typed key (``KEYS``): the values it may take, its default, its words.  A key is stored in the settings of the centre (``organizations.settings["policy"]``)
as VERSIONS ``[{"from": "min" | "YYYY-MM-DD" | "YYYY-MM", "value": ..., "at": utc}]`` - the history and the «acts from a month» are one way, not two (the same shape as
``recalc_history`` / ``billing_history``).  A key may have NO default (``default=None``: «не выбрано»): the code reads ``None`` and decides what that means.  Every rule is read in the code
in ONE place - through ``CentrePolicy`` - never as a constant beside the code.  A write takes the row of the organisation ``FOR UPDATE`` and merges the ``policy`` block only (a parallel
write of the payment settings and of the rules of the lessons loses neither), and every change goes to the journal of the centre (``org_money_audit``, ``details.section = "lessons"``:
who, when, «было → стало»); the page of the payment settings does not show these lines, the page of the lessons does.

A key «by months» (``by_month``: PAYROLL-MONTH B1, the basis of the payroll) acts from the 1st day of a month: the FIRST choice (nothing chosen yet) acts for ALL the time (``from = "min"``), a
change acts from the 1st day of the NEXT month (Asia/Tashkent); a second change in the same month replaces the version that has not started yet (the one with the same ``from``), and a waiting version is withdrawn only by ``cancel_pending`` (a write of the
value in force changes nothing); the journal (``section = "payroll"``) says «было» = the value in force NOW (never the future one); ``CentrePolicy.value(name, on=first of the month)`` reads the month.

Not here: the dates of the money (``centre_cancel_recalc`` lives with the payments), a screen for a key."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Tuple
from uuid import UUID

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from . import business_clock as bc
from src.core import uz_pairs
from .payments_texts import MONTHS_GENITIVE
from src.models.auth import Organization, OrgMoneyAudit, User
from .money_journal_actions import POLICY_CHANGED
from .ops_rules import LESSON_WINDOW_DEFAULT_DAYS, OpsError, conflict, not_found, unprocessable

LESSON_WINDOW_DAYS = "teacher_lesson_window_days"
PAST_CANCEL_NEEDS_CONFIRMATION = "past_cancel_needs_confirmation"
LESSONS_SECTION = "lessons"
PAYROLL_BASIS = "payroll_basis"
PAYROLL_SECTION = "payroll"
BASIS_PAID, BASIS_HELD = "paid", "held"
PAYROLL_PRICE_BASE = "payroll_price_base"
PRICE_BASE_STUDENT, PRICE_BASE_GROUP = "student", "group"      # ALGO-64: what price the percent of the teacher is taken from: the one the student pays | the one of the group


def lesson_counts(basis: str, paid: bool) -> bool:
    """THE rule «засчитано для зарплаты» (the sheet, the estimate of a substitute, the Excel ask it, nobody compares the basis with a string): a lesson of a student who has paid counts in both bases;
    a lesson of a student who has not paid counts only when the centre pays «за все проведённые уроки»."""
    return paid or basis == BASIS_HELD

TEACHER_ACCESS_DAYS = 7           # the days a substitute / a former teacher keeps the access to a group and to his lesson in the journal (NOT the window of the actions: ``access_days``)


@dataclass(frozen=True)
class PolicyKey:
    name: str
    section: str
    default: Any                     # ``None``: the key has no default («не выбрано»)
    allowed: Tuple[Any, ...]
    title: str
    hint: str
    by_month: bool = False           # acts from the 1st day of a month (see the head of the module)
    labels: Tuple[Tuple[Any, str], ...] = ()      # the words of the values that are not numbers / yes-no
    first_correctable: bool = False  # a key by months whose FIRST choice may be corrected at once while nothing is written (the basis of the payroll); a key with a default has no «first choice»: every change acts from the next month

    def words(self, value: Any) -> str:
        if value is None:
            return "не выбрано"
        for stored, text in self.labels:
            if stored == value:
                return text
        if isinstance(value, bool):
            return "да" if value else "нет"
        return str(value)


KEYS: Dict[str, PolicyKey] = {k.name: k for k in (
    PolicyKey(LESSON_WINDOW_DAYS, LESSONS_SECTION, LESSON_WINDOW_DEFAULT_DAYS, (1, 3, 7, 14, 30),
              "Преподаватель сам оформляет прошедший урок в течение",
              "Позже этого срока урок оформляет администратор или владелец. Оформленное задним числом видно в «Замены → История»."),
    PolicyKey(PAST_CANCEL_NEEDS_CONFIRMATION, LESSONS_SECTION, True, (True, False),
              "Отмену прошедшего урока преподавателем или администратором без доступа к деньгам подтверждает владелец или администратор с доступом к деньгам",
              "Пока отмена не подтверждена, перерасчёта ученикам нет."),
    PolicyKey(PAYROLL_BASIS, PAYROLL_SECTION, None, (BASIS_PAID, BASIS_HELD),
              "За что платим преподавателю",
              "Новое правило начнёт действовать со следующего месяца: текущий и закрытые месяцы считаются по прежнему правилу.",
              by_month=True, labels=((BASIS_PAID, "за оплаченные уроки"), (BASIS_HELD, "за все проведённые уроки")), first_correctable=True),
    PolicyKey(PAYROLL_PRICE_BASE, PAYROLL_SECTION, PRICE_BASE_STUDENT, (PRICE_BASE_STUDENT, PRICE_BASE_GROUP),
              "От какой цены считаем зарплату",
              "Любая смена начнёт действовать с 1-го числа следующего месяца: текущий и закрытые месяцы считаются по прежнему правилу.",
              by_month=True, labels=((PRICE_BASE_STUDENT, "от цены ученика"), (PRICE_BASE_GROUP, "от цены группы"))),
)}


def window_days_text(days: int) -> str:
    """«7 дней» / «1 день» / «3 дня»: the number of the window in the words of a refusal."""
    if days % 10 == 1 and days % 100 != 11:
        return f"{days} день"
    if days % 10 in (2, 3, 4) and days % 100 not in (12, 13, 14):
        return f"{days} дня"
    return f"{days} дней"


def _parse_from(value: Any) -> Tuple[int, int, int]:
    """The order key of a version start: ``min`` first, a month = its first day."""
    if value in (None, "min"):
        return (0, 0, 0)
    text = str(value)
    if len(text) == 7:
        text += "-01"
    parsed = date.fromisoformat(text)
    return (parsed.year, parsed.month, parsed.day)


def value_of(versions: Any, key: PolicyKey, on: Optional[date] = None) -> Any:
    """The value of a key from its versions: the last one that started on or before ``on`` (``None`` = the last of all); the default when nothing is stored.
    A stored value the key does not allow (a hand edit) is the default, never an error of a page."""
    chosen = key.default
    if isinstance(versions, list):
        ordered = sorted((v for v in versions if isinstance(v, dict) and "value" in v), key=lambda v: _parse_from(v.get("from")))
        for version in ordered:
            if on is not None and _parse_from(version.get("from")) > (on.year, on.month, on.day):
                break
            chosen = version["value"] if version["value"] in key.allowed or version["value"] is None and key.default is None else chosen
    return chosen


class CentrePolicy:
    """The rules of ONE centre, read once (one query) and asked many times: ``CentrePolicy.of(db, org_id)``."""

    def __init__(self, block: Dict[str, Any]) -> None:
        self.block = block

    @classmethod
    def of(cls, db: Session, org_id: Any) -> "CentrePolicy":
        raw = db.query(Organization.settings).filter(Organization.id == org_id).scalar()
        block = raw.get("policy") if isinstance(raw, dict) else None
        return cls(dict(block) if isinstance(block, dict) else {})

    def value(self, name: str, on: Optional[date] = None) -> Any:
        key = KEYS[name]
        return value_of(self.block.get(name), key, on)

    def month_view(self, name: str, today: date) -> Dict[str, Any]:
        """A key by months as the settings page shows it: the value in force on ``today``, the month it acts from (``None`` = from the beginning), the change that has not started yet."""
        key = KEYS[name]
        versions = self.block.get(name)
        started = [v for v in (versions if isinstance(versions, list) else []) if isinstance(v, dict) and "value" in v and _parse_from(v.get("from")) <= (today.year, today.month, today.day)]
        since = max(started, key=lambda v: _parse_from(v.get("from")), default=None)
        ahead = pending_of(versions, today)
        return {"value": value_of(versions, key, today),
                "since": None if since is None or since.get("from") in (None, "min") else _from_date(since).replace(day=1),
                "pending": None if ahead is None else {"value": ahead["value"], "from": _from_date(ahead)}}

    # the two rules of this pack, in the words the code asks them
    @property
    def lesson_window_days(self) -> int:
        return int(self.value(LESSON_WINDOW_DAYS))

    @property
    def past_cancel_needs_confirmation(self) -> bool:
        return bool(self.value(PAST_CANCEL_NEEDS_CONFIRMATION))

    @property
    def access_days(self) -> int:
        """The days of the ACCESS to a group / a lesson of a substitute and of a former teacher: the window of the actions when it is longer than the old 7, else 7 (a window of 1 or 3 days
        limits the action, never the access: the lesson stays visible)."""
        return max(TEACHER_ACCESS_DAYS, self.lesson_window_days)

    def view(self) -> Dict[str, Any]:
        """The page «Уроки» of the settings: every key with its value, default, the allowed values and its words."""
        return {"items": [{"key": k.name, "value": self.value(k.name), "default": k.default, "allowed": list(k.allowed), "title": k.title, "hint": k.hint, "words": k.words(self.value(k.name))}
                          for k in KEYS.values() if k.section == LESSONS_SECTION],
                "teacher_lesson_window_days": self.lesson_window_days, "past_cancel_needs_confirmation": self.past_cancel_needs_confirmation}


def lesson_window_days(db: Session, org_id: Any) -> int:
    return CentrePolicy.of(db, org_id).lesson_window_days


def next_month_start(today: date) -> date:
    return date(today.year + (today.month == 12), today.month % 12 + 1, 1)


def month_words(first: date) -> str:
    """«декабря 2026» - the month of «с декабря 2026» (the genitive)."""
    return f"{MONTHS_GENITIVE[first.month - 1]} {first.year}"


def pending_of(versions: Any, today: date) -> Optional[Dict[str, Any]]:
    """The version of a key by months that has NOT started yet (its ``from`` is after today), the latest; ``None`` when there is none."""
    if not isinstance(versions, list):
        return None
    ahead = [v for v in versions if isinstance(v, dict) and "value" in v and v.get("from") not in (None, "min") and _parse_from(v.get("from")) > (today.year, today.month, today.day)]
    return max(ahead, key=lambda v: _parse_from(v.get("from"))) if ahead else None


def change_text(title: str, before: str, after: str) -> str:
    """The line of the journal of the rules: «Правило: было → стало» (UZ-С4: ONE function with a twin - the arrow is not a safe joint of the layer, so the line had no Uzbek)."""
    return f"{title}: {before} → {after}"


def _journal(org_id: Any, actor_id: Any, now: Any, key: PolicyKey, before: Any, after: Any, text: str, **extra: Any) -> OrgMoneyAudit:
    return OrgMoneyAudit(org_id=UUID(str(org_id)), actor_id=UUID(str(actor_id)) if actor_id else None, action=POLICY_CHANGED, occurred_at=now, details={
        "section": key.section, "key": key.name, "before": before, "after": after, "text": text, **extra})


def _change_by_month(versions: List[Dict[str, Any]], key: PolicyKey, value: Any, today: date, now: Any, *, nothing_written: bool = False) -> Tuple[List[Dict[str, Any]], Any, Optional[str], Dict[str, Any]]:
    """A write of a key by months: ``(versions, before, text of the journal | None, extra of the journal)``.  ``before`` is the value in force NOW; ``text`` is ``None`` when nothing changes.
    First choice (nothing in force): ONE version from ``min``.  A CORRECTION of the first choice (``nothing_written``: the rule has not been used for anything yet - the owner of the key says so):
    a different value REWRITES the version ``min`` and acts at once, a waiting change goes away (the journal kind ``corrected``).  Else: the pending version (the next month) is replaced,
    or one is added from the 1st day of the next month."""
    current = value_of(versions, key, today)
    if current is None:                                                  # the first choice acts for all the time
        entry = {"from": "min", "value": value, "at": now.isoformat()}
        return [entry], None, change_text(key.title, key.words(None), key.words(value)), {"from": "min", "kind": "first"}
    if nothing_written and value != current:
        entry = {"from": "min", "value": value, "at": now.isoformat()}
        return [entry], current, f"{key.title}: {key.words(current)} → {key.words(value)} (исправлен первый выбор)", {"from": "min", "kind": "corrected"}
    start = next_month_start(today)
    pending = pending_of(versions, today)
    kept = [v for v in versions if v is not pending]
    if pending is not None:
        if value == current:                                             # the value in force again is NOT a withdrawal (that is ``cancel_pending``): nothing changes
            return versions, current, None, {}
        if value == pending["value"]:
            return versions, current, None, {}
    elif value == current:
        return versions, current, None, {}
    entry = {"from": start.isoformat(), "value": value, "at": now.isoformat()}
    kept.append(entry)
    return kept, current, f"{key.title}: {key.words(current)} → {key.words(value)} (с {month_words(start)})", {"from": start.isoformat(), "kind": "replaced" if pending else "change"}


def _from_date(version: Dict[str, Any]) -> date:
    y, m, d = _parse_from(version.get("from"))
    return date(y, m, d)


def is_basis(value: Any) -> bool:
    """Whether ``value`` is a value of the basis of the payroll (``paid`` | ``held``); the schemas ask it, the strings stay here."""
    return value in KEYS[PAYROLL_BASIS].allowed


def check_value(name: str, value: Any) -> None:
    """422 ``POLICY_KEY_UNKNOWN`` / ``POLICY_VALUE_INVALID`` when ``name`` is not a rule or ``value`` is not one the rule allows."""
    key = KEYS.get(name)
    if key is None:
        raise unprocessable("POLICY_KEY_UNKNOWN", "Такого правила нет")
    if value not in key.allowed or isinstance(value, bool) != isinstance(key.allowed[0], bool):
        raise unprocessable("POLICY_VALUE_INVALID", f"Значение правила «{key.title}» не из допустимых: {', '.join(key.words(a) for a in key.allowed)}", key=name)


def cancel_pending(db: Session, org_id: Any, actor_id: Any, name: str, from_month: str) -> bool:
    """Withdraw the waiting version of a key by months that begins in ``from_month`` ("YYYY-MM"); ``True`` and one line of the journal (kind ``cancelled``), or ``False`` when there is no such version
    (it has started already or was withdrawn): nothing is written.  The row of the organisation is locked."""
    key = KEYS[name]
    org = db.query(Organization).filter(Organization.id == org_id).with_for_update().populate_existing().first()
    if org is None:
        raise not_found("ORG_NOT_FOUND", "Организация не найдена")
    block = dict((org.settings or {}).get("policy") or {})
    versions = [dict(v) for v in (block.get(name) or []) if isinstance(v, dict)]
    now, today = bc.utc_now(), bc.business_today()
    pending = pending_of(versions, today)
    if pending is None or _from_date(pending).strftime("%Y-%m") != from_month:
        db.rollback()
        return False
    current = value_of(versions, key, today)
    block[name] = [v for v in versions if v is not pending]
    block["updated_by"], block["updated_at"] = str(actor_id), now.isoformat()
    org.settings = {**(org.settings or {}), "policy": block}
    flag_modified(org, "settings")
    db.add(_journal(org_id, actor_id, now, key, current, current, f"{key.title}: смена на «{key.words(pending['value'])}» с {month_words(_from_date(pending))} отменена, остаётся «{key.words(current)}»", **{
        "from": pending["from"], "kind": "cancelled", "cancelled": pending["value"]}))
    db.commit()
    return True


def update(db: Session, org_id: Any, actor_id: Any, changes: Dict[str, Any], *, nothing_written: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
    """Write the rules the owner changed (an absent key stays).  The row of the organisation is locked; only the ``policy`` block is replaced; one line of the journal per changed key.
    A value the key does not allow is a 422 ``POLICY_VALUE_INVALID``; a key that is not a rule is a 422 ``POLICY_KEY_UNKNOWN``.
    ``nothing_written`` (asked AFTER the row is locked, only for a key by months that is being changed): ``True`` makes the change a correction of the first choice (``_change_by_month``)."""
    for name, value in changes.items():
        check_value(name, value)
    org = db.query(Organization).filter(Organization.id == org_id).with_for_update().populate_existing().first()
    if org is None:
        raise not_found("ORG_NOT_FOUND", "Организация не найдена")
    block = dict((org.settings or {}).get("policy") or {})
    now = bc.utc_now()
    today = bc.business_today()
    audit: List[OrgMoneyAudit] = []
    for name, value in changes.items():
        key = KEYS[name]
        versions = [dict(v) for v in (block.get(name) or []) if isinstance(v, dict)]
        if key.by_month:
            asks = nothing_written is not None and key.first_correctable and value_of(versions, key, today) not in (None, value)      # a key that has no «first choice» never reads it (ALGO-64)
            versions, before, text, extra = _change_by_month(versions, key, value, today, now, nothing_written=asks and nothing_written())
            if text is None:
                continue                                                  # the same value / the same pending change: nothing to write
            block[name] = versions
            audit.append(_journal(org_id, actor_id, now, key, before, value, text, **extra))
            continue
        before = value_of(block.get(name), key)
        if before == value and isinstance(before, bool) == isinstance(value, bool):
            continue
        entry = {"from": today.isoformat(), "value": value, "at": now.isoformat()}
        if versions and versions[-1].get("from") == today.isoformat():
            versions[-1] = entry
        else:
            versions.append(entry)
        block[name] = versions
        audit.append(_journal(org_id, actor_id, now, key, before, value, change_text(key.title, key.words(before), key.words(value))))
    if audit:
        block["updated_by"], block["updated_at"] = str(actor_id), now.isoformat()
        org.settings = {**(org.settings or {}), "policy": block}
        flag_modified(org, "settings")
        for line in audit:
            db.add(line)
    db.commit()
    return CentrePolicy.of(db, org_id).view()


def history(db: Session, org_id: Any, *, limit: int = 50, section: str = LESSONS_SECTION, key: Optional[str] = None) -> Dict[str, Any]:
    """The journal of the rules of one section (the lessons by default), the newest first: who, when, «было → стало»; ``key``: the lines of one rule only."""
    query = db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == org_id, OrgMoneyAudit.action == POLICY_CHANGED, OrgMoneyAudit.details["section"].astext == section)
    if key is not None:
        query = query.filter(OrgMoneyAudit.details["key"].astext == key)
    rows = (query
            .order_by(OrgMoneyAudit.occurred_at.desc(), OrgMoneyAudit.id.desc()).limit(max(1, min(limit, 200))).all())
    names = {u.id: " ".join(p for p in (u.last_name, u.first_name) if p) for u in db.query(User).filter(User.id.in_({r.actor_id for r in rows if r.actor_id}))} if rows else {}
    return {"items": [{"id": str(r.id), "at": r.occurred_at.isoformat() if r.occurred_at else None, "actor_id": str(r.actor_id) if r.actor_id else None, "actor_name": names.get(r.actor_id) or (r.details or {}).get("by"),
                       "key": (r.details or {}).get("key"), "text": (r.details or {}).get("text") or "", "details": uz_pairs.read(r.details or {})} for r in rows]}
