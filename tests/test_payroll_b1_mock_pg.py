"""PAYROLL-MONTH B1: the world of the owner's mock (``payroll_b1_mock``): the numbers of Kamol's November in BOTH bases (718 750 / 756 250, by hand in the head of the builder) and the export of the REAL answers
for the screens (Б8, LESSONS 178): with ``PAYROLL_B1_ANSWERS_DIR`` set the test writes every answer as a file and a README (file -> state -> route); always it checks the numbers it promises."""
import json
import os
from pathlib import Path

import pytest

from tests.payroll_b1_helpers import basis_body, calc
from tests.payroll_b1_mock import HELD_TOTAL, ORG, PAID_TOTAL, build_mock, live_november
from tests.ops_helpers import clock, client, needs_pg, pg_session  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]
OUT = os.environ.get("PAYROLL_B1_ANSWERS_DIR")
KAMOL = "Эргашев Камол"


class Dump:
    """Writes the answers to a folder when asked; the README is the table of what each file is."""

    def __init__(self):
        self.rows = []
        self.root = Path(OUT) if OUT else None

    def json(self, folder: str, name: str, state: str, route: str, r, code: int = 200):
        assert r.status_code == code, (name, r.status_code, r.text[:300])
        self.rows.append((f"{folder}/{name}", state, route))
        if self.root:
            path = self.root / folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(r.json(), ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        return r.json()

    def binary(self, folder: str, name: str, state: str, route: str, r):
        assert r.status_code == 200 and len(r.content) > 1000, (name, r.status_code)
        self.rows.append((f"{folder}/{name}", state, route))
        if self.root:
            path = self.root / folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(r.content)

    def readme(self):
        if not self.root:
            return
        lines = ["# Настоящие ответы сервера, выкладка В1 «Основа зарплаты» (27.11.2026)", "",
                 "Выгружено тестом `tests/test_payroll_b1_mock_pg.py` (`PAYROLL_B1_ANSWERS_DIR`): ответы настоящих ручек на настоящих данных, без правок руками. Мир: центр «Алго Тест», владелец Валиев Рустам, преподаватель "
                 "Эргашев Камол (Группа 50 %, Индивидуально 60 %, делитель 12), замена Ли Сергей; «Математика 7» (пн и пт, девять учеников, 450 000: ученик на уроке = 18 750; девятый ученик заплатил 75 000 — его уроки с 06.11 "
                 "не оплачены) и «Азизов» (индивидуально, 500 000: урок = 25 000). Сегодня чт 26.11.2026, 12:00. Ноябрь Камола: `paid` — 718 750, `held` — 756 250 (разница 37 500 = 2 × 18 750 за девятого ученика 06.11 и 13.11).", "",
                 "**Имена полей (В1, правка Б9):** основа МЕСЯЦА — `pay_basis` (`paid` | `held`) и `pay_basis_words` («за оплаченные уроки» / «за все проведённые уроки») в ответах списка месяца, расчёта, ведомости (и в списке ведомостей) и «Моей зарплаты»; "
                 "в ответе ведомости `payout.basis` (`fresh` | `saved`) — другое, имя то же прежнее; в настройке `GET /org/payroll/basis` поле `basis` — действующее значение настройки. Слова основы показывает экран с сервера, сам не собирает.", "",
                 "**Окно смены основы (`GET/PUT /org/payroll/basis`):** поле `change_immediate` и готовая фраза `change_text`. Пока по зарплате ничего не записано (нет ни ведомости, ни выплаты) выбор действует СРАЗУ и его можно исправить: "
                 "«Начнёт действовать сразу: по зарплате ещё ничего не записано.» (`unset/basis.json`, `unset/first_choice_corrected.json`; в журнале вид `corrected`: «исправлен первый выбор»). Как только есть ведомость или выплата — смена «со следующего месяца»: "
                 "«Начнёт действовать с декабря 2026 — со следующего месяца. Ноябрь 2026 и закрытые месяцы считаются по прежнему правилу.» (`change/basis_pending.json`, `paid/basis.json`).", "",
                 "**Запись основы с ожиданием увиденного (пачка 2, Б10):** `PUT /org/payroll/basis` принимает `{basis, expected: {basis, pending_from, change_immediate}}` (то, что владелец видел; без `expected` или с мусором в `expected.basis` — 422, `unset/put_without_expected_422.json`, `unset/put_expected_basis_junk_422.json`). Настройка уже другая — 409 `PAYROLL_BASIS_CHANGED` с фразой «Настройку уже изменили: проверьте и выберите ещё раз» и полным ответом чтения в `detail.current` (`unset/put_step_already_chosen_409.json`, `change/put_stale_immediate_409.json`). Отмена ожидающей смены — `DELETE /org/payroll/basis/pending?from=ГГГГ-ММ` (`change/basis_pending_cancelled.json`; смены уже нет — 409 с текущим состоянием, `change/cancel_after_change_409.json`). Значение основы, не из допустимых, — 422 `POLICY_VALUE_INVALID` (`unset/put_value_invalid_422.json`). Готовые фразы строки настройки в ответе чтения: `since_line`, `pending_line`, `cancel_label`, `step_hint` (экран их не собирает).", "",
                 "| Файл | Состояние | Ручка |", "|---|---|---|"]
        lines += [f"| `{f}` | {s} | `{r}` |" for f, s, r in self.rows]
        (self.root / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def dump_basis_window(owner, P) -> tuple:
    """``(change_immediate, change_text)`` of the settings of a centre that has not chosen: the window says «сразу»."""
    d = owner.get(f"{P}/basis").json()
    return d["change_immediate"], d["change_text"]


def teacher_row(overview: dict, name_part: str) -> dict:
    return next(t for t in overview["teachers"] if name_part in (t["teacher_name"] or ""))


@pytest.mark.parametrize("basis, total, math, li", [
    # Kamol's November (by hand, see the head of the builder): paid 718 750 (Math 618 750 + Azizov 100 000), held 756 250 (Math 656 250 + Azizov 100 000).
    # The substitute Ли С. (16.11, nine present, the ninth not paid): paid 8 x 18 750 = 150 000, held 9 x 18 750 = 168 750.
    ("paid", PAID_TOTAL, 618_750, 150_000),
    ("held", HELD_TOTAL, 656_250, 168_750),
])
def test_the_world_of_the_mock_both_bases(pg_session, clock, basis, total, math, li):
    w, g_math, g_az, people, members, aziz = build_mock(pg_session, clock, basis)
    live_november(w, g_math, g_az, people, members, aziz)
    sheet = calc(w)
    assert sheet["total_amount"] == total
    blocks = {b["group_name"]: b["total_amount"] for b in sheet["groups"]}
    assert blocks == {"Математика 7": math, "Азизов (индивидуально)": 100_000}
    assert calc(w, teacher=w.B)["total_amount"] == li
    overview = client(w, "owner").get(f"{ORG}/payroll/months/2026-11").json()
    row = teacher_row(overview, "Эргашев")
    assert (row["warnings"]["open_lessons"], row["warnings"]["unconfirmed_cancellations"], row["undecided_lessons"]) == (1, 1, 1)
    assert (overview["pay_basis"], row["warnings"]["unpaid"], row["warnings"]["unpaid_students"]) == (basis, (2 if basis == "paid" else 0), (1 if basis == "paid" else 0))


def test_export_of_the_real_answers_for_the_screens(pg_session, clock):
    dump = Dump()
    P = f"{ORG}/payroll"
    # ---- a centre that has not chosen
    w, g_math, g_az, people, members, aziz = build_mock(pg_session, clock, "paid")
    from src.models.auth import Organization

    org = pg_session.get(Organization, w.org.id)
    org.settings = {k: v for k, v in (org.settings or {}).items() if k != "policy"}                 # the world is built with a choice; THIS copy is the centre that has not chosen yet
    pg_session.commit()
    owner = client(w, "owner")
    dump.json("unset", "basis.json", "ничего не выбрано", "GET /org/payroll/basis", owner.get(f"{P}/basis"))
    for name, state, route, r in (
        ("month_list.json", "список месяца", "GET /org/payroll/months/2026-11", owner.get(f"{P}/months/2026-11")),
        ("calculate.json", "расчёт месяца", "POST /org/payroll/months/2026-11/calculate", owner.post(f"{P}/months/2026-11/calculate", json={})),
        ("save_sheet.json", "создание ведомости", "POST /org/payroll/sheets", owner.post(f"{P}/sheets", json={"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": "x"})),
        ("sheets_list.json", "список ведомостей", "GET /org/payroll/sheets", owner.get(f"{P}/sheets")),
        ("month_excel.json", "Excel месяца", "GET /org/payroll/months/2026-11/export.xlsx", owner.get(f"{P}/months/2026-11/export.xlsx")),
        ("payout.json", "выплата", "POST /org/payroll/sheets/{id}/payouts", owner.post(f"{P}/sheets/00000000-0000-4000-8000-000000000001/payouts", json={"amount": 1000, "paid_on": "2026-11-26", "method": "cash"})),
    ):
        dump.json("unset", name, f"{state}: отказ, суммы нет", route, r, 409)
    teacher = client(w, "A")
    dump.json("unset", "my_payroll_month.json", "«Моя зарплата», месяц: отказ для преподавателя", "GET /org/me/payroll?month=2026-11", teacher.get(f"{ORG}/me/payroll", params={"month": "2026-11"}), 409)
    dump.json("unset", "my_payroll_months.json", "«Моя зарплата», список: отказ для преподавателя", "GET /org/me/payroll/months", teacher.get(f"{ORG}/me/payroll/months"), 409)
    dump.json("unset", "settings.json", "настройки зарплаты открыты (делитель)", "GET /org/payroll/settings", owner.get(f"{P}/settings"))
    dump.json("unset", "removal_impact.json", "увольнение преподавателя: зарплатной части нет", "GET /org/members/{id}/removal-impact", owner.get(f"{ORG}/members/{w.member('A').id}/removal-impact"))
    dump.json("unset", "refused_admin.json", "администратору зарплата закрыта (403, как раньше)", "GET /org/payroll/months/2026-11", client(w, "admin").get(f"{P}/months/2026-11"), 403)
    assert dump_basis_window(owner, P) == (True, "Начнёт действовать сразу: по зарплате ещё ничего не записано.")
    unset_seen = basis_body(owner, "paid")["expected"]                                                  # what the owner saw on the step: nothing chosen, «сразу»
    dump.json("unset", "put_without_expected_422.json", "запись основы без `expected` (что владелец видел): отказ 422", "PUT /org/payroll/basis", owner.put(f"{P}/basis", json={"basis": "held"}), 422)
    dump.json("unset", "put_expected_basis_junk_422.json", "запись основы, где в `expected.basis` мусор (не `paid` / `held` / null): отказ 422", "PUT /org/payroll/basis",
              owner.put(f"{P}/basis", json={"basis": "held", "expected": {**unset_seen, "basis": "junk"}}), 422)
    bad = dump.json("unset", "put_value_invalid_422.json", "запись недопустимого значения основы: отказ 422 POLICY_VALUE_INVALID", "PUT /org/payroll/basis",
                    owner.put(f"{P}/basis", json={"basis": "both", "expected": unset_seen}), 422)
    assert bad["detail"]["code"] == "POLICY_VALUE_INVALID"
    first = dump.json("unset", "first_choice.json", "первый выбор: «за все проведённые уроки» (действует на все месяцы)", "PUT /org/payroll/basis", owner.put(f"{P}/basis", json={"basis": "held", "expected": unset_seen}))
    stale_step = dump.json("unset", "put_step_already_chosen_409.json", "шаг выбора, когда основу уже выбрал другой владелец (в `expected` «не выбрано»): отказ 409 PAYROLL_BASIS_CHANGED с текущим состоянием",
                           "PUT /org/payroll/basis", owner.put(f"{P}/basis", json={"basis": "paid", "expected": unset_seen}), 409)
    assert stale_step["detail"]["code"] == "PAYROLL_BASIS_CHANGED" and stale_step["detail"]["current"]["basis"] == "held"
    assert (first["basis"], first["since"], first["pending"], first["change_immediate"]) == ("held", None, None, True)
    corrected = dump.json("unset", "first_choice_corrected.json", "исправление первого выбора, пока по зарплате ничего не записано: «за оплаченные уроки» действует СРАЗУ (смены «с декабря» нет)", "PUT /org/payroll/basis", owner.put(f"{P}/basis", json=basis_body(owner, "paid")))
    assert (corrected["basis"], corrected["pending"], corrected["change_immediate"], corrected["change_text"]) == ("paid", None, True, "Начнёт действовать сразу: по зарплате ещё ничего не записано.")
    dump.json("unset", "basis_history_after_correction.json", "журнал: первый выбор и его исправление (вид corrected)", "GET /org/payroll/basis/history", owner.get(f"{P}/basis/history"))
    # ---- the two bases on the same world
    for basis in ("paid", "held"):
        w, g_math, g_az, people, members, aziz = build_mock(pg_session, clock, basis)
        ids = live_november(w, g_math, g_az, people, members, aziz)
        owner, teacher = client(w, "owner"), client(w, "A")
        month = dump.json(basis, "month_list.json", f"список месяца, ноябрь на {basis}", "GET /org/payroll/months/2026-11", owner.get(f"{P}/months/2026-11"))
        assert month["pay_basis"] == basis
        calculated = dump.json(basis, "calculate_kamol.json", "расчёт Камола", "POST /org/payroll/months/2026-11/calculate", owner.post(f"{P}/months/2026-11/calculate", json={"teacher_ids": [str(w.A.id)]}))
        assert calculated["sheets"][0]["total_amount"] == (PAID_TOTAL if basis == "paid" else HELD_TOTAL)
        dump.json(basis, "calculate_li.json", "расчёт Ли С. (замена 16.11)", "POST /org/payroll/months/2026-11/calculate", owner.post(f"{P}/months/2026-11/calculate", json={"teacher_ids": [str(w.B.id)]}))
        body = {"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": calculated["sheets"][0]["source_fingerprint"], "confirm_open_lessons": True}
        if basis == "held":
            tick = dict(body, line_overrides=[{"membership_id": str(members[8].id), "include_unpaid": True}])
            dump.json(basis, "tick_refused.json", "отметка «начислить» в месяце на held: отказ", "POST /org/payroll/sheets", owner.post(f"{P}/sheets", json=tick), 409)
        saved = dump.json(basis, "sheet_saved.json", "ведомость сохранена (черновик: месяц идёт)", "POST /org/payroll/sheets", owner.post(f"{P}/sheets", json=body), 201)
        dump.json(basis, "sheet_get.json", "ведомость", "GET /org/payroll/sheets/{id}", owner.get(f"{P}/sheets/{saved['id']}"))
        dump.json(basis, "sheets_list.json", "список ведомостей", "GET /org/payroll/sheets?month=2026-11", owner.get(f"{P}/sheets", params={"month": "2026-11"}))
        payout = dump.json(basis, "payout_created.json", "выплата 300 000 (аванс 15.11 по макету)", "POST /org/payroll/sheets/{id}/payouts",
                           owner.post(f"{P}/sheets/{saved['id']}/payouts", json={"amount": 300_000, "paid_on": "2026-11-26", "method": "cash"}), 201)
        assert payout is not None
        dump.json(basis, "month_list_with_sheet.json", "список месяца после сохранения и выплаты", "GET /org/payroll/months/2026-11", owner.get(f"{P}/months/2026-11"))
        dump.json(basis, "my_payroll_month.json", "«Моя зарплата» Камола, ноябрь (идёт)", "GET /org/me/payroll?month=2026-11", teacher.get(f"{ORG}/me/payroll", params={"month": "2026-11"}))
        dump.json(basis, "my_payroll_months.json", "«Моя зарплата», список месяцев", "GET /org/me/payroll/months", teacher.get(f"{ORG}/me/payroll/months"))
        dump.binary(basis, "export_sheet.xlsx", "Excel ведомости Камола", "GET /org/payroll/sheets/{id}/export.xlsx", owner.get(f"{P}/sheets/{saved['id']}/export.xlsx"))
        dump.binary(basis, "export_month.xlsx", "Excel месяца", "GET /org/payroll/months/2026-11/export.xlsx", owner.get(f"{P}/months/2026-11/export.xlsx"))
        dump.json(basis, "basis.json", f"настройка: действует {basis}", "GET /org/payroll/basis", owner.get(f"{P}/basis"))
        assert ids["extra_paid"] and ids["extra_waiting"]
        if basis == "paid":
            # ---- the choice «held from December»: November stays paid in every answer
            old_immediate = {"basis": "paid", "pending_from": None, "change_immediate": True}                  # what the window showed BEFORE the first sheet was saved: «сразу»
            stale = dump.json("change", "put_stale_immediate_409.json", "запись под устаревшим «сразу» (после первой ведомости смена идёт со следующего месяца): отказ 409 PAYROLL_BASIS_CHANGED с текущим состоянием",
                              "PUT /org/payroll/basis", owner.put(f"{P}/basis", json={"basis": "held", "expected": old_immediate}), 409)
            assert stale["detail"]["code"] == "PAYROLL_BASIS_CHANGED" and stale["detail"]["current"]["change_immediate"] is False and stale["detail"]["current"]["pending"] is None
            pending = dump.json("change", "basis_pending.json", "выбрано «за все проведённые уроки» со следующего месяца: действует paid, ждёт смена с декабря 2026 (в центре уже есть ведомость и выплата: окно «со следующего месяца»)", "PUT /org/payroll/basis", owner.put(f"{P}/basis", json=basis_body(owner, "held")))
            assert (pending["basis"], pending["pending"]["from_month"], pending["change_immediate"]) == ("paid", "2026-12", False) and pending["change_text"].startswith("Начнёт действовать с декабря 2026 — со следующего месяца.")
            dump.json("change", "basis_history.json", "журнал выбора основы", "GET /org/payroll/basis/history", owner.get(f"{P}/basis/history"))
            cancelled = dump.json("change", "basis_pending_cancelled.json", "«Отменить смену с декабря 2026»: отдельная ручка, ожидающей смены нет", "DELETE /org/payroll/basis/pending?from=2026-12", owner.delete(f"{P}/basis/pending", params={"from": "2026-12"}))
            assert (cancelled["pending"], cancelled["pending_line"], cancelled["cancel_label"]) == (None, None, None)
            owner.put(f"{P}/basis", json=basis_body(owner, "held"))                                             # the change waits again (the next files are the month after it)
            clock.set("2026-12-02 12:00")
            dump.json("change", "basis_after_change.json", "02.12: смена вступила в силу", "GET /org/payroll/basis", owner.get(f"{P}/basis"))
            stale_cancel = dump.json("change", "cancel_after_change_409.json", "«Отменить» после вступления смены в силу: отказ 409 PAYROLL_BASIS_CHANGED, новая смена не создаётся", "DELETE /org/payroll/basis/pending?from=2026-12",
                                     owner.delete(f"{P}/basis/pending", params={"from": "2026-12"}), 409)
            assert stale_cancel["detail"]["code"] == "PAYROLL_BASIS_CHANGED" and stale_cancel["detail"]["current"]["pending"] is None and stale_cancel["detail"]["current"]["basis"] == "held"
            nov = dump.json("change", "month_list_2026-11_after_change.json", "ноябрь после смены: по-прежнему paid", "GET /org/payroll/months/2026-11", owner.get(f"{P}/months/2026-11"))
            dec = dump.json("change", "month_list_2026-12.json", "декабрь: held", "GET /org/payroll/months/2026-12", owner.get(f"{P}/months/2026-12"))
            assert (nov["pay_basis"], dec["pay_basis"]) == ("paid", "held")
            dump.json("change", "my_payroll_months_after_change.json", "«Моя зарплата» Камола после смены: ноябрь paid, декабрь held", "GET /org/me/payroll/months", teacher.get(f"{ORG}/me/payroll/months"))
            dump.json("change", "sheets_list_after_change.json", "ведомость ноября после смены остаётся paid", "GET /org/payroll/sheets", owner.get(f"{P}/sheets"))
            clock.set("2026-11-26 12:00")
    dump.readme()
