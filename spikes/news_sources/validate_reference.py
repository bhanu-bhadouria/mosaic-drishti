"""
Validate the hand-built reference CSVs and re-check their UTC conversions.

For each file: checks the format (header, field count, stock, publisher, shown_tz,
is_filing, URL, notes tags spelled exactly and placed before free text, the ISO UTC
format), recomputes UTC from shown_time + shown_tz (`none shown` is converted as IST,
per reference_week_rules.md), and lists every row where the recomputed UTC disagrees
with the hand-entered published_at_utc. Also checks every row falls inside the file's
window (IST days), and that a filing broadcast after 22:55 IST on the live day says so
in its notes.

Rows tagged `published from metadata` are recomputed from the "datePublished <time>"
in their notes (the page shows only an Updated time). Rows tagged `relative only` (no
exact time shown, published_at_utc empty) can't be recomputed; they're listed
separately, not counted as disagreements. A row may have an empty url if its notes
say "url not recorded".

Run from the repo root (exit 1 if any problem or disagreement):
    poetry run python spikes/news_sources/validate_reference.py            # both files
    poetry run python spikes/news_sources/validate_reference.py reference_live_day.csv
"""

import argparse
import csv
import re
import sys
from datetime import datetime, time, timezone

from common import HERE, IST, STOCKS

HEADER = [
    "stock",
    "headline",
    "publisher",
    "url",
    "shown_time",
    "shown_tz",
    "published_at_utc",
    "is_filing",
    "notes",
]
TAGS = {
    "excluded: passing mention",
    "capped",
    "updated time only",
    "relative only",
    "tz assumed IST",
    "shared subject",
    "published from metadata",
}
_DATE_PUBLISHED = re.compile(r"datePublished\s+(\S+?)(?:,|;|$)")
LATE_FILING = time(22, 55)

# Window (IST days, end exclusive) and publishers per reference file
FILES = {
    "reference_week.csv": {
        "window": (
            datetime(2026, 11, 23, tzinfo=IST),
            datetime(2026, 11, 30, tzinfo=IST),
        ),
        "publishers": {
            "NSE",
            "Economic Times",
            "Business Standard",
            "Livemint",
            "Moneycontrol",
        },
        "late_filing_check": False,
    },
    "reference_live_day.csv": {
        "window": (
            datetime(2026, 12, 17, tzinfo=IST),
            datetime(2026, 12, 18, tzinfo=IST),
        ),
        "publishers": {"NSE", "Economic Times", "Business Standard", "Livemint"},
        "late_filing_check": True,
    },
}

# shown_time as displayed, after the label ("First Published:", "Last Updated :", ...)
# and a trailing " IST" are stripped. %p matches AM/PM in either case.
SHOWN_FORMATS = [
    "%d-%b-%Y %H:%M:%S",  # NSE: 17-Dec-2026 15:41:35
    "%d %b %Y, %I:%M %p",  # Livemint: 23 Nov 2026, 06:30 AM
    "%b %d %Y | %I:%M %p",  # Business Standard: Nov 23 2026 | 6:46 AM
    "%b %d, %Y, %I:%M:%S %p",  # Economic Times: Nov 23, 2026, 10:45:06 AM
    "%b %d, %Y %I:%M %p",  # Moneycontrol: Nov 23, 2026 11:11 am
    "%B %d, %Y· %H:%M",  # Moneycontrol: November 25, 2026· 16:18
]
_LABEL = re.compile(r"^(first published|last updated|published|updated)\s*:?\s*", re.I)
_UTC = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


def parse_shown(shown: str) -> datetime | None:
    """shown_time as a naive local datetime, or None if no known format matches."""
    text = _LABEL.sub("", shown.strip())
    text = re.sub(r"\s*IST$", "", text).strip()
    for fmt in SHOWN_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    return None


def split_notes(notes: str) -> tuple[list[str], list[str]]:
    """(tags, problems): tags must be spelled exactly and come before any free text."""
    parts = [p.strip() for p in notes.split("; ")] if notes else []
    tags, problems, free_seen = [], [], False
    for p in parts:
        if p in TAGS:
            if free_seen:
                problems.append(f"tag {p!r} after free text")
            tags.append(p)
        else:
            free_seen = True
    return tags, problems


def validate(name: str) -> bool:
    spec = FILES[name]
    start, end = spec["window"]
    problems, disagree, skipped, agree = [], [], [], 0
    with open(HERE / name, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header != HEADER:
            problems.append(("header", f"got {header}"))
        rows = list(enumerate(reader, start=2))

    for line, row in rows:
        if len(row) != len(HEADER):
            problems.append((line, f"{len(row)} fields, expected {len(HEADER)}"))
            continue
        d = dict(zip(HEADER, row))
        if d["stock"] not in STOCKS:
            problems.append((line, f"stock {d['stock']!r}"))
        if d["publisher"] not in spec["publishers"]:
            problems.append((line, f"publisher {d['publisher']!r}"))
        if d["shown_tz"] not in {"IST", "none shown"}:
            problems.append((line, f"shown_tz {d['shown_tz']!r}"))
        if d["is_filing"] not in {"true", "false"}:
            problems.append((line, f"is_filing {d['is_filing']!r}"))
        elif (d["publisher"] == "NSE") != (d["is_filing"] == "true"):
            problems.append((line, "is_filing should be true exactly for NSE rows"))
        tags, tag_problems = split_notes(d["notes"])
        problems += [(line, p) for p in tag_problems]
        if not d["url"]:
            if "url not recorded" not in d["notes"]:
                problems.append((line, "url empty without 'url not recorded' in notes"))
        elif not d["url"].startswith("https://"):
            problems.append((line, "url is not https"))
        if (
            d["shown_tz"] == "none shown"
            and "tz assumed IST" not in tags
            and "relative only" not in tags  # nothing to convert
        ):
            problems.append(
                (line, "shown_tz 'none shown' without the 'tz assumed IST' tag")
            )
        if d["shown_tz"] == "IST" and "tz assumed IST" in tags:
            problems.append((line, "shown_tz IST but tagged 'tz assumed IST'"))

        mine = None
        if d["published_at_utc"]:
            if _UTC.match(d["published_at_utc"]):
                mine = datetime.strptime(
                    d["published_at_utc"], "%Y-%m-%dT%H:%M:%SZ"
                ).replace(tzinfo=timezone.utc)
            else:
                problems.append(
                    (line, f"published_at_utc format {d['published_at_utc']!r}")
                )
        elif "relative only" not in tags:
            problems.append(
                (line, "published_at_utc empty without the 'relative only' tag")
            )

        if mine is not None and not start <= mine < end:
            problems.append(
                (line, f"outside the window ({mine.astimezone(IST):%d %b %H:%M} IST)")
            )

        if "relative only" in tags:
            skipped.append((line, d["stock"], "relative only"))
            continue
        if "published from metadata" in tags:
            m = _DATE_PUBLISHED.search(d["notes"])
            if not m:
                problems.append(
                    (line, "published from metadata, but no datePublished in notes")
                )
                continue
            basis = f"datePublished {m.group(1)}"
            computed = datetime.fromisoformat(m.group(1)).astimezone(timezone.utc)
        else:
            shown = parse_shown(d["shown_time"])
            if shown is None:
                problems.append((line, f"can't parse shown_time {d['shown_time']!r}"))
                continue
            basis = f"shown {d['shown_time']!r}"
            computed = shown.replace(tzinfo=IST).astimezone(timezone.utc)
        if mine is not None and computed != mine:
            disagree.append(
                (
                    line,
                    d["stock"],
                    basis,
                    f"{computed:%Y-%m-%dT%H:%M:%SZ}",
                    d["published_at_utc"],
                )
            )
        else:
            agree += 1
        if (
            spec["late_filing_check"]
            and d["is_filing"] == "true"
            and computed.astimezone(IST).time() > LATE_FILING
            and "22:55" not in d["notes"]
        ):
            problems.append((line, "filing broadcast after 22:55 IST, not noted"))

    print(f"== {name}: {len(rows)} rows; recomputed and agreeing: {agree}")
    print(f"  format problems: {len(problems)}")
    for p in problems:
        print(f"    line {p[0]}: {p[1]}")
    print(f"  UTC disagreements: {len(disagree)}")
    for line, stock, basis, computed, mine in disagree:
        print(f"    line {line} {stock}: {basis} -> {computed}, yours {mine}")
    print(f"  not recomputable (relative only; listed, not counted): {len(skipped)}")
    for line, stock, why in skipped:
        print(f"    line {line} {stock}: {why}")
    return not problems and not disagree


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("files", nargs="*", help=f"default: all of {', '.join(FILES)}")
    args = parser.parse_args()
    unknown = [f for f in args.files if f not in FILES]
    if unknown:
        parser.error(f"unknown file(s) {unknown}; known: {', '.join(FILES)}")
    results = [validate(name) for name in (args.files or FILES)]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
