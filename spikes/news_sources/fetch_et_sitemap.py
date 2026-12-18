"""
One-off check: does ET's news sitemap cover the 17 Dec reference rows, with usable times?

Steps (each URL fetched once, honest User-Agent, 2 s apart; raw output in
raw/et_sitemap/, git-ignored; an already-saved robots.txt or index is reused):
  1. robots.txt: stop if the `User-agent: *` group disallows the news sitemap path.
  2. The news sitemap index (listed in robots.txt); pick the child sitemap(s) whose
     address names the month of DAY.
  3. Fetch those, plus sitemap-yesterday.xml (also listed in robots.txt; run on 18 Dec
     IST it is 17 Dec).
No article page is opened. compare.py --live reads the saved files and writes the
"ET news sitemap check" section of live_report.md.

Run: poetry run python spikes/news_sources/fetch_et_sitemap.py
"""

import re
import sys
import time
from datetime import date

import requests

from common import HEADERS, RAW_DIR, run_stamp

DAY = date(2026, 12, 17)
BASE = "https://economictimes.indiatimes.com"
ROBOTS = BASE + "/robots.txt"
NEWS_PATH = "/etstatic/sitemaps/et/news/"
INDEX = BASE + NEWS_PATH + "sitemap-index.xml"
YESTERDAY = BASE + NEWS_PATH + "sitemap-yesterday.xml"
OUT = RAW_DIR / "et_sitemap"
PAUSE = 2.0


def fetch(url: str, name: str, ext: str, stamp: str) -> str:
    saved = sorted(OUT.glob(f"{name}_*.{ext}"))
    if saved:
        print(f"{name}: reusing {saved[-1].name}", file=sys.stderr)
        return saved[-1].read_text(encoding="utf-8", errors="replace")
    time.sleep(PAUSE)
    r = requests.get(url, headers=HEADERS, timeout=60)
    r.raise_for_status()
    (OUT / f"{name}_{stamp}.{ext}").write_bytes(r.content)
    print(f"{name}: HTTP {r.status_code}, {len(r.content)} bytes", file=sys.stderr)
    return r.text


def disallowed(robots: str, path: str) -> list[str]:
    """Disallow rules in the `User-agent: *` group that cover path (prefix match, * wildcard)."""
    rules, in_star = [], False
    for line in robots.splitlines():
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            in_star = value == "*"
        elif in_star and key == "disallow" and value:
            rx = re.escape(value).replace(r"\*", ".*")
            if re.match(rx, path):
                rules.append(value)
    return rules


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = run_stamp()
    robots = fetch(ROBOTS, "robots", "txt", stamp)
    blocked = disallowed(robots, NEWS_PATH + "sitemap-index.xml")
    if blocked:
        print(f"STOP: robots.txt disallows the news sitemap path: {blocked}", file=sys.stderr)
        return 1
    index = fetch(INDEX, "index", "xml", stamp)
    month = DAY.strftime(f"{DAY.year}-%B-")
    children = [loc for loc in re.findall(r"<loc>\s*(.*?)\s*</loc>", index) if month in loc]
    print(f"children for {month}*: {children}", file=sys.stderr)
    for loc in children:
        fetch(loc, "month-" + loc.rsplit("/", 1)[-1].removesuffix(".xml"), "xml", stamp)
    fetch(YESTERDAY, "yesterday", "xml", stamp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
