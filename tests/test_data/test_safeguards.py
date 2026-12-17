"""The mass-change safeguard's pure parts: what counts as a change, and when
enough stocks change for a field to be stopped."""

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from data.ingestion.safeguards import changed_fields, mass_changes

FY26, FY25 = date(2026, 3, 31), date(2025, 3, 31)
COLS = ["revenue", "eps"]
STORED = {("annual", FY26): {"revenue": Decimal("1000.00"), "eps": Decimal("10.0000")}}


def fetched(**values):
    row = {"period_type": "annual", "period_date": FY26, "revenue": 1000.0, "eps": 10.0}
    return pd.DataFrame([{**row, **values}])


def test_the_same_values_are_no_change():
    assert changed_fields(STORED, fetched(), COLS) == set()


def test_extra_decimals_the_column_rounds_away_are_no_change():
    # eps is NUMERIC(12, 4): 10.00001 is stored as 10.0000
    assert changed_fields(STORED, fetched(eps=10.00001), COLS) == set()


@pytest.mark.parametrize("eps", [float("nan"), 12.5])
def test_a_null_or_a_different_value_is_a_change(eps):
    assert changed_fields(STORED, fetched(eps=eps), COLS) == {"eps"}


def test_a_new_period_or_a_filled_gap_is_no_change():
    new_period = fetched(period_date=FY25, eps=float("nan"))
    assert changed_fields(STORED, new_period, COLS) == set()
    gap = {("annual", FY26): {"revenue": Decimal("1000.00"), "eps": None}}
    assert changed_fields(gap, fetched(eps=10.0), COLS) == set()


def symbols(n):
    return {f"S{i}.NS": {"eps"} for i in range(n)}


def test_more_than_the_threshold_stops_the_field():
    # 25% of 20 is 5: five stocks changing is allowed, six is not
    assert mass_changes(symbols(5), 20, 0.25) == {}
    assert mass_changes(symbols(6), 20, 0.25) == {"eps": sorted(symbols(6))}


def test_the_threshold_is_configurable():
    assert mass_changes(symbols(6), 20, 0.5) == {}
    assert list(mass_changes(symbols(2), 20, 0.05)) == ["eps"]


def test_fields_are_counted_separately():
    changed = {**symbols(6), "X.NS": {"revenue"}}
    assert list(mass_changes(changed, 20, 0.25)) == ["eps"]


def test_eps_restored_for_the_whole_universe_is_not_a_mass_change():
    # Yahoo restoring EPS after the 2026-12-02 loss: stored NULL -> a value, all 20 stocks
    gap = {("annual", FY26): {"revenue": Decimal("1000.00"), "eps": None}}
    changed = {
        f"S{i}.NS": changed_fields(gap, fetched(eps=10.0), COLS) for i in range(20)
    }
    assert mass_changes(changed, 20, 0.25) == {}
