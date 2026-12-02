"""
Share splits and bonus issues, taken from the price history Yahoo already sends.

Yahoo restates every earlier EPS and price for these, so a per-share figure
from before one is lower than first reported. They are stored so the tools can
say so (agents/tools/financials.py); nothing is recalculated from them.
"""

import pandas as pd
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from data.ingestion.convert import to_decimal
from data.schemas.models import CorporateAction


def splits_in(prices: pd.DataFrame) -> pd.DataFrame:
    """The split or bonus days in fetched prices: columns date, split_ratio."""
    events = prices.loc[prices["split_ratio"].notna(), ["date", "split_ratio"]]
    return events.reset_index(drop=True)


def store_splits(session: Session, stock_id: int, splits: pd.DataFrame) -> int:
    """Upsert one stock's split and bonus days. Does not commit; returns rows written."""
    records = [
        {
            "stock_id": stock_id,
            "date": row.date,
            "split_ratio": to_decimal(row.split_ratio),
        }
        for row in splits.itertuples(index=False)
    ]
    if not records:
        return 0
    stmt = insert(CorporateAction)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_corporate_action_stock_date",
        set_={"split_ratio": stmt.excluded.split_ratio},
    )
    session.execute(stmt, records)
    return len(records)
