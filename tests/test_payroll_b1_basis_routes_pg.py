"""PAYROLL-MONTH B1 / Б2: the routes of the basis of the payroll (``GET`` / ``PUT /org/payroll/basis``, ``GET .../basis/history``): the value in force now, since when, the change that waits, the words
of the window, the owner's alone.  Hand expectation in the comments BEFORE the call.  World: a centre that has not chosen, today Thu 26.11.2026 12:00 Tashkent."""
from datetime import timedelta

import pytest

from tests.ops_helpers import build_org, client, clock, grant_money_right, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payroll_b1_helpers import WED, basis_body, build, hold, save_sheet

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]
API = "/api/v1/auth"
URL = f"{API}/org/payroll/basis"
IMMEDIATE = "Начнёт действовать сразу: по зарплате ещё ничего не записано."
CHANGE = "Начнёт действовать с декабря 2026 — со следующего месяца. Ноябрь 2026 и закрытые месяцы считаются по прежнему правилу."


@pytest.fixture
def w(pg_session, clock):
    clock.set("2026-11-26 12:00")
    world = build_org(pg_session)
    pg_session.commit()
    world.clock = clock
    return world


@pytest.fixture
def wl(pg_session, clock):
    """The same day with a payroll that has a history to protect: the group, a lesson held on 25.11, the owner has chosen nothing yet (``wl.written()`` saves the first sheet)."""
    world, group, people, members = build(pg_session, clock, payers=range(8))
    world.clock = clock

    def written():
        hold(world, group, people, "2026-11-25", WED)
        assert save_sheet(world, "2026-11").status_code == 201

    world.written = written
    return world


def get(w, who="owner"):
    return client(w, who).get(URL)


def put(w, basis, who="owner", expect=200):
    w.clock.state["now"] += timedelta(minutes=1)
    c = client(w, who)
    r = c.put(URL, json=basis_body(c, basis) if who == "owner" else {"basis": basis})
    assert r.status_code == expect, r.text
    return r


def test_nothing_chosen_the_answer_says_so_and_carries_the_words_of_the_window(w):
    """Hand: nothing chosen -> ``chosen`` false, ``basis`` / ``words`` / ``since`` null, no pending change; the change would start from the next month: «2026-12» / «декабря 2026»; the two options with
    their words; nothing is written for the payroll, so a choice acts AT ONCE (``change_immediate``) and the window says «сразу» (the sentence of the next month: after the first sheet, below)."""
    d = get(w).json()
    assert (d["chosen"], d["basis"], d["words"], d["since"], d["since_text"], d["pending"]) == (False, None, None, None, None, None)
    assert (d["current_month"], d["change_from"], d["change_from_text"], d["text"]) == ("2026-11", "2026-12", "декабря 2026", "За что платим преподавателю: не выбрано")
    assert (d["change_immediate"], d["change_text"]) == (True, IMMEDIATE)
    assert d["options"] == [{"value": "paid", "words": "за оплаченные уроки"}, {"value": "held", "words": "за все проведённые уроки"}]


def test_the_first_choice_then_a_change_then_the_return_then_the_month_turns_over(wl):
    """Hand: 26.11 «held» (first: all the time) -> chosen, since null («с самого начала»); the first sheet is saved (from now on a change is «со следующего месяца»: the window says so); «paid» -> pending «с декабря 2026: за оплаченные уроки», the value in force is still ``held``; «held» again
    -> the pending change is gone; «paid» again; on 01.12 (Tashkent) the change is in force: basis ``paid``, since ``2026-12`` («с декабря 2026»), pending null, the next change from 2027-01."""
    w = wl
    d = put(w, "held").json()
    assert (d["chosen"], d["basis"], d["words"], d["since"], d["since_text"], d["pending"]) == (True, "held", "за все проведённые уроки", None, "с самого начала", None)
    assert d["text"] == "За что платим преподавателю: за все проведённые уроки" and (d["change_immediate"], d["change_text"]) == (True, IMMEDIATE)
    w.written()
    assert (get(w).json()["change_immediate"], get(w).json()["change_text"]) == (False, CHANGE)                   # the window of the next month: December named, November the current month
    d = put(w, "paid").json()
    assert d["basis"] == "held" and d["pending"] == {"basis": "paid", "words": "за оплаченные уроки", "from_month": "2026-12", "from_text": "декабря 2026", "text": "с декабря 2026: за оплаченные уроки"}
    assert get(w).json() == d
    assert put(w, "held").json()["pending"] == d["pending"]                      # the value in force again is NOT a withdrawal (B1 pack 2): the waiting change stays
    r = client(w, "owner").delete(f"{URL}/pending", params={"from": "2026-12"})   # the withdrawal has its own door
    assert r.status_code == 200 and r.json()["pending"] is None and r.json()["basis"] == "held", r.text
    put(w, "paid")
    top = client(w, "owner").get(f"{URL}/history").json()["items"][0]
    assert top["text"] == "За что платим преподавателю: за все проведённые уроки → за оплаченные уроки (с декабря 2026)" and top["details"]["kind"] == "change"
    w.clock.set("2026-12-01 00:01")
    d = get(w).json()
    assert (d["basis"], d["since"], d["since_text"], d["pending"], d["change_from"], d["current_month"]) == ("paid", "2026-12", "с декабря 2026", None, "2027-01", "2026-12")
    assert d["text"] == "За что платим преподавателю: за оплаченные уроки · действует с декабря 2026"
    assert d["change_text"].startswith("Начнёт действовать с января 2027") and "Декабрь 2026 и закрытые" in d["change_text"]


def test_a_wrong_value_is_422_and_nothing_is_written(w):
    owner = client(w, "owner")
    for value in ("both", "", "PAID"):
        r = owner.put(URL, json=basis_body(owner, value))
        assert r.status_code == 422 and r.json()["detail"]["code"] == "POLICY_VALUE_INVALID", (value, r.text)
    assert owner.put(URL, json={**basis_body(owner, "paid"), "extra": 1}).status_code == 422
    assert owner.put(URL, json={}).status_code == 422
    assert get(w).json()["chosen"] is False and client(w, "owner").get(f"{URL}/history").json()["items"] == []


def test_only_the_owner_reads_and_writes_even_an_administrator_with_the_money_right_is_refused(w):
    """Hand: the owner 200; the administrator without and WITH the money right 403, a teacher 403; the refusals write nothing."""
    for who in ("admin", "A"):
        assert get(w, who).status_code == 403 and client(w, who).put(URL, json={"basis": "held"}).status_code == 403
    grant_money_right(w)
    assert get(w, "admin").status_code == 403 and client(w, "admin").put(URL, json={"basis": "held"}).status_code == 403
    assert client(w, "admin").get(f"{URL}/history").status_code == 403
    assert get(w).json()["chosen"] is False and get(w).status_code == 200


def test_the_choice_of_one_centre_is_not_the_choice_of_another(w):
    """The other organisation of the world has no owner here; its settings stay as they were - the choice is written into the row of ONE centre."""
    from src.models.auth import Organization

    put(w, "held")
    w.db.expire_all()
    assert "policy" not in (w.db.query(Organization).filter_by(id=w.other_org.id).one().settings or {})


def test_the_journal_says_who_when_and_was_to_became_without_the_word_deduction(w):
    """Hand: first «held» (не выбрано -> held), then «paid» while nothing is written (held -> paid, a CORRECTION of the first choice - acts at once): two lines, the newest first, the author is the owner."""
    put(w, "held")
    put(w, "paid")
    items = client(w, "owner").get(f"{URL}/history").json()["items"]
    assert [i["text"] for i in items] == ["За что платим преподавателю: за все проведённые уроки → за оплаченные уроки (исправлен первый выбор)", "За что платим преподавателю: не выбрано → за все проведённые уроки"]
    assert all(i["actor_name"] and i["key"] == "payroll_basis" and "вычет" not in i["text"].lower() for i in items)
    assert items[0]["details"]["before"] == "held" and items[0]["details"]["section"] == "payroll" and items[0]["details"]["kind"] == "corrected" and items[1]["details"]["kind"] == "first"
    assert client(w, "owner").get(f"{API}/org/settings/lessons/history").json()["items"] == []
