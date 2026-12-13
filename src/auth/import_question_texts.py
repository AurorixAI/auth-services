"""The words of the questions of the import (ALGO-80 step 4, SPEC 16, 20.3, 21.11, 21.13): every text a person reads in a question, a common question or a line of the plan is built HERE, from numbers
and names the resolver gives (LESSONS 143: the screen shows these words, it does not build them).  ``import_people`` decides WHO the rows are; this module says it in words.  The kinds of the questions
are the strings of the contract (``Question.kind``)."""
from __future__ import annotations

from typing import Any, Dict, List

from .payments_texts import plural

# the kinds of the questions (the contract: ``Question.kind``)
IDENTITY = "identity"
SECOND_GROUP_BULK = "second_group_bulk"
IDENTITY_BULK = "identity_bulk"
FILE_PAIR = "file_pair"

PERSON_NOTE = "В группе будет два ученика с одинаковым именем. На экзамене они вводят свой ID ученика"
OPENING_NOTE = "Оплата и долг из файла для уже существующего ученика не записываются. Внесите их в его карточке"
PRESUMED_NOTE = ("Если это другой ученик — отметьте его, создадим новую карточку. В группе будет два ученика с одинаковым именем; "
                 "на экзамене они вводят свой ID ученика")
ADD_BOTH = "Да — будет ходить в обе группы и платить за обе"
ADD_MANY = "Да — будет ходить и в «{group}»; платить будет за каждую группу"      # 21.11: two or more earlier groups - no «обе»
ADD_ALSO_FILE_GROUP = "Да — будет ходить и в группу из файла; платить будет за каждую группу"      # 26.4: a student of the common question may have more than one earlier group - no «обе»
SKIP_KEEP_AS_IS = "Нет — оставить как есть"
EMPTY_TOKEN_TEXT = "Сначала проверьте файл ещё раз: ответы на вопросы не получены"      # 26.4: a write with no ``plan_token`` (the code stays ``QUESTIONS_CHANGED``)
def questions_invalid(a: int, b: int) -> str:
    return f"Строки {a} и {b} не могут быть одним учеником. Выберите другой вариант"


IDENTITY_BULK_ADD = "Да, это они — будут ходить и в группы из файла; платить будут за каждую группу"      # 21.11
ORDINALS = ("первый", "второй", "третий", "четвёртый", "пятый", "шестой", "седьмой", "восьмой", "девятый", "десятый")
TWO_GROUPS_TEXT = "Учеников в двух группах: {n} — платить будут за каждую группу"
RETURN_TODAY = "ушёл из группы сегодня — уход отменим, вернётся как был"
RETURN_EARLIER = "возвращается в группу — оплата с ближайшего занятия"
RETURN_TODAY_KEPT = "ушёл из группы сегодня, но уход не отменяется (после ухода был возврат аванса, прощение долга или перевод) — оплата с ближайшего занятия"
SKIP_ADD_ONE_STEP = "Нет — оставить как есть"
PRESUMED_CAPTION = "совпало имя, они уже в этой группе"


def presumed_title(n: int) -> str:
    return f"Считаем теми же учениками: {n}"


def second_group_bulk(n: int, k: int) -> Dict[str, Any]:
    """The common question «they already go to other groups: add them to the groups of the file too?» for ``n`` rows, ``k`` of them picked by hand."""
    who = plural(n, "ученик из файла уже ходит", "ученика из файла уже ходят", "учеников из файла уже ходят")
    return {
        "title": f"{n} {who} в {'другую группу' if n == 1 else 'другие группы'}",
        "question": "Добавить их и в группы из файла?" if n > 1 else "Добавить его и в группу из файла?",
        "all": "Да, всех — каждый будет ходить и в группу из файла; платить будет за каждую группу" if n > 1 else ADD_ALSO_FILE_GROUP,
        "none": "Нет, никого не добавлять" if n > 1 else "Нет, не добавлять",
        "by_one": "Выбрать по одному",
        "summary": {"all": f"Добавим всех {n} учеников и в группы из файла — оплата в каждой группе" if n > 1 else "Добавим его и в группу из файла — оплата в каждой группе",
                    "none": f"Никого не добавляем — {n} {plural(n, 'строку', 'строки', 'строк')} пропустим" if n > 1 else "Не добавляем — строку пропустим",
                    "by_one": f"Добавим {k} из {n} учеников и в группы из файла; остальные {n - k} пропустим" if k else f"Решили по одному: добавим 0 из {n}"},
    }


def identity_bulk(n: int) -> Dict[str, Any]:
    """The common question «the names are the same as students of the centre from other groups - are they the same people?» (20.5 б)."""
    return {
        "title": (f"{n} {plural(n, 'ученик', 'ученика', 'учеников')} из файла {plural(n, 'совпал', 'совпали', 'совпали')} по имени с {'учеником' if n == 1 else 'учениками'} центра "
                  f"из {'другой группы' if n == 1 else 'других групп'}"),
        "question": "Это одни и те же ученики?" if n > 1 else "Это один и тот же ученик?",
        "add": IDENTITY_BULK_ADD,
        "skip": "Да, это они — в группы из файла не добавлять",
        "other": "Нет, это другие ученики — создадим новые карточки",
        "by_one": "Решить по одному",
        "summary": {"add": f"Это они — добавим {n} {plural(n, 'ученика', 'ученика', 'учеников')} и в группы из файла", "skip": "Это они — в группы из файла не добавляем",
                    "other": f"Другие ученики — создадим {n} {plural(n, 'новую карточку', 'новые карточки', 'новых карточек')}", "by_one": "Решим по одному"},
    }


def selected_text(k: int, n: int) -> str:
    tail = "будут ходить и в группу из файла; платить будут за каждую группу"      # 26.4: no «обе» - the student may have more than one earlier group
    if k == 0:
        return f"Выбрано 0 из {n}"
    if k == 1:
        return f"Выбран 1 из {n} — он будет ходить и в группу из файла; платить будет за каждую группу"
    who = {2: "двое", 3: "трое", 4: "четверо"}.get(k, f"{k} {plural(k, 'ученик', 'ученика', 'учеников')}")
    return f"Выбрано {k} из {n} — {who} {tail}"


def pair_title(full: str, n: int) -> str:
    return f"{full} указан в файле " + ("дважды" if n == 2 else f"{n} {plural(n, 'раз', 'раза', 'раз')}")


def partition_text(partition: List[List[int]]) -> str:
    parts = []
    for i, part in enumerate(sorted(partition, key=min)):
        rows = sorted(part)
        parts.append(f"строка {rows[0]} — {'другой' if i else 'один'} ученик" if len(rows) == 1 else f"строки {' и '.join(str(r) for r in rows) if len(rows) == 2 else ', '.join(str(r) for r in rows)} — один ученик")
    return ", ".join(parts)


def partition_state(partition: List[List[int]]) -> str:
    return f"{partition_text(partition).capitalize()}: создадим {len(partition)} {plural(len(partition), 'ученика', 'ученика', 'учеников')}"
