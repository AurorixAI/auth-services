"""ALGO-78 S-V5 (IMPORT_NAMES_THEORY §8): the time of the preview of 500 rows (the limit of the file, SPEC 87) against 2000 cards of the centre and of the write of 300 rows, with the names written in another way.

The numbers depend on the load of the machine: the test is marked ``load`` and is not in the general run (rule 206).  Run alone: ``scripts/test_fast.sh -m load tests/test_import_names_load_pg.py -s``;
``NAMES_LOAD_REPORT=<file>`` writes the numbers to a file (a worker does not show the output).  The bound of the theory: the preview grows by 0.1 s at most against the run before the rule."""
import json
import os
import time

import pytest

from tests.import_q_helpers import empty, preview, put_answer, send
from tests.test_import_existing_group_pg import book, build_d0, clock, needs_pg, pg_session  # noqa: F401

pytestmark = [needs_pg, pytest.mark.load, pytest.mark.time_limit(1800)]
LASTS = "Абдуллаев Бекмуратов Валиев Гафуров Дадабоев Ержанов Жураев Зокиров Исмоилов Каюмов Латипов Мирзаев Назаров Очилов Пулатов Расулов Сатторов Турсунов Умаров Фозилов".split()
FIRSTS = "Азиз Бахтиёр Вали Гулом Дилшод Эркин Жасур Зафар Икром Камол Ломон Мансур Нодир Олим Парвиз".split()
LETTERS = "абвгдежзиклмнопрстуфхцчшэюя"
LATIN = dict(zip("абвгдежзиклмнопрстуфхцчшэюяё", ["a", "b", "v", "g", "d", "e", "j", "z", "i", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "x", "ts", "ch", "sh", "e", "yu", "ya", "yo"]))


def tail(i):
    out = ""
    while True:
        out = LETTERS[i % len(LETTERS)] + out
        i //= len(LETTERS)
        if i == 0:
            return out


def name_of(i):
    return LASTS[i % len(LASTS)], FIRSTS[(i // len(LASTS)) % len(FIRSTS)] + tail(i // (len(LASTS) * len(FIRSTS)))


def latin(text):
    return "".join(LATIN.get(c.lower(), c) for c in text).capitalize()


def rows_of(start, count, style):
    out = []
    for i in range(start, start + count):
        last, first = name_of(i)
        if style == "latin":
            last, first = latin(last), latin(first)
        out.append([last, first, 7, None, f"{'Г' if style == 'ru' else 'Л'}-{(i - start) // 30 + 1}"])
    return out


def groups_of(prefix, count):
    return [[f"{prefix}-{g + 1}", 7, None, 60] for g in range(-(-count // 30))]


def test_the_preview_of_500_rows_against_2000_cards_and_the_write_of_300_rows(pg_session, clock):
    clock.set("2026-10-21 14:00")
    w = build_d0(pg_session, "names_load", with_history=False)
    for part in range(4):      # 2000 cards of the centre: four files of 500 rows (the limit), the Russian writing
        sent = send(w, "commit", book(groups_of("Г", 500), rows_of(part * 500, 500, "ru")))
        assert sent.status_code == 200 and sent.json()["ok"] is True, sent.text[:300]
    # the file: 250 old pupils of the centre written in Latin, 250 new ones
    data = book(groups_of("Л", 500), rows_of(0, 250, "latin") + rows_of(5000, 250, "latin"))
    t = time.time()
    pv = preview(w, data)
    numbers = {"preview_500_x_2000": round(time.time() - t, 2), "asked": len(pv["review"]), "situations": {s["key"]: s["count"] for s in pv["situations"]}}
    d = empty()
    for e in pv["review"][:300]:
        if e["view"] == "compare":
            put_answer(d, e["row"], key=e["row_key"], who="new")
    small = book(groups_of("Л", 300), rows_of(0, 150, "latin") + rows_of(7000, 150, "latin"))
    pv2 = preview(w, small)
    d = empty()
    for e in pv2["review"]:
        if e["view"] == "compare":
            put_answer(d, e["row"], key=e["row_key"], who="new")
    d["plan_token"] = pv2["plan_token"]
    t = time.time()
    cm = send(w, "commit", small, d).json()
    numbers["write_300"] = round(time.time() - t, 2)
    numbers["write_ok"] = cm["ok"]
    print("\nNAMES_LOAD " + json.dumps(numbers, ensure_ascii=False))
    report = os.environ.get("NAMES_LOAD_REPORT")
    if report:
        with open(report, "a", encoding="utf-8") as f:
            f.write(json.dumps(numbers, ensure_ascii=False) + "\n")
