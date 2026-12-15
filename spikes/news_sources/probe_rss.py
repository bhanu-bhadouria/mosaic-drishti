"""Probe 2: Economic Times and Moneycontrol market RSS feeds.

Network: one GET per feed URL below, 3 s apart. Nothing else.

Feed URLs:
- ET Markets > Stocks, taken from https://economictimes.indiatimes.com/rss.cms
  (checked 2026-12-15).
- Moneycontrol: https://www.moneycontrol.com/rss/ returned HTTP 503 (Akamai error
  page) to our User-Agent on 2026-12-15, so the URLs are Moneycontrol's
  long-standing market feed names, not read off that page.

RSS keeps only recent items, so little or nothing from 23-29 Nov is expected.
That is a finding, not something to work around.

Raw output: raw/rss_et/all_<stamp>.xml, raw/rss_moneycontrol/<feed>_<stamp>.xml
(feeds are not per stock; filtering by alias happens at read time).

Run: poetry run python spikes/news_sources/probe_rss.py
"""

import time

import feedparser
import requests

from common import HEADERS, STOCKS, alias_regex, in_window, parse_ts, preview, run_stamp, save_raw

FEEDS = [
    ("rss_et", "all", "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms"),
    ("rss_moneycontrol", "marketreports", "https://www.moneycontrol.com/rss/marketreports.xml"),
    ("rss_moneycontrol", "buzzingstocks", "https://www.moneycontrol.com/rss/buzzingstocks.xml"),
]


def main() -> None:
    stamp = run_stamp()
    for i, (source, name, url) in enumerate(FEEDS):
        if i:
            time.sleep(3)
        print(f"\n[{source}/{name}] GET {url}")
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
        except requests.RequestException as e:
            print(f"  ERROR {type(e).__name__}: {e}")
            continue
        path = save_raw(source, name, r.content, "xml", stamp)
        print(f"  HTTP {r.status_code}  saved {path.relative_to(path.parents[2])}")
        feed = feedparser.parse(r.content)
        entries = feed.entries
        dates = [parse_ts(e.get("published"))[0] for e in entries]
        known = [d for d in dates if d]
        print(f"  items={len(entries)}  in 23-29 Nov window={sum(in_window(d) for d in dates)}")
        if known:
            print(f"  oldest={min(known):%Y-%m-%d %H:%M}Z  newest={max(known):%Y-%m-%d %H:%M}Z")
        print("  raw pubDate strings (first 3):", [e.get("published") for e in entries[:3]])
        for stock in STOCKS:
            rx = alias_regex(stock)
            hits = [e for e in entries if rx.search(e.get("title", ""))]
            print(f"  {stock}: {len(hits)} alias hits")
            preview([{"headline": e.get("title", ""), "source": source, "url": e.get("link", ""),
                      "raw_ts": e.get("published")} for e in hits])


if __name__ == "__main__":
    main()
