"""Probe 5: NSE corporate announcements RSS.

Network: exactly one GET to
https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml.
Never any nseindia.com/api/ endpoint.

Each item's <title> is just the company name; the subject and text are in
<description> ("... |SUBJECT: Updates"). Filtering is by exact company name,
because "ICICI" alone also hits ICICI Prudential, ICICI Lombard, ICICI
Securities and others, and the symbol prefix in the PDF link isn't reliable
(ICICI Bank files under both ICICIBANK1_ and ICICI2022_).

pubDate looks like "15-Dec-2026 16:40:20" with no offset, so it prints as NAIVE.

Raw output: raw/nse_rss/all_<stamp>.xml (response bytes untouched).

Run: poetry run python spikes/news_sources/probe_nse_rss.py
"""

import feedparser
import requests

from common import HEADERS, in_window, parse_ts, preview, run_stamp, save_raw

SOURCE = "nse_rss"
URL = "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"

COMPANY_NAMES = {
    "TCS": "tata consultancy services limited",
    "ICICIBANK": "icici bank limited",
    "HINDUNILVR": "hindustan unilever limited",
}


def headline(entry) -> str:
    """NSE's own subject + text, in the same order the announcements page shows them."""
    desc = entry.get("description", "")
    text, _, subject = desc.rpartition("|SUBJECT:")
    return f"{subject.strip()}: {text.strip()}" if subject else desc


def stock_of(entry) -> str | None:
    title = entry.get("title", "").strip().lower()
    return next((s for s, name in COMPANY_NAMES.items() if title == name), None)


def main() -> None:
    stamp = run_stamp()
    print(f"GET {URL}")
    r = requests.get(URL, headers=HEADERS, timeout=30)
    path = save_raw(SOURCE, "all", r.content, "xml", stamp)
    print(f"HTTP {r.status_code}  saved {path.relative_to(path.parents[2])}")
    entries = feedparser.parse(r.content).entries
    raws = [e.get("published") for e in entries]
    print(f"items={len(entries)}  first pubDate={raws[0] if raws else None!r}  last={raws[-1] if raws else None!r}")
    statuses = {parse_ts(x)[1] for x in raws}
    print(f"timestamp parse status across items: {sorted(statuses)}")
    print(f"items in 23-29 Nov window (offset-aware only): {sum(in_window(parse_ts(x)[0]) for x in raws)}")
    for stock in COMPANY_NAMES:
        hits = [e for e in entries if stock_of(e) == stock]
        print(f"\n[{stock}] {len(hits)} announcements")
        preview([{"headline": headline(e), "source": "NSE", "url": e.get("link", ""),
                  "raw_ts": e.get("published")} for e in hits])


if __name__ == "__main__":
    main()
