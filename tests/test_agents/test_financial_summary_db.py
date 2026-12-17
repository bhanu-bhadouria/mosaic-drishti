"""get_financial_summary against the Postgres test database (rolled back per test)."""

from datetime import date

import pandas as pd
import pytest
from sqlalchemy import select

from agents.tools.financials import (
    QUARTERLY_NOTE,
    AnnualPeriod,
    FinancialSummary,
    QuarterlyPeriod,
    _financial_summary,
)
from agents.tools.reasons import NOT_RECORDED, NOT_REPORTED, REASON_TEXT
from agents.tools.schemas import ToolError
from data.ingestion.corporate_actions import store_splits
from data.ingestion.financials_ingestion import store_financials
from data.ingestion.plausibility import update_plausibility_flags
from data.ingestion.price_ingestion import store_prices
from data.ingestion.ratios import update_ratios
from data.ingestion.stocks import upsert_stock
from data.schemas.models import Stock

pytestmark = pytest.mark.integration

FY24, FY25, FY26 = date(2024, 3, 31), date(2025, 3, 31), date(2026, 3, 31)
INFO = {
    "name": "X",
    "sector": "Technology",
    "industry": "IT",
    "exchange": "NSE",
    "financial_currency": "INR",
}


def _period(period_type, period_date, notes=None, **overrides):
    """A validated-shape row; ebit is deliberately unreported (NaN, no note)."""
    row = {
        "period_type": period_type,
        "period_date": period_date,
        "revenue": 2_670_210_000_000.0,  # ₹2,67,021 crore
        "net_income": 100.0,
        "eps": 10.0,
        "ebit": float("nan"),
        "total_debt": 100.0,
        "stockholders_equity": 500.0,
        "total_assets": 1000.0,
        "current_liabilities": 200.0,
        "validation_notes": notes,
    }
    return {**row, **overrides}


def _ingest(session, symbol, info, periods):
    """Store a stock, a close of 200 on each period end, its periods, and its ratios."""
    stock_id = upsert_stock(session, symbol, info)
    prices = [
        {"date": p["period_date"], "open_price": 200.0, "high": 200.0, "low": 200.0}
        | {"close": 200.0, "adjusted_close": 200.0, "volume": 1.0}
        for p in periods
    ]
    store_prices(session, stock_id, pd.DataFrame(prices))
    store_financials(session, stock_id, pd.DataFrame(periods))
    update_plausibility_flags(session, stock_id, symbol)
    update_ratios(session, stock_id)
    return stock_id


@pytest.fixture
def tcs(db_session):
    _ingest(
        db_session,
        "TCS.NS",
        INFO,
        [
            _period("annual", FY24),
            _period("annual", FY25, notes={"eps": "eps_mismatch"}, eps=float("nan")),
            _period("annual", FY26),
            _period("quarterly", date(2025, 12, 31)),
            _period("quarterly", FY26),
        ],
    )


def test_annual_rows_carry_values_and_recorded_reasons(db_session, tcs):
    result = _financial_summary(db_session, "TCS.NS", "annual", 4)

    assert isinstance(result, FinancialSummary)
    assert [p.period_label for p in result.periods] == ["FY2026", "FY2025", "FY2024"]
    assert (result.periods_requested, result.periods_available) == (4, 3)
    assert result.note is None
    assert all(isinstance(p, AnnualPeriod) for p in result.periods)

    fy26, fy25 = result.periods[0], result.periods[1]
    assert (fy26.revenue_crore.value, fy26.revenue_crore.unit) == (
        267021.0,
        "INR_crore",
    )
    assert (fy26.roe.value, fy26.roe.unit) == (0.2, "fraction")
    assert (fy26.pe_ratio.value, fy26.pe_ratio.unit) == (20.0, "times")
    # A field nulled by validation: its rule's sentence
    assert fy25.eps.reason == REASON_TEXT["eps_mismatch"]
    # A ratio that needed it: the ratio note's sentence
    assert fy25.pe_ratio.reason == REASON_TEXT["missing_input"]
    # A field with no note: not reported, never a guessed reason
    assert fy26.ebit_crore.reason == NOT_REPORTED
    assert fy26.roce.reason == REASON_TEXT["missing_input"]


def test_bank_de_gets_the_financial_sector_sentence(db_session):
    bank = {**INFO, "sector": "Financial Services"}
    _ingest(db_session, "ICICIBANK.NS", bank, [_period("annual", FY26)])
    result = _financial_summary(db_session, "ICICIBANK.NS")
    assert result.periods[0].debt_to_equity.reason == REASON_TEXT["financial_sector"]
    assert [c.code for c in result.caveats] == ["financial_sector_fields"]


@pytest.mark.parametrize("period_type", ["annual", "quarterly"])
def test_hdfc_bank_withholds_every_statement_figure_and_ratio(db_session, period_type):
    bank = {**INFO, "sector": "Financial Services"}
    _ingest(db_session, "HDFCBANK.NS", bank, [_period(period_type, FY26)])
    result = _financial_summary(db_session, "HDFCBANK.NS", period_type)
    period = result.model_dump()["periods"][0]
    metrics = {k: v for k, v in period.items() if isinstance(v, dict)}
    assert len(metrics) == (13 if period_type == "annual" else 8)
    for name, metric in metrics.items():
        assert metric["value"] is None, name
        assert "US GAAP" in metric["reason"], name
    assert result.caveats[0].code == "hdfc_us_gaap_statements"
    assert "goodwill" in result.caveats[0].message
    assert "minority" not in result.caveats[0].message


def test_a_split_in_or_after_the_returned_periods_gets_a_caveat(db_session, tcs):
    stock_id = db_session.scalar(select(Stock.id).where(Stock.symbol == "TCS.NS"))
    store_splits(
        db_session,
        stock_id,
        pd.DataFrame(
            {"date": [date(2019, 9, 19), date(2025, 8, 26)], "split_ratio": [2.0, 2.0]}
        ),
    )
    result = _financial_summary(db_session, "TCS.NS", "annual", 2)
    (caveat,) = [c for c in result.caveats if c.code == "corporate_action_adjusted"]
    assert "26 Aug 2025 (each share became 2)" in caveat.message
    assert "2019" not in caveat.message  # before the oldest returned period
    # A single FY2026 period starts after 1 Apr 2025, so August 2025 still counts
    one = _financial_summary(db_session, "TCS.NS", "annual", 1)
    assert "corporate_action_adjusted" in [c.code for c in one.caveats]


def test_no_split_no_caveat(db_session, tcs):
    result = _financial_summary(db_session, "TCS.NS")
    assert "corporate_action_adjusted" not in [c.code for c in result.caveats]


def test_quarterly_rows_have_no_ratio_fields_and_one_note(db_session, tcs):
    result = _financial_summary(db_session, "TCS.NS", "quarterly", 4)

    assert result.note == QUARTERLY_NOTE
    assert [p.period_label for p in result.periods] == ["Q4 FY2026", "Q3 FY2026"]
    assert all(type(p) is QuarterlyPeriod for p in result.periods)
    dumped = result.model_dump(mode="json")["periods"][0]
    assert not {"roe", "roce", "debt_to_equity", "pe_ratio", "pb_ratio"} & set(dumped)


def test_periods_limits_rows_newest_first(db_session, tcs):
    result = _financial_summary(db_session, "TCS.NS", "annual", 2)
    assert [p.period_end for p in result.periods] == [FY26, FY25]
    assert result.periods_available == 2


@pytest.mark.parametrize(
    "period_type, periods",
    [("annual", 0), ("annual", 9), ("annual", True), ("monthly", 4)],
)
def test_invalid_arguments(db_session, tcs, period_type, periods):
    result = _financial_summary(db_session, "TCS.NS", period_type, periods)
    assert isinstance(result, ToolError)
    assert result.error == "invalid_input"


def test_no_periods_of_that_type_is_no_data(db_session):
    _ingest(db_session, "INFY.NS", INFO, [_period("annual", FY26)])
    result = _financial_summary(db_session, "INFY.NS", "quarterly")
    assert result.error == "no_data"
    assert "make ingest SYMBOLS=INFY.NS" in result.message


def test_unknown_sector_gets_the_shared_caveat(db_session):
    _ingest(db_session, "TCS.NS", {**INFO, "sector": None}, [_period("annual", FY26)])
    result = _financial_summary(db_session, "TCS.NS")
    # The TCS price caveat depends on symbol and period only, so it still applies;
    # the lease caveat needs a known non-financial sector, so it doesn't
    assert [c.code for c in result.caveats] == [
        "sector_unknown",
        "tcs_fy2026_price_unverified",
    ]
    assert result.periods[0].debt_to_equity.reason == REASON_TEXT["sector_unknown"]


def test_a_name_must_be_resolved_first(db_session, tcs):
    result = _financial_summary(db_session, "tata consultancy")
    assert result.error == "invalid_input"
    assert "resolve_symbol" in result.message


def test_fallback_reason_is_logged(db_session, caplog):
    # Financials stored without running update_ratios: NULL ratios, no notes
    stock_id = upsert_stock(db_session, "TCS.NS", INFO)
    store_financials(db_session, stock_id, pd.DataFrame([_period("annual", FY26)]))

    with caplog.at_level("WARNING", logger="agents.tools.financials"):
        result = _financial_summary(db_session, "TCS.NS")

    assert result.periods[0].roe.reason == NOT_RECORDED
    assert len(caplog.records) == 5  # one per ratio
    assert "roe is NULL with no ratio note" in caplog.text


# ── Statements not in rupees ──────────────────────────────────────────────────

RAW_FIELDS = [
    "revenue_crore",
    "net_income_crore",
    "eps",
    "ebit_crore",
    "total_debt_crore",
    "stockholders_equity_crore",
    "total_assets_crore",
    "current_liabilities_crore",
]


def test_usd_statements_withhold_money_and_eps_but_keep_currency_free_ratios(
    db_session,
):
    usd = {**INFO, "financial_currency": "USD"}
    _ingest(db_session, "INFY.NS", usd, [_period("annual", FY26, ebit=150.0)])
    result = _financial_summary(db_session, "INFY.NS")
    fy26 = result.periods[0]

    for field in RAW_FIELDS:
        metric = getattr(fy26, field)
        assert metric.value is None, field
        assert metric.reason == (
            "Not shown: reported in USD, not ₹; currency conversion isn't supported yet."
        )
    # Same currency on both sides: the ratio is correct whatever the currency
    assert fy26.roe.value == pytest.approx(0.20)
    assert fy26.debt_to_equity.value == pytest.approx(0.20)
    assert fy26.roce.value == pytest.approx(0.1875)
    # A rupee price over a dollar EPS isn't
    assert fy26.pe_ratio.reason == REASON_TEXT["non_inr_reporting"]
    assert fy26.pb_ratio.reason == REASON_TEXT["non_inr_reporting"]

    (caveat,) = [c for c in result.caveats if c.code == "non_inr_reporting"]
    assert "reported in USD, not rupees" in caveat.message


def test_unknown_currency_is_withheld_too(db_session):
    unknown = {**INFO, "financial_currency": None}
    _ingest(db_session, "INFY.NS", unknown, [_period("quarterly", FY26)])
    result = _financial_summary(db_session, "INFY.NS", "quarterly")
    assert "reporting currency is unknown" in result.periods[0].revenue_crore.reason
    (caveat,) = [c for c in result.caveats if c.code == "non_inr_reporting"]
    assert "in an unknown currency" in caveat.message


def test_inr_statements_have_no_currency_caveat(db_session, tcs):
    result = _financial_summary(db_session, "TCS.NS")
    assert "non_inr_reporting" not in [c.code for c in result.caveats]
    assert result.periods[0].revenue_crore.value is not None


def test_a_flagged_jump_gets_the_implausible_change_caveat(db_session):
    _ingest(
        db_session,
        "INFY.NS",
        INFO,
        [_period("annual", FY25), _period("annual", FY26, total_debt=310.0)],
    )
    result = _financial_summary(db_session, "INFY.NS")
    (caveat,) = [c for c in result.caveats if c.code == "implausible_change"]
    assert "total debt for FY2026 is 3.1x the FY2025 figure" in caveat.message


def test_no_jump_no_implausible_change_caveat(db_session, tcs):
    result = _financial_summary(db_session, "TCS.NS")
    assert "implausible_change" not in [c.code for c in result.caveats]


def test_withheld_figures_get_no_implausible_change_caveat(db_session):
    bank = {**INFO, "sector": "Financial Services"}
    _ingest(
        db_session,
        "HDFCBANK.NS",
        bank,
        [_period("annual", FY25), _period("annual", FY26, total_assets=5000.0)],
    )
    result = _financial_summary(db_session, "HDFCBANK.NS")
    assert "implausible_change" not in [c.code for c in result.caveats]


def test_equity_turning_negative_gets_its_own_wording(db_session):
    _ingest(
        db_session,
        "INFY.NS",
        INFO,
        [_period("annual", FY25), _period("annual", FY26, stockholders_equity=-50.0)],
    )
    result = _financial_summary(db_session, "INFY.NS")
    (caveat,) = [c for c in result.caveats if c.code == "implausible_change"]
    assert "shareholders' equity for FY2026 turned negative" in caveat.message


def test_annual_and_quarterly_flags_on_the_same_date_are_one_caveat_entry(db_session):
    # ITC's case: debt jumps 8.42x in both the annual and the quarterly balance sheet
    _ingest(
        db_session,
        "ITC.NS",
        INFO,
        [
            _period("annual", FY25),
            _period("annual", FY26, total_debt=842.0),
            _period("quarterly", FY25),
            _period("quarterly", FY26, total_debt=842.0),
        ],
    )
    for period_type, labels in [
        ("annual", "FY2026 and Q4 FY2026"),
        ("quarterly", "Q4 FY2026 and FY2026"),
    ]:
        result = _financial_summary(db_session, "ITC.NS", period_type)
        (caveat,) = [c for c in result.caveats if c.code == "implausible_change"]
        assert (
            f"total debt for {labels} (both ending 31 Mar 2026) is 8.42x"
            in caveat.message
        )
        assert caveat.message.count("total debt") == 1
