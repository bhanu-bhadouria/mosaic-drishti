"""statement_basis: the one check for statements that can't be shown as ₹ Ind AS figures."""

import re
from pathlib import Path

import pytest

from agents.tools import statement_basis as sb
from agents.tools.statement_basis import SHOW_ALL, OverrideText, statement_basis
from data.universe import (
    NIFTY_50,
    STATEMENT_BASIS_OVERRIDES,
    StatementBasisOverride,
)

DOCS = Path(__file__).resolve().parents[2] / "docs" / "data_known_issues.md"

OTHER_GAAP = StatementBasisOverride(
    code="other_gaap",
    reason="test",
    known_issue="docs/data_known_issues.md#x",
)


@pytest.fixture
def other_gaap_text(monkeypatch):
    monkeypatch.setitem(
        sb.OVERRIDE_TEXT,
        "other_gaap",
        OverrideText(reason="Not shown: other GAAP.", caveat="Other GAAP figures."),
    )


def test_rupee_statements_show_everything():
    assert statement_basis("TCS.NS", "INR", overrides={}) == SHOW_ALL


@pytest.mark.parametrize("currency", ["USD", None])
def test_another_or_unknown_currency_withholds_figures_but_not_ratios(currency):
    basis = statement_basis("INFY.NS", currency, overrides={})
    assert basis.reason.startswith("Not shown")
    assert basis.caveat.code == "non_inr_reporting"
    assert basis.withhold_ratios is False  # the currency cancels in ROE, ROCE, D/E


def test_an_override_withholds_figures_and_ratios(other_gaap_text):
    basis = statement_basis("X.NS", "INR", overrides={"X.NS": OTHER_GAAP})
    assert basis.reason == "Not shown: other GAAP."
    assert (basis.caveat.code, basis.caveat.message) == (
        "other_gaap",
        "Other GAAP figures.",
    )
    assert basis.withhold_ratios is True


def test_an_override_wins_over_the_currency_check(other_gaap_text):
    basis = statement_basis("X.NS", "USD", overrides={"X.NS": OTHER_GAAP})
    assert basis.caveat.code == "other_gaap" and basis.withhold_ratios


def test_every_override_is_in_the_universe_has_text_and_is_documented():
    text = DOCS.read_text()
    for symbol, override in STATEMENT_BASIS_OVERRIDES.items():
        assert symbol in NIFTY_50
        assert override.code in sb.OVERRIDE_TEXT, override.code
        assert f"`{override.code}`" in text, override.code
        assert override.known_issue.startswith("docs/data_known_issues.md#")
        anchor = override.known_issue.split("#", 1)[1]
        assert anchor in _anchors(text), anchor


def _anchors(markdown: str) -> set[str]:
    """GitHub's heading anchors: lower case, punctuation dropped, spaces to hyphens."""
    return {
        re.sub(r"[^\w\- ]", "", line.lstrip("#").strip().lower()).replace(" ", "-")
        for line in markdown.splitlines()
        if line.startswith("#")
    }
