"""
One-off check: GDELT bulk files (not the DOC API) for the 17 Dec reference.

Default: download ONE GKG 2.x 15-minute file (SLOT, ~17 Dec 05:00Z) from
data.gdeltproject.org into raw/gdelt_gkg/ (git-ignored). compare.py --live reads it:
size, whether rows carry <PAGE_TITLE> in the Extras column, rows from the three
Indian outlets.

--sample: download 8 files, one every 3 hours across the same day (16 Dec 18:30Z
onwards), count rows per source, delete each zip after counting, and keep only the
counts in raw/gdelt_gkg/sample_counts_<stamp>.json. Stops early if any of the three
outlets (economictimes / business-standard / livemint) appears.

--sizes: HEAD (no download) every 15-minute GKG file covering the 17 Dec IST day
(16 Dec 18:30Z to 17 Dec 18:30Z), 1 s apart, and save the Content-Length of each to
raw/gdelt_gkg/sizes_<stamp>.tsv, to estimate the full download before doing it.

Run:
    poetry run python spikes/news_sources/fetch_gdelt_gkg.py
    poetry run python spikes/news_sources/fetch_gdelt_gkg.py --sample
    poetry run python spikes/news_sources/fetch_gdelt_gkg.py --sizes
"""

import collections
import csv
import io
import json
import re
import sys
import time
import zipfile
from datetime import datetime, timedelta, timezone

import requests

from common import HEADERS, RAW_DIR, run_stamp

BASE = "http://data.gdeltproject.org/gdeltv2/"
SLOT = "20261217050000"
DAY_START = datetime(2026, 12, 16, 18, 30, tzinfo=timezone.utc)  # 17 Dec 00:00 IST
DAY_END = DAY_START + timedelta(days=1)  # exclusive
OUT = RAW_DIR / "gdelt_gkg"
OUTLETS = ["economictimes", "business-standard", "livemint"]
SAMPLE_EVERY = timedelta(hours=3)


def gkg_url(slot: str) -> str:
    return f"{BASE}{slot}.gkg.csv.zip"


def day_slots() -> list[str]:
    t, out = DAY_START, []
    while t < DAY_END:
        out.append(f"{t:%Y%m%d%H%M%S}")
        t += timedelta(minutes=15)
    return out


def count_rows(zip_path) -> dict:
    """Per-file counts from a GKG 2.x zip: rows, rows with <PAGE_TITLE>, rows per source, outlet rows."""
    csv.field_size_limit(sys.maxsize)
    with zipfile.ZipFile(zip_path) as z:
        inner = z.namelist()[0]
        unzipped = z.getinfo(inner).file_size
        rows = list(csv.reader(io.TextIOWrapper(z.open(inner), encoding="utf-8", errors="replace"),
                               delimiter="\t", quoting=csv.QUOTE_NONE))
    sources = collections.Counter(r[3].lower() for r in rows if len(r) > 4)
    outlets = {d: sum(d in r[3].lower() or d in r[4].lower() for r in rows if len(r) > 4) for d in OUTLETS}
    # The outlet rows themselves: GKG date, URL and page title only (metadata, no article text)
    outlet_rows = [
        {"date": r[1], "url": r[4], "title": (re.search(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", r[26]) or [None, ""])[1]}
        for r in rows if len(r) > 26 and any(d in r[3].lower() or d in r[4].lower() for d in OUTLETS)
    ]
    return {"zipped_bytes": zip_path.stat().st_size, "unzipped_bytes": unzipped, "rows": len(rows),
            "with_page_title": sum(len(r) > 26 and "<PAGE_TITLE>" in r[26] for r in rows),
            "outlets": outlets, "outlet_rows": outlet_rows, "sources": dict(sources)}


def sample() -> int:
    stamp, results = run_stamp(), []
    slots = [f"{DAY_START + i * SAMPLE_EVERY:%Y%m%d%H%M%S}" for i in range(8)]
    for i, slot in enumerate(slots):
        if i:
            time.sleep(2.0)
        path = OUT / f"{slot}.gkg.csv.zip"
        try:
            r = requests.get(gkg_url(slot), headers=HEADERS, timeout=120)
            r.raise_for_status()
            path.write_bytes(r.content)
            counts = count_rows(path)
        except (requests.RequestException, zipfile.BadZipFile) as e:
            results.append({"slot": slot, "error": f"{type(e).__name__}: {e}"})
            print(f"{slot}: failed ({type(e).__name__})", file=sys.stderr)
            continue
        finally:
            path.unlink(missing_ok=True)  # keep only the counts
        results.append({"slot": slot, **counts})
        print(f"{slot}: {counts['rows']} rows, outlets {counts['outlets']}", file=sys.stderr)
        if any(counts["outlets"].values()):
            print(f"STOP: an outlet appears in {slot}", file=sys.stderr)
            break
    (OUT / f"sample_counts_{stamp}.json").write_text(json.dumps(results, indent=1))
    return 0


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    if "--sample" in sys.argv:
        return sample()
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
