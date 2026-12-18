"""Compare every source's raw output with the hand-built reference week.

No network. Reads reference_week.csv and the newest raw file per source and
stock under raw/, writes coverage_report.md.

Matching (per source, within the same stock):
  1. normalised URL: lowercase host without "www.", nseindia.in == nseindia.com,
     no query string, fragment or trailing slash;
  2. then normalised headline (lowercase, no punctuation), rapidfuzz ratio >= 90,
     best score first, each source item used once. Both headlines must also
     contain the same numbers: NSE's boilerplate filings ("Allotment of 907815
     Shares" vs "... 174181 ...") otherwise score above 90 against each other.

Tags in `notes` are split on "; " and matched exactly. Their effect follows
the "compare.py tag handling" table in reference_week_rules.md.

Run: poetry run python spikes/news_sources/compare.py

Live mode (no network): reads raw/live/<source>/*.xml written by snapshot_live.py
and writes live_report.md. Every item seen in any snapshot is matched (same rules as
above) against reference_live_day.csv (17 Dec 2026, IST): per feed, subject recall,
mention recall, signed timestamp error (feed time - reference time) and first-seen
delay (the snapshot that first held the item - reference time). Then, per feed, the
item turnover per hour, the oldest item in each snapshot, and gaps (snapshot pairs
with no item in common), to size the polling interval. If raw/et_sections/ holds
feeds fetched by fetch_et_sections.py, it also reports which ET section feeds carry
the reference live day's Economic Times rows.

Run: poetry run python spikes/news_sources/compare.py --live
"""

from __future__ import annotations

import collections
import csv
import json
import re
import statistics
import string
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import feedparser
from rapidfuzz import fuzz

from common import HERE, IST, RAW_DIR, STOCKS, in_window, parse_ts, stocks_named_in

REFERENCE = HERE / "reference_week.csv"
REPORT = HERE / "coverage_report.md"
FUZZ_MIN = 90
TOO_FEW = 5
ZONE_MIN, ZONE_TOL = 330, 20  # IST offset in minutes, and how close counts as "near"

# ---- tags (must match reference_week_rules.md, "compare.py tag handling") ----
T_EXCLUDED = "excluded: passing mention"
T_SHARED = "shared subject"
T_METADATA = "published from metadata"
T_TZ = "tz assumed IST"
T_UPDATED = "updated time only"
T_RELATIVE = "relative only"
T_CAPPED = "capped"
KNOWN_TAGS = {T_EXCLUDED, T_SHARED, T_METADATA, T_TZ, T_UPDATED, T_RELATIVE, T_CAPPED}
NO_TIMESTAMP_TAGS = [T_EXCLUDED, T_UPDATED, T_RELATIVE]  # rows with these leave the timestamp error

SOURCES = ["yfinance", "rss_et", "rss_bs", "gdelt", "marketaux", "nse_rss"]
# Run notes recorded by hand, printed in the source's section of the report.
NOTES = {
    "gdelt": ["DOC API returned HTTP 429 on 2026-12-15 and 2026-12-16 from two different networks "
              "(home + phone hotspot); not probed further."],
    "marketaux": ["Timestamps look like publisher publish times: on the URL matches, Marketaux's time is "
                  "seconds after the minute shown on the article page (e.g. page 15:22, Marketaux 15:22:37). "
                  "So it is a `published`-basis source under ADR section 2, not a first-seen time.",
                  "Free tier returns 3 items per page. TCS: meta.found = 11 but page 4 came back empty after "
                  "9 unique items (2026-12-16), so 2 found items could not be fetched."],
}

DROPPED = {
    "rss_moneycontrol": "Dropped 2026-12-16. marketreports.xml and buzzingstocks.xml answer HTTP 200 but "
                        "their newest item is 2024-04-23 (frozen); https://www.moneycontrol.com/rss/ returned "
                        "HTTP 503 to our User-Agent (2026-12-15). Replaced by Business Standard Markets RSS (rss_bs).",
}
NSE_COMPANY = {
    "TCS": "tata consultancy services limited",
    "ICICIBANK": "icici bank limited",
    "HINDUNILVR": "hindustan unilever limited",
}


# ---------- reference ----------

@dataclass
class Ref:
    n: int  # CSV line number
    stock: str
    headline: str
    publisher: str
    url: str
    shown_time: str
    shown_tz: str
    utc: datetime | None
    utc_raw: str
    tags: set[str]
    free: list[str]

    @property
    def subject(self) -> bool:
        return T_EXCLUDED not in self.tags

    @property
    def timed(self) -> bool:
        return self.utc is not None and not (self.tags & set(NO_TIMESTAMP_TAGS))


def split_notes(notes: str) -> tuple[set[str], list[str]]:
    parts = [p.strip() for p in notes.split("; ")] if notes else []
    tags = {p for p in parts if p in KNOWN_TAGS}
    return tags, [p for p in parts if p not in KNOWN_TAGS]


def load_reference(path: Path = REFERENCE) -> list[Ref]:
    refs = []
    with path.open(newline="", encoding="utf-8") as f:
        for i, row in enumerate(csv.DictReader(f), start=2):
            tags, free = split_notes(row["notes"])
            utc_raw = row["published_at_utc"].strip()
            utc = datetime.fromisoformat(utc_raw).astimezone(timezone.utc) if utc_raw else None
            refs.append(Ref(i, row["stock"].strip(), row["headline"], row["publisher"], row["url"],
                            row["shown_time"], row["shown_tz"], utc, utc_raw, tags, free))
    return refs


# ---------- recompute UTC from shown_time ----------

_LABEL_RE = re.compile(r"^\s*(last updated|first published|updated|published)\s*:?\s*", re.I)
_SHOWN_FORMATS = [
    "%d %b %Y %I:%M %p", "%b %d %Y %I:%M %p", "%b %d %Y %I:%M:%S %p", "%b %d %Y %I:%M %p",
    "%d-%b-%Y %H:%M:%S", "%B %d %Y %H:%M", "%b %d %Y %H:%M",
]


def recompute_utc(ref: Ref) -> tuple[datetime | None, str]:
    """UTC from what the page showed. Returns (utc, how) or (None, reason)."""
    if T_METADATA in ref.tags:
        m = re.search(r"datePublished\s+(\S+?)(?:,|$)", "; ".join(ref.free))
        if not m:
            return None, "metadata tag but no datePublished in notes"
        return datetime.fromisoformat(m.group(1)).astimezone(timezone.utc), "datePublished in notes"
    tz = ref.shown_tz.strip()
    if tz == "IST" or (tz == "none shown" and T_TZ in ref.tags):
        zone = IST
    else:
        return None, f"zone {tz!r} not convertible"
    s = _LABEL_RE.sub("", ref.shown_time)
    s = re.sub(r"\bIST\b", "", s).replace("|", " ").replace(",", " ").replace("\u00b7", " ")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\b(am|pm)\b", lambda m: m.group(1).upper(), s)
    for fmt in _SHOWN_FORMATS:
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=zone).astimezone(timezone.utc), "shown_time"
        except ValueError:
            continue
    return None, f"shown_time format not recognised: {ref.shown_time!r}"


# ---------- source items ----------

@dataclass
class Item:
    source: str
    stock: str
    headline: str
    url: str
    raw_ts: object
    utc: datetime | None
    status: str
    extra_utc: dict = field(default_factory=dict)  # e.g. GDELT slot end


@dataclass
class Fetch:
    source: str
    files: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)


def newest_files(source: str) -> dict[str, list[Path]]:
    """Per file-stem prefix (stock or feed name), every file of the newest run stamp.

    File names are <key>_<stamp>.<ext> or, for paged sources, <key>_<stamp>_p<page>.<ext>.
    """
    d = RAW_DIR / source
    runs: dict[str, dict[str, list[Path]]] = {}
    if not d.is_dir():
        return {}
    for p in sorted(d.iterdir()):
        if not p.is_file():  # e.g. gdelt/attempts/
            continue
        key, rest = p.name.split("_", 1)
        stamp = re.split(r"[._]", rest, maxsplit=1)[0]
        runs.setdefault(key, {}).setdefault(stamp, []).append(p)
    return {key: stamps[max(stamps)] for key, stamps in runs.items()}


def item(source, stock, headline, url, raw_ts, **extra) -> Item:
    dt, status = parse_ts(raw_ts)
    return Item(source, stock, headline or "", url or "", raw_ts, dt, status, extra)


def load_yfinance(f: Fetch, key: str, p: Path) -> None:
    for it in json.loads(p.read_bytes()):
        c = it.get("content") if isinstance(it.get("content"), dict) else None
        if c:
            url = (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url")
            f.items.append(item(f.source, key, c.get("title"), url, c.get("pubDate")))
        else:
            f.items.append(item(f.source, key, it.get("title"), it.get("link"), it.get("providerPublishTime")))


def load_feed(f: Fetch, key: str, p: Path) -> None:
    for e in feedparser.parse(p.read_bytes()).entries:
        for stock in stocks_named_in(e.get("title", "")):
            f.items.append(item(f.source, stock, e.get("title"), e.get("link"), e.get("published")))


def load_gdelt(f: Fetch, key: str, p: Path) -> None:
    for a in json.loads(p.read_bytes()).get("articles", []):
        it = item(f.source, key, a.get("title"), a.get("url"), a.get("seendate"))
        if it.utc:
            it.extra_utc["slot_end"] = it.utc + timedelta(minutes=15)
        f.items.append(it)


def load_marketaux(f: Fetch, key: str, p: Path) -> None:
    for d in json.loads(p.read_bytes()).get("data", []):
        f.items.append(item(f.source, key, d.get("title"), d.get("url"), d.get("published_at")))


def load_nse(f: Fetch, key: str, p: Path) -> None:
    for e in feedparser.parse(p.read_bytes()).entries:
        title = e.get("title", "").strip().lower()
        stock = next((s for s, name in NSE_COMPANY.items() if title == name), None)
        if stock:
            text, _, subject = e.get("description", "").rpartition("|SUBJECT:")
            f.items.append(item(f.source, stock, f"{subject.strip()}: {text.strip()}", e.get("link"),
                                e.get("published")))


LOADERS = {"yfinance": load_yfinance, "rss_et": load_feed, "rss_bs": load_feed,
           "gdelt": load_gdelt, "marketaux": load_marketaux, "nse_rss": load_nse}


def load_source(source: str) -> Fetch:
    f = Fetch(source)
    for key, p in ((k, p) for k, ps in newest_files(source).items() for p in ps):
        f.files.append(p.name)
        if p.name.endswith(".error.txt"):
            f.failures.append(f"{key}: {p.read_text().strip()}")
            continue
        try:
            LOADERS[source](f, key, p)
        except (json.JSONDecodeError, UnicodeDecodeError, AttributeError) as e:
            first = p.read_bytes()[:120].decode("utf-8", "replace").strip().splitlines()
            f.failures.append(f"{key}: not parseable ({type(e).__name__}): {first[0] if first else 'empty'}")
    # one item per (stock, url): the same feed can be saved under several names
    seen, unique = set(), []
    for it in f.items:
        k = (it.stock, norm_url(it.url) or norm_headline(it.headline))
        if k not in seen:
            seen.add(k)
            unique.append(it)
    f.items = unique
    return f


# ---------- matching ----------

def norm_url(url: str) -> str:
    if not url:
        return ""
    u = urlsplit(url.strip())
    host = u.netloc.lower().removeprefix("www.").replace("nseindia.in", "nseindia.com")
    return f"{host}{u.path.rstrip('/')}"


_PUNCT = str.maketrans({c: " " for c in string.punctuation + "\u2018\u2019\u201c\u201d\u2013\u2014\u00b7"})


def norm_headline(h: str) -> str:
    return " ".join((h or "").lower().translate(_PUNCT).split())


def numbers(h: str) -> list[str]:
    """Digits in a headline. Boilerplate filings ("Allotment of 907815 Shares") differ only here."""
    return re.findall(r"\d+", h or "")


@dataclass
class Match:
    ref: Ref
    item: Item
    how: str  # "url" or "headline <score>"


def match(refs: list[Ref], items: list[Item]) -> list[Match]:
    matches: list[Match] = []
    used_items: set[int] = set()
    matched_refs: set[int] = set()
    by_url: dict[tuple[str, str], list[int]] = {}
    for j, it in enumerate(items):
        by_url.setdefault((it.stock, norm_url(it.url)), []).append(j)
    for i, r in enumerate(refs):
        for j in by_url.get((r.stock, norm_url(r.url)), []):
            if j not in used_items and norm_url(r.url):
                matches.append(Match(r, items[j], "url"))
                used_items.add(j)
                matched_refs.add(i)
                break
    scored = []
    for i, r in enumerate(refs):
        if i in matched_refs:
            continue
        for j, it in enumerate(items):
            if j in used_items or it.stock != r.stock:
                continue
            s = fuzz.ratio(norm_headline(r.headline), norm_headline(it.headline))
            if s >= FUZZ_MIN and numbers(r.headline) == numbers(it.headline):
                scored.append((s, i, j))
    for s, i, j in sorted(scored, reverse=True):
        if i not in matched_refs and j not in used_items:
            matches.append(Match(refs[i], items[j], f"headline {s:.0f}"))
            matched_refs.add(i)
            used_items.add(j)
    return matches


# ---------- statistics ----------

def minutes(src: datetime, ref: datetime) -> float:
    return (src - ref).total_seconds() / 60


def err_summary(errs: list[float]) -> str:
    if not errs:
        return "n=0"
    early = min(errs)
    late = max(errs)
    return (f"n={len(errs)}, median {statistics.median(errs):+.1f}, "
            f"worst early {early:+.1f}, worst late {late:+.1f}")


def zone_flag(errs: list[float]) -> str:
    near = [e for e in errs if abs(abs(e) - ZONE_MIN) <= ZONE_TOL]
    if len(near) >= 2 and len(near) >= len(errs) / 2:
        return f"**FLAG: {len(near)}/{len(errs)} errors within {ZONE_TOL} min of +/-{ZONE_MIN} (IST/UTC zone bug?)**"
    return f"no +/-{ZONE_MIN} cluster ({len(near)}/{len(errs)} near it)"


def timestamp_section(ms: list[Match], variant: str | None = None) -> list[str]:
    """Signed error for matched rows that the tag table allows."""
    def src_time(m: Match):
        return m.item.extra_utc.get(variant) if variant else m.item.utc

    used = [m for m in ms if m.ref.timed and src_time(m) is not None]
    errs = [minutes(src_time(m), m.ref.utc) for m in used]
    no_tz = [minutes(src_time(m), m.ref.utc) for m in used if T_TZ not in m.ref.tags]
    lines = [f"- all usable rows: {err_summary(errs)}",
             f"- without `{T_TZ}` rows: {err_summary(no_tz)}",
             f"- zone check: {zone_flag(errs)}"]
    return lines


def removed_counts(ms: list[Match]) -> str:
    counts = {t: sum(t in m.ref.tags for m in ms) for t in NO_TIMESTAMP_TAGS}
    counts["source timestamp naive/unparsed/missing"] = sum(
        1 for m in ms if m.item.utc is None and not (m.ref.tags & set(NO_TIMESTAMP_TAGS)))
    counts["reference time empty"] = sum(
        1 for m in ms if m.ref.utc is None and not (m.ref.tags & set(NO_TIMESTAMP_TAGS)))
    return ", ".join(f"`{k}`: {v}" for k, v in counts.items())


def pct(a: int, b: int) -> str:
    return f"{a}/{b} = {a / b:.0%}" if b else f"{a}/0 = n/a"


# ---------- report ----------

def report(refs: list[Ref], fetches: list[Fetch]) -> str:
    out = ["# Coverage report: news sources vs the hand-built reference week",
           "",
           f"Generated by compare.py at {datetime.now(timezone.utc):%Y-%m-%d %H:%M}Z. "
           "Window 23-29 Nov 2026 (IST days). Stocks: " + ", ".join(STOCKS) + ".",
           "",
           "Signed timestamp error = source_utc - reference_utc, in minutes. "
           "**Negative = the source claims an earlier time than the page = the dangerous direction.**",
           "Tag handling follows the table in reference_week_rules.md. "
           f"\"Too few to judge\" = fewer than {TOO_FEW} subject rows for that stock in the reference.",
           ""]

    subj = [r for r in refs if r.subject]
    out += ["## Reference", "",
            f"- rows: {len(refs)}; subject rows (no `{T_EXCLUDED}`): {len(subj)}",
            "- per stock (all / subject): " + ", ".join(
                f"{s} {sum(r.stock == s for r in refs)}/{sum(r.stock == s and r.subject for r in subj)}"
                for s in STOCKS),
            "- tags used: " + ", ".join(f"`{t}` {sum(t in r.tags for r in refs)}" for t in sorted(KNOWN_TAGS)),
            f"- rows usable for timestamp error (subject, with a time, not `{T_UPDATED}`/`{T_RELATIVE}`): "
            f"{sum(r.timed and r.subject for r in refs)}",
            ""]

    # summary table
    out += ["## Summary", "",
            "| source | status | subject recall | mention recall | signed error, min (median / worst early / worst late) |",
            "|---|---|---|---|---|"]
    details = []
    for f in fetches:
        ms = match(refs, f.items) if f.items else []
        ms_subj = [m for m in ms if m.ref.subject]
        status = "no raw files (not run / skipped)" if not f.files else (
            "failed: " + "; ".join(f.failures) if f.failures and not f.items else
            ("partial: " + "; ".join(f.failures) if f.failures else
             f"ok: {len(f.items)} items, {sum(in_window(i.utc) for i in f.items)} in window"))
        timed = [m for m in ms if m.ref.timed and m.item.utc]
        errs = [minutes(m.item.utc, m.ref.utc) for m in timed]
        e = (f"{statistics.median(errs):+.0f} / {min(errs):+.0f} / {max(errs):+.0f} (n={len(errs)})"
             if errs else "n/a (n=0)")
        out.append(f"| {f.source} | {status[:120]} | {pct(len(ms_subj), len(subj))} | "
                   f"{pct(len(ms), len(refs))} | {e} |")
        details += section(f, refs, ms)
    out += ["", "**Dropped sources:**", ""] + [f"- {k}: {v}" for k, v in DROPPED.items()]
    out += [""] + details + [""] + consistency_section(refs)
    return "\n".join(out) + "\n"


def marketaux_found_table() -> list[str]:
    """meta.found (what Marketaux matched) vs items actually returned, newest run per stock."""
    out = ["", "| stock | found (meta.found) | returned | pages |", "|---|---|---|---|"]
    for key, paths in newest_files("marketaux").items():
        found, returned = None, 0
        for p in paths:
            try:
                body = json.loads(p.read_bytes())
            except json.JSONDecodeError:
                continue
            found = body.get("meta", {}).get("found", found)
            returned += len(body.get("data", []))
        out.append(f"| {key} | {found} | {returned} | {len(paths)} |")
    return out + [""]


def section(f: Fetch, refs: list[Ref], ms: list[Match]) -> list[str]:
    out = [f"## {f.source}", ""]
    if not f.files:
        out += ["No raw files: the probe was skipped or not run.", ""]
        return out
    out += [f"- raw files read: {', '.join(f.files)}"]
    out += [f"- **note:** {n}" for n in NOTES.get(f.source, [])]
    if f.source == "marketaux":
        out += marketaux_found_table()
    if f.failures:
        out += ["- failures:"] + [f"  - {x}" for x in f.failures]
    in_win = sum(in_window(i.utc) for i in f.items)
    naive = sum(i.status == "NAIVE" for i in f.items)
    out += [f"- items returned (after alias/company filter, all stocks): {len(f.items)}; "
            f"with an offset-aware time inside the window: {in_win}; NAIVE timestamps: {naive}",
            f"- matched: {len(ms)} ({sum(m.how == 'url' for m in ms)} by URL, "
            f"{sum(m.how != 'url' for m in ms)} by headline)",
            "", "| stock | returned | in window | subject ref | subject matched | all ref | all matched | note |",
            "|---|---|---|---|---|---|---|---|"]
    for s in STOCKS:
        its = [i for i in f.items if i.stock == s]
        rs = [r for r in refs if r.stock == s]
        rsub = [r for r in rs if r.subject]
        msub = [m for m in ms if m.ref.stock == s and m.ref.subject]
        mall = [m for m in ms if m.ref.stock == s]
        note = "too few to judge" if len(rsub) < TOO_FEW else ""
        out.append(f"| {s} | {len(its)} | {sum(in_window(i.utc) for i in its)} | {len(rsub)} | "
                   f"{len(msub)} | {len(rs)} | {len(mall)} | {note} |")
    out += ["", "**Timestamp error** (matched subject rows the tag table allows):", ""]
    if f.source == "gdelt":
        out += ["Raw seendate:"] + timestamp_section(ms) + ["", "seendate + 15 min (slot end, ADR section 2):"] + \
               timestamp_section(ms, "slot_end")
        timed = [m for m in ms if m.ref.timed and m.item.utc]
        early = sum(m.item.utc < m.ref.utc for m in timed)
        out += ["", f"- raw seendates earlier than the reference time: {early}/{len(timed)}"]
    else:
        out += timestamp_section(ms)
    out += ["", f"- rows removed from the timestamp error, by tag: {removed_counts(ms)}"]
    if ms:
        out += ["", "<details><summary>Matches</summary>", "",
                "| stock | publisher | headline | how | ref UTC | source raw ts | error min |", "|---|---|---|---|---|---|---|"]
        for m in sorted(ms, key=lambda m: (m.ref.stock, m.ref.n)):
            e = f"{minutes(m.item.utc, m.ref.utc):+.1f}" if (m.item.utc and m.ref.utc) else "-"
            out.append(f"| {m.ref.stock} | {m.ref.publisher} | {m.ref.headline[:70]} | {m.how} | "
                       f"{m.ref.utc_raw or '-'} | {m.item.raw_ts} | {e} |")
        out += ["", "</details>"]
    matched = {id(m.ref) for m in ms}
    unmatched = [r for r in refs if id(r) not in matched]
    un_subj = [r for r in unmatched if r.subject]
    out += ["", f"<details><summary>Unmatched reference items: {len(un_subj)} subject, "
                f"{len(unmatched) - len(un_subj)} passing-mention</summary>", ""]
    for r in sorted(unmatched, key=lambda r: (not r.subject, r.stock, r.n)):
        kind = "subject" if r.subject else "mention"
        out.append(f"- [{kind}] {r.stock} | {r.publisher} | {r.headline[:90]} (line {r.n})")
    out += ["", "</details>", ""]
    return out


def consistency_section(refs: list[Ref]) -> list[str]:
    out = ["## Reference consistency: published_at_utc vs shown_time", "",
           "UTC recomputed from shown_time + shown_tz (`tz assumed IST` rows as IST; "
           f"`{T_METADATA}` rows from datePublished in notes). Seconds are compared only when shown.", ""]
    bad, skipped = [], []
    for r in refs:
        dt, how = recompute_utc(r)
        if dt is None:
            skipped.append(f"- line {r.n} ({r.stock}, {r.publisher}): {how}")
            continue
        if r.utc is None:
            bad.append(f"- line {r.n} ({r.stock}, {r.publisher}): published_at_utc empty, shown time gives "
                       f"{dt:%Y-%m-%dT%H:%M:%SZ}")
            continue
        tol = 1 if re.search(r"\d:\d\d:\d\d", r.shown_time) or how != "shown_time" else 60
        if abs((dt - r.utc).total_seconds()) >= tol:
            bad.append(f"- line {r.n} ({r.stock}, {r.publisher}): published_at_utc {r.utc_raw}, "
                       f"recomputed {dt:%Y-%m-%dT%H:%M:%SZ} ({how}), diff {minutes(r.utc, dt):+.1f} min")
    out += [f"Disagreements: {len(bad)}"] + (bad or ["- none"])
    out += ["", f"Not recomputed: {len(skipped)}"] + (skipped or ["- none"])
    return out + [""]


# ---------- live mode: feed turnover, to size the polling interval ----------

LIVE_DIR = RAW_DIR / "live"
LIVE_REPORT = HERE / "live_report.md"


@dataclass
class Snapshot:
    fetched: datetime  # from the file name: our own UTC clock
    keys: list[str]  # item identity, feed order
    oldest_raw: str
    oldest_utc: datetime | None
    oldest_how: str


def read_snapshot(p: Path) -> Snapshot:
    fetched = datetime.strptime(p.name.split(".")[0], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    entries = feedparser.parse(p.read_bytes()).entries
    keys = [e.get("id") or e.get("link") or e.get("title", "") for e in entries]
    parsed = [(parse_ts(e.get("published")), e.get("published", "")) for e in entries]
    aware = [(dt, raw) for (dt, _), raw in parsed if dt]
    if entries and len(aware) == len(entries):
        dt, raw = min(aware)
        return Snapshot(fetched, keys, raw, dt, "earliest timestamp")
    # Some timestamps are NAIVE (NSE): don't give them a zone; take the last item in feed order.
    raw = entries[-1].get("published", "") if entries else ""
    return Snapshot(fetched, keys, raw, None, "last in feed order; timestamp NAIVE, not converted")


def live_feed_section(source: str, files: list[Path], errors: int) -> list[str]:
    snaps = [read_snapshot(p) for p in files]
    out = [f"### {source}", "", f"- snapshots: {len(snaps)}; failed fetches: {errors}"]
    out += [f"- **note:** {n}" for n in LIVE_NOTES.get(source, [])]
    if not snaps:
        return out + [""]
    out += ["", "| fetched (UTC) | items | oldest item (raw) | oldest age at fetch, h | new since previous | "
                "hours since previous | new per hour | items kept from previous |",
            "|---|---|---|---|---|---|---|---|"]
    rates, gaps, ages, held = [], 0, [], []
    for prev, s in zip([None] + snaps[:-1], snaps):
        age = (s.fetched - s.oldest_utc).total_seconds() / 3600 if s.oldest_utc else None
        if age is not None:
            ages.append(age)
        if prev is None:
            out.append(f"| {s.fetched:%Y-%m-%d %H:%M} | {len(s.keys)} | {s.oldest_raw} | "
                       f"{f'{age:.1f}' if age is not None else 'n/a (NAIVE)'} | - | - | - | - |")
            continue
        new = len(set(s.keys) - set(prev.keys))
        kept = len(set(s.keys) & set(prev.keys))
        hours = (s.fetched - prev.fetched).total_seconds() / 3600
        rate = new / hours if hours else 0.0
        rates.append(rate)
        if rate:
            held.append(len(s.keys) / rate)
        gap = " **GAP: nothing from previous snapshot left**" if kept == 0 else ""
        gaps += kept == 0
        out.append(f"| {s.fetched:%Y-%m-%d %H:%M} | {len(s.keys)} | {s.oldest_raw} | "
                   f"{f'{age:.1f}' if age is not None else 'n/a (NAIVE)'} | {new} | {hours:.1f} | {rate:.1f} | "
                   f"{kept}{gap} |")
    out += ["", "Summary:"]
    if rates:
        out += [f"- new items per hour: median {statistics.median(rates):.1f}, max {max(rates):.1f}"]
    if held:
        out += [f"- hours of items the feed holds (items / new per hour): min {min(held):.1f}, "
                f"median {statistics.median(held):.1f}"]
    if ages:
        out += [f"- age of the oldest item at fetch time, hours: min {min(ages):.1f}, median {statistics.median(ages):.1f}"]
    out += [f"- snapshot pairs with no overlap (items may have been missed): {gaps}",
            f"- oldest item method: {snaps[0].oldest_how}", ""]
    return out


# Run notes recorded by hand from the snapshot tables, printed in the feed's turnover section.
LIVE_NOTES = {
    "nse_rss": ["The feed holds only the current IST day: 1318 items at 2026-12-16 18:20Z, then 3 items, all "
                "17 Dec, at 20:20Z; 1173 items at 2026-12-17 17:25Z, then 0 at 19:25Z (00:55 IST). So every "
                "GAP here is the midnight-IST reset, not a rollover. Filings broadcast between the last "
                "snapshot before midnight IST (17 Dec: 17:25Z = 22:55 IST) and midnight are never seen at a "
                "2 h interval. The reference live day has no filing after 22:55 IST (latest 22:23:24)."],
}
LIVE_REFERENCE = HERE / "reference_live_day.csv"
LIVE_DAY = (datetime(2026, 12, 17, tzinfo=IST), datetime(2026, 12, 18, tzinfo=IST))  # IST day
LIVE_PUBLISHER = {"rss_et": "Economic Times", "rss_bs": "Business Standard", "nse_rss": "NSE"}


def feed_entries(files: list[Path]) -> list[tuple[str, str]]:
    """(link, title) of every entry in every snapshot, before the alias filter."""
    out = []
    for p in files:
        out += [(e.get("link", ""), e.get("title", "")) for e in feedparser.parse(p.read_bytes()).entries]
    return out


def in_feed_unnamed(r: Ref, entries: list[tuple[str, str]]) -> bool:
    """True if the reference row is in the feed (URL, else headline as in match()) at all."""
    if norm_url(r.url) and any(norm_url(link) == norm_url(r.url) for link, _ in entries):
        return True
    return any(fuzz.ratio(norm_headline(r.headline), norm_headline(t)) >= FUZZ_MIN
               and numbers(r.headline) == numbers(t) for _, t in entries)


def live_fetch(source: str, files: list[Path]) -> Fetch:
    """Every item from every snapshot, once per (stock, url), with the first snapshot that held it."""
    f = Fetch(source)
    first: dict[tuple[str, str], Item] = {}
    for p in files:  # sorted: oldest snapshot first
        fetched = datetime.strptime(p.name.split(".")[0], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        snap = Fetch(source)
        LOADERS[source](snap, source, p)
        for it in snap.items:
            k = (it.stock, norm_url(it.url) or norm_headline(it.headline))
            if k not in first:
                it.extra_utc["first_seen"] = fetched
                first[k] = it
        f.files.append(p.name)
    f.items = list(first.values())
    return f


def gaps_in_day(files: list[Path]) -> tuple[int, int]:
    """(snapshot pairs overlapping the live day, of which with no item in common)."""
    snaps = [read_snapshot(p) for p in files]
    start, end = (t.astimezone(timezone.utc) for t in LIVE_DAY)
    pairs = [(a, b) for a, b in zip(snaps, snaps[1:]) if b.fetched > start and a.fetched < end]
    return len(pairs), sum(not set(a.keys) & set(b.keys) for a, b in pairs)


def live_reference_section(refs: list[Ref], feeds: dict[str, list[Path]]) -> list[str]:
    subj = [r for r in refs if r.subject]
    out = ["## Reference live day: recall and timestamp error", "",
           f"Reference: {LIVE_REFERENCE.name}, 17 Dec 2026 (IST day), {len(refs)} rows, {len(subj)} subject rows. "
           "Recall is against the whole reference (every outlet), as in coverage_report.md; "
           "\"own outlet\" counts only reference rows from the feed's publisher. "
           f"With {len(subj)} subject rows these are counts, not rates to generalise from.",
           "",
           "- per stock (all / subject): " + ", ".join(
               f"{s} {sum(r.stock == s for r in refs)}/{sum(r.stock == s for r in subj)}" for s in STOCKS),
           "- per publisher (all / subject): " + ", ".join(
               f"{p} {sum(r.publisher == p for r in refs)}/{sum(r.publisher == p for r in subj)}"
               for p in sorted({r.publisher for r in refs})),
           "",
           "Signed error = feed time - reference time (min); negative = the feed claims an earlier time. "
           "First-seen delay = the first snapshot holding the item - reference time (min): our own clock, "
           "so it includes the 2 h polling interval.",
           "",
           "| feed | subject recall | mention recall | own outlet: subject / all | signed error, min | "
           "first-seen delay, min | gaps on 17 Dec |",
           "|---|---|---|---|---|---|---|"]
    details = []
    carried: dict[str, tuple[int, int]] = {}
    for source, files in feeds.items():
        f = live_fetch(source, files)
        ms = match(refs, f.items)
        own = [r for r in refs if r.publisher == LIVE_PUBLISHER.get(source)]
        own_m = [m for m in ms if m.ref.publisher == LIVE_PUBLISHER.get(source)]
        timed = [m for m in ms if m.ref.timed]
        errs = [minutes(m.item.utc, m.ref.utc) for m in timed if m.item.utc]
        seen = [minutes(m.item.extra_utc["first_seen"], m.ref.utc) for m in timed]
        pairs, gaps = gaps_in_day(files)

        def stat(xs):
            return f"median {statistics.median(xs):+.0f} ({min(xs):+.0f} to {max(xs):+.0f}), n={len(xs)}" if xs else "n=0"

        out.append(f"| {source} | {pct(sum(m.ref.subject for m in ms), len(subj))} | {pct(len(ms), len(refs))} | "
                   f"{sum(m.ref.subject for m in own_m)}/{sum(r.subject for r in own)} / {len(own_m)}/{len(own)} | "
                   f"{stat(errs)} | {stat(seen)} | {gaps} of {pairs} pairs |")
        details += [f"### {source}", "",
                    f"- snapshots read: {len(files)}; distinct items naming a stock: {len(f.items)}; "
                    f"NAIVE timestamps: {sum(i.status == 'NAIVE' for i in f.items)} (never converted)",
                    f"- matched: {len(ms)} ({sum(m.how == 'url' for m in ms)} by URL, "
                    f"{sum(m.how != 'url' for m in ms)} by headline)",
                    "", "Signed timestamp error (matched rows the tag table allows):"] + timestamp_section(ms)
        details += ["", "First-seen delay:"] + timestamp_section(ms, "first_seen")[:2]
        details += ["", f"- rows removed from the timestamp error, by tag: {removed_counts(ms)}"]
        if ms:
            details += ["", "| stock | publisher | headline | how | ref UTC | feed raw ts | first seen (UTC) | "
                            "error min | delay min |", "|---|---|---|---|---|---|---|---|---|"]
            for m in sorted(ms, key=lambda m: (m.ref.stock, m.ref.n)):
                e = f"{minutes(m.item.utc, m.ref.utc):+.1f}" if (m.item.utc and m.ref.utc) else "-"
                fs = m.item.extra_utc["first_seen"]
                d = f"{minutes(fs, m.ref.utc):+.0f}" if m.ref.utc else "-"
                details.append(f"| {m.ref.stock} | {m.ref.publisher} | {m.ref.headline[:70]} | {m.how} | "
                               f"{m.ref.utc_raw or '-'} | {m.item.raw_ts} | {fs:%Y-%m-%d %H:%M} | {e} | {d} |")
        matched = {id(m.ref) for m in ms}
        un = [r for r in own if id(r) not in matched]
        entries = feed_entries(files) if source != "nse_rss" else []
        in_feed = [r for r in un if entries and in_feed_unnamed(r, entries)]
        details += ["", f"Own-outlet reference rows not matched: {len(un)}; of these, in the feed but the "
                        f"headline doesn't name the stock (dropped by the alias filter): {len(in_feed)}"]
        details += [f"- [{'subject' if r.subject else 'mention'}] {r.stock} | {r.headline[:90]} (line {r.n})"
                    f"{' **in feed, stock not named in headline**' if r in in_feed else ' not in any snapshot'}"
                    for r in sorted(un, key=lambda r: (not r.subject, r.stock, r.n))] or ["- none"]
        carried[source] = (len(in_feed), len(un))
        details.append("")
    out += ["", "Own-outlet rows not matched but present in the feed with no stock named in the headline: "
            + ", ".join(f"{s} {a} of {b}" for s, (a, b) in carried.items()) + ".",
            "", "Not polled live (no feed): Livemint.", ""]
    return out + details


ET_SECTIONS_DIR = RAW_DIR / "et_sections"
ET_POLLED = "markets-stocks-2146842"  # the one ET feed snapshot_live.py polled


def et_sections_section(refs: list[Ref]) -> list[str]:
    """Which ET section feeds (fetched once by fetch_et_sections.py) hold the 17 Dec ET reference rows."""
    files = sorted(ET_SECTIONS_DIR.glob("*_*.xml"))
    errors = sorted(ET_SECTIONS_DIR.glob("*.error.txt"))
    if not files and not errors:
        return []
    stamp = re.split(r"[._]", (files or errors)[0].name.split("_", 1)[1])[0]
    fetched = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    et_refs = [r for r in refs if r.publisher == "Economic Times"]
    day_start = LIVE_DAY[0].astimezone(timezone.utc)
    rows, found = [], {id(r): [] for r in et_refs}
    reach = 0
    for p in files:
        name = p.name.split("_", 1)[0]
        entries = feedparser.parse(p.read_bytes()).entries
        times = [dt for dt, _ in (parse_ts(e.get("published")) for e in entries) if dt]
        oldest, newest = (min(times), max(times)) if times else (None, None)
        reaches = oldest is not None and oldest <= day_start
        reach += reaches
        hits = []
        for r in et_refs:
            for e in entries:
                link, title = e.get("link", ""), e.get("title", "")
                how = ("url" if norm_url(r.url) and norm_url(link) == norm_url(r.url) else
                       "headline" if fuzz.ratio(norm_headline(r.headline), norm_headline(title)) >= FUZZ_MIN
                       and numbers(r.headline) == numbers(title) else "")
                if how:
                    dt, _ = parse_ts(e.get("published"))
                    err = f"{minutes(dt, r.utc):+.1f}" if dt and r.utc else "-"
                    hits.append(f"line {r.n} by {how} ({err} min)")
                    found[id(r)].append(name)
                    break
        rows.append((name, len(entries), oldest, newest, reaches, hits))

    def fmt(dt):
        return f"{dt.astimezone(IST):%d %b %H:%M} IST" if dt else "-"

    out = [f"## ET section-feed coverage check ({fetched:%Y-%m-%d})", "",
           f"Every feed URL on ET's RSS index ({len(files) + len(errors)} feeds) fetched once by "
           f"fetch_et_sections.py at {fetched:%Y-%m-%d %H:%M}Z (2 s apart, honest User-Agent), checked for the "
           f"{len(et_refs)} Economic Times rows of {LIVE_REFERENCE.name}: URL first, then headline (same rules as "
           "above). \"Reaches 17 Dec\" = the feed's oldest item is at or before 17 Dec 00:00 IST; a feed that "
           "doesn't can no longer show whether it carried a 17 Dec item. Signed error in brackets = feed pubDate "
           f"- reference time. The live snapshots polled only `{ET_POLLED}`.",
           "",
           f"- feeds fetched: {len(files)}; failed: {len(errors)}; reaching back to 17 Dec: {reach}",
           ""]
    out += ["| ET reference row | in which section feeds |", "|---|---|"]
    for r in et_refs:
        kind = "subject" if r.subject else "mention"
        out.append(f"| line {r.n} [{kind}] {r.headline[:80]} | {', '.join(found[id(r)]) or 'none'} |")
    out += ["", "Feeds with a reference row:", ""]
    hit_rows = [x for x in rows if x[5]]
    out += ["| feed | items | oldest | newest | reaches 17 Dec | reference rows |", "|---|---|---|---|---|---|"]
    out += [f"| {n} | {c} | {fmt(o)} | {fmt(w)} | {'yes' if rch else 'no'} | {'; '.join(h)} |"
            for n, c, o, w, rch, h in hit_rows] or ["| none | | | | | |"]
    out += ["", f"<details><summary>All {len(rows)} feeds</summary>", "",
            "| feed | items | oldest pubDate | newest pubDate | reaches 17 Dec | reference rows |",
            "|---|---|---|---|---|---|"]
    out += [f"| {n} | {c} | {fmt(o)} | {fmt(w)} | {'yes' if rch else 'no'} | {'; '.join(h) or '-'} |"
            for n, c, o, w, rch, h in rows]
    if errors:
        out += ["", "Failed fetches:"] + [f"- {e.name.split('_', 1)[0]}: "
                                          f"{e.read_text().strip().splitlines()[-1]}" for e in errors]
    return out + ["", "</details>", ""]


ET_SITEMAP_DIR = RAW_DIR / "et_sitemap"
GKG_DIR = RAW_DIR / "gdelt_gkg"
INDIAN_OUTLETS = ["economictimes", "business-standard", "livemint"]


def _xml_tag(block: str, name: str) -> str:
    m = re.search(rf"<(?:\w+:)?{name}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</(?:\w+:)?{name}>", block, re.S)
    return m.group(1).strip() if m else ""


def et_sitemap_section(refs: list[Ref]) -> list[str]:
    """ET news sitemap(s) fetched once by fetch_et_sitemap.py: fields present, recall, signed error."""
    from fetch_et_sitemap import NEWS_PATH, disallowed

    robots = sorted(ET_SITEMAP_DIR.glob("robots_*.txt"))
    maps = sorted(p for p in ET_SITEMAP_DIR.glob("*_*.xml") if not p.name.startswith("index_"))
    if not robots and not maps:
        return []
    out = ["## ET news sitemap check (2026-12-18)", "",
           "Fetched once by fetch_et_sitemap.py (honest User-Agent, 2 s apart); no article page opened. "
           "Matched against the Economic Times rows of the reference live day (URL, then title; same rules as "
           "above). Signed error = sitemap time - reference time, in minutes.", "",
           "**Not independent:** the reference's Economic Times rows were found with fetch_et_reference.py, which "
           "reads this same news sitemap (title/URL match; include/exclude decided by hand), and their reference "
           "times come from the article pages' JSON-LD. So recall here is 4/4 by construction, and agreement with "
           "the reference shows only that the sitemap's publication_date equals the page's datePublished. A fair "
           "recall test of the sitemap needs ET rows collected another way (e.g. ET's stock pages by hand).", ""]
    if robots:
        text = robots[-1].read_text(encoding="utf-8", errors="replace")
        sitemaps = sorted({ln.split(":", 1)[1].strip() for ln in text.splitlines() if ln.lower().startswith("sitemap:")})
        rules = [ln.strip() for ln in text.splitlines() if ln.lower().startswith("disallow") and "sitemap" in ln.lower()]
        blocked = disallowed(text, NEWS_PATH + "sitemap-index.xml")
        out += [f"robots.txt ({robots[-1].name}):",
                f"- news sitemap path `{NEWS_PATH}` disallowed for `User-agent: *`: "
                f"{'**yes: ' + ', '.join(blocked) + '**' if blocked else 'no'}",
                "- Disallow rules naming sitemaps: " + ("; ".join(f"`{r}`" for r in sorted(set(rules))) or "none"),
                "- Sitemap lines: " + ", ".join(f"`{x}`" for x in sitemaps), ""]
    et_refs = [r for r in refs if r.publisher == "Economic Times"]
    start, end = (t.astimezone(timezone.utc) for t in LIVE_DAY)
    out += ["| sitemap file | entries | with news:title | with news:publication_date | ... with a time zone | "
            "dated 17 Dec IST | ET reference rows found |", "|---|---|---|---|---|---|---|"]
    found_rows = []
    for p in maps:
        blocks = re.findall(r"<url>(.*?)</url>", p.read_text(encoding="utf-8", errors="replace"), re.S)
        ents = []
        for b in blocks:
            pub = _xml_tag(b, "publication_date")
            when = pub or _xml_tag(b, "lastmod")
            dt, status = parse_ts(when)
            ents.append({"url": _xml_tag(b, "loc"), "title": _xml_tag(b, "title"), "pub": pub,
                         "when": when, "utc": dt, "status": status, "basis": "publication_date" if pub else "lastmod"})
        titled = sum(bool(e["title"]) for e in ents)
        pubs = [e for e in ents if e["pub"]]
        tz = sum(re.search(r"(Z|[+-]\d\d:?\d\d)$", e["pub"]) is not None for e in pubs)
        on_day = sum(e["utc"] is not None and start <= e["utc"] < end for e in ents)
        hits = 0
        for r in et_refs:
            for e in ents:
                how = ("url" if norm_url(r.url) and norm_url(e["url"]) == norm_url(r.url) else
                       "title" if e["title"] and fuzz.ratio(norm_headline(r.headline), norm_headline(e["title"])) >= FUZZ_MIN
                       and numbers(r.headline) == numbers(e["title"]) else "")
                if how:
                    hits += 1
                    err = f"{minutes(e['utc'], r.utc):+.1f}" if e["utc"] and r.utc else "-"
                    found_rows.append(f"| {p.name.split('_')[0]} | line {r.n} [{'subject' if r.subject else 'mention'}] "
                                      f"{r.headline[:60]} | {how} | {e['basis']} {e['when']} | {r.utc_raw or '-'} | {err} |")
                    break
        out.append(f"| {p.name} | {len(ents)} | {titled} | {len(pubs)} | {tz} | {on_day} | {hits}/{len(et_refs)} |")
    out += ["", "| file | reference row | how | sitemap time | reference UTC | signed error, min |",
            "|---|---|---|---|---|---|"] + (found_rows or ["| none | | | | | |"])
    return out + [""]


def gdelt_gkg_section() -> list[str]:
    """One GDELT GKG 2.x file (fetch_gdelt_gkg.py): size, page titles, Indian outlets; HEAD sizes for the day."""
    import io
    import zipfile
    from urllib.parse import urlsplit as _split

    zips = sorted(GKG_DIR.glob("*.gkg.csv.zip"))
    sizes = sorted(GKG_DIR.glob("sizes_*.tsv"))
    if not zips:
        return []
    zp = zips[0]
    csv.field_size_limit(sys.maxsize)
    with zipfile.ZipFile(zp) as z:
        inner = z.namelist()[0]
        unzipped = z.getinfo(inner).file_size
        rows = list(csv.reader(io.TextIOWrapper(z.open(inner), encoding="utf-8", errors="replace"),
                               delimiter="\t", quoting=csv.QUOTE_NONE))
    titled = sum(len(r) > 26 and "<PAGE_TITLE>" in r[26] for r in rows)
    per_outlet = {d: sum(d in r[3].lower() or d in _split(r[4]).netloc.lower() for r in rows if len(r) > 4)
                  for d in INDIAN_OUTLETS}
    slot = zp.name.split(".")[0]
    out = ["## GDELT bulk GKG check (2026-12-18)", "",
           "GDELT 2.x GKG 15-minute files from data.gdeltproject.org (bulk downloads, not the DOC API), fetched by "
           "fetch_gdelt_gkg.py. Columns as in the GKG 2.1 codebook: 3 = SourceCommonName, 4 = DocumentIdentifier "
           "(URL), 26 = Extras XML.", "",
           f"- file: `{zp.name}` (slot {slot[:8]} {slot[8:10]}:{slot[10:12]}Z = "
           f"{datetime.strptime(slot, '%Y%m%d%H%M%S').replace(tzinfo=timezone.utc).astimezone(IST):%H:%M} IST); "
           f"{zp.stat().st_size / 1e6:.2f} MB zipped, {unzipped / 1e6:.2f} MB unzipped",
           f"- rows: {len(rows)}; with `<PAGE_TITLE>` in Extras: {titled}",
           "- rows from the three outlets (SourceCommonName or URL host): "
           + ", ".join(f"{d} {n}" for d, n in per_outlet.items()),
           f"- distinct sources in the file: {len({r[3].lower() for r in rows if len(r) > 3})}"]
    if sizes:
        lines = sizes[-1].read_text().splitlines()[1:]
        ok = [int(b) for _, st, b in (ln.split("\t") for ln in lines) if st == "200" and b]
        bad = [ln.split("\t")[0] for ln in lines if ln.split("\t")[1] != "200"]
        est = sum(ok) + (statistics.mean(ok) * len(bad) if ok else 0)
        out += [f"- full 17 Dec IST day (16 Dec 18:30Z to 17 Dec 18:30Z): {len(lines)} files; HEAD (no download) "
                f"answered for {len(ok)}, total {sum(ok) / 1e6:.1f} MB zipped (each {min(ok) / 1e6:.2f} to "
                f"{max(ok) / 1e6:.2f} MB); not answered: {', '.join(bad) or 'none'}",
                f"- estimate for all {len(lines)} files: ~{est / 1e6:.0f} MB zipped, ~{est * unzipped / zp.stat().st_size / 1e9:.1f} GB "
                "unzipped (at this file's ratio). **Not downloaded: stopped here for a decision.**"]
    return out + [""]


OUTLET_SITEMAP_DIR = RAW_DIR / "outlet_sitemaps"
OUTLET_PUBLISHER = {"business-standard": "Business Standard", "livemint": "Livemint"}
# Indian domains in GKG's SourceCommonName: a .in domain, "india" in the name, or one of these.
INDIAN_COM = {"thehindu.com", "thehindubusinessline.com", "hindustantimes.com", "ndtv.com", "indianexpress.com",
              "news18.com", "firstpost.com", "moneycontrol.com", "financialexpress.com", "deccanherald.com",
              "theshillongtimes.com", "telanganatoday.com", "newindianexpress.com", "dnaindia.com",
              "freepressjournal.in", "devdiscourse.com", "lokmattimes.com", "orissapost.com", "livemint.com",
              "business-standard.com", "thestatesman.com", "tribuneindia.com", "deccanchronicle.com",
              "siliconindia.com", "autocarindia.com", "thequint.com", "dailypioneer.com", "millenniumpost.in",
              "greaterkashmir.com", "kashmirobserver.net", "sentinelassam.com", "nagalandpost.com",
              "assamtribune.com", "thenewsminute.com", "zeebiz.com", "newsdrum.in", "theweek.in", "outlookindia.com",
              "republicworld.com", "wionews.com", "timesnownews.com", "abplive.com", "indiatimes.com"}


# Recorded by hand from the saved sitemap files, printed in the outlet's section.
OUTLET_NOTES = {
    "livemint": ["yesterday.xml is a UTC day, not an IST day: per hour, its 17 Dec entries start at 05:50 IST and "
                 "the file ends at 18 Dec 04:04 IST (UTC midnight = 05:30 IST); 2 stray 15 Dec entries. The miss "
                 "(Kwality Wall's, published 17 Dec 00:45 IST = 16 Dec 19:15Z) belongs to the previous UTC day's "
                 "file, which was no longer served as yesterday.xml when fetched (18 Dec 16:00Z). Not a matching "
                 "failure: no entry in the file mentions Go Zero or Kwality. Polling today.xml through the day "
                 "would avoid the gap."],
}


def is_indian(domain: str) -> bool:
    return domain.endswith(".in") or "india" in domain or domain in INDIAN_COM


def gdelt_sample_section() -> list[str]:
    """GKG files sampled every 3 h by fetch_gdelt_gkg.py --sample (zips deleted, counts kept)."""
    files = sorted(GKG_DIR.glob("sample_counts_*.json"))
    if not files:
        return []
    results = json.loads(files[-1].read_text())
    ok = [r for r in results if "rows" in r]
    out = ["### GKG sample: one file every 3 hours across 17 Dec IST", "",
           f"From {files[-1].name}: 8 slots planned from 16 Dec 18:30Z (00:00 IST), every 3 h; each zip deleted "
           "after counting. Rule given: if any of the three outlets appears, report it and stop.", "",
           "| slot (UTC) | IST | rows | with PAGE_TITLE | economictimes | business-standard | livemint |",
           "|---|---|---|---|---|---|---|"]
    for r in results:
        slot = datetime.strptime(r["slot"], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
        if "rows" not in r:
            out.append(f"| {slot:%d %b %H:%M} | {slot.astimezone(IST):%d %b %H:%M} | failed: {r['error'][:60]} | | | | |")
            continue
        o = r["outlets"]
        out.append(f"| {slot:%d %b %H:%M} | {slot.astimezone(IST):%d %b %H:%M} | {r['rows']} | {r['with_page_title']} | "
                   f"{o['economictimes']} | {o['business-standard']} | {o['livemint']} |")
    if len(results) < 8:
        out += ["", f"**Stopped after {len(results)} of 8 files: an outlet appeared.** Files not fetched: "
                f"{8 - len(results)}."]
        rows = [x for r in ok for x in r.get("outlet_rows", [])]
        out += [f"- outlet rows recorded (URL and title): {len(rows)}"
                + ("" if rows else " (this run kept counts only, so which articles they were is not known)")]
        out += [f"  - {x['date']} {x['url']} | {x['title'][:90]}" for x in rows]
    total = collections.Counter()
    for r in ok:
        total.update(r["sources"])
    indian = [(d, n) for d, n in total.most_common() if is_indian(d)]
    out += ["", f"Top 15 Indian domains by row count, over the {len(ok)} file(s) read "
                "(rule: a .in domain, \"india\" in the name, or a listed Indian outlet; `indiatimes.com` covers "
                "Times of India and Economic Times):", "",
            "| domain | rows |", "|---|---|"] + [f"| {d} | {n} |" for d, n in indian[:15]]
    return out + [""]


def outlet_sitemap_section(refs: list[Ref]) -> list[str]:
    """Business Standard and Livemint news sitemaps (fetch_outlet_sitemaps.py) vs their hand-collected rows."""
    from fetch_et_sitemap import disallowed

    if not OUTLET_SITEMAP_DIR.is_dir():
        return []
    start, end = (t.astimezone(timezone.utc) for t in LIVE_DAY)
    out = ["## Business Standard and Livemint news sitemap check (2026-12-18)", "",
           "Fetched once by fetch_outlet_sitemaps.py (honest User-Agent, 2 s apart); no article page opened. "
           "These outlets' reference rows were collected by hand from article pages, so unlike ET this is a fair "
           "recall test. Matching: URL, then title (same rules as above). Signed error = sitemap publication_date "
           "- reference time, in minutes.", ""]
    for outlet, publisher in OUTLET_PUBLISHER.items():
        robots = sorted(OUTLET_SITEMAP_DIR.glob(f"{outlet}-robots_*.txt"))
        maps = sorted(p for p in OUTLET_SITEMAP_DIR.glob(f"{outlet}-*_*.xml") if "-index_" not in p.name)
        out += [f"### {publisher}", ""]
        if robots:
            text = robots[-1].read_text(encoding="utf-8", errors="replace")
            listed = [ln.split(":", 1)[1].strip() for ln in text.splitlines() if ln.lower().startswith("sitemap:")]
            news = [u for u in listed if re.search(r"news|today|yesterday", u)]
            blocked = sorted({r for p in maps for r in disallowed(text, urlsplit(_sitemap_url(p, listed)).path)})
            out += [f"- robots.txt: `User-agent: *` disallows the fetched sitemap paths: "
                    f"{'**yes: ' + ', '.join(blocked) + '**' if blocked else 'no'}; "
                    f"{len(listed)} Sitemap lines, news/today/yesterday ones: " + (", ".join(f"`{u}`" for u in news) or "none")]
        out += [f"- **note:** {n}" for n in OUTLET_NOTES.get(outlet, [])]
        own = [r for r in refs if r.publisher == publisher]
        for p in maps:
            blocks = re.findall(r"<url>(.*?)</url>", p.read_text(encoding="utf-8", errors="replace"), re.S)
            ents = []
            for b in blocks:
                pub = _xml_tag(b, "publication_date")
                dt, _ = parse_ts(pub)
                ents.append({"url": _xml_tag(b, "loc"), "title": _xml_tag(b, "title"), "pub": pub, "utc": dt})
            times = [e["utc"] for e in ents if e["utc"]]
            tz = sum(re.search(r"(Z|[+-]\d\d:?\d\d)$", e["pub"]) is not None for e in ents if e["pub"])
            out += [f"- `{p.name}`: {len(ents)} entries; with news:title {sum(bool(e['title']) for e in ents)}; "
                    f"with publication_date {sum(bool(e['pub']) for e in ents)}, of which with a time zone {tz}; "
                    f"dated 17 Dec IST {sum(start <= t < end for t in times)}; range "
                    + (f"{min(times).astimezone(IST):%d %b %H:%M} to {max(times).astimezone(IST):%d %b %H:%M} IST"
                       if times else "-")]
            rows, hit_subj, hits = [], 0, 0
            for r in own:
                found = None
                for e in ents:
                    how = ("url" if norm_url(r.url) and norm_url(e["url"]) == norm_url(r.url) else
                           "title" if e["title"] and fuzz.ratio(norm_headline(r.headline), norm_headline(e["title"])) >= FUZZ_MIN
                           and numbers(r.headline) == numbers(e["title"]) else "")
                    if how:
                        found = (e, how)
                        break
                kind = "subject" if r.subject else "mention"
                if found:
                    e, how = found
                    hits += 1
                    hit_subj += r.subject
                    err = f"{minutes(e['utc'], r.utc):+.1f}" if e["utc"] and r.utc else "- (reference time empty)"
                    rows.append(f"| line {r.n} [{kind}] {r.headline[:60]} | {how} | {e['pub']} | {r.utc_raw or '-'} | {err} |")
                else:
                    rows.append(f"| line {r.n} [{kind}] {r.headline[:60]} | **not found** | - | {r.utc_raw or '-'} | - |")
            out += [f"  - recall vs {publisher} reference rows: subject {hit_subj}/{sum(r.subject for r in own)}, "
                    f"all {hits}/{len(own)}", "",
                    "| reference row | how | sitemap publication_date | reference UTC | signed error, min |",
                    "|---|---|---|---|---|"] + rows + [""]
    return out


def _sitemap_url(p: Path, listed: list[str]) -> str:
    """The URL a saved sitemap file came from (by its kind in the file name), for the robots check."""
    kind = p.name.split("_")[0].split("-")[-1]
    return next((u for u in listed if kind in u), "/sitemap/")


def live_report() -> str:
    out = ["# Live feeds: reference live day and turnover", "",
           f"Generated by compare.py --live at {datetime.now(timezone.utc):%Y-%m-%d %H:%M}Z from {LIVE_DIR.name}/. "
           "Fetch times come from our own UTC clock (the file names). Item identity = guid, else link.", ""]
    if not LIVE_DIR.is_dir():
        return "\n".join(out + ["No live snapshots yet: run snapshot_live.py."]) + "\n"
    feeds = {d.name: sorted(d.glob("*.xml")) for d in sorted(p for p in LIVE_DIR.iterdir() if p.is_dir())}
    if LIVE_REFERENCE.exists():
        refs = load_reference(LIVE_REFERENCE)
        out += live_reference_section(refs, feeds)
        out += et_sections_section(refs)
        out += et_sitemap_section(refs)
    out += gdelt_gkg_section()
    out += gdelt_sample_section()
    if LIVE_REFERENCE.exists():
        out += outlet_sitemap_section(load_reference(LIVE_REFERENCE))
    out += ["## Turnover", "",
            "A safe polling interval is shorter than the smallest 'hours of items the feed holds' and the smallest "
            "'oldest age at fetch'. A GAP means the feed rolled over between two snapshots; "
            "after a GAP the new-per-hour figure is only a lower bound.", ""]
    for name, files in feeds.items():
        d = LIVE_DIR / name
        out += live_feed_section(name, files, len(list(d.glob("*.error.txt"))))
    return "\n".join(out) + "\n"


def main() -> None:
    if "--live" in sys.argv:
        LIVE_REPORT.write_text(live_report(), encoding="utf-8")
        print(f"wrote {LIVE_REPORT.relative_to(HERE.parents[1])}")
        return
    refs = load_reference()
    fetches = [load_source(s) for s in SOURCES]
    REPORT.write_text(report(refs, fetches), encoding="utf-8")
    print(f"wrote {REPORT.relative_to(HERE.parents[1])}")


if __name__ == "__main__":
    main()
