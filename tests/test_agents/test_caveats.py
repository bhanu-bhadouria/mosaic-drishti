"""The caveats registry: the right known issues for each stock, sector, field and period."""

from datetime import date
from pathlib import Path

import pytest

from agents.tools.caveats import (
    KNOWN_ISSUES,
    caveats_for,
    FlaggedChange,
    corporate_action_adjusted,
    implausible_change,
)
from agents.tools.financials import _RATIOS, _RAW
from agents.tools.profile import PROFILE_FIELDS

ANNUAL_FIELDS = [*_RAW, *_RATIOS]
FY23, FY24, FY25, FY26 = (date(y, 3, 31) for y in (2023, 2024, 2025, 2026))
BANK, TECH = "Financial Services", "Technology"
DOC = Path(__file__).resolve().parents[2] / "docs" / "data_known_issues.md"


def codes(*args, **kwargs) -> list[str]:
    return [c.code for c in caveats_for(*args, **kwargs)]


@pytest.mark.parametrize("periods", [[FY26, FY25], [FY23]])
def test_a_bank_gets_the_sector_caveat_only(periods):
    # Not leases_in_total_debt: that's for non-financial stocks. HDFC Bank's US
    # GAAP caveat comes from agents/tools/statement_basis.py, not this registry.
    assert codes("HDFCBANK.NS", BANK, ANNUAL_FIELDS, periods) == [
        "financial_sector_fields"
    ]


def test_corporate_action_caveat_names_each_event():
    caveat = corporate_action_adjusted([(date(2025, 8, 26), 2.0), (FY26, 1.5)])
    assert caveat.code == "corporate_action_adjusted"
    assert "26 Aug 2025 (each share became 2); 31 Mar 2026 (each share became 1.5)" in (
        caveat.message
    )


def test_tcs_fy2026():
    assert codes("TCS.NS", TECH, ANNUAL_FIELDS, [FY26, FY25]) == [
        "leases_in_total_debt",
        "tcs_fy2026_price_unverified",
    ]


def test_tcs_without_fy2026_gets_no_price_caveat():
    assert codes("TCS.NS", TECH, ANNUAL_FIELDS, [FY24]) == ["leases_in_total_debt"]


def test_infy_gets_only_the_lease_caveat():
    assert codes("INFY.NS", TECH, ANNUAL_FIELDS, [FY26, FY25]) == [
        "leases_in_total_debt"
    ]


@pytest.mark.parametrize("symbol, sector", [("HDFCBANK.NS", BANK), ("TCS.NS", TECH)])
def test_profile_fields_get_no_field_caveats(symbol, sector):
    assert codes(symbol, sector, PROFILE_FIELDS, []) == []


def test_quarterly_fields_without_ratios_skip_ratio_only_issues():
    # TCS's price caveat concerns only P/E and P/B, which quarterly rows don't have
    assert codes("TCS.NS", TECH, list(_RAW), [FY26]) == ["leases_in_total_debt"]


def test_unknown_sector_matches_no_sector_issue():
    # Can't confirm it's a bank, nor that it isn't
    assert codes("INFY.NS", None, ANNUAL_FIELDS, [FY26]) == []


def test_output_is_deterministic_and_deduplicated():
    first = caveats_for("HDFCBANK.NS", BANK, ANNUAL_FIELDS, [FY26, FY25, FY24])
    again = caveats_for("HDFCBANK.NS", BANK, ANNUAL_FIELDS, [FY24, FY25, FY26])
    assert first == again
    assert len({c.code for c in first}) == len(first)
    doubled = caveats_for(
        "INFY.NS", TECH, ANNUAL_FIELDS, [FY26], issues=KNOWN_ISSUES * 2
    )
    assert [c.code for c in doubled] == ["leases_in_total_debt"]


def test_every_registry_code_is_documented():
    # Add a caveat without documenting it in data_known_issues.md, and this fails
    text = DOC.read_text()
    assert [i.code for i in KNOWN_ISSUES if f"`{i.code}`" not in text] == []


def test_registry_codes_are_unique():
    assert len({i.code for i in KNOWN_ISSUES}) == len(KNOWN_ISSUES)


def test_implausible_change_names_each_flagged_figure():
    caveat = implausible_change(
        [
            FlaggedChange("FY2026", "revenue", "FY2025", "factor", factor=3.1),
            FlaggedChange(
                "FY2026", "stockholders_equity", "FY2025", "factor", factor=0.3
            ),
        ]
    )
    assert caveat.code == "implausible_change"
    assert "revenue for FY2026 is 3.1x the FY2025 figure" in caveat.message
    assert "shareholders' equity for FY2026 is 0.3x the FY2025 figure" in caveat.message
    assert f"`{caveat.code}`" in DOC.read_text()


@pytest.mark.parametrize(
    ("now_negative", "text"),
    [
        (
            True,
            "shareholders' equity for FY2026 turned negative (it was positive in FY2025)",
        ),
        (
            False,
            "shareholders' equity for FY2026 turned positive (it was negative in FY2025)",
        ),
    ],
)
def test_implausible_change_describes_an_equity_sign_change(now_negative, text):
    change = FlaggedChange(
        "FY2026",
        "stockholders_equity",
        "FY2025",
        "equity_sign_change",
        now_negative=now_negative,
    )
    caveat = implausible_change([change])
    assert text in caveat.message
    assert "equity changing sign" in caveat.message


MAR26 = date(2026, 3, 31)


def debt(label, factor, end=MAR26, field="total_debt", kind="factor"):
    return FlaggedChange(
        label, field, "a year earlier", kind, factor=factor, period_end=end
    )


def test_the_same_field_and_end_date_merge_into_one_entry():
    # ITC: the annual FY2026 and quarterly Q4 FY2026 debt are the same balance sheet
    message = implausible_change(
        [debt("FY2026", 8.42), debt("Q4 FY2026", 8.42)]
    ).message
    assert (
        "total debt for FY2026 and Q4 FY2026 (both ending 31 Mar 2026) is 8.42x "
        "the figure a year earlier" in message
    )
    assert message.count("total debt") == 1


def test_merged_entries_with_different_factors_show_both():
    message = implausible_change(
        [
            debt("FY2026", 4.5, field="net_income"),
            debt("Q4 FY2026", 3.2, field="net_income"),
        ]
    ).message
    assert (
        "net income for FY2026 is 4.5x and for Q4 FY2026 is 3.2x the figure a year "
        "earlier (both ending 31 Mar 2026)" in message
    )


def test_a_different_field_date_or_kind_is_not_merged():
    changes = [
        debt("FY2026", 8.42),
        debt("FY2026", 3.5, field="revenue"),  # another field
        debt("FY2025", 5.0, end=date(2025, 3, 31)),  # another date
    ]
    message = implausible_change(changes).message
    assert message.count("; ") == 2  # three entries
    assert "for FY2026 and" not in message
