# Data known issues

Known quirks and gaps in the yfinance data, and how ingestion handles each one.
Agents and anyone reading the database should check here before trusting a number
that looks odd. Findings come from `notebooks/exploration/02_yfinance_exploration.ipynb`
(yfinance 1.3.0).

**Status:** *Handled* means the pipeline already copes with it. *Open* means it's
unexplained or unverified, so treat the affected values with care.

---

## Open

### Yahoo stopped returning EPS, and a re-ingest erased the stored EPS

- **Observed (2026-12-02, yfinance 1.3.0, no change in our code):** Kotak Mahindra
  Bank's income statement had no "Basic EPS" or "Diluted EPS" rows for any year; net
  income was still there. On 2026-12-01 we had stored its FY2026 diluted EPS as ₹19.39.
  Checking further the same day: TCS and Reliance had no EPS rows either, annual or
  quarterly, and after that day's re-ingest the stored EPS was empty for every annual
  period of all 20 stocks (a few quarterly periods for ICICI Bank, Infosys and Wipro
  still had one).
- **Cause:** not known. Not assumed to be permanent, or to be a yfinance change.
- **Impact:** that re-ingest replaced the stored EPS with NULL, so EPS shows as "not
  reported by the data source", and P/E and P/B as missing inputs, for every stock.
  The earlier values can't be recovered from our database.
- **Handling since then:** `store_financials()` never replaces a stored number with NULL
  because the source stopped reporting it. It keeps the value, records the date the
  source last reported it in `financial_data.retained_from`, logs a warning, and the
  ingest summary counts these. A changed non-NULL value still updates, and a validation
  NULL (an impossible value) still overwrites. Exception: a per-share value (EPS) last
  reported before a split or bonus issue in `corporate_actions` is nulled with the note
  `dropped_after_corporate_action`, since it's on the old share count and won't be
  restated.
- **Also since then:** `make ingest` snapshots the database first (`make restore`), and
  a mass-change safeguard stops any field that would be nulled or changed for more
  than 25% of the universe in one run. Postmortem:
  `docs/incidents/2026-12-02-eps-loss.md`.
- **Investigated (2026-12-02):** Yahoo's raw income statement for the NSE stocks has no
  EPS under any name: no "Basic EPS", "Diluted EPS" or any per-share or average-share
  line, annual or quarterly. Asking Yahoo's fundamentals-timeseries API directly for
  `annualBasicEPS`, `annualDilutedEPS` and `annualBasicAverageShares` for TCS.NS
  returns those series with no data points, while `annualNetIncome` has 4; for AAPL
  all four have 4. It isn't India-only: SAP.DE, 7203.T and SHEL.L also have no EPS
  rows, while the US-listed ADRs of HDFC Bank, ICICI Bank and Infosys (HDB, IBN,
  INFY) still do. No matching yfinance GitHub issue was found (searched for EPS,
  "Basic EPS", "Diluted EPS" and recent issues since 2026-11-18). yfinance can't fix
  this: the data isn't in Yahoo's response.
- **Next step:** re-check after the next ingest. If EPS comes back, the stored values
  fill in again; if not, decide whether to derive EPS another way.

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

### HDFC Bank's figures are US GAAP, not Indian GAAP

- **Caveat code:** `hdfc_us_gaap_statements`, from the statement-basis override for
  HDFCBANK.NS (`data/universe.py`, `agents/tools/statement_basis.py`).
- **Found by the eval set (2026-12-01):** the agent stated HDFC Bank's FY2026 equity as
  ₹8,16,739.56 crore. The annual report gives ₹5,81,514.36 crore (consolidated Capital +
  Reserves and surplus, HDFC Bank Integrated Report FY2026, Consolidated Balance Sheet,
  p. 476, excluding ESOPs outstanding and minority interest).
- **Cause:** Yahoo's statement figures for HDFC Bank are the **US GAAP** figures from
  its SEC Form 20-F (HDFC Bank has US-listed ADRs), not the Indian GAAP figures in its
  annual report. They match the 20-F's XBRL data exactly, to the paisa, for FY2023–FY2025:

  | ₹ crore | FY2023 | FY2024 | FY2025 |
  |---|---|---|---|
  | Stockholders' equity | 2,91,220.07 | 6,94,732.74 | 7,67,689.14 |
  | Minority interest | 563.72 | 93,885.54 | 94,599.96 |
  | Net income | 49,544.69 | 62,265.66 | 67,350.83 |
  | Long-term debt | | 6,64,877.20 | 5,86,616.32 |
  | Short-term borrowings | | 1,31,373.71 | 1,30,601.31 |

  Diluted EPS also matches, after the bonus adjustment (FY2025: ₹89.63 in the 20-F,
  ₹44.82 on Yahoo). The FY2026 20-F wasn't in the SEC's XBRL data yet (checked
  2026-12-01), so FY2026 couldn't be compared directly.
- **Why it differs:** US GAAP treated the July 2023 merger with HDFC Ltd as an
  acquisition: ₹1,62,951 crore of goodwill (20-F, from FY2024), and the new shares
  booked at market value. That is the 2.4× jump in equity after the merger. Minority
  interest is on its own line (₹99,330 crore on Yahoo for FY2026, against ₹22,385 crore
  in the annual report), so the earlier guess that equity "may include minority
  interests" was wrong.
- **The quarterly rows mix the two bases:** June 2025 equity is ₹5,42,634 crore, which
  looks like Indian GAAP; September 2025 is ₹7,90,362 crore and March 2026
  ₹8,16,740 crore, which look like US GAAP. The jump looks like growth but is an
  accounting change.
- **Impact:** the figures aren't wrong on their own basis, but they aren't comparable
  with the other banks' Indian GAAP figures or with HDFC Bank's own annual report.
- **Handling:** the financial summary withholds every HDFC Bank statement figure (money
  and EPS) and every ratio (ROE, ROCE, D/E, P/E, P/B), each with a reason, plus the
  caveat. Prices and returns come from the market and are still shown. The stored data
  is unchanged.
- **Still open: the FY2026 debt gap.** Yahoo's FY2026 borrowings excluding leases are
  ₹6,46,908.24 crore (long-term ₹5,11,943.40 + short-term ₹1,34,964.84); the annual
  report's consolidated Borrowings are ₹5,88,484.55 crore, 9.9% lower. Probably the same
  US GAAP basis (FY2025's debt matched the 20-F exactly), but not confirmed until the
  FY2026 20-F data is available.
- **Future fix:** Indian GAAP figures from exchange filings, under Planned improvements.
- **The other four banks** (ICICI, SBI, Kotak, Axis) show no sign of this: ICICI and SBI
  have a revaluation reserve line, which US GAAP doesn't allow, and none has a treasury
  stock line. Their figures haven't yet been checked against their annual reports.

### Bonus issues and splits restate EPS and prices

- **Caveat code:** `corporate_action_adjusted`, attached to the financial summary when
  a bonus issue or split falls on or after the start of the oldest returned period
  (`agents/tools/financials.py`). Later ones count too, because they restate every
  earlier figure.
- **Evidence:** HDFC Bank's paid-up capital doubled from ₹765.22 crore (FY2025) to
  ₹1,539.34 crore (FY2026) with the face value still ₹1, so it was a **1:1 bonus issue**,
  not a split (a split leaves paid-up capital unchanged and cuts the face value). Yahoo
  records it as a 2-for-1 split on 26 Aug 2025: it doesn't distinguish the two. Kotak
  Mahindra Bank had a 5-for-1 split on 14 Jan 2026 (face value ₹5 to ₹1, paid-up
  capital unchanged).
- **How the figures behave:** Yahoo restates every earlier EPS, annual and quarterly,
  to today's share count (HDFC Bank FY2025: ₹44.82, half the ₹89.63 first reported), and
  back-adjusts prices the same way (about ₹980 before 26 Aug 2025, when the market
  traded near ₹1,960). EPS and price are on the same basis, so P/E is unaffected.
- **Handling:** ingestion stores each event's date and ratio (new shares per old share)
  in `corporate_actions`, from the "Stock Splits" column of the price history it already
  fetches. Nothing is recalculated from them; the caveat and the tool description say
  that per-share figures are restated.

### Year-on-year changes of more than 3x are flagged

- **Caveat code:** `implausible_change`, attached to the financial summary when a
  returned period has a flagged figure (`agents/tools/financials.py`). Not attached when
  the statement basis withholds the figures (HDFC Bank), since they aren't shown.
  Flags with the same field, kind and period end are merged into one entry, including
  one from the other period type: ITC's debt is flagged in both the annual FY2026 and
  the quarterly Q4 FY2026 balance sheet (both 31 Mar 2026), and the caveat says so once.
- **Rule:** during ingest, each stored period's revenue, net income, total assets, total
  debt and equity is compared with the same-type period a year earlier (annual with
  annual, a quarter with the same quarter). More than 3x, or under 1/3, is flagged
  (`INGEST_PLAUSIBILITY_MAX_FACTOR`, `data/ingestion/plausibility.py`). Skipped: a missing
  or zero value, no period a year earlier, or a sign flip (a loss turning into a profit
  has no meaningful multiple).
- **Debt materiality floor:** a debt change isn't flagged when debt is under
  `INGEST_DEBT_MATERIALITY` (5%) of total assets in both years, each year against its own
  total assets. ITC (0.32% -> 2.56% of assets, 8.42x) and Maruti (1.24% -> 0.10%, 0.10x)
  were flagged without it; both were checked against the annual reports
  ([evidence](evidence/2026-12-plausibility-flags.md)). One year at or above 5% is enough
  to flag: 0.5% -> 40% of assets is flagged, and so is 10% -> 3% (debt 10 of assets 100
  -> 30 of 1000). With either year's total assets missing, the 3x rule applies as normal.
  5% is a judgement call, not a measured value.
- **Equity sign change:** the one sign flip that is flagged, as its own kind: equity
  turning negative, or negative equity turning positive. Net income changing sign is an
  ordinary loss year, but equity changing sign means accumulated losses wiped out the
  shareholders' capital (or a recapitalisation): rare for these companies, and also what
  a sign error in the data looks like. The caveat says "turned negative" or "turned
  positive" instead of a multiple.
- **Why flag, not block:** a change that size is more often a data error (unit slip,
  restatement, change of accounting basis) than a real one, but real ones happen (an
  acquisition, a one-off gain). The figure is written; the flag is logged, listed in the
  ingest summary, and stored in `financial_data.plausibility_flags`, recomputed on every
  ingest so a corrected figure clears it.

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
  and EPS with a reason, and keeps ROE, ROCE and D/E. The same statement-basis check
  (`agents/tools/statement_basis.py`) handles HDFC Bank's US GAAP figures. An unknown currency is treated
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
  Split and bonus history is now stored (`corporate_actions`, see above), but this
  check doesn't use it yet.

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

### Indian GAAP figures for HDFC Bank from exchange filings (Phase 9)

- Today every HDFC Bank statement figure and ratio is withheld, because Yahoo has its
  US GAAP figures (see above).
- **Plan:** take HDFC Bank's Indian GAAP statements from its NSE/BSE results filings,
  then remove its statement-basis override. The eval case `hdfc_equity_fact` keeps the
  annual report's ₹5,81,514.36 crore as an inactive fact, to be switched back on then.
- The same source would let the other banks' figures be checked against their filings.

### Incremental daily fetch plus weekly full refresh

- Today every run re-downloads 5 years of prices to pick up one new day, and each
  re-run spends about 1,237 sequence ids per ticker on conflicting inserts.
- **Plan:** a daily run fetches from the last stored date minus a few days' buffer
  (to correct an intraday row); a weekly run re-fetches full history to pick up
  dividend back-adjustments to `adjusted_close`.
