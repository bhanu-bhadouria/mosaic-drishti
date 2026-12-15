"""Probe 1: yfinance Ticker(sym).news for the three stocks.

Network: one Yahoo news request per stock (made by yfinance; it may also
fetch a cookie/crumb first), 3 s apart.

yfinance's default HTTP session impersonates Chrome. The spike rule is an
honest User-Agent, so we hand yfinance a curl_cffi session with NO
impersonation and our own User-Agent. If Yahoo refuses that, we record the
error; we do not fall back to impersonating a browser.

Raw output: raw/yfinance/<stock>_<stamp>.json. yfinance has already parsed
Yahoo's response, so this is the list yfinance returns, dumped as JSON
(the closest to untouched this library allows). Errors go to <stock>_<stamp>.error.txt.

Run: poetry run python spikes/news_sources/probe_yfinance.py
"""

import json
import time

import yfinance as yf
from curl_cffi import requests as curl_requests

from common import HEADERS, STOCKS, preview, run_stamp, save_raw

SOURCE = "yfinance"


def shape_of(items: list) -> str:
    if not items:
        return "empty list"
    first = items[0]
    if isinstance(first, dict) and isinstance(first.get("content"), dict):
        return "nested (content.pubDate)"
    if isinstance(first, dict) and "providerPublishTime" in first:
        return "flat (providerPublishTime)"
    return f"unknown: keys={sorted(first)[:8] if isinstance(first, dict) else type(first)}"


def rows_for(items: list) -> list[dict]:
    rows = []
    for it in items:
        c = it.get("content") if isinstance(it.get("content"), dict) else None
        if c:
            url = (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url")
            rows.append({"headline": c.get("title", ""), "source": (c.get("provider") or {}).get("displayName", ""),
                         "url": url or "", "raw_ts": c.get("pubDate")})
        else:
            rows.append({"headline": it.get("title", ""), "source": it.get("publisher", ""),
                         "url": it.get("link", ""), "raw_ts": it.get("providerPublishTime")})
    return rows


def main() -> None:
    print(f"yfinance {yf.__version__}")
    stamp = run_stamp()
    session = curl_requests.Session(headers=HEADERS)  # no impersonate=
    for i, (stock, meta) in enumerate(STOCKS.items()):
        if i:
            time.sleep(3)
        sym = meta["yahoo"]
        print(f"\n[{stock}] Ticker({sym!r}).news")
        try:
            items = yf.Ticker(sym, session=session).news
        except Exception as e:  # record the exact error, that's the finding
            msg = f"{type(e).__name__}: {e}"
            save_raw(SOURCE, stock, msg.encode(), "error.txt", stamp)
            print(f"  ERROR {msg}")
            continue
        path = save_raw(SOURCE, stock, json.dumps(items, ensure_ascii=False, indent=1).encode(), "json", stamp)
        print(f"  saved {path.relative_to(path.parents[2])}  items={len(items)}  shape={shape_of(items)}")
        preview(rows_for(items))


if __name__ == "__main__":
    main()
