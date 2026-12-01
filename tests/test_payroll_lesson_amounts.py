"""TEACHER-PAYROLL A / C1 + unit: ``lesson_amounts`` (the sum of a lesson of a block) and ``unit_range`` (the exact unit of a block).

Every expectation is counted by hand (the working is in the comment of the test); the invariants run on seeded random lines."""
from datetime import date
from decimal import Decimal

from src.auth import payroll_engine as pe
from tests.payroll_line_worlds import IDENT, random_lines


def mk(day, lid, state=pe.COUNTED, divisor=12, price=400_000):
    return pe.Mark(date(2026, 11, day), lid, state, divisor, price=price, priced=True, price_source="group")


def line_of(marks, *, percent="50", kind="group", gid="g1", key="m1", fee=400_000, **kwargs):
    ident = dict(IDENT, membership_id=key, student_id=key, group_id=gid, lesson_type=kind, line_key=f"{key}:{kind}")
    return pe.compute_line(ident, marks, source_fee=fee, percent=Decimal(percent), **kwargs)


def key(day, lid, gid="g1", kind="group"):
    return (gid, kind, date(2026, 11, day).isoformat(), lid)


# ---- the world of the rounding of the spec -------------------------------------------------------


def test_rounding_world_six_students_one_lesson():
    # 400 000 * 50 / 100 / 12 = 16 666.67 -> every line 16 667; 6 lines = 100 002 (the sheet pays 100 002, not 100 000).
    lines = [line_of([mk(6, "L1")], key=f"s{i}") for i in range(6)]
    assert [l["amount"] for l in lines] == [16_667] * 6 and pe.sheet_total(lines) == 100_002
    assert pe.lesson_amounts(lines) == {key(6, "L1"): 100_002}
    assert pe.lesson_counted(lines) == {key(6, "L1"): 6}
    assert pe.unit_range(lines) == {"min": 16_667, "max": 16_667}


def test_line_with_remainder_three_lessons():
    # 3 lessons, each 400 000 * 50 / 100 / 12 = 16 666.666...; line = round(50 000.0) = 50 000.
    # floors 16 666 * 3 = 49 998, 2 left; equal remainders -> the two EARLIEST lessons get +1: 16 667 / 16 667 / 16 666.
    line = line_of([mk(3, "A"), mk(10, "B"), mk(17, "C")])
    assert line["amount"] == 50_000
    assert pe.line_lesson_amounts(line) == {
        (date(2026, 11, 3).isoformat(), "A"): 16_667, (date(2026, 11, 10).isoformat(), "B"): 16_667, (date(2026, 11, 17).isoformat(), "C"): 16_666}
    assert pe.unit_range([line]) == {"min": 16_667, "max": 16_667}          # the exact share is one: 16 666.67 -> 16 667, no "jumping"


def test_largest_remainder_not_the_first_date_wins():
    # prices 100 000 and 100 002 at 50 %, D 12: shares 4 166.666.. and 4 166.75; line = round(8 333.4166) = 8 333.
    # floors 4 166 + 4 166 = 8 332, one left; the remainder .75 > .667 -> the LATER lesson gets it: 4 166 / 4 167.
    line = line_of([mk(3, "A", price=100_000), mk(10, "B", price=100_002)])
    assert line["amount"] == 8_333
    assert pe.line_lesson_amounts(line) == {(date(2026, 11, 3).isoformat(), "A"): 4_166, (date(2026, 11, 10).isoformat(), "B"): 4_167}


# ---- the ticks of the owner ------------------------------------------------------------------------


def test_fee_overridden_replaces_every_price():
    # fee_override 600 000 at 50 %, D 12 -> 25 000 a lesson whatever the marks say (400 000); 2 lessons = 50 000.
    line = line_of([mk(3, "A"), mk(10, "B")], fee_override=600_000)
    assert line["fee_overridden"] and line["amount"] == 50_000
    assert pe.line_lesson_amounts(line) == {(date(2026, 11, 3).isoformat(), "A"): 25_000, (date(2026, 11, 10).isoformat(), "B"): 25_000}
    assert pe.unit_range([line]) == {"min": 25_000, "max": 25_000}


def test_include_unpaid_tick():
    # 450 000 * 50 / 100 / 12 = 18 750 a lesson.  Without the tick the unpaid lesson is not in the sum and not in the answer.
    marks = [mk(3, "A", price=450_000), mk(10, "B", price=450_000), mk(17, "C", pe.UNPAID, price=450_000)]
    plain, ticked = line_of(marks), line_of(marks, include_unpaid=True)
    assert plain["amount"] == 37_500 and ticked["amount"] == 56_250
    assert set(pe.line_lesson_amounts(plain)) == {(date(2026, 11, 3).isoformat(), "A"), (date(2026, 11, 10).isoformat(), "B")}
    assert pe.line_lesson_amounts(ticked)[(date(2026, 11, 17).isoformat(), "C")] == 18_750
    assert sum(pe.line_lesson_amounts(ticked).values()) == 56_250


def test_unpaid_and_pending_in_the_sum_rules():
    # pending excuse is in the sum (a counted mark), confirmed excuse / undecided / no_pay / not in the group are not.
    marks = [mk(3, "A", pe.EXCUSED_PENDING), mk(4, "B", pe.EXCUSED_CONFIRMED, None), mk(5, "C", pe.UNDECIDED, None), mk(6, "D", pe.NO_PAY, None), mk(7, "E", pe.NOT_IN_GROUP, None)]
    line = line_of(marks)
    assert pe.line_lesson_amounts(line) == {(date(2026, 11, 3).isoformat(), "A"): 16_667}      # 400 000 * 50 / 100 / 12 = 16 666.67


def test_frozen_line_without_the_price_of_a_mark_gives_no_amount_not_a_crash():
    # a sheet saved before #105: its amount (50 000) is frozen, the marks carry no price and the line has no source price ->
    # the distribution gives 0, which is not the frozen sum: the lessons of this line go WITHOUT a sum.
    line = line_of([mk(3, "A"), mk(10, "B"), mk(17, "C")])
    old = dict(line, source_fee=None, marks=[{k: v for k, v in m.items() if k not in ("price", "price_source")} for m in line["marks"]])
    assert old["amount"] == 50_000
    assert pe.line_lesson_amounts(old) == {(date(2026, 11, 3).isoformat(), "A"): None, (date(2026, 11, 10).isoformat(), "B"): None, (date(2026, 11, 17).isoformat(), "C"): None}
    other = line_of([mk(3, "A")], key="m2")
    amounts = pe.lesson_amounts([old, other])
    assert amounts[key(3, "A")] is None and amounts[key(10, "B")] is None      # one unknown line makes the lesson unknown, nothing is guessed


def test_frozen_line_with_fee_overridden_keeps_its_amounts():
    # frozen line, the owner's price 600 000 (monthly_fee + fee_overridden) -> the saved line is re-read: 2 * 25 000.
    line = line_of([mk(3, "A"), mk(10, "B")], fee_override=600_000)
    frozen = {k: v for k, v in line.items()}
    assert frozen["fee_overridden"] and frozen["monthly_fee"] == 600_000
    assert sum(pe.line_lesson_amounts(frozen).values()) == 50_000


# ---- blocks -------------------------------------------------------------------------------------------


def test_group_that_changed_type_has_two_blocks_with_their_own_unit():
    # the same lesson id on the same day in both blocks is impossible in life, here two lessons: 3 Nov group 50 %, 10 Nov individual 60 %.
    # group: 400 000 * 50 / 100 / 12 = 16 666.67 -> 16 667; individual: 400 000 * 60 / 100 / 12 = 20 000.
    a = line_of([mk(3, "A")], kind="group", key="m1")
    b = line_of([mk(10, "B")], kind="individual", percent="60", key="m2")
    amounts = pe.lesson_amounts([a, b])
    assert amounts == {key(3, "A"): 16_667, key(10, "B", kind="individual"): 20_000}
    blocks = pe.group_blocks([a, b])
    assert [b_["total_amount"] for b_ in blocks] == [16_667, 20_000]
    assert pe.unit_range([a]) == {"min": 16_667, "max": 16_667} and pe.unit_range([b]) == {"min": 20_000, "max": 20_000}


def test_unit_range_price_change_and_package_and_zero_share():
    # price 400 000 then 450 000 at 50 %, D 12: shares 16 666.67 and 18 750 -> min 16 667, max 18 750.
    changed = line_of([mk(3, "A"), mk(10, "B", price=450_000)])
    # a lesson of a package of 4: 400 000 * 50 / 100 / 4 = 50 000.
    package = line_of([mk(3, "A", divisor=4)], key="m2")
    # a free student (price 0) and a student without a price: no share, not in the unit.
    free = line_of([mk(3, "A", price=0)], key="m3")
    none = line_of([mk(3, "A", price=None)], key="m4", fee=None)
    assert pe.unit_range([changed]) == {"min": 16_667, "max": 18_750}
    assert pe.unit_range([changed, package, free, none]) == {"min": 16_667, "max": 50_000}
    assert pe.unit_range([free, none]) is None


def test_lesson_without_share_is_in_the_answer_with_zero():
    # a free student's lesson is in the sum (it is a counted mark) and costs 0.
    free = line_of([mk(3, "A", price=0)])
    assert pe.line_lesson_amounts(free) == {(date(2026, 11, 3).isoformat(), "A"): 0}
    assert pe.lesson_counted([free]) == {key(3, "A"): 1}


# ---- invariants on random lines (seed 7 and more) ------------------------------------------------------


def test_invariants_random_lines():
    for seed in (7, 8, 9):
        lines = random_lines(seed=seed)
        # (1) the lessons of a line add up to the amount of the line
        for line in lines:
            got = pe.line_lesson_amounts(line)
            assert None not in got.values()
            assert sum(got.values()) == line["amount"], (seed, line["line_key"])
        # (2) the lessons of a block add up to the total of the block (group_blocks)
        amounts = pe.lesson_amounts(lines)
        for block in pe.group_blocks(lines):
            mine = sum(v for k, v in amounts.items() if k[:2] == (block["group_id"], block["lesson_type"]))
            assert mine == block["total_amount"], (seed, block["block_key"])
        # (3) all of them = the total of the sheet
        assert sum(amounts.values()) == pe.sheet_total(lines)
        assert sum(amounts.values()) > 0 and len(amounts) > 10          # the world is not trivial


def test_invariants_hold_on_random_compute_line_cases():
    from tests.payroll_line_worlds import random_cases
    seen = 0
    for case in random_cases():
        line = pe.compute_line(IDENT, case["marks"], **{k: v for k, v in case.items() if k != "marks"})
        got = pe.line_lesson_amounts(line)
        assert sum(v for v in got.values() if v is not None) == line["amount"]
        seen += bool(line["amount"])
    assert seen > 60
