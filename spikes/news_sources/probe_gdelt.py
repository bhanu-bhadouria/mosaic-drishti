"""Probe 3: GDELT DOC 2.0 API, ArtList, one request per stock.

Network: exactly one GET per stock to https://api.gdeltproject.org/api/v2/doc/doc,
6 s apart (GDELT allows one every 5 s). On the first HTTP 429 the probe stops
and reports: no retries, no further stocks. Run it at least 1 hour after the
last 429.

Query: one quoted long alias per stock. GDELT rejected the short alias "TCS"
("The specified phrase is too short", 2026-12-15), so short aliases are not used.

The window is 23-29 Nov in IST days, sent as UTC because GDELT's
start/enddatetime are UTC: 2026-11-22 18:30:00 to 2026-11-29 18:29:59.

seendate is when GDELT saw the article, in UTC, on a 15-minute slot. Per ADR
0001 section 2 we treat it as the slot END, so we also print seendate + 15 min.

Raw output: raw/gdelt/<stock>_<stamp>.json (response bytes untouched).

Run: poetry run python spikes/news_sources/probe_gdelt.py
"""

import json
import sys
import time
from datetime import timedelta

import requests

from common import HEADERS, WINDOW_END_UTC, WINDOW_START_UTC, fmt_utc, parse_ts, preview, run_stamp, save_raw

SOURCE = "gdelt"
URL = "https://api.gdeltproject.org/api/v2/doc/doc"
MAX = 250
SLOT = timedelta(minutes=15)
GAP_S = 6
ALIAS = {"TCS": "Tata Consultancy", "ICICIBANK": "ICICI Bank", "HINDUNILVR": "Hindustan Unilever"}


def main() -> int:
    stamp = run_stamp()
    for i, (stock, alias) in enumerate(ALIAS.items()):
        if i:
            time.sleep(GAP_S)
        params = {
            "query": f'"{alias}" sourcecountry:India',
            "mode": "ArtList", "format": "json", "maxrecords": MAX,
            "startdatetime": WINDOW_START_UTC.strftime("%Y%m%d%H%M%S"),
            "enddatetime": (WINDOW_END_UTC - timedelta(seconds=1)).strftime("%Y%m%d%H%M%S"),
        }
        print(f"\n[{stock}] query={params['query']!r}")
        try:
            r = requests.get(URL, params=params, headers=HEADERS, timeout=60)
        except requests.RequestException as e:
            print(f"  ERROR {type(e).__name__}: {e}")
            continue
        path = save_raw(SOURCE, stock, r.content, "json", stamp)
        print(f"  HTTP {r.status_code}  saved {path.relative_to(path.parents[2])}")
        if r.status_code == 429:
            print(f"  STOPPED at first 429 ({time.strftime('%Y-%m-%d %H:%M:%S %Z')}): "
                  f"{r.content[:80].decode(errors='replace')!r}. Wait at least 1 hour before re-running.")
            return 1
        try:
            arts = json.loads(r.content or b"{}").get("articles", [])
        except json.JSONDecodeError:
            print(f"  not JSON; first 200 bytes: {r.content[:200]!r}")
            continue
        print(f"  articles={len(arts)}")
        if len(arts) == MAX:
            print(f"  WARNING: exactly {MAX} records - results are probably cut off (ADR section 6)")
        rows = []
        for a in arts:
            dt, status = parse_ts(a.get("seendate"))
            end = fmt_utc(dt + SLOT, "OK") if dt else status
            rows.append({"headline": a.get("title", ""), "source": a.get("domain", ""),
                         "url": a.get("url", ""), "raw_ts": a.get("seendate"),
                         "extra": {"seendate + 15 min": end}})
        preview(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
