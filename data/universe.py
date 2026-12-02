# Nifty 50 stocks in yfinance format (NSE suffix)
# This is our research universe — the stocks Mosaic Drishti will track
# Add or remove symbols here to expand/shrink the universe

from dataclasses import dataclass

from data.ingestion.exceptions import UnknownTickerError

NIFTY_50 = {
    "RELIANCE.NS": "Reliance Industries",
    "TCS.NS": "Tata Consultancy Services",
    "HDFCBANK.NS": "HDFC Bank",
    "INFY.NS": "Infosys",
    "ICICIBANK.NS": "ICICI Bank",
    "HINDUNILVR.NS": "Hindustan Unilever",
    "SBIN.NS": "State Bank of India",
    "BHARTIARTL.NS": "Bharti Airtel",
    "KOTAKBANK.NS": "Kotak Mahindra Bank",
    "ITC.NS": "ITC Limited",
    "LT.NS": "Larsen & Toubro",
    "AXISBANK.NS": "Axis Bank",
    "ASIANPAINT.NS": "Asian Paints",
    "MARUTI.NS": "Maruti Suzuki",
    "SUNPHARMA.NS": "Sun Pharmaceutical",
    "TITAN.NS": "Titan Company",
    "ULTRACEMCO.NS": "UltraTech Cement",
    "BAJFINANCE.NS": "Bajaj Finance",
    "NESTLEIND.NS": "Nestle India",
    "WIPRO.NS": "Wipro",
}

# Start with 20 stocks — enough to build and test the pipeline
# Full Nifty 50 can be added once ingestion is stable

# Common short forms that don't appear in the names above (keys upper-case).
# Only for stocks in the universe; used by agents.tools.symbols.resolve_symbol.
ALIASES = {
    "RIL": "RELIANCE.NS",
    "HUL": "HINDUNILVR.NS",
    "SBI": "SBIN.NS",
    "L&T": "LT.NS",
}

# Business groups with many listed companies, most outside the universe. A query
# that is exactly a group name is ambiguous even if only one group company is
# covered: "Tata" could mean Tata Motors or Tata Steel, not just TCS.
# Not "reliance": Reliance Industries is what people mean by it.
BUSINESS_GROUPS = {"tata", "bajaj", "adani", "birla", "mahindra"}


@dataclass(frozen=True)
class StatementBasisOverride:
    """A company whose source statements can't be shown as ₹ Ind AS figures, for a
    reason the data itself doesn't reveal (a non-INR currency is detected from the
    data instead). Every statement figure and ratio is withheld for it; prices,
    which come from the market, are not. Used by agents/tools/statement_basis.py,
    which holds the text the user sees for each code.
    """

    code: str  # also the caveat code, e.g. "us_gaap_statements"
    reason: str  # why, for whoever maintains this list
    known_issue: str  # its entry in docs/data_known_issues.md


STATEMENT_BASIS_OVERRIDES: dict[str, StatementBasisOverride] = {
    "HDFCBANK.NS": StatementBasisOverride(
        code="hdfc_us_gaap_statements",
        reason=(
            "Yahoo's statement figures for HDFC Bank are the US GAAP ones from its SEC "
            "20-F (equity, net income, EPS and debt match it exactly for FY2023-FY2025), "
            "not the Indian GAAP figures in its annual report."
        ),
        known_issue="docs/data_known_issues.md#hdfc-banks-figures-are-us-gaap-not-indian-gaap",
    ),
}


def get_all_tickers() -> list[str]:
    """Return list of all ticker symbols in the universe."""
    return list(NIFTY_50.keys())


def require_known_ticker(symbol: str) -> str:
    """Return the company name for a symbol in the universe.

    Raises UnknownTickerError for anything else, rather than inventing a placeholder name.
    """
    try:
        return NIFTY_50[symbol]
    except KeyError:
        raise UnknownTickerError(symbol) from None
