"""REL-4 (the import × the money handed out): the world of the tests ``test_rel4_*`` - four groups of one centre, ONE student who walks through them by the routes of the product, the file made by hand.

Nothing is written to the database by the tests: the student is enrolled, moved, removed, refunded by the same routes a person uses; the clock is the business clock (LESSONS 212: the days of the world are fixed here)."""
from datetime import datetime, timedelta
from io import BytesIO
from typing import Any, Dict, List, Tuple

import pytest
from openpyxl import Workbook

from src.auth import business_clock as bc
from src.models.auth import StudentGroup
from tests.import_book_cache import same_file
from tests.import_q_helpers import answer_with, empty, preview, put_answer, send, settle
from tests.pg_world import ensure_billing, make_client, make_group, make_student

API = "/api/v1/auth"
NAMES = {"A": "Альфа", "B": "Бета", "C": "Гамма", "D": "Дельта"}


def at(day: int, hour: int, minute: int = 0) -> None:
    """The business clock stands at «``day`` November 2026, ``hour``:``minute``»; every call of it moves one microsecond on (two actions never share a moment)."""
    tick = [0]

    def clock():
        tick[0] += 1
        return datetime(2026, 11, day, hour, minute, tzinfo=bc.BUSINESS_TIMEZONE) + timedelta(microseconds=tick[0])

    bc.set_clock(clock)


@same_file
def book(rows: List[List[Any]]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    wb.create_sheet("Группы").append(["Название группы*", "Класс (1-11)", "Email учителя", "Макс. учеников"])
    sheet = wb.create_sheet("Ученики")
    sheet.append(["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"])
    for row in rows:
        sheet.append(row + [None] * (9 - len(row)))
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def groups_of(w, n: int = 4) -> Dict[str, Any]:
    """«Альфа» (the group of the world) + ``n - 1`` more; no limit of seats, 300 000 a month, lessons Mon / Wed / Fri (LESSONS 137)."""
    a = w.group
    a.name = NAMES["A"]
    out = {"A": a}
    for key in "BCD"[: n - 1]:
        out[key] = make_group(w.db, w.org, w.teacher2, NAMES[key])
    for g in out.values():
        g.max_students = None
        g.schedule = [{"id": f"{g.name}{d}", "dayOfWeek": d, "startTime": "20:00", "endTime": "21:00", "format": "offline"} for d in (1, 3, 5)]
        ensure_billing(w, g, price=300_000)
    w.db.commit()
    return out


def answer_all(w, data: bytes, second: str = "add", decisions: Any = None, rule: Any = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """What a person does with a file: answers every question the preview asks (to the FIRST proposed answer: «this is he»; ``second``: «add» or «skip» for the question of the second group) until nothing is asked; unlike ``settle`` a question that
    stays «required» AFTER its answer does not stop the walk - it is returned, the test looks at it.  Returns ``(decisions, the last preview)``."""
    rule, decisions = rule or answer_with("student", second), decisions if decisions is not None else empty()
    for _ in range(8):
        body = preview(w, data, decisions, "owner")
        decisions["plan_token"] = body["plan_token"]
        moved = False
        for e in [x for x in body["review"] if x["required"]]:
            answer = rule(e)
            have = decisions["answers"].get(str(e["row"]), {})
            if answer and (have.get("key") != e["row_key"] or any(have.get(k) != v for k, v in answer.items())):
                put_answer(decisions, e["row"], key=e["row_key"], **answer)
                moved = True
        if not moved:
            return decisions, body
    raise AssertionError("the answers do not settle")


def pairs_words(items) -> Dict[int, Tuple[str, str]]:
    return {x["row"]: (x["code"], x["message"]) for x in items}


class Walker:
    """One student of the centre who walks through the groups by the routes of the product; ``file`` is the import of rows made for him."""

    def __init__(self, w, n: int = 4, name: Tuple[str, str] = ("Валиева", "Наргиза")):
        self.w = w
        self.g = groups_of(w, n)
        self.ids = {k: g.id for k, g in self.g.items()}
        self.last, self.first = name
        self.s = make_student(w.db, w.org, self.g["A"], self.first, self.last, "R4-1")
        w.db.commit()
        self.sid = self.s.id
        self.c = make_client(w, user=w.owner)
        at(1, 12)
        self.pay("A", 2_000_000)

    def m(self, k: str) -> StudentGroup:
        self.w.db.expire_all()
        return self.w.db.query(StudentGroup).filter_by(student_id=self.sid, group_id=self.ids[k]).one()

    def active(self, k: str) -> bool:
        self.w.db.expire_all()
        m = self.w.db.query(StudentGroup).filter_by(student_id=self.sid, group_id=self.ids[k]).first()
        return bool(m and m.is_active)

    def ok(self, r):
        assert r.status_code < 300, r.text[:400]
        return r.json()

    def pay(self, k: str, n: int):
        return self.ok(self.c.post(f"{API}/org/memberships/{self.m(k).id}/payments", json={"amount": n, "paid_on": "2026-11-01", "method": "cash"}))

    def move(self, x: str, y: str):
        return self.ok(self.c.post(f"{API}/org/groups/{self.ids[y]}/students/{self.sid}", params={"mode": "transfer"}, json={"from_group_id": str(self.ids[x])}))

    def add(self, y: str):
        return self.ok(self.c.post(f"{API}/org/groups/{self.ids[y]}/students/{self.sid}", params={"mode": "add"}, json={}))

    def leave(self, x: str):
        return self.ok(self.c.post(f"{API}/org/groups/{self.ids[x]}/students/{self.sid}/leave", json={}))

    def refund(self, x: str, n: int = 10_000):
        return self.ok(self.c.post(f"{API}/org/memberships/{self.m(x).id}/refunds", json={"amount": n, "method": "cash", "reason": "вернули деньги"}))

    def row(self, k: str) -> List[Any]:
        return [self.last, self.first, 9, None, NAMES[k]]

    def limit(self, k: str, extra: int) -> None:
        """The group has ``extra`` free seats more than it has live students now."""
        g = self.w.db.get(type(self.g[k]), self.ids[k])
        g.max_students = self.w.db.query(StudentGroup).filter_by(group_id=g.id, is_active=True).count() + extra
        self.w.db.commit()

    def file(self, rows: List[List[Any]]):
        """The check (all questions answered) and the write of the SAME file: ``(check, write, decisions)``."""
        data = book(rows)
        decisions, pv = answer_all(self.w, data)
        r = send(self.w, "commit", data, decisions, "owner")
        assert r.status_code == 200 and r.json()["ok"], r.text[:400]
        return pv, r.json(), decisions


@pytest.fixture
def walker(world):
    yield Walker(world)
    bc.set_clock(None)


def same_per_row(pv: Dict[str, Any], cm: Dict[str, Any]) -> None:
    """Law (а): the check is the write, row by row - the number, the code and the words of every skipped row and the counters."""
    assert pairs_words(pv["skipped"]) == pairs_words(cm["skipped"]), (pairs_words(pv["skipped"]), pairs_words(cm["skipped"]))
    for field in ("students_total", "students_new", "students_enrolled", "students_skipped", "students_unchanged", "openings"):
        assert pv["counts"][field] == cm["counts"][field], (field, pv["counts"], cm["counts"])


def nothing_asked(pv: Dict[str, Any]) -> None:
    """Law (б): after the answers nothing is asked and nothing waits."""
    assert [e["row"] for e in pv["review"] if e["required"]] == [] and pv["counts"]["students_pending"] == 0, ([(e["row"], e["result"][:80]) for e in pv["review"] if e["required"]], pv["counts"])
