"""
One-off check: GDELT bulk files (not the DOC API) for the 17 Dec reference.

Default: download ONE GKG 2.x 15-minute file (SLOT, ~17 Dec 05:00Z) from
data.gdeltproject.org into raw/gdelt_gkg/ (git-ignored). compare.py --live reads it:
size, whether rows carry <PAGE_TITLE> in the Extras column, rows from the three
Indian outlets.

--sizes: HEAD (no download) every 15-minute GKG file covering the 17 Dec IST day
(16 Dec 18:30Z to 17 Dec 18:30Z), 1 s apart, and save the Content-Length of each to
raw/gdelt_gkg/sizes_<stamp>.tsv, to estimate the full download before doing it.

Run:
    poetry run python spikes/news_sources/fetch_gdelt_gkg.py
    poetry run python spikes/news_sources/fetch_gdelt_gkg.py --sizes
"""

import sys
import time
from datetime import datetime, timedelta, timezone

import requests

from common import HEADERS, RAW_DIR, run_stamp

BASE = "http://data.gdeltproject.org/gdeltv2/"
SLOT = "20261217050000"
DAY_START = datetime(2026, 12, 16, 18, 30, tzinfo=timezone.utc)  # 17 Dec 00:00 IST
DAY_END = DAY_START + timedelta(days=1)  # exclusive
OUT = RAW_DIR / "gdelt_gkg"


def gkg_url(slot: str) -> str:
    return f"{BASE}{slot}.gkg.csv.zip"


def day_slots() -> list[str]:
    t, out = DAY_START, []
    while t < DAY_END:
        out.append(f"{t:%Y%m%d%H%M%S}")
        t += timedelta(minutes=15)
    return out


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    if "--sizes" in sys.argv:
        rows = []
        for i, slot in enumerate(day_slots()):
            if i:
                time.sleep(1.0)
            try:
                r = requests.head(gkg_url(slot), headers=HEADERS, timeout=30, allow_redirects=True)
                rows.append(f"{slot}\t{r.status_code}\t{r.headers.get('Content-Length', '')}")
            except requests.RequestException as e:
                rows.append(f"{slot}\terror\t{type(e).__name__}")
        (OUT / f"sizes_{run_stamp()}.tsv").write_text("slot\tstatus\tbytes\n" + "\n".join(rows) + "\n")
        print(f"{len(rows)} slots checked", file=sys.stderr)
        return 0
    r = requests.get(gkg_url(SLOT), headers=HEADERS, timeout=120)
    r.raise_for_status()
    (OUT / f"{SLOT}.gkg.csv.zip").write_bytes(r.content)
    print(f"{SLOT}: HTTP {r.status_code}, {len(r.content)} bytes", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
