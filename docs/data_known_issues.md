# Data known issues

Known quirks and gaps in the yfinance data, and how ingestion handles each one.
Agents and anyone reading the database should check here before trusting a number
that looks odd. Findings come from `notebooks/exploration/02_yfinance_exploration.ipynb`
(yfinance 1.3.0).

**Status:** *Handled* means the pipeline already copes with it. *Open* means it's
unexplained or unverified, so treat the affected values with care.

---

## Open

### HDFC Bank equity looks too high after the merger, so ROE looks too low

- **Caveat code:** `hdfc_equity_unverified`, attached automatically to matching tool results
  (`agents/tools/caveats.py`).
- **Evidence:** stored `stockholders_equity` rises 2.4× from FY2023 to FY2024, while
  net income rises 26%. ROE falls from 17.0% (FY2023) to about 9% (FY2024–FY2026).
  HDFC Bank's ROE has historically been in the mid-teens.
- **Two separate hypotheses, both unverified (test each against the annual report):**
  1. **The equity figure isn't what we think.** yfinance's "Stockholders Equity" for
     the merged group may include minority interests, or otherwise not match the
     bank's reported net worth.
  2. **Mid-year merger, year-end equity.** The July 2023 merger means FY2024 net
     income includes the merged business for only about 9 months, while year-end
     equity includes all of it. ROE on *average* equity (start + end ÷ 2) would be
     the fairer measure for that year. Note this can only explain FY2024: FY2025 and
     FY2026 are full post-merger years and are still about 9%, which points back to (1).
- **Impact:** HDFC's `roe` and `pb_ratio` (P/B = P/E × ROE) may be understated.
- **Next step:** compare stored equity and net income with the annual reports, and
  compute average-equity ROE for FY2024. Don't adjust the formulas to make it look right.

### TCS P/E drops from 26.9 (FY2025) to 17.3 (FY2026)

- **Caveat code:** `tcs_fy2026_price_unverified`, attached automatically to matching tool results
  (`agents/tools/caveats.py`).
- **Evidence:** EPS barely changed (134.19 → 136.01), but the 31 March close fell
  from ₹3,606 to ₹2,359. The implied share count is unchanged (3.62 bn), so it isn't
  a share-basis problem.
- **Impact:** the ratio is calculated correctly from the stored price; the question
  is whether the price is right.
- **Next step:** confirm the price against a second source before an agent quotes it.

### Nestle India FY2026 annual statements are mostly empty on Yahoo

- **Evidence (Yahoo, checked 2026-12-01):** NESTLEIND.NS's annual columns are
  2021-12-31, 2022-12-31, 2025-03-31 and 2026-03-31: there are no 2023 or 2024
  columns, and the year-end moves from 31 December to 31 March (`lastFiscalYearEnd`
  is 2026-03-31). The 2026-03-31 column is sparsely filled: 33 of 51 income-statement
  lines, 34 of 79 balance-sheet lines and 9 of 46 cash-flow lines, against nearly all
  of them in earlier years. Of the fields we store, only EBIT is present; revenue,
  net income, EPS, total debt, equity, total assets and current liabilities are absent.
- **Impact:** the stored FY2026 row has EBIT only, so the financial summary shows its
  other figures as "not reported by the data source" and all its ratios as missing
  inputs. It's still the latest annual period, so it's what a one-period request
  returns. The 2025-03-31 row is complete.
- **Not known:** why Yahoo's FY2026 is incomplete. Not assumed to be caused by the
  year-end change; it may simply not be filled in yet.
- **Next step:** compare with Nestle India's FY2026 annual report, and re-check after
  the next ingest. Whether to store a period this incomplete is an open decision
  (today only periods with no stored field at all are skipped, with a warning).

---

## Handled

### EPS restated on inconsistent share bases (HDFC Bank FY2023, FY2024)

- Basic and diluted EPS differ by about 2× in opposite directions in consecutive
  years (FY2023: 44.51 vs 88.68; FY2024: 88.66 vs 44.16), consistent with a 1:1
  bonus issue restated in some figures only.
- **Handling:** `validate_financials()` rule `eps_mismatch` nulls both EPS values for
  those periods; raw values are kept in its rejections, and the stored row records
  `validation_notes = {"eps": "eps_mismatch"}`. P/E and P/B are then NULL.
- **Update (2026-11-30): corrected upstream.** Yahoo now reports FY2023 44.51 vs
  44.34 and FY2024 44.33 vs 44.16, so the rule no longer fires. The next ingest
  replaced the NULLs with the corrected EPS and cleared the notes. The rule stays:
  the same pattern can appear for another stock or another year.

### Infosys reports its financial statements in US dollars

- **Caveat code:** `non_inr_reporting`, attached automatically to the financial summary
  of any stock whose statements aren't in INR (`agents/tools/financials.py`).
- **Evidence (found by an agent run, 2026-12-01):** `t.info["financialCurrency"]` is
  `USD` for INFY.NS, while `t.info["currency"]` (the trading currency) is `INR`. The
  stored FY2026 revenue was 20.16 bn, about Infosys's revenue in USD, and was shown as
  "₹2,016 crore"; EPS 0.80 was shown as ₹0.80, giving a P/E of 1,563. The other 19
  stocks report in INR.
- **Which numbers are wrong:** every money figure and EPS (wrong unit), and P/E and P/B
  (a rupee price over dollar earnings). ROE, ROCE and D/E are **correct**: both sides
  of each ratio are in dollars, so the currency cancels.
- **Handling:** ingestion stores `stocks.financial_currency`. `financial_data` keeps the
  amounts as reported, in that currency. `compute_ratios()` nulls P/E and P/B with
  ratio note `non_inr_reporting`; the financial summary withholds every money figure
  and EPS with a reason, and keeps ROE, ROCE and D/E. An unknown currency is treated
  like a foreign one (the safe side, as with an unknown sector).
- **Future fix:** currency conversion, under Planned improvements.

### Banks don't report EBIT or current liabilities

- **Caveat code:** `financial_sector_fields`, attached automatically to matching tool results
  (`agents/tools/caveats.py`).
- `ebit` and `current_liabilities` are absent for HDFC Bank, in every period.
- **Handling:** `fetch_financials()` turns missing labels into NaN; the columns are
  nullable. D/E and ROCE are meaningless for lenders, so `compute_ratios()` skips
  them for `FINANCIAL_SECTORS`, and also when the sector is unknown.

### Quarterly statements are sparse and have gaps

- TCS's quarterly income statement skips 2025-09-30. HDFC's quarterly income
  statement has only 2 quarters; the balance sheet adds 2 more, so those rows have
  income fields NULL. Some periods are entirely empty (e.g. TCS balance sheet 2022-03-31).
- **Handling:** income and balance sheet are outer-joined on date; all-NaN periods
  are skipped, with a warning in the log. Ratios are calculated for annual periods only.

### "Total Debt" includes lease obligations

- **Caveat code:** `leases_in_total_debt`, attached automatically to matching tool results
  (`agents/tools/caveats.py`).
- TCS has essentially no borrowings, but its D/E is about 0.1: yfinance's
  "Total Debt" counts lease liabilities.
- **Handling:** none needed; read TCS-like D/E as lease exposure, not borrowing.

### Adjusted prices change after every dividend

- `adjusted_close` is back-adjusted by Yahoo, so past values change whenever a
  dividend is paid (e.g. TCS before the 2026-10-14 ex-date: about 0.5% lower).
- `close` is **not** dividend-adjusted but **is** split/bonus-adjusted.
- **Handling:** `store_prices()` upserts with `DO UPDATE`, so re-fetching refreshes
  history. P/E uses `close`, never `adjusted_close`.

### An intraday run stores an incomplete day

- During market hours (9:15–15:30 IST), yfinance returns today with close = the
  current price. It passes validation because it's internally consistent.
- **Handling:** the `DO UPDATE` upsert overwrites it with final values on the next run.

### P/E is NULL when the share count changed

- P/E is only calculated if a period's implied share count (net income ÷ EPS) is
  within 10% of the most recent period's. This catches stale-basis EPS, but a real
  share issue (such as a merger) also fails it.
- **Handling:** deliberate. An unknown P/E is better than one that's off by 2×.
  The precise fix would be storing split and bonus history from `t.splits`.

### P/B is NULL in loss-making years

- P/B is derived as P/E × ROE (no share count needed), so it's NULL whenever P/E
  is, including when EPS ≤ 0. A loss-making company with positive book value does
  have a real P/B; this method can't produce it.
- **Handling:** accepted limitation, documented in `ratios.py`.

### Unknown or delisted tickers don't raise

- yfinance logs "possibly delisted; no price data found" and returns an empty
  DataFrame.
- **Handling:** `fetch_prices()` raises `NoDataError` on an empty result; symbols
  outside the universe raise `UnknownTickerError` before any network call.

### `t.info` is slow and sometimes fails

- **Handling:** `fetch_stock_info()` degrades: sector and industry become `None`,
  and `upsert_stock()` keeps the stored values via `COALESCE`. The stock name always
  comes from our universe list, so it never changes with Yahoo's availability.

### Sequence ids skip ahead

- Postgres takes a sequence value for every row an upsert tries to insert, even
  when it ends as an update (e.g. HDFC Bank's stock id is 10, not 2).
- **Handling:** harmless at this scale. Never assume ids are consecutive.

### Rate limits are invisible to some yfinance calls

- On yfinance 1.3.0, `Ticker.history()` and `Ticker.info` raise `YFRateLimitError`,
  but `yf.download()` and the statement properties (`financials`, `balance_sheet`, …)
  catch it internally and return an empty frame, which would look like "no data".
- **Handling:** `fetch_stock_info()` re-raises the rate limit instead of degrading,
  and `pipeline._with_retry()` retries with exponential backoff, then stops the run.
- **Design change (Step 9): `fetch_prices()` calls `yf.Ticker(symbol).history()`,
  not `yf.download()`.** The Step 1 exploration used `download()`; it was switched
  so rate limits propagate. Verified on 5 years of TCS: same 1,237 dates and
  identical values in every column, and an unknown ticker still returns an empty
  frame. Differences: `history()` already returns flat columns (no
  `multi_level_index` flag needed), and its index is timezone-aware (Asia/Kolkata)
  rather than naive; `.date` gives the same exchange dates either way.
- **Remaining gap:** a rate limit hit *only* during `fetch_financials()` shows up as
  `NoDataError("no financial statements")` for that ticker. In practice the info and
  price calls run first for every ticker, so a real rate limit surfaces there.

---

## Planned improvements

### Convert non-INR statements to rupees

- Today a non-INR company's money figures, EPS, P/E and P/B are withheld (see Infosys
  above).
- **Plan:** convert at the right rate for each figure: income-statement and cash-flow
  amounts (revenue, net income, EBIT, EPS) at the **average** rate over the period;
  balance-sheet amounts (debt, equity, assets, liabilities) at the **period-end** rate.
  Needs a source of historical USD/INR rates, stored per period.
- Then P/E and P/B can use the converted EPS. Not worth it yet for one stock in 20.

### Incremental daily fetch plus weekly full refresh

- Today every run re-downloads 5 years of prices to pick up one new day, and each
  re-run spends about 1,237 sequence ids per ticker on conflicting inserts.
- **Plan:** a daily run fetches from the last stored date minus a few days' buffer
  (to correct an intraday row); a weekly run re-fetches full history to pick up
  dividend back-adjustments to `adjusted_close`.
