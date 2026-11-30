"""
How fresh stored price data is. Pure helpers, shared by the price-based tools.

If ingestion stops running, the tools must say so rather than present old
prices as current.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from agents.tools.schemas import Caveat
from config.settings import settings

MARKET_TZ = ZoneInfo(settings.MARKET_TIMEZONE)


def market_today() -> date:
    """Today's date on the NSE, wherever this runs."""
    return datetime.now(MARKET_TZ).date()


def is_price_stale(latest_price_date: date, today: date) -> bool:
    """True if the latest price is more than PRICE_STALE_AFTER_DAYS calendar days old."""
    return (today - latest_price_date).days > settings.PRICE_STALE_AFTER_DAYS


def stale_price_caveat(latest_price_date: date, today: date) -> Caveat | None:
    """A price_data_stale caveat if the latest price is stale, otherwise None."""
    if not is_price_stale(latest_price_date, today):
        return None
    age = (today - latest_price_date).days
    return Caveat(
        code="price_data_stale",
        message=(
            f"The latest stored price is from {latest_price_date.isoformat()}, {age} days ago; "
            "ingestion may have stopped. Don't present these prices as current."
        ),
    )
