"""summarize_prices: the price statistics, on hand-made daily series."""

import math
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from agents.tools.prices import summarize_prices

END = date(2026, 3, 31)
AS_OF = datetime(2026, 3, 31, tzinfo=timezone.utc)


def series(closes, adjusted=None, highs=None, lows=None, end=END) -> pd.DataFrame:
    """One row per calendar day ending on `end`; high/low default to the close."""
    n = len(closes)
    return pd.DataFrame(
        {
            "date": [end - timedelta(days=n - 1 - i) for i in range(n)],
            "close": closes,
            "adjusted_close": adjusted if adjusted is not None else closes,
            "high": highs if highs is not None else closes,
            "low": lows if lows is not None else closes,
        }
    )


def summarize(df, period="1y", today=END, symbol="TEST.NS", sector="Technology"):
    return summarize_prices(
        df, period, symbol=symbol, name="Test", sector=sector, as_of=AS_OF, today=today
    )


def test_price_return_100_to_110():
    r = summarize(series([100.0] * 39 + [110.0]), "1m")
    assert r.start_close.value == 100.0
    assert r.price_return.value == 0.10
    assert r.price_return.unit == "fraction"


def test_window_starts_on_last_trading_day_on_or_before_the_target():
    r = summarize(series([100.0] * 40), "1m")
    # 31 March minus one month is 28 February 2026, a stored day
    assert r.start_date == date(2026, 2, 28)
    assert r.trading_days_used == 32


def test_dividend_makes_total_return_beat_price_return():
    # Before a ₹2 dividend, adjusted close sits ₹2 below close
    closes = [100.0] * 20 + [98.0] * 20
    adjusted = [98.0] * 20 + [98.0] * 20
    r = summarize(series(closes, adjusted), "1m")
    assert r.price_return.value == -0.02  # the share price fell by the dividend
    assert r.total_return.value == 0.0  # the shareholder lost nothing
    assert r.total_return.value > r.price_return.value


def test_drawdown_from_an_intraday_high():
    closes = [150.0] * 40
    highs = [150.0] * 10 + [200.0] + [150.0] * 29
    r = summarize(series(closes, highs=highs), "1m")
    assert (r.period_high.value, r.period_high_date) == (200.0, date(2026, 3, 2))
    assert r.drawdown_from_high.value == -0.25


def test_period_low_and_its_date():
    lows = [100.0] * 30 + [80.0] + [100.0] * 9
    r = summarize(series([100.0] * 40, lows=lows), "1m")
    assert (r.period_low.value, r.period_low_date) == (80.0, date(2026, 3, 22))


def test_flat_prices_have_zero_volatility_not_nan():
    r = summarize(series([100.0] * 400), "1y")
    assert r.annualized_volatility.value == 0.0


def test_volatility_needs_20_returns():
    r = summarize(series([100.0, 101.0] * 5), "1m")  # 10 days -> 9 returns
    assert r.annualized_volatility.value is None
    assert "at least 20 daily returns" in r.annualized_volatility.reason
    assert "has 9" in r.annualized_volatility.reason


def test_cagr_is_null_for_short_windows():
    r = summarize(series([100.0] * 39 + [110.0]), "1m")
    assert r.cagr.value is None
    assert "shorter than a year" in r.cagr.reason


def test_cagr_for_a_year_or_more():
    r = summarize(series([100.0] * 399 + [110.0]), "1y")
    assert r.cagr.value is not None


def test_cagr_compounds_over_three_years():
    days = 3 * 365 + 10
    r = summarize(series([100.0] * (days - 1) + [200.0]), "3y")
    years = (r.end_date - r.start_date).days / 365.25
    assert r.cagr.value == pytest.approx(2 ** (1 / years) - 1, abs=1e-4)


def test_short_history_returns_what_exists_with_a_caveat():
    r = summarize(series([100.0] * 300), "5y")
    assert r.period_requested == "5y"
    assert r.period_covered == "299 calendar days"
    assert r.trading_days_used == 300
    caveat = r.caveats[0]
    assert caveat.code == "short_price_history"
    assert "Only 300 trading days" in caveat.message
    assert r.cagr.value is None  # under a year of history


def test_full_period_has_no_history_caveat():
    r = summarize(series([100.0] * 400), "1y")
    assert r.period_covered == "1y"
    assert r.caveats == []


def test_stale_prices_get_the_staleness_caveat():
    r = summarize(series([100.0] * 400), "1y", today=END + timedelta(days=5))
    assert [c.code for c in r.caveats] == ["price_data_stale"]


def test_decimal_inputs_from_the_database_work():
    from decimal import Decimal

    df = series([Decimal("100")] * 39 + [Decimal("110")])
    assert summarize(df, "1m").price_return.value == 0.10


def test_volatility_is_annualised_with_sqrt_252():
    # 41 days, log returns alternating +1% / -1%: mean 0, so the sample std is
    # 0.01 * sqrt(40/39), and annualised: x sqrt(252), about 0.1608 by hand
    log_returns = [0.01 if i % 2 == 0 else -0.01 for i in range(40)]
    adjusted = list(100 * np.exp(np.concatenate([[0.0], np.cumsum(log_returns)])))
    # "3m" is longer than the series, so all 40 returns are in the window
    r = summarize(series(adjusted), "3m")
    assert r.trading_days_used == 41
    expected = 0.01 * math.sqrt(40 / 39) * math.sqrt(252)
    assert r.annualized_volatility.value == pytest.approx(expected, abs=1e-4)
    assert r.annualized_volatility.value == pytest.approx(0.1608, abs=1e-4)
