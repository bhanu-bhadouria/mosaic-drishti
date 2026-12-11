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
