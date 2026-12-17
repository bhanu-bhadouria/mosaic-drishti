# Plausibility flags, December 2026: evidence

Figures produced with an AI research tool. Verified by Bhanu on 2026-12-17 against
official consolidated statements:

- ITC FY25 and FY26 total debt and total assets: ITC Report and Accounts 2026, consolidated
  balance sheet p. 226, Notes 16-17 pp. 266-267
  (https://itcportal.com/content/dam/itc-corporate/investors/annual-report-2026/itc-r-and-a-consolidated-fin-statements-2026.pdf)
- Maruti FY24 total debt (Rs 118.6 cr) and total assets: Maruti Suzuki Annual Integrated
  Report 2024-25, consolidated balance sheet p. 392 (comparative column)
  (https://www.marutisuzuki.com/content/dam/arena-eds/corporate/pdf/company-reports/2024-2025/MSIL_IR_2024_25_HR.pdf)

Not verified: Maruti FY23 values; all Bharti Airtel values.

Context: these are the four flags the plausibility check (`data/ingestion/plausibility.py`)
raised on stored data before the debt materiality floor existed. Total debt follows Yahoo
Finance's definition: borrowings + lease liabilities.

## Audit summary

| company | flagged periods | Yahoo value (both years) | AR borrowings, both years (incl./excl. leases) | AR page | equity | verdict |
|---|---|---|---|---|---|---|
| ITC (ITC.NS) | FY25 → FY26 (31 Mar 2025 → 31 Mar 2026) | FY25: ₹284.84 cr<br>FY26: ₹2,399.36 cr<br>(8.42×) | Incl. leases: ₹284.54 cr → ₹2,399.06 cr (8.43×)<br>Excl. leases: ₹91.26 cr → ₹2,186.22 cr (23.96×) | ITC Report & Accounts 2025–26, Balance sheet p. 226; Notes 16-17, pp. 266-267 | FY25: ₹70,397.94 cr<br>FY26: ₹72,873.02 cr | real but immaterial (tiny base) |
| Maruti Suzuki (MARUTI.NS) | FY23 → FY24 (31 Mar 2023 → 31 Mar 2024) | FY23: ₹1,247.60 cr<br>FY24: ₹118.60 cr<br>(0.10×; exact 0.0951×) | Incl. leases: ₹1,247.60 cr → ₹118.60 cr (0.10×)<br>Excl. leases: ₹1,215.80 cr → ₹33.10 cr (0.03×) | Maruti Suzuki Annual Integrated Report 2024-25, consolidated balance sheet p. 392 (comparative column) | FY23: ₹74,600.20 cr<br>FY24: ₹85,636.00 cr | real but immaterial (tiny base) |
| Bharti Airtel (BHARTIARTL.NS) | FY24 → FY25 (Year ended 31 Mar 2024 → 31 Mar 2025) | FY24: ₹7,467.00 cr<br>FY25: ₹33,556.10 cr<br>(4.49×; exact 4.4939×) | Net profit (Owners of Parent): ₹7,467.00 cr → ₹33,556.10 cr (4.49×)<br>Before exceptional items: ₹26,457.30 cr (FY25) | Airtel Integrated Report 2024–25, Consolidated Financial Statements section p. 384+ | FY24: ₹1,05,563.90 cr<br>FY25: ₹1,53,467.70 cr | real change (driven by one-off Indus Towers fair-value gain) |

## Line-by-line verification

### 1. ITC Limited (FY25 → FY26)

- Why 8.42× appeared earlier: it was not a coincidence. 2,399.36 / 284.84 = 8.4235× is the
  exact FY25 → FY26 consolidated change. [1]
- AR component breakdown (consolidated, ₹ crore):
  - 31 Mar 2025: Non-current borrowings ₹0.00 + Current borrowings ₹91.26 + Lease
    liabilities ₹193.28 = ₹284.54 cr (Yahoo reports ₹284.84 cr; ₹0.30 cr rounding/accrued
    difference).
  - 31 Mar 2026: Non-current borrowings ₹60.00 + Current borrowings ₹2,126.22 + Lease
    liabilities ₹212.84 = ₹2,399.06 cr (Yahoo reports ₹2,399.36 cr). [2], [1]
- Materiality check: even after the FY26 jump, total debt is 3.29% of equity
  (₹72,873.02 cr) and 2.56% of total assets (₹93,792.38 cr), while FY25 debt was just
  0.32% of total assets (₹88,090.68 cr). [2]

### 2. Maruti Suzuki India Limited (FY23 → FY24)

- AR component breakdown (consolidated, converted from ₹ million to ₹ crore):
  - 31 Mar 2023: Non-current borrowings ₹1,215.80 cr (₹12,158 mn) + Current borrowings
    ₹0.00 + Non-current lease liabilities ₹25.00 cr (₹250 mn) + Current lease liabilities
    ₹6.80 cr (₹68 mn) = ₹1,247.60 cr (matches Yahoo's ₹1,247.60 cr to the decimal).
  - 31 Mar 2024: Non-current borrowings ₹0.00 + Current borrowings ₹33.10 cr (₹331 mn) +
    Non-current lease liabilities ₹67.70 cr (₹677 mn) + Current lease liabilities ₹17.80 cr
    (₹178 mn) = ₹118.60 cr (matches Yahoo's ₹118.60 cr to the decimal). [3], [4]
- Materiality check: total debt dropped from 1.24% of total assets (₹1,00,385.40 cr) in
  FY23 to 0.10% of total assets (₹1,15,350.80 cr) in FY24. [4]

### 3. Bharti Airtel Limited (FY24 → FY25)

- AR component breakdown (consolidated, converted from ₹ million to ₹ crore):
  - Yahoo's Net Income Available to Common Stockholders maps directly to Profit for the
    year attributable to Owners of the Parent: ₹7,467.00 cr (₹74,670 mn) in FY24 →
    ₹33,556.10 cr (₹335,561 mn) in FY25 (4.4939×).
  - Total consolidated PAT (including non-controlling interests) moved from ₹8,558.00 cr
    (₹85,580 mn) to ₹37,481.30 cr (₹374,813 mn) (4.38×). [5], [6]
- Materiality check: unlike ITC and Maruti, this is both real and material (net profit
  expanded from ~7% to ~22% of equity), though it is non-recurring due to the Indus Towers
  consolidation fair-value gain.

## Sources

1. Yahoo Finance, ITC.NS balance sheet: https://finance.yahoo.com/quote/ITC.NS/balance-sheet/
2. ITC Report and Accounts 2026, consolidated financial statements:
   https://itcportal.com/content/dam/itc-corporate/investors/annual-report-2026/itc-r-and-a-consolidated-fin-statements-2026.pdf
3. Maruti Suzuki Annual Integrated Report 2024-25, consolidated balance sheet p. 392
   (comparative column):
   https://www.marutisuzuki.com/content/dam/arena-eds/corporate/pdf/company-reports/2024-2025/MSIL_IR_2024_25_HR.pdf
4. Yahoo Finance, MARUTI.BO balance sheet: https://finance.yahoo.com/quote/MARUTI.BO/balance-sheet/
5. Yahoo Finance, BHARTIARTL.NS financials: https://finance.yahoo.com/quote/BHARTIARTL.NS/financials/
6. Airtel Integrated Report 2024-25, financial statements:
   https://www.airtel.in/airtel-annual-report-2024-25/pdf/30_Airtel_IAR_2024-25_Financial%20Statements.pdf
