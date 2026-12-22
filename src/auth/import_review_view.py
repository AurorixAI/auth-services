"""The list «Проверьте совпадения» as a person reads it (ALGO-80 step 5, SPEC 29-30, 34, 36-38, 41, 43.2): the cards of the rows, their options, the lines of comparison, the situations with their actions.

``import_people`` DECIDES who the rows are and what happens to each; this module only SHOWS it, in the words of ``import_review_texts`` (LESSONS 143: the screen shows the words of the server, it does not build them).  It reads the
decisions of the ``Resolver`` (the classification of the rows, the outcome of each, the state of the centre) and writes nothing."""
from __future__ import annotations

from src.core.text import cap_first
from collections import defaultdict
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from . import import_review_texts as rt
from .business_clock import utc_to_business_wall
from .import_review_texts import show_phone, student_name
from .models import Student
from .ops_schemas import ReviewAnswerOut, ReviewOption, ReviewRow, ReviewSecond, ReviewSecondOption, ReviewSimilar, Situation, SituationAction

if TYPE_CHECKING:
    from .import_people import Resolver, Row


def added_on(s: Student, with_time: bool = False) -> str:
    """«добавлен 01.09.2026» (the day of the card in Tashkent), with the time when two cards of one day have to be told apart (40.2)."""
    if not s.created_at:
        return ""
    wall = utc_to_business_wall(s.created_at)      # Asia/Tashkent
    return f"добавлен {wall.strftime('%d.%m.%Y')}" + (f" {wall.strftime('%H:%M')}" if with_time else "")


def centre_line(name: Optional[str], where: str, phone: str, class_level, added: Optional[str]) -> str:
    """«Саидов Азиз · 7‑Б · +998 90 555 44 33 · 9 класс · добавлен 01.09.2026»: ``name`` is ``None`` when it is the name of the row, ``added`` is ``None`` for a card with no day (plain values: a twin writes the Uzbek)."""
    klass = f" · {class_level} класс" if class_level else ""
    return f"{f'{name} · ' if name is not None else ''}{where} · {phone}{klass}{f' · {added}' if added is not None else ''}"


def row_line(name: Optional[str], group: str, phone: str, class_level) -> str:
    """The line of a row of the file in a comparison: the name (``None`` when it is the name of the row), the group, the phone, the class (plain values: a twin writes the Uzbek)."""
    klass = f" · {class_level} класс" if class_level else ""
    return f"{f'{name} · ' if name is not None else ''}{group} · {phone}{klass}"


def file_line_text(phone: str, class_level, money: Optional[str]) -> str:
    """The row as the file says it: the phone, the class, and the payment / debt of the row (``None`` when the row carries none; plain values: a twin writes the Uzbek)."""
    klass = f" · {class_level} класс" if class_level else ""
    return f"{phone}{klass}{f' · {money}' if money is not None else ''}"


class ReviewView:
    def __init__(self, resolver: "Resolver") -> None:
        self.r = resolver

    # ------------------------------------------------------------------------------------------------------------------ the options
    def centre_labels(self, st: "Row") -> Dict[Any, str]:
        """The label «Это он» of each live student of the link: alone - the plain words; several - by their groups, then by the number of the student with his phone or the day he was added (38.5, 40.2)."""
        r = self.r
        live = [s for s in st.link_students if s.status != "archived"]
        if len(live) <= 1:
            return {s.id: rt.SAME for s in live}
        base = {s.id: rt.same_from([g.name for g in sorted(r.c.live.get(s.id, []), key=lambda g: g.name.casefold())]) for s in live}
        if len(set(base.values())) == len(base):
            return base
        out = {}
        same_phone = len({r.c.spk[x.id] for x in live}) == 1
        thens = [added_on(s) if same_phone and s.created_at else show_phone(s.student_phone) for s in live]
        if same_phone and len(set(thens)) < len(thens) and all(s.created_at for s in live):      # 40.2: the same day too - the time (Tashkent) is added
            thens = [added_on(s, True) for s in live]
        for i, (s, then) in enumerate(zip(live, thens), 1):      # 38.5: the number of the student first (when he has one), then the phone, or - when the phones are equal - the day he was added in Tashkent
            out[s.id] = rt.same_numbered(i, ", ".join(x for x in (s.display_id, then) if x))
        return out

    def hint(self, st: "Row", s: Student) -> str:
        """36.3: why the server cannot settle the row without the person, in words, under «Это он» of a student who is in the group (the phones differ / the spelling differs / more rows than students)."""
        r = self.r
        if s not in r.inside(st):
            return ""
        if st.pk is not None and r.c.spk[s.id] is not None and st.pk != r.c.spk[s.id]:
            return rt.HINT_PHONES
        if st.over:      # more rows than students: a changed spelling would not settle the row, the lines of the file would still be too many
            return rt.HINT_ROWS
        return rt.HINT_SPELLING if st.direct.get(s.id) is not None and st.rd.strict != r.c.srd[s.id].strict else ""

    def label(self, st: "Row", option: Dict[str, Any], labels: Dict[Any, str]) -> str:
        if "student" in option:
            return rt.ARCHIVED_OPTION if option["student"].status == "archived" else labels[option["student"].id]
        if "row" in option:
            row = option["row"]
            return rt.same_row(row.row) if row.default is None else rt.same_row_now(row.row, student_name(row.default), self.r.c.groups_text(row.default))
        return rt.NEW

    # ------------------------------------------------------------------------------------------------------------------ the lines of comparison
    def where(self, c: Student) -> str:
        r = self.r
        if c.status == "archived":
            return "в архиве"
        groups = self.r.c.groups_text(c)
        if groups:
            return groups
        return f"без группы (был в «{r.c.archived_group[c.id]}», в архиве)" if r.c.archived_group.get(c.id) else "без группы"

    def centre_text(self, c: Student, st: "Row") -> str:
        """The line of a student of the centre in a comparison: where he is, the phone, the class, when he was added (and his name when it is not the row's)."""
        name = student_name(c) if self.r.c.srd[c.id].strict != st.rd.strict else None
        return centre_line(name, self.where(c), show_phone(c.student_phone), c.class_level, added_on(c) if c.created_at else None)

    @staticmethod
    def row_text(r: "Row", st: "Row") -> str:
        return row_line(r.full if r.rd.strict != st.rd.strict else None, rt.gname(r.gname), show_phone(r.item["phone"]), r.item.get("class_level"))

    @staticmethod
    def file_line(st: "Row") -> str:
        """The row as the file says it: the phone, the class and (36.7) the payment and the debt the row carries, so that the person sees WHICH row he declares a new student."""
        opening = st.item.get("opening")
        return file_line_text(show_phone(st.item["phone"]), st.item.get("class_level"), rt.file_money(opening[0], opening[1]) if opening is not None else None)

    # ------------------------------------------------------------------------------------------------------------------ what will happen
    def result(self, st: "Row", res: Dict[str, Any]) -> str:
        r = self.r
        code = res["code"]
        if st.rule == 4 and st.chosen is None and st.row in r.invalid_rows:
            return rt.invalid_row(st.row)
        if res.get("gate") and res.get("similar"):      # 38.6
            return rt.GATE_SIMILAR
        if st.rule == 4 and st.chosen is None and not res.get("gate"):
            return rt.RESULT_PICK_WHO
        if code == "wait":
            return rt.result_waits(int(st.chosen[4:])) if st.chosen and st.chosen.startswith("row:") else rt.RESULT_PICK_WHO
        if code == "second_pending":
            return rt.invalid_row(st.row) if st.row in r.invalid_rows else rt.result_second_pending(st.gname)
        fixed = {"DUPLICATE_IN_FILE": rt.RESULT_DUPLICATE, "ALREADY_IN_GROUP": rt.RESULT_ALREADY, "STUDENT_ARCHIVED": rt.RESULT_ARCHIVED}
        if code in fixed:
            return fixed[code]
        if code == "SECOND_GROUP_DECLINED":
            return rt.result_declined(res["others"])
        if code != "enrol":      # an obstacle of the group
            return f"Не добавляем — {res['reason']}" if res.get("reason") else ""
        if res.get("new"):
            return rt.RESULT_NEW_TWIN if res["twin"] else rt.RESULT_NEW
        kind, undone = r.c.return_kind(st.person[1], st.group)
        tail = {"earlier": rt.RETURN_EARLIER, "today": rt.RETURN_TODAY, "today_kept": rt.RETURN_TODAY_KEPT}.get(kind or "", "")
        return rt.result_added(st.gname, res["mode"] == "add", cap_first(tail) if tail else "")

    def summary(self, st: "Row", res: Dict[str, Any]) -> str:
        if st.chosen_by == "default":
            return rt.summary_who(st.full, st.row, "уже в группе, повторно не добавляем")
        if st.rule == 4 and st.chosen is None and res.get("gate") and st.row not in self.r.needed:      # 48.10: an optional row without an answer is folded too - its group cannot take it now
            return rt.summary_who(st.full, st.row, rt.GATE_SUMMARY.get(res["code"], ""))
        if st.chosen_by != "answer" and st.rule == 4:
            return ""
        code = res["code"]
        if st.rule == 4 and st.chosen == "new":
            return rt.summary_who(st.full, st.row, "новый ученик")
        if st.rule == 4 and st.chosen.startswith("row:"):
            return rt.summary_who(st.full, st.row, f"тот же, что {rt.row_no(int(st.chosen[4:]))}")
        suffix = {"enrol": f", добавим в «{rt.gname(st.gname)}»", "ALREADY_IN_GROUP": ", уже в группе", "SECOND_GROUP_DECLINED": f", в «{rt.gname(st.gname)}» не добавляем", "STUDENT_ARCHIVED": ", он в архиве"}.get(code, "")
        if code == "LEAVE_UNDO_SINGLE_ONLY" and res.get("reason"):      # REL-5 п.2: a row skipped for the money handed out says so in the words of the skip, not a bare «это он»
            suffix = f", не добавляем: {res['reason']}"
        if st.rule != 4:
            suffix = suffix.lstrip(", ")
            return rt.summary_who(st.full, st.row, suffix) if suffix else ""
        return rt.summary_who(st.full, st.row, "это он" + suffix)

    # ------------------------------------------------------------------------------------------------------------------ the cards
    def situation_of(self, st: "Row") -> Tuple[str, str]:
        """36.8, theory §5: ``already_here`` (the default), ``similar`` (a student alike DIRECTLY with the same strict key), ``similar_spelling`` (a student alike by another writing or a guess, or only through another row),
        ``similar_row`` (no student, a row of the file)."""
        if st.chosen_by == "default":
            return "already_here", ""
        if not st.link_students:
            return "similar_row", rt.SIT_SIMILAR_ROW
        if any(s.id in st.direct and self.r.c.srd[s.id].strict == st.rd.strict for s in st.link_students):
            return "similar", rt.SIT_SIMILAR
        return "similar_spelling", rt.SIT_SIMILAR_SPELLING

    def second(self, st: "Row", res: Dict[str, Any], short: bool, file_groups: Dict[str, List[str]]) -> ReviewSecond:
        r = self.r
        student = st.person[1]
        kind, _undone = r.c.return_kind(student, st.group)
        moved = rt.moved_today(st.gname, r.c.moved_to(student, st.group)) if kind == "transferred_today" else ""
        chosen = {"add": f"add:{student.id}", "skip": "skip"}.get(res.get("consent") or "")
        return ReviewSecond(question=rt.second_question(res["others"], st.gname, moved, file_groups.get(r.pid(st.person), [])),
                            options=[ReviewSecondOption(key=f"add:{student.id}", label=rt.ADD if short else rt.ADD_LONG), ReviewSecondOption(key="skip", label=rt.SKIP)], chosen=chosen)

    def card(self, st: "Row", res: Dict[str, Any], file_groups: Dict[str, List[str]], row_key: str) -> ReviewRow:
        r = self.r
        compare = st.rule == 4
        second = self.second(st, res, not compare, file_groups) if "others" in res else None
        required = (compare and st.chosen is None and (not res.get("gate") or st.row in r.needed)) or (second is not None and second.chosen is None)      # 43.1: a row that its group cannot take now waits for nothing - unless a row below refers to it
        result = self.result(st, res)
        if st.row in r.duplicates:
            result = (result if result.endswith(".") else result + ".") + " " + rt.duplicate_note(sorted(r.duplicates[st.row]))
        if compare:
            labels = self.centre_labels(st)
            students = [o for o in st.options if "student" in o]
            lines = [ReviewSimilar(label=rt.centre_n(i, len(students)), text=self.centre_text(o["student"], st)) for i, o in enumerate(students, 1)]
            lines += [ReviewSimilar(label=rt.row_no(o['row'].row, 'Строка'), text=self.row_text(o["row"], st)) for o in st.options if "row" in o]
            situation, title = self.situation_of(st)
            return ReviewRow(row=st.row, row_key=row_key, full_name=st.full, group=st.gname, file_line=self.file_line(st), view="compare", similar=lines, question=rt.QUESTION_STUDENT if students else rt.QUESTION_ROW,
                             options=[ReviewOption(key=o["key"], label=self.label(st, o, labels), hint=self.hint(st, o["student"]) if "student" in o else "") for o in st.options], chosen=st.chosen,
                             chosen_by=st.chosen_by, second=second, required=required, situation=situation, situation_title=title, summary=self.summary(st, res), result=result)
        note = rt.inherited_note(student_name(st.person[1]), st.inherits.row, st.inherits.gname) if st.inherits is not None and st.person[0] == "s" else ""
        return ReviewRow(row=st.row, row_key=row_key, full_name=st.full, group=st.gname, file_line=f"{', '.join(rt.gname(n) for n in res['others'])} → {rt.gname(st.gname)}", view="short", second=second, required=required, situation="second_group",
                         situation_title=rt.SIT_SECOND, summary=self.summary(st, res) if second.chosen else "", result=result, note=note)

    # ------------------------------------------------------------------------------------------------------------------ the situations and their actions
    def same_answers(self, key: str, rows: List[ReviewRow], cards: Dict[int, Tuple["Row", Dict[str, Any]]]) -> Dict[str, ReviewAnswerOut]:
        """The ready answers of «Это они» / «Это одни и те же»: only the rows that the rule of theory §5 lets (the server decides, ``Resolver.bulk_student`` / ``bulk_row``)."""
        out: Dict[str, ReviewAnswerOut] = {}
        for r in rows:
            st = cards[r.row][0]
            target = self.r.bulk_row(st) if key == "similar_row" else self.r.bulk_student(st)
            if target is not None:
                out[str(r.row)] = ReviewAnswerOut(who=f"row:{target.row}" if key == "similar_row" else f"student:{target.id}", key=r.row_key)
        return out

    def situations(self, review: List[ReviewRow], cards: Dict[int, Tuple["Row", Dict[str, Any]]]) -> List[Situation]:
        by: Dict[str, List[ReviewRow]] = defaultdict(list)
        for r in review:
            by[r.situation].append(r)
        out: List[Situation] = []
        for key in ("similar", "similar_spelling", "similar_row", "second_group", "already_here"):
            rows = by.get(key, [])
            if not rows:
                continue
            n, actions, note = len(rows), [], ""
            if key != "second_group" and key != "already_here":
                same = self.same_answers(key, rows, cards)
                if same:
                    actions.append(SituationAction(label="Это одни и те же" if key == "similar_row" else "Это они", scope_text=rt.scope_some(len(same), n),
                                                   result_text=rt.result_same_rows(len(same)) if key == "similar_row" else rt.result_same_students(len(same)), answers=same))
                fresh = [r for r in rows if r.chosen_by != "answer"]      # theory §5 (г): the answer of the person is never overwritten by a button
                if fresh:
                    actions.append(SituationAction(label="Новые ученики", scope_text=rt.scope_some(len(fresh), n), result_text=rt.result_new_students(len(fresh)),
                                                   answers={str(r.row): ReviewAnswerOut(who="new", key=r.row_key) for r in fresh}))
                asked = [r for r in rows if r.chosen is not None and r.chosen.startswith("student:") and r.second is not None and r.second.chosen is None]      # 41.2: «Это он» is the answer, the consent of the second group is not
                if asked:
                    k = len(asked)
                    actions.append(SituationAction(label=f"Добавить всех {k}", scope_text=rt.scope_chosen(k), result_text=rt.result_add_all(k, [r.group for r in asked]),
                                                   answers={str(r.row): ReviewAnswerOut(who=r.chosen, second_group=r.second.options[0].key, key=r.row_key) for r in asked}))
                    actions.append(SituationAction(label="Не добавлять никого", scope_text=rt.scope_chosen(k), result_text=rt.result_add_none(k, [r.group for r in asked]),
                                                   answers={str(r.row): ReviewAnswerOut(who=r.chosen, second_group="skip", key=r.row_key) for r in asked}))
            elif key == "second_group":
                note = rt.note_second(any(len(cards[r.row][1]["others"]) >= 2 for r in rows))
                actions = [SituationAction(label="Не добавлять никого", scope_text=rt.scope_all(n), result_text=rt.result_add_none(n, [r.group for r in rows]), answers={str(r.row): ReviewAnswerOut(second_group="skip", key=r.row_key) for r in rows}),
                           SituationAction(label=f"Добавить всех {n}", scope_text=rt.scope_all(n), result_text=rt.result_add_all(n, [r.group for r in rows]), answers={str(r.row): ReviewAnswerOut(second_group=r.second.options[0].key, key=r.row_key) for r in rows})]
            else:
                note = rt.NOTE_ALREADY
            title = rt.sit_already(n) if key == "already_here" else rows[0].situation_title
            for r in rows:
                r.situation_title = title
            out.append(Situation(key=key, title=title, note=note, count=n, actions=actions))
        return out
