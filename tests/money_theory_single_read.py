"""The measurements of the single-read worlds (М6, С1) of ``MONEY_ISSUED_THEORY.md`` - the instruments and the body of the test, shared by the files ``test_money_theory_single_read_<n>_pg.py`` (CI-1, SPEC READY1_OPS 19.12).

One file held ALL of them and took 2 214 s on a Mac (37 minutes) - a part of the build ran 78 minutes of its 90.  The keys (regime, day, two lessons of А) are now dealt between six files of 270-425 s each (the time of the lead's measure of 19.12) (``BINS``, by the
MEASURED time of every key, 19.12); ``tests/test_money_theory_single_read_cover_guard.py`` fails when a key stands in no file or in two.  The names of the tests, the parameters and the assertions are the ones of the old file."""
import json
import os
from datetime import timedelta
from types import SimpleNamespace

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from src.auth import recalc_issued as ri
from src.auth.payments_service import PaymentService
from tests.money1b_helpers import clock_at
from tests.single_read_world import build_world, centre_entries, pairs_by_regime
from tests.test_pay2_api_pg import API, owner

OUT = "/Users/arslan/Desktop/ALGO/artifacts/money1-stage/.cache/tailsb7/facts.jsonl"


def rec(name, **kv):
    line = json.dumps({"name": name, **kv}, ensure_ascii=False, default=str)
    print("FACT", line)
    try:
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def refund_on(w, m, amount, on, *, dry=False, expected=None):
    body = {"amount": amount, "method": "cash", "reason": "ученик не придёт", "effective_on": on.isoformat(), **({"expected_refundable": expected} if expected is not None else {})}
    return owner(w).post(f"{API}/org/memberships/{m.id}/refunds", params={"dry_run": "true"} if dry else {}, json=body)


M6_SINGLE_READ = {
    # (regime, today, two lessons of А, variant): (refunds tried, accepted, accepted with an excess > 0).  Д-1 (С1), by hand: every refund is judged by the min of «can leave TODAY» and the judge of ITS day (the world of that day with
    # the cancellations and the pauses as they are known now); the judge of the day of an accepted refund answers at least the refund -> the excess of every ACCEPTED refund is 0 (the last number is 0 in all 95 rows; 25 of them were 1 or 2
    # in the fact of 3b532d9).  «tried» is the number of the participations listed with «можно вернуть» > 0 (the variants «today / back1 / back5» try one refund each, «twice / second_earlier» two) and «accepted» = «tried» in every
    # row: the product accepts what it itself allowed (the same numbers as at 3b532d9: the new judge changes the excess, not the count).  Identities that hold in the table: accepted <= tried, today: tried = accepted.
    ('cm', 12, True, 'back1'): (1, 1, 0),
    ('cm', 12, True, 'back5'): (1, 1, 0),
    ('cm', 12, True, 'second_earlier'): (3, 3, 0),
    ('cm', 12, True, 'today'): (2, 2, 0),
    ('cm', 12, True, 'twice'): (4, 4, 0),
    ('cm', 13, False, 'back1'): (5, 5, 0),
    ('cm', 13, False, 'back5'): (2, 2, 0),
    ('cm', 13, False, 'second_earlier'): (7, 7, 0),
    ('cm', 13, False, 'today'): (5, 5, 0),
    ('cm', 13, False, 'twice'): (10, 10, 0),
    ('cm', 16, False, 'back1'): (7, 7, 0),
    ('cm', 16, False, 'back5'): (3, 3, 0),
    ('cm', 16, False, 'second_earlier'): (14, 14, 0),
    ('cm', 16, False, 'today'): (7, 7, 0),
    ('cm', 16, False, 'twice'): (14, 14, 0),
    ('cm', 16, True, 'back1'): (3, 3, 0),
    ('cm', 16, True, 'back5'): (1, 1, 0),
    ('cm', 16, True, 'second_earlier'): (6, 6, 0),
    ('cm', 16, True, 'today'): (3, 3, 0),
    ('cm', 16, True, 'twice'): (6, 6, 0),
    ('cm2pk', 16, False, 'back1'): (4, 4, 0),
    ('cm2pk', 16, False, 'back5'): (1, 1, 0),
    ('cm2pk', 16, False, 'second_earlier'): (8, 8, 0),
    ('cm2pk', 16, False, 'today'): (4, 4, 0),
    ('cm2pk', 16, False, 'twice'): (8, 8, 0),
    ('cm2pk', 16, True, 'back1'): (7, 7, 0),
    ('cm2pk', 16, True, 'back5'): (4, 4, 0),
    ('cm2pk', 16, True, 'second_earlier'): (14, 14, 0),
    ('cm2pk', 16, True, 'today'): (7, 7, 0),
    ('cm2pk', 16, True, 'twice'): (14, 14, 0),
    ('pk', 12, False, 'back1'): (1, 1, 0),
    ('pk', 12, False, 'back5'): (1, 1, 0),
    ('pk', 12, False, 'second_earlier'): (4, 4, 0),
    ('pk', 12, False, 'today'): (3, 3, 0),
    ('pk', 12, False, 'twice'): (6, 6, 0),
    ('pk', 12, True, 'back1'): (3, 3, 0),
    ('pk', 12, True, 'back5'): (3, 3, 0),
    ('pk', 12, True, 'second_earlier'): (7, 7, 0),
    ('pk', 12, True, 'today'): (4, 4, 0),
    ('pk', 12, True, 'twice'): (8, 8, 0),
    ('pk', 13, False, 'back1'): (5, 5, 0),
    ('pk', 13, False, 'back5'): (2, 2, 0),
    ('pk', 13, False, 'second_earlier'): (7, 7, 0),
    ('pk', 13, False, 'today'): (5, 5, 0),
    ('pk', 13, False, 'twice'): (10, 10, 0),
    ('pk', 13, True, 'back1'): (3, 3, 0),
    ('pk', 13, True, 'back5'): (2, 2, 0),
    ('pk', 13, True, 'second_earlier'): (5, 5, 0),
    ('pk', 13, True, 'today'): (3, 3, 0),
    ('pk', 13, True, 'twice'): (6, 6, 0),
    ('pk', 16, False, 'back1'): (14, 14, 0),
    ('pk', 16, False, 'back5'): (6, 6, 0),
    ('pk', 16, False, 'second_earlier'): (28, 28, 0),
    ('pk', 16, False, 'today'): (14, 14, 0),
    ('pk', 16, False, 'twice'): (28, 28, 0),
    ('pk', 16, True, 'back1'): (18, 18, 0),
    ('pk', 16, True, 'back5'): (10, 10, 0),
    ('pk', 16, True, 'second_earlier'): (36, 36, 0),
    ('pk', 16, True, 'today'): (18, 18, 0),
    ('pk', 16, True, 'twice'): (36, 36, 0),
    ('pk2cm', 16, False, 'back1'): (18, 18, 0),
    ('pk2cm', 16, False, 'back5'): (7, 7, 0),
    ('pk2cm', 16, False, 'second_earlier'): (36, 36, 0),
    ('pk2cm', 16, False, 'today'): (18, 18, 0),
    ('pk2cm', 16, False, 'twice'): (36, 36, 0),
    ('pk2cm', 16, True, 'back1'): (20, 20, 0),
    ('pk2cm', 16, True, 'back5'): (11, 11, 0),
    ('pk2cm', 16, True, 'second_earlier'): (40, 40, 0),
    ('pk2cm', 16, True, 'today'): (20, 20, 0),
    ('pk2cm', 16, True, 'twice'): (40, 40, 0),
    ('pp', 12, False, 'back1'): (1, 1, 0),
    ('pp', 12, False, 'back5'): (1, 1, 0),
    ('pp', 12, False, 'second_earlier'): (2, 2, 0),
    ('pp', 12, False, 'today'): (1, 1, 0),
    ('pp', 12, False, 'twice'): (2, 2, 0),
    ('pp', 12, True, 'back1'): (2, 2, 0),
    ('pp', 12, True, 'back5'): (2, 2, 0),
    ('pp', 12, True, 'second_earlier'): (4, 4, 0),
    ('pp', 12, True, 'today'): (2, 2, 0),
    ('pp', 12, True, 'twice'): (4, 4, 0),
    ('pp', 13, True, 'back1'): (1, 1, 0),
    ('pp', 13, True, 'back5'): (1, 1, 0),
    ('pp', 13, True, 'second_earlier'): (2, 2, 0),
    ('pp', 13, True, 'today'): (1, 1, 0),
    ('pp', 13, True, 'twice'): (2, 2, 0),
    ('pp', 16, False, 'back1'): (2, 2, 0),
    ('pp', 16, False, 'back5'): (1, 1, 0),
    ('pp', 16, False, 'second_earlier'): (4, 4, 0),
    ('pp', 16, False, 'today'): (2, 2, 0),
    ('pp', 16, False, 'twice'): (4, 4, 0),
    ('pp', 16, True, 'back1'): (2, 2, 0),
    ('pp', 16, True, 'back5'): (1, 1, 0),
    ('pp', 16, True, 'second_earlier'): (4, 4, 0),
    ('pp', 16, True, 'today'): (2, 2, 0),
    ('pp', 16, True, 'twice'): (4, 4, 0),
}
VARIANTS = ("today", "back1", "back5", "twice", "second_earlier")


def over_pair(w, mid, day):
    """The excess of the judge right after a write: (the plain world, the world the watch reads)."""
    w.db.expire_all()
    loader = ls.LedgerLoader(w.db, str(w.org.id), day)
    loader.load_facts([mid])
    inp = loader.build_input(mid)
    watch = ri.worlds_of(w.db, w.org.id, [mid], transfers=True)[str(mid)]
    return sum(x.over for x in bl.outflows_over_limit(inp)), sum(x.over for x in bl.outflows_over_limit(watch.inp))


def run_variant(w, mid, day, variant):
    """The refunds of one participation of one variant, each ACCEPTED one measured at once.  Returns [{kind, amount, on, status, over, over_watch}]."""
    ref = SimpleNamespace(id=mid)
    out = []

    def one(kind, amount, on):
        with clock_at("23:30"):          # the judge reads the MOMENT of a refund (Д-1.2): a refund comes AFTER the events of the world built up to 17:40 (a leaving, a transfer, a lesson marked) - never by the time of day of the machine (LESSONS 212; the same as ``test_g14_4a``)
            r = refund_on(w, ref, amount, on)
        row = {"kind": kind, "amount": amount, "on": on.isoformat(), "status": r.status_code}
        if r.status_code == 201:
            row["over"], row["over_watch"] = over_pair(w, mid, day)
        out.append(row)
        return r.status_code == 201

    def allowed(on):
        r = refund_on(w, ref, 10_000_000, on, dry=True)
        return r.json()["detail"]["refundable"] if r.status_code == 422 else 0

    if variant == "today":
        a = allowed(day)
        a and one(variant, a, day)
    elif variant in ("back1", "back5"):
        on = day - timedelta(days=1 if variant == "back1" else 5)
        a = allowed(on)
        a and one(variant, a, on)
    elif variant in ("twice", "second_earlier"):
        a = allowed(day)
        half = (a // 2) // 1000 * 1000
        if half and one(variant + "#1", half, day):
            on2 = day if variant == "twice" else day - timedelta(days=3)
            b = allowed(on2)
            b and one(variant + "#2", b, on2)
    return out


def table(name, **head):
    return head


def key_id(key):
    return f"{key[0]}-d{key[1]}-{'two' if key[2] else 'one'}"


KEYS = sorted({(c.regime, c.today, c.a2) for c in pairs_by_regime()})
BINS = [["pk-d13-one", "pk2cm-d16-two"], ["pk-d13-two", "pk2cm-d16-one", "pp-d13-two"], ["cm-d13-one", "pk-d16-two", "pp-d12-one"], ["pk-d16-one", "pp-d12-two", "pp-d16-one"], ["cm-d16-one", "cm2pk-d16-two", "pk-d12-one", "pk-d12-two"], ["cm-d12-two", "cm-d16-two", "cm2pk-d16-one", "pp-d16-two"]]      # the ids of the keys of each file, dealt by the measured time (19.12, the mean of two runs): 322-477 s a file


def keys_of(part):
    """The keys of file number ``part`` (0-5)."""
    return [k for k in KEYS if key_id(k) in BINS[part]]


def run_single_read(world, fixed_today, key, variant):
    """М6 (С1) over the worlds of ``single_read_world``: every participation the centre lists with «можно вернуть» > 0 gets the refund of the variant (today / backdated 1 and 5 days / two in a row / the second one dated 3 days
    EARLIER); the product accepts or refuses it; for each ACCEPTED refund the excess of the judge is read at once.  The theory: 0 everywhere (С1) - the fact is whatever it is, each number is recorded."""
    regime, today, _a2 = key
    cells = [c for c in pairs_by_regime() if (c.regime, c.today, c.a2) == key]
    built = build_world(world, fixed_today, cells, today=today, regime=regime)
    ref = centre_entries(PaymentService(world.db), str(world.org.id), built.today)
    rows = []
    for mid, entry in sorted(ref.items(), key=lambda kv: str(kv[0])):
        if entry.ledger.refundable > 0:
            rows += [dict(row, mid=str(mid)) for row in run_variant(world, mid, built.today, variant)]
    accepted = [r for r in rows if r["status"] == 201]
    rec("M6", source="single_read", key=list(key), variant=variant, tried=len(rows), accepted=len(accepted), over_gt0=[r for r in accepted if r["over"] > 0 or r["over_watch"] > 0])
    got = (len(rows), len(accepted), len([r for r in accepted if r["over"] > 0 or r["over_watch"] > 0]))
    assert got[2] == 0, ("С1: an accepted refund stands above the limit", key, variant, [r for r in accepted if r["over"] > 0 or r["over_watch"] > 0])          # Д-1: the property of the theory - the excess of every ACCEPTED refund is 0 (the fact of 3b532d9 had up to 2)
    assert got == M6_SINGLE_READ[(*key, variant)], ("got", got, "pinned", M6_SINGLE_READ[(*key, variant)], key, variant)
