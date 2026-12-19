"""ALGO-77 / Б1.2 + В7: the machine check «a single read of a participation equals the row of the centre».

Written FIRST and red on the head ``b1ec98f`` (the single reads do not see the pauses of the OTHER participations of the student).  The reference is the row of the centre (all the participations of the student in one load); two kinds of
checks do not go through the loader at all: (и1) / (и2) from the raw marks and pauses of the tables (``oracle``), and the anchor cells С1-С21 whose numbers are counted by hand in the comments.
The budget of time: the PAIRS of values of every two axes with a fixed seed (``pairwise``), the full product only over the anchors.  Readers, fields, the builder: ``tests/single_read_world.py``."""
from collections import Counter, defaultdict

import pytest

from src.auth import billing_ledger as bl
from src.auth.payments_service import PaymentService
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.single_read_world import (http_get, A_SLOTS_1, A_SLOTS_2, READERS, Ctx, DAY, Cell, build_world, centre_entries, compare, full_sig, oracle, pairs_by_regime, unexpected_refusals)
from tests.test_ledger_freeze_a_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_pay2_api_pg import fixed_today  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(600)]

CELLS = pairs_by_regime()
WORLDS = defaultdict(list)
for _c in CELLS:
    WORLDS[(_c.regime, _c.today, _c.a2)].append(_c)


def play(w, fixed_today, monkeypatch, cells, regime, today, a_slots=None):
    built = build_world(w, fixed_today, cells, today=today, regime=regime, a_slots=a_slots)
    svc = PaymentService(w.db)
    org = str(w.org.id)
    ref = centre_entries(svc, org, built.today)
    x = Ctx(world=built, svc=svc, org=org, today=built.today, ref=ref, ref_sig={m: full_sig(e, built.today) for m, e in ref.items()}, monkeypatch=monkeypatch)
    return built, x


def check_all(x):
    """Every reader against the centre; the oracle from the raw facts.  Returns ``{reader: [violations]}``."""
    out = {"эталон: строка центра против сырых фактов": oracle(x.world, x.ref_sig, x.ref)}
    for name, read in READERS.items():
        out[name] = compare(x, name, read(x))
    return out


def record(where, found):
    """For the report of a run: ``ALGO77_SUMMARY=<file>`` appends «where TAB reader TAB number of the participations that differ» (a development aid, nothing reads it in a build)."""
    import os

    path = os.environ.get("ALGO77_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as out:
            for reader, items in found.items():
                out.write(f"{where}\t{reader}\t{len({(v.label, v.field) for v in items})}\n")


def report(found):
    rows = [f"{len(v):4d}  {k}" for k, v in found.items() if v]
    sample = [f"      {v[0].label[:90]}: {v[0].field} want {v[0].want} got {v[0].got}" for v in found.values() if v][:6]
    return "\n".join(rows + sample)


def test_the_worlds_hold_enough_cells_of_a_pause_taken_off_so_the_counter_is_not_empty():
    """ALGO-72 Б3-3 (б): the counter «the cell reached its state» of the test below is worth something only while the worlds HOLD such cells: 17 cells of «pause taken off» in 19 worlds (measured), 3 of them with the
    50 000 of А returned - the very cells whose taking-off the product asks to confirm (they used to be excused by an allowed refusal on the whole axis)."""
    cells = [c for v in WORLDS.values() for c in v]
    assert sum(c.pause == "voided" for c in cells) >= 15
    assert sum(c.pause == "voided" and c.a_money == "refunded" for c in cells) >= 3


def key_id(key):
    return f"{key[0]}-d{key[1]}-{'two' if key[2] else 'one'}"


PAIRS_IN_THE_SECOND_FILE = ("cm-d13-one", "cm-d16-one", "pk-d12-one", "pk-d13-two", "pk-d16-one", "pk2cm-d16-one", "pp-d12-one", "pp-d13-two", "pp-d16-one", "pp-d16-two")      # CI-1: 259 s of 511 s of the measured time (19.12)


@pytest.mark.slow
@pytest.mark.parametrize("key", sorted(k for k in WORLDS if key_id(k) not in PAIRS_IN_THE_SECOND_FILE), ids=key_id)
def test_pairs_every_single_read_equals_the_row_of_the_centre(world, fixed_today, monkeypatch, key):
    run_pairs(world, fixed_today, monkeypatch, key)


def run_pairs(world, fixed_today, monkeypatch, key):
    regime, today, _a2 = key
    cells = WORLDS[key]
    built, x = play(world, fixed_today, monkeypatch, cells, regime, today)
    refused = [f"{p.cell.key()}: {r}" for p in built.people for r in p.refused]
    found = check_all(x)
    record(f"pairs {key}", found)
    bad = {k: v for k, v in found.items() if v}
    print(f"\nWORLD {key}: {len(cells)} cells, {len(x.ref)} participations, refused by the product: {len(refused)}")
    for line in refused[:10]:
        print("   refused:", line[:200])
    print(report(found))
    assert not unexpected_refusals(built), f"{key}: the product refused a step that the cell does not allow (the cell is another state):\n" + "\n".join(unexpected_refusals(built))
    wanted = [p for p in built.people if p.cell.pause == "voided" and not any(r.startswith(("pause", "late-pause")) for r in p.refused)]
    reached = sum(1 for p in wanted if p.voided)
    print(f"WORLD {key}: cells of «pause taken off» that reached their state: {reached} of {len(wanted)}")
    assert reached == len(wanted), f"{key}: {len(wanted) - reached} cells of «pause taken off» did not reach their state (the product refused the taking off)"
    assert not bad, f"{key}: single reads differ from the centre:\n{report(found)}"


# ============================================================================================================
# the anchor cells С1-С21 (``artifacts/analysis/money-pay-window-vs-list.md`` §5 and ``.devil.md`` п.8): the numbers are counted BY HAND, the package is 12 lessons = 600 000 = 50 000 a lesson
# ============================================================================================================


def mid_of(x, i, group):
    from tests.single_read_world import membership_id_of_raw

    p = x.world.people[i]
    return membership_id_of_raw(x.w, group, p.student)


def numbers(x, i, group, *fields):
    s = x.ref_sig[mid_of(x, i, group)]
    return tuple(s[f] for f in fields)


class Hand:
    """The numbers counted by hand against the centre of the code: every check is kept (a table «число руками / число кода»), none stops the others."""

    def __init__(self):
        self.rows = []

    def eq(self, label, got, want):
        self.rows.append((label, want, got, got == want))

    def failed(self):
        return [r for r in self.rows if not r[3]]

    def table(self):
        return "\n".join(f"  {'ok ' if ok else 'BAD'} {label}: by hand {want} / the code {got}" for label, want, got, ok in self.rows)


def hand_world_a(x, h):
    """The world of the story (today 16.11, packages, А: Mon + Thu 18:00); the persons are the cells С1, С2, С14, С13, С12.
    С1  (covers, «не был», back in Б): Б counted 03.11, 05.11, 10.11 (12.11 lies in its pause) = 3 lessons -> charged 150 000, the package was paid 600 000 -> advance 450 000.  А: Thu 12.11 18:00 is HIS lesson (Б does not hold the day) -> charged 50 000, unpaid 50 000, 1 lesson.
    С2  (no pause, the control): Б holds 12.11 (a counted «не был») -> 4 lessons = 200 000, advance 400 000; А starts on 13.11 and has no lesson held after it -> 0 / 0.
    С14 (a pause put and cancelled): the same numbers as С2 (the cancel puts the day back to Б).
    С13 (А paid 600 000 on 12.11, the pause of Б over 12.11): А charged 50 000, advance 600 000 - 50 000 = 550 000, refundable 550 000; Б as С1.
    С12 (А paid 50 000 on 12.11 and RETURNED all 50 000 the same day, before the pause; then the pause of Б over 12.11 is put): the refund was judged by the world of its own moment (the lesson of 12.11 was Б's then), so the pause is NOT refused
    (the analysis expected ``PAUSE_BREAKS_REFUND``; the code does not give it, on ``b1ec98f`` and after: the ledger judges an outflow by the day and the moment it was made): А charges 50 000 with no money (paid 50 000 - returned 50 000 = 0) -> debt 50 000, advance 0;
    Б as С1: 150 000 / advance 450 000.
    С7 (the tab of the group А), С8 (a forgiveness with the number of the row), С10 (the payroll «по оплаченным»): below."""
    a, b = x.world.a, x.world.b
    h.eq("С1 А (начислено, долг, уроков не оплачено, аванс)", numbers(x, 0, a, "charged", "debt", "lessons_unpaid", "advance"), (50_000, 50_000, 1, 0))
    h.eq("С1 Б (начислено, долг, аванс)", numbers(x, 0, b, "charged", "debt", "advance"), (150_000, 0, 450_000))
    h.eq("С2 А", numbers(x, 1, a, "charged", "debt", "advance"), (0, 0, 0))
    h.eq("С2 Б", numbers(x, 1, b, "charged", "debt", "advance"), (200_000, 0, 400_000))
    h.eq("С14 А", numbers(x, 2, a, "charged", "debt", "advance"), (0, 0, 0))
    h.eq("С14 Б", numbers(x, 2, b, "charged", "debt", "advance"), (200_000, 0, 400_000))
    h.eq("С13 А (начислено, долг, аванс, можно вернуть)", numbers(x, 3, a, "charged", "debt", "advance", "refundable"), (50_000, 0, 550_000, 550_000))
    h.eq("С13 Б (начислено, аванс)", numbers(x, 3, b, "charged", "advance"), (150_000, 450_000))
    h.eq("С12 пауза Б поставлена (отказа PAUSE_BREAKS_REFUND нет)", x.world.people[4].refused, [])
    h.eq("С12 А (начислено, долг, аванс)", numbers(x, 4, a, "charged", "debt", "advance"), (50_000, 50_000, 0))
    h.eq("С12 Б (начислено, аванс)", numbers(x, 4, b, "charged", "advance"), (150_000, 450_000))
    # ALGO-72 Д2, by hand: А paid 50 000 and returned 50 000 the same day; now А charges the lesson of 12.11 (50 000) and holds no money: the refund of 50 000 stands ABOVE «можно вернуть» (0): 50 000 over;
    # a new refund today: the limit is 0.
    entry = x.ref[mid_of(x, 4, a)]
    h.eq("С12 выдано сверх «можно вернуть» (сум)", sum(o.over for o in bl.outflows_over_limit(entry.inp)), 50_000)
    h.eq("С12 лимит возврата «сегодня» (сум)", bl.refund_limit(entry.inp, x.today).amount, 0)
    cover = x.svc.lesson_coverage(x.org, [mid_of(x, 0, a)], DAY, DAY)
    h.eq("С10 урок А 12.11 для зарплаты «по оплаченным»: оплачен?", [(k[1], v.paid) for k, v in cover.items()], [(DAY, False)])
    row = [r for r in http_get(x, "/org/payments/status", bucket="all", group_id=str(a.id), limit=500)["items"] if r["membership_id"] == str(mid_of(x, 0, a))][0]
    h.eq("С7 вкладка группы А (долг, уроков не оплачено)", (row["unpaid"], row["lessons_unpaid"]), (50_000, 1))
    r = owner_post(x, f"/org/memberships/{mid_of(x, 0, a)}/writeoffs", {"amount": 50_000, "reason": "договорённость", "expected_debt": 50_000})
    h.eq("С8 прощение 50 000 с числом строки списка: код ответа", r.status_code, 201)
    x.w.db.expire_all()
    h.eq("С8 долг А после прощения", numbers_after(x, 0, a), 0)


def owner_post(x, url, body):
    from tests.test_pay2_api_pg import API, owner

    x.w.db.expire_all()
    return owner(x.w).post(f"{API}{url}", json=body)


def numbers_after(x, i, group):
    return centre_entries(x.svc, x.org, x.today)[mid_of(x, i, group)].ledger.debt


def hand_world_b(x, h):
    """С5 (the pause is put at 16:00 on D over 12-13.11, he leaves Б at 17:30 - the pause is cut to 12.11 -, is added to А at 17:40, today 13.11): Б (closed) counts 03.11, 05.11, 10.11 (12.11 is a day of the pause) = 150 000, advance 450 000; А 50 000 unpaid, 1 lesson.
    С21 (the list «Все» with the group А): the row of А is 50 000 on the light path as in the centre."""
    a, b = x.world.a, x.world.b
    h.eq("С5 А (начислено, долг, уроков не оплачено)", numbers(x, 0, a, "charged", "debt", "lessons_unpaid"), (50_000, 50_000, 1))
    h.eq("С5 Б закрыт (начислено, долг, аванс)", numbers(x, 0, b, "charged", "debt", "advance"), (150_000, 0, 450_000))
    page = http_get(x, "/org/payments/status", bucket="all", group_id=str(a.id), limit=500)["items"]
    h.eq("С21 строка А на «Все» с группой А", [r["unpaid"] for r in page if r["membership_id"] == str(mid_of(x, 0, a))], [50_000])


def hand_world_c(x, h):
    """С6 (two lessons of А on Thu 12.11, 18:00 and 19:00, both «был»; the pause of Б over 12.11): А charges 2 lessons = 100 000, unpaid 100 000, 2 lessons."""
    h.eq("С6 А (начислено, долг, уроков не оплачено)", numbers(x, 0, x.world.a, "charged", "debt", "lessons_unpaid"), (100_000, 100_000, 2))


def hand_world_d(x, h):
    """С3 (nobody marked the lesson of Б of 12.11: it is not counted for him): Б 3 lessons = 150 000, advance 450 000 whatever the pause; А charges 12.11: 50 000, 1 lesson - the pause does not matter, the single read agrees."""
    a, b = x.world.a, x.world.b
    h.eq("С3 А (начислено, долг, уроков не оплачено)", numbers(x, 0, a, "charged", "debt", "lessons_unpaid"), (50_000, 50_000, 1))
    h.eq("С3 Б (начислено, аванс)", numbers(x, 0, b, "charged", "advance"), (150_000, 450_000))


def hand_world_e(x, h):
    """С4 (the common month 600 000 from the 1st, Б counts by lessons too): А joined at 17:40 on 12.11; the lessons of А (Mon + Thu 18:00) in November: Mon 2, 9, 16, 23, 30, Thu 5, 12, 19, 26 = 9; hers from the moment of joining:
    Thu 12, Mon 16, Thu 19, Mon 23, Thu 26, Mon 30 = 6 -> 600 000 x 6 / 9 = 400 000 (the pause of Б is not read in this regime: the single read and the centre agree)."""
    h.eq("С4 А (начислено, долг)", numbers(x, 0, x.world.a, "charged", "debt"), (400_000, 400_000))


def hand_world_f(x, h):
    """Д7 (the second road: ``load_marks.skip``).  Б is a stay of ONE day: he came to Б on Thu 12.11 at 09:00, the lesson of 15:00 is marked «не был» (it counts), the pause of Б over 12-13.11 is put at 16:00, he left Б at 17:30 (the pause is cut
    to 12.11) and was added to А at 17:40.  A stay of one day charges its day only by a counted mark that is NOT on a day of the pause of that stay: the mark of 12.11 is on its pause day, so Б charges NOTHING (0 / 0 / 0, no money was paid)
    and does not hold the day: А charges the lesson of 18:00: 50 000, unpaid 50 000, 1 lesson.  The single read of А (the other participation of the student not seen) took the mark of Б for Б's day."""
    a, b = x.world.a, x.world.b
    h.eq("Д7 Б (начислено, долг, аванс)", numbers(x, 0, b, "charged", "debt", "advance"), (0, 0, 0))
    h.eq("Д7 А (начислено, долг, уроков не оплачено)", numbers(x, 0, a, "charged", "debt", "lessons_unpaid"), (50_000, 50_000, 1))


def hand_world_g(x, h):
    """С13 + the transfer А -> В on 16.11 (ALGO-72 Д2): А was paid 600 000 on 12.11 and charges the lesson of 12.11 (the pause of Б covers it): 50 000; the advance 600 000 - 50 000 = 550 000 is what can leave the account: the transfer
    carries 550 000, not 600 000 (the single read of А before ALGO-77 did not see the pause of Б and carried 600 000).  А is closed after it (charged 50 000, advance 0), В gets 550 000 as its advance."""
    a, v = x.world.a, x.world.v
    ledger_a = x.ref[mid_of(x, 0, a)].ledger
    h.eq("С13+перевод А: перенесено, начислено, аванс", (ledger_a.transferred_out, ledger_a.charged, ledger_a.advance), (550_000, 50_000, 0))
    ledger_v = x.ref[mid_of(x, 0, v)].ledger
    h.eq("С13+перевод В: пришло (transferred_in), аванс", (ledger_v.transferred_in, ledger_v.advance), (550_000, 550_000))


def after_transfer_to_v(world):
    """16.11 (the day of the reading): the owner moves the student from А to В - the route of the product."""
    from tests.money1b_helpers import clock_at
    from tests.test_pay2_api_pg import API, owner
    from tests.waiting_lessons import resolve

    with clock_at("12:00"):
        resolve(world.w, world.a)
        r = owner(world.w).post(f"{API}/org/groups/{world.v.id}/students/{world.people[0].student.id}", params={"mode": "transfer"}, json={"from_group_id": str(world.a.id)})        # he is in Б and in А: the source is named
        assert r.status_code == 200, r.text


A, S = A_SLOTS_1, None
ANCHORS = {
    "С1-С2-С7-С8-С10-С12-С13-С14 (packages, today 16.11)": dict(regime="pk", today=16, a_slots=A_SLOTS_1, hand=hand_world_a, cells=[
        Cell("pk", "manual", "covers", "absent", "active"),
        Cell("pk", "manual", "none", "absent", "active"),
        Cell("pk", "manual", "voided", "absent", "active"),
        Cell("pk", "manual", "covers", "absent", "active", a_money="paid"),
        Cell("pk", "manual", "covers", "absent", "active", a_money="refunded")]),
    "С13 + перевод А→В 16.11 (packages)": dict(regime="pk", today=16, a_slots=A_SLOTS_1, hand=hand_world_g, after=after_transfer_to_v, cells=[
        Cell("pk", "manual", "covers", "absent", "active", a_money="paid")]),
    "С5-С21 (packages, today 13.11, the pause is cut by the leaving)": dict(regime="pk", today=13, a_slots=A_SLOTS_1, hand=hand_world_b, cells=[
        Cell("pk", "manual", "cut", "absent", "left_earlier", today=13)]),
    "С6 (two lessons of А on D)": dict(regime="pk", today=16, a_slots=A_SLOTS_2, hand=hand_world_c, cells=[
        Cell("pk", "manual", "covers", "absent", "active", a2=True)]),
    "С3 (nobody marked the lesson of Б on D)": dict(regime="pk", today=16, a_slots=A_SLOTS_1, hand=hand_world_d, unmarked_d=True, cells=[
        Cell("pk", "manual", "covers", "absent", "active")]),
    "Д7 (Б is a stay of one day with a mark on the day of its pause)": dict(regime="pk", today=13, a_slots=A_SLOTS_1, hand=hand_world_f, cells=[
        Cell("pk", "manual", "cut", "absent", "left_earlier", today=13, one_day_b=True)]),
    "С4 (the common month)": dict(regime="cm", today=16, a_slots=A_SLOTS_1, hand=hand_world_e, cells=[
        Cell("cm", "manual", "covers", "absent", "active")]),
}


@pytest.mark.slow
@pytest.mark.parametrize("name", list(ANCHORS))
def test_anchor_cells_have_the_hand_numbers_and_every_single_read_equals_the_centre(world, fixed_today, monkeypatch, name):
    spec = ANCHORS[name]
    built = build_world(world, fixed_today, spec["cells"], today=spec["today"], regime=spec["regime"], a_slots=spec["a_slots"], unmarked_d=spec.get("unmarked_d", False))
    if "after" in spec:
        spec["after"](built)
        world.db.expire_all()
    assert not unexpected_refusals(built), "the product refused a step of the anchor world:\n" + "\n".join(unexpected_refusals(built))
    svc = PaymentService(world.db)
    org = str(world.org.id)
    ref = centre_entries(svc, org, built.today)
    x = Ctx(world=built, svc=svc, org=org, today=built.today, ref=ref, ref_sig={m: full_sig(e, built.today) for m, e in ref.items()}, monkeypatch=monkeypatch)
    found = check_all(x)
    record(f"anchor {name[:8]}", found)
    h = Hand()
    spec["hand"](x, h)
    bad = {k: v for k, v in found.items() if v}
    print(f"\nANCHOR {name}\n{h.table()}")
    assert not h.failed() and not bad, f"{name}:\nthe numbers counted by hand against the centre of the code:\n{h.table()}\nreaders against the centre:\n{report(found)}"
