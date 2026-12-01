"""resolve_symbol: forgiving input, never a guess, never an exception."""

import pytest

from agents.tools.schemas import ToolError
from agents.tools.symbols import SymbolMatch, require_symbol, resolve_symbol
from data.universe import ALIASES, NIFTY_50


@pytest.mark.parametrize(
    "query, symbol, matched_by",
    [
        ("TCS.NS", "TCS.NS", "symbol"),
        ("tcs.ns", "TCS.NS", "symbol"),
        (" TCS.NS ", "TCS.NS", "symbol"),
        ("tcs", "TCS.NS", "symbol"),
        ("HUL", "HINDUNILVR.NS", "alias"),
        ("l&t", "LT.NS", "alias"),
        ("tata consultancy", "TCS.NS", "name"),
        ("Sun Pharma", "SUNPHARMA.NS", "name"),
    ],
)
def test_matches(query, symbol, matched_by):
    result = resolve_symbol(query)
    assert isinstance(result, SymbolMatch)
    assert (result.symbol, result.matched_by) == (symbol, matched_by)
    assert result.name == NIFTY_50[symbol]
    assert result.as_of is None  # no stored data was read


def test_ambiguous_word_lists_every_candidate():
    result = resolve_symbol("bank")
    banks = {"HDFCBANK.NS", "ICICIBANK.NS", "SBIN.NS", "KOTAKBANK.NS", "AXISBANK.NS"}
    assert isinstance(result, ToolError)
    assert result.error == "ambiguous_symbol"
    assert {s.split(" ")[0] for s in result.suggestions} == banks
    assert "HDFCBANK.NS (HDFC Bank)" in result.suggestions  # names help the LLM ask


def test_misspelling_suggests_close_matches():
    result = resolve_symbol("TSC")
    assert isinstance(result, ToolError)
    assert result.error == "unknown_symbol"
    assert "TCS.NS (Tata Consultancy Services)" in result.suggestions


def test_nonsense_is_unknown_with_no_suggestions():
    result = resolve_symbol("zzzzqqq")
    assert (result.error, result.suggestions) == ("unknown_symbol", [])


@pytest.mark.parametrize("query", ["", "   ", None])
def test_empty_input_is_invalid(query):
    result = resolve_symbol(query)
    assert isinstance(result, ToolError)
    assert result.error == "invalid_input"


def test_aliases_only_point_into_the_universe():
    assert set(ALIASES.values()) <= set(NIFTY_50)
    assert all(alias == alias.upper() for alias in ALIASES)


# ── require_symbol: data tools accept symbols only ───────────────────────────


@pytest.mark.parametrize("query", ["TCS.NS", "tcs.ns", " TCS.NS ", "tcs"])
def testrequire_symbol_accepts_any_form_of_a_symbol(query):
    assert require_symbol(query) == "TCS.NS"


@pytest.mark.parametrize("query", ["tata consultancy", "HUL"])
def testrequire_symbol_sends_names_and_aliases_to_resolve_symbol(query):
    result = require_symbol(query)
    assert isinstance(result, ToolError)
    assert result.error == "invalid_input"
    assert "resolve_symbol" in result.message
    # No hidden guess: the LLM must resolve the name and report what it matched
    assert result.suggestions == []


def testrequire_symbol_passes_through_resolve_symbol_errors():
    result = require_symbol("TSC")
    assert result.error == "unknown_symbol"
    assert "TCS.NS (Tata Consultancy Services)" in result.suggestions


# ── Business groups: never resolved to one company ────────────────────────────


@pytest.mark.parametrize(
    "query, covered",
    [
        ("Tata", "TCS.NS (Tata Consultancy Services)"),
        ("bajaj", "BAJFINANCE.NS (Bajaj Finance)"),
    ],
)
def test_group_name_is_ambiguous_even_with_one_match(query, covered):
    result = resolve_symbol(query)
    assert isinstance(result, ToolError)
    assert result.error == "ambiguous_symbol"
    assert result.suggestions == [covered]
    assert f"only {covered} is in the research universe" in result.message


def test_group_with_no_covered_company_is_unknown():
    result = resolve_symbol("Adani")
    assert result.error == "unknown_symbol"
    assert "none of its companies" in result.message


@pytest.mark.parametrize(
    "query, symbol",
    [("Tata Consultancy", "TCS.NS"), ("Bajaj Finance", "BAJFINANCE.NS")],
)
def test_a_specific_group_company_still_matches(query, symbol):
    result = resolve_symbol(query)
    assert (result.symbol, result.matched_by) == (symbol, "name")


def test_reliance_is_not_a_group():
    assert resolve_symbol("Reliance").symbol == "RELIANCE.NS"


# ── Telling the user what was assumed ─────────────────────────────────────────


@pytest.mark.parametrize(
    "query, expected",
    [
        (
            "HUL",
            "Interpreted 'HUL' as Hindustan Unilever (HINDUNILVR.NS). Tell the user.",
        ),
        (
            " tata consultancy ",
            "Interpreted 'tata consultancy' as Tata Consultancy Services (TCS.NS). Tell the user.",
        ),
    ],
)
def test_an_alias_or_name_match_carries_a_note(query, expected):
    assert resolve_symbol(query).note == expected


def test_an_exact_symbol_needs_no_note():
    assert resolve_symbol("tcs").note is None


@pytest.mark.parametrize("query", ["the bank", "The Bank", "  the   bank"])
def test_a_leading_the_is_dropped_so_vague_references_get_candidates(query):
    result = resolve_symbol(query)
    assert result.error == "ambiguous_symbol"
    assert len(result.suggestions) == 5  # every bank in the universe
    assert result.message.lower().startswith("'bank' matches 5 companies")


def test_the_inside_a_word_is_kept():
    # "theta" is a misspelling, not "the" + "ta"
    assert resolve_symbol("theta").error == "unknown_symbol"
