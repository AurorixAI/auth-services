"""ALGO-77 / Б1.2: the WORLD builder and the READERS of the machine check «a single read equals the row of the centre» (``tests/test_single_read_equals_centre_pg.py``).

Everything goes the way of a person: the routes of the product build the state (adding to a group, a payment, the marks of a lesson, a leaving, a transfer, a pause, a refund, a forgiveness, an archive); nothing is written to the
tables (135).  A WORLD is a centre (a regime, the day of the reading) with a set of CELLS = students in one state each; the cells of a world are built phase by phase (the frozen clock only goes forward).

The day of the story (D = Thursday 12.11.2026): group Б (Tue + Thu 15:00) and group А (Mon + Thu 18:00 [+ Thu 19:00]); a student is in Б from Mon 02.11, paid 600 000 on 03.11, was marked present on 03.11, 05.11, 10.11; on D the
lesson of Б (15:00) is marked, he leaves Б at 17:30 and is added (by hand) or transferred to А at 17:40, the lesson(s) of А are marked; later he comes back to Б and a pause of Б is put over D.  A package = 12 lessons = 600 000 = 50 000 a lesson."""
from __future__ import annotations

import itertools
import random
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from src.auth import money_reconcile
from src.auth import payment_status as ps
from src.auth.payments_service import PaymentService
from src.models.auth import GroupAttendance, MembershipPause, StudentGroup
from tests.money1b_helpers import add, clock_at, fresh_student, set_schedule, slot
from tests.pg_world import ensure_billing, give_group_price, make_group
from tests.test_ledger_freeze_a_pg import D, THU, TUE, TT, paid, stand, student
from tests.test_pay2_api_pg import API, membership, owner, settings_block

DAY = D(2026, 11, 12)                      # D: Thursday, the day of the leaving
PER_LESSON = 50_000                        # 600 000 / 12
A_SLOTS_1 = [slot("a1", 1, "2026-10-01", "18:00", "19:00"), slot("a4", 4, "2026-10-01", "18:00", "19:00")]                                 # А: Mon + Thu 18:00
A_SLOTS_2 = A_SLOTS_1 + [slot("a4b", 4, "2026-10-01", "19:00", "20:00")]                                                                  # А: and a second lesson on Thursday
V_SLOTS = [slot("v3", 3, "2026-10-01", "16:00", "17:00"), slot("v5", 5, "2026-10-01", "16:00", "17:00")]                                  # В (the third group): Wed + Fri 16:00

REGIMES = ("pk", "cm", "pp", "pk2cm", "cm2pk")      # packages · the common month · the personal period · packages at D, the common month today · the common month at D, packages today
LINKS = ("manual", "transfer", "three")
PAUSES = ("none", "before", "covers", "covers_today", "after", "voided", "cut")
MARKS = ("absent", "excused", "excused_ok", "present")     # the mark of Б on D: «не был», an excuse nobody confirmed (both COUNT), «справка подтверждена» (the control: it does NOT count), «был» (a lesson cannot be closed with a student of its roster unmarked: «no mark» is the anchor С3, a world where nobody is marked)
B_STATES = ("active", "left_today", "left_earlier", "arch_group", "arch_student")
A_MONEY = ("none", "paid", "refunded", "forgiven")
COUNTED = ("present", "late", "absent", "excused")


@dataclass(frozen=True)
class Cell:
    """One student in one state."""
    regime: str = "pk"
    link: str = "manual"
    pause: str = "none"
    mark: str = "absent"
    bst: str = "active"
    a2: bool = False               # two lessons of А on D
    a_pause: bool = False          # a pause of А itself on D
    a_money: str = "none"          # money of А before the pause of Б (paid · paid and a part returned · the debt forgiven)
    today: int = 16                # the day of the reading in November (12 · 13 · 16)
    one_day_b: bool = False        # Б is a stay of ONE day (he came on D and left the same day) with a mark
    name: str = ""

    def key(self) -> Tuple[Any, ...]:
        return (self.regime, self.link, self.pause, self.mark, self.bst, self.a2, self.a_pause, self.a_money, self.today, self.one_day_b)

    @property
    def late_pause(self) -> bool:
        """The pause of Б is put AFTER the return (16.11); else it is put on D at 16:00, before the leaving (and the leaving cuts it)."""
        return self.bst == "active"


def valid(c: Cell) -> bool:
    """The states the product can be brought to (a combination it refuses is not a cell)."""
    if c.bst == "active" and (c.today != 16 or c.pause == "cut"):
        return False
    if c.bst == "left_today" and c.today != 12:
        return False
    if c.bst == "left_earlier" and c.today not in (13, 16):
        return False
    if c.bst in ("arch_group", "arch_student") and c.today != 16:
        return False
    if c.regime in ("pk2cm", "cm2pk") and c.today != 16:
        return False
    if c.bst != "active" and c.pause in ("covers", "covers_today"):
        return False                                      # on a closed Б the pause is put before the leaving and is CUT by it: that is «cut»
    if c.mark == "present" and c.pause in ("covers", "covers_today", "cut", "voided"):
        return False                                      # «был» over a pause is forbidden by the product (PauseOverlapsAttended)
    if c.a_pause and c.mark == "present":
        pass
    if c.a_money in ("refunded", "forgiven") and (c.bst != "active" or c.pause == "none"):
        return False                                      # money of А BEFORE the pause of Б needs the pause to come later (the late pause)
    if c.link == "transfer" and c.bst == "left_today" and c.a_money != "none":
        return False
    if c.one_day_b and (c.bst == "active" or c.link != "manual" or c.mark == "excused_ok" or c.a_money != "none" or c.bst == "arch_group"):
        return False
    return True


def all_cells() -> List[Cell]:
    return [c for c in (Cell(*vals) for vals in itertools.product(REGIMES, LINKS, PAUSES, MARKS, B_STATES, (False, True), (False, True), A_MONEY, (12, 13, 16))) if valid(c)]


def pairwise(seed: int = 77, regimes: Sequence[str] = REGIMES) -> List[Cell]:
    """A set of cells that holds EVERY pair of values of every two axes (a greedy cover with a fixed seed): the budget of the time of the machine check."""
    pool = [c for c in all_cells() if c.regime in regimes]
    rng = random.Random(seed)
    rng.shuffle(pool)
    n = len(Cell().key())                                  # ALGO-72 Д2: EVERY axis of the key (the tenth, ``one_day_b``, was never walked with ``range(9)``)
    pair_of = lambda c: {(i, j, c.key()[i], c.key()[j]) for i in range(n) for j in range(i + 1, n)}  # noqa: E731
    need: set = set()
    for c in pool:
        need |= pair_of(c)
    chosen: List[Cell] = []
    covered: set = set()
    while covered != need:
        best, gain = None, 0
        for c in pool[:4000]:
            g = len(pair_of(c) - covered)
            if g > gain:
                best, gain = c, g
        if best is None:                                   # the head of the pool covers no more: look at the rest
            for c in pool[4000:]:
                g = len(pair_of(c) - covered)
                if g > gain:
                    best, gain = c, g
        if best is None:
            break
        chosen.append(best)
        covered |= pair_of(best)
    return chosen


# ============================================================================================================
# the world: the routes of the product
# ============================================================================================================


def pairs_by_regime(seed: int = 77) -> List[Cell]:
    """The packages (where the defect lives) get the pairs of the OTHER axes inside their own regime, the packages that were common month TODAY too; the calendar regimes - the pairs among themselves."""
    return pairwise(seed, ("pk",)) + pairwise(seed, ("pk2cm",)) + pairwise(seed, ("cm", "pp", "cm2pk"))


def regime_block(regime: str) -> Dict[str, Any]:
    if regime == "pk":
        return {"period_mode": "lessons", "lessons_per_payment": 12}
    if regime == "pk2cm":
        return {"period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1, "billing_history": [{"from": "min", "period_mode": "lessons", "lessons_per_payment": 12},
                                                                                                                {"from": "2026-11-14", "period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1}]}
    if regime == "cm2pk":
        return {"period_mode": "lessons", "lessons_per_payment": 12, "billing_history": [{"from": "min", "period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1},
                                                                                          {"from": "2026-11-14", "period_mode": "lessons", "lessons_per_payment": 12}]}
    return {}


@dataclass
class Person:
    cell: Cell
    student: Any
    group_b: Any
    refused: List[str] = field(default_factory=list)       # what the product refused while the state was built: the cell is a different state then (reported, not hidden)
    confirmed: List[int] = field(default_factory=list)       # MONEY-ISSUED Д-2б: the sums of the debts the person CONFIRMED when the product asked (409 ``ISSUED_DEBTS_REQUIRED``) at the late pause
    voided: bool = False       # ALGO-72 Б3-3 (б): the pause of a cell «pause taken off» WAS taken off (the cell reached its state; the debt the product asked to confirm was confirmed, as a person does)


def void_confirmed(w, pause_id):
    """Taking a pause off the way a person does: when the product says the cancellation creates a debt over the money handed out (409 ``ISSUED_DEBTS_REQUIRED``), the person looks at the list and confirms it
    (``confirmDebts``: the list the server named); any other answer is the answer."""
    r = owner(w).post(f"{API}/org/pauses/{pause_id}/void", json={"reason": "ошибка"})
    if r.status_code == 409 and r.json().get("detail", {}).get("code") == "ISSUED_DEBTS_REQUIRED":
        block = r.json()["detail"]["issued"]
        r = owner(w).post(f"{API}/org/pauses/{pause_id}/void", json={"reason": "ошибка", "confirmDebts": [{"membershipId": d["membershipId"], "debt": d["debt"]} for d in block["debts"]]})
    return r


def make_pause_confirmed(w, s, g, first: date, last: date, hhmm: str, confirmed: List[int]):
    """A pause the way a person puts it: when the product says it creates a debt over the money handed out (409 ``ISSUED_DEBTS_REQUIRED``), the person reads the list and confirms it
    (``confirmDebts``: the list the server named); the sum of the window is kept in ``confirmed``.  Any other answer is the answer."""
    r = make_pause(w, s, g, first, last, hhmm)
    if r.status_code == 409 and r.json().get("detail", {}).get("code") == "ISSUED_DEBTS_REQUIRED":
        block = r.json()["detail"]["issued"]
        confirmed.append(int(block["total"]))
        body = {"first_day": first.isoformat(), "last_day": last.isoformat(), "reason": "Болезнь", "confirmDebts": [{"membershipId": d["membershipId"], "debt": d["debt"]} for d in block["debts"]]}
        with clock_at(hhmm):
            r = owner(w).post(f"{API}/org/memberships/{membership(w, s, g).id}/pauses", json=body)
    return r


@dataclass
class World:
    w: Any
    today: date
    a: Any
    b: Any
    bx: Any
    v: Any
    people: List[Person]
    stay_a: List[Any] = field(default_factory=list)


def post(w, url: str, body: Optional[dict] = None, params: Optional[dict] = None, expect: Sequence[int] = (200, 201)):
    r = owner(w).post(f"{API}{url}", json=body if body is not None else {}, params=params)
    return r, r.status_code in expect


def mark_many(w, g, values: Dict[Any, str], day: date, lesson: str, hhmm: str) -> None:
    """The lesson is held and the marks of ``values`` ({student: mark}) are saved at ``hhmm``; a student that is not in ``values`` has NO mark."""
    with clock_at(hhmm):
        r = owner(w).post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": day.isoformat(), "lessonId": lesson})
        assert r.status_code == 200, r.text
        w.db.expire_all()
        row = w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=day.isoformat(), lesson_id=lesson).first()
        r = owner(w).post(f"{API}/org/groups/{g.id}/attendance", json={"lessonDate": day.isoformat(), "lessonId": lesson, "status": "completed",
                                                                        "records": {str(s.id): v for s, v in values.items()}, "expectedVersion": int(row.version or 1),
                                                                        "excuseReasons": {str(s.id): "Болел" for s, v in values.items() if v == "excused"}})
        assert r.status_code == 200, r.text


def make_pause(w, s, g, first: date, last: date, hhmm: str = "16:00"):
    with clock_at(hhmm):
        return owner(w).post(f"{API}/org/memberships/{membership(w, s, g).id}/pauses", json={"first_day": first.isoformat(), "last_day": last.isoformat(), "reason": "Болезнь"})


def confirm_excuse(w, student, g) -> None:
    """The owner confirms the excuse of the student for the lesson of D (the control: a confirmed excuse does not count)."""
    with clock_at("17:10"):
        r = owner(w).get(f"{API}/org/attendance/excuses", params={"status": "pending", "group_id": str(g.id), "date_from": DAY.isoformat(), "date_to": DAY.isoformat(), "limit": 200})
        assert r.status_code == 200, r.text[:200]
        mine = [x for x in r.json()["items"] if str((x.get("student") or {}).get("id") or x.get("student_id")) == str(student.id)]
        assert mine, r.text[:300]
        r = owner(w).post(f"{API}/org/attendance/excuses/{mine[0]['id']}/review", json={"decision": "confirmed", "expected_status": "pending"})
        assert r.status_code == 200, r.text[:200]


PAUSE_DAYS = {"before": (D(2026, 11, 11), D(2026, 11, 11)), "covers": (DAY, D(2026, 11, 13)), "covers_today": (DAY, D(2026, 11, 18)), "after": (D(2026, 11, 17), D(2026, 11, 18)),
              "voided": (DAY, D(2026, 11, 13)), "cut": (DAY, D(2026, 11, 13))}


def build_world(w, fixed_today, cells: Sequence[Cell], *, today: int, regime: str, a_slots=None, unmarked_d: bool = False, a_teacher=None) -> World:
    """The centre of one regime with ``cells`` (every one a student), played to the day ``today``; the product's refusals are kept in ``Person.refused``."""
    b = stand(w, fixed_today, name="Б", price=600_000, **({"period_mode": "lessons", "lessons_per_payment": 12} if regime == "pk" else {}))
    if regime == "pp":
        settings_block(w, billing_anchor=ps.PAYMENT_DATE)
    if regime in ("pk2cm", "cm2pk"):
        settings_block(w, **regime_block(regime))
    bx = make_group(w.db, w.org, w.teacher, "Б-архив")
    give_group_price(w.db, bx, 600_000)
    set_schedule(w, TT, bx)
    ensure_billing(w, bx, price=None)
    a = make_group(w.db, w.org, a_teacher or w.teacher, "А")
    give_group_price(w.db, a, 600_000)
    set_schedule(w, a_slots or (A_SLOTS_2 if any(c.a2 for c in cells) else A_SLOTS_1), a)
    ensure_billing(w, a, price=None)
    v = make_group(w.db, w.org, w.teacher, "В")
    give_group_price(w.db, v, 600_000)
    set_schedule(w, V_SLOTS, v)
    ensure_billing(w, v, price=None)
    world = World(w=w, today=D(2026, 11, today), a=a, b=b, bx=bx, v=v, people=[])
    # ---- phase 0: 02.11 - 10.11 (a student of Б, paid, present three times)
    for i, c in enumerate(cells):
        g = bx if c.bst == "arch_group" else b
        if c.one_day_b:                                          # a stay of ONE day: he comes on D (below), so he is in no group yet
            fixed_today(D(2026, 11, 2))
            s = fresh_student(w, f"Ученик{i:02d}")
        else:
            s = student(w, fixed_today, g, f"Ученик{i:02d}", D(2026, 11, 2))
        world.people.append(Person(c, s, g))
        if c.link == "three":
            add(w, s, group=v, mode="add", at="09:30")
    for p in world.people:
        if not p.cell.one_day_b:
            paid(w, fixed_today, p.student, p.group_b, 600_000, D(2026, 11, 3))
    for day, lesson in ((D(2026, 11, 3), TUE), (D(2026, 11, 5), THU), (D(2026, 11, 10), TUE)):
        fixed_today(day)
        for g in (b, bx):
            mine = {p.student: "present" for p in world.people if p.group_b is g and not p.cell.one_day_b}
            if mine:
                mark_many(w, g, mine, day, lesson, "17:00")
    # ---- phase D (12.11)
    fixed_today(DAY)
    for p in world.people:
        if p.cell.one_day_b:
            add(w, p.student, group=p.group_b, mode="add", at="09:00")
    for g in (b, bx):
        values = {p.student: ("excused" if p.cell.mark == "excused_ok" else p.cell.mark) for p in world.people if p.group_b is g}
        if values and not unmarked_d:
            mark_many(w, g, values, DAY, THU, "17:00")
            for p in world.people:
                if p.group_b is g and p.cell.mark == "excused_ok":
                    confirm_excuse(w, p.student, g)
    for p in world.people:
        c = p.cell
        if not c.late_pause and c.pause != "none":                                      # put on D at 16:00 (before the leaving), the leaving cuts it
            first, last = PAUSE_DAYS[c.pause]
            r = make_pause(w, p.student, p.group_b, first, last)
            if r.status_code != 201:
                p.refused.append(f"pause {r.status_code} {r.text[:80]}")
            elif c.pause == "voided":
                r = void_confirmed(w, r.json()["pause"]["id"])
                p.voided = r.status_code == 200
                if r.status_code != 200:
                    p.refused.append(f"void {r.status_code}")
    if unmarked_d:                                                  # nobody marked the lesson of Б: the owner says «Урока не было» (the product does not let a package student leave while it waits for a mark)
        from tests.waiting_lessons import resolve

        with clock_at("17:20"):
            for g in (b, bx):
                resolve(w, g)
    for p in world.people:
        c = p.cell
        with clock_at("17:30"):
            if c.link != "transfer":
                item = {"membership_id": str(membership(w, p.student, p.group_b).id), "action": "keep"}
                if c.bst == "arch_group":                                                        # a group with an advance in it cannot be archived (OPEN_BALANCES): the advance goes back to the student at the leaving
                    item = {**item, "action": "refund", "method": "cash", "reason": "ушёл из группы"}
                r = owner(w).post(f"{API}/org/groups/{p.group_b.id}/students/{p.student.id}/leave", json={"settle": [item]})
                if r.status_code != 200:
                    p.refused.append(f"leave {r.status_code} {r.text[:80]}")
        with clock_at("17:40"):
            if c.link == "transfer":
                from tests.money1b_helpers import transfer
                try:
                    with clock_at("17:40"):
                        transfer(w, p.student, a)
                except AssertionError as exc:
                    p.refused.append(f"transfer {str(exc)[:80]}")
            else:
                add(w, p.student, group=a, mode="add", at="17:40", expect=200)
    for slot_id, hhmm in (("a4", "19:30"), ("a4b", "20:30")):
        if slot_id == "a4b" and not any(p.cell.a2 for p in world.people):
            continue                                                # the second lesson of Thursday is held only in a world where it is the story (every student of the roster must be marked)
        mark_many(w, a, {p.student: ("absent" if p.cell.a_pause else "present") for p in world.people}, DAY, slot_id, hhmm)
    for p in world.people:
        c = p.cell
        if c.a_pause:
            r = make_pause(w, p.student, a, DAY, DAY, "21:00")
            if r.status_code != 201:
                p.refused.append(f"a-pause {r.status_code} {r.text[:80]}")
        if c.a_money != "none":
            m_a = membership(w, p.student, a)
            with clock_at("21:30"):
                r = owner(w).post(f"{API}/org/memberships/{m_a.id}/payments", json={"amount": 50_000 if c.a_money == "refunded" else 600_000, "paid_on": DAY.isoformat(), "method": "cash"})
                if r.status_code != 201:
                    p.refused.append(f"a-pay {r.status_code} {r.text[:80]}")
                elif c.a_money == "refunded":
                    r = owner(w).post(f"{API}/org/memberships/{m_a.id}/refunds", json={"amount": 50_000, "method": "cash", "reason": "вернули"})
                    if r.status_code != 201:
                        p.refused.append(f"a-refund {r.status_code} {r.text[:80]}")
    # ---- after D
    if today >= 13:
        fixed_today(D(2026, 11, 13) if today == 13 else D(2026, 11, 16))
    if today == 16:
        for p in world.people:
            c = p.cell
            if c.bst == "active":
                add(w, p.student, group=p.group_b, mode="add", at="10:00")
                if c.pause != "none":
                    first, last = PAUSE_DAYS[c.pause]
                    r = make_pause_confirmed(w, p.student, p.group_b, first, last, "10:30", p.confirmed)
                    made = r.status_code == 201
                    if not made:
                        p.refused.append(f"late-pause {r.status_code} {r.text[:100]}")
                    elif c.pause == "voided":
                        r = void_confirmed(w, r.json()["pause"]["id"])
                        p.voided = r.status_code == 200
                        if r.status_code != 200:
                            p.refused.append(f"void {r.status_code} {r.text[:80]}")
                    if made and not c.a_pause and not c.a2 and c.regime in ("pk", "pk2cm") and c.a_money == "refunded" and c.pause in ("covers", "covers_today", "voided", "cut"):
                        # hand count (MONEY-ISSUED Д-2б, step 0): the pause of Б over D takes the lesson of D off Б and it falls on А (one day is counted once); А had paid 50 000 and given 50 000 back
                        # while the lesson stood in Б, so А: free 0 -> -50 000, the judge of 12.11 allows 0 of the 50 000 returned: the window is min(50 000; 50 000) = 50 000, ONE confirmation
                        assert p.confirmed == [50_000], f"{c.key()}: the pause over D after the refund of А must ask to confirm exactly one debt of 50 000, asked {p.confirmed}"
                    assert all(x == 50_000 for x in p.confirmed), f"{c.key()}: a confirmed debt other than the hand 50 000: {p.confirmed}"
            elif c.bst == "arch_student":
                with clock_at("11:00"):
                    r = owner(w).post(f"{API}/org/students/{p.student.id}/archive", json={})
                    if r.status_code != 200:
                        p.refused.append(f"archive-student {r.status_code} {r.text[:80]}")
        if any(p.cell.bst == "arch_group" for p in world.people):
            with clock_at("11:30"):
                r = owner(w).post(f"{API}/org/groups/{bx.id}/archive", json={"missedLessonsAction": "cancel", "reason": "Закрыта"})
                if r.status_code != 200:
                    for p in world.people:
                        if p.cell.bst == "arch_group":
                            p.refused.append(f"archive-group {r.status_code} {r.text[:120]}")
    fixed_today(world.today)
    w.db.expire_all()
    return world


# ============================================================================================================
# the signature of an account and the readers
# ============================================================================================================


def sig(entry) -> Dict[str, Any]:
    """What the screens and the money rules read of an account (the fields of Б1.2 and В7)."""
    l = entry.ledger
    out: Dict[str, Any] = dict(
        debt=l.debt, advance=l.advance, charged=l.charged, refundable=l.refundable,
        left=l.lessons.left if l.lessons is not None else None, lessons_unpaid=l.lessons.unpaid if l.lessons is not None else None,
        paid_until=l.status.paid_until, flags=tuple(sorted(l.flags)),
        segs=tuple((s.kind, s.period_start, s.amount, s.money, s.forgiven, len(s.days)) for s in l.segments),
        counted_days=tuple((c.day, c.lesson_id) for c in l.counted),
    )
    return out


def limits(entry, today: date) -> Dict[str, Any]:
    """The refund limit on several dates and the outflows above the limit (В7: ``refund_limit``, ``outflows_over_limit``)."""
    out: Dict[str, Any] = {}
    for tag, d in (("rl_D", DAY), ("rl_D1", DAY + timedelta(days=1)), ("rl_today", today)):
        out[tag] = bl.refund_limit(entry.inp, d).amount
    out["over"] = tuple(o.over for o in bl.outflows_over_limit(entry.inp))
    return out


def loader_of(svc: PaymentService, org: str, today: date, **kw) -> ls.LedgerLoader:
    return ls.LedgerLoader(svc.db, str(org), today, **kw)


def centre_entries(svc, org, today, **kw) -> Dict[Any, Any]:
    loader = loader_of(svc, org, today, **kw)
    return {e.membership.id: e for e in loader.run(loader.select(scope="all"))}


ROW_FIELDS = (("unpaid", "debt"), ("advance", "advance"), ("lessons_unpaid", "lessons_unpaid"), ("lessons_left", "left"))


def row_sig(row: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(debt=row["unpaid"], advance=row["advance"])
    if row.get("lessons_total") is not None:            # a package account only (the other modes carry no lessons)
        out["left"] = row["lessons_left"]
        out["lessons_unpaid"] = row["lessons_unpaid"]
    pu = row.get("paid_until")
    out["paid_until"] = date.fromisoformat(pu) if pu else None
    return out


# ============================================================================================================
# the readers: each answers ``{membership id: {field: value}}`` for the fields it carries; the reference is the row of the centre
# ============================================================================================================


@dataclass
class Ctx:
    world: World
    svc: PaymentService
    org: str
    today: date
    ref: Dict[Any, Any]                       # membership id -> the entry of the centre (the reference)
    ref_sig: Dict[Any, Dict[str, Any]]
    monkeypatch: Any

    @property
    def w(self):
        return self.world.w

    @property
    def mids(self) -> List[Any]:
        return list(self.ref)


def full_sig(entry, today: date) -> Dict[str, Any]:
    return {**sig(entry), **limits(entry, today)}


def single_of(x: Ctx, m, **kw):
    (e,) = loader_of(x.svc, x.org, x.today, **kw).run([m])
    return e


def http_get(x: Ctx, url: str, **params):
    x.w.db.expire_all()
    r = owner(x.w).get(f"{API}{url}", params=params)
    assert r.status_code == 200, (url, r.status_code, r.text[:200])
    return r.json()


def rows_of(page: Dict[str, Any]) -> Dict[Any, Dict[str, Any]]:
    from uuid import UUID

    return {UUID(r["membership_id"]): row_sig(r) for r in (page["items"] if isinstance(page, dict) else page)}


def r_single(x: Ctx):
    """The ONE participation loaded alone (the window of a payment, the record of a payment (``before``), the forgiveness, the refund, the statement, the reports by a selection of payments: every one of them is ``run([m])``)."""
    return {m: full_sig(single_of(x, m), x.today) for m in x.mids}


def r_window_pay(x: Ctx):
    out = {}
    for m in x.mids:
        due = http_get(x, f"/org/memberships/{m}/payments/preview")["due"]
        out[m] = {"debt": due["unpaid"], "advance": due["advance"]}
    return out


def r_statement(x: Ctx):
    out = {}
    for m in x.mids:
        s = http_get(x, f"/org/memberships/{m}/statement")["summary"]
        out[m] = {"debt": s["unpaid"], "advance": s["advance"], "charged": s["charged"], "paid_until": date.fromisoformat(s["paid_until"]) if s.get("paid_until") else None}
    return out


def _dry(x: Ctx, url: str, body: dict):
    x.w.db.expire_all()
    r = owner(x.w).post(f"{API}{url}", params={"dry_run": "true"}, json=body)
    return r


def r_forgive_window(x: Ctx):
    """The window of a forgiveness sends the number of the ROW of the list (the centre): the server must take it (ALGO-82 sends ``expected_debt``)."""
    out = {}
    for m in x.mids:
        want = x.ref_sig[m]["debt"]
        if want > 0:
            r = _dry(x, f"/org/memberships/{m}/writeoffs", {"all": True, "reason": "проверка окна", "expected_debt": want})
            if r.status_code not in (200, 201):
                out[m] = {"forgive_window": f"{r.status_code} {(r.json().get('detail') or {}).get('code') if r.headers.get('content-type', '').startswith('application/json') else ''}"}
    return out


def r_refund_window(x: Ctx):
    """The window of a refund sends the number of the row (the centre): the whole «можно вернуть» of the window must go through."""
    out = {}
    for m in x.mids:
        want = x.ref_sig[m]["refundable"]          # ALGO-72 В2: the window reads and sends ``refundable`` (the floor of a pause makes it less than ``advance`` for a student on a pause of the first day of a period)
        if want > 0:
            r = _dry(x, f"/org/memberships/{m}/refunds", {"amount": x.ref_sig[m]["refundable"], "method": "cash", "reason": "проверка окна", "expected_refundable": want})
            if r.status_code not in (200, 201):
                out[m] = {"refund_window": f"{r.status_code} {(r.json().get('detail') or {}).get('code') if r.headers.get('content-type', '').startswith('application/json') else ''}"}
    return out


def r_card(x: Ctx):
    out = {}
    seen = set()
    for p in x.world.people:
        if p.student.id in seen:
            continue
        seen.add(p.student.id)
        out.update(rows_of(http_get(x, f"/org/students/{p.student.id}/memberships")))
    return {m: v for m, v in out.items() if m in x.ref}


def r_group_tab(x: Ctx):
    out: Dict[Any, Dict[str, Any]] = {}
    for g in (x.world.a, x.world.b, x.world.bx, x.world.v):
        out.update(rows_of(http_get(x, "/org/payments/status", bucket="all", group_id=str(g.id), limit=500)))
    return {m: v for m, v in out.items() if m in x.ref}


def r_all_light(x: Ctx):
    """The tab «Все» (the light path: the ledger only for the participations of the page) by pages of three."""
    out: Dict[Any, Dict[str, Any]] = {}
    total = http_get(x, "/org/payments/status", bucket="all", limit=1)["total"]
    for offset in range(0, total, 3):
        out.update(rows_of(http_get(x, "/org/payments/status", bucket="all", limit=3, offset=offset)))
    return {m: v for m, v in out.items() if m in x.ref}


def r_all_light_group(x: Ctx):
    out: Dict[Any, Dict[str, Any]] = {}
    for g in (x.world.a, x.world.b):
        total = http_get(x, "/org/payments/status", bucket="all", group_id=str(g.id), limit=1)["total"]
        for offset in range(0, total, 4):
            out.update(rows_of(http_get(x, "/org/payments/status", bucket="all", group_id=str(g.id), limit=4, offset=offset)))
    return {m: v for m, v in out.items() if m in x.ref}


def r_all_light_search(x: Ctx):
    out: Dict[Any, Dict[str, Any]] = {}
    for p in x.world.people:
        out.update(rows_of(http_get(x, "/org/payments/status", bucket="all", search=p.student.first_name, limit=50)))
    return {m: v for m, v in out.items() if m in x.ref}


def r_all_full(x: Ctx):
    from src.auth import payments_service as pservice

    with x.monkeypatch.context() as mp:
        mp.setattr(pservice, "LIGHT_STATUS_PAGE", False, raising=False)
        return {m: v for m, v in rows_of(http_get(x, "/org/payments/status", bucket="all", limit=500)).items() if m in x.ref}


def r_chunks(size: int, reverse: bool):
    def read(x: Ctx):
        ids = sorted(x.mids, key=str)
        if reverse:
            ids.reverse()
        loader = loader_of(x.svc, x.org, x.today)                  # ONE loader for all the chunks, as the night reconciliation, the recalculation and the day off do
        out = {}
        for start in range(0, len(ids), size):
            for e in loader.run(ids[start:start + size]):
                out[e.membership.id] = full_sig(e, x.today)
        return out
    return read


def r_group_run(x: Ctx):
    """The participations of ONE group (``recalc_issued``, ``days_off``, ``payroll_estimate``, a tab of a group, the reports of a group)."""
    out = {}
    for g in (x.world.a, x.world.b, x.world.bx, x.world.v):
        loader = loader_of(x.svc, x.org, x.today)
        for e in loader.run(loader.select(group_id=g.id, scope="all")):
            out[e.membership.id] = full_sig(e, x.today)
    return out


def r_tracked_run(x: Ctx):
    """The window «Изменить способ оплаты?» (``regime_preview``: ``scope="tracked"`` of the whole centre) and every list of the open participations."""
    loader = loader_of(x.svc, x.org, x.today)
    return {e.membership.id: full_sig(e, x.today) for e in loader.run(loader.select(scope="tracked"))}


def r_reconcile(x: Ctx):
    """The night reconciliation (the real function, chunks of two): the coverage it keeps for the next night."""
    snap: List[Any] = []
    with x.monkeypatch.context() as mp:
        mp.setattr(money_reconcile, "LOADER_CHUNK", 2)
        money_reconcile.reconcile_org(x.w.db, x.org, x.today, snapshots=snap)
    x.w.db.rollback()
    return {mid: {"coverage": (through, lessons, paid)} for mid, through, lessons, paid in snap}


def r_leave_window(x: Ctx):
    """The windows of a leaving and of a transfer read the account of the memberships that are being closed (``closing``) - alone, where the centre reads the whole student."""
    out = {}
    for m, e in x.ref.items():
        if not e.membership.is_active:
            continue
        loader_all = loader_of(x.svc, x.org, x.today, closing={m})
        want = {r.membership.id: r for r in loader_all.run(loader_all.select(student_id=e.student.id, scope="all"))}[m]
        got = single_of(x, m, closing={m})
        diff = {k: v for k, v in full_sig(got, x.today).items() if full_sig(want, x.today)[k] != v}
        if diff:
            out[m] = {"closing": tuple(sorted(diff))}
    return out


def r_payroll_cover(x: Ctx):
    """The coverage of a lesson for the payroll «по оплаченным» (``lesson_coverage``): the lessons of a participation read alone, against the whole centre."""
    first, last = D(2026, 11, 1), x.today
    whole = x.svc.lesson_coverage(x.org, list(x.mids), first, last)
    out: Dict[Any, Dict[str, Any]] = {}
    for m in x.mids:
        alone = x.svc.lesson_coverage(x.org, [m], first, last)
        got = {k[1:]: (v.paid, v.cover_source) for k, v in alone.items() if k[0] == m}
        want = {k[1:]: (v.paid, v.cover_source) for k, v in whole.items() if k[0] == m}
        if got != want:
            out[m] = {"payroll_cover": tuple(sorted(set(got.items()) ^ set(want.items()), key=str)[:3])}
    return out


def coverage_ref(x: Ctx, m):
    from src.auth.money_reconcile import coverage_of

    return coverage_of(x.ref[m].ledger)


READERS: Dict[str, Callable[[Ctx], Dict[Any, Dict[str, Any]]]] = {
    "одиночный расчёт (окно оплаты, запись, прощение, возврат, отчёты по выборке)": r_single,
    "окно оплаты (HTTP)": r_window_pay,
    "выписка (HTTP)": r_statement,
    "окно прощения с числом строки списка (HTTP)": r_forgive_window,
    "окно возврата с числом строки списка (HTTP)": r_refund_window,
    "карточка ученика (HTTP)": r_card,
    "вкладка группы (HTTP)": r_group_tab,
    "«Все», лёгкий путь, страницы по 3 (HTTP)": r_all_light,
    "«Все» с фильтром группы (HTTP)": r_all_light_group,
    "«Все» с поиском по имени (HTTP)": r_all_light_search,
    "«Все», полный путь (HTTP)": r_all_full,
    "порции по 1, вперёд (сверка, пересчёт, выходные, эффекты)": r_chunks(1, False),
    "порции по 1, назад": r_chunks(1, True),
    "порции по 2, вперёд": r_chunks(2, False),
    "порции по 2, назад": r_chunks(2, True),
    "порции по 150": r_chunks(150, False),
    "участия одной группы (пересчёт выданных, выходной, оценка зарплаты)": r_group_run,
    "открытые участия центра (окно смены способа оплаты)": r_tracked_run,
    "ночная сверка (настоящая, порции по 2)": r_reconcile,
    "окна ухода и перевода (участие закрывается)": r_leave_window,
    "покрытие зарплаты «по оплаченным»": r_payroll_cover,
}


# ============================================================================================================
# the comparison and the oracle that does not go through the loader
# ============================================================================================================


SPECIAL = ("forgive_window", "refund_window", "closing", "payroll_cover")


@dataclass(frozen=True)
class Violation:
    reader: str
    label: str
    field: str
    want: Any
    got: Any


def label_of(world: World, mid) -> str:
    for p in world.people:
        for g in (world.a, world.b, world.bx, world.v):
            if membership_id_of(world, p, g) == mid:
                return f"{p.student.first_name}/{g.name}:{p.cell.key()}"
    return str(mid)


def membership_id_of(world: World, person: Person, group):
    row = world.w.db.query(StudentGroup.id).filter_by(student_id=person.student.id, group_id=group.id).first()
    return row[0] if row else None


def compare(x: Ctx, name: str, got: Dict[Any, Dict[str, Any]]) -> List[Violation]:
    found: List[Violation] = []
    for mid, g in got.items():
        for k, v in g.items():
            if k in SPECIAL:
                found.append(Violation(name, label_of(x.world, mid), k, "ok", v))
            elif k == "coverage":
                want = coverage_ref(x, mid)
                if want != v:
                    found.append(Violation(name, label_of(x.world, mid), k, want, v))
            elif k in x.ref_sig[mid] and x.ref_sig[mid][k] != v:
                found.append(Violation(name, label_of(x.world, mid), k, x.ref_sig[mid][k], v))
    return found


def raw_marks(w, group, student) -> Dict[date, str]:
    """The marks of the student of ONE group straight from the table (not through the loader)."""
    out: Dict[date, str] = {}
    for row in w.db.query(GroupAttendance).filter_by(group_id=group.id):
        if row.status == "completed" and isinstance(row.records, dict) and str(student.id) in row.records:
            out.setdefault(date.fromisoformat(row.lesson_date), []).append(row.records[str(student.id)])      # type: ignore[arg-type]
    return out  # type: ignore[return-value]


def raw_pause_days(w, group, student) -> set:
    mid = membership_id_of_raw(w, group, student)
    days = set()
    for p in w.db.query(MembershipPause).filter_by(membership_id=mid, voided_at=None):
        days |= {p.first_day + timedelta(days=i) for i in range((p.last_day - p.first_day).days + 1)}
    return days


def membership_id_of_raw(w, group, student):
    return w.db.query(StudentGroup.id).filter_by(student_id=student.id, group_id=group.id).scalar()


def raw_lessons(w, group, student, skip: set, not_counted: set = frozenset()) -> Dict[date, int]:
    """The lessons that COUNT for the student of one group (a mark of present / late / absent / an excuse nobody confirmed: no excuse is confirmed in these worlds) on days that are not days of his live pauses of THAT group."""
    out: Dict[date, int] = {}
    for day, marks in raw_marks(w, group, student).items():
        n = sum(1 for m in marks if m in COUNTED)
        if n and day not in skip and day not in not_counted:
            out[day] = n
    return out


def oracle(world: World, ref_sig: Dict[Any, Dict[str, Any]], ref: Optional[Dict[Any, Any]] = None) -> List[Violation]:
    """Packages only; the expectation is made from the RAW facts (the marks and the pauses of the tables, the story of the cell), not from the loader:
    (и1) the lesson of day D that is counted is charged by exactly ONE participation of the family: by Б when Б holds D (a counted mark of Б on a day that is not a day of its live pause), else by А;
    (и2) a pause of Б never raises the charge of Б: Б charges exactly the counted lessons that are not on its pause days, 50 000 each (a package of 12 for 600 000)."""
    w = world.w
    found: List[Violation] = []
    for p in world.people:
        c = p.cell
        if c.regime not in ("pk", "pk2cm") or c.one_day_b:          # ALGO-72 Д2: the world «packages at D, the common month today» too - the lesson of D is charged once and a pause never raises the charge in it as well
            continue
        b_skip = raw_pause_days(w, p.group_b, p.student)
        b_lessons = raw_lessons(w, p.group_b, p.student, b_skip, {DAY} if c.mark == "excused_ok" else frozenset())
        a_skip = raw_pause_days(w, world.a, p.student)
        a_lessons = raw_lessons(w, world.a, p.student, a_skip)
        b_holds = DAY in b_lessons
        a_count = sum(n for d, n in a_lessons.items() if not (d == DAY and b_holds))
        for group, mine, want in ((p.group_b, "B", PER_LESSON * sum(b_lessons.values())), (world.a, "A", PER_LESSON * a_count)):
            mid = membership_id_of_raw(w, group, p.student)
            got = ref_sig[mid]["charged"] if mid in ref_sig else None
            if c.regime == "pk2cm" and ref is not None and mid in ref:
                got = sum(seg.amount for seg in ref[mid].ledger.segments if seg.kind == "package")          # the world «packages at D, the common month today»: the PACKAGE part of the account is the one the raw lessons make (the month part is the common month's)
            if got is not None and got != want:
                found.append(Violation(f"эталон: строка центра против сырых фактов ({mine})", f"{p.student.first_name}:{c.key()}", "charged", want, got))
    return found


def allowed_refusals(c: Cell) -> set:
    """ALGO-72 Д2: the refusals of the product the BUILDING of a cell may meet, by the cell itself (anything else turns the cell into another state without a word): the return of the 50 000 of А that the account does not hold
    (``a_money == "refunded"``: ``a-refund 422 REFUND_EXCEEDS_ADVANCE``) and the archive of a student who has a lesson that waits for its mark (``bst == "arch_student"``: ``archive-student 409 LESSON_NOT_MARKED``)."""
    return (({"a-refund 422 REFUND_EXCEEDS_ADVANCE"} if c.a_money == "refunded" else set()) | ({"archive-student 409 LESSON_NOT_MARKED"} if c.bst == "arch_student" else set())
)          # the refusal of taking the pause off is NOT allowed any more: the builder confirms the debt (``void_confirmed``) - a cell that did not reach its state is counted (``voided``)


def refusal_kind(text: str) -> str:
    import re

    head = text.split(" ", 2)
    code = re.search(r'"code":"(\w+)"', text)
    return " ".join(x for x in (head[0], head[1] if len(head) > 1 else "", code.group(1) if code else "") if x)


def unexpected_refusals(world: "World") -> List[str]:
    """What the product refused while the state was built and the cell does not allow: the list must be EMPTY (a refused step is a cell that silently became «without a pause» / «without the money of А»)."""
    return [f"{p.cell.key()}: {r}" for p in world.people for r in p.refused if refusal_kind(r) not in allowed_refusals(p.cell)]
