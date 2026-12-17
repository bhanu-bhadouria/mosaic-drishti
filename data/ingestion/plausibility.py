"""
Plausibility check: flag a level figure that changes more than 3x year on year.

A company's revenue, net income, total assets, total debt or equity rarely
triples or falls to under a third in one year. When the stored figures say it
did, a data error (a unit slip, a restatement, a change of accounting basis,
like HDFC Bank's US GAAP figures) is at least as likely as a real change. So the
change is flagged, not blocked: logged, listed in the ingest summary, and stored
on the row (financial_data.plausibility_flags), where the financial summary tool
turns it into the `implausible_change` caveat so Agent 1 mentions it.

Each period is compared with the period of the same type one year earlier
(annual with annual, a quarter with the same quarter a year before). A pair is
skipped if either value is missing or zero, or the sign flips (a loss year
turning into a profit has no meaningful multiple). Two negative values (two
loss years, say) are compared by size.
"""

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from config.settings import settings
from data.schemas.models import FinancialData

logger = logging.getLogger(__name__)

LEVEL_FIELDS = [
    "revenue",
    "net_income",
    "total_assets",
    "total_debt",
    "stockholders_equity",
]

# "One year earlier": quarter and year ends are 365 or 366 days apart; allow
# for a company that moved its year end by a couple of weeks.
_YEAR_MIN, _YEAR_MAX = timedelta(days=350), timedelta(days=380)


@dataclass(frozen=True)
class Jump:
    period_type: str
    period_date: date
    previous_date: date
    field: str
    previous: Decimal
    current: Decimal

    @property
    def factor(self) -> float:
        """current / previous, by size: 3.1 is a rise to 3.1x, 0.3 a fall to 0.3x."""
        return float(abs(self.current) / abs(self.previous))

    def describe(self, symbol: str) -> str:
        return (
            f"{symbol} {self.period_type} {self.period_date}: {self.field} is "
            f"{self.factor:.2f}x the {self.previous_date} figure ({self.current} vs {self.previous})"
        )


def is_implausible(
    previous: Decimal | None, current: Decimal | None, max_factor: float
) -> bool:
    """True if current is more than max_factor times previous, or less than 1/max_factor."""
    if previous is None or current is None or previous == 0 or current == 0:
        return False
    if (previous > 0) != (current > 0):
        return False  # sign flip: no meaningful multiple
    factor = abs(current) / abs(previous)
    limit = Decimal(str(max_factor))
    return factor > limit or factor < 1 / limit


def find_jumps(rows: list[FinancialData], max_factor: float) -> list[Jump]:
    """Every level figure that changed implausibly against the same-type period a year earlier."""
    by_type: dict[str, list[FinancialData]] = {}
    for row in rows:
        by_type.setdefault(row.period_type, []).append(row)
    jumps = []
    for period_type, typed in by_type.items():
        typed.sort(key=lambda r: r.period_date)
        for row in typed:
            previous = next(
                (
                    p
                    for p in reversed(typed)
                    if _YEAR_MIN <= row.period_date - p.period_date <= _YEAR_MAX
                ),
                None,
            )
            if previous is None:
                continue  # no period a year earlier: nothing to compare
            for field in LEVEL_FIELDS:
                old, new = getattr(previous, field), getattr(row, field)
                if is_implausible(old, new, max_factor):
                    jumps.append(
                        Jump(
                            period_type,
                            row.period_date,
                            previous.period_date,
                            field,
                            old,
                            new,
                        )
                    )
    return jumps


def update_plausibility_flags(
    session: Session, stock_id: int, symbol: str
) -> list[Jump]:
    """Recompute and store the flags for every stored period of one stock.

    Reads through the caller's session, so it sees financials written earlier in
    the same transaction. A row with no jump gets NULL, which clears an old flag
    after a correction. Does not commit. Logs a warning per jump and returns them.
    """
    # populate_existing, defensively: the upsert in store_financials() bypasses the
    # ORM, so if anything still held rows loaded before it, the session would hand
    # back their pre-write values. (Today nothing does: those rows are released.)
    rows = list(
        session.scalars(
            select(FinancialData)
            .where(FinancialData.stock_id == stock_id)
            .execution_options(populate_existing=True)
        )
    )
    jumps = find_jumps(rows, settings.INGEST_PLAUSIBILITY_MAX_FACTOR)
    flags: dict[tuple[str, date], dict] = {}
    for j in jumps:
        flags.setdefault((j.period_type, j.period_date), {})[j.field] = {
            "previous_period": j.previous_date.isoformat(),
            "previous": str(j.previous),
            "factor": round(j.factor, 2),
        }
        logger.warning(
            "Implausible change (flagged, not blocked): %s", j.describe(symbol)
        )
    for row in rows:
        row.plausibility_flags = flags.get((row.period_type, row.period_date))
    session.flush()
    return jumps
