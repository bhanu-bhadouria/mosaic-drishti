# Nifty 50 stocks in yfinance format (NSE suffix)
# This is our research universe — the stocks Mosaic Drishti will track
# Add or remove symbols here to expand/shrink the universe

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
