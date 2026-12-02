"""
Why a stored value is NULL: stable codes, recorded at the moment the NULL is made.

Only the code that nulls a value knows for certain why, so the reason is written
in the same place, at the same time:
- financial_data.validation_notes: written by store_financials, from
  validate_financials. Maps a raw field to the rule that nulled it,
  e.g. {"eps": "eps_mismatch"}.
- financial_data.ratio_notes: written by update_ratios, from compute_ratios. Maps
  each NULL ratio to one code, e.g. {"debt_to_equity": "financial_sector"}.

The database stores codes, not prose; the tool layer turns them into text.

Convention the tools rely on: a NULL raw field with no note means "not reported
by the data source". That's the only honest thing to say about it; never guess
a more specific reason.
"""

# ── Validation: a raw field was reported but impossible, so it was nulled ─────
EPS_MISMATCH = "eps_mismatch"
NEGATIVE_REVENUE = "negative_revenue"
NON_POSITIVE_ASSETS = "non_positive_assets"
NEGATIVE_DEBT = "negative_debt"
EQUITY_EXCEEDS_ASSETS = "equity_exceeds_assets"

# ── Storage: a stored value the source has stopped reporting ───────────────────
# Normally the stored value is kept (store_financials never replaces a number
# with NULL). But a per-share value fetched before a split or bonus issue is on
# the old share count, and the source can't restate it any more, so it's nulled.
DROPPED_AFTER_CORPORATE_ACTION = "dropped_after_corporate_action"

# ── Ratios: why a ratio wasn't calculated ─────────────────────────────────────
# Statements not in INR (or currency unknown): a rupee price over a foreign-currency
# EPS is meaningless, so P/E and P/B are NULL. ROE, ROCE and D/E are unaffected:
# both sides of each are in the same currency, so it cancels.
NON_INR_REPORTING = "non_inr_reporting"
FINANCIAL_SECTOR = "financial_sector"  # D/E and ROCE are meaningless for lenders
SECTOR_UNKNOWN = "sector_unknown"  # treated like financial, to be safe
MISSING_INPUT = "missing_input"  # a raw value the formula needs is NULL
NON_POSITIVE_EQUITY = "non_positive_equity"
NON_POSITIVE_CAPITAL_EMPLOYED = "non_positive_capital_employed"
LOSS_YEAR = "loss_year"  # EPS <= 0, so P/E (and P/B) are undefined
NO_PRICE_NEAR_PERIOD_END = "no_price_near_period_end"
SHARE_BASIS_MISMATCH = "share_basis_mismatch"  # EPS on a different share count

# When several reasons apply to one NULL ratio, the first in this order is
# recorded. E.g. a bank's NULL D/E reports financial_sector, not missing_input:
# the sector rule would make it NULL even if every input were present.
RATIO_REASON_PRIORITY = (
    NON_INR_REPORTING,
    FINANCIAL_SECTOR,
    SECTOR_UNKNOWN,
    MISSING_INPUT,
    NON_POSITIVE_EQUITY,
    NON_POSITIVE_CAPITAL_EMPLOYED,
    LOSS_YEAR,
    NO_PRICE_NEAR_PERIOD_END,
    SHARE_BASIS_MISMATCH,
)
