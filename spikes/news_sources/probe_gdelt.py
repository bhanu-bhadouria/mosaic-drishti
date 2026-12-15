"""Probe 3: GDELT DOC 2.0 API, ArtList, one request per stock.

Network: GETs to https://api.gdeltproject.org/api/v2/doc/doc only.
Normally one per stock, 6 s apart (GDELT allows one every 5 s; exactly 5 s
still drew HTTP 429 on 2026-12-15). Extra requests happen only in two cases,
and every attempt is printed and saved:
  - HTTP 429: wait 60 s, retry once.
  - "The specified phrase is too short" (GDELT rejected quoted "TCS" on
    2026-12-15): retry with the short aliases unquoted, then without them.

The window is 23-29 Nov in IST days, sent as UTC because GDELT's
start/enddatetime are UTC: 2026-11-22 18:30:00 to 2026-11-29 18:29:59.

seendate is when GDELT saw the article, in UTC, on a 15-minute slot. Per ADR
0001 section 2 we treat it as the slot END, so we also print seendate + 15 min.

Raw output: raw/gdelt/<stock>_<stamp>.json is the final response for the stock
(bytes untouched); earlier attempts go to raw/gdelt/attempts/.

Run: poetry run python spikes/news_sources/probe_gdelt.py
"""

import json
import time
from datetime import timedelta

import requests

from common import (HEADERS, RAW_DIR, STOCKS, WINDOW_END_UTC, WINDOW_START_UTC, fmt_utc, parse_ts,
                    preview, run_stamp, save_raw)

SOURCE = "gdelt"
URL = "https://api.gdeltproject.org/api/v2/doc/doc"
MAX = 250
SLOT = timedelta(minutes=15)
GAP_S = 6
RETRY_429_S = 60
TOO_SHORT = b"phrase is too short"


def query_variants(stock: str) -> list[tuple[str, str]]:
    """(label, query) to try in order. Short aliases are the only reason for more than one."""
    aliases = STOCKS[stock]["aliases"]
    short = [a for a in aliases if len(a) <= 3]
    long_ = [a for a in aliases if len(a) > 3]

    def build(terms: list[str]) -> str:
        t = terms[0] if len(terms) == 1 else "(" + " OR ".join(terms) + ")"
        return f"{t} sourcecountry:India"

    variants = [("quoted aliases", build([f'"{a}"' for a in aliases]))]
    if short:
        variants.append(("short aliases unquoted", build(short + [f'"{a}"' for a in long_])))
        if long_:
            variants.append(("short aliases dropped", build([f'"{a}"' for a in long_])))
    return variants


def fetch(query: str) -> requests.Response:
    params = {
        "query": query, "mode": "ArtList", "format": "json", "maxrecords": MAX,
        "startdatetime": WINDOW_START_UTC.strftime("%Y%m%d%H%M%S"),
        "enddatetime": (WINDOW_END_UTC - timedelta(seconds=1)).strftime("%Y%m%d%H%M%S"),
    }
    return requests.get(URL, params=params, headers=HEADERS, timeout=60)


def save_attempt(stock: str, stamp: str, n: int, body: bytes) -> None:
    d = RAW_DIR / SOURCE / "attempts"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{stock}_{stamp}_try{n}.txt").write_bytes(body)


def main() -> None:
    stamp = run_stamp()
    first = True
    for stock in STOCKS:
        r, attempt = None, 0
        for label, query in query_variants(stock):
            for pass_ in range(2):  # second pass only after a 429
                if not first:
                    time.sleep(GAP_S)
                first = False
                attempt += 1
                print(f"\n[{stock}] try {attempt} ({label}): {query!r}")
                try:
                    r = fetch(query)
                except requests.RequestException as e:
                    print(f"  ERROR {type(e).__name__}: {e}")
                    r = None
                    break
                print(f"  HTTP {r.status_code}, {len(r.content)} bytes")
                if r.status_code != 429:
                    break
                if pass_ == 0:
                    save_attempt(stock, stamp, attempt, r.content)
                    print(f"  429 rate limited; waiting {RETRY_429_S} s before one retry")
                    time.sleep(RETRY_429_S)
            if r is not None and TOO_SHORT in r.content:
                save_attempt(stock, stamp, attempt, r.content)
                print(f"  rejected: {r.content.strip().decode(errors='replace')}")
                continue
            break
        if r is None:
            continue
        path = save_raw(SOURCE, stock, r.content, "json", stamp)
        print(f"  saved {path.relative_to(path.parents[2])}")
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


if __name__ == "__main__":
    main()
