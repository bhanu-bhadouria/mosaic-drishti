"""Price staleness, with fixed dates (threshold: more than 4 calendar days)."""

from datetime import date

import pytest

from agents.tools.freshness import is_price_stale, stale_price_caveat

FRIDAY = date(2026, 11, 6)


@pytest.mark.parametrize(
    "today, stale",
    [
        (date(2026, 11, 9), False),  # Monday: 3 days, a normal weekend
        (date(2026, 11, 10), False),  # Tuesday: 4 days, a weekend plus a holiday
        (date(2026, 11, 11), True),  # Wednesday: 5 days, ingestion has stopped
    ],
)
def test_staleness_across_a_weekend(today, stale):
    assert is_price_stale(FRIDAY, today) is stale


def test_fresh_price_has_no_caveat():
    assert stale_price_caveat(FRIDAY, date(2026, 11, 9)) is None


def test_stale_price_caveat_says_how_old():
    caveat = stale_price_caveat(FRIDAY, date(2026, 11, 11))
    assert caveat.code == "price_data_stale"
    assert "2026-11-06, 5 days ago" in caveat.message
