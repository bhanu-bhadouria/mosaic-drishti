"""Collect Economic Times candidates for a reference window (START-END below).

Currently set to the reference live day, 17 Dec 2026. The reference week used
START, END = date(2026, 11, 23), date(2026, 11, 29) (output: et_candidates.tsv).

How it works:
  1. Read ET's news sitemap index (listed in ET's robots.txt) and follow the
     sitemaps that cover START's month (it follows nested indexes up to 3 levels).
  2. Keep sitemap entries published START-END (IST) whose title or URL names one of the companies.
  3. Open each matching article and copy the headline, the date line exactly as shown,
     and the structured publish/modify times as a cross-check.

It does NOT decide included/excluded. That stays a reviewer's call.

Run (requests and beautifulsoup4 are in the project's Poetry env; bs4 is in the dev group):
  poetry install --with dev
  poetry run python spikes/news_sources/fetch_et_reference.py > spikes/news_sources/et_candidates_live_day.tsv

Note: the committed et_candidates.tsv (2026-12-15) was collected while this script still
sent a Chrome User-Agent string. It now sends the spike's honest User-Agent and has not
been re-run since.

Prints only the data (tab-separated) on stdout. If it finds nothing, it prints the sitemap
addresses it saw on stderr, so the selection rule can be fixed.

Limit: title/URL matching only. Articles that name a company only in the body are missed.
"""

import csv
import json
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone

import requests
from bs4 import BeautifulSoup

START, END = date(2026, 12, 17), date(2026, 12, 17)  # reference live day
IST = timezone(timedelta(hours=5, minutes=30))
BASE = "https://economictimes.indiatimes.com"
INDEX = BASE + "/etstatic/sitemaps/et/news/sitemap-index.xml"
PAUSE = 1.0  # seconds between requests; be polite

STOCKS = {
    "TCS": re.compile(r"\bTCS\b|Tata Consultancy", re.I),
    "ICICIBANK": re.compile(r"\bICICI\b", re.I),  # also catches ICICI Pru/Lombard; tagged later
    "HINDUNILVR": re.compile(r"Hindustan Unilever|\bHUL\b", re.I),
}

# A child sitemap is followed if its address or lastmod points at START's month.
_MM, _MON, _YYYY = f"{START.month:02d}", START.strftime("%b").lower(), START.year
MONTH_RE = re.compile(rf"{_YYYY}[-_/]?({_MM}|{_MON})|({_MM}|{_MON})[a-z]*[-_/]?{_YYYY}", re.I)

DATE_SELECTORS = [".jsdtTime", "time", ".publish_on", "[class*='publish']", "[class*='date']"]
DATE_RE = re.compile(
    r"(?:Last Updated|Updated|Published|First Published)\s*:?\s*[A-Z][a-z]{2} \d{1,2}, 2026,?\s*"
    r"\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?\s*(?:IST)?",
    re.I,
)

session = requests.Session()
session.headers["User-Agent"] = "mosaic-drishti-research-spike/0.1"  # honest; never a browser string
seen_maps: list[str] = []


def get_text(url: str) -> str:
    time.sleep(PAUSE)
    r = session.get(url, timeout=30)
    r.raise_for_status()
    return r.text


def tag(block: str, name: str) -> str:
    m = re.search(rf"<(?:\w+:)?{name}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</(?:\w+:)?{name}>",
                  block, re.S)
    return m.group(1).strip() if m else ""


def parse_dt(s: str):
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=IST)


def in_window(dt) -> bool:
    return dt is None or START <= dt.astimezone(IST).date() <= END


def collect_entries(url: str, depth: int = 0) -> list[dict]:
    """Return url entries from a sitemap, following nested indexes that point at START's month."""
    seen_maps.append(url)
    try:
        xml = get_text(url)
    except requests.RequestException as e:
        print(f"sitemap failed: {url}: {e}", file=sys.stderr)
        return []
    if "<sitemapindex" in xml and depth < 3:
        out = []
        for block in re.findall(r"<sitemap>(.*?)</sitemap>", xml, re.S):
            loc, lastmod = tag(block, "loc"), tag(block, "lastmod")
            if MONTH_RE.search(loc) or MONTH_RE.search(lastmod):
                out += collect_entries(loc, depth + 1)
        if not out:  # nothing matched: record what the index offers, for diagnosis
            seen_maps.extend("  child: " + tag(b, "loc") + "  lastmod=" + tag(b, "lastmod")
                             for b in re.findall(r"<sitemap>(.*?)</sitemap>", xml, re.S)[:15])
        return out
    entries = []
    for block in re.findall(r"<url>(.*?)</url>", xml, re.S):
        entries.append({
            "url": tag(block, "loc").split("?")[0],
            "title": tag(block, "title"),
            "when": tag(block, "publication_date") or tag(block, "lastmod"),
        })
    return entries


def article_details(url: str) -> dict:
    soup = BeautifulSoup(get_text(url), "html.parser")
    h1 = soup.find("h1")
    shown = ""
    for sel in DATE_SELECTORS:
        for el in soup.select(sel):
            m = DATE_RE.search(el.get_text(" ", strip=True))
            if m:
                shown = m.group(0)
                break
        if shown:
            break
    if not shown:
        m = DATE_RE.search(soup.get_text(" ", strip=True))
        shown = m.group(0) if m else ""
    pub = mod = ""
    for s in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(s.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and item.get("datePublished"):
                pub, mod = item.get("datePublished", ""), item.get("dateModified", "")
                break
        if pub:
            break
    return {
        "headline": h1.get_text(" ", strip=True) if h1 else "",
        "shown_time": re.sub(r"\s+", " ", shown).strip(),
        "jsonld_published": pub,
        "jsonld_modified": mod,
        "paywalled": "yes" if "/prime/" in url else "",
    }


def main() -> None:
    entries = collect_entries(INDEX)
    rows, done = [], set()
    for e in entries:
        if not e["url"] or e["url"] in done or not in_window(parse_dt(e["when"])):
            continue
        slug = e["url"].rsplit("/", 3)[-3] if e["url"].count("/") > 3 else e["url"]
        haystack = f"{e['title']} {slug.replace('-', ' ')}"
        hits = [s for s, rx in STOCKS.items() if rx.search(haystack)]
        if not hits:
            continue
        done.add(e["url"])
        try:
            info = article_details(e["url"])
        except requests.RequestException as err:
            info = {"headline": e["title"], "shown_time": "", "jsonld_published": "",
                    "jsonld_modified": "", "paywalled": f"fetch failed: {err}"}
        for s in hits:
            rows.append({"stock": s, "sitemap_time": e["when"], "url": e["url"], **info})

    cols = ["stock", "sitemap_time", "headline", "url", "shown_time",
            "jsonld_published", "jsonld_modified", "paywalled"]
    w = csv.DictWriter(sys.stdout, fieldnames=cols, delimiter="\t",
                       extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    w.writerows(rows)

    if not rows:
        print(f"\nNo rows. Sitemap entries read: {len(entries)}. Sitemaps seen:", file=sys.stderr)
        for m in seen_maps[:30]:
            print("  " + m, file=sys.stderr)


if __name__ == "__main__":
    main()
