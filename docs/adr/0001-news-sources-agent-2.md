# ADR-0001: News sources for Agent 2 (News & Sentiment)

- **Status:** Proposed (desk research done 2026-12-03; evidence section to be filled from the spike)
- **Deciders:** Bhanu (owner), mentor review
- **Phase:** Agent 2 stretch, Session 1 (research spike, no production code)
- **Related:** the first ADR in this repo; Agent 1's data decisions are recorded in
  `docs/data_known_issues.md` and `docs/incidents/2026-12-02-eps-loss.md`

---

## 1. Context

Agent 2 needs a stream of news items for 20 NSE stocks. Each item must carry:
**headline, publish timestamp WITH time zone, source, URL**. Later sessions build on it:
ingestion (S2), a hand-labelled eval set (S3), and a sentiment model comparison (S4).

Constraints that drive this decision:

1. **No look-ahead bias.** Every news item gets mapped to the NSE session (09:15–15:30 IST)
   when it could first have moved the price. A wrong or zone-less timestamp silently leaks
   the future into backtests and evals. *This constraint matters more than coverage.*
2. **Private, local-first, personal research tool.** Not redistributed, not public, no trading.
   Terms of use must allow this, and we must know what would change if the app ever became public.
3. **Store metadata, not articles.** Headline + URL + timestamps + source. No full article
   bodies (copyright, and most terms forbid it).
4. **Ground truth comes from outside the pipeline.** No source's own sentiment score can be
   used as an eval label.
5. Cost: ₹0 for now.

## 2. The three clocks (design principle)

Every news item has up to three timestamps. We store all three, in UTC:

| Clock | Meaning | Who sets it | Trust |
|---|---|---|---|
| `published_at` | When the publisher says it went live | Publisher / API | Can be wrong, zone-less, or edited later |
| `first_seen_at` | Earliest time *any* collector saw it (our poller, or GDELT's `seendate`) | Collector | Always ≥ true availability, so it's **safe for backtests** |
| `ingested_at` | When *our* pipeline wrote the row | Us | Audit only |

**Rule:** the session mapping uses `first_seen_at` when we have it. `published_at` may be
used instead (flagged `ts_basis = 'published'`) **only for a source whose offset the spike
verified against article pages**. For any other source, map by `first_seen_at`, even when
`published_at` is present.

Why the restriction: the direction of a timestamp error decides whether it is safe.
- An IST time labelled GMT reads 5½ hours **late**: the item maps to a later session.
  Conservative, so safe.
- A UTC time labelled or read as IST, or a zone-less time localised to the wrong zone,
  reads 5½ hours **early**: the item maps to a session before it existed. That leaks the
  future.

An unverified offset could be either, so it can't be trusted for the mapping.

**GDELT `seendate`** has 15-minute granularity. It is treated as the **end** of its slot
(`seendate + 15 min`), so that rounding can never put `first_seen_at` before GDELT
actually saw the item, which would matter at the 09:15 and 15:30 session edges.

Session mapping (IST, NSE calendar):
- Before 09:15 on a trading day → that day's session (hits the open)
- 09:15–15:30 → that day's session (intraday)
- After 15:30, or on a weekend or holiday → **next** trading day's session

## 3. Options considered

Desk research is below. Anything marked *(verify)* gets checked in the spike.

### A. yfinance `Ticker.news`
- **Fields:** title, publisher, link, publish time in UTC. The schema changed in recent
  yfinance versions (flat `providerPublishTime` epoch → nested `content.pubDate` ISO-Z) *(verify for our pinned version)*.
- **History:** only the latest handful of items. No date-range query, so no backfill.
- **India coverage:** thin for `.NS` tickers *(verify; expect few or no items for HUL)*.
- **Terms:** Yahoo's ToS forbids collecting data by automated means; yfinance itself says
  "personal use only". This is the same grey zone Agent 1's price ingestion already sits in.
- **Verdict:** ❌ Reject. Thin coverage, no history, and the terms are weak.

### B. Publisher RSS (ET Markets, Moneycontrol, Business Standard, Livemint)
- **Fields:** title, link, `pubDate` (RFC 822, usually `+0530`), short description.
  Known gotcha: some Indian feeds label IST times as GMT *(verify against the time shown on the article page)*.
- **History:** none. Each feed shows only the latest ~20–50 items. **Data you don't poll today is gone for good.**
- **India coverage:** the best of all options. These are the outlets that move Indian stocks.
  Items are **not ticker-tagged**, so we need entity matching (see §6).
- **Terms:** Indian publishers typically grant **personal, non-commercial** use only, and
  forbid commercial use or retaining copies beyond personal use (e.g. The Week, BCCL/Times group).
  That fits a private tool. It does **not** fit a public demo. ET's and Moneycontrol's specific RSS terms are *(verify)*.
- **Verdict:** ✅ Primary **live** source. Poll and accumulate.

### C. GDELT DOC 2.0 API
- **Fields:** title, url, domain, language, sourcecountry, `seendate` (`YYYYMMDDTHHMMSSZ`, UTC, 15-min granularity).
  `seendate` is when GDELT first saw the article, **not** the publish time.
- **History:** a rolling 3 months by default, up to 1 year via `timespan`, and older via BigQuery. Max 250 records per query. No API key.
- **India coverage:** indexes Indian English-language press; filter with `sourcecountry:India` *(verify recall vs the hand-collected week)*.
  Keyword matching is noisy ("TCS", "HUL" are ambiguous).
- **Terms:** the most generous option. Unlimited use, including commercial, and redistribution is allowed **with citation + link to gdeltproject.org**.
- **Verdict:** ✅ **Backfill / history** source (labelling set, backtests). `seendate` + 15 min (the end of its slot, §2) is a ready-made `first_seen_at`.

### D. Paid news API, free tier
- **Marketaux:** finance-specific and entity-tagged (e.g. `SBIN.NS`), `published_at` ISO 8601 UTC.
  Free tier: 100 requests/day × 3 articles each. It also ships a per-entity `sentiment_score`.
  Free-tier history depth and commercial/attribution terms are *(verify)*.
  → ⚠️ Optional **cross-check** source. Its sentiment score may be used as an S4 *baseline*, **never** as a label.
- **NewsAPI.org:** the Developer plan is restricted to development environments and cannot be used in staging or production,
  **"including internally"**. It also has a 24-hour delay and 1-month history.
  → ❌ Reject. A daily-use personal tool counts as internal production.

### E. NSE corporate announcements
- **What it is:** exchange filings (results, board meetings, acquisitions, insider trades). The **primary** source; everything in B–D is often a rewrite of these.
- **Access:** NSE publishes an official RSS feed for announcements:
  `https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml`.
  NSE's ToS **prohibits systematic/automated collection (scraping, data harvesting)**, but content
  "available for download" is excepted. The RSS feed is an offered channel. The unofficial
  `nseindia.com/api/...` endpoints (cookie tricks) are scraping. **Use RSS, not the API.**
- **Timestamp:** probably IST without an offset *(verify)*. If so, localise explicitly to `Asia/Kolkata`.
- **History:** latest items only, so poll and accumulate (same as B).
- **Nature:** these are **events, not opinions**. Store `event_type` (category), and don't feed them to the sentiment model as if they were headlines.
- BSE: sells corporate-announcement feeds commercially. Its unofficial API carries the same scraping risk. Skip.
- **Verdict:** ✅ Primary **event** source via RSS.

## 4. Comparison (desk research; spike fills the blanks)

| | yfinance | Publisher RSS | GDELT | Marketaux free | NSE RSS |
|---|---|---|---|---|---|
| Headline / URL / source | ✅ | ✅ | ✅ | ✅ | ✅ (subject) |
| TZ-aware timestamp | ✅ UTC | ⚠️ offset may lie | ✅ UTC (seen, not published) | ✅ UTC | ⚠️ likely zone-less IST |
| History | ❌ | ❌ (accumulate) | ✅ 3m–1y | ? | ❌ (accumulate) |
| Ticker-tagged | ✅ | ❌ | ❌ | ✅ | ✅ (symbol) |
| India coverage | weak? | strong | ? | ? | complete for filings |
| Terms fit (private tool) | ⚠️ | ✅ personal | ✅✅ | ? | ✅ via RSS only |
| Terms fit (public demo) | ❌ | ❌ | ✅ (cite) | ? | ❌ |
| **Spike recall vs hand week** (TCS / ICICI / HUL) | _ / _ / _ | _ / _ / _ | _ / _ / _ | _ / _ / _ | _ / _ / _ |
| **Signed timestamp error vs page** (median · worst early · worst late; early = before the page time, the unsafe direction) | _ · _ · _ | _ · _ · _ | _ · _ · _ | _ · _ · _ | _ · _ · _ |

## 5. Decision (proposed, to be confirmed by spike evidence)

1. **Live:** Publisher RSS (start with 2–3 outlets) + NSE announcements RSS, polled on a schedule and accumulated.
2. **History/backfill:** GDELT DOC API, used to build the S3 labelling set and backtests.
3. **Optional cross-check:** Marketaux free tier, only if its terms allow our use.
4. **Rejected:** yfinance news, NewsAPI.org.
5. **Store:** `headline, url, url_hash, source_type, source_name, published_at_utc,
   published_at_raw, published_offset_raw, first_seen_at_utc, ingested_at_utc, ts_basis,
   effective_session_date, raw_payload`. Symbol links go in a separate table with
   `match_method` + `match_confidence`. No article bodies.
   - `published_at_raw` (text): the timestamp exactly as the source sent it.
     `published_offset_raw` (nullable): the offset as sent, e.g. `+0530` or `GMT`; NULL
     when the source sent none. Both are queryable columns, not just inside `raw_payload`,
     so a mis-zoned feed can be found and fixed.
   - `raw_payload` has `description` and any other content fields (summary, body,
     content) **stripped before storing**: no publisher text beyond the headline.
6. **`ts_basis = 'published'`** only for sources whose offset the spike verified against
   article pages (§2). Every other source is mapped by `first_seen_at`.
7. **Trading calendar:** a `trading_calendar` table, seeded from NSE's yearly
   trading-holiday circular, including special sessions (e.g. Muhurat trading, and
   Saturday sessions NSE announces). Session mapping uses it, never a weekday rule.
   A weekday with no price bar that isn't in the calendar as a holiday gets flagged: the
   calendar is missing a holiday, or the price data has a gap.

## 6. Consequences

**Positive**
- Every row is traceable to a sanctioned access channel with known terms.
- `first_seen_at` + session mapping makes look-ahead bias structurally hard rather than relying on discipline.
- GDELT gives us a year of history on day one, so S3/S4 aren't blocked waiting for RSS to accumulate.

**Negative / risks**
- **RSS has no memory.** The poller must start early (S2), or live history stays thin. Every day of delay is lost data.
- **Entity matching is now our problem** (RSS and GDELT aren't ticker-tagged). The three spike stocks were chosen to expose this:
  - TCS: "Tata" alone matches Tata Motors/Steel/Power; need "TCS" / "Tata Consultancy".
  - ICICI Bank: must exclude ICICI Prudential / ICICI Lombard / ICICI Securities (separately listed).
  - HUL: "HUL" / "Hindustan Unilever"; parent "Unilever" news is related but a different entity.
- **GDELT's 250-record cap:** the backfill splits queries by stock × time window, small
  enough that no query reaches the cap. A query that returns exactly 250 records counts as
  **cut off**: it is split further and re-run, never stored as complete.
- **Syndication duplicates:** PTI/wire stories appear across outlets with near-identical headlines. URL dedup isn't enough (S2).
- **Public-demo constraint:** if Mosaic Drishti is ever deployed publicly (e.g. a portfolio link for job hunting),
  RSS-derived headlines and yfinance data **cannot** be shown. GDELT can (with citation). Design the UI so the
  public build can swap sources. *The same applies to Agent 1's yfinance prices: an accepted risk for a private tool, recorded here.*

## 7. Evidence (fill during the spike)

- Hand-collected reference week: `spikes/news_sources/reference_week.csv` (dates: ______ to ______).
  Collected **by hand from article pages and NSE's corporate-announcements page**, not from
  any feed being evaluated, and including at least one outlet that isn't polled by RSS
  (Business Standard or Livemint). Every recall figure in §4 is relative to this reference.
- Probe outputs: `spikes/news_sources/raw/<source>/`
- Recall + timestamp-error table: `spikes/news_sources/coverage_report.md`
- Check GDELT's rounding: does `seendate` round down to the slot start? (§2 assumes it may,
  and uses the slot end.)
- yfinance 1.3.0 `.news` for TCS.NS raised "YAHOO! FINANCE IS CURRENTLY DOWN!" on
  2026-12-11 while prices worked; re-run in the spike.
- Terms verified by Bhanu on (date): yfinance __ · ET __ · Moneycontrol __ · GDELT __ · Marketaux __ · NSE __
- Labelling guide v1.0 fixed on 2026-12-17, before any labelling (docs/labelling_guide.md)
- Surprises / things that changed the decision:
  - …

## 8. Sources (desk research, 2026-12-03)

- GDELT terms of use: https://www.gdeltproject.org/about.html#termsofuse
- GDELT DOC API timespan up to 1 year: https://blog.gdeltproject.org/?p=4386
- NewsAPI.org terms (Developer plan): https://newsapi.org/terms
- Marketaux pricing / docs: https://marketaux.com/pricing · https://www.marketaux.com/documentation
- NSE terms of use: https://www.nseindia.com/static/nse-terms-of-use
- NSE RSS feeds: https://www.nseindia.com/static/rss-feed
- yfinance README (personal-use note): https://github.com/ranaroussi/yfinance
- Yahoo Terms of Service: https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html
