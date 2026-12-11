# Agent 2 · Session 1 — News-source research spike (brief)

Goal: turn the ADR's *(verify)* marks into evidence, then accept or change the decision.
Output: filled ADR §4 and §7. **No production code**: everything lives in `spikes/news_sources/`,
nothing imports from `agents/` or `ingestion/`, and nothing writes to Postgres.

Time box: ~3 hours. If a source fights you for more than 20 minutes, record "failed: <why>" and move on. That's a finding too.

---

## Step 0 — Concept (15 min, no code)

Read ADR §2 ("three clocks") and answer **Checkpoint A** before touching code.

## Step 1 — Build the reference week BY HAND (60 min) ← the important part

Why by hand: to measure a source's *recall* you need a list of what actually happened that
doesn't come from any of the sources being judged. Same principle as S3's labels.

- Window: **Mon 23 Nov – Sun 29 Nov 2026** (one full trading week plus a weekend).
  Check NSE's holiday list for that week. A holiday is a free edge case for the session mapping.
- Stocks: TCS, ICICI Bank, HUL.
- Where to look: the NSE announcements page for each symbol, plus each stock's news page on
  ET Markets and Moneycontrol, **plus one outlet we won't poll by RSS (Business Standard or
  Livemint article pages)**, so the reference isn't defined by our candidate feeds.
  Aim for ~10–25 items per stock. Never copy items out of an RSS feed or API response.
- For each item, copy the time **exactly as displayed on the article page**, including the zone label if one is shown.

`spikes/news_sources/reference_week.csv` columns:

```
stock,headline,publisher,url,shown_time,shown_tz,published_at_utc,is_filing,notes
```

(`published_at_utc` is your own conversion. `is_filing` = true for NSE announcements.)

## Step 2 — Probe each source (Claude Code, ~60 min)

Paste this into Claude Code:

```text
Create a throwaway research spike in spikes/news_sources/. Rules: no imports from agents/
or ingestion/, no DB writes, no new Poetry dependencies except feedparser and requests if
missing (add them to the dev group). Each probe is a standalone script that saves the
RAW response (json/xml, untouched) to spikes/news_sources/raw/<source>/<stock>_<timestamp>.*
and prints a 5-row preview of: headline, source, url, raw timestamp string, parsed UTC
timestamp. Never silently assume a time zone: if a raw timestamp has no offset, print
"NAIVE" and do not convert it.

Stocks: TCS (TCS.NS), ICICI Bank (ICICIBANK.NS), HUL (HINDUNILVR.NS).
Window: 2026-11-23 to 2026-11-29 where the source supports date ranges.

Probes:
1. probe_yfinance.py: Ticker(sym).news for each stock. Print which schema shape our
   pinned yfinance version returns (flat providerPublishTime vs nested content.pubDate).
2. probe_rss.py: ET Markets and Moneycontrol markets/stocks RSS feeds (find the current
   URLs on their RSS pages). Fetch once and save. Filter items by an alias list per stock
   (TCS: "TCS","Tata Consultancy"; ICICI Bank: "ICICI Bank"; HUL: "HUL","Hindustan
   Unilever"). Print raw pubDate strings so we can see the offset they claim.
3. probe_gdelt.py: GDELT DOC 2.0 API, mode=ArtList, format=json, maxrecords=250,
   startdatetime/enddatetime for the window, query = quoted aliases + sourcecountry:India.
   One request per stock, sleep 5s between requests. Print both the raw seendate and
   seendate + 15 min (the slot end, per ADR §2). Warn if any query returns exactly 250.
4. probe_marketaux.py: only if MARKETAUX_API_TOKEN is set in .env; otherwise skip
   with a message. symbols=TCS.NS etc., published_after/before for the window. Save
   entity sentiment_score in raw output but do not print or use it.
5. probe_nse_rss.py: fetch https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml
   once, save it, filter by symbol/company name. Do NOT call any nseindia.com/api/ endpoint.

Then compare.py: load reference_week.csv and every raw file, match items by normalised
URL first, then by normalised headline (lowercase, strip punctuation, rapidfuzz ratio
>= 90 if available, else exact). Write coverage_report.md with, per source x stock:
items returned, items matched to reference, recall = matched / reference items, and
SIGNED timestamp error in minutes (source_utc - reference_utc; negative = source says
earlier than the page = dangerous direction): median, worst early, worst late. For GDELT,
report the error for raw seendate and for seendate + 15 min, and count how many raw
seendates are earlier than the page time (that would show GDELT rounds down).
Flag any source whose errors cluster near +/-330 min (an IST/UTC zone bug). List
unmatched reference items per source.

Add spikes/news_sources/raw/ to .gitignore: raw feed files contain publisher
descriptions, which we don't commit (ADR §5). Commit the probes, reference_week.csv
and coverage_report.md only.
```

Before you run it, read every probe and be able to say what each one sends over the network.

## Step 3 — Terms check (30 min, you, not Claude Code)

Open each source's terms yourself and fill ADR §7 with the date checked. The ADR already
quotes what I found; your job is the *(verify)* items: ET and Moneycontrol RSS terms, and
Marketaux free-tier commercial/attribution clauses.

## Step 4 — Decide (20 min)

Fill ADR §4's last two rows from `coverage_report.md`, write the surprises in §7, then flip
Status to **Accepted** or change §5. Bring the report to our next session and I'll review it.

---

## Checkpoint A — answer before Step 1

1. A TCS headline appears at **16:05 IST on Tuesday**. Which session's return do you pair it with, and why not Tuesday's?
2. GDELT gives `seendate`, not the publish time. Why is that *safer* for backtests, and what does it cost you?
3. Marketaux hands you a free sentiment score. Why can't it be your S3 ground truth?
4. RSS feeds keep no history. What does that change about *when* Session 2's poller must start?
5. Why is NSE's RSS feed fine but `nseindia.com/api/...` off-limits, when both give the same data?

## Checkpoint B — after Step 4

6. Which source had the worst timestamp error? Was it a constant offset (zone bug) or random (late indexing)? And was it in the safe direction (late) or the dangerous one (early)?
7. Which of the three stocks had the worst entity-matching false positives, and what alias rule fixes it?
