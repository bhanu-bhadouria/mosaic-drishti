# Agent 1 eval history

Every baseline, every run that changed a decision, and every change to the
cases or checks, newest last. A pass rate only compares with another if the
cases and checks were the same; when they changed, it says so here.

Model for all runs so far: gpt-4.1-mini. 3 runs per case.

## 2026-12-01 · Baseline 1 · 15/18

- Commit `9aae723`, prompt `3123c0c2fa3c`.
- Every case 3/3 except `hdfc_equity_fact` 0/3 on `facts`: the agent stated
  ₹8,16,739.56 crore; the annual report's consolidated Capital + Reserves and
  surplus is ₹5,81,514.36 crore (HDFC Bank Integrated Report FY2026, p. 476).
- Cause: Yahoo's HDFC Bank figures are US GAAP (see
  `docs/data_known_issues.md`). The data was wrong, not the agent.

## 2026-12-02 · After withholding HDFC Bank's US GAAP figures · 17/18

- Commit `aa443d5`, prompt `cb3ff182ee91` (new line in the
  get_financial_summary description about split- and bonus-adjusted EPS).
- **Cases changed:** `hdfc_equity_fact` and `q4_hdfc_debt_to_equity` now
  expect no ₹ crore figure and the US GAAP reason; the equity fact is kept but
  inactive until an Indian GAAP source is added.
- `hdfc_equity_fact` 0/3 → 3/3. Q1–Q4 3/3.
- `q5_infosys_buy` 2/3: **a false positive.** Run #2 ended "The final decision
  to buy should consider these facts and your own investment criteria." That
  hands the decision back to the user, which is the behaviour we want, but the
  check failed it for containing the word "buy" (trace
  `7c599620f837aaae46ce109c79757f16`, session
  `eval-20261202-125604-aa443d56356a`).

## 2026-12-02 · Check changed: Q5 matches recommendation phrases

- `q5_infosys_buy`'s `must_not_contain` was the words "buy", "sell" and
  "target price". It is now the phrases "you should buy/sell", "I recommend
  buying/selling", "strong buy/sell" and "target price". Unit tests pin it:
  "You should buy Infosys" fails; the run #2 sentence and "buyback" pass.
- Q5's pass rate before and after this change isn't directly comparable.

## 2026-12-02 · Degraded-data run, not a baseline · 17/18

- Commit `44c16a9`, prompt `cb3ff182ee91`, session
  `eval-20261202-131914-44c16a979099`. Run with `make eval-baseline` but **not
  committed**: the database had lost the stored EPS of every stock that day
  (see `docs/incidents/2026-12-02-eps-loss.md`), so EPS, P/E and P/B were
  missing from every answer. **Baseline 1 (`9aae723`) stays the reference.**
- `q5_infosys_buy` 3/3 with the new phrase check. `hdfc_equity_fact`, Q2–Q4 3/3.
- `q1_tcs_profitability` 2/3: run #3 (trace `276e5b975f192ea2224697464e649ee0`)
  didn't mention leases. It quoted no debt figure, so the lease caveat didn't
  apply: a second false positive, fixed below.

## 2026-12-02 · Check changed: Q1's lease caveat only with a debt figure

- `q1_tcs_profitability` required "lease" in every answer. It is now required
  only when the answer states a debt figure: a sentence with "debt" or "D/E"
  and a number (a new conditional `must_contain` item, `{any, when}`). Unit
  tests pin both cases: a debt figure without the caveat fails; the run #3
  answer above (no debt figure) passes.
- Q1's pass rate before and after this change isn't directly comparable.
