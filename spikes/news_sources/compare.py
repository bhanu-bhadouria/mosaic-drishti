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
"""

from __future__ import annotations

import csv
import json
import re
import statistics
import string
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

SOURCES = ["yfinance", "rss_et", "rss_moneycontrol", "gdelt", "marketaux", "nse_rss"]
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


def load_reference() -> list[Ref]:
    refs = []
    with REFERENCE.open(newline="", encoding="utf-8") as f:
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


def newest_files(source: str) -> dict[str, Path]:
    """Newest raw file per file-stem prefix (stock or feed name)."""
    d = RAW_DIR / source
    out: dict[str, Path] = {}
    if not d.is_dir():
        return out
    for p in sorted(d.iterdir()):
        if not p.is_file():  # e.g. gdelt/attempts/
            continue
        key = p.name.split("_", 1)[0]
        if key not in out or p.name > out[key].name:
            out[key] = p
    return out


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


LOADERS = {"yfinance": load_yfinance, "rss_et": load_feed, "rss_moneycontrol": load_feed,
           "gdelt": load_gdelt, "marketaux": load_marketaux, "nse_rss": load_nse}


def load_source(source: str) -> Fetch:
    f = Fetch(source)
    for key, p in newest_files(source).items():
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
    out += [""] + details + [""] + consistency_section(refs)
    return "\n".join(out) + "\n"


def section(f: Fetch, refs: list[Ref], ms: list[Match]) -> list[str]:
    out = [f"## {f.source}", ""]
    if not f.files:
        out += ["No raw files: the probe was skipped or not run.", ""]
        return out
    out += [f"- raw files read: {', '.join(f.files)}"]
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


def main() -> None:
    refs = load_reference()
    fetches = [load_source(s) for s in SOURCES]
    REPORT.write_text(report(refs, fetches), encoding="utf-8")
    print(f"wrote {REPORT.relative_to(HERE.parents[1])}")


if __name__ == "__main__":
    main()
