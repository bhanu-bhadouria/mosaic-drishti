"""
get_company_profile(): who a company is, and what data we hold for it.

Core and shell: _company_profile(session, symbol) does the work and is what the
tests call; get_company_profile(symbol) opens a read-only session around it and
is the only thing the LLM sees.
"""

from datetime import date

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agents.tools.caveats import SECTOR_UNKNOWN, caveats_for
from agents.tools.freshness import market_today, stale_price_caveat
from agents.tools.schemas import Metric, ToolError, ToolResult
from agents.tools.symbols import require_symbol
from data.database import get_read_session
from data.schemas.models import FinancialData, PriceHistory, Stock


# Stored fields this result contains, for matching known issues
PROFILE_FIELDS = ["close"]


class CompanyProfile(ToolResult):
    """A company's identity, latest price, and how much stored data covers it.

    as_of is when ingestion last ran for this stock.
    """

    symbol: str = Field(description='Exchange symbol, e.g. "TCS.NS".')
    name: str = Field(description="Company name.")
    sector: str | None = Field(description="Sector; null if unknown (see caveats).")
    industry: str | None = Field(description="Industry; null if unknown.")
    exchange: str = Field(description='Exchange, e.g. "NSE".')
    latest_close: Metric = Field(description="Most recent stored closing price.")
    latest_price_date: date = Field(description="Trading day of latest_close.")
    first_price_date: date = Field(description="Earliest stored trading day.")
    trading_days: int = Field(description="Number of stored daily prices.")
    annual_periods: int = Field(
        description="Number of stored annual financial periods."
    )
    latest_annual_period: date | None = Field(
        description="End date of the latest annual period; null if none stored."
    )
    quarterly_periods: int = Field(
        description="Number of stored quarterly financial periods."
    )
    latest_quarterly_period: date | None = Field(
        description="End date of the latest quarter; null if none stored."
    )


def _company_profile(
    session: Session, symbol: str, today: date | None = None
) -> CompanyProfile | ToolError:
    """Build the profile from the database. today is injectable for tests."""
    symbol = require_symbol(symbol)
    if isinstance(symbol, ToolError):
        return symbol

    no_data = ToolError(
        error="no_data",
        message=(
            f"{symbol} is in the universe but has no stored data yet; "
            f"run `make ingest SYMBOLS={symbol}`."
        ),
    )
    stock = session.scalars(select(Stock).where(Stock.symbol == symbol)).one_or_none()
    if stock is None:
        return no_data
    first_date, last_date, trading_days = session.execute(
        select(
            func.min(PriceHistory.date), func.max(PriceHistory.date), func.count()
        ).where(PriceHistory.stock_id == stock.id)
    ).one()
    if trading_days == 0:
        return no_data

    close = session.scalar(
        select(PriceHistory.close).where(
            PriceHistory.stock_id == stock.id, PriceHistory.date == last_date
        )
    )
    periods = {
        period_type: (count, latest)
        for period_type, count, latest in session.execute(
            select(
                FinancialData.period_type,
                func.count(),
                func.max(FinancialData.period_date),
            )
            .where(FinancialData.stock_id == stock.id)
            .group_by(FinancialData.period_type)
        )
    }
    annual = periods.get("annual", (0, None))
    quarterly = periods.get("quarterly", (0, None))

    caveats = []
    if stock.sector is None:
        caveats.append(SECTOR_UNKNOWN)
    stale = stale_price_caveat(last_date, today or market_today())
    if stale:
        caveats.append(stale)
    # The profile returns no financial fields, so field-level issues don't apply
    caveats += caveats_for(stock.symbol, stock.sector, PROFILE_FIELDS, period_ends=[])

    return CompanyProfile(
        as_of=stock.updated_at,
        caveats=caveats,
        symbol=stock.symbol,
        name=stock.name,
        sector=stock.sector,
        industry=stock.industry,
        exchange=stock.exchange,
        latest_close=(
            Metric(value=float(close), unit="INR_per_share")
            if close is not None
            else Metric(
                unit="INR_per_share", reason="No close stored for the latest day."
            )
        ),
        latest_price_date=last_date,
        first_price_date=first_date,
        trading_days=trading_days,
        annual_periods=annual[0],
        latest_annual_period=annual[1],
        quarterly_periods=quarterly[0],
        latest_quarterly_period=quarterly[1],
    )


def get_company_profile(symbol: str) -> CompanyProfile | ToolError:
    """A company's identity, sector, latest price, and data coverage. Takes a symbol only."""
    with get_read_session() as session:
        return _company_profile(session, symbol)
