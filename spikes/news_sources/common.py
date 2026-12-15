"""Shared helpers for the news-source spike. Throwaway research code.

No imports from agents/ or ingestion/, no database. The probes and compare.py
use this file so that timestamps are parsed one way everywhere.
"""

from __future__ import annotations

import email.utils
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW_DIR = HERE / "raw"

# Honest User-Agent: says who we are. Never a browser string.
USER_AGENT = "mosaic-drishti-research-spike/0.1"
HEADERS = {"User-Agent": USER_AGENT}

IST = timezone(timedelta(hours=5, minutes=30))

# Window is in IST calendar days (the reference week is defined that way).
WINDOW_START_IST = datetime(2026, 11, 23, 0, 0, tzinfo=IST)
WINDOW_END_IST = datetime(2026, 11, 30, 0, 0, tzinfo=IST)  # exclusive
WINDOW_START_UTC = WINDOW_START_IST.astimezone(timezone.utc)
WINDOW_END_UTC = WINDOW_END_IST.astimezone(timezone.utc)

STOCKS = {
    "TCS": {"yahoo": "TCS.NS", "aliases": ["TCS", "Tata Consultancy"]},
    "ICICIBANK": {"yahoo": "ICICIBANK.NS", "aliases": ["ICICI Bank"]},
    "HINDUNILVR": {"yahoo": "HINDUNILVR.NS", "aliases": ["HUL", "Hindustan Unilever"]},
}


def alias_regex(stock: str) -> re.Pattern:
    """Whole-word, case-sensitive for short tickers (TCS, HUL), case-insensitive otherwise."""
    parts = []
    for a in STOCKS[stock]["aliases"]:
        if a.isupper() and len(a) <= 4:
            parts.append(rf"\b{re.escape(a)}\b")
        else:
            parts.append(rf"(?i:\b{re.escape(a)}\b)")
    return re.compile("|".join(parts))


def stocks_named_in(text: str) -> list[str]:
    return [s for s in STOCKS if alias_regex(s).search(text or "")]


def run_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def save_raw(source: str, stock: str, body: bytes, ext: str, stamp: str) -> Path:
    """Save the response bytes untouched."""
    d = RAW_DIR / source
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{stock}_{stamp}.{ext}"
    path.write_bytes(body)
    return path


# ---------- timestamps ----------

_GDELT_RE = re.compile(r"^\d{8}T\d{6}Z$")
# Formats that carry no offset at all (NSE RSS: "15-Dec-2026 16:40:20").
_NAIVE_FORMATS = ["%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M"]


def parse_ts(raw) -> tuple[datetime | None, str]:
    """Parse a source timestamp. Returns (utc datetime or None, status).

    status: "OK", "NAIVE" (no offset; NOT converted), "UNPARSED", "MISSING".
    A timestamp without an offset is never given a zone here.
    """
    if raw is None or raw == "":
        return None, "MISSING"
    if isinstance(raw, (int, float)) or (isinstance(raw, str) and raw.isdigit()):
        # Unix epoch seconds are UTC by definition.
        return datetime.fromtimestamp(int(raw), tz=timezone.utc), "OK"
    s = str(raw).strip()
    if _GDELT_RE.match(s):
        return datetime.strptime(s, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc), "OK"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        dt = None
    if dt is None:
        try:
            dt = email.utils.parsedate_to_datetime(s)
        except (TypeError, ValueError, IndexError):
            dt = None
    if dt is None:
        for fmt in _NAIVE_FORMATS:  # recognised so we can say NAIVE, never converted
            try:
                datetime.strptime(s, fmt)
                return None, "NAIVE"
            except ValueError:
                pass
        return None, "UNPARSED"
    if dt.tzinfo is None:
        return None, "NAIVE"
    return dt.astimezone(timezone.utc), "OK"


def fmt_utc(dt: datetime | None, status: str) -> str:
    if dt is None:
        return status
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def in_window(dt: datetime | None) -> bool:
    return dt is not None and WINDOW_START_UTC <= dt < WINDOW_END_UTC


def preview(rows: list[dict], n: int = 5) -> None:
    """rows: dicts with headline, source, url, raw_ts (and optional extra columns)."""
    if not rows:
        print("    (no items)")
        return
    for r in rows[:n]:
        dt, status = parse_ts(r["raw_ts"])
        print(f"    - {r['headline'][:90]}")
        print(f"      source: {r['source']}")
        print(f"      url:    {r['url']}")
        print(f"      raw ts: {r['raw_ts']!r}  ->  UTC: {fmt_utc(dt, status)}")
        for k, v in r.get("extra", {}).items():
            print(f"      {k}: {v}")
