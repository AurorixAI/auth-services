"""ALGO-80 step 5, pack S-P (SPEC 55.3-55.6, 55.10): the write cut in half and the same file again, the dashes of a copied group name, the words of a long group name, the sign «a write is going on» that does not take the lock,
the limit of the rows, the words of the description of the write.

Everything goes through the preview and the write of the product (the ways the screen uses); the database is read, never written.  The one thing a test makes by hand is the CUT of a write (a process that dies after the third row: a
``BaseException`` that no ``except Exception`` of the product catches) - the rows that were written stay, the rest is not touched, as after a real crash."""
import inspect
import json
import threading
import time
from datetime import date

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from src.auth import import_ops, import_people, import_review_texts as qt
from src.auth.import_ops import match_key
from src.models.auth import Group, MembershipOpeningBalance, StudentGroup
from tests.import_q_helpers import IMP, MIME, empty, preview, put_answer, send
from tests.ops_helpers import client, grant_money_right, new_group
from tests.test_import_existing_group_pg import active_memberships, book, clock, needs_pg, pg_session, w  # noqa: F401  (fixtures)
from tests.test_import_matches_pg import people

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


class Crash(BaseException):
    """The process dies: no ``except Exception`` of the product catches it."""


def groups_of_centre(w):
    w.db.expire_all()
    return w.db.query(Group).filter(Group.org_id == w.org.id).count()


# ------------------------------------------------------------------------------------------------------------------ 55.3 (б) a write cut in half, then the same file again with the answers the screen keeps
SIX = [["Иванов", "Иван", 7, None, "7-Б"], ["Иванов", "Иван", 7, None, "7-Б"],      # rows 2, 3: two persons of one name (the answer of row 3 is «Новый»)
       ["Петров", "Пётр", 8, None, "8-В"], ["Петров", "Пётр", 8, None, "8-В"],      # rows 4, 5: the same
       ["Сидоров", "Олег", 7, None, "7-Б"], ["Кузнецов", "Тимур", 8, None, "8-В"]]
PAID = [date(2026, 11, 1 + i) for i in range(6)]
DEBT = [None, 120_000, None, 70_000, None, 50_000]


def six_rows():
    return [row + [None, PAID[i], DEBT[i], date(2026, 8, 20) if DEBT[i] else None] for i, row in enumerate(SIX)]


def with_keys(decisions, was):
    """The answers as the SCREEN holds them: every one carries the ``row_key`` of its row on the list ``was`` it was given on (the helper of the tests would put the keys of the CURRENT list in, and hide the staleness)."""
    keys = {str(e["row"]): e["row_key"] for e in was["review"]}
    return {**decisions, "answers": {r: {**a, "key": a.get("key", keys.get(r, "-"))} for r, a in decisions["answers"].items()}}


def kept_by_the_screen(answers, was, now):
    """What the screen keeps after a preview: it takes off EXACTLY the rows the server names in ``dropped_rows`` (62.5: no rule of its own); ``was`` stays in the signature of the callers."""
    dropped = set(now["dropped_rows"])
    return {r: dict(a) for r, a in answers.items() if int(r) not in dropped}


def openings(w):
    w.db.expire_all()
    rows = w.db.query(MembershipOpeningBalance).filter(MembershipOpeningBalance.org_id == w.org.id, MembershipOpeningBalance.voided_at.is_(None)).all()
    return sorted((o.paid_until, o.debt_amount or 0) for o in rows)


@pytest.mark.parametrize("written", [1, 3, 5])
def test_p1_a_write_cut_after_n_rows_and_the_same_file_again_makes_no_double_and_the_money_is_sum_for_sum(w, monkeypatch, written):
    """The guard of the PARTIAL WRITE (not of the candidates in ``row_key``: the row that is written moves its own key by its own pool, default and consent, so this test stays green when the candidates are taken out of the key - checked by
    the substitution of 14.12; the candidates are guarded by ``test_p1c`` and ``test_t8``)."""
    grant_money_right(w, True)
    data = book([], six_rows())
    shown = preview(w, data, None, "owner")
    d = empty()
    d["plan_token"] = shown["plan_token"]
    for row in (3, 5):
        put_answer(d, row, who="new")
    pv = preview(w, data, d, "owner")
    assert pv["counts"]["students_pending"] == 0 and pv["counts"]["students_total"] == 6, pv["counts"]
    d["plan_token"] = pv["plan_token"]
    groups = groups_of_centre(w)
    before = active_memberships(w)
    real, done = import_ops._enrol, []

    def cut(*a, **kw):
        if len(done) >= written:
            raise Crash()
        out = real(*a, **kw)
        done.append(out)
        return out

    monkeypatch.setattr(import_ops, "_enrol", cut)
    with pytest.raises(BaseException) as crashed:
        send(w, "commit", data, d, "owner")
    assert isinstance(crashed.value, Crash) or "Crash" in repr(crashed.value), repr(crashed.value)
    monkeypatch.setattr(import_ops, "_enrol", real)
    w.db.rollback()
    assert len(done) == written and active_memberships(w) == before + written      # the state a crash leaves: the first rows are written, each by its own transaction
    assert import_ops._import_running(w.db, w.org.id) is False      # the lock of the write went with it
    # the screen asks again, with the answers it has; it keeps those of the rows whose key has not changed
    again = preview(w, data, with_keys(d, pv), "owner")
    kept = kept_by_the_screen(with_keys(d, pv)["answers"], pv, again)
    assert again["plan_token"] != pv["plan_token"]
    d2 = {"plan_token": again["plan_token"], "answers": kept}
    second = preview(w, data, d2, "owner")
    d2["plan_token"] = second["plan_token"]
    for e in second["review"]:      # what the person says to the rows that ask again: the upper row of a pair is the one the centre already has (the card of the first write), the lower one is the second person of the file
        if e["required"] and e["view"] == "compare" and e["chosen"] is None:
            keys = [o["key"] for o in e["options"]]
            put_answer(d2, e["row"], who="new" if e["row"] in (3, 5) else next(k for k in keys if k.startswith("student:")))
    final = preview(w, data, d2, "owner")
    assert final["counts"]["students_pending"] == 0, final["counts"]
    d2["plan_token"] = final["plan_token"]
    cm = send(w, "commit", data, d2, "owner").json()
    assert cm["ok"] is True, cm["issues"]
    # the world after the two writes = the world of one whole write: no double, every membership once, the money sum for sum
    assert [len(people(w, last)) for last in ("Иванов", "Петров", "Сидоров", "Кузнецов")] == [2, 2, 1, 1]
    assert active_memberships(w) == before + 6
    assert openings(w) == sorted((PAID[i], DEBT[i] or 0) for i in range(6))
    assert groups_of_centre(w) == groups
    assert cm["counts"]["students_enrolled"] == 6 - written and cm["counts"]["students_unchanged"] == written, cm["counts"]


def test_p1b_an_answer_new_of_a_row_that_was_written_is_not_kept_when_the_key_of_the_row_moves_so_the_same_file_again_makes_no_double(w, monkeypatch):
    """The guard of ``row_key`` (58.1): three persons of ONE name in one group, the answer of rows 3 and 4 is «Новый»; the write is cut after row 3 - rows 2 and 3 are in the centre.  The rows now have NO default (3 rows, 2 students: nobody
    is chosen for them), so ONLY the candidates of the rows say that the world moved.  If the key of row 3 did not move, the screen would keep its answer «Новый» and the write would make a FOURTH person; the key moves, the answer is dropped, the
    row asks again and the person says «that is the student who is in the centre»."""
    data = book([], [["Иванов", "Иван", 7, None, "7-Б", None, None, None, None] for _ in range(3)])
    d = empty()
    d["plan_token"] = preview(w, data, None, "owner")["plan_token"]
    for row in (3, 4):
        put_answer(d, row, who="new")
    pv = preview(w, data, d, "owner")
    assert pv["counts"]["students_pending"] == 0 and pv["counts"]["students_total"] == 3, pv["counts"]
    d["plan_token"] = pv["plan_token"]
    before = active_memberships(w)
    real, done = import_ops._enrol, []

    def cut(*a, **kw):
        if len(done) >= 2:
            raise Crash()
        out = real(*a, **kw)
        done.append(out)
        return out

    monkeypatch.setattr(import_ops, "_enrol", cut)
    with pytest.raises(BaseException) as crashed:
        send(w, "commit", data, d, "owner")
    assert isinstance(crashed.value, Crash) or "Crash" in repr(crashed.value), repr(crashed.value)
    monkeypatch.setattr(import_ops, "_enrol", real)
    w.db.rollback()
    assert len(done) == 2 and active_memberships(w) == before + 2 and len(people(w, "Иванов")) == 2
    again = preview(w, data, with_keys(d, pv), "owner")
    assert all(e["chosen_by"] != "default" for e in again["review"]), [(e["row"], e["chosen_by"]) for e in again["review"]]      # the world of the test: no default, only the candidates move the keys
    kept = kept_by_the_screen(with_keys(d, pv)["answers"], pv, again)
    assert "3" not in kept, kept      # the answer «Новый» of the row that was WRITTEN is not kept: its key moved with the candidates
    d2 = {"plan_token": again["plan_token"], "answers": kept}
    second = preview(w, data, d2, "owner")
    d2["plan_token"] = second["plan_token"]
    used = []
    for e in second["review"]:      # the person: rows 2, 3 are the two who are in the centre (one each), row 4 is the third person
        if e["required"] and e["view"] == "compare" and e["chosen"] is None:
            if e["row"] == 4:
                put_answer(d2, 4, who="new")
                continue
            key = next(o["key"] for o in e["options"] if o["key"].startswith("student:") and o["key"] not in used)
            used.append(key)
            put_answer(d2, e["row"], who=key)
    final = preview(w, data, d2, "owner")
    assert final["counts"]["students_pending"] == 0, final["counts"]
    d2["plan_token"] = final["plan_token"]
    cm = send(w, "commit", data, d2, "owner").json()
    assert cm["ok"] is True, cm["issues"]
    assert len(people(w, "Иванов")) == 3 and active_memberships(w) == before + 3, (len(people(w, "Иванов")), cm["counts"])      # three persons, none made twice


def test_p1c_a_student_of_the_centre_moved_by_a_neighbour_moves_the_key_of_the_row_that_points_to_him_so_its_answer_is_not_kept(w):
    """The guard of the CANDIDATES of ``row_key`` (58.1): nothing is written, a neighbour moves the student the row points to into a group the row has nothing to do with.  The group of the row, its pool and its default do not move - ONLY
    the groups of the candidate say that the world moved; without them in the key the screen would keep an answer given about a student who is not where the person saw him.  (A partial write, ``test_p1`` and ``test_p1b``, cannot guard this:
    the row that is written moves its own key by its own pool and default.)"""
    from tests.ops_helpers import client

    data = book([], [["Каримов", "Азиз", 8, None, "7-Б", None, None, None, None]])      # the student of the centre «Каримов Азиз» is in 8-В; the row asks for 7-Б
    shown = preview(w, data, None, "owner")
    row = next(e for e in shown["review"] if e["row"] == 2)
    student = next(o["key"] for o in row["options"] if o["key"].startswith("student:"))
    d = empty()
    d["plan_token"] = shown["plan_token"]
    put_answer(d, 2, who=student)
    pv = preview(w, data, d, "owner")
    other = new_group(w.db, w.org, w.ids, "G9", "10-Д", w.A, [])
    w.db.commit()
    moved = client(w, "owner").post(f"/api/v1/auth/org/groups/{other.id}/students/{student.split(':')[1]}", params={"mode": "transfer"}, json={"from_group_id": str(w.G3.id)})
    assert moved.status_code == 200, moved.text
    again = preview(w, data, with_keys(d, pv), "owner")
    was, now = next(e for e in pv["review"] if e["row"] == 2), next(e for e in again["review"] if e["row"] == 2)
    assert now["row_key"] != was["row_key"], "the candidate went to another group and the key of the row stayed: its answer would be kept for a world that is gone"
    assert kept_by_the_screen(with_keys(d, pv)["answers"], pv, again) == {}


# ------------------------------------------------------------------------------------------------------------------ 55.4 (а) the dashes of a copied name
DASHES = {"U+2010": "‐", "U+2011": "‑", "U+2012": "‒", "U+2013": "–", "U+2212": "−"}


@pytest.mark.parametrize("dash", DASHES.values(), ids=DASHES.keys())
def test_p2_match_key_reads_every_dash_as_the_hyphen_on_both_sides(dash):
    assert match_key(f"7{dash}Б") == match_key("7-Б") == "7-б"
    assert match_key(f"IELTS{dash}Group  7 Evening") == match_key("IELTS-Group 7 Evening")


@pytest.mark.parametrize("dash", ["‑", "–"], ids=["U+2011", "U+2013"])
def test_p3_a_file_with_a_copied_dash_finds_the_group_and_does_not_make_a_second_one(w, dash):
    name = f"7{dash}Б"
    groups = groups_of_centre(w)
    data = book([[name, 7, None, 30]], [["Новиков", "Олим", 7, None, name]])      # the sheet of the groups AND the student's row carry the copied name
    pv = preview(w, data)
    assert pv["ok"] is True and all(g["action"] == "existing" for g in pv["groups_preview"]), pv["groups_preview"]
    assert not [i for i in pv["issues"] if "не найден" in i["message"]], pv["issues"]
    cm = send(w, "commit", data, {"plan_token": pv["plan_token"], "answers": {}}).json()
    assert cm["ok"] is True and cm["counts"]["students_enrolled"] == 1 and cm["created_groups"] == [], cm["counts"]
    assert groups_of_centre(w) == groups
    only = people(w, "Новиков")
    w.db.expire_all()
    assert len(only) == 1 and [g.name for g in w.db.query(Group).join(StudentGroup, StudentGroup.group_id == Group.id).filter(StudentGroup.student_id == only[0].id).all()] == ["7-Б"]


# ------------------------------------------------------------------------------------------------------------------ 55.4 (б) the hyphen never breaks, the spaces of a LONG name do
def test_p4_gname_keeps_the_hyphen_and_the_spaces_of_a_short_name_and_lets_a_long_name_wrap():
    assert qt.gname("7-Б") == "7‑Б"
    assert qt.gname("Group 7-Б") == "Group 7‑Б"      # 9 signs: short
    assert qt.gname("IELTS Intens") == "IELTS Intens"      # 12 signs: still short
    long_ = qt.gname("IELTS Intensive 7.0 Evening")
    assert " " in long_ and " " not in long_ and long_ == "IELTS Intensive 7.0 Evening"
    assert qt.gname("IELTS Intensive 7-0 Evening") == "IELTS Intensive 7‑0 Evening"      # the hyphen is not breaking in a long name too


def test_p5_the_word_of_the_server_about_a_long_group_wraps_by_its_spaces(w):
    long_name = "IELTS Intensive 7.0 Evening"
    arch = new_group(w.db, w.org, w.ids, "Gl", long_name, None, [], class_level=10)
    arch.status = "archived"
    w.db.commit()
    pv = preview(w, book([], [["Орлов", "Азам", 10, None, long_name]]))
    skip = next(s for s in pv["skipped"] if s["row"] == 2)
    assert skip["code"] == "GROUP_ARCHIVED" and long_name in skip["message"] and " " not in skip["message"].replace("строка ", ""), skip["message"]


# ------------------------------------------------------------------------------------------------------------------ 55.5 the limit of the rows
def test_p6_the_limit_is_one_thousand_rows_and_the_words_of_the_refusal_name_it():
    from src.auth import import_limits

    assert import_limits.MAX_IMPORT_ROWS == 500      # SPEC 87: 1000 rows = 101 s against the 120 s of the proxy (M41)
    assert "больше 500 строк" in import_limits.TOO_MANY_ROWS.format(sheet="Ученики") and "1000" not in import_limits.TOO_MANY_ROWS


# ------------------------------------------------------------------------------------------------------------------ 55.6 the sign «a write is going on» looks, it does not take the lock
def spied(w):
    statements = []

    def spy(_conn, _cursor, statement, *_a):
        statements.append(statement)

    engine = w.db.get_bind()
    event.listen(engine, "before_cursor_execute", spy)
    return statements, lambda: event.remove(engine, "before_cursor_execute", spy)


def takes_a_lock(statements):
    return [s for s in statements if "pg_try_advisory_lock" in s or "pg_advisory_lock" in s]


def test_p7_a_preview_never_takes_the_lock_of_the_write(w):
    data = book([], [["Нодиров", "Али", 7, None, "7-Б"]])
    statements, off = spied(w)
    try:
        assert preview(w, data)["import_running"] is False
        assert takes_a_lock(statements) == []      # the sign is a LOOK at pg_locks: a write that begins in the same millisecond finds the lock free
        cm = send(w, "commit", data, {"plan_token": preview(w, data)["plan_token"], "answers": {}}).json()
        assert cm["ok"] is True
    finally:
        off()
    assert len(takes_a_lock(statements)) == 1      # only the write takes it, once


def hold(w, org_id):
    """The lock of a write of the centre ``org_id`` (the key of the product: ``hashtextextended('import:<org>', 0)``), on a connection of its own."""
    conn = w.db.get_bind().connect().execution_options(isolation_level="AUTOCOMMIT")
    lock_id = conn.execute(text("SELECT hashtextextended(:k, 0)"), {"k": f"import:{org_id}"}).scalar()
    assert conn.execute(text("SELECT pg_try_advisory_lock(:i)"), {"i": lock_id}).scalar() is True

    def let_go():
        conn.execute(text("SELECT pg_advisory_unlock(:i)"), {"i": lock_id})
        conn.close()

    return let_go


def test_p8_the_sign_sees_the_lock_of_this_centre_and_only_it(w):
    data = book([], [["Нодиров", "Али", 7, None, "7-Б"]])
    other = hold(w, w.other_org.id)
    try:
        assert preview(w, data)["import_running"] is False      # the lock of ANOTHER centre is not «a write of this centre»
        assert import_ops._import_running(w.db, w.other_org.id) is True
    finally:
        other()
    mine = hold(w, w.org.id)
    try:
        assert preview(w, data)["import_running"] is True
        assert import_ops._import_running(w.db, w.other_org.id) is False
    finally:
        mine()
    assert preview(w, data)["import_running"] is False


def session_client(w, who="admin", engine=None):
    """A client whose every request gets a NEW session (the default client shares the session of the test: two requests at once would share it)."""
    from src.core.database import get_db
    from src.models.auth import Organization

    c = client(w, who)
    factory = sessionmaker(engine or w.db.get_bind(), autoflush=False)

    def fresh():
        s = factory()
        try:
            s.info["live_organisation"] = s.query(Organization).filter(Organization.id == w.org.id, Organization.status == "active").first()
            yield s
        finally:
            s.close()

    c.app.dependency_overrides[get_db] = fresh
    return c


def test_p9_a_write_that_begins_with_fifty_previews_is_never_refused_with_409(w):
    """50 previews at the same moment as a write, four times (a new file each time): the write answers 200 and writes, never ``IMPORT_IN_PROGRESS``."""
    from sqlalchemy import create_engine

    engine = create_engine(w.db.get_bind().url, pool_size=110, max_overflow=0)      # a pool of its own: 51 requests at once, each with a session and (before 55.6) a connection of the lock
    answers = []
    for rnd in range(4):
        data = book([], [[f"Ражабов{rnd}", "Саид", 7, None, "7-Б"]])
        token = preview(w, data)["plan_token"]
        w.db.commit()
        gate, out, threads = threading.Barrier(51, timeout=60), {}, []
        writer, readers = session_client(w, engine=engine), [session_client(w, engine=engine) for _ in range(50)]

        def go(key, c, kind, decisions):
            try:
                gate.wait()
                payload = {"data": {"decisions": json.dumps(decisions)}} if decisions is not None else {}
                out[key] = c.post(f"{IMP}/{kind}", files={"file": ("import.xlsx", data, MIME)}, **payload).status_code
            except BaseException as exc:  # noqa: BLE001 - the answer of the thread is its failure
                out[key] = repr(exc)[:200]

        threads.append(threading.Thread(target=go, args=("w", writer, "commit", {"plan_token": token, "answers": {}}), daemon=True))
        threads += [threading.Thread(target=go, args=(f"r{i}", c, "preview", None), daemon=True) for i, c in enumerate(readers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        assert all(not t.is_alive() for t in threads), out
        answers.append(out)
        assert out["w"] == 200, (rnd, out["w"])      # no false 409 from the look of a preview
        assert [k for k, v in out.items() if k != "w" and v != 200] == [], out
        assert len(people(w, f"Ражабов{rnd}")) == 1
    engine.dispose()


class Proxy:
    """A connection of the lock whose release FAILS (the connection went bad under the write); ``invalidate`` of the real one frees the lock for good."""

    def __init__(self, real):
        self.real, self.invalidated, self.closed = real, False, False

    def execute(self, statement, *a, **kw):
        if "pg_advisory_unlock" in str(statement):
            raise RuntimeError("the connection is broken")
        return self.real.execute(statement, *a, **kw)

    def invalidate(self):
        self.invalidated = True
        self.real.invalidate()

    def close(self):
        self.closed = True
        self.real.close()


def test_p10_a_lock_that_cannot_be_let_go_invalidates_its_connection_so_it_does_not_return_to_the_pool(w, monkeypatch):
    made = []
    real = import_ops._lock_connection

    def lock_connection(db):
        p = Proxy(real(db))
        made.append(p)
        return p

    monkeypatch.setattr(import_ops, "_lock_connection", lock_connection)
    data = book([], [["Нодиров", "Али", 7, None, "7-Б"]])
    pv = preview(w, data)      # the look of the preview takes no lock connection that fails: it only reads
    cm = send(w, "commit", data, {"plan_token": pv["plan_token"], "answers": {}}).json()
    assert cm["ok"] is True
    broken = [p for p in made if p.invalidated]
    assert len(broken) == 1 and broken[0].closed, [(p.invalidated, p.closed) for p in made]
    monkeypatch.setattr(import_ops, "_lock_connection", real)
    for _ in range(20):      # 58.6: the lock goes with the closed connection - the server may need a moment to see it: wait up to 1 s, asking pg_locks
        if import_ops._import_running(w.db, w.org.id) is False:
            break
        time.sleep(0.05)
    assert import_ops._import_running(w.db, w.org.id) is False      # invalidating closed the session of the database: the lock is gone with it, the next write is not refused
    data2 = book([], [["Нодиров", "Бек", 7, None, "7-Б"]])
    assert send(w, "commit", data2, {"plan_token": preview(w, data2)["plan_token"], "answers": {}}).status_code == 200


def test_p11_a_write_in_progress_is_seen_by_a_preview_and_a_second_write_is_refused(w, monkeypatch):
    """A real write that waits inside its row: the sign is up for this centre while it goes on and down when it ends."""
    data = book([], [["Нодиров", "Али", 7, None, "7-Б"]])
    token = preview(w, data)["plan_token"]
    w.db.commit()
    inside, free, real, out = threading.Event(), threading.Event(), import_ops._enrol, {}

    def slow(*a, **kw):
        inside.set()
        assert free.wait(timeout=60)
        return real(*a, **kw)

    monkeypatch.setattr(import_ops, "_enrol", slow)
    writer = session_client(w)
    t = threading.Thread(target=lambda: out.update(w=writer.post("/api/v1/auth/org/import/commit", files={"file": ("import.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                                                               data={"decisions": '{"plan_token": "%s", "answers": {}}' % token}).status_code), daemon=True)
    t.start()
    try:
        assert inside.wait(timeout=60)
        assert preview(w, data)["import_running"] is True
        assert send(w, "commit", data, {"plan_token": token, "answers": {}}).status_code == 409
    finally:
        free.set()
        t.join(timeout=60)
    assert out.get("w") == 200 and preview(w, data)["import_running"] is False


# ------------------------------------------------------------------------------------------------------------------ 55.10 the words of the write and the mandatory money mode
def test_p12_the_description_of_the_write_says_the_rows_are_fixed_one_by_one():
    from src.auth.router import import_commit

    doc = inspect.getdoc(import_commit) or ""
    assert "по одной" in doc and "всё или ничего" not in doc, doc


def test_p13_the_money_mode_of_the_plan_has_no_default():
    """58.5: the BEHAVIOUR, not the signature: a plan asked without the mode is an error (the same for the flags ``money`` / ``opening_closed`` of the import: ``test_import_s_t_pg``)."""
    every_other = dict(org_groups={}, group_by_key={}, live_of=lambda _x: {}, occupancy={}, busy=set(), file_hash="", today=date(2026, 10, 21), decisions=None)
    with pytest.raises(TypeError, match="money_mode"):
        import_people.resolve(None, None, None, [], **every_other)
