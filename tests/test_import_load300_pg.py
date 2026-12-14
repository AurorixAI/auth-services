"""ALGO-80 step 5 / SPEC 43.6: a file of 300 rows (10 groups, 70 % with a phone, 3 pairs of namesakes) - the time and the queries of the preview, of the repeat with the answers and of the write, the size of the answer.

An ABSOLUTE bound of time depends on the load of the machine: the test is marked ``load`` and is not in the general run (rule 206).  Run alone: ``scripts/test_fast.sh -m load tests/test_import_load300_pg.py -s`` (the numbers are printed; ``LOAD300_REPORT=<file>`` writes them to a file).
The bounds of 43.6 on a Mac: the preview and the repeat <= 2 s, the write <= 30 s; a larger number is not fixed here - it is told to the lead."""
import json
import os
import time

import pytest
from sqlalchemy import event

from tests.import_q_helpers import empty, preview, put_answer, send
from tests.test_import_existing_group_pg import book, build_d0, clock, needs_pg, pg_session  # noqa: F401

pytestmark = [needs_pg, pytest.mark.load, pytest.mark.time_limit(600)]

LASTS = ["Абдуллаев", "Бекмуратов", "Валиев", "Гафуров", "Дадабоев", "Ержанов", "Жураев", "Зокиров", "Исмоилов", "Каюмов", "Латипов", "Мирзаев", "Назаров", "Очилов", "Пулатов", "Расулов", "Сатторов", "Турсунов", "Умаров", "Фозилов"]
FIRSTS = ["Азиз", "Бахтиёр", "Вали", "Гулом", "Дилшод", "Эркин", "Жасур", "Зафар", "Икром", "Камол", "Ломон", "Мансур", "Нодир", "Олим", "Парвиз"]


def file_of_300(w):
    groups = [[f"Г-{g + 1}", 7, None, 40] for g in range(10)]
    rows = []
    for i in range(300):
        last, first = LASTS[i % len(LASTS)], FIRSTS[(i // len(LASTS)) % len(FIRSTS)]
        phone = f"+998 90 {100 + i // 10:03d} {i % 100:02d} {i // 3 % 100:02d}" if i % 10 < 7 else None      # 70 % have a phone
        rows.append([last, first, 7, phone, f"Г-{i // 30 + 1}"])
    for k in range(3):      # three pairs of namesakes: the same name, no phone, two groups
        rows[10 * k + 1][:2] = rows[10 * k + 2][:2] = LASTS[k], "Тёзка" + str(k)
        rows[10 * k + 1][3] = rows[10 * k + 2][3] = None
    return groups, rows


def counted(fn):
    def run(w):
        counter, engine = [], w.db.get_bind()

        def spy(*_a):
            counter.append(1)

        event.listen(engine, "before_cursor_execute", spy)
        t0 = time.time()
        try:
            out = fn()
        finally:
            event.remove(engine, "before_cursor_execute", spy)
        return out, time.time() - t0, len(counter)
    return run


def measure(w, data, who="admin"):
    """The preview, the repeat of the preview with every question answered (a new student) and the write: ``(numbers, bodies)``."""
    numbers: dict = {}
    pv, numbers["preview"], numbers["preview_queries"] = counted(lambda: preview(w, data, None, who))(w)
    d = empty()
    for e in pv["review"]:
        if e["view"] == "compare" and e["chosen"] is None:
            put_answer(d, e["row"], key=e["row_key"], who="new")
        elif e["second"] is not None and e["second"]["chosen"] is None:
            put_answer(d, e["row"], key=e["row_key"], second_group="skip")
    d["plan_token"] = pv["plan_token"]
    pv2, numbers["repeat"], numbers["repeat_queries"] = counted(lambda: preview(w, data, d, who))(w)
    assert pv2["counts"]["students_pending"] == 0 and pv2["counts"]["students_total"] == 300
    cm, numbers["write"], numbers["write_queries"] = counted(lambda: send(w, "commit", data, d, who).json())(w)
    assert cm["ok"] is True and cm["counts"]["students_enrolled"] + cm["counts"]["students_skipped"] + cm["counts"]["students_unchanged"] == 300, cm["counts"]
    numbers["kb"] = {name: round(len(json.dumps(body, ensure_ascii=False).encode("utf-8")) / 1024) for name, body in (("preview", pv), ("repeat", pv2), ("write", cm))}
    numbers["asked_rows"] = len(pv["review"])
    numbers["counts"] = {k: cm["counts"][k] for k in ("students_enrolled", "students_new", "students_skipped", "students_unchanged")}
    return numbers


def test_a_file_of_300_rows_the_time_and_the_queries_of_the_preview_the_repeat_and_the_write(pg_session, clock):
    """The first upload (300 new students, 10 groups the file creates) and the same file again (300 students of the centre, every row «already in the group» by the matching)."""
    clock.set("2026-10-21 14:00")
    w = build_d0(pg_session, "load300", with_history=False)
    groups, rows = file_of_300(w)
    data = book(groups, rows)
    first = measure(w, data)
    second = measure(w, data)
    for name, numbers in (("first upload", first), ("the same file again", second)):
        print(f"\nLOAD300 {name}: " + json.dumps(numbers, ensure_ascii=False))
    report = os.environ.get("LOAD300_REPORT")      # the numbers are written to a file as well: the workers of the run do not show the output of a test
    if report:
        with open(report, "a", encoding="utf-8") as f:
            f.write(json.dumps({"first": first, "again": second}, ensure_ascii=False) + "\n")
    for numbers in (first, second):
        assert numbers["preview"] <= 2 and numbers["repeat"] <= 2 and numbers["write"] <= 30, numbers
