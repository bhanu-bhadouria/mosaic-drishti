"""The plausibility check's pure parts: what counts as a more-than-3x change, and
which period each one is compared with."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from data.ingestion.plausibility import (
    EQUITY_SIGN_CHANGE,
    FACTOR,
    LEVEL_FIELDS,
    debt_immaterial,
    find_jumps,
    is_implausible,
)

FY24, FY25, FY26 = date(2024, 3, 31), date(2025, 3, 31), date(2026, 3, 31)
D = Decimal


def row(period_date, period_type="annual", **values):
    base = dict.fromkeys(LEVEL_FIELDS, D("100"))
    return SimpleNamespace(
        period_type=period_type, period_date=period_date, **{**base, **values}
    )


@pytest.mark.parametrize(
    ("current", "flagged"),
    [
        (D("290"), False),  # 2.9x passes
        (D("300"), False),  # exactly 3x is not "more than"
        (D("310"), True),  # 3.1x is flagged
        (D("34"), False),  # a fall to 0.34x passes
        (D("32"), True),  # a fall to under 1/3 is flagged
    ],
)
def test_the_three_x_boundary(current, flagged):
    assert is_implausible(D("100"), current, 3.0) is flagged


@pytest.mark.parametrize(
    ("previous", "current"),
    [(None, D("500")), (D("100"), None), (D("0"), D("500")), (D("-100"), D("500"))],
)
def test_missing_zero_or_sign_flip_is_never_flagged(previous, current):
    assert is_implausible(previous, current, 3.0) is False


def test_two_negative_values_are_compared_by_size():
    # Two loss years: -10 to -50 is a 5x larger loss
    assert is_implausible(D("-10"), D("-50"), 3.0) is True


def test_a_jump_is_reported_with_the_period_a_year_earlier():
    jumps = find_jumps([row(FY24), row(FY25), row(FY26, revenue=D("310"))], 3.0)
    (jump,) = jumps
    assert (jump.period_date, jump.previous_date, jump.field) == (FY26, FY25, "revenue")
    assert jump.factor == pytest.approx(3.1)
    assert "revenue is 3.10x the 2025-03-31 figure" in jump.describe("TCS.NS")


def test_a_missing_previous_year_doesnt_crash():
    # FY2025 is absent, so FY2026 has nothing a year earlier; FY2024 isn't used
    assert (
        find_jumps([row(FY24, revenue=D("1")), row(FY26, revenue=D("900"))], 3.0) == []
    )
    assert find_jumps([row(FY26)], 3.0) == []
    assert find_jumps([], 3.0) == []


def test_a_quarter_is_compared_with_the_same_quarter_a_year_earlier():
    q = [
        row(date(2024, 12, 31), "quarterly"),
        # The previous quarter, not a year earlier: never compared with Dec 2025
        row(date(2025, 9, 30), "quarterly", net_income=D("900")),
        row(date(2025, 12, 31), "quarterly", net_income=D("400")),
    ]
    jumps = find_jumps(q, 3.0)
    assert [(j.period_date, j.previous_date, j.field) for j in jumps] == [
        (date(2025, 12, 31), date(2024, 12, 31), "net_income")
    ]


def test_annual_and_quarterly_are_never_compared_with_each_other():
    rows = [row(FY25, "quarterly"), row(FY26, "annual", total_debt=D("1000"))]
    assert find_jumps(rows, 3.0) == []


def test_eps_is_not_a_level_figure():
    # Per-share figures move with splits and bonus issues; they have their own caveat
    assert "eps" not in LEVEL_FIELDS


@pytest.mark.parametrize(
    ("previous", "current", "now_negative"),
    [(D("100"), D("-20"), True), (D("-20"), D("100"), False)],
)
def test_equity_changing_sign_is_its_own_flag(previous, current, now_negative):
    rows = [
        row(FY25, stockholders_equity=previous),
        row(FY26, stockholders_equity=current),
    ]
    (jump,) = find_jumps(rows, 3.0)
    assert (jump.field, jump.kind) == ("stockholders_equity", EQUITY_SIGN_CHANGE)
    assert (jump.current < 0) is now_negative
    assert "stockholders_equity changed sign since 2025-03-31" in jump.describe("X.NS")


def test_net_income_changing_sign_is_still_skipped():
    rows = [row(FY25, net_income=D("100")), row(FY26, net_income=D("-500"))]
    assert find_jumps(rows, 3.0) == []


def test_negative_equity_growing_more_than_3x_is_a_factor_flag_not_a_sign_change():
    rows = [
        row(FY25, stockholders_equity=D("-10")),
        row(FY26, stockholders_equity=D("-50")),
    ]
    (jump,) = find_jumps(rows, 3.0)
    assert jump.kind == FACTOR


# ── Debt materiality floor (INGEST_DEBT_MATERIALITY) ──


def debt_pair(prev_debt, curr_debt, prev_assets="1000", curr_assets="1000"):
    def assets(v):
        return None if v is None else D(v)

    return [
        row(FY25, total_debt=D(prev_debt), total_assets=assets(prev_assets)),
        row(FY26, total_debt=D(curr_debt), total_assets=assets(curr_assets)),
    ]


def debt_flags(rows, materiality=0.05):
    return [j for j in find_jumps(rows, 3.0, materiality) if j.field == "total_debt"]


def test_itc_like_debt_under_five_percent_of_assets_is_skipped():
    rows = debt_pair("3.2", "25.6")  # 0.32% -> 2.56% of assets: 8x
    assert debt_flags(rows) == []
    assert len(debt_flags(rows, materiality=0.0)) == 1  # the floor is what skips it


def test_maruti_like_debt_falling_under_five_percent_is_skipped():
    assert debt_flags(debt_pair("12.4", "1.0")) == []  # 1.24% -> 0.10%: 0.08x


def test_a_jump_to_a_material_level_is_still_flagged():
    # 0.5% -> 40% of assets: one year at or above the floor is enough
    (jump,) = debt_flags(debt_pair("5", "400"))
    assert jump.factor == pytest.approx(80)


def test_a_heavily_indebted_smaller_year_is_material():
    # 10/100 -> 30/1000: the year with more debt is only 3% of its assets, but the
    # year with less debt was 10% of its (much smaller) assets, so the floor
    # doesn't apply. (30/10 is exactly 3x, which the 3x rule itself doesn't flag,
    # so the floor is checked directly here and end to end below at 4x.)
    previous, current = debt_pair("10", "30", prev_assets="100", curr_assets="1000")
    assert debt_immaterial(previous, current, 0.05) is False


def test_a_heavily_indebted_smaller_year_is_flagged():
    (jump,) = debt_flags(debt_pair("10", "40", prev_assets="100", curr_assets="1000"))
    assert jump.factor == pytest.approx(4)


def test_missing_total_assets_falls_back_to_the_3x_rule():
    # One year has no total assets, so its ratio can't be checked
    assert len(debt_flags(debt_pair("3.2", "25.6", curr_assets=None))) == 1
    assert len(debt_flags(debt_pair("3.2", "25.6", prev_assets=None))) == 1


def test_the_floor_applies_to_debt_only():
    rows = [
        row(FY25, revenue=D("3.2"), total_assets=D("1000")),
        row(FY26, revenue=D("25.6"), total_assets=D("1000")),
    ]
    assert [j.field for j in find_jumps(rows, 3.0, 0.05)] == ["revenue"]
