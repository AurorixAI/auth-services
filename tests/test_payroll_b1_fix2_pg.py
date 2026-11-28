"""PAYROLL-MONTH B1 / Б10 (pack 2 after the check of the screens): the write of the basis with what the owner SAW (``expected``), the separate withdrawal of a waiting change (``DELETE .../pending``),
the ready phrases of the row.  Hand expectation in the comments BEFORE the call.  World: today Thu 26.11.2026 12:00 Tashkent; the owner has two tabs = two clients that read the setting before either writes."""
import threading
import time
from datetime import timedelta

import pytest
from sqlalchemy import text

from tests.ops_helpers import build_org, client, clock, grant_money_right, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payroll_b1_helpers import WED, basis_body, build, hold, save_sheet
from tests.test_lesson_rules_c11_settings_race_pg import own_session_client

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]
API = "/api/v1/auth"
URL = f"{API}/org/payroll/basis"
CHANGED = "Настройку уже изменили: проверьте и выберите ещё раз"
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
    """The same day with a payroll that has a history to protect: the group, a lesson held 25.11 (``wl.written()`` saves the first sheet)."""
    world, group, people, members = build(pg_session, clock, payers=range(8))
    world.clock = clock

    def written():
        hold(world, group, people, "2026-11-25", WED)
        assert save_sheet(world, "2026-11").status_code == 201

    world.written = written
    return world


def seen(c):
    return basis_body(c, "paid")["expected"]


def put(w, c, basis, expected, expect=200):
    w.clock.state["now"] += timedelta(minutes=1)
    r = c.put(URL, json={"basis": basis, "expected": expected})
    assert r.status_code == expect, r.text
    return r


def history(w):
    return client(w, "owner").get(f"{URL}/history").json()["items"]


def test_without_expected_the_write_is_422_and_nothing_is_written(w):
    """Hand: the body without ``expected`` (or with a half of it, or a month in the wrong form) is 422; the setting stays unchosen, the journal is empty."""
    c = client(w, "owner")
    for body in ({"basis": "held"}, {"basis": "held", "expected": {}}, {"basis": "held", "expected": {"basis": None, "change_immediate": True, "pending_from": "2026-13"}}):
        assert c.put(URL, json=body).status_code == 422, body
    d = c.get(URL).json()
    assert d["chosen"] is False and history(w) == []


def test_the_stale_immediately_after_the_first_sheet_is_409_with_the_new_state(wl):
    """Hand: two tabs read «held» in force, «сразу» (nothing is written).  Tab 1 saves the first sheet.  Tab 2 chooses «paid» under the old «сразу»: the setting is «со следующего месяца» now ->
    409 ``PAYROLL_BASIS_CHANGED``, the message of the owner, ``current`` = the full reading (``change_immediate`` false, the sentence of December); NOTHING written: «held» stays, no waiting change, one journal line."""
    w = wl
    tab1, tab2 = client(w, "owner"), client(w, "owner")
    put(w, tab1, "held", seen(tab1))                                       # the first choice (the journal: 1 line)
    old = seen(tab2)
    assert old == {"basis": "held", "pending_from": None, "change_immediate": True}
    w.written()
    r = put(w, tab2, "paid", old, expect=409)
    d = r.json()["detail"]
    assert d["code"] == "PAYROLL_BASIS_CHANGED" and d["message"] == CHANGED
    cur = d["current"]
    assert (cur["basis"], cur["change_immediate"], cur["pending"], cur["change_text"]) == ("held", False, None, CHANGE) and cur == tab2.get(URL).json()
    assert tab2.get(URL).json()["pending"] is None and len(history(w)) == 1
    put(w, tab2, "paid", seen(tab2))                                          # the owner looks again and chooses: from December
    assert tab2.get(URL).json()["pending"]["from_month"] == "2026-12"


def test_the_step_of_the_first_choice_when_another_owner_has_chosen_already_is_409(w):
    """Hand: two owners open the step «не выбрано».  Owner 2 chooses «held» (200).  Owner 1 chooses «paid» under «не выбрано»: 409, ``current`` says «held» is chosen; nothing of owner 1 is written:
    «held», one journal line (the first choice of owner 2)."""
    one, two = client(w, "owner"), client(w, "owner")
    a, b = seen(one), seen(two)
    assert a == b == {"basis": None, "pending_from": None, "change_immediate": True}
    put(w, two, "held", b)
    d = put(w, one, "paid", a, expect=409).json()["detail"]
    assert d["code"] == "PAYROLL_BASIS_CHANGED" and (d["current"]["chosen"], d["current"]["basis"]) == (True, "held")
    assert one.get(URL).json()["basis"] == "held" and [i["details"]["kind"] for i in history(w)] == ["first"]


def test_a_change_under_a_stale_value_or_a_stale_waiting_change_is_409(wl):
    """Hand: «held» in force, the sheet is saved; tab 1 reads (held, nothing waits, со следующего месяца).  Tab 2 puts «paid» (waits from December).  Tab 1 chooses «paid» under «nothing waits»: 409 (the
    waiting change appeared); tab 1 under «paid waits from 2026-12» now sends «paid»: the same value that waits = nothing to write, 200; the pending stays ONE, the journal has the change once."""
    w = wl
    c = client(w, "owner")
    put(w, c, "held", seen(c))
    w.written()
    one, two = client(w, "owner"), client(w, "owner")
    old = seen(one)
    assert old == {"basis": "held", "pending_from": None, "change_immediate": False}
    put(w, two, "paid", seen(two))
    d = put(w, one, "paid", old, expect=409).json()["detail"]
    assert d["current"]["pending"]["from_month"] == "2026-12"
    n = len(history(w))
    r = put(w, one, "paid", seen(one))
    assert r.json()["pending"]["basis"] == "paid" and len(history(w)) == n
    r = put(w, one, "held", {"basis": "paid", "pending_from": "2026-12", "change_immediate": False}, expect=409)          # a wrong value in force: refused
    assert r.json()["detail"]["current"]["basis"] == "held"


def test_a_waiting_change_is_withdrawn_by_its_own_door_with_one_journal_line(wl):
    """Hand: «held», the sheet, «paid» waits from December.  ``DELETE ?from=2026-12`` -> 200, ``pending`` null, ``cancel_label`` null, «held» in force; the journal gets ``cancelled`` («смена на «за оплаченные уроки» с декабря
    2026 отменена, остаётся «за все проведённые уроки»»); the next DELETE (nothing waits) is 409 and writes nothing."""
    w = wl
    c = client(w, "owner")
    put(w, c, "held", seen(c))
    w.written()
    put(w, c, "paid", seen(c))
    w.clock.state["now"] += timedelta(minutes=1)                    # the journal is ordered by the moment: the withdrawal is later than the change
    r = c.delete(f"{URL}/pending", params={"from": "2026-12"})
    assert r.status_code == 200 and (r.json()["pending"], r.json()["cancel_label"], r.json()["basis"]) == (None, None, "held")
    top = history(w)[0]
    assert top["details"]["kind"] == "cancelled" and top["text"] == "За что платим преподавателю: смена на «за оплаченные уроки» с декабря 2026 отменена, остаётся «за все проведённые уроки»"
    n = len(history(w))
    r = c.delete(f"{URL}/pending", params={"from": "2026-12"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "PAYROLL_BASIS_CHANGED" and len(history(w)) == n


def test_the_cancel_after_the_change_came_into_force_is_409_and_creates_no_new_change(wl):
    """Hand: «held», the sheet, «paid» waits from December; tab 2 presses «Отменить смену с декабря 2026» on the 1st of December after 00:01 - the change is in force («paid» since 2026-12): 409 with the
    current state (basis paid, nothing waits); NOTHING is created (no waiting «held»), the journal gets no line; and a DELETE with another month while one waits is 409 and the waiting change stays."""
    w = wl
    c = client(w, "owner")
    put(w, c, "held", seen(c))
    w.written()
    put(w, c, "paid", seen(c))
    assert c.delete(f"{URL}/pending", params={"from": "2027-01"}).status_code == 409 and c.get(URL).json()["pending"]["from_month"] == "2026-12"
    n = len(history(w))
    w.clock.set("2026-12-01 00:01")
    r = c.delete(f"{URL}/pending", params={"from": "2026-12"})
    d = r.json()["detail"]
    assert r.status_code == 409 and d["code"] == "PAYROLL_BASIS_CHANGED" and (d["current"]["basis"], d["current"]["pending"], d["current"]["since"]) == ("paid", None, "2026-12")
    now = c.get(URL).json()
    assert (now["basis"], now["pending"]) == ("paid", None) and len(history(w)) == n


def test_the_door_of_the_withdrawal_is_the_owners_and_the_month_is_required(wl):
    """Hand: an administrator (even with the money right) and a teacher: 403; no ``from`` or a bad one: 422; a waiting change stays after every refusal."""
    w = wl
    c = client(w, "owner")
    put(w, c, "held", seen(c))
    w.written()
    put(w, c, "paid", seen(c))
    for who in ("admin", "A"):
        assert client(w, who).delete(f"{URL}/pending", params={"from": "2026-12"}).status_code == 403
    grant_money_right(w)
    assert client(w, "admin").delete(f"{URL}/pending", params={"from": "2026-12"}).status_code == 403
    assert c.delete(f"{URL}/pending").status_code == 422
    for bad in ("2026-13", "2026-1", "dec"):
        assert c.delete(f"{URL}/pending", params={"from": bad}).status_code == 422, bad
    assert c.get(URL).json()["pending"]["from_month"] == "2026-12"


def test_the_phrases_of_the_row_are_made_by_the_server(wl):
    """Hand, four states.  Nothing chosen: since_line «Не выбрано», no pending line / label, the hint of the step «Изменить можно позже в настройках.».  «held» chosen (since the beginning): «За все
    проведённые уроки · действует с самого начала».  «paid» waits from December: pending_line «С декабря 2026: за оплаченные уроки», cancel_label «Отменить смену с декабря 2026».  On 01.12 it is in force:
    «За оплаченные уроки · действует с декабря 2026», nothing waits."""
    w = wl
    c = client(w, "owner")
    d = c.get(URL).json()
    assert (d["since_line"], d["pending_line"], d["cancel_label"], d["step_hint"]) == ("Не выбрано", None, None, "Изменить можно позже в настройках.")
    d = put(w, c, "held", seen(c)).json()
    assert (d["since_line"], d["pending_line"], d["cancel_label"]) == ("За все проведённые уроки · действует с самого начала", None, None)
    w.written()
    d = put(w, c, "paid", seen(c)).json()
    assert (d["since_line"], d["pending_line"], d["cancel_label"], d["step_hint"]) == (
        "За все проведённые уроки · действует с самого начала", "С декабря 2026: за оплаченные уроки", "Отменить смену с декабря 2026", "Изменить можно позже в настройках.")
    w.clock.set("2026-12-01 00:01")
    d = c.get(URL).json()
    assert (d["since_line"], d["pending_line"], d["cancel_label"]) == ("За оплаченные уроки · действует с декабря 2026", None, None)


def test_the_value_in_force_written_again_is_not_a_withdrawal(wl):
    """Hand: «held», the sheet, «paid» waits.  PUT «held» under (held, waits 2026-12): nothing is written, the waiting change stays, the journal has no new line (the way back is the DELETE)."""
    w = wl
    c = client(w, "owner")
    put(w, c, "held", seen(c))
    w.written()
    put(w, c, "paid", seen(c))
    n = len(history(w))
    d = put(w, c, "held", seen(c)).json()
    assert d["pending"]["from_month"] == "2026-12" and len(history(w)) == n


# ---- real threads, each owner on its own session: the lock decides, the loser sees the 409 ------------------------------------------------------------------------------------------------
def _hold_the_lock_until(w, n, fire):
    """The test holds the advisory lock of the basis of the centre; ``n`` requests are started and the test waits until all of them wait on a lock (a real wait); then it lets go."""
    engine = w.db.get_bind()
    holder = engine.connect()
    trans = holder.begin()
    holder.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"payroll-basis:{w.org.id}"})
    answers, threads = {}, []
    try:
        for i in range(n):
            t = threading.Thread(target=lambda i=i: answers.__setitem__(i, fire(i)), daemon=True)
            t.start()
            threads.append(t)
        end = time.monotonic() + 15
        while time.monotonic() < end:
            with engine.connect() as conn:
                waiting = conn.execute(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock' AND wait_event = 'advisory'")).scalar()
            if waiting >= n:
                break
            time.sleep(0.05)
        else:
            pytest.fail("the requests did not reach the lock of the basis")
    finally:
        trans.commit()
        holder.close()
        for t in threads:
            t.join(timeout=30)
    return [answers[i] for i in range(n)]


def test_two_owners_choose_at_the_same_moment_one_wins_the_other_sees_409(w):
    """Hand: two owners on two sessions, both saw «не выбрано» and choose (held / paid) while both stand at the lock.  The lock lets one in: 200, and the other, which finds the choice made under its
    ``expected`` «не выбрано», gets 409 with the winner's choice in ``current``; the setting holds the winner's value only, ONE journal line («first»), never two choices."""
    old = seen(client(w, "owner"))
    w.db.commit()
    clients = [own_session_client(w) for _ in range(2)]
    values = ("held", "paid")
    out = _hold_the_lock_until(w, 2, lambda i: clients[i].put(URL, json={"basis": values[i], "expected": old}))
    codes = sorted(r.status_code for r in out)
    assert codes == [200, 409], [r.text[:200] for r in out]
    winner = next(i for i, r in enumerate(out) if r.status_code == 200)
    loser = out[1 - winner].json()["detail"]
    assert loser["code"] == "PAYROLL_BASIS_CHANGED" and loser["current"]["basis"] == values[winner]
    w.db.expire_all()
    assert client(w, "owner").get(URL).json()["basis"] == values[winner] and [i["details"]["kind"] for i in history(w)] == ["first"]


def test_two_cancels_of_the_same_waiting_change_at_the_same_moment_one_wins(wl):
    """Hand: «held», the sheet, «paid» waits from December; the owner presses «Отменить» in two tabs at once (both at the lock).  One 200 (``cancelled``, one line), the other 409 (nothing waits any more);
    after it: «held» in force, nothing waits, and NO new change is created by the second request."""
    w = wl
    c = client(w, "owner")
    put(w, c, "held", seen(c))
    w.written()
    put(w, c, "paid", seen(c))
    n = len(history(w))
    w.clock.state["now"] += timedelta(minutes=1)
    w.db.commit()
    clients = [own_session_client(w) for _ in range(2)]
    out = _hold_the_lock_until(w, 2, lambda i: clients[i].delete(f"{URL}/pending", params={"from": "2026-12"}))
    assert sorted(r.status_code for r in out) == [200, 409], [r.text[:200] for r in out]
    w.db.expire_all()
    now = client(w, "owner").get(URL).json()
    assert (now["basis"], now["pending"]) == ("held", None)
    kinds = [i["details"]["kind"] for i in history(w)]
    assert len(kinds) == n + 1 and kinds[0] == "cancelled" and kinds.count("cancelled") == 1
