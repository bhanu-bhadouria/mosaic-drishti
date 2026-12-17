"""
config/settings.py
------------------
Central configuration for Mosaic Drishti.
All environment variables are loaded here.
Every module imports from this file — never directly from .env

This is the single source of truth for all configuration.
If you need to add a new API key or setting, add it here.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# ── Load .env from project root ───────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


class Settings:
    """
    Central settings object.
    Typed attributes make it easy to catch configuration
    errors early rather than at runtime deep in an agent.
    """

    # ── Project ───────────────────────────────────────────────────────────────
    PROJECT_NAME: str = "Mosaic Drishti"
    VERSION: str = "0.1.0"
    APP_ENV: str = os.getenv("APP_ENV", "development")
    DEBUG: bool = os.getenv("DEBUG", "true").lower() == "true"

    # ── LLM ───────────────────────────────────────────────────────────────────
    OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
    OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "")  # Set in .env; never hardcoded
    LLM_MAX_TOKENS: int = 4096
    LLM_TEMPERATURE: float = 0.2  # Low temperature = more consistent reasoning

    # ── News ──────────────────────────────────────────────────────────────────
    NEWS_API_KEY: str = os.getenv("NEWS_API_KEY", "")

    # ── Database ──────────────────────────────────────────────────────────────
    DATABASE_URL: str = os.getenv("DATABASE_URL", "")

    # ── Vector Database ───────────────────────────────────────────────────────
    CHROMA_PERSIST_DIR: str = os.getenv(
        "CHROMA_PERSIST_DIR",
        str(BASE_DIR / "data" / "chroma_db")
    )

    # ── Logging ───────────────────────────────────────────────────────────────
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
    LOG_DIR: Path = BASE_DIR / "logs"

    # ── Market Data ───────────────────────────────────────────────────────────
    DEFAULT_MARKET: str = "NSE"
    DEFAULT_CURRENCY: str = "INR"
    MARKET_TIMEZONE: str = "Asia/Kolkata"  # "Today" means today on the NSE, wherever we run
    DATA_CACHE_TTL: int = 3600        # Cache market data for 1 hour (seconds)
    MAX_HISTORY_YEARS: int = 5        # How far back we fetch historical data
    MAX_REJECT_RATIO: float = 0.05    # Reject a whole ticker if over 5% of its rows fail validation
    PRICE_STALE_AFTER_DAYS: int = 4   # Older latest price = stale (a weekend plus a holiday is fine)

    # ── Ingestion ─────────────────────────────────────────────────────────────
    INGEST_MAX_RETRIES: int = 3          # Retries after a Yahoo rate limit before stopping the run
    INGEST_RETRY_BASE_DELAY: float = 2.0  # Seconds before the first retry; doubles each time (2, 4, 8)
    INGEST_TICKER_PAUSE: float = 1.0     # Seconds between tickers, to avoid hitting the rate limit
    # A field nulled or changed for more than this share of the universe in one
    # run isn't written (data/ingestion/safeguards.py)
    INGEST_MASS_CHANGE_THRESHOLD: float = float(os.getenv("INGEST_MASS_CHANGE_THRESHOLD", "0.25"))
    # A level figure (revenue, net income, assets, debt, equity) more than this many
    # times, or under 1/this, the figure a year earlier is flagged (data/ingestion/plausibility.py)
    INGEST_PLAUSIBILITY_MAX_FACTOR: float = float(os.getenv("INGEST_PLAUSIBILITY_MAX_FACTOR", "3.0"))
    # Debt isn't checked when it is under this share of total assets in both years
    # (each year against its own assets). 5% is a judgement call, not a measured value.
    INGEST_DEBT_MATERIALITY: float = float(os.getenv("INGEST_DEBT_MATERIALITY", "0.05"))

    # ── Agent Behaviour ───────────────────────────────────────────────────────
    AGENT_MAX_RETRIES: int = 3        # Retry failed LLM calls up to 3 times
    AGENT_TIMEOUT_SECONDS: int = 60   # Fail agent if no response in 60s

    # ── Tracing (self-hosted Langfuse: make langfuse-up) ──────────────────────
    # Off unless both keys are set; the unit tests set LANGFUSE_TRACING_ENABLED=false
    LANGFUSE_PUBLIC_KEY: str = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    LANGFUSE_SECRET_KEY: str = os.getenv("LANGFUSE_SECRET_KEY", "")
    # Defaults to our own server: the SDK's default is Langfuse Cloud
    LANGFUSE_BASE_URL: str = os.getenv("LANGFUSE_BASE_URL", "http://localhost:3000")
    LANGFUSE_TRACING_ENABLED: bool = os.getenv("LANGFUSE_TRACING_ENABLED", "true").lower() == "true"
    LANGFUSE_TIMEOUT_SECONDS: int = 3  # Per export request; a down server mustn't stall a run


# ── Single instance imported everywhere ───────────────────────────────────────
# Usage in any module:
#   from config.settings import settings
#   print(settings.OPENAI_API_KEY)
settings = Settings()

if not settings.DATABASE_URL:
    raise RuntimeError("DATABASE_URL is not set. Add it to .env (see .env.example).")