"""
Caveats: known data issues, as structured data the tools attach automatically.

docs/data_known_issues.md is the human record; KNOWN_ISSUES below holds the open
issues and sector facts from it, so each result carries the warnings that apply
to exactly its stock, sector, fields and periods. Resolved issues stay out.
A test checks every code here is documented there.
"""

from datetime import date
from typing import NamedTuple

from pydantic import Field

from agents.tools.schemas import Caveat, StrictModel
from data.ingestion.ratios import FINANCIAL_SECTORS

SECTOR_UNKNOWN = Caveat(
    code="sector_unknown",
    message="Sector unknown; D/E and ROCE were not computed for this stock.",
)


def non_inr_reporting(currency: str | None) -> Caveat:
    """For a stock whose statements aren't in rupees (or whose currency is unknown)."""
    reported = f"in {currency}" if currency else "in an unknown currency"
    return Caveat(
        code="non_inr_reporting",
        message=(
            f"Financial statements are reported {reported}, not rupees, and currency "
            "conversion isn't supported yet. Money figures, EPS, P/E and P/B are left out; "
            "ROE, ROCE and D/E are shown, since both sides of each are in the same currency."
        ),
    )


def corporate_action_adjusted(events: list[tuple[date, float]]) -> Caveat:
    """For results whose periods span a share split or bonus issue: (date, new
    shares per old share), oldest first."""
    described = "; ".join(
        f"{d.day} {d:%b %Y} (each share became {ratio:g})" for d, ratio in events
    )
    return Caveat(
        code="corporate_action_adjusted",
        message=(
            f"A bonus issue or share split happened on {described}. EPS and share prices "
            "from before it are restated to today's share count, so they are lower than "
            "first reported by that factor; P/E is unaffected. The data source records "
            "bonus issues as splits, so it doesn't say which this was."
        ),
    )


_LEVEL_FIELD_NAMES = {
    "revenue": "revenue",
    "net_income": "net income",
    "total_assets": "total assets",
    "total_debt": "total debt",
    "stockholders_equity": "shareholders' equity",
}


class FlaggedChange(NamedTuple):
    """One figure flagged at ingest (data/ingestion/plausibility.py)."""

    period_label: str  # e.g. "FY2026", "Q4 FY2026"
    field: str  # stored field name
    previous_label: str  # the period a year earlier
    kind: str  # "factor" or "equity_sign_change"
    factor: float | None = None  # for "factor"
    now_negative: bool | None = None  # for "equity_sign_change"
    period_end: date | None = (
        None  # changes with the same end date, field and kind merge
    )


def _and(labels: list[str]) -> str:
    return (
        labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]
    )


def _sign_words(now_negative: bool | None) -> tuple[str, str]:
    return ("negative", "positive") if now_negative else ("positive", "negative")


def _describe(group: list[FlaggedChange]) -> str:
    """One entry for changes sharing a field, kind and period end. A group has at
    most two: the annual and the quarterly period ending the same day (ITC's FY2026
    and Q4 FY2026 debt, both at 31 Mar 2026)."""
    first = group[0]
    name = _LEVEL_FIELD_NAMES.get(first.field, first.field)
    now, was = _sign_words(first.now_negative)
    if len(group) == 1:
        if first.kind == "equity_sign_change":
            return f"{name} for {first.period_label} turned {now} (it was {was} in {first.previous_label})"
        return f"{name} for {first.period_label} is {first.factor:g}x the {first.previous_label} figure"
    labels = _and([c.period_label for c in group])
    end = f"both ending {first.period_end.day} {first.period_end:%b %Y}"
    if first.kind == "equity_sign_change":
        return f"{name} for {labels} ({end}) turned {now} (it was {was} a year earlier)"
    if len({c.factor for c in group}) == 1:
        return f"{name} for {labels} ({end}) is {first.factor:g}x the figure a year earlier"
    each = _and([f"for {c.period_label} is {c.factor:g}x" for c in group])
    return f"{name} {each} the figure a year earlier ({end})"


def implausible_change(changes: list[FlaggedChange]) -> Caveat:
    """For results containing figures flagged at ingest: a level figure more than
    3x (or under 1/3 of) the year before, or equity changing sign. Changes with the
    same field, kind and period end are merged into one entry; order follows the
    first change of each."""
    groups: dict[tuple, list[FlaggedChange]] = {}
    for c in changes:
        key = (c.field, c.kind, c.period_end or c.period_label)
        groups.setdefault(key, []).append(c)
    described = "; ".join(_describe(g) for g in groups.values())
    return Caveat(
        code="implausible_change",
        message=(
            f"Unusually large year-on-year change: {described}. A change of more than 3x "
            "either way, or equity changing sign, is more often a data problem (a unit "
            "slip, a sign error, a restatement, a change of accounting basis) than a real "
            "one, and it hasn't been checked against the annual report. Treat the figure, "
            "and anything computed from it, with caution."
        ),
    )


class KnownIssue(StrictModel):
    """One known data issue and the results it applies to.

    A None constraint means "any". If the stock's sector is unknown, an issue
    constrained by sector doesn't apply: we can't confirm it does.
    """

    code: str
    message: str
    symbols: set[str] | None = None
    sectors: set[str] | None = None
    excluded_sectors: set[str] | None = None
    fields: set[str] = Field(description="Stored field names the issue concerns.")
    from_period: date | None = None
    to_period: date | None = None

    def applies(self, symbol: str, sector: str | None, fields, period_ends) -> bool:
        return (
            (self.symbols is None or symbol in self.symbols)
            and self._matches_sector(sector)
            and bool(self.fields & set(fields))
            and self._matches_periods(period_ends)
        )

    def _matches_sector(self, sector: str | None) -> bool:
        if self.sectors is None and self.excluded_sectors is None:
            return True
        if sector is None:  # can't confirm the issue applies
            return False
        included = self.sectors is None or sector in self.sectors
        excluded = self.excluded_sectors is not None and sector in self.excluded_sectors
        return included and not excluded

    def _matches_periods(self, period_ends) -> bool:
        """True if any returned period falls in the issue's window (or it has none)."""
        if self.from_period is None and self.to_period is None:
            return True
        return any(
            (self.from_period is None or d >= self.from_period)
            and (self.to_period is None or d <= self.to_period)
            for d in period_ends
        )


# Order here is the order caveats appear in results
KNOWN_ISSUES = [
    KnownIssue(
        code="financial_sector_fields",
        message=(
            "Banks and lenders don't report EBIT or current liabilities, and leverage ratios "
            "(D/E, ROCE) aren't meaningful for them, so these fields are expected to be empty."
        ),
        sectors=FINANCIAL_SECTORS,
        fields={"ebit", "current_liabilities", "debt_to_equity", "roce"},
    ),
    KnownIssue(
        code="leases_in_total_debt",
        message=(
            "Total debt includes lease liabilities (Ind AS 116), so a company with almost "
            "no borrowing can still show a small D/E."
        ),
        excluded_sectors=FINANCIAL_SECTORS,
        fields={"total_debt", "debt_to_equity"},
    ),
    KnownIssue(
        code="tcs_fy2026_price_unverified",
        message=(
            "The 31 March 2026 closing price hasn't been checked against NSE yet, and the "
            "drop in FY2026 P/E (and P/B) depends on it."
        ),
        symbols={"TCS.NS"},
        fields={"pe_ratio", "pb_ratio"},
        from_period=date(2026, 3, 31),
        to_period=date(2026, 3, 31),
    ),
]


def caveats_for(
    symbol: str, sector: str | None, fields, period_ends, issues=KNOWN_ISSUES
) -> list[Caveat]:
    """The known issues that apply to this result, in registry order, no duplicates."""
    found: dict[str, Caveat] = {}
    for issue in issues:
        if issue.code not in found and issue.applies(
            symbol, sector, fields, period_ends
        ):
            found[issue.code] = Caveat(code=issue.code, message=issue.message)
    return list(found.values())
