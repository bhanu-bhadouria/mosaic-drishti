"""
Mass-change safeguard: one change at the source must not rewrite a field for
the whole universe.

On 2026-12-02 Yahoo stopped returning EPS, and one ingest erased the stored EPS
of all 20 stocks (docs/incidents/2026-12-02-eps-loss.md). A real restatement
touches a few companies; the same field changing for many of them in one run is
far more likely a change at the source. So before anything is written, the run
compares every fetched value with the stored one. If a field would be nulled or
changed for more than settings.INGEST_MASS_CHANGE_THRESHOLD of the universe,
that field isn't written for any stock in this run: the stored values stay, and
the run reports it.

Counted as a change: a stored value that would become NULL or a different
number, compared at the column's stored precision. Not counted: a new period,
or a value filling a stored gap.
"""

from collections import defaultdict
from decimal import Decimal

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from data.ingestion.convert import to_decimal
from data.schemas.models import FinancialData, Stock

PeriodKey = tuple[str, object]  # (period_type, period_date)


def _scale(column: str) -> Decimal:
    """Postgres rounds to the column's scale on write, so compare at that scale."""
    return Decimal(1).scaleb(-FinancialData.__table__.c[column].type.scale)


def stored_values(
    session: Session, symbol: str, columns: list[str]
) -> dict[PeriodKey, dict[str, Decimal | None]]:
    """One stock's stored financial values by period; empty if it isn't stored yet."""
    rows = session.execute(
        select(FinancialData)
        .join(Stock, Stock.id == FinancialData.stock_id)
        .where(Stock.symbol == symbol)
    ).scalars()
    return {
        (r.period_type, r.period_date): {c: getattr(r, c) for c in columns}
        for r in rows
    }


def changed_fields(
    stored: dict[PeriodKey, dict[str, Decimal | None]],
    fetched: pd.DataFrame,
    columns: list[str],
) -> set[str]:
    """The fields whose stored value this fetch would null or change, in any period."""
    changed = set()
    for row in fetched.to_dict("records"):
        old = stored.get((row["period_type"], row["period_date"]))
        if old is None:
            continue  # a new period
        for col in columns:
            if old[col] is None:
                continue  # filling a gap isn't a change
            new = to_decimal(row[col])
            if new is None or new.quantize(_scale(col)) != old[col]:
                changed.add(col)
    return changed


def mass_changes(
    changed: dict[str, set[str]], universe_size: int, threshold: float
) -> dict[str, list[str]]:
    """Fields changed for more than threshold x universe_size stocks: {field: symbols}."""
    by_field: dict[str, list[str]] = defaultdict(list)
    for symbol, fields in changed.items():
        for field in fields:
            by_field[field].append(symbol)
    limit = threshold * universe_size
    return {f: sorted(s) for f, s in sorted(by_field.items()) if len(s) > limit}
