"""ALGO-80 step 5, pack S-T (SPEC 58.3-58.6): a group the import creates gets the plain signs, two groups that differ only by the dash are named in the words of the refusal as they are in the base,
the money flags of the import have no default, the look at the lock of the write on the keys of the edge.

Everything goes through the preview and the write of the product; the database is read, never written (the groups «as in the base» of 58.4 are made by the data set helper ``new_group``, as in the other files of the import)."""
import pytest
from sqlalchemy import text

from src.auth import import_ops
from src.models.auth import Group
from tests.import_q_helpers import preview, send
from tests.ops_helpers import new_group
from tests.test_import_existing_group_pg import book, clock, needs_pg, pg_session, w  # noqa: F401  (fixtures)
from tests.test_import_s_p_pg import groups_of_centre

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def names_of_centre(w):
    w.db.expire_all()
    return sorted(g.name for g in w.db.query(Group).filter(Group.org_id == w.org.id).all())


# ------------------------------------------------------------------------------------------------------------------ 58.3 the group the import creates is made of the plain signs
@pytest.mark.parametrize("copied, plain", [("9‑В", "9-В"), ("9–В", "9-В"), ("  9−В ", "9-В"), ("Pre IELTS‑2", "Pre IELTS-2")], ids=["U+2011", "U+2013", "U+2212-edges", "nbsp-and-U+2011"])
def test_t1_a_new_group_of_the_file_is_made_with_the_plain_hyphen_and_space_and_the_next_file_finds_it(w, copied, plain):
    before = names_of_centre(w)
    first = book([[copied, 9, None, 30]], [["Новиков", "Олим", 9, None, copied]])
    pv = preview(w, first)
    assert pv["ok"] is True and [g["action"] for g in pv["groups_preview"]] == ["create"], pv["groups_preview"]
    cm = send(w, "commit", first, {"plan_token": pv["plan_token"], "answers": {}}).json()
    assert cm["ok"] is True and cm["counts"]["students_enrolled"] == 1, cm["counts"]
    assert names_of_centre(w) == sorted(before + [plain]), names_of_centre(w)      # in the base: the plain signs, no dash of the file
    for again in (plain, copied):      # the search with the plain name AND the file that copies it again find the same group: no second one
        data = book([[again, 9, None, 30]], [["Рустамов", "Азиз", 9, None, again]])
        pv2 = preview(w, data)
        assert pv2["ok"] is True and [g["action"] for g in pv2["groups_preview"]] == ["existing"], pv2["groups_preview"]
        assert send(w, "commit", data, {"plan_token": pv2["plan_token"], "answers": {}}).json()["created_groups"] == []
    assert names_of_centre(w) == sorted(before + [plain])


def test_t2_the_names_of_the_groups_that_are_already_in_the_base_are_not_touched(w):
    odd = new_group(w.db, w.org, w.ids, "Gt2", "6‑Г", None, [], class_level=6)
    w.db.commit()
    data = book([["6-Г", 6, None, 30]], [["Новиков", "Олим", 6, None, "6-Г"]])
    pv = preview(w, data)
    assert [g["action"] for g in pv["groups_preview"]] == ["existing"]      # the old name is found by the key
    send(w, "commit", data, {"plan_token": pv["plan_token"], "answers": {}})
    w.db.expire_all()
    assert w.db.get(Group, odd.id).name == "6‑Г"      # and stays as it was written (no migration)


def test_t3_the_one_function_of_the_signs_is_the_one_the_key_reads():
    clean = import_ops.clean_group_name
    assert clean("  7‑Б ") == "7-Б" and clean(None) == "" and clean("7‒Б") == "7-Б"
    for name in ("7‑Б", " IELTS Group– 7 Evening ", "Ёлка"):
        assert import_ops.match_key(name) == " ".join(clean(name).split()).casefold().replace("ё", "е")


# ------------------------------------------------------------------------------------------------------------------ 58.4 two groups that differ only by the kind of the dash: the words name them as they are in the base
DASH_WORDS = "В центре две группы с названиями, которые отличаются только видом тире: «{a}» и «{b}». Переименуйте одну и загрузите файл снова."


@pytest.mark.parametrize("other", ["7–Б", "7‑Б"], ids=["en-dash", "no-break-hyphen"])
def test_t4_the_file_stops_with_words_that_name_both_groups_as_they_are_in_the_base(w, other):
    new_group(w.db, w.org, w.ids, "Gt4", other, None, [], class_level=7)
    w.db.commit()
    expected = DASH_WORDS.format(a="7-Б", b=other)
    for data, sheet in ((book([["7-Б", 7, None, 30]], []), "Группы"), (book([], [["Новиков", "Олим", 7, None, "7-Б"]]), "Ученики")):
        pv = preview(w, data)
        found = [i for i in pv["issues"] if i["code"] == "GROUP_NAME_AMBIGUOUS"]
        assert pv["ok"] is False and len(found) == 1 and found[0]["message"] == expected, (sheet, pv["issues"])
        assert "7-Б" in found[0]["message"] and other in found[0]["message"] and "‑" not in found[0]["message"].replace(other, "")      # the hyphen of the first name stays the plain one
        assert send(w, "commit", data, {"plan_token": pv["plan_token"], "answers": {}}).json()["ok"] is False
    assert groups_of_centre(w) >= 2


def test_t5_two_groups_with_the_same_name_keep_the_old_words(w):
    new_group(w.db, w.org, w.ids, "Gt5", "7-Б", None, [], class_level=7)
    w.db.commit()
    pv = preview(w, book([["7-Б", 7, None, 30]], []))
    found = [i for i in pv["issues"] if i["code"] == "GROUP_NAME_AMBIGUOUS"]
    assert len(found) == 1 and found[0]["message"].startswith("В центре несколько активных групп с названием «"), found


# ------------------------------------------------------------------------------------------------------------------ 58.5 the money flags have no default
@pytest.mark.parametrize("call", ["preview", "commit", "build_plan"])
def test_t6_the_import_without_the_money_flags_is_an_error_and_with_them_it_works(w, call):
    data = book([], [["Нодиров", "Али", 7, None, "7-Б"]])
    from src.auth import import_service as legacy
    args = {"preview": (w.org.id, data, w.db), "commit": (w.org.id, w.ids("admin"), data, w.db), "build_plan": (w.org.id, legacy.parse_workbook(data), w.db)}[call]
    fn = getattr(import_ops, call)
    with pytest.raises(TypeError, match="money|opening_closed"):
        fn(*args)
    with pytest.raises(TypeError, match="opening_closed"):
        fn(*args, money=True)
    with pytest.raises(TypeError, match="money"):
        fn(*args, opening_closed=False)
    if call == "preview":
        assert fn(*args, money=True, opening_closed=False).ok is True


# ------------------------------------------------------------------------------------------------------------------ 58.6 the look at the lock on the keys of the edge
EDGE_KEYS = [-1, -(2 ** 63), 2 ** 31, 2 ** 32 - 1]


@pytest.mark.parametrize("key", EDGE_KEYS, ids=["minus1", "minus2e63", "2e31", "2e32minus1"])
def test_t7_the_look_sees_its_own_lock_and_not_the_neighbour_key(w, key):
    held = lambda k: bool(w.db.execute(import_ops._LOCK_HELD, {"i": k}).scalar())  # noqa: E731
    conn = w.db.get_bind().connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        neighbours = [k for k in (key - 1, key + 1, key ^ (1 << 32), key ^ 1) if -(2 ** 63) <= k < 2 ** 63 and k != key]
        assert not held(key) and not any(held(k) for k in neighbours)
        assert conn.execute(text("SELECT pg_try_advisory_lock((:i)::bigint)"), {"i": key}).scalar() is True
        assert held(key) is True
        assert [k for k in neighbours if held(k)] == [], neighbours      # the high and the low half are told apart: no neighbour (±1, the other half) is «held»
    finally:
        conn.execute(text("SELECT pg_advisory_unlock((:i)::bigint)"), {"i": key})
        conn.close()
    assert held(key) is False


# ------------------------------------------------------------------------------------------------------------------ 58.1 the key of a row moves when the row changes (the proof the rule (л) can fail)
def test_t8_a_neighbour_moves_a_student_of_the_centre_and_the_row_that_changed_has_another_key(w):
    """The reason of ``row_key``: the screen keeps an answer for a row whose key did not move, so a row whose key did not move is the same row.  The world (found by the sweep, rule (л)): «Саидов Азиз» with the phone Q
    is in 7-Б; the file has three rows of that name for 7-Б (the phones P, none, Q); row 2 is answered «Новый», row 3 «как строка 2».  Somebody else moves the student to 8-В; the screen asks again with the same answers: the words of
    row 2 change («В группе будет два ученика с одинаковым именем» goes) - and its key must move.  Without the students the key looks at (the candidates of the row) it stays while the words change: this test is red then
    (checked by taking the candidates out of ``_descriptor``)."""
    from tests.import_identity_sweep import PHONES, send_transfer
    from tests.ops_helpers import new_student

    card = new_student(w.db, w.org, w.ids, "t8c", "Саидов", "Азиз", w.G2, phone=PHONES["Q"], class_level=10)
    w.db.commit()
    data = book([], [["Saidov", "Aziz", 1, PHONES["P"], "7-Б"], ["Саидов", "Азиз", 2, None, "7-Б"], ["Саидов", "Азиз", 3, PHONES["Q"], "7-Б"]])
    d = {"plan_token": preview(w, data)["plan_token"], "answers": {"2": {"who": "new"}, "3": {"who": "row:2"}}}
    pv = preview(w, data, d)
    d["plan_token"] = pv["plan_token"]
    assert send_transfer(w, card.id, w.G3.id, w.G2.id) == 200      # somebody else moves him out of 7-Б
    again = preview(w, data, d)
    was = {e["row"]: e for e in pv["review"]}
    moved_rows = [e["row"] for e in again["review"] if e["row"] in was and (was[e["row"]]["result"], was[e["row"]]["chosen"], was[e["row"]]["required"]) != (e["result"], e["chosen"], e["required"])]
    assert moved_rows, "the world changed but no row changed: the test proves nothing"
    assert [r for r in moved_rows if was[r]["row_key"] == next(e["row_key"] for e in again["review"] if e["row"] == r)] == [], moved_rows
