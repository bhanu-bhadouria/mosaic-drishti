"""
One-off check: do Business Standard's and Livemint's news sitemaps cover the 17 Dec
reference rows (collected by hand from article pages, so a fair test)?

Per outlet: robots.txt (stop for that outlet if the `User-agent: *` group disallows the
sitemap path), then each sitemap file once, honest User-Agent, 2 s apart, into
raw/outlet_sitemaps/ (git-ignored). An already-saved file is reused, not fetched again.
No article page is opened. compare.py --live reads the saved files and writes the
"Business Standard and Livemint news sitemap check" section of live_report.md.

  Business Standard: sitemap/news-sitemap.xml (robots.txt lists no today/yesterday file),
    sitemap/sitemap-index.xml, and any index child whose address names 17 Dec 2026.
  Livemint: sitemap/yesterday.xml (listed in robots.txt; run on 18 Dec IST it is 17 Dec).

Run: poetry run python spikes/news_sources/fetch_outlet_sitemaps.py
"""

import re
import sys
import time

import requests

from common import HEADERS, RAW_DIR, run_stamp
from fetch_et_sitemap import disallowed

OUT = RAW_DIR / "outlet_sitemaps"
PAUSE = 2.0
OUTLETS = {
    "business-standard": {
        "base": "https://www.business-standard.com",
        "files": {"news": "/sitemap/news-sitemap.xml", "index": "/sitemap/sitemap-index.xml"},
        "day_children": re.compile(r"2026-?12-?17|17-?12-?2026|2026/12/17|2026-december-17", re.I),
    },
    "livemint": {
        "base": "https://www.livemint.com",
        "files": {"yesterday": "/sitemap/yesterday.xml"},
        "day_children": None,
    },
}


def fetch(url: str, name: str, ext: str, stamp: str) -> str | None:
    saved = sorted(OUT.glob(f"{name}_*.{ext}"))
    if saved:
        print(f"{name}: reusing {saved[-1].name}", file=sys.stderr)
        return saved[-1].read_text(encoding="utf-8", errors="replace")
    time.sleep(PAUSE)
    try:
        r = requests.get(url, headers=HEADERS, timeout=60)
        r.raise_for_status()
    except requests.RequestException as e:
        (OUT / f"{name}_{stamp}.error.txt").write_text(f"{url}\n{type(e).__name__}: {e}\n")
        print(f"{name}: failed ({type(e).__name__})", file=sys.stderr)
        return None
    (OUT / f"{name}_{stamp}.{ext}").write_bytes(r.content)
    print(f"{name}: HTTP {r.status_code}, {len(r.content)} bytes", file=sys.stderr)
    return r.text


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = run_stamp()
    for outlet, spec in OUTLETS.items():
        robots = fetch(spec["base"] + "/robots.txt", f"{outlet}-robots", "txt", stamp) or ""
        blocked = sorted({rule for path in spec["files"].values() for rule in disallowed(robots, path)})
        if blocked:
            print(f"{outlet}: STOP, robots.txt disallows {blocked}", file=sys.stderr)
            continue
        for kind, path in spec["files"].items():
            body = fetch(spec["base"] + path, f"{outlet}-{kind}", "xml", stamp)
            if kind == "index" and body and spec["day_children"]:
                children = [loc for loc in re.findall(r"<loc>\s*(.*?)\s*</loc>", body)
                            if spec["day_children"].search(loc)]
                print(f"{outlet}: index children naming 17 Dec: {children}", file=sys.stderr)
                for i, loc in enumerate(children):
                    fetch(loc, f"{outlet}-day{i + 1}", "xml", stamp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
