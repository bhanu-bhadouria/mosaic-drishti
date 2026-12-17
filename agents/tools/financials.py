"""
get_financial_summary(): a company's reported financials, newest period first.

Every missing number comes with a reason: a validation or ratio note recorded by
ingestion when the NULL was made, or "not reported by the data source" when a raw
field has no note (the convention in data/ingestion/reason_codes.py). The tool
never works out a reason itself.

Core and shell: _financial_summary(session, ...) is what the tests call;
get_financial_summary(...) opens a read-only session around it.
"""

import logging
from collections.abc import Callable
from datetime import date, timedelta
from typing import Literal

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.tools.caveats import (
    SECTOR_UNKNOWN,
    caveats_for,
    corporate_action_adjusted,
    FlaggedChange,
    implausible_change,
)
from agents.tools.fiscal import fiscal_label
from agents.tools.reasons import NOT_RECORDED, NOT_REPORTED, REASON_TEXT
from agents.tools.statement_basis import SHOW_ALL, StatementBasis, statement_basis
from agents.tools.schemas import (
    Metric,
    StrictModel,
    ToolError,
    ToolResult,
    Unit,
    inr_to_crore,
)
from agents.tools.symbols import require_symbol
from data.database import get_read_session
from data.schemas.models import CorporateAction, FinancialData, Stock

logger = logging.getLogger(__name__)

MIN_PERIODS, MAX_PERIODS = 1, 8

QUARTERLY_NOTE = "Ratios are calculated for annual periods only."

# How far before its end date a period starts, for spotting corporate actions
_PERIOD_LENGTH = {"annual": timedelta(days=365), "quarterly": timedelta(days=92)}


class QuarterlyPeriod(StrictModel):
    """One reporting period's raw figures, as reported. Money in ₹ crore."""

    period_label: str = Field(description='Fiscal label, e.g. "FY2026" or "Q1 FY2027".')
    period_end: date = Field(description="Last day of the period.")
    revenue_crore: Metric = Field(description="Total revenue, ₹ crore.")
    net_income_crore: Metric = Field(description="Net income, ₹ crore.")
    eps: Metric = Field(description="Diluted earnings per share, ₹.")
    ebit_crore: Metric = Field(description="Earnings before interest and tax, ₹ crore.")
    total_debt_crore: Metric = Field(description="Total debt incl. leases, ₹ crore.")
    stockholders_equity_crore: Metric = Field(
        description="Shareholders' equity, ₹ crore."
    )
    total_assets_crore: Metric = Field(description="Total assets, ₹ crore.")
    current_liabilities_crore: Metric = Field(
        description="Current liabilities, ₹ crore."
    )


class AnnualPeriod(QuarterlyPeriod):
    """One fiscal year's raw figures plus the ratios calculated from them."""

    roe: Metric = Field(description="Return on equity, as a fraction (0.2 = 20%).")
    roce: Metric = Field(description="Return on capital employed, as a fraction.")
    debt_to_equity: Metric = Field(description="Total debt / equity, in times.")
    pe_ratio: Metric = Field(description="Price / EPS at the period end, in times.")
    pb_ratio: Metric = Field(
        description="Price / book value at the period end, in times."
    )


class FinancialSummary(ToolResult):
    """A company's financials for its most recent periods, newest first.

    periods_available may be fewer than periods_requested. as_of is when
    ingestion last ran for this stock.
    """

    symbol: str = Field(description='Exchange symbol, e.g. "TCS.NS".')
    name: str = Field(description="Company name.")
    period_type: Literal["annual", "quarterly"] = Field(
        description="Which periods these are."
    )
    periods_requested: int = Field(description="How many periods were asked for.")
    periods_available: int = Field(description="How many were returned; may be fewer.")
    note: str | None = Field(description="A note that applies to every period, if any.")
    periods: list[AnnualPeriod] | list[QuarterlyPeriod] = Field(
        description="The periods, newest first."
    )


# Stored column -> (output field, unit, conversion)
_RAW = {
    "revenue": ("revenue_crore", "INR_crore", inr_to_crore),
    "net_income": ("net_income_crore", "INR_crore", inr_to_crore),
    "eps": ("eps", "INR_per_share", float),
    "ebit": ("ebit_crore", "INR_crore", inr_to_crore),
    "total_debt": ("total_debt_crore", "INR_crore", inr_to_crore),
    "stockholders_equity": ("stockholders_equity_crore", "INR_crore", inr_to_crore),
    "total_assets": ("total_assets_crore", "INR_crore", inr_to_crore),
    "current_liabilities": ("current_liabilities_crore", "INR_crore", inr_to_crore),
}
_RATIOS = {
    "roe": "fraction",
    "roce": "fraction",
    "debt_to_equity": "times",
    "pe_ratio": "times",
    "pb_ratio": "times",
}


def _metric(
    value, unit: Unit, convert: Callable, reason_code: str | None, default: str
) -> Metric:
    """A Metric for a stored value, or the recorded reason it's missing."""
    if value is not None:
        return Metric(value=convert(value), unit=unit)
    reason = REASON_TEXT[reason_code] if reason_code else default
    return Metric(unit=unit, reason=reason)


def _period(row: FinancialData, basis: StatementBasis = SHOW_ALL) -> QuarterlyPeriod:
    """One period. If the statement basis withholds figures, each is replaced by
    its reason (see agents/tools/statement_basis.py)."""
    validation = row.validation_notes or {}
    fields = {
        "period_label": fiscal_label(row.period_type, row.period_date),
        "period_end": row.period_date,
        **{
            field: Metric(unit=unit, reason=basis.reason)
            if basis.reason
            else _metric(
                getattr(row, col), unit, convert, validation.get(col), NOT_REPORTED
            )
            for col, (field, unit, convert) in _RAW.items()
        },
    }
    if row.period_type == "quarterly":
        return QuarterlyPeriod(**fields)
    ratio_notes = row.ratio_notes or {}
    for col in _RATIOS:
        if getattr(row, col) is None and col not in ratio_notes:
            # Should never happen after a full re-ingest: old rows survived, or a code
            # path stored ratios without notes. Better to hear it from the logs.
            logger.warning(
                "financial_data id=%s (%s %s): %s is NULL with no ratio note; "
                "returning the 'reason not recorded' fallback",
                row.id,
                row.period_type,
                row.period_date,
                col,
            )
    return AnnualPeriod(
        **fields,
        **{
            col: Metric(unit=unit, reason=basis.reason)
            if basis.withhold_ratios
            else _metric(
                getattr(row, col), unit, float, ratio_notes.get(col), NOT_RECORDED
            )
            for col, unit in _RATIOS.items()
        },
    )


def _corporate_actions(
    session: Session, stock_id: int, period_type: str, rows: list[FinancialData]
) -> list[tuple[date, float]]:
    """Splits and bonus issues from the start of the oldest returned period on.
    Later ones count too: they restate every earlier EPS and price."""
    start = min(row.period_date for row in rows) - _PERIOD_LENGTH[period_type]
    actions = session.scalars(
        select(CorporateAction)
        .where(CorporateAction.stock_id == stock_id, CorporateAction.date > start)
        .order_by(CorporateAction.date)
    ).all()
    return [(a.date, float(a.split_ratio)) for a in actions]


def _flagged_jumps(
    session: Session, stock_id: int, rows: list[FinancialData]
) -> list[FlaggedChange]:
    """Figures flagged at ingest (data/ingestion/plausibility.py) for the returned
    period ends, newest first. Flags on the other period type with the same end date
    (ITC's annual FY2026 and quarterly Q4 FY2026 debt, say) are included, so the
    caveat can merge them into one entry."""
    ends = [row.period_date for row in rows]
    returned_type = rows[0].period_type
    flagged = session.scalars(
        select(FinancialData).where(
            FinancialData.stock_id == stock_id,
            FinancialData.period_date.in_(ends),
            FinancialData.plausibility_flags.is_not(None),
        )
    ).all()
    # Newest end first; on the same end, the returned period type first
    flagged = sorted(
        flagged,
        key=lambda r: (-r.period_date.toordinal(), r.period_type != returned_type),
    )
    out = []
    for row in flagged:
        for col, flag in row.plausibility_flags.items():
            previous = date.fromisoformat(flag["previous_period"])
            out.append(
                FlaggedChange(
                    period_label=fiscal_label(row.period_type, row.period_date),
                    field=col,
                    previous_label=fiscal_label(row.period_type, previous),
                    kind=flag.get("kind", "factor"),
                    factor=flag.get("factor"),
                    now_negative=flag.get("now_negative"),
                    period_end=row.period_date,
                )
            )
    return out


def _financial_summary(
    session: Session, symbol: str, period_type: str = "annual", periods: int = 4
) -> FinancialSummary | ToolError:
    """Build the summary from the database."""
    if period_type not in ("annual", "quarterly"):
        return ToolError(
            error="invalid_input",
            message='period_type must be "annual" or "quarterly".',
        )
    if (
        not isinstance(periods, int)
        or isinstance(periods, bool)
        or not MIN_PERIODS <= periods <= MAX_PERIODS
    ):
        return ToolError(
            error="invalid_input",
            message=f"periods must be a whole number from {MIN_PERIODS} to {MAX_PERIODS}.",
        )
    symbol = require_symbol(symbol)
    if isinstance(symbol, ToolError):
        return symbol

    stock = session.scalars(select(Stock).where(Stock.symbol == symbol)).one_or_none()
    rows = []
    if stock is not None:
        rows = session.scalars(
            select(FinancialData)
            .where(
                FinancialData.stock_id == stock.id,
                FinancialData.period_type == period_type,
            )
            .order_by(FinancialData.period_date.desc())
            .limit(periods)
        ).all()
    if not rows:
        return ToolError(
            error="no_data",
            message=(
                f"No {period_type} financial periods are stored for {symbol}; "
                f"run `make ingest SYMBOLS={symbol}`."
            ),
        )

    caveats = [SECTOR_UNKNOWN] if stock.sector is None else []
    # One check for currency and accounting basis: what can't be shown as is
    basis = statement_basis(stock.symbol, stock.financial_currency)
    if basis.caveat:
        caveats.append(basis.caveat)
    actions = _corporate_actions(session, stock.id, period_type, rows)
    if actions:
        caveats.append(corporate_action_adjusted(actions))
    jumps = _flagged_jumps(session, stock.id, rows)
    if (
        jumps and not basis.reason
    ):  # withheld figures aren't shown, so no caveat about them
        caveats.append(implausible_change(jumps))
    caveats += caveats_for(
        stock.symbol,
        stock.sector,
        fields=[*_RAW, *_RATIOS] if period_type == "annual" else [*_RAW],
        period_ends=[row.period_date for row in rows],
    )

    return FinancialSummary(
        as_of=stock.updated_at,
        caveats=caveats,
        symbol=stock.symbol,
        name=stock.name,
        period_type=period_type,
        periods_requested=periods,
        periods_available=len(rows),
        note=QUARTERLY_NOTE if period_type == "quarterly" else None,
        periods=[_period(row, basis) for row in rows],
    )


def get_financial_summary(
    symbol: str,
    period_type: Literal["annual", "quarterly"] = "annual",
    periods: int = 4,
) -> FinancialSummary | ToolError:
    """Reported financials and ratios for the most recent periods. Takes a symbol only."""
    with get_read_session() as session:
        return _financial_summary(session, symbol, period_type, periods)
