"""The words of the check of the matches of the import (ALGO-80 step 5, SPEC 29-30, 34): every text a person reads in a row of the list «Проверьте совпадения» or in a line of the plan is built HERE, from the numbers and
names ``import_people`` gives (LESSONS 143: the screen shows these words, it does not build them).  ``import_people`` decides WHO the rows are; this module says it in words."""
from __future__ import annotations

from typing import List

from .payments_texts import plural

# the three codes that stop a write (the ``code`` of the one issue of the answer)
PENDING_TEXT = "Ответьте на все вопросы по файлу — ничего не записано"
CHANGED_TEXT = "Данные в центре изменились — ответьте ещё раз"
EMPTY_TOKEN_TEXT = "Сначала проверьте файл ещё раз: ответы на вопросы не получены"      # a write with no ``plan_token`` (the code stays ``QUESTIONS_CHANGED``)

# the warnings of the plan
TWO_GROUPS_TEXT = "Учеников в двух группах: {n} — платить будут за каждую группу"
RETURN_TODAY = "ушёл из группы сегодня — уход отменим, вернётся как был"
RETURN_EARLIER = "возвращается в группу — оплата с ближайшего занятия"
RETURN_TODAY_KEPT = "ушёл из группы сегодня, но уход не отменяется (после ухода был возврат аванса, прощение долга или перевод) — оплата с ближайшего занятия"

# the situations (groups of rows of the list)
SIT_SIMILAR = "Похожий ученик уже есть в центре"
SIT_SIMILAR_ROW = "Похожий ученик есть в этом же файле"
SIT_SECOND = "Уже ходят в другие группы"
NOTE_ALREADY = "Совпало имя, а телефона в файле или в карточке нет. Если это другой человек — выберите «Новый ученик»"

# the options
SAME = "Это он"
NEW = "Новый ученик"
ADD = "Добавить"
ADD_LONG = "Добавить — платить будет за каждую группу"
SKIP = "Не добавлять"
ARCHIVED_OPTION = "Это он — он в архиве, верните его в карточке"
QUESTION_STUDENT = "Это он или новый ученик?"
QUESTION_ROW = "Это тот же ученик или новый?"

# what will happen to the row
RESULT_PICK_WHO = "Выберите, кто это"
RESULT_ALREADY = "Уже в этой группе — повторно не добавляем"
RESULT_NEW = "Создадим новую карточку"
RESULT_NEW_TWIN = "Создадим новую карточку. В группе будет два ученика с одинаковым именем; на экзамене они вводят свой ID ученика"
RESULT_DUPLICATE = "Повтор — эту строку не учитываем"
RESULT_ARCHIVED = "Он в архиве. Верните его из архива в карточке — сейчас не добавляем"


def sit_already(n: int) -> str:
    return f"Уже в этой группе: {n} — повторно не добавляем"


def note_second(all_groups: bool) -> str:
    return f"Каждый, кого добавите, будет ходить {'во все свои группы' if all_groups else 'в обе свои группы'} и платить за каждую"


def invalid_row(row: int) -> str:
    return f"Ответ на строку {row} не подходит. Выберите вариант из списка"


def quoted(names: List[str]) -> str:
    return ", ".join(f"«{n}»" for n in names)


def same_from(names: List[str]) -> str:
    if not names:
        return "Это он — без группы"
    return f"Это он — из {'группы' if len(names) == 1 else 'групп'} {quoted(names)}"


def same_numbered(i: int, detail: str) -> str:
    return f"Это он — В центре {i}" + (f" ({detail})" if detail else "")


def same_row(n: int) -> str:
    return f"Тот же, что строка {n}"


def second_question(other: List[str], group: str, today_moved: str = "", file_groups: List[str] = ()) -> str:
    text = f"Он уже ходит в {quoted(other)}. " + (f"{today_moved} " if today_moved else "")
    text += f"Добавить и в «{group}»?"
    if len(file_groups) > 1:
        text += f" В файле он указан в группах {quoted(list(file_groups))}."
    return text


def moved_today(group: str, to: List[str]) -> str:
    return f"Сегодня его перевели из «{group}» в {quoted(to)}."


def centre_n(i: int, total: int) -> str:
    return "В центре" if total == 1 else f"В центре {i}"


def summary_who(full: str, row: int, what: str) -> str:
    return f"{full} · строка {row} — {what}"


def result_added(group: str, add_mode: bool, tail: str = "") -> str:
    return f"Добавим в «{group}»" + (". Платить будет за каждую группу" if add_mode else "") + (f". {tail}" if tail else "")


def result_declined(other: List[str]) -> str:
    return f"Не добавляем — остаётся в {quoted(other)}"


def result_second_pending(group: str) -> str:
    return f"Выберите, добавлять ли в «{group}»"


def result_waits(row: int) -> str:
    return f"Зависит от строки {row} — ответьте на неё"


def duplicate_note(rows: List[int]) -> str:
    return " ".join(f"Строка {r} — повтор, не учитываем." for r in rows)


def scope_all(n: int) -> str:
    return f"Для всех {n}:"


def scope_some(k: int, n: int) -> str:
    return f"Для {k} из {n} (у одного несколько вариантов):" if k < n else scope_all(n)


def count_students(n: int) -> str:
    return f"{n} {plural(n, 'ученик', 'ученика', 'учеников')}"
