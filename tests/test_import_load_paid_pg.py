"""ALGO-80 step 5 / SPEC 51.2 (а): a file of 300 and of the limit (``MAX_IMPORT_ROWS``, 500 since SPEC 87; it was 1000, 2000) WITH the columns «Оплачено до» and «Долг» (the owner, the accounting is open, the groups have a price and a schedule - the path of ``IssuedWatch`` and of the opening
balances is walked, which the file of 43.6 without the columns did not): the time and the queries of the preview, of the repeat of the preview with every answer, and of the write; the size of every answer.

The numbers depend on the load of the machine: the test is marked ``load`` and is not in the general run (rule 206).  Run alone, ``LOAD_PAID_REPORT=<file>`` writes the numbers to the file (the output of a worker is not shown):
``scripts/test_fast.sh -m load tests/test_import_load_paid_pg.py -s``.  The bound of the write is 30 s (the timeout of nginx for ``/api/v1/auth/``): a larger number is NOT fixed here - it is told to the lead (SPEC 51.2)."""
import json
import os
import time
from datetime import date, timedelta
from io import BytesIO

import pytest
from openpyxl import Workbook
from sqlalchemy import event

from src.auth.import_limits import MAX_IMPORT_ROWS
from tests.import_q_helpers import empty, put_answer
from tests.money1b_helpers import MWF, set_schedule
from tests.pg_world import give_group_price, make_group, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import fixed_today, owner, settings_block  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.load, pytest.mark.time_limit(1800)]
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TODAY = date(2026, 10, 21)
LASTS = ["Абдуллаев", "Бекмуратов", "Валиев", "Гафуров", "Дадабоев", "Ержанов", "Жураев", "Зокиров", "Исмоилов", "Каюмов", "Латипов", "Мирзаев", "Назаров", "Очилов", "Пулатов", "Расулов", "Сатторов", "Турсунов", "Умаров", "Фозилов"]
FIRSTS = ["Азиз", "Бахтиёр", "Вали", "Гулом", "Дилшод", "Эркин", "Жасур", "Зафар", "Икром", "Камол", "Ломон", "Мансур", "Нодир", "Олим", "Парвиз"]
LETTERS = "абвгдежзиклмнопрстуфхцчшэюя"


def suffix(i: int) -> str:
    """A unique tail of a first name (letters only): the names of the rows of a file differ by it."""
    out = ""
    while True:
        out = LETTERS[i % len(LETTERS)] + out
        i //= len(LETTERS)
        if i == 0:
            return out


def the_file(w, n: int):
    """``n`` rows in groups of 30: 70 % with a phone, 3 pairs of namesakes (no phone, two groups), every row has «оплачено до» (a day from 25.10 to 20.12), every third also a debt (a day before the accounting start)."""
    groups = [make_group(w.db, w.org, w.teacher, f"Г-{g + 1}") for g in range(-(-n // 30))]
    for g in groups:
        set_schedule(w, MWF, g)
        give_group_price(w.db, g, 300_000, valid_from=date(2026, 1, 1))
    wb = Workbook()
    wb.remove(wb.active)
    sheet = wb.create_sheet("Группы")
    sheet.append(["Название группы*", "Класс (1-11)", "Email учителя", "Макс. учеников"])
    sheet = wb.create_sheet("Ученики")
    sheet.append(["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"])
    rows = []
    for i in range(n):
        last, first = LASTS[i % len(LASTS)], FIRSTS[(i // len(LASTS)) % len(FIRSTS)] + suffix(i // (len(LASTS) * len(FIRSTS)))
        phone = f"+998 90 {100 + i // 10:03d} {i % 100:02d} {i // 3 % 100:02d}" if i % 10 < 7 else None
        paid = TODAY + timedelta(days=4 + i % 55)
        debt = 150_000 + 10_000 * (i % 20) if i % 3 == 0 else None
        rows.append([last, first, 7, phone, f"Г-{i // 30 + 1}", None, paid, debt, date(2026, 8, 20) if debt else None])
    for k in range(3):
        rows[10 * k + 1][:2] = rows[10 * k + 2][:2] = LASTS[k], "Тёзка" + str(k)
        rows[10 * k + 1][3] = rows[10 * k + 2][3] = None
    for row in rows:
        sheet.append(row)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def counted(w, fn):
    queries, engine = [], w.db.get_bind()

    def spy(*_a):
        queries.append(1)

    event.listen(engine, "before_cursor_execute", spy)
    t0 = time.time()
    try:
        out = fn()
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    return out, round(time.time() - t0, 2), len(queries)


def kb(body) -> int:
    return round(len(json.dumps(body, ensure_ascii=False).encode("utf-8")) / 1024)


@pytest.mark.parametrize("n", [300, MAX_IMPORT_ROWS])
def test_a_file_with_payments_and_debts_the_time_and_the_queries_of_the_preview_the_repeat_and_the_write(n, world, fixed_today):
    w = world
    fixed_today(TODAY)
    settings_block(w, accounting_start_date="2026-09-01", billing_anchor="fixed_day", billing_day=1)
    data = the_file(w, n)
    c = owner(w)

    def post(kind, decisions):
        payload = {"data": {"decisions": json.dumps(decisions)}} if decisions is not None else {}
        return c.post(f"/api/v1/auth/org/import/{kind}", files={"file": ("import.xlsx", data, MIME)}, **payload)

    numbers = {"rows": n}
    r, numbers["preview_s"], numbers["preview_queries"] = counted(w, lambda: post("preview", None))
    assert r.status_code == 200, r.text[:300]
    pv = r.json()
    assert pv["ok"] is True, [(i["row"], i["message"][:120]) for i in pv["issues"] if i["level"] == "error"][:3]
    assert pv["counts"]["openings"] >= n // 2, pv["counts"]
    d = empty()
    for e in pv["review"]:
        if e["view"] == "compare" and e["chosen"] is None:
            put_answer(d, e["row"], key=e["row_key"], who="new")
    d["plan_token"] = pv["plan_token"]
    r, numbers["repeat_s"], numbers["repeat_queries"] = counted(w, lambda: post("preview", d))
    pv2 = r.json()
    assert r.status_code == 200 and pv2["counts"]["students_pending"] == 0 and pv2["counts"]["students_total"] == n, pv2["counts"]
    r, numbers["write_s"], numbers["write_queries"] = counted(w, lambda: post("commit", d))
    cm = r.json()
    assert r.status_code == 200 and cm["ok"] is True, str(cm.get("issues"))[:400]
    numbers["kb"] = {"preview": kb(pv), "repeat": kb(pv2), "write": kb(cm)}
    numbers["counts"] = {k: cm["counts"][k] for k in ("students_enrolled", "students_new", "students_skipped", "students_unchanged", "openings")}
    numbers["asked_rows"] = len(pv["review"])
    assert sum(numbers["counts"][k] for k in ("students_enrolled", "students_skipped", "students_unchanged")) == n, numbers
    print(f"\nLOADPAID {n}: " + json.dumps(numbers, ensure_ascii=False))
    report = os.environ.get("LOAD_PAID_REPORT")
    if report:
        with open(report, "a", encoding="utf-8") as f:
            f.write(json.dumps(numbers, ensure_ascii=False) + "\n")
    assert numbers["write_s"] <= 30 or n > 300, numbers      # the bound of nginx (30 s) is asked for the file of 300; for the 1000 it is a number for the lead
