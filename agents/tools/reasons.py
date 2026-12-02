"""
Plain-English text for the reason codes stored by ingestion (data/ingestion/reason_codes.py).

The database stores codes; this is the only place they become sentences, written
for an end user. A test checks every code has text, so the two files can't drift.
"""

from data.ingestion import reason_codes as rc

# A NULL raw field with no validation note: the source didn't report it
NOT_REPORTED = "Not reported by the data source."

REASON_TEXT = {
    # Validation: the source reported an impossible value, so it was removed
    rc.EPS_MISMATCH: (
        "Not shown: the reported basic and diluted EPS disagree far beyond rounding, "
        "so this period's EPS can't be trusted."
    ),
    rc.NEGATIVE_REVENUE: "Not shown: the source reported negative revenue, which is impossible.",
    rc.NON_POSITIVE_ASSETS: (
        "Not shown: the source reported zero or negative total assets, which is impossible."
    ),
    rc.NEGATIVE_DEBT: "Not shown: the source reported negative total debt, which is impossible.",
    rc.EQUITY_EXCEEDS_ASSETS: (
        "Not shown: the source reported shareholders' equity larger than total assets, "
        "which is impossible."
    ),
    rc.DROPPED_AFTER_CORPORATE_ACTION: (
        "Not shown: dropped by the data source after a corporate action (a split or "
        "bonus issue), and the stored figure was never restated for it."
    ),
    # Ratios: why a ratio wasn't calculated
    rc.NON_INR_REPORTING: (
        "Not calculated: the company's financial statements aren't reported in rupees "
        "(see caveats), so they can't be compared with its rupee share price."
    ),
    rc.FINANCIAL_SECTOR: (
        "Not calculated for financial-sector companies: for a bank or lender, borrowing "
        "is its raw material, so D/E and ROCE aren't meaningful."
    ),
    rc.SECTOR_UNKNOWN: (
        "Not calculated because the company's sector is unknown; D/E and ROCE are "
        "skipped in case it is a bank or lender."
    ),
    rc.MISSING_INPUT: "Not calculated: a figure it needs is missing for this period.",
    rc.NON_POSITIVE_EQUITY: (
        "Not calculated: shareholders' equity is zero or negative, so the ratio is meaningless."
    ),
    rc.NON_POSITIVE_CAPITAL_EMPLOYED: (
        "Not calculated: capital employed (total assets minus current liabilities) is "
        "zero or negative, so the ratio is meaningless."
    ),
    rc.LOSS_YEAR: (
        "Not calculated: the company made a loss this period (EPS zero or negative), "
        "so price-to-earnings is undefined."
    ),
    rc.NO_PRICE_NEAR_PERIOD_END: (
        "Not calculated: no closing price was found within a week of the period end."
    ),
    rc.SHARE_BASIS_MISMATCH: (
        "Not shown: this year's EPS appears to use a different share count than recent "
        "years (for example, before a bonus issue or merger), so price multiples would mislead."
    ),
}


def not_in_rupees(currency: str | None) -> str:
    """Why a money figure or EPS is withheld for a stock that doesn't report in INR."""
    if currency:
        return f"Not shown: reported in {currency}, not ₹; currency conversion isn't supported yet."
    return "Not shown: the reporting currency is unknown, so it can't be given in ₹."


# A NULL ratio without a stored note: rows ingested before notes existed
NOT_RECORDED = (
    "Not calculated; the reason wasn't recorded. Re-running ingestion will record it."
)
