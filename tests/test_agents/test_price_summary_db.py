"""get_price_summary against the Postgres test database (rolled back per test)."""

from datetime import date

import pytest

from agents.tools.prices import PriceSummary, _price_summary
from agents.tools.schemas import ToolError
from data.ingestion.price_ingestion import store_prices
from data.ingestion.stocks import upsert_stock

pytestmark = pytest.mark.integration

INFO = {
    "name": "Tata Consultancy Services",
    "sector": "Technology",
    "industry": "IT",
    "exchange": "NSE",
    "financial_currency": "INR",
}


@pytest.fixture
def tcs(db_session, make_prices):
    """400 days of TCS prices, 2024-01-01 to 2025-02-03."""
    stock_id = upsert_stock(db_session, "TCS.NS", INFO)
    prices = make_prices(400)
    prices.loc[399, ["close", "adjusted_close"]] = [111.1, 110.55]
    store_prices(db_session, stock_id, prices)


def test_tcs_one_year(db_session, tcs):
    result = _price_summary(db_session, "tcs", "1y", today=date(2025, 2, 4))

    assert isinstance(result, PriceSummary)
    assert (result.symbol, result.period_covered) == ("TCS.NS", "1y")
    assert (result.start_date, result.end_date) == (date(2024, 2, 3), date(2025, 2, 3))
    assert result.end_close.value == 111.1
    assert result.price_return.value == round(111.1 / 101 - 1, 4)
    assert result.total_return.value == round(110.55 / 100.5 - 1, 4)
    assert result.cagr.value is not None
    assert result.caveats == []


def test_a_name_must_be_resolved_first(db_session, tcs):
    result = _price_summary(db_session, "tata consultancy")
    assert isinstance(result, ToolError)
    assert "resolve_symbol" in result.message


def test_no_prices_is_no_data(db_session):
    result = _price_summary(db_session, "INFY.NS")
    assert result.error == "no_data"
    assert "make ingest SYMBOLS=INFY.NS" in result.message


def test_invalid_period(db_session, tcs):
    result = _price_summary(db_session, "TCS.NS", "2y")
    assert result.error == "invalid_input"
    assert "1m, 3m, 6m, 1y, 3y, 5y" in result.message
