"""Probe 4: Marketaux /v1/news/all, only if MARKETAUX_API_TOKEN is set in .env.

Network: none if the token is missing. Otherwise GETs to
https://api.marketaux.com/v1/news/all, 3 s apart: page 1 per stock, then
page 2, 3, ... until the items returned reach meta.found or a page comes back
empty, at most MAX_PAGES pages per stock. (The free tier returns 3 items per
page: on 2026-12-16 page 1 gave TCS 3 of 11, ICICIBANK 3 of 10, HINDUNILVR 3 of 3.)

The token is sent as a query parameter (Marketaux's API requires it) and is
never printed or saved; only the response bodies are saved.

entities[].sentiment_score stays in the raw files but is never printed or used.

Raw output: raw/marketaux/<stock>_<stamp>_p<page>.json, one file per page
(response bytes untouched). compare.py reads every page of the newest stamp.

Run: poetry run python spikes/news_sources/probe_marketaux.py [STOCK ...]
     (no arguments = all three stocks)
"""

import json
import os
import sys
import time

import requests
from dotenv import load_dotenv

from common import HERE, HEADERS, STOCKS, WINDOW_END_UTC, WINDOW_START_UTC, preview, run_stamp, save_raw

SOURCE = "marketaux"
URL = "https://api.marketaux.com/v1/news/all"
MAX_PAGES = 4
GAP_S = 3


def fetch_stock(stock: str, token: str, stamp: str) -> None:
    rows, found = [], None
    for page in range(1, MAX_PAGES + 1):
        params = {
            "symbols": STOCKS[stock]["yahoo"],
            "published_after": WINDOW_START_UTC.strftime("%Y-%m-%dT%H:%M:%S"),
            "published_before": WINDOW_END_UTC.strftime("%Y-%m-%dT%H:%M:%S"),
            "language": "en",
            "page": page,
            "api_token": token,
        }
        try:
            r = requests.get(URL, params=params, headers=HEADERS, timeout=30)
        except requests.RequestException as e:
            # The exception text can contain the URL with the token, so don't print it.
            print(f"  page {page}: ERROR {type(e).__name__} (details withheld: the URL contains the token)")
            return
        path = save_raw(SOURCE, stock, r.content, "json", f"{stamp}_p{page}")
        try:
            body = json.loads(r.content)
        except json.JSONDecodeError:
            print(f"  page {page}: HTTP {r.status_code}, not JSON; saved {path.name}")
            return
        data, meta = body.get("data", []), body.get("meta", {})
        found = meta.get("found", found)
        rows += data
        print(f"  page {page}: HTTP {r.status_code}, {len(data)} items, meta={meta}; saved {path.name}")
        if not r.ok or not data or (found is not None and len(rows) >= found):
            break
        time.sleep(GAP_S)
    else:
        print(f"  stopped at the {MAX_PAGES}-page cap")
    print(f"  total returned {len(rows)} of found {found}")
    preview([{"headline": d.get("title", ""), "source": d.get("source", ""), "url": d.get("url", ""),
              "raw_ts": d.get("published_at")} for d in rows])


def main() -> None:
    load_dotenv(HERE.parents[1] / ".env")
    token = os.environ.get("MARKETAUX_API_TOKEN", "").strip()
    if not token:
        print("SKIPPED: MARKETAUX_API_TOKEN is not set in .env. No request was made.")
        return
    stocks = sys.argv[1:] or list(STOCKS)
    unknown = [s for s in stocks if s not in STOCKS]
    if unknown:
        sys.exit(f"unknown stock(s): {unknown}; choose from {list(STOCKS)}")
    stamp = run_stamp()
    for i, stock in enumerate(stocks):
        if i:
            time.sleep(GAP_S)
        print(f"\n[{stock}] symbols={STOCKS[stock]['yahoo']}")
        fetch_stock(stock, token, stamp)


if __name__ == "__main__":
    main()
