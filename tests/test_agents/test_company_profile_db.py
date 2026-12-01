"""get_company_profile against the Postgres test database (rolled back per test)."""

from datetime import date

import pandas as pd
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import InternalError

from agents.tools.profile import CompanyProfile, _company_profile
from agents.tools.schemas import ToolError
from data.database import read_only_sessionmaker
from data.ingestion.financials_ingestion import store_financials
from data.ingestion.price_ingestion import store_prices
from data.ingestion.stocks import upsert_stock
from data.schemas.models import Stock

pytestmark = pytest.mark.integration

TCS_INFO = {
    "name": "Tata Consultancy Services",
    "sector": "Technology",
    "industry": "IT",
    "exchange": "NSE",
    "financial_currency": "INR",
}


def _financials(*periods: tuple[str, date]) -> pd.DataFrame:
    """Validated-shape financial rows; only the period matters for coverage."""
    values = dict.fromkeys(
        ["revenue", "net_income", "eps", "ebit", "total_debt"]
        + ["stockholders_equity", "total_assets", "current_liabilities"],
        1.0,
    )
    return pd.DataFrame(
        [
            {"period_type": t, "period_date": d, **values, "validation_notes": None}
            for t, d in periods
        ]
    )


@pytest.fixture
def ingested_tcs(db_session, make_prices):
    """TCS with 10 days of prices (2024-01-01 to 01-10) and 1 annual + 2 quarterly periods."""
    stock_id = upsert_stock(db_session, "TCS.NS", TCS_INFO)
    prices = make_prices(10)
    prices.loc[9, "close"] = 3456.78  # the latest close
    store_prices(db_session, stock_id, prices)
    store_financials(
        db_session,
        stock_id,
        _financials(
            ("annual", date(2023, 3, 31)),
            ("quarterly", date(2023, 9, 30)),
            ("quarterly", date(2023, 12, 31)),
        ),
    )
    return stock_id


def test_fully_ingested_stock(db_session, ingested_tcs):
    result = _company_profile(db_session, "tcs", today=date(2024, 1, 12))

    assert isinstance(result, CompanyProfile)
    assert (result.symbol, result.name, result.exchange) == (
        "TCS.NS",
        "Tata Consultancy Services",
        "NSE",
    )
    assert (result.sector, result.industry) == ("Technology", "IT")
    assert (result.latest_close.value, result.latest_close.unit) == (
        3456.78,
        "INR_per_share",
    )
    assert (
        result.first_price_date,
        result.latest_price_date,
        result.trading_days,
    ) == (date(2024, 1, 1), date(2024, 1, 10), 10)
    assert (result.annual_periods, result.latest_annual_period) == (
        1,
        date(2023, 3, 31),
    )
    assert (result.quarterly_periods, result.latest_quarterly_period) == (
        2,
        date(2023, 12, 31),
    )
    updated_at = db_session.scalar(
        select(Stock.updated_at).where(Stock.id == ingested_tcs)
    )
    assert result.as_of == updated_at
    assert result.caveats == []


def test_stale_prices_get_a_caveat(db_session, ingested_tcs):
    result = _company_profile(db_session, "TCS.NS", today=date(2024, 1, 15))  # 5 days
    assert [c.code for c in result.caveats] == ["price_data_stale"]


def test_unknown_sector_gets_a_caveat(db_session, make_prices):
    stock_id = upsert_stock(db_session, "TCS.NS", {**TCS_INFO, "sector": None})
    store_prices(db_session, stock_id, make_prices(3))
    result = _company_profile(db_session, "TCS.NS", today=date(2024, 1, 4))

    assert result.sector is None
    assert result.caveats[0].code == "sector_unknown"
    assert "D/E and ROCE were not computed" in result.caveats[0].message
    assert (result.annual_periods, result.latest_annual_period) == (0, None)


def test_universe_stock_without_data_is_no_data(db_session):
    result = _company_profile(db_session, "INFY.NS")
    assert isinstance(result, ToolError)
    assert result.error == "no_data"
    assert "make ingest SYMBOLS=INFY.NS" in result.message


def test_a_name_is_sent_to_resolve_symbol(db_session, ingested_tcs):
    result = _company_profile(db_session, "tata consultancy")
    assert isinstance(result, ToolError)
    assert result.error == "invalid_input"
    assert "resolve_symbol" in result.message


def test_read_only_session_refuses_writes(test_engine):
    with read_only_sessionmaker(test_engine)() as session:
        assert session.execute(text("SELECT 1")).scalar_one() == 1  # reads work
        with pytest.raises(InternalError, match="read-only transaction"):
            session.execute(
                text(
                    "INSERT INTO stocks (symbol, name, exchange) VALUES ('X.NS', 'X', 'NSE')"
                )
            )
