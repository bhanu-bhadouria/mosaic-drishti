"""_with_retry and ingest_all's error policy, with sleep and the network mocked."""

import logging
from datetime import date
from unittest import mock

import pandas as pd
import pytest
from yfinance.exceptions import YFRateLimitError

from data.ingestion import pipeline
from data.ingestion.exceptions import NoDataError, UnknownTickerError
from data.ingestion.pipeline import TickerResult


@pytest.fixture
def sleeps():
    """Patch time.sleep in the pipeline; returns the list of requested delays."""
    delays = []
    with mock.patch.object(pipeline.time, "sleep", side_effect=delays.append):
        yield delays


def test_retry_recovers_after_two_rate_limits(sleeps):
    fn = mock.Mock(
        side_effect=[YFRateLimitError(), YFRateLimitError(), "data"], __name__="fn"
    )
    assert pipeline._with_retry(fn, "TCS.NS") == "data"
    assert sleeps == [2.0, 4.0]
    fn.assert_called_with("TCS.NS")


def test_retry_gives_up_after_three_retries(sleeps):
    fn = mock.Mock(side_effect=YFRateLimitError(), __name__="fn")
    with pytest.raises(YFRateLimitError):
        pipeline._with_retry(fn, "TCS.NS")
    assert sleeps == [2.0, 4.0, 8.0]
    assert fn.call_count == 4  # first try + 3 retries


def test_retry_never_retries_other_errors(sleeps):
    fn = mock.Mock(side_effect=TypeError("a bug"), __name__="fn")
    with pytest.raises(TypeError):
        pipeline._with_retry(fn, "TCS.NS")
    assert sleeps == []
    assert fn.call_count == 1


@pytest.fixture
def phases():
    """Mock the three phases. Set .outcomes {symbol: TickerResult | Exception}
    and .stopped (what the safeguard finds); .writes records (symbol, frozen)."""
    state = mock.Mock(outcomes={}, stopped={}, writes=[])

    def fetch(symbol):
        outcome = state.outcomes.get(symbol, TickerResult(symbol, "ok"))
        if isinstance(outcome, Exception):
            raise outcome
        return mock.Mock(symbol=symbol, financials=None)

    def write(fetched, frozen=frozenset()):
        state.writes.append((fetched.symbol, frozen))
        result = state.outcomes.get(fetched.symbol, TickerResult(fetched.symbol, "ok"))
        result.frozen_fields = sorted(frozen)
        return result

    with (
        mock.patch.object(pipeline, "fetch_ticker", side_effect=fetch),
        mock.patch.object(pipeline, "write_ticker", side_effect=write),
        mock.patch.object(
            pipeline, "find_mass_changes", side_effect=lambda f: state.stopped
        ),
    ):
        yield state


def test_ingest_all_records_ingestion_errors_and_moves_on(sleeps, phases):
    phases.outcomes = {
        "TCS.NS": TickerResult("TCS.NS", "ok", prices_written=10),
        "INFY.NS": TickerResult(
            "INFY.NS", "partial", financials_error="NoDataError: x"
        ),
        "FAKE.NS": UnknownTickerError("FAKE.NS"),
        "WIPRO.NS": NoDataError("WIPRO.NS"),
    }
    results = pipeline.ingest_all(list(phases.outcomes))

    assert [r.status for r in results] == ["ok", "partial", "failed", "failed"]
    assert (
        results[2].error == "UnknownTickerError: FAKE.NS: not in the research universe"
    )
    assert [w[0] for w in phases.writes] == ["TCS.NS", "INFY.NS"]
    assert sleeps == [1.0, 1.0, 1.0]  # a pause between tickers, not before the first


@pytest.mark.parametrize(
    "systemic",
    [TypeError("a bug"), RuntimeError("columns changed"), YFRateLimitError()],
)
def test_ingest_all_stops_on_anything_else(sleeps, phases, systemic):
    phases.outcomes = {"TCS.NS": systemic}
    with pytest.raises(type(systemic)):
        pipeline.ingest_all(["TCS.NS", "INFY.NS"])
    assert phases.writes == []  # every fetch comes first, so nothing was written


def test_ingest_all_defaults_to_the_whole_universe(sleeps, phases):
    assert len(pipeline.ingest_all()) == 20


def test_the_summary_counts_kept_and_dropped_values(sleeps, phases, caplog):
    phases.outcomes = {
        "TCS.NS": TickerResult("TCS.NS", "ok", values_kept=8),
        "INFY.NS": TickerResult("INFY.NS", "ok", values_kept=2, values_dropped=1),
    }
    with caplog.at_level(logging.WARNING, logger="data.ingestion.pipeline"):
        pipeline.ingest_all(["TCS.NS", "INFY.NS"])
    assert "10 stored values no longer reported by the source were kept" in caplog.text
    assert "1 per-share values were nulled after a split or bonus issue" in caplog.text


def test_a_mass_change_freezes_the_field_for_affected_stocks_only(
    sleeps, phases, caplog
):
    phases.stopped = {"eps": ["INFY.NS", "TCS.NS"]}
    with caplog.at_level(logging.ERROR, logger="data.ingestion.pipeline"):
        results = pipeline.ingest_all(["TCS.NS", "INFY.NS", "WIPRO.NS"])
    assert phases.writes == [
        ("TCS.NS", frozenset({"eps"})),
        ("INFY.NS", frozenset({"eps"})),
        ("WIPRO.NS", frozenset()),
    ]
    assert [r.frozen_fields for r in results] == [["eps"], ["eps"], []]
    assert (
        "Mass change: eps would be nulled or changed for 2 of 20 stocks" in caplog.text
    )
    assert "Not written (mass change): eps for INFY.NS, TCS.NS" in caplog.text


def _financials(**latest):
    """Two annual periods; the later one (FY26) takes the given values."""
    base = dict.fromkeys(pipeline.STORED_COLUMNS, 1.0)
    return pd.DataFrame(
        [
            {"period_type": "annual", "period_date": date(2025, 3, 31), **base},
            {
                "period_type": "annual",
                "period_date": date(2026, 3, 31),
                **base,
                **latest,
            },
            {"period_type": "quarterly", "period_date": date(2026, 6, 30), **base},
        ]
    )


def test_coverage_counts_the_latest_annual_period_per_field():
    fetched = [
        mock.Mock(financials=_financials()),
        mock.Mock(financials=_financials(eps=float("nan"))),  # EPS gone in FY26 only
        mock.Mock(financials=None),  # financials failed: no value anywhere
    ]
    coverage = pipeline.field_coverage(fetched, total=4)
    assert coverage["eps"] == 1
    assert coverage["revenue"] == 2
    assert list(coverage) == pipeline.STORED_COLUMNS


def test_the_summary_has_one_coverage_line_per_field(sleeps, phases, caplog):
    with caplog.at_level(logging.INFO, logger="data.ingestion.pipeline"):
        pipeline.ingest_all(["TCS.NS", "INFY.NS"])
    for name in pipeline.STORED_COLUMNS:
        assert f"  {name}: 0/2 stocks have a value" in caplog.text
