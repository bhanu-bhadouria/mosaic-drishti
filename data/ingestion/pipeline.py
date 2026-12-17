"""
ingest_all(): the full ingestion run for every ticker in the universe.

The building blocks live in their own modules; this file only orchestrates.
A run has three phases:
1. Fetch every ticker (network only; no database connection held).
2. The mass-change safeguard (safeguards.py): compare what was fetched with
   what's stored; a field that would be nulled or changed for too much of the
   universe at once isn't written in this run.
3. Write each ticker in its own transaction: all of it, or nothing.

Prices are required: a price failure fails the ticker. Financials are optional:
a financials failure still writes the stock and its prices ("partial").
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar, get_args

import pandas as pd
from yfinance.exceptions import YFRateLimitError

from config.settings import settings
from data.database import SessionLocal
from data.ingestion.exceptions import IngestionError
from data.ingestion.financials_ingestion import (
    STORED_COLUMNS,
    fetch_financials,
    StoredFinancials,
    store_financials,
    validate_financials,
)
from data.ingestion.corporate_actions import splits_in, store_splits
from data.ingestion.plausibility import update_plausibility_flags
from data.ingestion.price_ingestion import fetch_prices, store_prices, validate_prices
from data.ingestion.ratios import update_ratios
from data.ingestion.safeguards import changed_fields, mass_changes, stored_values
from data.ingestion.stocks import fetch_stock_info, upsert_stock
from data.universe import get_all_tickers

logger = logging.getLogger(__name__)

T = TypeVar("T")

Status = Literal["ok", "partial", "failed"]


@dataclass
class TickerResult:
    """The outcome of ingesting one ticker, for the end-of-run summary.

    ok: everything written. partial: stock and prices written, financials failed
    (financials_error says why). failed: nothing written (error says why).
    """

    symbol: str
    status: Status
    prices_written: int = 0
    prices_rejected: int = 0
    financials_written: int = 0
    financial_rejections: int = 0
    values_kept: int = 0  # stored values the source stopped reporting, kept
    values_dropped: int = 0  # per-share values nulled after a corporate action
    # Fields the mass-change safeguard didn't write for this ticker
    frozen_fields: list[str] = field(default_factory=list)
    # Level figures that changed more than 3x year on year: flagged, still written
    implausible: list[str] = field(default_factory=list)
    error: str | None = None
    financials_error: str | None = None


def _with_retry(fn: Callable[..., T], *args) -> T:
    """Call fn(*args), retrying only on YFRateLimitError, with exponential backoff.

    Any other exception propagates at once. If the rate limit outlasts every
    retry, YFRateLimitError propagates too: it's systemic, so every remaining
    ticker would fail the same way, and the run should stop.
    """
    for attempt in range(settings.INGEST_MAX_RETRIES + 1):
        try:
            return fn(*args)
        except YFRateLimitError:
            if attempt == settings.INGEST_MAX_RETRIES:
                raise
            delay = settings.INGEST_RETRY_BASE_DELAY * 2**attempt
            logger.warning(
                "Rate limited in %s; retry %d/%d in %.0fs",
                fn.__name__,
                attempt + 1,
                settings.INGEST_MAX_RETRIES,
                delay,
            )
            time.sleep(delay)


@dataclass
class FetchedTicker:
    """Everything fetched and validated for one ticker, not yet written."""

    symbol: str
    info: dict
    prices: Any
    rejected_prices: Any
    splits: Any
    financials: Any = None  # None if financials failed
    financial_rejections: list = field(default_factory=list)
    financials_error: str | None = None


def fetch_ticker(symbol: str) -> FetchedTicker:
    """Phase 1, network only: no session is open, so no connection is held
    while Yahoo is slow. Raises IngestionError if the stock info or prices fail.
    A financials IngestionError is recorded instead, and the ticker goes on."""
    info = _with_retry(fetch_stock_info, symbol)
    fetched = _with_retry(fetch_prices, symbol)
    splits = splits_in(
        fetched
    )  # before validation: a rejected price row keeps its split
    prices, rejected_prices = validate_prices(symbol, fetched)

    result = FetchedTicker(symbol, info, prices, rejected_prices, splits)
    try:
        result.financials, result.financial_rejections = validate_financials(
            symbol, _with_retry(fetch_financials, symbol)
        )
    except IngestionError as e:
        result.financials_error = f"{type(e).__name__}: {e}"
    return result


def write_ticker(
    fetched: FetchedTicker, frozen: frozenset[str] = frozenset()
) -> TickerResult:
    """Phase 3: one transaction. s.begin() commits when the block ends, rolls back
    if anything raises. frozen: fields the safeguard stopped for this run."""
    stored = StoredFinancials()
    with SessionLocal() as s, s.begin():
        stock_id = upsert_stock(s, fetched.symbol, fetched.info)
        prices_written = store_prices(s, stock_id, fetched.prices)
        store_splits(s, stock_id, fetched.splits)
        if fetched.financials is not None:
            stored = store_financials(s, stock_id, fetched.financials, frozen)
        # Always: over every stored period, so a jump against an earlier run counts
        jumps = update_plausibility_flags(s, stock_id, fetched.symbol)
        # Always: reads stored financials, so earlier runs' figures get today's prices
        update_ratios(s, stock_id)

    return TickerResult(
        symbol=fetched.symbol,
        status="partial" if fetched.financials_error else "ok",
        prices_written=prices_written,
        prices_rejected=len(fetched.rejected_prices),
        financials_written=stored.written,
        financial_rejections=len(fetched.financial_rejections),
        values_kept=stored.kept,
        values_dropped=stored.dropped,
        frozen_fields=sorted(frozen) if fetched.financials is not None else [],
        implausible=[j.describe(fetched.symbol) for j in jumps],
        financials_error=fetched.financials_error,
    )


def ingest_ticker(symbol: str) -> TickerResult:
    """Fetch and write one ticker on its own, without the universe-wide safeguard."""
    return write_ticker(fetch_ticker(symbol))


def find_mass_changes(fetched: list[FetchedTicker]) -> dict[str, list[str]]:
    """Phase 2: {field: symbols} for each field the safeguard stops in this run."""
    changed = {}
    with SessionLocal() as s:
        for f in fetched:
            if f.financials is not None:
                stored = stored_values(s, f.symbol, STORED_COLUMNS)
                changed[f.symbol] = changed_fields(stored, f.financials, STORED_COLUMNS)
    return mass_changes(
        changed, len(get_all_tickers()), settings.INGEST_MASS_CHANGE_THRESHOLD
    )


def field_coverage(fetched: list[FetchedTicker], total: int) -> dict[str, int]:
    """For each stored field: how many stocks' latest fetched annual period has a value.

    Counted from what the source reported in this run, not from the database: stored
    values are kept when the source stops reporting them, so stored coverage would
    hide a loss (docs/incidents/2026-12-02-eps-loss.md). A stock whose fetch or
    financials failed counts as having no value; total is the run's stock count.
    """
    counts = dict.fromkeys(STORED_COLUMNS, 0)
    for f in fetched:
        if f.financials is None:
            continue
        annual = f.financials[f.financials["period_type"] == "annual"]
        if annual.empty:
            continue
        latest = annual.sort_values("period_date").iloc[-1]
        for col in STORED_COLUMNS:
            counts[col] += bool(pd.notna(latest[col]))
    return counts


def ingest_all(symbols: list[str] | None = None) -> list[TickerResult]:
    """Ingest every symbol (default: the whole universe) and log a summary.

    Every ticker is fetched before any is written, so the mass-change safeguard
    sees the whole run. A field it stops is listed on each affected result
    (frozen_fields) and in the summary.

    Only IngestionError is caught: that ticker is recorded as failed and the run
    moves on. Anything else (a bug, the RuntimeError for changed yfinance columns,
    a rate limit that outlasts every retry) stops the run.
    """
    symbols = get_all_tickers() if symbols is None else symbols
    results: dict[str, TickerResult] = {}
    fetched: list[FetchedTicker] = []
    for i, symbol in enumerate(symbols):
        if i:
            time.sleep(settings.INGEST_TICKER_PAUSE)
        try:
            fetched.append(fetch_ticker(symbol))
        except IngestionError as e:
            results[symbol] = TickerResult(
                symbol=symbol, status="failed", error=f"{type(e).__name__}: {e}"
            )
            logger.warning("%s failed: %s", symbol, results[symbol].error)

    stopped = find_mass_changes(fetched)
    for name, affected in stopped.items():
        logger.error(
            "Mass change: %s would be nulled or changed for %d of %d stocks "
            "(threshold %.0f%%): %s. Not written in this run; stored values kept.",
            name,
            len(affected),
            len(get_all_tickers()),
            settings.INGEST_MASS_CHANGE_THRESHOLD * 100,
            ", ".join(affected),
        )

    for f in fetched:
        frozen = frozenset(n for n, affected in stopped.items() if f.symbol in affected)
        result = write_ticker(f, frozen)
        results[f.symbol] = result
        logger.info(
            "%s %s: %d prices (%d rejected), %d financial periods (%d rejections)",
            f.symbol,
            result.status,
            result.prices_written,
            result.prices_rejected,
            result.financials_written,
            result.financial_rejections,
        )
        if result.financials_error:
            logger.warning(
                "%s financials skipped: %s", f.symbol, result.financials_error
            )
    results = [results[s] for s in symbols]

    counts = {
        status: sum(r.status == status for r in results) for status in get_args(Status)
    }
    logger.info(
        "%d tickers: %d ok, %d partial, %d failed",
        len(results),
        counts["ok"],
        counts["partial"],
        counts["failed"],
    )
    kept = sum(r.values_kept for r in results)
    dropped = sum(r.values_dropped for r in results)
    if kept or dropped:
        logger.warning(
            "%d stored values no longer reported by the source were kept; "
            "%d per-share values were nulled after a split or bonus issue",
            kept,
            dropped,
        )
    coverage = field_coverage(fetched, len(symbols))
    logger.info("Coverage (latest annual period the source reported, this run):")
    for name, n in coverage.items():
        logger.info("  %s: %d/%d stocks have a value", name, n, len(symbols))
    implausible = [line for r in results for line in r.implausible]
    if implausible:
        logger.warning(
            "%d implausible changes (more than %gx year on year; flagged, still written):",
            len(implausible),
            settings.INGEST_PLAUSIBILITY_MAX_FACTOR,
        )
        for line in implausible:
            logger.warning("  %s", line)
    for name, affected in stopped.items():
        logger.error("Not written (mass change): %s for %s", name, ", ".join(affected))
    for r in results:
        if r.status != "ok":
            logger.info(
                "  %s %s: %s", r.symbol, r.status, r.error or r.financials_error
            )
    return results
