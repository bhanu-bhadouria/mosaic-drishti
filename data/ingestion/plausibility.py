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

Debt has a materiality floor: a debt change isn't flagged when debt is under
INGEST_DEBT_MATERIALITY (5%) of total assets in both years, each year's debt
against its own total assets. A near-debt-free company's debt can triple without
it mattering (ITC: 0.32% -> 2.56% of assets; Maruti: 1.24% -> 0.10%). One year at
or above the floor is enough to flag: 0.5% -> 40% of assets is flagged, and so is
10% -> 3% (debt 10 of assets 100 -> 30 of 1000), although debt tripled into a much
bigger balance sheet. 5% is a judgement call, not a measured value. If either
year's total assets are missing, the normal 3x rule applies.

One sign flip is flagged, as its own kind: equity turning negative, or negative
equity turning positive ("equity sign change"). Net income changing sign is
ordinary (a loss year), but equity changing sign means accumulated losses wiped
out the shareholders' capital, or a recapitalisation: rare for these companies,
and also what a sign error in the data looks like.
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

FACTOR = (
    "factor"  # more than max_factor times (or under 1/max_factor of) a year earlier
)
EQUITY_SIGN_CHANGE = "equity_sign_change"
SIGN_CHANGE_FIELDS = {"stockholders_equity"}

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
    kind: str = FACTOR

    @property
    def factor(self) -> float:
        """current / previous, by size: 3.1 is a rise to 3.1x, 0.3 a fall to 0.3x."""
        return float(abs(self.current) / abs(self.previous))

    def describe(self, symbol: str) -> str:
        if self.kind == EQUITY_SIGN_CHANGE:
            return (
                f"{symbol} {self.period_type} {self.period_date}: {self.field} changed sign "
                f"since {self.previous_date} ({self.current} vs {self.previous})"
            )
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


def is_sign_change(previous: Decimal | None, current: Decimal | None) -> bool:
    """True if one value is positive and the other negative (zero or missing: False)."""
    if previous is None or current is None or previous == 0 or current == 0:
        return False
    return (previous > 0) != (current > 0)


def debt_immaterial(previous, current, materiality: float) -> bool:
    """True if debt is under materiality x total assets in both years, each year's
    debt against its own total assets: max(debt_prev/assets_prev,
    debt_curr/assets_curr) < materiality. False (check as normal) if either year's
    debt or total assets is missing.

    When the readings disagree, prefer the one that flags more: a year that was
    heavily indebted relative to its size must not be silenced because the other
    year had more debt in absolute terms (10 of assets 100 -> 30 of 1000 is
    flagged: 10% of assets in the first year)."""
    limit = Decimal(str(materiality))
    for r in (previous, current):
        if r.total_debt is None or r.total_assets is None or r.total_assets <= 0:
            return False
        if r.total_debt >= limit * r.total_assets:
            return False
    return True


def find_jumps(
    rows: list[FinancialData], max_factor: float, debt_materiality: float = 0.0
) -> list[Jump]:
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
                if field == "total_debt" and debt_immaterial(
                    previous, row, debt_materiality
                ):
                    continue
                old, new = getattr(previous, field), getattr(row, field)
                if is_implausible(old, new, max_factor):
                    kind = FACTOR
                elif field in SIGN_CHANGE_FIELDS and is_sign_change(old, new):
                    kind = EQUITY_SIGN_CHANGE
                else:
                    continue
                jumps.append(
                    Jump(
                        period_type,
                        row.period_date,
                        previous.period_date,
                        field,
                        old,
                        new,
                        kind,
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
    jumps = find_jumps(
        rows,
        settings.INGEST_PLAUSIBILITY_MAX_FACTOR,
        settings.INGEST_DEBT_MATERIALITY,
    )
    flags: dict[tuple[str, date], dict] = {}
    for j in jumps:
        flag = {
            "kind": j.kind,
            "previous_period": j.previous_date.isoformat(),
            "previous": str(j.previous),
        }
        if j.kind == FACTOR:
            flag["factor"] = round(j.factor, 2)
        else:
            flag["now_negative"] = j.current < 0
        flags.setdefault((j.period_type, j.period_date), {})[j.field] = flag
        logger.warning(
            "Implausible change (flagged, not blocked): %s", j.describe(symbol)
        )
    for row in rows:
        row.plausibility_flags = flags.get((row.period_type, row.period_date))
    session.flush()
    return jumps
