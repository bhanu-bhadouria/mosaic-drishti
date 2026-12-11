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
  `updated time only`, `relative only`, `tz assumed IST`.
