"""
One-off check: does any Economic Times section feed carry the 17 Dec reference articles?

The live snapshots polled one ET feed (Markets > Stocks, 2146842.cms) and it never held
any of the 4 ET rows in reference_live_day.csv. This reads ET's RSS index page
(https://economictimes.indiatimes.com/rss.cms, saved in raw/et_sections/index_<stamp>.html),
takes every feed URL listed on it, and fetches each feed ONCE, 2 s apart, with the
spike's honest User-Agent. Raw feeds go to raw/et_sections/ (git-ignored); errors go to
<name>_<stamp>.error.txt. compare.py --live reads them and writes the
"ET section-feed coverage check" section of live_report.md (no network there).

Run (the newest saved index is used; fetch it first if there is none):
    poetry run python spikes/news_sources/fetch_et_sections.py
"""

import re
import sys
import time
from urllib.parse import urlsplit

import requests

from common import HEADERS, RAW_DIR, run_stamp

INDEX_URL = "https://economictimes.indiatimes.com/rss.cms"
OUT = RAW_DIR / "et_sections"
PAUSE = 2.0  # seconds between requests
FEED_RE = re.compile(r"https?://economictimes\.indiatimes\.com/[^\"'<> ]*rssfeeds?[^\"'<> ]*\.cms")


def feed_name(url: str) -> str:
    """markets/stocks/rssfeeds/2146842.cms -> markets-stocks-2146842 (no underscores: they split the stamp)."""
    path = urlsplit(url).path.strip("/").removesuffix(".cms")
    return re.sub(r"[^a-z0-9]+", "-", path.replace("rssfeedsvideo", "video").replace("rssfeeds", "").lower()).strip("-")


def feed_urls(index_html: str) -> list[str]:
    return sorted(set(FEED_RE.findall(index_html)))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    indexes = sorted(OUT.glob("index_*.html"))
    if indexes:
        index = indexes[-1].read_text(encoding="utf-8", errors="replace")
    else:
        r = requests.get(INDEX_URL, headers=HEADERS, timeout=30)
        r.raise_for_status()
        index = r.text
        (OUT / f"index_{run_stamp()}.html").write_text(index, encoding="utf-8")
    urls = feed_urls(index)
    print(f"{len(urls)} feed URLs on the index", file=sys.stderr)
    stamp = run_stamp()
    for i, url in enumerate(urls):
        if i:
            time.sleep(PAUSE)
        name = feed_name(url)
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            r.raise_for_status()
            (OUT / f"{name}_{stamp}.xml").write_bytes(r.content)
            print(f"{name}: HTTP {r.status_code}, {len(r.content)} bytes", file=sys.stderr)
        except requests.RequestException as e:
            (OUT / f"{name}_{stamp}.error.txt").write_text(f"{url}\n{type(e).__name__}: {e}\n")
            print(f"{name}: failed ({type(e).__name__})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
