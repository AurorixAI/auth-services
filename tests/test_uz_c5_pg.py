"""UZ-С5 on the real application and the disposable PostgreSQL, through the routes of the product, ``X-Lang: ru`` and ``X-Lang: uz`` (the texts on).

* the block of the debt («Появится долг …») carries ``titleHead`` and ``titleCause`` in every answer that has it (the window, 409 REQUIRED, 409 CHANGED); the Uzbek ones are whole sentences of the server;
* the window «Зачислить» carries ``captions`` (one per line, no sum and no lessons in them) in the single and in the bulk answer;
* the Uzbek words of the sentences that are now made of their parts are the same as they were (written by hand from the dictionary of UZ-С4).
With ``C5_DUMP=<folder>`` the real answers are written down there: the tests of the screens take their samples from those files (LESSONS 351)."""
import json
import os
import re
from datetime import date

import pytest

from tests.money1_helpers import lesson, now_4_nov  # noqa: F401  (fixtures)
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b6_issued_rule_pg import confirm_of, later_world, parts_of_title, payment_id
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_pay2_api_pg import API, fixed_today  # noqa: F401  (fixture)
from tests.uz_e2e import needs_uz, uz_client

pytestmark = [needs_pg, needs_uz, pytest.mark.time_limit(300)]
CYR = re.compile("[А-Яа-яЁё]")
NB = "\u00a0"


def person(w, user, lang):
    c = make_client(w, user=user)
    return uz_client(c) if lang == "uz" else c


def dump(name, lang, body):
    folder = os.environ.get("C5_DUMP")
    if folder:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, f"{name}.{lang}.json"), "w", encoding="utf-8") as f:
            json.dump(body, f, ensure_ascii=False, indent=1)


def flat(text):
    return text.replace(NB, " ")


def void(w, lang, pid, *, dry=False, confirm=None):
    body = {"reason": "Внесено по ошибке", **({"confirmDebts": confirm} if confirm is not None else {})}
    return person(w, w.owner, lang).post(f"{API}/org/payments/{pid}/void", params={"dry_run": "true"} if dry else {}, json=body)


# ----------------------------------------------------------------------------------------------------------------------------------------------- the block of the debt
def test_the_block_of_the_debt_has_its_head_and_its_cause_in_the_window_and_in_both_409(world, fixed_today):
    """Hand (the record of the theory, ``test_money_issued_d2b_pg``): the pause 12-20.11, the refund 177 000 on 12.11, the payment 144 000 cancelled: the debt 144 000 comes on 21.11, nothing today."""
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    got = {}
    for lang in ("ru", "uz"):
        window = void(world, lang, pid, dry=True)
        assert window.status_code == 200, window.text
        block = window.json()["issued"]
        required = void(world, lang, pid)
        assert required.status_code == 409 and required.json()["detail"]["code"] == "ISSUED_DEBTS_REQUIRED", required.text
        changed = void(world, lang, pid, confirm=[{"membershipId": d["membershipId"], "debt": 1} for d in block["debts"]])
        assert changed.status_code == 409 and changed.json()["detail"]["code"] == "ISSUED_DEBTS_CHANGED", changed.text
        for answer in (block, required.json()["detail"]["issued"], changed.json()["detail"]["issued"]):
            assert answer["titleHead"] and answer["titleCause"] and answer["title"] == answer["text"]
            assert (answer["titleHead"], answer["titleCause"]) == (block["titleHead"], block["titleCause"])
        got[lang] = block
        dump("issued_pause", lang, block)
        dump("issued_pause_required", lang, required.json())
    ru, uz = got["ru"], got["uz"]
    assert parts_of_title(ru) == ("Появится долг 144\u00a0000\u00a0сум", "деньги уже возвращены (возврат 12.11). Сейчас — 0, с 21.11, когда кончится пауза, — 144\u00a0000\u00a0сум")
    assert flat(uz["titleHead"]) == "Qarz paydo boʻladi: 144 000 soʻm" and flat(uz["titleCause"]) == "pul allaqachon qaytarilgan (12.11). Hozir — 0, pauza tugagach, 21.11 dan boshlab — 144 000 soʻm"
    assert flat(uz["title"]) == f"{flat(uz['titleHead'])} — {flat(uz['titleCause'])}" and not CYR.search(uz["title"] + uz["titleHead"] + uz["titleCause"])
    assert (uz["total"], uz["later"], uz["laterFrom"]) == (ru["total"], ru["later"], ru["laterFrom"]) == (144_000, 144_000, "2026-11-21")


def test_a_debt_of_today_has_a_head_and_no_cause_in_both_languages(world, fixed_today):
    from tests.test_algo72_b6_issued_rule_pg import now_world

    g, s, m = now_world(world, fixed_today)
    pid = payment_id(world, m, 300_000)
    ru = void(world, "ru", pid, dry=True).json()["issued"]
    uz = void(world, "uz", pid, dry=True).json()["issued"]
    assert (ru["titleHead"], ru["titleCause"], ru["title"]) == (f"Появится долг 300{NB}000{NB}сум", None, f"Появится долг 300{NB}000{NB}сум")
    assert flat(uz["titleHead"]) == flat(uz["title"]) == "Qarz paydo boʻladi: 300 000 soʻm" and uz["titleCause"] is None
    dump("issued_today", "ru", ru)
    dump("issued_today", "uz", uz)


def test_the_money_went_to_another_group_by_a_transfer_the_row_names_the_group_of_the_debt_in_both_languages(world, fixed_today):
    """Hand (Opus, the review of UZ-С5): 5А takes 444 000 on 12.11, the student moves to «6Б» (800 000 a month, Tue/Thu: 8 lessons in November, 100 000 each), the money goes with him; the pause in «6Б» 12-20.11 leaves
    24.11 and 26.11 = 200 000.  The payment of 5А is cancelled: the debt 200 000 comes on 21.11, and it stands in «6Б».  The CAUSE does not name the group, only the reason of the ROW does: the screen may not hide the row for a transfer."""
    from tests.money1b_helpers import add, set_schedule, slot
    from tests.pg_world import ensure_billing, give_group_price, make_group
    from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, pay, put_pause
    from tests.test_pay2_api_pg import membership

    g = centre(world, fixed_today)
    g2 = make_group(world.db, world.org, world.teacher, "6Б")
    give_group_price(world.db, g2, 800_000)
    set_schedule(world, [slot("tue", 2, "2026-10-01", "15:00", "16:00"), slot("thu", 4, "2026-10-01", "15:00", "16:00")], g2)
    ensure_billing(world, g2, price=None)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, date(2026, 11, 12))
    add(world, s, group=g2, mode="transfer")
    put_pause(world, membership(world, s, g2), "2026-11-12", "2026-11-20")
    pid = payment_id(world, m, 444_000)
    got = {}
    for lang in ("ru", "uz"):
        answer = void(world, lang, pid, dry=True)
        assert answer.status_code == 200, answer.text
        got[lang] = block = answer.json()["issued"]
        dump("issued_transfer", lang, block)
        line, = block["lines"]
        assert (block["total"], block["now"], block["later"], block["laterFrom"]) == (200_000, 0, 200_000, "2026-11-21")
        assert (line["kind"], line["groupName"], line["debtGroupName"], line["debt"]) == ("transfer", "5А", "6Б", 200_000)
        assert "6Б" in line["reasonText"] and "6Б" not in block["titleHead"] + block["titleCause"], "the group of the debt is named by the row only"
    assert flat(got["ru"]["titleCause"]).startswith("деньги уже переведены (перевод 12.11)") and got["ru"]["lines"][0]["reasonText"] == "Перевод 12.11 в «6Б» больше, чем положено после изменения"
    uz = got["uz"]
    assert not CYR.search((uz["titleHead"] + uz["titleCause"] + uz["lines"][0]["reasonText"]).replace("6Б", "")), uz


# ----------------------------------------------------------------------------------------------------------------------------------------------- the window «Зачислить»
def test_the_window_of_adding_has_a_caption_over_the_big_sum_for_every_line(world, fixed_today):
    """Hand (as ``test_b1`` of the pay-from file): Mon/Wed/Fri from 01.09, «today» 21.10 (Wednesday), 300 000 a month.  «Оплата с» 07.10: the term of 5 days is over -> «Долг сразу … · срок был 11.10» (one line);
    «Оплата с» 21.10 (a lesson today): «К оплате …» (one line).  A bulk adding of two: the caption of the total says «Всего …»."""
    from tests.money1b_helpers import add, fresh_student, opening_world, slot

    opening_world(world, fixed_today, schedule=[slot("mon", 1, "2026-09-01"), slot("wed", 3, "2026-09-01"), slot("fri", 5, "2026-09-01")])
    OLD = re.compile(r"^(.+?): [\d\s]+\s?сум(?: \(за [^)]*\))?(.*)$")          # what the screen used to cut out of the Russian line
    from tests.money1b_helpers import MORNING, clock_at

    for lang in ("ru", "uz"):          # the sentence of the DAY of the same world, in the morning (the lesson of the day is still ahead): for the frames of the window
        with clock_at(MORNING):
            dump("pay_from_default_21", lang, person(world, world.owner, lang).get(f"{API}/org/groups/{world.group.id}/pay-from-default").json())
    for pay_from, ru_caption, uz_caption in (("2026-10-07", "Долг сразу · срок был 11.10", "Qoʻshilishi bilan qarz · muddati 11.10 edi"), ("2026-10-21", None, None)):
        got = {}
        for lang in ("ru", "uz"):
            billing = add(world, fresh_student(world, f"Новенький-{lang}-{pay_from[-2:]}"), client=person(world, world.owner, lang), pay_from=pay_from, dry_run=True)["billing"]
            imm = got[lang] = billing["immediate"]
            dump(f"immediate_single_{pay_from[-2:]}", lang, billing)
            assert len(imm["captions"]) == len(imm["lines"]) == 1
        assert imm["lines"] == imm["text"].split("\n") and bool(CYR.search(" ".join(imm["lines"]))) == (lang == "ru")          # the lines are the sentences of the server in the language of the person (they were Russian in an Uzbek answer)
        ru, uz = got["ru"], got["uz"]
        assert (ru["amount"], ru["debt_amount"], ru["due_amount"]) == (uz["amount"], uz["debt_amount"], uz["due_amount"])
        assert ru["captions"] == [(f"{m[1]}{m[2]}" if (m := OLD.match(line)) else line) for line in ru["lines"]]           # was = is
        for imm in (ru, uz):
            (caption,) = imm["captions"]
            assert f"{imm['amount']:,}".replace(",", " ") not in flat(caption) and "(" not in caption and ":" not in caption, caption       # no sum, no lessons
        assert not CYR.search(uz["captions"][0]) and uz["captions"][0] != ru["captions"][0]
        if ru_caption:
            assert (ru["captions"], uz["captions"]) == ([ru_caption], [uz_caption])
        else:
            assert ru["captions"][0].startswith("К оплате") and "toʻlanishi kerak" in uz["captions"][0]
    a, b = fresh_student(world, "Первый"), fresh_student(world, "Второй")
    for lang in ("ru", "uz"):
        r = person(world, world.owner, lang).post(f"{API}/org/groups/{world.group.id}/students/bulk", params={"mode": "add", "dry_run": "true"}, json={"student_ids": [str(a.id), str(b.id)], "pay_from": "2026-10-07"})
        assert r.status_code == 200, r.text
        total = r.json()["immediate_total"]
        dump("immediate_bulk", lang, r.json())
        assert len(total["captions"]) == len(total["lines"]) == 1
        assert bool(CYR.search(" ".join(total["lines"]))) == (lang == "ru")          # the total's lines too (UZ-С5: they were Russian in an Uzbek answer)
        assert total["captions"] == (["Всего долг сразу"] if lang == "ru" else ["Qoʻshilishi bilan jami qarz"])


# ----------------------------------------------------------------------------------------------------------------------------------------------- the same words, made of parts
def test_the_uzbek_words_made_of_parts_are_the_old_words(world, now_4_nov):
    from tests.test_uz_c4_routes_pg import open_lesson

    day, lid = open_lesson(world, date(2026, 10, 29))
    body = {"lessonDate": day.isoformat(), "lessonId": lid, "status": "completed", "records": {str(s.id): "absent" for s in world.students}, "expectedVersion": 1, "confirmNobodyCame": False}
    r = person(world, world.owner, "uz").post(f"/api/v1/auth/org/groups/{world.group.id}/attendance", json=body)
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    question = ("Yakunlasangiz, dars oʻtkazilgan hisoblanadi: u oʻquvchilar uchun hisobga olinadi (paketli oʻquvchilarda paketdan 1 ta dars yechiladi) va oʻqituvchining oyligiga kiradi. "
                "Agar dars boʻlmagan boʻlsa, «Dars boʻlmadi» tugmasini bosing")
    assert detail["question"] == question and detail["message"] == f"Hech kim kelmadi. {question}"                  # the words of UZ-С4, as they were


def test_the_day_of_the_charge_in_uzbek_is_the_old_sentence(world, fixed_today):
    from tests.money1b_helpers import add, fresh_student, opening_world

    opening_world(world, fixed_today)
    uz = person(world, world.owner, "uz").get(f"{API}/org/groups/{world.group.id}/pay-from-default").json()
    ru = person(world, world.owner, "ru").get(f"{API}/org/groups/{world.group.id}/pay-from-default").json()
    day = date.fromisoformat(ru["default_pay_from"]).strftime("%d.%m.%Y")
    assert uz["text"] == f"Toʻlov boshlanishi: {day} — {uz['day_reason']}" and uz["day_reason"] in {"bugun guruhda dars bor", "guruhning eng yaqin darsi", "markazda hisob boshlanadigan kun", "yaqin kunlarda guruhda dars yoʻq"}
    done = add(world, fresh_student(world, "Новенький-uz"), client=person(world, world.owner, "uz"))["billing"]
    assert done["text"].startswith("Toʻlov boshlanishi: ") and not CYR.search(done["text"]) and done["text"].endswith(done["day_reason"])


# ----------------------------------------------------------------------------------------------------------------------------------------------- the frames of the lead: more real answers
def test_the_window_with_a_debt_and_a_sum_in_term_has_two_lines_each_its_own_caption(world, fixed_today):
    """Hand: the month starts on the 20th (the anchor is the day the student came: «Оплата с» 20.09 -> the periods 20.09-19.10 and 20.10-19.11), «today» 21.10, the term of 5 days: the first period is a DEBT (its term was
    until 25.09), the second is «к оплате» until 25.10: two lines, and the caption of each is the line itself (the word «Долг», «К оплате» and the sum stay in them)."""
    from tests.money1b_helpers import add, fresh_student, opening_world, slot

    opening_world(world, fixed_today, schedule=[slot("mon", 1, "2026-09-01"), slot("wed", 3, "2026-09-01"), slot("fri", 5, "2026-09-01")])
    got = {}
    for lang in ("ru", "uz"):
        billing = add(world, fresh_student(world, f"Двойной-{lang}"), client=person(world, world.owner, lang), pay_from="2026-09-20", dry_run=True)["billing"]
        dump("immediate_two_lines", lang, billing)
        got[lang] = billing["immediate"]
    for lang, imm in got.items():
        assert len(imm["lines"]) == len(imm["captions"]) == 2 and imm["captions"] == imm["lines"], imm
        assert imm["debt_amount"] > 0 and imm["due_amount"] > 0
    assert not any(CYR.search(x) for x in got["uz"]["captions"] + got["uz"]["lines"])


def test_two_students_with_one_term_and_different_sums_make_one_total(world, fixed_today):
    """Hand: Mon/Wed/Fri, «today» 21.10 (Wednesday: a lesson today), «Оплата с» 21.10, the term until 25.10 for both.  The first follows the price of the group (300 000 a month), the second has an individual price 188 000:
    different sums, the SAME term -> the caption «К оплате до 25.10» is one for both and the list «По ученикам» does not repeat it.  The answer is what the bulk route does: the answer of each student and the total of the
    server's own function over them (the bulk route has ONE price for everybody, so the two come from two probes of the same route)."""
    from src.auth import billing_start
    from tests.money1b_helpers import add, fresh_student, opening_world, slot

    opening_world(world, fixed_today, schedule=[slot("mon", 1, "2026-09-01"), slot("wed", 3, "2026-09-01"), slot("fri", 5, "2026-09-01")])
    for lang in ("ru", "uz"):
        client = person(world, world.owner, lang)
        a = add(world, fresh_student(world, f"Первый-{lang}"), client=client, pay_from="2026-10-21", dry_run=True)
        b = add(world, fresh_student(world, f"Второй-{lang}"), client=client, pay_from="2026-10-21", dry_run=True, price_override={"amount": 188_000, "reason": "Скидка по договору"})
        (ia, ib) = (a["billing"]["immediate"], b["billing"]["immediate"])
        assert ia["amount"] != ib["amount"] and ia["due_until"] == ib["due_until"] and ia["captions"] == ib["captions"] and len(ia["captions"]) == 1, (ia, ib)
        total = billing_start.immediate_total([ia, ib])
        if lang == "uz":          # the function ran outside a request: what the outgoing layer does at the exit of the route, here by hand (the pairs the same function wrote)
            from src.core.uz import runtime

            token = runtime.REG.set(pairs := {})
            try:
                total = billing_start.immediate_total([ia, ib])
            finally:
                runtime.REG.reset(token)
            total = {**total, **{key: ([pairs[x] for x in total[key]] if isinstance(total[key], list) else pairs[total[key]]) for key in ("lines", "captions", "text") if key != "text" or total[key] in pairs}}
        dump("immediate_two_students", lang, {"students": [{"student_id": "a", "billing": a["billing"]}, {"student_id": "b", "billing": b["billing"]}], "immediate_total": total})
        assert total["captions"] == (["Всего к оплате до 25.10"] if lang == "ru" else ["Jami 25.10 gacha toʻlanishi kerak"])


def test_the_block_of_the_debt_of_two_students_has_one_head_and_a_cause(world, fixed_today):
    """Hand: ``test_different_days_each_student_has_the_sentence_in_his_row`` of the pack Д-2б: two students, the pauses end on different days, one batch of openings 100 000 each: 200 000, the head has «(2 ученика)»,
    the cause is «деньги уже возвращены (возврат 12.11)» and the sentence of the pause is in the ROW of each student."""
    from datetime import date as D

    from tests.test_algo72_b2_pause_first_day_refund_pg import enrol, pay, put_pause, refund
    from tests.test_pay2_api_pg import membership

    g, s1, m1 = later_world(world, fixed_today, name="Аля")
    fixed_today(D(2026, 11, 12))
    s2 = enrol(world, fixed_today, g, "Боря")
    m2 = membership(world, s2, g)
    pay(world, m2, 300_000, D(2026, 11, 12))
    pay(world, m2, 144_000, D(2026, 11, 12))
    put_pause(world, m2, "2026-11-12", "2026-11-22")
    refund(world, m2, 177_000, expected=177_000, expect=201)
    fixed_today(D(2026, 11, 13))
    rows = person(world, world.owner, "ru").get(f"{API}/org/opening-balances").json()
    versions = {r["membership_id"]: r["version"] for grp in rows["groups"] for r in grp["memberships"]}
    items = [{"membership_id": str(m.id), "version": versions[str(m.id)], "debt_amount": 100_000, "debt_on": "2026-11-01"} for m in (m1, m2)]
    for lang in ("ru", "uz"):
        pre = person(world, world.owner, lang).post(f"{API}/org/opening-balances/batch/preview", json={"items": items, "reason": "Долг за прошлый курс"})
        assert pre.status_code == 200, pre.text
        block = pre.json()["issued"]
        dump("issued_two", lang, block)
        assert block["students"] == 2 and block["titleCause"]
        assert flat(block["titleHead"]) == ("Появится долг 200 000 сум у 2 учеников" if lang == "ru" else "Qarz paydo boʻladi: 200 000 soʻm (2 ta oʻquvchi)")
        assert all(line["periodText"] for line in block["lines"])
        words = [line[key] for line in block["lines"] for key in ("periodText", "reasonText", "kindText")]
        assert bool(CYR.search(" ".join(words))) == (lang == "ru"), words          # the words of every ROW of the block are Uzbek on this route too (they stayed Russian: found by the frame of the window)


def test_the_journal_of_a_month_without_payments_is_empty_in_both_languages(world, fixed_today):
    """«Поступления»: a click on the bar of a month in which nobody paid: the journal answer is EMPTY (the screen then says «В <месяце> оплат не было» / the words of the month by the WIDTH of the range)."""
    from tests.income2_helpers import income2_world
    from tests.test_pay2_api_pg import API as PAY_API

    income2_world(world)
    for lang in ("ru", "uz"):
        c = person(world, world.owner, lang)
        year = c.get(f"{PAY_API}/org/payments/income", params={"from": "2026-01-01", "to": "2026-12-31"})
        empty = c.get(f"{PAY_API}/org/payments/journal", params={"from": "2026-08-01", "to": "2026-08-31"})
        assert year.status_code == 200 and empty.status_code == 200, (year.text, empty.text)
        assert empty.json()["rows"] == []
        dump("income_overview_year", lang, year.json())
        dump("income_journal_empty", lang, empty.json())


def test_the_bulk_return_into_the_same_period_has_an_explicit_null_day_reason_for_the_return_and_a_reason_for_the_new_student(world, fixed_today):
    """The real answer for the screens (the drawer of the return): the student who comes BACK into the period that is already in the account (left Wed 25.11, back Thu 26.11) and a student who comes for the first time.
    Hand: the group Tue/Thu/Fri 600 000 a month, 12 lessons in November = 50 000 each; joined 02.11 (the first lesson 03.11), taken out Thu 26.11 after 9 lessons (3 5 6 10 12 13 17 19 20 24 = see ``om_at``), put back the same day.  The sentence of the return has
    ``day_reason`` = null (it is NOT a sentence about the day); the sentence of the first student has a reason."""
    from datetime import date as D

    from tests.money1b_helpers import fresh_student
    from tests.test_pay_tails_b1151_return_pg import left_on_25
    from tests.test_pay_tails_money_pg import forgive

    g, s = left_on_25(world, fixed_today)               # joined 02.11, taken out Wed 25.11 with a debt of 450 000 (see ``test_pay_tails_b1151_return_pg``), «today» is 25.11
    forgive(world, s, g, 50_000)                         # forgiven after the leaving: the leaving is not undone, the student comes back by the ordinary road (``leave_undo.undone`` false)
    first = fresh_student(world, "Первый")
    for lang in ("ru", "uz"):
        r = person(world, world.owner, lang).post(f"{API}/org/groups/{g.id}/students/bulk", params={"mode": "add", "dry_run": "true"}, json={"student_ids": [str(s.id), str(first.id)]})
        assert r.status_code == 200, r.text
        back, new = r.json()["students"]
        dump("bulk_return_same_period", lang, r.json())
        assert back["billing"]["day_reason"] is None and new["billing"]["day_reason"], (back["billing"], new["billing"])
        assert back["billing"]["text"] != new["billing"]["text"]
        assert back["billing"]["immediate"]["captions"] and len(back["billing"]["immediate"]["captions"]) == len(back["billing"]["immediate"]["lines"])
        assert bool(CYR.search(back["billing"]["text"])) == (lang == "ru") and back["leave_undo"]["undone"] is False and new["leave_undo"] is None
