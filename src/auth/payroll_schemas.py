"""ALGO - request/response schemas of the payroll API (N13 P3).  snake_case.  Owner only."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator, model_serializer, model_validator

from . import centre_policy, payroll_engine as engine

MAX_MONEY = engine.MAX_FEE
MAX_NOTE = 300

LessonType = Literal["group", "mini_group", "pair", "individual"]


# ---- settings ---------------------------------------------------------------------


class DivisorRow(BaseModel):
    valid_from: str  # "YYYY-MM": the divisor acts from the 1st day of this month
    divisor: int


class PayrollSettings(BaseModel):
    """LOGIC-A (F7): the divisor is a history by month (like the rates).  ``divisor`` / ``valid_from`` - the one of the
    current month; ``history`` - every row, oldest first (the seed row of the migration is ``2020-01``)."""

    divisor: int = Field(engine.DEFAULT_DIVISOR, ge=engine.MIN_DIVISOR, le=engine.MAX_DIVISOR)
    valid_from: Optional[str] = None
    updated_by: Optional[str] = None
    updated_at: Optional[str] = None
    history: List[DivisorRow] = Field(default_factory=list)
    # Money-1 A3: only the answer of a change - the saved sheets from ``valid_from`` that now differ from what was saved (``money_effects.payroll_effects``)
    money_effects: Optional[Dict[str, Any]] = None


class PayrollSettingsUpdate(BaseModel):
    """422 ``DIVISOR_RANGE`` outside 1..31; ``valid_from`` "YYYY-MM" (default: the current month, not before 2020-01)."""

    divisor: int
    valid_from: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}$")


class BasisOption(BaseModel):
    value: str
    words: str


class BasisPending(BaseModel):
    """The change that has not started yet: ``text`` = «с декабря 2026: за оплаченные уроки»."""

    basis: str
    words: str
    from_month: str
    from_text: str


class PayrollBasis(BaseModel):
    """PAYROLL-MONTH B1 (Б2): what the centre pays the teacher for.  ``chosen`` false: nothing chosen, the payroll does not work (``basis`` / ``words`` null).  ``since``: the month the value in force acts
    from (null = from the beginning).  ``change_from``: the month a NEW choice would start from (the next month); ``change_text`` is the sentence of the window.  The basis of a MONTH is in the answers of
    that month (``pay_basis``), not here."""

    chosen: bool
    basis: Optional[str] = None
    words: Optional[str] = None
    since: Optional[str] = None
    since_text: Optional[str] = None
    pending: Optional[BasisPending] = None
    current_month: str
    change_from: str
    change_from_text: str
    change_text: str
    change_immediate: bool        # a change acts AT ONCE (nothing is written for the payroll yet: the first choice may be corrected) - ``change_text`` says which window the owner sees
    # B1 pack 2 (Б10): the phrases of the row, ready - the screen draws them, it does not build them
    since_line: str               # «За все проведённые уроки · действует с ноября 2026» / «Не выбрано»
    pending_line: Optional[str] = None       # «С декабря 2026: за оплаченные уроки» (null: no waiting change)
    cancel_label: Optional[str] = None       # «Отменить смену с декабря 2026» (null: no waiting change)
    step_hint: str                # under the cards of the first choice: «Изменить можно позже в настройках.»
    options: List[BasisOption] = Field(default_factory=list)


class BasisSeen(BaseModel):
    """What the owner SAW on the screen when he chose (B1 pack 2): the value in force, the month of the waiting change, and whether a change acts at once.  The server writes only if it is still so."""

    model_config = ConfigDict(extra="forbid")
    basis: Optional[str] = None            # what was in force on the screen; a value the setting cannot have is a body error: 422 (the values are the rule's, ``centre_policy``)
    pending_from: Optional[str] = Field(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    change_immediate: bool

    @field_validator("basis")
    @classmethod
    def _basis_is_a_value_of_the_setting(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not centre_policy.is_basis(value):
            raise ValueError("expected.basis: not a value of the setting")
        return value


class PayrollBasisUpdate(BaseModel):
    """``PUT /org/payroll/basis``: ``paid`` (за оплаченные уроки) | ``held`` (за все проведённые уроки); anything else is 422 ``POLICY_VALUE_INVALID``.  ``expected`` (required, 422 without it) is what the owner
    saw: if the setting is different now - 409 ``PAYROLL_BASIS_CHANGED`` with the current state, nothing is written."""

    model_config = ConfigDict(extra="forbid")
    basis: str
    expected: BasisSeen


class PriceBaseOption(BaseModel):
    """A card of the window of the rule «от какой цены считаем зарплату»: the words of the server (``title``, ``text``, ``example``), the screen prints them."""

    value: str
    words: str
    title: str
    text: str
    example: str


class PriceBasePending(BaseModel):
    price_base: str
    words: str
    from_month: str
    from_text: str          # «января 2027» (the month, as the basis says it)
    from_day_text: str      # «1 января»


class PayrollPriceBase(BaseModel):
    """ALGO-64 С1: the rule «От какой цены считаем зарплату».  ``price_base``: ``student`` | ``group`` in force NOW; ``since``: the month it acts from (null = from the beginning); ``pending``: the change that has not started
    yet.  ANY change acts from the 1st of the next month (``change_immediate`` is always false).  The block «что изменится» of the window is NOT here: it is the separate ask ``GET /org/payroll/price-base/preview``."""

    label: str
    price_base: str
    words: str
    since: Optional[str] = None
    since_text: str
    pending: Optional[PriceBasePending] = None
    current_month: str
    change_from: str
    change_from_text: str
    change_immediate: bool = False
    change_text: str
    change_button: str
    modal_title: str
    current_line: str
    example_line: str
    same_reason: str
    since_line: str
    pending_line: Optional[str] = None
    cancel_label: Optional[str] = None
    options: List[PriceBaseOption] = Field(default_factory=list)


class PriceBaseSeen(BaseModel):
    """What the owner SAW when he chose: the value in force and the month of the waiting change; the server writes only if it is still so (409 ``PAYROLL_PRICE_BASE_CHANGED`` with the current state)."""

    model_config = ConfigDict(extra="forbid")
    price_base: str
    pending_from: Optional[str] = Field(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")

    @field_validator("price_base")
    @classmethod
    def _is_a_value_of_the_rule(cls, value: str) -> str:
        if value not in centre_policy.KEYS[centre_policy.PAYROLL_PRICE_BASE].allowed:
            raise ValueError("expected.price_base: not a value of the rule")
        return value


class PriceBaseUpdate(BaseModel):
    """``PUT /org/payroll/price-base``: ``student`` | ``group``; anything else is 422 ``POLICY_VALUE_INVALID``.  ``expected`` is required (422 without it)."""

    model_config = ConfigDict(extra="forbid")
    price_base: str
    expected: PriceBaseSeen


class PriceBasePreview(BaseModel):
    """``GET /org/payroll/price-base/preview?value=``: the block «что изменится» of the window, in the words of the server; nothing is written.  ``same``: the value asked is the one in force (no waiting change: nothing to
    say; with a waiting change: ``cancels`` - the window says «Смена с 1 января отменится.» and its button is «Оставить как сейчас», which calls ``DELETE …/pending``).  A line that has nothing to say is ``null``."""

    value: str
    same: bool
    cancels: bool
    button: str
    change_text: Optional[str] = None
    students: int = 0
    students_text: Optional[str] = None
    example_text: Optional[str] = None
    groups_without_price: int = 0
    groups_text: Optional[str] = None
    lines: List[str] = Field(default_factory=list)


# ---- requests ---------------------------------------------------------------------


# UX-2: the percent of a teacher is a RATE (``payroll_rates``, set in the card of the teacher).  The old ``percents``
# field of the requests is still accepted - the front of the release before sends it - but it is IGNORED: whatever it
# holds (even an invalid value) is not validated and changes nothing.
Ignored = Optional[Any]


class LineOverride(BaseModel):
    """A change of one line (membership) of a sheet.

    ``include_unpaid``: absent leaves it as it is.  ``monthly_fee``: the price is NOT edited on a sheet any more (UX-2,
    owner decision) - a number is refused with 422 ``PRICE_NOT_EDITABLE`` (the price comes from «Цены групп» or from
    the card of the student); ``null`` is accepted and means "no manual price" (drops a manual price of an old sheet).
    """

    membership_id: UUID
    # m12: the line of a membership that changed its lesson type inside the month is ``"<membership_id>:<lesson_type>"`` (``LineOut.line_key``);
    # absent = every line of the membership (what an older front sends)
    line_key: Optional[str] = Field(None, max_length=80)
    monthly_fee: Optional[Any] = None
    include_unpaid: Optional[bool] = None


def _unique_memberships(items: Optional[List[LineOverride]]) -> None:
    ids = [(item.membership_id, item.line_key) for item in items or ()]
    if len(ids) != len(set(ids)):
        raise ValueError("Строка ведомости указана дважды")


class CalculateRequest(BaseModel):
    percents: Ignored = None  # deprecated, ignored: the rates of the month come from ``payroll_rates``
    teacher_ids: Optional[List[UUID]] = Field(None, max_length=500)


class SheetCreate(BaseModel):
    """Save a sheet; if the teacher already has one for the month this is its next revision."""

    month: str = Field(..., pattern=r"^\d{4}-\d{2}$")
    teacher_id: UUID
    percents: Ignored = None  # deprecated, ignored: the rates of the month come from ``payroll_rates``
    line_overrides: List[LineOverride] = Field(default_factory=list, max_length=5000)
    note: Optional[str] = Field(None, max_length=MAX_NOTE)
    # The revision the caller saw; required (and must be current) when the sheet already exists.
    revision: Optional[int] = Field(None, ge=1)
    # ``source_fingerprint`` of the preview the caller looked at: if the data moved since, nothing is saved.
    expected_fingerprint: Optional[str] = Field(None, max_length=128)
    # R3 #21: ``None`` (an old client) - saved as before; ``false`` - a month that is over with an unresolved lesson answers 409 ``OPEN_LESSONS_CONFIRM_REQUIRED`` (``count``, ``items``) instead of
    # saving; ``true`` - the owner confirmed.
    confirm_open_lessons: Optional[bool] = None

    @model_validator(mode="after")
    def _check(self):
        _unique_memberships(self.line_overrides)
        return self


class SheetPatch(BaseModel):
    revision: int = Field(..., ge=1)
    percents: Ignored = None  # deprecated, ignored: the rates of the month come from ``payroll_rates``
    line_overrides: Optional[List[LineOverride]] = Field(None, max_length=5000)
    recalculate: bool = False
    # With ``recalculate``: the ``source_fingerprint`` of the preview the caller looked at (409 if it moved).
    expected_fingerprint: Optional[str] = Field(None, max_length=128)
    note: Optional[str] = Field(None, max_length=MAX_NOTE)
    # The same question as in ``SheetCreate``: the re-save of a month that is over (after «Переоткрыть») is what closes it again.  ``None`` - no question, the confirmation of the last save stays;
    # ``false`` - 409 ``OPEN_LESSONS_CONFIRM_REQUIRED`` (``count``, ``items``) when the teacher has unresolved lessons; ``true`` - the owner confirmed them, the list is remembered (replaces the old one).
    confirm_open_lessons: Optional[bool] = None

    @model_validator(mode="after")
    def _check(self):
        _unique_memberships(self.line_overrides)
        return self


# ---- sheet ------------------------------------------------------------------------


class MarkOut(BaseModel):
    date: str
    lesson_id: str
    mark: Optional[int] = None  # 1 counted, 0 not counted (confirmed excuse; #154: undecided / no_pay too), null - not in the group
    state: str  # counted | excused_confirmed | excused_pending | not_in_group | unpaid | undecided («не решено», #154) | no_pay («без оплаты», #154)
    divisor: Optional[int] = None
    # ROADMAP #105: the price of the student ON THE DAY of this lesson (only on a lesson that carries money, and only
    # on a sheet calculated after #105) and where it came from: group | override | none.
    price: Optional[int] = None
    price_source: Optional[str] = None  # LOGIC-A: group | override | none | day ("day": before the accounting start / transfer)
    # LOGIC-A (F1, decision 5): how the lesson is covered: money | writeoff | before_start | unpaid (null: not a money lesson)
    cover: Optional[str] = None
    # ALGO-64: a month paid «от цены группы»: ``price`` is the price of the group, ``student_price`` what the student pays when that is another number; ``group_missing``: the group has no price in the period of the lesson
    student_price: Optional[int] = None
    group_missing: bool = False

    @model_serializer(mode="wrap")
    def _no_empty_price_base_fields(self, handler):
        """In a month paid from the price of the student the mark is as it always was: the two fields are ABSENT unless they say something."""
        out = handler(self)
        if out.get("student_price") is None:
            out.pop("student_price", None)
        if not out.get("group_missing"):
            out.pop("group_missing", None)
        return out


class WarningOut(BaseModel):
    code: str
    message: str


class PriceStepOut(BaseModel):
    """The price of a line changed inside the month: ``date`` is the first lesson day with this price."""

    date: str
    amount: Optional[int] = None  # null - no price was set


class LineOut(BaseModel):
    # LOGIC-A (F14): ``"<membership_id>"``, or ``"<membership_id>:<lesson_type>"`` when the group changed its type inside
    # the month and the line of the student splits in two (each with the percent of its type).
    line_key: str = ""
    membership_id: str
    student_id: str
    student_name: str
    display_id: Optional[str] = None
    group_id: str
    group_name: str
    lesson_type: str
    lesson_time: Optional[str] = None
    # The price of the line (ROADMAP #105): the effective price on the last lesson that carries money (an overwrite on
    # the sheet - ``fee_overridden`` - replaces the price of every lesson).  ``source_fee`` is the same price before the
    # overwrite.  The amount of the line is the sum over its lessons, each at the price of ITS day (``marks[].price``).
    monthly_fee: Optional[int] = None
    source_fee: Optional[int] = None
    fee_overridden: bool = False
    price_source: Optional[str] = None  # group | override ("индивидуальная цена") | none
    # ALGO-64: the quiet line under the price of a month paid «от цены группы» - «ученик платит 360 000» / «учится бесплатно» / «цена ученика: у группы цена не задана» (the server's words; ``None`` in a month paid from the price of the student
    # and for a student whose price is the price of the group); ``group_price_missing``: the group has no price, the price of the student is the base
    price_student_text: Optional[str] = None
    group_price_missing: bool = False
    price_changed: bool = False  # the price changed inside the month; ``price_steps`` lists the changes
    price_steps: List[PriceStepOut] = Field(default_factory=list)
    no_price_lessons: Optional[int] = None  # lessons of the line that have no price (null on a sheet saved before #105)
    unpaid_due: Optional[int] = None  # unpaid lessons that cost something (null on a sheet saved before #105)
    percent: Optional[str] = None
    divisor: Optional[int] = None
    marks: List[MarkOut] = Field(default_factory=list)
    counted: int = 0
    unpaid: int = 0
    pending_excused: int = 0
    include_unpaid: bool = False
    written_off: int = 0  # LOGIC-A (decision 5): counted lessons covered by a write-off of the centre
    undecided: int = 0  # #154: lessons of the line whose payment is «не решено» (an additional lesson that waits for the owner / admin) - not in the sum
    no_pay: int = 0  # #154: lessons of the line «без оплаты»
    amount: int = 0
    warnings: List[WarningOut] = Field(default_factory=list)


    @model_serializer(mode="wrap")
    def _no_empty_price_base_fields(self, handler):
        """In a month paid from the price of the student the line is as it always was: the two fields of ALGO-64 are ABSENT unless they say something."""
        out = handler(self)
        if out.get("price_student_text") is None:
            out.pop("price_student_text", None)
        if not out.get("group_price_missing"):
            out.pop("group_price_missing", None)
        return out

class BlockDate(BaseModel):
    date: str
    lesson_id: str


class GroupBlockOut(BaseModel):
    # LOGIC-A (F14): one block per (group, kind of lessons) - two blocks of one group when it changed its type inside the month.
    # ``block_key`` = ``"<group_id>"`` (one kind in the month) or ``"<group_id>:<lesson_type>"`` (the group has several blocks); the lines of
    # a block are the ``LineOut`` with the same ``group_id`` and ``lesson_type`` (their ``line_key`` is ``"<membership_id>[:<type>]"``).
    block_key: str = ""
    group_id: str
    group_name: str
    lesson_type: str
    lesson_time: Optional[str] = None
    percent: Optional[str] = None
    dates: List[BlockDate] = Field(default_factory=list)
    line_count: int = 0
    counted: int = 0
    unpaid: int = 0
    total_amount: int = 0


class SheetWarnings(BaseModel):
    open_lessons: Optional[int] = None  # unfinished lessons of the month; null when not looked up
    unconfirmed_cancellations: int = 0  # LESSON-RULES С8: cancellations of the teacher's lessons of the month that wait for the owner (they hold the closing of the month)
    unconfirmed_items: List[Dict[str, Any]] = Field(default_factory=list)  # ... which ones ({lessonDate, groupId, groupName, lessonId, teacherId, ageDays})
    open_lesson_items: List[Dict[str, Any]] = Field(default_factory=list)  # Money-1 I-4: WHICH ones ({lessonDate, groupId, groupName, lessonId, kind, teacherId}) - the list the owner is warned with before the month is closed
    pending_excused: int = 0
    no_fee: int = 0
    unpaid: int = 0
    unpaid_students: int = 0  # students with at least one unpaid lesson (``unpaid`` counts the lessons)


class SheetOut(BaseModel):
    """A saved sheet (``id`` set) or a preview (``saved`` false, nothing is written)."""

    id: Optional[str] = None
    saved: bool = False
    month: str
    period_start: str
    period_end: str
    month_open: bool
    teacher_id: str
    teacher_name: Optional[str] = None
    teacher_first_name: Optional[str] = None  # Money-1 Н7: the parts of the name next to the ready one
    teacher_last_name: Optional[str] = None
    revision: Optional[int] = None
    percents: Dict[str, str] = Field(default_factory=dict)
    divisor_default: int = engine.DEFAULT_DIVISOR
    lines: List[LineOut] = Field(default_factory=list)
    groups: List[GroupBlockOut] = Field(default_factory=list)
    total_amount: int = 0
    counted_total: int = 0
    unpaid_total: int = 0
    pending_excused_total: int = 0
    written_off_total: int = 0  # LOGIC-A: «из них списано центром N уроков»
    undecided_total: int = 0  # #154: cells «не решено» of the sheet (a student x a lesson whose payment waits for a decision) - not in the sum
    warnings: SheetWarnings = Field(default_factory=SheetWarnings)
    source_fingerprint: str = ""
    # PAYROLL-MONTH B1: what THIS month is paid for: ``paid`` | ``held`` (a saved sheet: the basis it was saved with) and its words.  The screen and the Excel read it here, never from the settings of the centre.
    pay_basis: str
    pay_basis_words: str
    # ALGO-64: what price the percent of THIS month is taken from (a saved sheet: the base it was saved with): ``student`` | ``group``; its words «процент от цены ученика» / «процент от цены группы»; ``pay_header_words`` - the header of the
    # sheet in one piece: «за все проведённые уроки · процент от цены группы»
    price_base: str = "student"
    price_base_words: str = "процент от цены ученика"
    pay_header_words: str = ""
    price_header_hint: str = ""   # ALGO-64: the hint of the header of the column «Цена в месяц» by the base of the month (the screen prints it, it does not make it)
    stale: Optional[bool] = None  # saved: the data changed after the sheet was saved
    note: Optional[str] = None
    created_by_name: Optional[str] = None
    created_at: Optional[str] = None
    updated_by_name: Optional[str] = None
    updated_at: Optional[str] = None
    payout: Optional["PayoutState"] = None  # LOGIC-A (decision 6): saved sheets only


class SheetBrief(BaseModel):
    id: str
    teacher_id: str
    teacher_name: Optional[str] = None
    teacher_first_name: Optional[str] = None  # Money-1 Н7
    teacher_last_name: Optional[str] = None
    month: str
    revision: int
    total_amount: int
    pay_basis: str                            # B1: what the month of the sheet is paid for (``paid`` | ``held``) and its words; REQUIRED - a forgotten pass fails in a test, not «за оплаченные» in silence
    pay_basis_words: str
    price_base: str = "student"               # ALGO-64: what price the percent of the month of the sheet is taken from (see ``SheetOut``)
    price_base_words: str = "процент от цены ученика"
    pay_header_words: str = ""
    stale: Optional[bool] = None
    updated_by_name: Optional[str] = None
    updated_at: Optional[str] = None


class CalculateResponse(BaseModel):
    month: str
    month_open: bool
    pay_basis: str                            # B1: what the month is paid for (``paid`` | ``held``) and its words (required)
    pay_basis_words: str
    price_base: str = "student"               # ALGO-64 (see ``SheetOut``)
    price_base_words: str = "процент от цены ученика"
    pay_header_words: str = ""
    sheets: List[SheetOut]


# ---- month ------------------------------------------------------------------------


class LessonTypeSuggestion(BaseModel):
    lesson_type: str
    groups: int = 0  # groups of this kind the teacher taught in the month
    suggested_percent: Optional[str] = None  # from the last saved sheet of this teacher for this kind


class MonthSheetRef(BaseModel):
    id: str
    revision: int
    total_amount: int
    stale: bool
    updated_at: Optional[str] = None


class MonthWarnings(BaseModel):
    open_lessons: Optional[int] = 0           # null: the check failed (see ``open_lessons_unknown``) - the screen says «не удалось проверить незакрытые уроки», never 0
    open_lessons_unknown: bool = False
    open_lesson_items: List[Dict[str, Any]] = Field(default_factory=list)
    unconfirmed_cancellations: int = 0          # LESSON-RULES С8
    unconfirmed_items: List[Dict[str, Any]] = Field(default_factory=list)
    pending_excused: int = 0
    no_fee: int = 0
    unpaid: int = 0
    unpaid_students: int = 0  # students with at least one unpaid lesson (``unpaid`` counts the lessons); fresh data


class MonthTeacher(BaseModel):
    teacher_id: str
    teacher_name: Optional[str] = None
    teacher_first_name: Optional[str] = None  # Money-1 Н7
    teacher_last_name: Optional[str] = None
    lessons_count: int = 0  # completed lessons the teacher held in the month
    undecided_lessons: int = 0  # #154: held additional lessons whose payment is not decided yet (not in the sum)
    lesson_types: List[LessonTypeSuggestion] = Field(default_factory=list)
    # UX-2: the rate in force for the month per kind of lessons the teacher held in it (``{"group": "50"}``; a kind
    # without a rate is absent) and the kinds without a rate - the sheet cannot be calculated until they are set.
    rates: Dict[str, str] = Field(default_factory=dict)
    missing_rates: List[str] = Field(default_factory=list)
    sheet: Optional[MonthSheetRef] = None
    warnings: MonthWarnings = Field(default_factory=MonthWarnings)
    payout: Optional["PayoutState"] = None  # LOGIC-A: only when the teacher has a saved sheet
    # Money-1 V7: ``advance_only`` - no lessons and no sheet in the month, but an ADVANCE of the earlier months (``carry_in``) is carried on; ``member_active`` false - the teacher was removed
    advance_only: bool = False
    carry_in: int = 0
    member_active: bool = True
    remark_only: bool = False  # TEACHER-PAYROLL step 2: the row is there ONLY for an open remark - no lesson, no sheet; «рассчитать всех» / «сохранить всех» do not make a sheet for it, the screen shows it without sums
    open_remarks: int = 0  # TEACHER-PAYROLL step 2: the OPEN remarks of the teacher about the lessons of the month (a number, no text); the author of one is in the list even with nothing else


class MonthOverview(BaseModel):
    month: str
    period_start: str
    period_end: str
    month_open: bool
    divisor: int
    pay_basis: str                            # B1: what the month is paid for (``paid`` | ``held``) and its words (required) - the screen draws the list by it
    pay_basis_words: str
    price_base: str = "student"               # ALGO-64 (see ``SheetOut``)
    price_base_words: str = "процент от цены ученика"
    pay_header_words: str = ""
    teachers: List[MonthTeacher]
    lessons_without_teacher: int = 0  # completed lessons whose teacher snapshot is empty: nobody is paid for them


class ChangedMonth(BaseModel):
    month: str          # «2026-09»
    teachers: int       # how many saved sheets of the month have a fresh total that is not the saved one


class ChangedMonths(BaseModel):
    """``GET /org/payroll/changed-months``: the closed / reopened months (of the last 12) whose saved pay has moved - a number of teachers, never a sum (the owner and an administrator with the money right read it)."""

    items: List[ChangedMonth] = []


# ---- history, diff ----------------------------------------------------------------


class RevisionOut(BaseModel):
    revision: int
    total_amount: int
    percents: Dict[str, str] = Field(default_factory=dict)
    line_count: int = 0
    changed_by: Optional[str] = None
    changed_by_name: Optional[str] = None
    changed_at: Optional[str] = None
    change_note: Optional[str] = None


class DiffBrief(BaseModel):
    monthly_fee: Optional[int] = None
    percent: Optional[str] = None
    counted: int = 0
    unpaid: int = 0
    pending_excused: int = 0
    amount: int = 0


class DiffLine(BaseModel):
    line_key: str = ""  # LOGIC-A (F14)
    membership_id: str
    student_name: Optional[str] = None
    group_name: Optional[str] = None
    status: Literal["changed", "added", "removed"]
    changes: List[str] = Field(default_factory=list)
    saved: Optional[DiffBrief] = None
    fresh: Optional[DiffBrief] = None
    delta_amount: int = 0


class RateChangeOut(BaseModel):
    lesson_type: str
    saved_percent: str
    fresh_percent: Optional[str] = None
    message: str


class SheetDiff(BaseModel):
    sheet_id: str
    revision: int
    stale: bool
    # The FRESH fingerprint of the calculation this diff compared against: send it back as
    # ``expected_fingerprint`` with PATCH ``recalculate`` and the owner saves exactly the diff he saw.
    source_fingerprint: str
    saved_total: int
    fresh_total: int
    delta_amount: int
    # UX-2: why the sheet is different besides the lines: the rate of the sheet's month changed
    # («Ставка «Группа»: 50% → 45%»); ``rate_changes`` is the same in numbers (``fresh_percent`` null - no rate).
    reasons: List[str] = Field(default_factory=list)
    rate_changes: List["RateChangeOut"] = Field(default_factory=list)
    lines: List[DiffLine]


# ---- rates (UX-2) -----------------------------------------------------------------


class RateOut(BaseModel):
    """The rate in force for the month asked: ``valid_from`` is the first day of the month it began."""

    percent: str
    valid_from: str
    set_by_name: Optional[str] = None  # null for a rate transferred by the migration
    set_at: Optional[str] = None


class RateNextOut(BaseModel):
    percent: str
    valid_from: str


class TeacherRates(BaseModel):
    teacher_id: str
    teacher_name: Optional[str] = None
    lesson_types: List[str] = Field(default_factory=list)
    rates: Dict[str, Optional[RateOut]] = Field(default_factory=dict)  # a kind without a rate: null
    next: Dict[str, RateNextOut] = Field(default_factory=dict)  # only kinds that have a future change
    money_effects: Optional[Dict[str, Any]] = None  # Money-1 A3: only the answer of a change of the rates - the saved sheets of the teacher from the month of the rate that now differ from what was saved


class RatesResponse(BaseModel):
    month: str
    items: List[TeacherRates]


class RatePut(BaseModel):
    """Set the rates of a teacher from a month.  Everything is validated by the service (Russian messages)."""

    valid_from: Any = None  # "YYYY-MM"
    percents: Any = None  # {"group": "50", ...}
    note: Any = None
    confirm_unusual: Any = None  # Money-1 V7: true - the person confirmed a rate of 0 / in times (409 RATE_UNUSUAL without it)


class RateHistoryRow(BaseModel):
    lesson_type: str
    percent: str
    valid_from: str
    set_by_name: Optional[str] = None
    set_at: Optional[str] = None
    note: Optional[str] = None


# ---- payouts (LOGIC-A, decision 6) ---------------------------------------------------------------------

PayoutMethod = Literal["cash", "card", "bank_transfer", "other"]
PayoutStateName = Literal["unpaid", "due", "settled", "overpaid"]


class PayoutCreate(BaseModel):
    """``amount`` 1..10^10 (422 ``AMOUNT_RANGE``); ``paid_on`` default today, not in the future, not older than 3 years
    (422 ``PAID_ON_RANGE``); ``method`` mandatory (422 ``METHOD_REQUIRED``)."""

    amount: StrictInt
    paid_on: Optional[date] = None
    method: Optional[PayoutMethod] = None
    note: Optional[str] = Field(None, max_length=500)
    # MN-32: a payout above the balance is 409 ``OVERPAY_CONFIRM_REQUIRED`` (``overpay`` = by how much) until the owner confirms THE SUM HE WAS SHOWN: ``confirm_overpay`` = true AND
    # ``overpay`` = that sum (R3 7).  If the real overpay is another one meanwhile (a payout from another tab), the answer is the 409 again with the new sum.
    confirm_overpay: StrictBool = False
    overpay: Optional[StrictInt] = None


class PayoutVoidRequest(BaseModel):
    reason: str = Field(..., max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason(cls, value: str) -> str:
        value = (value or "").strip()
        if len(value) < 3:
            raise ValueError("Причина отмены: от 3 до 500 символов")
        return value


class PayoutOut(BaseModel):
    id: str
    sheet_id: str
    teacher_id: str
    month: str
    amount: int
    paid_on: date
    method: PayoutMethod
    note: Optional[str] = None
    sheet_revision: int
    sheet_total: int
    created_by_name: Optional[str] = None
    created_at: Optional[str] = None
    voided_at: Optional[str] = None
    void_reason: Optional[str] = None


class PayoutState(BaseModel):
    """``target`` = the SAVED total less the advance of the earlier months (Money-1 A1b; ``basis`` is always ``"saved"``, the field stays for the front).  ``fresh_total`` is null when there is no rate /
    a manual price; when it differs from the saved total ``changed_by`` = fresh - saved (the line «изменилось на ±N», ``change_text``) and the owner re-saves the sheet; ``balance = target - paid`` (negative = overpaid)."""

    saved_total: int
    fresh_total: Optional[int] = None
    target: int
    paid: int
    balance: int
    state: PayoutStateName
    basis: Literal["fresh", "saved"] = "saved"
    changed_by: int = 0
    change_text: Optional[str] = None
    text: str
    items: List[PayoutOut] = Field(default_factory=list)  # live and voided, oldest first
    # R3 3 (the advance is carried): ``carry_in`` = the advance of the previous months of this teacher (an overpaid month hands its excess on), ``carry_used`` = the part of it that
    # this month's total took (``target`` is the total AFTER it), ``advance_out`` = what this month hands on to the next one (the overpay + the unused part of ``carry_in``).
    carry_in: int = 0
    carry_used: int = 0
    advance_out: int = 0


class PayoutCreated(BaseModel):
    payout: PayoutOut
    state: PayoutState


class PayoutVoided(BaseModel):
    payout: PayoutOut
    state: PayoutState


class PayoutError(BaseModel):
    """409 ``DUPLICATE_PAYOUT`` carries ``payout_id``; 409 ``OVERPAY_CONFIRM_REQUIRED`` carries ``overpay`` and ``balance``; the other codes: ``ALREADY_VOIDED`` (409),
    ``AMOUNT_RANGE`` / ``PAID_ON_RANGE`` / ``METHOD_REQUIRED`` / ``REASON_REQUIRED`` / ``FINGERPRINT_REQUIRED`` /
    ``DIVISOR_RANGE`` (422)."""

    code: Optional[str] = None
    message: str
    payout_id: Optional[str] = None
    overpay: Optional[int] = None  # OVERPAY_CONFIRM_REQUIRED: by how many sum the payout is above the balance
    balance: Optional[int] = None  # OVERPAY_CONFIRM_REQUIRED: what was left to pay


for _model in (SheetOut, MonthTeacher):
    _model.model_rebuild()
