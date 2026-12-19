"""The words of the check of the matches of the import (ALGO-80 step 5, SPEC 29-30, 34): every text a person reads in a row of the list «Проверьте совпадения» or in a line of the plan is built HERE, from the numbers and
names ``import_people`` gives (LESSONS 143: the screen shows these words, it does not build them).  ``import_people`` decides WHO the rows are; this module says it in words."""
from __future__ import annotations

from typing import List, Optional, Sequence

from .name_keys import phone_key
from .payments_texts import money, plural

NBSP = "\u00a0"
NB_HYPHEN = "\u2011"


SHORT_GROUP_NAME = 12      # 55.4 (б): a name up to so many signs does not break at all; a longer one («IELTS Intensive 7.0 Evening») wraps by its spaces, or the line would be one long word


def gname(name: str) -> str:
    """48.11 / 55.4 (б): a name of a group in a word the person reads: the hyphen never breaks the line («7‑Б» is never «7-» / «Б»); the spaces do not break it only in a SHORT name (up to ``SHORT_GROUP_NAME`` signs)."""
    out = name.replace("-", NB_HYPHEN)
    return out.replace(" ", NBSP) if len(name) <= SHORT_GROUP_NAME else out


def row_no(n: int, word: str = "строка") -> str:
    """48.11: «строка 5» is not broken between the word and the number (``word`` in the case the sentence needs: «Строка», «строки», «строку»)."""
    return f"{word}{NBSP}{n}"


# the words of a row the plan skips (the code of the skip is the key; ``{group}`` and the numbers are of the row)
SKIP_TEXT = {
    "GROUP_ARCHIVED": "Группа «{group}» в архиве. Верните её из архива или выберите другую",
    "IN_OTHER_GROUP": "Ученик уже есть в центре и состоит в {other}. Перевод выполните вручную — при переводе переносятся оплаты",
    "STUDENT_ARCHIVED": "Ученик в архиве. Верните его из архива в карточке",
    "DUPLICATE_IN_FILE": "Строка повторяется в файле",
    "ALREADY_IN_GROUP": "Уже в этой группе",
    "GROUP_FULL": "В группе «{group}» нет мест: лимит {limit}, занято {taken}",
    "ROW_ERROR": "Строку не удалось обработать: {reason}",
    "DUPLICATE_ACTIVE_GROUP": "В центре несколько активных групп с названием «{name}». Переименуйте одну из них или отправьте лишнюю в архив.",
    "DUPLICATE_ACTIVE_GROUP_DASH": "В центре две группы с названиями, которые отличаются только видом тире: «{a}» и «{b}». Переименуйте одну и загрузите файл снова.",
    "LESSON_IN_PROGRESS": "В группе «{group}» идёт урок — загрузите файл после урока.",
    "ROW_LOCKED": "Группа или ученик заняты другой операцией. Загрузите файл ещё раз — уже добавленные строки пропустятся",
    "LEAVE_UNDO_SINGLE_ONLY": "Ученика убрали сегодня, и {what} — добавьте ученика отдельно: там окно покажет, что изменится",      # the words of the single adding (``service.add_student_to_group``)
    "ROW_REFUSED": "{reason}",      # 15.2: the refusal of a rule of the enrolment, in its own words (a fault of the row is ROW_ERROR)
    "SECOND_GROUP_DECLINED": "Ученик уже ходит в «{other}» — вы решили не добавлять его в «{group}»",
}


# 12.11: the short reason of a skipped row for the line «{group} — {reason} · N» of the screen (no student, no group of the row in it)
REASON_TEXT = {
    "GROUP_ARCHIVED": "группа в архиве",
    "IN_OTHER_GROUP": "ученик уже состоит в {other}; перевод выполните вручную — при переводе переносятся оплаты",
    "STUDENT_ARCHIVED": "ученик в архиве, верните его из архива в карточке",
    "DUPLICATE_IN_FILE": "строка повторяется в файле",
    "ALREADY_IN_GROUP": "уже в этой группе",
    "GROUP_FULL": "нет мест (лимит {limit}, занято {taken})",
    "ROW_ERROR": "сбой при обработке, загрузите файл ещё раз — уже добавленные ученики пропустятся",
    "LESSON_IN_PROGRESS": "идёт урок, загрузите файл после урока",
    "ROW_LOCKED": "группа или ученик заняты другой операцией, загрузите файл ещё раз",
    "LEAVE_UNDO_SINGLE_ONLY": "ученика убрали сегодня, и {what}: добавьте его отдельно",
    "ROW_REFUSED": "{reason}",
    "SECOND_GROUP_DECLINED": "вы решили не добавлять: уже ходит в «{other}»",
}


def show_phone(raw: Optional[str]) -> str:
    """A phone for a person: the nine digits of a number of the country as «+998 90 123 45 67» (no-break spaces), anything else as typed; none = the words."""
    key = phone_key(raw)
    if key is None:
        return "телефон не указан"
    if len(key) == 9:
        return f"+998{NBSP}{key[:2]}{NBSP}{key[2:5]}{NBSP}{key[5:7]}{NBSP}{key[7:]}"
    return (raw or "").strip()


def student_name(student) -> str:
    return f"{student.last_name} {student.first_name}"

# the three codes that stop a write (the ``code`` of the one issue of the answer)
PENDING_TEXT = "Ответьте на все вопросы по файлу — ничего не записано"
CHANGED_TEXT = "Данные в центре изменились, пока вы отвечали. Проверьте ответы и подтвердите ещё раз."
EMPTY_TOKEN_TEXT = "Обновите страницу и проверьте файл ещё раз"      # a write with no ``plan_token`` (the code stays ``QUESTIONS_CHANGED``)

# the warnings of the plan
TWO_GROUPS_TEXT = "Учеников в двух группах: {n} — платить будут за каждую группу"
RETURN_TODAY = "ушёл из группы сегодня — уход отменим, вернётся как был"
RETURN_EARLIER = "возвращается в группу — оплата с ближайшего занятия"
RETURN_TODAY_KEPT = "ушёл из группы сегодня, но уход не отменяется (после ухода был возврат аванса, прощение долга или перевод) — оплата с ближайшего занятия"

# the situations (groups of rows of the list)
SIT_SIMILAR = "Похожий ученик уже есть в центре"
SIT_SIMILAR_SPELLING = "Похожий ученик есть, имя написано иначе"
SIT_SIMILAR_ROW = "Похожий ученик есть в этом же файле"
SIT_SECOND = "Уже ходят в другие группы"
NOTE_ALREADY = "Имя совпало, а телефон в файле или в карточке не указан (или в имени лишние слова при том же телефоне). Если это другой человек — выберите «Новый ученик»"

# the hints of the option «Это он» of a row that the server cannot settle without the person (36.3)
HINT_PHONES = "Телефоны разные. Если это он — исправьте телефон в карточке или в файле, и вопрос больше не появится."
HINT_ROWS = "В файле несколько строк с похожими именами в одной группе. Если это один человек — удалите лишнюю строку из файла"
HINT_SPELLING = "Исправьте написание в карточке — и вопрос больше не появится"

# 48.10: the folded line of an optional row without an answer (its group cannot take it now): «<name> · строка N — <this>»
GATE_SUMMARY = {"LESSON_IN_PROGRESS": "не добавляем: идёт урок", "GROUP_FULL": "не добавляем: нет мест", "GROUP_ARCHIVED": "не добавляем: группа в архиве"}

# the lines of the plan for the money of the rows (36.6, 36.7)
GATE_SIMILAR = "Похожий ученик уже в группе; новых группа сейчас не принимает"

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
    return f"Ответ на {row_no(row, 'строку')} не подходит. Выберите вариант из списка"


def quoted(names: List[str]) -> str:
    return ", ".join(f"«{n}»" for n in names)


def quoted_groups(names: List[str]) -> str:
    return quoted([gname(n) for n in names])


def same_from(names: List[str]) -> str:
    if not names:
        return "Это он — без группы"
    return f"Это он — из {'группы' if len(names) == 1 else 'групп'} {quoted_groups(names)}"


def same_numbered(i: int, detail: str) -> str:
    """The student of the centre by his number: ``detail`` = the number of the student (``display_id``) and then the phone or the day he was added (Asia/Tashkent)."""
    return f"Это он — В центре {i}" + (f" ({detail})" if detail else "")


def same_row(n: int) -> str:
    return f"Тот же, что {row_no(n)}"


def same_row_now(n: int, student: str, groups: str) -> str:
    """38.1 (а): a row that holds a default is offered by the name of its student."""
    return f"Тот же, что {row_no(n)} — сейчас: {student}, {groups}"


def inherited_note(student: str, row: int, group: str) -> str:
    """38.1 (в): the row of the class of rule 2 took the default of the first row of its class."""
    return f"Это {student} — по {row_no(row, 'строке')} (уже в «{gname(group)}»). Если другой — измените {row_no(row, 'строку')}"


def opening_from(row: int) -> str:
    return f"Оплата и долг взяты из {row_no(row, 'строки')}"


def opening_not_written(n: int) -> str:
    return f"У {n} {'строки' if n % 10 == 1 and n % 100 != 11 else 'строк'}, где ученик уже в группе, указаны оплата или долг — они не записываются"


def file_money(paid_until, debt_amount) -> str:
    """The payment and the debt of the row of the file in the line «В файле»: ``оплачено до 31.10.2026``, ``долг 500 000 сум``."""
    parts = []
    if paid_until is not None:
        parts.append(f"оплачено до {paid_until.strftime('%d.%m.%Y')}")
    if debt_amount:
        parts.append(f"долг {money(int(debt_amount))}")
    return " · ".join(parts)


def second_question(other: List[str], group: str, today_moved: str = "", file_groups: List[str] = ()) -> str:
    text = f"Он уже ходит в {quoted_groups(other)}. " + (f"{today_moved} " if today_moved else "")
    text += f"Добавить и в «{gname(group)}»?"
    if len(file_groups) > 1:
        text += f" В файле он указан в группах {quoted_groups(list(file_groups))}."
    return text


def moved_today(group: str, to: str) -> str:
    return f"Сегодня его перевели из «{gname(group)}» в «{gname(to)}»."


def centre_n(i: int, total: int) -> str:
    return "В центре" if total == 1 else f"В центре {i}"


def summary_who(full: str, row: int, what: str) -> str:
    return f"{full} · {row_no(row)} — {what}"


def result_added(group: str, add_mode: bool, tail: str = "") -> str:
    return f"Добавим в «{gname(group)}»" + (". Платить будет за каждую группу" if add_mode else "") + (f". {tail}" if tail else "")


def result_declined(other: List[str]) -> str:
    return f"Не добавляем — остаётся в {quoted_groups(other)}"


def result_second_pending(group: str) -> str:
    return f"Выберите, добавлять ли в «{gname(group)}»"


def result_waits(row: int) -> str:
    return f"Зависит от {row_no(row, 'строки')} — ответьте на неё"


def duplicate_note(rows: List[int]) -> str:
    return " ".join(f"{row_no(r, 'Строка')} — повтор, не учитываем." for r in rows)


def scope_all(n: int) -> str:
    return f"Для всех {n}:"


def scope_some(k: int, n: int) -> str:
    return f"Для {k} из {n}:" if k < n else scope_all(n)


def _acc(n: int, one: str, many: str) -> str:
    """The animate accusative after a number: 1 ученика / 2 учеников, 21 ученика."""
    return one if n % 10 == 1 and n % 100 != 11 else many


def scope_chosen(n: int) -> str:
    """41.2: the second step covers the rows whose answer is «Это он» (the rows with another answer or without one are not in it)."""
    return f"Для {n}, у кого выбрано «Это он»:"


def result_same_students(n: int) -> str:
    return "Это ученик центра — новую карточку не создаём" if n == 1 else f"Это ученики центра ({n}) — новые карточки не создаём"


def result_same_rows(n: int) -> str:
    return "Считаем эту строку повтором строки выше" if n == 1 else f"Считаем эти {n} {plural(n, 'строка', 'строки', 'строк')} повторами строк выше"


def result_new_students(n: int) -> str:
    return f"Добавим {n} {_acc(n, 'нового ученика', 'новых учеников')}"


def _file_groups(groups: Sequence[str]) -> str:
    """REL-5 п.3: the one group every row of the action has is named; several groups - the general words."""
    names = sorted({gname(g) for g in groups})
    return f"«{names[0]}»" if len(names) == 1 else "группы из файла"


def result_add_all(n: int, groups: Sequence[str] = ()) -> str:
    return f"Добавим {n} {_acc(n, 'ученика', 'учеников')} и в {_file_groups(groups)}. Оплата — за каждую группу отдельно"


def result_add_none(n: int, groups: Sequence[str] = ()) -> str:
    return f"Никого из {n} не добавляем в {_file_groups(groups)}"


def count_students(n: int) -> str:
    return f"{n} {plural(n, 'ученик', 'ученика', 'учеников')}"
