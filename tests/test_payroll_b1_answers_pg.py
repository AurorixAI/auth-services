"""PAYROLL-MONTH B1 / Б5: the basis of a MONTH is in every answer that a screen draws a month from (the list, the calculation, the sheet - saved and in the list of sheets -, «Моя зарплата»); the screen never
reads it from the settings of the centre.  A sheet keeps the basis it was saved with.  (The Excel: ``test_payroll_b1_excel_pg``.)

World W1 (``payroll_b1_helpers``).  The owner chooses ``paid`` on Thu 26.11.2026 and asks for ``held`` from December (the change acts from 01.12); then the lessons of Mon 30.11 (November) and
Wed 02.12 (December) are held and the owner looks at both months on Wed 02.12.  By hand: November is ``paid`` in every answer (also on 02.12), December ``held``."""
import pytest

from tests.payroll_b1_helpers import MON, WED, build, calc, choose, hold, save_sheet, ORG, clock, pg_session, needs_pg, client  # noqa: F401

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]
PAID_WORDS, HELD_WORDS = "за оплаченные уроки", "за все проведённые уроки"


@pytest.fixture
def two_months(pg_session, clock):
    w, g, people, members = build(pg_session, clock, payers=range(8))
    choose(w, "paid")
    hold(w, g, people, "2026-11-25", WED)
    assert save_sheet(w, "2026-11").status_code == 201                    # the first sheet of the centre (a draft of November, 150 000): from now on a change acts «со следующего месяца» (before it, a new choice only corrects the first)
    choose(w, "held")                                                     # from 01.12
    clock.set("2026-12-02 12:00")
    hold(w, g, people, "2026-11-30", MON)
    hold(w, g, people, "2026-12-02", WED)
    return w, g, people, members


def test_every_answer_of_a_month_carries_the_basis_of_that_month(two_months):
    """Hand: November: ``paid`` (8 x 18 750 = 150 000 per lesson, two lessons = 300 000), December: ``held`` (9 x 18 750 = 168 750).  The list, the calculation and the sheets say so, with the words."""
    w, g, people, members = two_months
    owner = client(w, "owner")
    for month, basis, words in (("2026-11", "paid", PAID_WORDS), ("2026-12", "held", HELD_WORDS)):
        overview = owner.get(f"{ORG}/payroll/months/{month}").json()
        assert (overview["pay_basis"], overview["pay_basis_words"]) == (basis, words)
        response = owner.post(f"{ORG}/payroll/months/{month}/calculate", json={"teacher_ids": [str(w.A.id)]}).json()
        assert (response["pay_basis"], response["pay_basis_words"]) == (basis, words)
        assert [(s["pay_basis"], s["pay_basis_words"]) for s in response["sheets"]] == [(basis, words)]
    assert calc(w, "2026-11")["total_amount"] == 300_000 and calc(w, "2026-12")["total_amount"] == 168_750
    settings = owner.get(f"{ORG}/payroll/basis").json()
    assert (settings["basis"], settings["since"]) == ("held", "2026-12")                       # on 02.12 the change is in force: the settings say held, the November sheet still says paid


def test_a_saved_sheet_keeps_the_basis_it_was_saved_with_and_the_list_of_sheets_says_it(two_months):
    """Hand: the sheet of November (saved on 02.12, after the change took effect for December) is ``paid``; the sheet of December is ``held``; ``get``, the list and the save answer the same."""
    w, g, people, members = two_months
    owner = client(w, "owner")
    saved = {}
    for month, basis in (("2026-11", "paid"), ("2026-12", "held")):
        r = save_sheet(w, month)                                         # November: the second revision of the draft of 26.11 (saved under ``paid``, saved again after the change took effect for December)
        assert r.status_code == 201 and r.json()["revision"] == (2 if month == "2026-11" else 1) and r.json()["pay_basis"] == basis, r.text
        saved[month] = r.json()["id"]
        assert owner.get(f"{ORG}/payroll/sheets/{saved[month]}").json()["pay_basis"] == basis
    listed = {x["month"]: (x["pay_basis"], x["pay_basis_words"]) for x in owner.get(f"{ORG}/payroll/sheets").json()}
    assert listed == {"2026-11": ("paid", PAID_WORDS), "2026-12": ("held", HELD_WORDS)}
    assert owner.get(f"{ORG}/payroll/sheets", params={"month": "2026-11"}).json()[0]["pay_basis"] == "paid"
    # the sheet of November is re-saved after the change (a note): it is still ``paid``
    sheet = owner.get(f"{ORG}/payroll/sheets/{saved['2026-11']}").json()
    r = owner.patch(f"{ORG}/payroll/sheets/{saved['2026-11']}", json={"revision": sheet["revision"], "note": "Проверка", "confirm_open_lessons": True})
    assert r.status_code == 200 and r.json()["pay_basis"] == "paid", r.text


def test_my_payroll_of_the_teacher_says_the_basis_of_each_month(two_months):
    """Hand: the teacher A: November ``paid``, December ``held`` - in the month and in the list of months (the same words); the sums are the owner's (LESSONS 104): November is SAVED by the owner (300 000: two
    lessons of 150 000), December is a preview (168 750: nine students at 18 750).  A finished month that the owner has not saved is «не сохранена» without a sum (the rule before the pack)."""
    w, g, people, members = two_months
    owner, teacher = client(w, "owner"), client(w, "A")
    assert save_sheet(w, "2026-11").json()["revision"] == 2                      # the draft of 26.11 saved again with both lessons of November
    nov = teacher.get(f"{ORG}/me/payroll", params={"month": "2026-11"}).json()
    dec = teacher.get(f"{ORG}/me/payroll", params={"month": "2026-12"}).json()
    assert (nov["pay_basis"], nov["pay_basis_words"], dec["pay_basis"], dec["pay_basis_words"]) == ("paid", PAID_WORDS, "held", HELD_WORDS)
    assert (nov["total"], dec["total"]) == (300_000, 168_750)
    items = {i["month"]: (i["pay_basis"], i["pay_basis_words"]) for i in teacher.get(f"{ORG}/me/payroll/months").json()["items"]}
    assert items == {"2026-12": ("held", HELD_WORDS), "2026-11": ("paid", PAID_WORDS)}
