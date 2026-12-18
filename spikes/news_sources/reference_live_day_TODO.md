# Reference live day: checklist

Day: **Thu 17 Dec 2026, IST** (00:00–24:00 IST = 16 Dec 18:30Z – 17 Dec 18:30Z).
Stocks: TCS (`TCS`), ICICI Bank (`ICICIBANK`), HUL (`HINDUNILVR`).
Fill `reference_live_day.csv` by hand. Same rules, tags and notes format as the reference
week (`reference_week_rules.md`): first-published time, shown_time copied exactly,
`shown_tz` = `IST` or `none shown`, `published_at_utc` your own conversion.

None of the links below were opened or checked when this file was written (no fetching).
If a link doesn't land on the stock's news list, use the "via" route instead.

## Per stock: three outlets

For each stock, tick when done.

| stock | Economic Times | Business Standard | Livemint |
|---|---|---|---|
| TCS | [ ] | [ ] | [ ] |
| ICICIBANK | [ ] | [ ] | [ ] |
| HINDUNILVR | [ ] | [ ] | [ ] |

- **Economic Times**: the company's stock page, News section.
  Via: economictimes.indiatimes.com → search the company name → stock quote page → News.
  Likely topic pages (unchecked): `https://economictimes.indiatimes.com/topic/tcs`,
  `.../topic/icici-bank`, `.../topic/hindustan-unilever`.
- **Business Standard**: the company's page, News list.
  Via: business-standard.com → search the company name → company page → News.
  Likely topic pages (unchecked): `https://www.business-standard.com/topic/tcs`,
  `.../topic/icici-bank`, `.../topic/hindustan-unilever`.
- **Livemint**: the company's topic page.
  Via: livemint.com → search the company name → topic page / stock page news.
  Likely topic pages (unchecked): `https://www.livemint.com/topic/tcs`,
  `.../topic/icici-bank`, `.../topic/hindustan-unilever`.

For each article from 17 Dec (IST), open the article page and copy the first-published
time from there, not from the list page (lists often show relative times).

## NSE announcements

- Page: `https://www.nseindia.com/companies-listing/corporate-filings-announcements`
  (the web page in a browser, by hand; never an `nseindia.com/api/` URL).
- For each of TCS, ICICIBANK, HINDUNILVR: enter the symbol, set the date filter
  **From 17-12-2026 To 17-12-2026**, and record every announcement.
- Use NSE's broadcast/dissemination time, not dates inside the filing document.
  `publisher` = `NSE`, `is_filing` = `true`.
- No filings for a stock: write it down here (as the reference week did for TCS).
  - TCS: [x] checked, filings: none
  - ICICIBANK: [ ] checked, filings: ___
  - HINDUNILVR: [ ] checked, filings: ___

## Reminder: filings after 22:55 IST

- **Note every filing broadcast after 22:55 IST on 17 Dec.** Put it in the notes free text
  after any tags (e.g. `broadcast after 22:55 IST`); don't invent a new tag.

## After filling

Run the validator (format check, UTC recomputed from `shown_time` + `shown_tz`, every
row where it disagrees with yours listed; exit 1 on any problem):

    poetry run python spikes/news_sources/validate_reference.py
