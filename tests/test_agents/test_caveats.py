"""The caveats registry: the right known issues for each stock, sector, field and period."""

from datetime import date
from pathlib import Path

import pytest

from agents.tools.caveats import KNOWN_ISSUES, caveats_for
from agents.tools.financials import _RATIOS, _RAW
from agents.tools.profile import PROFILE_FIELDS

ANNUAL_FIELDS = [*_RAW, *_RATIOS]
FY23, FY24, FY25, FY26 = (date(y, 3, 31) for y in (2023, 2024, 2025, 2026))
BANK, TECH = "Financial Services", "Technology"
DOC = Path(__file__).resolve().parents[2] / "docs" / "data_known_issues.md"


def codes(*args, **kwargs) -> list[str]:
    return [c.code for c in caveats_for(*args, **kwargs)]


def test_hdfc_after_the_merger():
    assert codes("HDFCBANK.NS", BANK, ANNUAL_FIELDS, [FY26, FY25]) == [
        "hdfc_equity_unverified",
        "financial_sector_fields",
    ]  # and not leases_in_total_debt: that's for non-financial stocks


def test_hdfc_before_the_merger_gets_no_merger_caveat():
    assert codes("HDFCBANK.NS", BANK, ANNUAL_FIELDS, [FY23]) == [
        "financial_sector_fields"
    ]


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
