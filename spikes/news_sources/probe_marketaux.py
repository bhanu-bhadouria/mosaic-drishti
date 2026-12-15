"""Probe 4: Marketaux /v1/news/all, only if MARKETAUX_API_TOKEN is set in .env.

Network: none if the token is missing. Otherwise one GET per stock to
https://api.marketaux.com/v1/news/all, 3 s apart. The token is sent as a
query parameter (Marketaux's API requires it) and is never printed or saved;
only the response body is saved.

entities[].sentiment_score stays in the raw file but is never printed or used.

Raw output: raw/marketaux/<stock>_<stamp>.json (response bytes untouched).

Run: poetry run python spikes/news_sources/probe_marketaux.py
"""

import json
import os
import time

import requests
from dotenv import load_dotenv

from common import HERE, HEADERS, STOCKS, WINDOW_END_UTC, WINDOW_START_UTC, preview, run_stamp, save_raw

SOURCE = "marketaux"
URL = "https://api.marketaux.com/v1/news/all"


def main() -> None:
    load_dotenv(HERE.parents[1] / ".env")
    token = os.environ.get("MARKETAUX_API_TOKEN", "").strip()
    if not token:
        print("SKIPPED: MARKETAUX_API_TOKEN is not set in .env. No request was made.")
        return
    stamp = run_stamp()
    for i, (stock, meta) in enumerate(STOCKS.items()):
        if i:
            time.sleep(3)
        params = {
            "symbols": meta["yahoo"],
            "published_after": WINDOW_START_UTC.strftime("%Y-%m-%dT%H:%M:%S"),
            "published_before": WINDOW_END_UTC.strftime("%Y-%m-%dT%H:%M:%S"),
            "language": "en",
            "api_token": token,
        }
        print(f"\n[{stock}] symbols={meta['yahoo']}")
        try:
            r = requests.get(URL, params=params, headers=HEADERS, timeout=30)
        except requests.RequestException as e:
            # The exception text can contain the URL with the token, so don't print it.
            print(f"  ERROR {type(e).__name__} (details withheld: the URL contains the token)")
            continue
        path = save_raw(SOURCE, stock, r.content, "json", stamp)
        print(f"  HTTP {r.status_code}  saved {path.relative_to(path.parents[2])}")
        try:
            data = json.loads(r.content).get("data", [])
        except json.JSONDecodeError:
            print("  response is not JSON")
            continue
        print(f"  items={len(data)}")
        preview([{"headline": d.get("title", ""), "source": d.get("source", ""), "url": d.get("url", ""),
                  "raw_ts": d.get("published_at")} for d in data])


if __name__ == "__main__":
    main()
