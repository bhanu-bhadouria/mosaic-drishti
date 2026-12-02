"""
Annual and quarterly financial statements from yfinance.

fetch_financials() only downloads and reshapes; validate_financials() only
nulls impossible values and drops impossible periods; store_financials() only
converts types and writes. Each function has one job.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from config.settings import settings
from data.ingestion import reason_codes as rc
from data.ingestion.convert import to_decimal
from data.ingestion.exceptions import NoDataError
from data.schemas.models import CorporateAction, FinancialData
from data.universe import require_known_ticker

logger = logging.getLogger(__name__)

# yfinance row label -> our column name. eps_basic and eps_diluted are working
# columns: both are needed for the consistency check, only diluted is stored as eps.
INCOME_LABELS = {
    "Total Revenue": "revenue",
    "Net Income": "net_income",
    "Basic EPS": "eps_basic",
    "Diluted EPS": "eps_diluted",
    "EBIT": "ebit",
}
BALANCE_LABELS = {
    "Total Debt": "total_debt",
    "Stockholders Equity": "stockholders_equity",
    "Total Assets": "total_assets",
    "Current Liabilities": "current_liabilities",
}
VALUE_COLUMNS = [*INCOME_LABELS.values(), *BALANCE_LABELS.values()]

# Diluted EPS can't meaningfully exceed basic (1% allows rounding), and dilution
# beyond 10% is implausible for these companies. Outside that band, the two
# figures are on different share bases (e.g. a bonus issue restated in only one).
EPS_DILUTED_MAX_RATIO = 1.01
EPS_DILUTED_MIN_RATIO = 0.90

MARKET_TZ = ZoneInfo(settings.MARKET_TIMEZONE)

# Raw values written by store_financials(). The ratio columns are left alone:
# they're derived, and recalculated from these whenever these change.
STORED_COLUMNS = [
    "revenue",
    "net_income",
    "eps",
    "ebit",
    "total_debt",
    "stockholders_equity",
    "total_assets",
    "current_liabilities",
]


# Per-share figures: a split or bonus issue puts them on a new share count
PER_SHARE_COLUMNS = {"eps"}

# Working columns that are stored under another name
_STORED_NAME = {"eps_basic": "eps", "eps_diluted": "eps"}


def _notes(value) -> dict | None:
    """A validation_notes cell as stored: a non-empty dict, or None (never NaN)."""
    if isinstance(value, dict):
        return value or None
    if value is None or pd.isna(value):
        return None
    raise TypeError(f"validation_notes must be a dict or None, not {value!r}")


def _reshape(statement: pd.DataFrame, labels: dict[str, str]) -> pd.DataFrame:
    """Labels-as-rows, dates-as-columns -> one row per period date, our column names.

    Unlike fetch_prices(), where a missing column means yfinance changed for every
    ticker and must stop the run, a missing label here is a fact about one company
    (banks report no EBIT), so reindex turns it into NaN instead of a KeyError.
    """
    return statement.reindex(list(labels)).T.rename(columns=labels)


def _combine(
    income: pd.DataFrame, balance: pd.DataFrame, period_type: str
) -> pd.DataFrame:
    """Outer-join one income statement with its balance sheet on period date."""
    # Outer, not inner: the two statements don't cover the same periods
    df = _reshape(income, INCOME_LABELS).join(
        _reshape(balance, BALANCE_LABELS), how="outer"
    )
    df = df.rename_axis("period_date").reset_index()
    df.insert(0, "period_type", period_type)
    return df


def fetch_financials(symbol: str) -> pd.DataFrame:
    """Download annual and quarterly statements for one symbol, one row per period.

    Returns columns: period_type ("annual" | "quarterly"), period_date, then
    VALUE_COLUMNS as float64. Labels a company doesn't report are NaN.
    Raises UnknownTickerError (before any network call) or NoDataError.
    """
    require_known_ticker(symbol)
    t = yf.Ticker(symbol)  # each statement property below is a separate HTTP request

    df = pd.concat(
        [
            _combine(t.financials, t.balance_sheet, "annual"),
            _combine(t.quarterly_financials, t.quarterly_balance_sheet, "quarterly"),
        ],
        ignore_index=True,
    )
    # A period with no values at all isn't a data period but a missing one (e.g.
    # TCS's empty 2022 balance sheet): skip it, and say so
    empty = df[VALUE_COLUMNS].isna().all(axis=1)
    for row in df[empty].itertuples():
        logger.warning(
            "%s: %s %s has no values for any stored field; skipped",
            symbol,
            row.period_type,
            row.period_date.date(),
        )
    df = df[~empty]
    if df.empty:
        raise NoDataError(symbol, "no financial statements")

    # astype, not to_numeric(errors="coerce"): unexpected text should fail loudly, not become NaN
    df[VALUE_COLUMNS] = df[VALUE_COLUMNS].astype("float64")
    df["period_date"] = pd.to_datetime(df["period_date"]).dt.date
    df = df.sort_values(["period_type", "period_date"], ignore_index=True)

    logger.info("Fetched %d financial periods for %s", len(df), symbol)
    return df[["period_type", "period_date", *VALUE_COLUMNS]]


def validate_financials(
    symbol: str, df: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Null impossible fields, drop impossible periods; return (valid, rejections).

    Rejects what's impossible, not what's unusual: losses, negative equity and
    big year-on-year jumps (mergers) are real and pass through untouched.
    Fields are nulled rather than rows dropped, because one bad EPS shouldn't
    cost a period its good revenue. There's no reject-ratio threshold: with 4
    annual periods, one bad year is already 25%, which says nothing statistically.

    valid has a single eps column (diluted) in place of eps_basic/eps_diluted, and a
    validation_notes column mapping each nulled field to its rule, e.g.
    {"eps": "eps_mismatch"}, or None if nothing was nulled.
    rejections has one row per (period, rule) with the raw values that were nulled.
    """
    basic, diluted = df["eps_basic"], df["eps_diluted"]
    # Every mask is computed on the original data before anything is nulled; otherwise
    # nulling total_assets first would make equity_exceeds_assets compare against NaN.
    # Each rule: (rows that break it, fields to null). basic > 0 because for losses
    # both EPS figures are negative, the inequalities flip, and diluted equals basic anyway.
    field_rules = {
        rc.EPS_MISMATCH: (
            (basic > 0)
            & (
                (diluted > basic * EPS_DILUTED_MAX_RATIO)
                | (diluted < basic * EPS_DILUTED_MIN_RATIO)
            ),
            ["eps_basic", "eps_diluted"],
        ),
        rc.NEGATIVE_REVENUE: (df["revenue"] < 0, ["revenue"]),
        rc.NON_POSITIVE_ASSETS: (df["total_assets"] <= 0, ["total_assets"]),
        rc.NEGATIVE_DEBT: (df["total_debt"] < 0, ["total_debt"]),
        rc.EQUITY_EXCEEDS_ASSETS: (
            df["stockholders_equity"] > df["total_assets"],
            ["stockholders_equity", "total_assets"],
        ),
    }
    # The one row-level rule: a period that hasn't ended yet can't have been reported
    future_period = df["period_date"] > datetime.now(MARKET_TZ).date()
    row_rules = {"future_period": (future_period, VALUE_COLUMNS)}

    rejections = []
    for rule, (mask, fields) in {**field_rules, **row_rules}.items():
        for idx in df.index[mask]:
            raw = {f: float(df.at[idx, f]) for f in fields if pd.notna(df.at[idx, f])}
            rejections.append(
                {
                    "period_type": df.at[idx, "period_type"],
                    "period_date": df.at[idx, "period_date"],
                    "rule": rule,
                    "raw_values": raw,
                }
            )
            logger.warning(
                "%s %s %s rejected (%s): %s",
                symbol,
                df.at[idx, "period_type"],
                df.at[idx, "period_date"],
                rule,
                raw,
            )

    # Null the fields and record why, in the same loop: only this code knows the reason.
    # eps_basic/eps_diluted are noted as eps, the stored column. If two rules null the
    # same field, the first rule above is recorded.
    valid = df.copy()
    notes = {idx: {} for idx in df.index}
    for rule, (mask, fields) in field_rules.items():
        valid.loc[mask, fields] = np.nan
        for idx in df.index[mask]:
            for field in fields:
                notes[idx].setdefault(_STORED_NAME.get(field, field), rule)
    valid["validation_notes"] = [notes[idx] or None for idx in df.index]
    valid = valid[~future_period]

    valid.insert(valid.columns.get_loc("eps_basic"), "eps", valid["eps_diluted"])
    valid = valid.drop(columns=["eps_basic", "eps_diluted"]).reset_index(drop=True)
    rejections = pd.DataFrame(
        rejections, columns=["period_type", "period_date", "rule", "raw_values"]
    )
    return valid, rejections


@dataclass(frozen=True)
class StoredFinancials:
    """What store_financials() did. kept: stored values the source no longer
    reported, kept. dropped: per-share values nulled after a corporate action."""

    written: int = 0
    kept: int = 0
    dropped: int = 0


def store_financials(
    session: Session,
    stock_id: int,
    df: pd.DataFrame,
    frozen: frozenset[str] = frozenset(),
) -> StoredFinancials:
    """Upsert validated financial periods for one stock. Does not commit.

    Takes the valid frame from validate_financials(). A stored number is never
    replaced with NULL just because the source stopped reporting it (Yahoo has
    dropped whole rows, e.g. EPS, for every stock): the stored value is kept, the
    date it was last reported is recorded in retained_from, and a warning is
    logged. Two kinds of NULL still overwrite:
    - a validation NULL (a note in validation_notes): the source reported an
      impossible value, which is an explicit signal;
    - a per-share value last reported before a split or bonus issue in
      corporate_actions: it's on the old share count and won't be restated, so
      it's nulled with the note dropped_after_corporate_action.
    A changed non-NULL value always updates. Call store_splits() first.

    frozen: fields the mass-change safeguard stopped (data/ingestion/safeguards.py).
    A stored period keeps its value, note and retained date for these unchanged;
    a new period is written as fetched.
    """
    now = datetime.now(UTC)
    stored = {
        (row.period_type, row.period_date): row
        for row in session.scalars(
            select(FinancialData).where(FinancialData.stock_id == stock_id)
        )
    }
    action_dates = session.scalars(
        select(CorporateAction.date).where(CorporateAction.stock_id == stock_id)
    ).all()

    records, kept, dropped = [], 0, 0
    for row in df.to_dict("records"):
        record = {
            "stock_id": stock_id,
            "period_type": row["period_type"],
            "period_date": row["period_date"],
            **{col: to_decimal(row[col]) for col in STORED_COLUMNS},
            "validation_notes": _notes(row["validation_notes"]),
            "fetched_at": now,
        }
        old = stored.get((row["period_type"], row["period_date"]))
        retained = dict(old.retained_from or {}) if old is not None else {}
        notes = dict(record["validation_notes"] or {})
        for col in STORED_COLUMNS:
            if col in frozen and old is not None:
                record[col] = getattr(old, col)
                old_note = (old.validation_notes or {}).get(col)
                notes.pop(col, None)
                if old_note:
                    notes[col] = old_note
                old_retained = (old.retained_from or {}).get(col)
                retained.pop(col, None)
                if old_retained:
                    retained[col] = old_retained
                continue
            if record[col] is not None or col in notes:
                retained.pop(col, None)  # reported (or explicitly rejected): current
                continue
            previous = getattr(old, col, None) if old is not None else None
            if previous is None:
                continue
            last_reported = (
                date.fromisoformat(retained[col])
                if col in retained
                else old.fetched_at.date()
            )
            where = f"stock_id={stock_id} {row['period_type']} {row['period_date']}"
            if col in PER_SHARE_COLUMNS and any(
                d > last_reported for d in action_dates
            ):
                notes[col] = rc.DROPPED_AFTER_CORPORATE_ACTION
                retained.pop(col, None)
                dropped += 1
                logger.warning(
                    "%s: %s no longer reported, and a split or bonus issue came after "
                    "it was last reported (%s); nulled, not restated",
                    where,
                    col,
                    last_reported,
                )
            else:
                record[col] = previous
                retained[col] = last_reported.isoformat()
                kept += 1
                logger.warning(
                    "%s: %s no longer reported by the source; keeping the stored "
                    "value (last reported %s)",
                    where,
                    col,
                    last_reported,
                )
        record["validation_notes"] = notes or None
        record["retained_from"] = retained or None
        records.append(record)
    if not records:  # an empty list runs one parameterless INSERT, not zero inserts
        return StoredFinancials()

    stmt = insert(FinancialData)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_financial_stock_period",
        # The NULL rules above are applied before writing, so excluded holds the
        # final value. validation_notes too: a clean re-run clears earlier notes.
        set_={
            col: stmt.excluded[col]
            for col in [
                *STORED_COLUMNS,
                "validation_notes",
                "fetched_at",
                "retained_from",
            ]
        },
    )
    session.execute(stmt, records)
    return StoredFinancials(written=len(records), kept=kept, dropped=dropped)
