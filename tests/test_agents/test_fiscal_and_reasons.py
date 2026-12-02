"""Fiscal-year labels, and that every stored reason code has user-facing text."""

from datetime import date

import pytest

from agents.tools.fiscal import fiscal_label
from agents.tools.reasons import REASON_TEXT
from data.ingestion import reason_codes as rc


@pytest.mark.parametrize(
    "period_type, period_date, label",
    [
        ("annual", date(2026, 3, 31), "FY2026"),
        ("quarterly", date(2026, 6, 30), "Q1 FY2027"),
        ("quarterly", date(2026, 9, 30), "Q2 FY2027"),
        ("quarterly", date(2026, 12, 31), "Q3 FY2027"),
        ("quarterly", date(2027, 3, 31), "Q4 FY2027"),
        # The year boundary: December is still the previous fiscal year's Q3 ...
        ("quarterly", date(2025, 12, 31), "Q3 FY2026"),
        # ... and March closes it
        ("quarterly", date(2026, 3, 31), "Q4 FY2026"),
    ],
)
def test_fiscal_labels(period_type, period_date, label):
    assert fiscal_label(period_type, period_date) == label


@pytest.mark.parametrize(
    "period_type, period_date, label",
    [
        # A calendar-year company
        ("annual", date(2025, 12, 31), "FY ending 2025-12-31"),
        ("quarterly", date(2025, 11, 30), "Quarter ending 2025-11-30"),
    ],
)
def test_dates_outside_the_convention_are_never_forced(period_type, period_date, label):
    assert fiscal_label(period_type, period_date) == label


def _all_codes() -> set[str]:
    return {v for k, v in vars(rc).items() if k.isupper() and isinstance(v, str)}


def test_every_reason_code_has_text():
    # Add a code to reason_codes.py without text here, and this fails
    assert _all_codes() - set(REASON_TEXT) == set()


def test_no_text_for_codes_that_dont_exist():
    assert set(REASON_TEXT) - _all_codes() == set()


def test_priority_order_covers_every_ratio_code():
    validation = {
        rc.EPS_MISMATCH,
        rc.NEGATIVE_REVENUE,
        rc.NON_POSITIVE_ASSETS,
        rc.NEGATIVE_DEBT,
        rc.EQUITY_EXCEEDS_ASSETS,
        rc.DROPPED_AFTER_CORPORATE_ACTION,  # a stored-value note, not a ratio's
    }
    assert set(rc.RATIO_REASON_PRIORITY) == _all_codes() - validation
