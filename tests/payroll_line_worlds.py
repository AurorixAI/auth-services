"""Worlds of payroll lines for the pure tests: the compute_line snapshot and the lesson_amounts invariants (TEACHER-PAYROLL A, C1)."""
import random
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List

from src.auth import payroll_engine as pe

IDENT = {
    "membership_id": "m1", "student_id": "s1", "student_name": "Каримова Алия", "display_id": "N13-001",
    "group_id": "g1", "group_name": "Группа А", "lesson_type": "group", "lesson_time": "10:00–11:00",
}
STATES = (pe.COUNTED, pe.COUNTED, pe.COUNTED, pe.EXCUSED_PENDING, pe.EXCUSED_CONFIRMED, pe.UNPAID, pe.UNPAID,
          pe.NOT_IN_GROUP, pe.UNDECIDED, pe.NO_PAY)
MONEY = (pe.COUNTED, pe.EXCUSED_PENDING, pe.UNPAID)


def random_cases(seed: int = 20261201, count: int = 200) -> List[Dict[str, Any]]:
    """Kwargs of ``compute_line`` (without ``identity``): marks of every state, priced / not priced, own divisors, overrides."""
    rnd = random.Random(seed)
    cases = []
    for _ in range(count):
        n = rnd.randint(0, 9)
        priced_world = rnd.random() < 0.7
        marks = []
        for i in range(n):
            state = rnd.choice(STATES)
            divisor = None if state in (pe.NOT_IN_GROUP, pe.EXCUSED_CONFIRMED, pe.UNDECIDED, pe.NO_PAY) else rnd.choice((12, 12, 8, 4, 7))
            if rnd.random() < 0.1:
                divisor = None
            price = rnd.choice((None, 0, 300_000, 450_000, 400_000, 333_333))
            marks.append(pe.Mark(
                date(2026, 10, 1 + i * rnd.randint(1, 3) % 28), f"s{i}", state, divisor, price=price, priced=priced_world,
                price_source="group" if priced_world else None, cover=rnd.choice((None, "money", "writeoff", "unpaid"))))
        cases.append(dict(
            marks=marks,
            source_fee=rnd.choice((None, 0, 450_000, 500_000, 333_333)),
            fee_override=rnd.choice((None, None, None, 0, 600_000)),
            include_unpaid=rnd.random() < 0.4,
            percent=rnd.choice((None, Decimal("50"), Decimal("33.33"), Decimal("62.5"), Decimal("100"), Decimal("0"))),
            pending_excused=rnd.randint(0, 2),
        ))
    return cases


def random_lines(seed: int = 7, count: int = 60) -> List[Dict[str, Any]]:
    """Computed lines of a few groups / types (blocks ``(group_id, lesson_type)``) sharing lesson ids, like students of one lesson."""
    rnd = random.Random(seed)
    lines = []
    lessons = [(date(2026, 10, 1 + 3 * i), f"L{i}") for i in range(8)]
    for k in range(count):
        gid, kind = rnd.choice((("g1", "group"), ("g1", "individual"), ("g2", "group"), ("g3", "pair")))
        percent = {"group": Decimal("50"), "individual": Decimal("60"), "pair": Decimal("33.33")}[kind]
        marks = []
        for day, lid in lessons:
            if rnd.random() < 0.2:
                continue
            state = rnd.choice(STATES)
            divisor = None if state in (pe.NOT_IN_GROUP, pe.EXCUSED_CONFIRMED, pe.UNDECIDED, pe.NO_PAY) else rnd.choice((12, 12, 12, 5))
            marks.append(pe.Mark(day, lid, state, divisor, price=rnd.choice((None, 0, 400_000, 450_000, 333_333)), priced=True, price_source="group"))
        ident = dict(IDENT, membership_id=f"m{k}", student_id=f"s{k}", group_id=gid, lesson_type=kind, group_name=gid, line_key=f"m{k}:{kind}")
        lines.append(pe.compute_line(ident, marks, source_fee=450_000,
                                     fee_override=rnd.choice((None, None, None, 500_000)), include_unpaid=rnd.random() < 0.4, percent=percent))
    return lines
