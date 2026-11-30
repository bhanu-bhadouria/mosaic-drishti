"""
get_price_summary(): how a stock's price has behaved over a period.

Two different returns, because they answer different questions:
- price_return uses close: "how much did the share price move?"
- total_return uses adjusted_close, which builds in dividends: "what did a
  shareholder actually earn?"
(P/E is the reverse: it needs the price actually paid at the time, so it uses
close. Same two columns, opposite choice, because the question differs.)

summarize_prices() is a pure function over a price DataFrame, so the statistics
are tested with hand-made series; _price_summary() reads the database, and
get_price_summary() wraps it in a read-only session.
"""

import math
from datetime import date, datetime
from typing import Literal, get_args

import numpy as np
import pandas as pd
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.tools.caveats import caveats_for
from agents.tools.freshness import market_today, stale_price_caveat
from agents.tools.schemas import Caveat, Metric, ToolError, ToolResult
from agents.tools.symbols import require_symbol
from data.database import get_read_session
from data.schemas.models import PriceHistory, Stock

Period = Literal["1m", "3m", "6m", "1y", "3y", "5y"]
_OFFSETS = {
    "1m": pd.DateOffset(months=1),
    "3m": pd.DateOffset(months=3),
    "6m": pd.DateOffset(months=6),
    "1y": pd.DateOffset(years=1),
    "3y": pd.DateOffset(years=3),
    "5y": pd.DateOffset(years=5),
}

# NSE trades about 252 days a year; scales daily volatility to annual (x sqrt(252))
TRADING_DAYS_PER_YEAR = 252
# Fewer daily returns than this and a standard deviation is mostly noise
MIN_RETURNS_FOR_VOLATILITY = 20
# CAGR only for windows of at least a year: annualising a short window turns a
# 3% month into "42% a year", technically correct and badly misleading
MIN_DAYS_FOR_CAGR = 365

# Stored fields this result is built from, for matching known issues
PRICE_FIELDS = ["close", "adjusted_close", "high", "low"]


class PriceSummary(ToolResult):
    """Price behaviour over a period: returns, range, drawdown and volatility.

    as_of is when ingestion last ran for this stock. Fractions: 0.1 = 10%.
    """

    symbol: str = Field(description='Exchange symbol, e.g. "TCS.NS".')
    name: str = Field(description="Company name.")
    period_requested: Period = Field(description="The period asked for.")
    period_covered: str = Field(
        description='The period actually covered: the same code, or e.g. "300 calendar days" if history is shorter.'
    )
    start_date: date = Field(description="First trading day used.")
    end_date: date = Field(description="Last trading day used (the latest stored).")
    trading_days_used: int = Field(description="Number of trading days in the window.")
    start_close: Metric = Field(description="Close on start_date, ₹ per share.")
    end_close: Metric = Field(description="Close on end_date, ₹ per share.")
    price_return: Metric = Field(
        description="Share price change over the window (close only, no dividends)."
    )
    total_return: Metric = Field(
        description="What a shareholder earned over the window, dividends included (adjusted close)."
    )
    cagr: Metric = Field(
        description="Total return per year, compounded; only for windows of a year or more."
    )
    period_high: Metric = Field(
        description="Highest intraday price in the window (daily high), ₹ per share."
    )
    period_high_date: date = Field(description="Day of period_high.")
    period_low: Metric = Field(
        description="Lowest intraday price in the window (daily low), ₹ per share."
    )
    period_low_date: date = Field(description="Day of period_low.")
    drawdown_from_high: Metric = Field(
        description="How far end_close is below period_high: negative, or 0 at the high."
    )
    annualized_volatility: Metric = Field(
        description="Std. dev. of daily log returns (adjusted close) x sqrt(252)."
    )


def _price(value: float) -> Metric:
    return Metric(value=round(float(value), 2), unit="INR_per_share")


def _fraction(value: float) -> Metric:
    return Metric(value=round(float(value), 4), unit="fraction")


def _ratio(end: float, start: float, what: str) -> Metric:
    if not start > 0 or math.isnan(end):
        return Metric(
            unit="fraction",
            reason=f"Not calculated: {what} is missing or not positive.",
        )
    return _fraction(end / start - 1)


def summarize_prices(
    prices: pd.DataFrame,
    period: Period,
    *,
    symbol: str,
    name: str,
    sector: str | None,
    as_of: datetime,
    today: date,
) -> PriceSummary:
    """The summary for one stock's prices (columns: date, close, adjusted_close, high, low).

    The window ends on the latest stored day and starts on the last trading day on
    or before (latest - period). If history is shorter, it starts on the first
    stored day and a caveat says so.
    """
    df = prices.copy()
    df["date"] = pd.to_datetime(df["date"])
    for col in PRICE_FIELDS:
        df[col] = df[col].astype("float64")  # values from the database are Decimal
    df = df.sort_values("date", ignore_index=True)

    end = df.iloc[-1]
    target = end["date"] - _OFFSETS[period]
    on_or_before = df[df["date"] <= target]
    full = not on_or_before.empty
    window = df[
        df["date"] >= (on_or_before.iloc[-1]["date"] if full else df.iloc[0]["date"])
    ]
    start = window.iloc[0]
    span_days = (end["date"] - start["date"]).days

    caveats = []
    if not full:
        caveats.append(
            Caveat(
                code="short_price_history",
                message=(
                    f"Only {len(window)} trading days of history are available "
                    f"(since {start['date'].date().isoformat()}); the full {period} period isn't covered."
                ),
            )
        )
    stale = stale_price_caveat(end["date"].date(), today)
    if stale:
        caveats.append(stale)
    caveats += caveats_for(
        symbol, sector, PRICE_FIELDS, period_ends=[end["date"].date()]
    )

    total_return = _ratio(
        end["adjusted_close"], start["adjusted_close"], "the adjusted close"
    )
    if span_days < MIN_DAYS_FOR_CAGR:
        cagr = Metric(
            unit="fraction",
            reason="Not calculated for windows shorter than a year: annualising a short-term return would be misleading.",
        )
    elif total_return.value is None:
        cagr = Metric(unit="fraction", reason=total_return.reason)
    else:
        years = span_days / 365.25
        cagr = _fraction((1 + total_return.value) ** (1 / years) - 1)

    log_returns = np.log(window["adjusted_close"]).diff().dropna()
    if len(log_returns) < MIN_RETURNS_FOR_VOLATILITY:
        volatility = Metric(
            unit="fraction",
            reason=(
                f"Not calculated: needs at least {MIN_RETURNS_FOR_VOLATILITY} daily returns, "
                f"and the window has {len(log_returns)}."
            ),
        )
    else:
        volatility = _fraction(log_returns.std() * math.sqrt(TRADING_DAYS_PER_YEAR))

    high_row = window.loc[window["high"].idxmax()]
    low_row = window.loc[window["low"].idxmin()]
    return PriceSummary(
        as_of=as_of,
        caveats=caveats,
        symbol=symbol,
        name=name,
        period_requested=period,
        period_covered=period if full else f"{span_days} calendar days",
        start_date=start["date"].date(),
        end_date=end["date"].date(),
        trading_days_used=len(window),
        start_close=_price(start["close"]),
        end_close=_price(end["close"]),
        price_return=_ratio(end["close"], start["close"], "the close"),
        total_return=total_return,
        cagr=cagr,
        period_high=_price(high_row["high"]),
        period_high_date=high_row["date"].date(),
        period_low=_price(low_row["low"]),
        period_low_date=low_row["date"].date(),
        drawdown_from_high=_ratio(end["close"], high_row["high"], "the period high"),
        annualized_volatility=volatility,
    )


def _price_summary(
    session: Session, symbol: str, period: str = "1y", today: date | None = None
) -> PriceSummary | ToolError:
    """Load one stock's prices and summarise them. today is injectable for tests."""
    if period not in get_args(Period):
        return ToolError(
            error="invalid_input",
            message=f"period must be one of {', '.join(get_args(Period))}.",
        )
    symbol = require_symbol(symbol)
    if isinstance(symbol, ToolError):
        return symbol

    no_data = ToolError(
        error="no_data",
        message=f"No prices are stored for {symbol}; run `make ingest SYMBOLS={symbol}`.",
    )
    stock = session.scalars(select(Stock).where(Stock.symbol == symbol)).one_or_none()
    if stock is None:
        return no_data
    prices = pd.read_sql(
        select(
            PriceHistory.date,
            PriceHistory.close,
            PriceHistory.adjusted_close,
            PriceHistory.high,
            PriceHistory.low,
        ).where(PriceHistory.stock_id == stock.id),
        session.connection(),
    )
    if prices.empty:
        return no_data

    return summarize_prices(
        prices,
        period,
        symbol=stock.symbol,
        name=stock.name,
        sector=stock.sector,
        as_of=stock.updated_at,
        today=today or market_today(),
    )


def get_price_summary(symbol: str, period: Period = "1y") -> PriceSummary | ToolError:
    """Price returns, range, drawdown and volatility over a period. Takes a symbol only."""
    with get_read_session() as session:
        return _price_summary(session, symbol, period)
