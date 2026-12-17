"""Integration tests against the real Postgres test database (mosaic_drishti_test).

Each test runs in a transaction that's rolled back. The network is always mocked.
"""

from datetime import date
from decimal import Decimal
from unittest import mock

import pandas as pd
import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import func, select, text

from data.ingestion import pipeline
from data.ingestion.exceptions import NoDataError
from data.ingestion.financials_ingestion import store_financials
from data.ingestion.price_ingestion import store_prices
from data.ingestion.ratios import update_ratios
from data.ingestion.stocks import upsert_stock
from data.ingestion.corporate_actions import store_splits
from data.schemas.models import FinancialData, PriceHistory, Stock

pytestmark = pytest.mark.integration

TCS_INFO = {
    "name": "Tata Consultancy Services",
    "sector": "Technology",
    "industry": "IT",
    "exchange": "NSE",
    "financial_currency": "INR",
}
FY26 = date(2026, 3, 31)


def _valid_financials(**overrides) -> pd.DataFrame:
    """One annual period in the shape validate_financials returns."""
    row = {
        "period_type": "annual",
        "period_date": FY26,
        "revenue": 1000.0,
        "net_income": 100.0,
        "eps": 10.0,
        "ebit": 150.0,
        "total_debt": 100.0,
        "stockholders_equity": 500.0,
        "total_assets": 1000.0,
        "current_liabilities": 200.0,
        "validation_notes": None,
    }
    return pd.DataFrame([{**row, **overrides}])


def _stored(session, column, stock_id):
    return session.scalar(select(column).where(FinancialData.stock_id == stock_id))


def test_migrations_build_the_schema_from_scratch(db_session, alembic_config):
    head = db_session.execute(
        text("SELECT version_num FROM alembic_version")
    ).scalar_one()
    # Alembic's own head, so this doesn't break when the next migration is added
    assert head == ScriptDirectory.from_config(alembic_config).get_current_head()
    columns = db_session.execute(
        text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'financial_data'"
        )
    ).scalars()
    assert {
        "ebit",
        "total_debt",
        "stockholders_equity",
        "total_assets",
        "current_liabilities",
    } <= set(columns)


def test_store_prices_twice_is_idempotent_and_updates(db_session, make_prices):
    stock_id = upsert_stock(db_session, "TCS.NS", TCS_INFO)
    prices = make_prices(5)
    count = (
        select(func.count())
        .select_from(PriceHistory)
        .where(PriceHistory.stock_id == stock_id)
    )

    assert store_prices(db_session, stock_id, prices) == 5
    store_prices(
        db_session, stock_id, prices.assign(adjusted_close=99.0)
    )  # e.g. a new dividend

    assert db_session.scalar(count) == 5
    assert db_session.scalar(select(PriceHistory.adjusted_close).limit(1)) == Decimal(
        "99.0000"
    )


def test_upsert_stock_keeps_sector_and_currency_when_info_failed(db_session):
    first_id = upsert_stock(db_session, "TCS.NS", TCS_INFO)
    failed = {**TCS_INFO, "sector": None, "industry": None, "financial_currency": None}
    second_id = upsert_stock(db_session, "TCS.NS", failed)

    assert first_id == second_id
    stock = db_session.execute(
        select(Stock.sector, Stock.industry, Stock.financial_currency).where(
            Stock.id == first_id
        )
    ).one()
    assert tuple(stock) == ("Technology", "IT", "INR")


def test_update_ratios_reads_the_stored_currency(db_session):
    stock_id = upsert_stock(
        db_session, "INFY.NS", {**TCS_INFO, "financial_currency": "USD"}
    )
    price = {"date": FY26, "open_price": 200.0, "high": 200.0, "low": 200.0}
    price |= {"close": 200.0, "adjusted_close": 200.0, "volume": 1.0}
    store_prices(db_session, stock_id, pd.DataFrame([price]))
    store_financials(db_session, stock_id, _valid_financials())
    update_ratios(db_session, stock_id)

    row = db_session.scalars(
        select(FinancialData).where(FinancialData.stock_id == stock_id)
    ).one()
    assert row.pe_ratio is None and row.pb_ratio is None
    assert row.ratio_notes == {
        "pe_ratio": "non_inr_reporting",
        "pb_ratio": "non_inr_reporting",
    }
    assert row.roe is not None and row.debt_to_equity is not None


def test_a_validation_null_overwrites_stored_eps(db_session):
    stock_id = upsert_stock(db_session, "TCS.NS", TCS_INFO)
    store_financials(db_session, stock_id, _valid_financials(eps=44.16))
    proven_wrong = _valid_financials(
        eps=float("nan"), validation_notes={"eps": "eps_mismatch"}
    )
    store_financials(db_session, stock_id, proven_wrong)

    assert _stored(db_session, FinancialData.eps, stock_id) is None
    rows = (
        select(func.count())
        .select_from(FinancialData)
        .where(FinancialData.stock_id == stock_id)
    )
    assert db_session.scalar(rows) == 1


def test_update_ratios_writes_none_over_a_stale_pe(db_session):
    stock_id = upsert_stock(db_session, "TCS.NS", TCS_INFO)
    store_prices(
        db_session,
        stock_id,
        pd.DataFrame(
            [
                {
                    "date": FY26,
                    "open_price": 200.0,
                    "high": 200.0,
                    "low": 200.0,
                    "close": 200.0,
                    "adjusted_close": 200.0,
                    "volume": 1.0,
                }
            ]
        ),
    )
    store_financials(db_session, stock_id, _valid_financials())
    update_ratios(db_session, stock_id)
    assert _stored(db_session, FinancialData.pe_ratio, stock_id) == Decimal("20.0000")

    # A validation NULL (the source reported an impossible EPS) still overwrites
    rejected = _valid_financials(
        eps=float("nan"), validation_notes={"eps": "eps_mismatch"}
    )
    store_financials(db_session, stock_id, rejected)
    assert update_ratios(db_session, stock_id) == 1

    assert _stored(db_session, FinancialData.pe_ratio, stock_id) is None
    assert _stored(db_session, FinancialData.pb_ratio, stock_id) is None
    assert _stored(db_session, FinancialData.roe, stock_id) == Decimal(
        "0.2000"
    )  # doesn't use EPS


def test_ingest_ticker_is_partial_when_financials_fail(
    db_session, test_sessionmaker, make_prices
):
    with (
        mock.patch.object(pipeline, "SessionLocal", test_sessionmaker),
        mock.patch.object(pipeline, "fetch_stock_info", return_value=TCS_INFO),
        mock.patch.object(pipeline, "fetch_prices", return_value=make_prices(100)),
        mock.patch.object(
            pipeline,
            "fetch_financials",
            side_effect=NoDataError("TCS.NS", "no financial statements"),
        ),
    ):
        result = pipeline.ingest_ticker("TCS.NS")

    assert result.status == "partial"
    assert result.financials_error == "NoDataError: TCS.NS: no financial statements"
    assert (result.prices_written, result.financials_written) == (100, 0)
    assert db_session.scalar(select(func.count()).select_from(PriceHistory)) == 100
    assert db_session.scalar(select(func.count()).select_from(FinancialData)) == 0


# ── Notes: why a value is NULL, stored with the NULL ──────────────────────────


def test_validation_notes_round_trip_and_clean_rerun_clears_them(db_session):
    stock_id = upsert_stock(db_session, "TCS.NS", TCS_INFO)
    nulled = _valid_financials(
        eps=float("nan"), validation_notes={"eps": "eps_mismatch"}
    )
    store_financials(db_session, stock_id, nulled)
    stored = _stored(db_session, FinancialData.validation_notes, stock_id)
    assert stored == {"eps": "eps_mismatch"}  # read back as a dict

    store_financials(db_session, stock_id, _valid_financials())  # a clean re-run
    assert _stored(db_session, FinancialData.validation_notes, stock_id) is None
    is_sql_null = select(FinancialData.validation_notes.is_(None))
    assert db_session.scalar(is_sql_null)  # SQL NULL, not the JSON value null


def test_ratio_notes_are_written_and_cleared(db_session):
    stock_id = upsert_stock(db_session, "TCS.NS", TCS_INFO)
    price = {"date": FY26, "open_price": 200.0, "high": 200.0, "low": 200.0}
    store_prices(
        db_session,
        stock_id,
        pd.DataFrame(
            [{**price, "close": 200.0, "adjusted_close": 200.0, "volume": 1.0}]
        ),
    )
    store_financials(db_session, stock_id, _valid_financials(eps=float("nan")))
    update_ratios(db_session, stock_id)
    assert _stored(db_session, FinancialData.ratio_notes, stock_id) == {
        "pe_ratio": "missing_input",
        "pb_ratio": "missing_input",
    }

    store_financials(db_session, stock_id, _valid_financials())  # EPS back
    update_ratios(db_session, stock_id)
    assert _stored(db_session, FinancialData.ratio_notes, stock_id) is None


# ── A stored number is never replaced by NULL just because the source dropped it ─


def _set_fetched_at(session, stock_id, when: date):
    session.execute(
        FinancialData.__table__.update()
        .where(FinancialData.stock_id == stock_id)
        .values(fetched_at=pd.Timestamp(when, tz="UTC").to_pydatetime())
    )


def _split(session, stock_id, when: date, ratio=2.0):
    store_splits(
        session, stock_id, pd.DataFrame({"date": [when], "split_ratio": [ratio]})
    )


def test_a_value_the_source_stops_reporting_is_kept_with_a_warning(db_session, caplog):
    stock_id = upsert_stock(db_session, "TCS.NS", TCS_INFO)
    store_financials(db_session, stock_id, _valid_financials())
    _set_fetched_at(db_session, stock_id, date(2026, 11, 1))

    with caplog.at_level("WARNING", logger="data.ingestion.financials_ingestion"):
        result = store_financials(
            db_session, stock_id, _valid_financials(eps=float("nan"))
        )
    assert (result.written, result.kept, result.dropped) == (1, 1, 0)
    assert _stored(db_session, FinancialData.eps, stock_id) == Decimal("10.0000")
    assert _stored(db_session, FinancialData.retained_from, stock_id) == {
        "eps": "2026-11-01"
    }
    assert _stored(db_session, FinancialData.validation_notes, stock_id) is None
    assert "eps no longer reported by the source; keeping" in caplog.text

    # Kept again on the next run, still dated when the source last reported it
    store_financials(db_session, stock_id, _valid_financials(eps=float("nan")))
    assert _stored(db_session, FinancialData.retained_from, stock_id) == {
        "eps": "2026-11-01"
    }


def test_a_changed_value_updates_and_a_reported_value_clears_retained(db_session):
    stock_id = upsert_stock(db_session, "TCS.NS", TCS_INFO)
    store_financials(db_session, stock_id, _valid_financials())
    store_financials(db_session, stock_id, _valid_financials(eps=float("nan")))
    result = store_financials(db_session, stock_id, _valid_financials(eps=12.5))
    assert (result.kept, result.dropped) == (0, 0)
    assert _stored(db_session, FinancialData.eps, stock_id) == Decimal("12.5000")
    assert _stored(db_session, FinancialData.retained_from, stock_id) is None


def test_a_per_share_value_from_before_a_split_is_nulled_not_kept(db_session):
    stock_id = upsert_stock(db_session, "TCS.NS", TCS_INFO)
    store_financials(db_session, stock_id, _valid_financials())
    _set_fetched_at(db_session, stock_id, date(2025, 8, 1))
    _split(db_session, stock_id, date(2025, 8, 26))  # after EPS was last fetched

    result = store_financials(
        db_session,
        stock_id,
        _valid_financials(eps=float("nan"), net_income=float("nan")),
    )
    assert (result.kept, result.dropped) == (1, 1)
    assert _stored(db_session, FinancialData.eps, stock_id) is None
    assert _stored(db_session, FinancialData.validation_notes, stock_id) == {
        "eps": "dropped_after_corporate_action"
    }
    # Net income isn't per-share: a split doesn't change it, so it's kept
    assert _stored(db_session, FinancialData.net_income, stock_id) == Decimal("100.00")
    assert _stored(db_session, FinancialData.retained_from, stock_id) == {
        "net_income": "2025-08-01"
    }


def test_a_split_before_the_value_was_fetched_doesnt_null_it(db_session):
    stock_id = upsert_stock(db_session, "TCS.NS", TCS_INFO)
    _split(db_session, stock_id, date(2025, 8, 26))
    store_financials(db_session, stock_id, _valid_financials())
    _set_fetched_at(db_session, stock_id, date(2025, 9, 1))  # already restated
    result = store_financials(db_session, stock_id, _valid_financials(eps=float("nan")))
    assert (result.kept, result.dropped) == (1, 0)
    assert _stored(db_session, FinancialData.eps, stock_id) == Decimal("10.0000")


def test_a_split_after_a_kept_value_was_last_reported_nulls_it(db_session):
    # Kept since 1 Nov 2025; later runs move fetched_at on, but not that date
    stock_id = upsert_stock(db_session, "TCS.NS", TCS_INFO)
    store_financials(db_session, stock_id, _valid_financials())
    _set_fetched_at(db_session, stock_id, date(2025, 11, 1))
    store_financials(db_session, stock_id, _valid_financials(eps=float("nan")))
    _split(db_session, stock_id, date(2026, 1, 14))
    result = store_financials(db_session, stock_id, _valid_financials(eps=float("nan")))
    assert result.dropped == 1
    assert _stored(db_session, FinancialData.eps, stock_id) is None


# ── The mass-change safeguard, end to end ─────────────────────────────────────


def _fetched(symbol, make_prices, **financials):
    return pipeline.FetchedTicker(
        symbol=symbol,
        info=TCS_INFO,
        prices=make_prices(3),
        rejected_prices=pd.DataFrame(),
        splits=pd.DataFrame(columns=["date", "split_ratio"]),
        financials=_valid_financials(**financials),
    )


@pytest.fixture
def six_stocks(test_sessionmaker, make_prices):
    """Six universe stocks stored with EPS 10; returns a function that runs
    ingest_all with the given fetched EPS for each."""
    symbols = pipeline.get_all_tickers()[:6]

    def run(eps_by_symbol):
        fetched = {s: _fetched(s, make_prices, eps=eps_by_symbol[s]) for s in symbols}
        with (
            mock.patch.object(pipeline, "SessionLocal", test_sessionmaker),
            mock.patch.object(pipeline, "fetch_ticker", side_effect=fetched.get),
            mock.patch.object(pipeline.time, "sleep"),
        ):
            return pipeline.ingest_all(symbols)

    run({s: 10.0 for s in symbols})
    return symbols, run


def _eps(session, symbol):
    return session.scalar(
        select(FinancialData.eps).join(Stock).where(Stock.symbol == symbol)
    )


def test_eps_changing_for_six_of_twenty_stocks_is_not_written(
    db_session, six_stocks, caplog
):
    symbols, run = six_stocks
    with caplog.at_level("ERROR", logger="data.ingestion.pipeline"):
        results = run({s: 12.5 for s in symbols})  # 6 > 25% of 20
    assert all(r.frozen_fields == ["eps"] for r in results)
    assert {_eps(db_session, s) for s in symbols} == {Decimal("10.0000")}
    assert (
        "Mass change: eps would be nulled or changed for 6 of 20 stocks" in caplog.text
    )


def test_eps_changing_for_five_stocks_is_written(db_session, six_stocks):
    symbols, run = six_stocks
    results = run({s: (12.5 if i < 5 else 10.0) for i, s in enumerate(symbols)})
    assert all(r.frozen_fields == [] for r in results)
    assert _eps(db_session, symbols[0]) == Decimal("12.5000")


def test_the_threshold_setting_is_used(db_session, six_stocks, monkeypatch):
    symbols, run = six_stocks
    monkeypatch.setattr(pipeline.settings, "INGEST_MASS_CHANGE_THRESHOLD", 0.5)
    results = run({s: 12.5 for s in symbols})  # 6 is not more than 50% of 20
    assert all(r.frozen_fields == [] for r in results)
    assert _eps(db_session, symbols[0]) == Decimal("12.5000")


def test_eps_restored_for_all_twenty_stocks_is_written(
    db_session, test_sessionmaker, make_prices
):
    """The recovery case: Yahoo restores EPS for the whole universe at once. Stored
    NULL -> a value isn't a change, so the safeguard must not stop it."""
    symbols = pipeline.get_all_tickers()
    assert len(symbols) == 20

    def run(eps):
        fetched = {s: _fetched(s, make_prices, eps=eps) for s in symbols}
        with (
            mock.patch.object(pipeline, "SessionLocal", test_sessionmaker),
            mock.patch.object(pipeline, "fetch_ticker", side_effect=fetched.get),
            mock.patch.object(pipeline.time, "sleep"),
        ):
            return pipeline.ingest_all(symbols)

    run(float("nan"))  # EPS missing everywhere, as after the 2026-12-02 loss
    assert {_eps(db_session, s) for s in symbols} == {None}

    results = run(10.0)
    assert all(r.frozen_fields == [] for r in results)
    assert {_eps(db_session, s) for s in symbols} == {Decimal("10.0000")}


# ── The plausibility check, end to end ────────────────────────────────────────


def _two_years(**fy26):
    return pd.concat(
        [
            _valid_financials(period_date=date(2025, 3, 31)),
            _valid_financials(**fy26),
        ],
        ignore_index=True,
    )


def test_a_three_x_jump_is_flagged_written_and_cleared_when_corrected(
    db_session, test_sessionmaker, make_prices, caplog
):
    symbol = pipeline.get_all_tickers()[0]

    def run(**fy26):
        fetched = _fetched(symbol, make_prices)
        fetched.financials = _two_years(**fy26)
        with (
            mock.patch.object(pipeline, "SessionLocal", test_sessionmaker),
            mock.patch.object(pipeline, "fetch_ticker", return_value=fetched),
            mock.patch.object(pipeline.time, "sleep"),
        ):
            return pipeline.ingest_all([symbol])

    def stored_fy26():
        return db_session.scalars(
            select(FinancialData)
            .join(Stock)
            .where(Stock.symbol == symbol, FinancialData.period_date == FY26)
            .execution_options(populate_existing=True)
        ).one()

    with caplog.at_level("WARNING", logger="data.ingestion"):
        (result,) = run(revenue=3100.0)  # 3.1x FY2025's 1000
    row = stored_fy26()
    assert row.revenue == Decimal("3100.00")  # flagged, not blocked
    assert row.plausibility_flags == {
        "revenue": {
            "kind": "factor",
            "previous_period": "2025-03-31",
            "previous": "1000.00",
            "factor": 3.1,
        }
    }
    assert len(result.implausible) == 1
    assert "1 implausible changes (more than 3x year on year" in caplog.text
    assert f"{symbol} annual 2026-03-31: revenue is 3.10x" in caplog.text

    (result,) = run(revenue=1200.0)  # the source corrects it
    assert stored_fy26().plausibility_flags is None
    assert result.implausible == []


def test_equity_turning_negative_is_stored_as_an_equity_sign_change(
    db_session, test_sessionmaker, make_prices
):
    symbol = pipeline.get_all_tickers()[0]
    fetched = _fetched(symbol, make_prices)
    fetched.financials = _two_years(stockholders_equity=-50.0)
    with (
        mock.patch.object(pipeline, "SessionLocal", test_sessionmaker),
        mock.patch.object(pipeline, "fetch_ticker", return_value=fetched),
        mock.patch.object(pipeline.time, "sleep"),
    ):
        (result,) = pipeline.ingest_all([symbol])
    flags = db_session.scalar(
        select(FinancialData.plausibility_flags)
        .join(Stock)
        .where(Stock.symbol == symbol, FinancialData.period_date == FY26)
    )
    assert flags == {
        "stockholders_equity": {
            "kind": "equity_sign_change",
            "previous_period": "2025-03-31",
            "previous": "500.00",
            "now_negative": True,
        }
    }
    assert "stockholders_equity changed sign" in result.implausible[0]


def test_immaterial_debt_isnt_flagged_at_ingest(
    db_session, test_sessionmaker, make_prices
):
    symbol = pipeline.get_all_tickers()[0]
    fetched = _fetched(symbol, make_prices)
    # Debt 3.2 -> 25.6 against assets of 1000 (0.32% -> 2.56%): under the 5% floor
    fetched.financials = pd.concat(
        [
            _valid_financials(period_date=date(2025, 3, 31), total_debt=3.2),
            _valid_financials(total_debt=25.6),
        ],
        ignore_index=True,
    )
    with (
        mock.patch.object(pipeline, "SessionLocal", test_sessionmaker),
        mock.patch.object(pipeline, "fetch_ticker", return_value=fetched),
        mock.patch.object(pipeline.time, "sleep"),
    ):
        (result,) = pipeline.ingest_all([symbol])
    assert result.implausible == []
