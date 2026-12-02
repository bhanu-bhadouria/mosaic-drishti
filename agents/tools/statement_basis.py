"""
Whether a company's stored statements can be shown as they are.

Every statement figure the tools show is assumed to be in rupees and on the
same accounting basis as the other companies (Indian accounting standards), so
figures compare across companies and periods. statement_basis() is the one
check for when that doesn't hold, and what to withhold:

- Currency, detected from the data: statements not in INR, or the currency is
  unknown. Money figures and EPS can't be shown in ₹. ROE, ROCE and D/E are
  kept, since each divides two figures in the same currency (ingestion has
  already left P/E and P/B empty).
- A known override (data/universe.py), for a problem the data can't reveal,
  e.g. the source's figures follow a different accounting standard. Every
  statement figure and every ratio is withheld: the numbers may be right on
  their own basis, but they aren't comparable with the rest.

Prices and returns come from the market and are never affected.
"""

from dataclasses import dataclass

from agents.tools.caveats import non_inr_reporting
from agents.tools.reasons import not_in_rupees
from agents.tools.schemas import Caveat
from data.universe import STATEMENT_BASIS_OVERRIDES


@dataclass(frozen=True)
class OverrideText:
    reason: str  # on each withheld figure
    caveat: str  # once per result


# What the user is told for each override code in data/universe.py
OVERRIDE_TEXT: dict[str, OverrideText] = {
    "hdfc_us_gaap_statements": OverrideText(
        reason=(
            "Not shown: our data source has HDFC Bank's US GAAP figures, not the Indian "
            "GAAP figures in its annual report, so they can't be compared with other "
            "Indian companies (see caveats)."
        ),
        caveat=(
            "Our data source (Yahoo Finance) gives HDFC Bank's US GAAP figures, from its "
            "US SEC filing, not the Indian GAAP figures in its annual report. Under US GAAP "
            "the 2023 merger with HDFC Ltd added goodwill and valued the new shares at "
            "market price, so equity and the figures built on it differ from the annual "
            "report and aren't comparable with other Indian banks. Every financial "
            "statement figure and ratio is withheld until an Indian GAAP source is added; "
            "share prices and returns are unaffected."
        ),
    ),
}


@dataclass(frozen=True)
class StatementBasis:
    """reason: why each withheld figure is withheld (None: show everything).
    withhold_ratios: also withhold ROE, ROCE, D/E, P/E and P/B."""

    reason: str | None = None
    caveat: Caveat | None = None
    withhold_ratios: bool = False


SHOW_ALL = StatementBasis()


def statement_basis(
    symbol: str, financial_currency: str | None, overrides=None
) -> StatementBasis:
    """What to withhold for this company. An override wins over the currency check:
    it already withholds everything."""
    override = (STATEMENT_BASIS_OVERRIDES if overrides is None else overrides).get(
        symbol
    )
    if override is not None:
        text = OVERRIDE_TEXT[override.code]
        return StatementBasis(
            reason=text.reason,
            caveat=Caveat(code=override.code, message=text.caveat),
            withhold_ratios=True,
        )
    if financial_currency != "INR":
        return StatementBasis(
            reason=not_in_rupees(financial_currency),
            caveat=non_inr_reporting(financial_currency),
        )
    return SHOW_ALL
