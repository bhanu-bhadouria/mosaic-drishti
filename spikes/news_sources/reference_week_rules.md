# Reference week: what counts as an item

Window: Mon 23 Nov – Sun 29 Nov 2026. Stocks: TCS, ICICI Bank, HUL.

## What's in
- Include: the listed company itself is the subject of the headline: results,
  deals, management changes, brokerage target/rating changes, and every NSE filing.
- Passing mentions: market wraps, "top gainers/losers" lists, group news
  ("Tata group…"), and news about other listed companies (ICICI Prudential,
  ICICI Lombard). Keep the row, with notes = "excluded: passing mention".
  Excluded rows don't count in the recall denominator.
- Duplicates: the same wire story (e.g. PTI) on two outlets is two rows with
  the same headline.
- Cap: if a stock takes more than 25 min, stop at 15 items and note "capped".

## Times
- Copy shown_time exactly as displayed on the article page.
- Published vs Updated: copy the FIRST-published time. If the page shows only
  "Updated", copy that and note "updated time only".
- Relative times ("2 hours ago"): use the exact time from the page (hover or
  the date line). If there isn't one, note "relative only" and leave
  published_at_utc empty.
- No zone shown: shown_tz = "none shown"; convert as IST and note
  "tz assumed IST".
- NSE filings: use NSE's broadcast/dissemination time, not dates inside the
  filing document.
- published_at_utc is my own conversion.

## Notes format
- notes = tags first, separated by "; ", then free text, e.g.
  `tz assumed IST; updated time only; page shows two bylines`.
- Tags, spelled exactly: `excluded: passing mention`, `capped`,
  `updated time only`, `relative only`, `tz assumed IST`, `shared subject`,
  `published from metadata`.

## Checks with no results
- TCS: NSE announcements checked for 23–29 Nov, none found. (Nearest filings: 19 Nov and 30 Nov.)

## Amendments
- 2026-12-15, added after seeing the data: new tag `shared subject`. Use it when the story is
  genuinely about this company and one or two others named in the headline (e.g. a court order
  on two banks, a regulator's list of three banks, a brokerage adding three stocks to a
  high-conviction list). The row counts for recall and is used in the timestamp error. Lists of
  many stocks ("stocks to watch", market wraps) stay `excluded: passing mention`. This adds a
  missing case; no earlier include/exclude decision was changed to fit results.
- 2026-12-15, second amendment: new tag `published from metadata`. Use it when the
  page shows only an "Updated" time but its metadata (JSON-LD datePublished) gives the
  publish time. shown_time keeps the visible text; published_at_utc comes from the
  metadata. The row is used in the timestamp error. Added for Economic Times.
- ET rows were found by fetch_et_reference.py (ET's news sitemap, matching on title or
  URL); every include/exclude decision was made by hand.

## compare.py tag handling

| tag                       | counts for subject recall | used in timestamp error |
|---------------------------|---------------------------|-------------------------|
| excluded: passing mention | no (mention recall only)  | no                      |
| shared subject            | yes                       | yes                     |
| published from metadata   | yes                       | yes                     |
| tz assumed IST            | yes                       | yes, plus a second run without these rows |
| updated time only         | yes                       | no                      |
| relative only             | yes                       | no (no time)            |
| capped                    | yes                       | yes                     |
