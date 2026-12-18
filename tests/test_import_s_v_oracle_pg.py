"""ALGO-80 step 5, pack S-V (SPEC 64): the question of a repeat that is RIGHT - the candidates of a row are counted by its LINK, not by the students of its own group.  The scenario «Саидов Азиз» of 60 (open question 14.12): one child with
a phone in two groups of the file, two students of the name without a phone in the centre, one in each group.  The product is not changed; the oracle of the rule (д) of the sweep knew only the students of the group of the row (``д_held`` was 2)."""
import pytest

from tests.import_q_helpers import preview, row_keys, send
from tests.test_import_existing_group_pg import book, clock, needs_pg, pg_session, w  # noqa: F401  (fixtures)
from tests.test_import_matches_pg import P1, stranger
from tests.test_import_s_v_pg import answer, tables

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def saidov_world(w):
    """Two «Саидов Азиз» without a phone in the centre, one in 7-Б and one in 8-В; the file: ONE child with a phone in both groups (the rows 2 and 3)."""
    s_a = stranger(w, "sa", "Саидов", "Азиз", w.G2, None)
    s_b = stranger(w, "sb", "Саидов", "Азиз", w.G3, None)
    return s_a, s_b, book([], [["Саидов", "Азиз", 9, P1, "7-Б"], ["Саидов", "Азиз", 9, P1, "8-В"]])


def test_v14_saidov_aziz_the_first_upload_writes_nothing_and_the_repeat_asks_the_consent_of_the_row_3_on_purpose(w):
    s_a, s_b, data = saidov_world(w)
    pv = preview(w, data)
    assert [(e["row"], e["chosen_by"], e["chosen"], e["required"]) for e in pv["review"]] == [(2, "default", f"student:{s_a.id}", False), (3, None, None, True)]      # row 2: the student of 7-Б is the default; row 3 (the same child): he is in 7-Б, add him to 8-В?
    keys = row_keys(pv)
    before = tables(w)
    first = {"plan_token": pv["plan_token"], "answers": {"2": answer(keys["2"], who=f"student:{s_b.id}")}}      # «this is the student of 8-В» - the person says it about row 2
    body = preview(w, data, first)
    (e2,) = [e for e in body["review"] if e["row"] == 2]
    assert e2["second"] is not None and e2["second"]["chosen"] is None and e2["required"]      # he is in 8-В already: add him to 7-Б?
    first["answers"]["2"]["second_group"] = "skip"      # «no»
    cm = send(w, "commit", data, first).json()
    assert cm["ok"] is True and cm["counts"]["students_enrolled"] == 0 and sorted((s["row"], s["code"]) for s in cm["skipped"]) == [(2, "SECOND_GROUP_DECLINED"), (3, "ALREADY_IN_GROUP")]
    assert tables(w) == before      # nothing is written
    # the repeat: the memory of the product is the phone in the card (the answer «it is he» does not write it) - nothing is there, so the question of row 3 is asked AGAIN and that is right: two students of one name without a phone are two candidates of the LINK (kind 5 of 36.3), not a defect
    again = preview(w, data)
    by_row = {e["row"]: e for e in again["review"]}
    assert by_row[2]["chosen_by"] == "default" and by_row[2]["required"] is False
    assert by_row[3]["view"] == "short" and by_row[3]["required"] is True and by_row[3]["situation"] == "second_group" and "Добавить и в «8‑В»?" in by_row[3]["second"]["question"], by_row[3]
    assert again["counts"]["students_pending"] == 1


def test_v15_the_oracle_of_the_sweep_names_kind_5_for_the_row_of_the_other_group_by_the_link():
    """64: the candidates of a row are counted by its LINK, not by the students of its own group: the rows are the same child (phone P) in 7-Б (A) and 8-В (B), the centre has two students of the name, one in each group.  Row 3 has ONE student in its
    group but TWO candidates in the link and the person in another group: the question about it is of kind 5 (the oracle did not know it: ``д_held`` was 2)."""
    from tests.import_identity_sweep import Facts, Stu

    facts = Facts([(2, "M", "P", "A"), (3, "M", "P", "B")], [Stu("a", "M", None, {"A"}, False), Stu("b", "M", None, {"B"}, False)])
    assert facts.kinds(3) == ["5 two students and the person in another group"] and facts.kinds(2) == ["5 two students and the person in another group"]
    alone = Facts([(2, "M", "P", "A")], [Stu("a", "M", None, {"A"}, False), Stu("b", "M", None, {"B"}, False)])
    assert alone.kinds(2) == []      # no person in another group: the default decides, no question of kind 5


def _rows(second=True, chosen="student:x"):
    was = {"result": "Добавим в «8‑В». Платить будет за каждую группу" if second else "Добавим в «8‑В»", "required": False, "chosen": chosen}
    gone = {"result": "Добавим в «8‑В»", "required": False, "chosen": chosen}
    return was, gone


def test_v16_the_sentence_about_the_second_group_may_be_gone_only_when_the_neighbour_row_is_really_skipped_and_the_person_has_no_other_group_or_row():
    """REL-2 п.8 (the oracle of the rule (з), S-V8 narrowed): the exception of 78 is a CONSEQUENCE of a temporary obstacle (43.1) of another row of the same person.  By hand, the row 3 of the file «Саидов Азиз» (7-Б row 2,
    8-В row 3): with the seats of 7-Б gone the row 2 is skipped, the row 3 says «Добавим в «8‑В»» - allowed.  NOT allowed (the sentence must stay): (1) the neighbour row is NOT in the skipped of the preview after the change
    (it is still written - he still pays for every group); (2) the person is already in ANOTHER live group of the centre (the question of the second group is about THAT group); (3) the person has ANOTHER written row outside
    the changed group.  Without the sentence in the first place, or with another outcome (``required`` / ``chosen`` moved) it is no exception either."""
    from tests.import_identity_sweep import second_sentence_gone

    was, gone = _rows()
    assert second_sentence_gone(was, gone, mates=[2], skipped_now={2}, others=[], in_other_group=False) is True
    assert second_sentence_gone(was, gone, mates=[2], skipped_now=set(), others=[], in_other_group=False) is False          # (1) the neighbour is not skipped
    assert second_sentence_gone(was, gone, mates=[2], skipped_now={2}, others=[], in_other_group=True) is False          # (2) he is in another live group
    assert second_sentence_gone(was, gone, mates=[2], skipped_now={2}, others=[4], in_other_group=False) is False          # (3) another written row of his
    assert second_sentence_gone(was, gone, mates=[2], skipped_now={2, 4}, others=[4], in_other_group=False) is True          # ... the other row is skipped too: nothing else is written
    assert second_sentence_gone(was, gone, mates=[], skipped_now={2}, others=[], in_other_group=False) is False          # no neighbour in the changed group at all
    plain, same = _rows(second=False)
    assert second_sentence_gone(plain, same, mates=[2], skipped_now={2}, others=[], in_other_group=False) is False          # no sentence before: nothing is explained
    assert second_sentence_gone(was, {**gone, "required": True}, mates=[2], skipped_now={2}, others=[], in_other_group=False) is False          # the answer moved too
    assert second_sentence_gone(was, {**gone, "result": "Добавим в «8‑В» (мест мало)"}, mates=[2], skipped_now={2}, others=[], in_other_group=False) is False          # a different text is still a violation
    assert second_sentence_gone(was, None, mates=[2], skipped_now={2}, others=[], in_other_group=False) is False
