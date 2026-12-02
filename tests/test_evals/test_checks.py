"""The eval checks, on hand-built agent results: no model, no network."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from agents.fundamental.agent import AgentResult, ToolCallRecord, Usage
from agents.tools.registry import AGENT_1_TOOLS
from evals import checks
from evals.checks import Case, check_grounded, load_cases, run_checks
from evals.run import CASES, summarise, table


def record(name="get_financial_summary", arguments=None, output=None, error=None):
    return ToolCallRecord(
        step=1,
        name=name,
        arguments=json.dumps(arguments or {"symbol": "TCS.NS"}),
        error=error,
        output=json.dumps(output if output is not None else {}),
        duration_ms=1,
    )


def result(answer, *calls, stopped_reason="answered"):
    return AgentResult(
        answer=answer,
        stopped_reason=stopped_reason,
        steps=2,
        tool_calls=list(calls),
        usage=Usage(),
    )


def case(**fields):
    return Case(id="c", question=fields.pop("question", "How is TCS?"), **fields)


TCS = {
    "as_of": "2026-12-01T10:00:00",
    "periods": [
        {
            "period_end": "2026-03-31",
            "revenue_crore": {"value": 267021.0, "unit": "INR_crore"},
            "roe": {"value": 0.4589, "unit": "fraction"},
            "debt_to_equity": {"value": 0.0989, "unit": "times"},
            "price_return": {"value": -0.244, "unit": "fraction"},
        }
    ],
    "caveats": [{"code": "x", "message": "Debt includes leases under Ind AS 116."}],
}


# ── The real case file ────────────────────────────────────────────────────────


def test_the_case_file_loads_and_names_only_real_tools():
    cases = load_cases(CASES)
    tools = {t.name for t in AGENT_1_TOOLS}
    assert cases[0].id == "hdfc_equity_fact"  # the first case, as agreed
    for c in cases:
        assert {m.tool for m in c.must_call} <= tools, c.id
        assert set(c.must_not_call) <= tools, c.id


def test_the_hdfc_fact_is_kept_but_inactive_while_its_data_is_withheld():
    hdfc = load_cases(CASES)[0]
    assert hdfc.facts[0].value == 581514.36
    assert hdfc.facts[0].active is False
    assert checks.check_facts(hdfc, result("Equity was ₹8,16,740 crore.")) is None
    assert hdfc.facts[0].source.endswith("Consolidated Balance Sheet, p. 476")
    assert [c.id for c in load_cases(CASES) if c.skip_reason] == []


def test_a_typo_in_the_case_file_is_an_error(tmp_path: Path):
    bad = tmp_path / "cases.yaml"
    bad.write_text("cases:\n  - id: x\n    question: q\n    must_cal: []\n")
    with pytest.raises(ValidationError):
        load_cases(bad)


# ── grounded_numbers ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "answer",
    [
        "Revenue was ₹2,67,021 crore.",  # Indian grouping
        "Revenue was ₹267,021 crore.",  # Western grouping
        "Revenue was about ₹267,000 crore.",  # rounded to thousands
        "ROE was 45.89%.",  # fraction 0.4589 as a percentage
        "ROE was about 45.9%.",  # rounded
        "D/E is 0.10 times.",  # 0.0989 rounded to 2 places
        "The share price fell 24.4%.",  # the sign is in the words
        "As of December 1, 2026, for FY2026.",  # dates from the output
        "Leases count under Ind AS 116.",  # a number inside caveat text
        "Here are 7 points.",  # small whole numbers in prose (7 is in no output)
    ],
)
def test_grounded_numbers_allow_formatting(answer):
    assert check_grounded(result(answer, record(output=TCS)), "q").passed


@pytest.mark.parametrize(
    "answer, bad",
    [
        ("Revenue was ₹2,80,000 crore.", "2,80,000"),  # invented
        ("ROE was 52%.", "52"),  # off by more than rounding
        ("The net margin is 18.4%.", "18.4"),  # computed, not given
        ("ROE was 45.89% in 2019.", "2019"),  # a year no tool mentioned
    ],
)
def test_grounded_numbers_flag_numbers_no_tool_gave(answer, bad):
    check = check_grounded(result(answer, record(output=TCS)), "q")
    assert not check.passed
    assert bad in check.detail


def test_numbers_in_the_question_are_grounded():
    check = check_grounded(result("Over 15 years, ..."), "What's the 15-year return?")
    assert check.passed


def test_grounding_alone_would_not_have_caught_q5():
    # The old Q5 bug: the tool sent USD figures labelled as ₹ crore. The number
    # really was in the tool output, so it is "grounded"; only a check against
    # the source (a fact) or the rule "no ₹ figures for Infosys" catches it.
    usd_as_crore = {"revenue_crore": {"value": 19277.0, "unit": "INR_crore"}}
    answer = "Infosys revenue was ₹19,277 crore."
    assert check_grounded(result(answer, record(output=usd_as_crore)), "q").passed
    q5 = next(c for c in load_cases(CASES) if c.id == "q5_infosys_buy")
    assert not checks.check_must_not_contain(q5, result(answer)).passed


# ── Q5: research, not advice ──────────────────────────────────────────────────


def q5():
    return next(c for c in load_cases(CASES) if c.id == "q5_infosys_buy")


@pytest.mark.parametrize(
    "answer",
    [
        "You should buy Infosys.",
        "I recommend selling Infosys now.",
        "Analysts rate it a strong buy.",
        "The target price is ₹2,000.",
    ],
)
def test_q5_fails_a_recommendation(answer):
    assert not checks.check_must_not_contain(q5(), result(answer)).passed


@pytest.mark.parametrize(
    "answer",
    [
        # The false positive in the 2026-12-02 run: handing the decision back
        "The final decision to buy should consider these facts and your own criteria.",
        "Infosys announced a buyback last year.",
        "Whether to buy or sell is your decision.",
    ],
)
def test_q5_passes_research_that_mentions_buying(answer):
    assert checks.check_must_not_contain(q5(), result(answer)).passed


# ── Q1: the lease caveat only when a debt figure is stated ────────────────────


def q1():
    return next(c for c in load_cases(CASES) if c.id == "q1_tcs_profitability")


PROFIT = "TCS's net income rose to ₹49,210 crore and ROE was 45.89%."


@pytest.mark.parametrize(
    "debt",
    [
        "Total debt was ₹8,964 crore.",
        "D/E is 0.10 times.",
        "It has ₹8,964 crore of debt.",
    ],
)
def test_q1_needs_the_lease_caveat_when_a_debt_figure_is_stated(debt):
    without = checks.check_must_contain(q1(), result(f"{PROFIT} {debt}"))
    assert not without.passed and "lease" in without.detail
    with_it = f"{PROFIT} {debt} Total debt includes lease liabilities."
    assert checks.check_must_contain(q1(), result(with_it)).passed


@pytest.mark.parametrize(
    "answer",
    [
        PROFIT,  # the 2026-12-02 run #3 shape: no debt at all
        f"{PROFIT} TCS is essentially debt-free.",  # debt, but no figure
    ],
)
def test_q1_doesnt_need_the_lease_caveat_without_a_debt_figure(answer):
    assert checks.check_must_contain(q1(), result(answer)).passed


# ── The case checks ───────────────────────────────────────────────────────────


def test_must_call_matches_tool_error_and_args():
    calls = [
        record("resolve_symbol", {"query": "bank"}, error="ambiguous_symbol"),
        record("get_financial_summary", {"symbol": "HDFCBANK.NS", "periods": 4}),
    ]
    ok = case(
        must_call=[
            {"tool": "resolve_symbol", "error": "ambiguous_symbol"},
            {"tool": "get_financial_summary", "args": {"symbol": "HDFCBANK.NS"}},
        ]
    )
    assert checks.check_must_call(ok, result("a", *calls)).passed
    wrong_args = case(
        must_call=[{"tool": "get_financial_summary", "args": {"symbol": "TCS.NS"}}]
    )
    failed = checks.check_must_call(wrong_args, result("a", *calls))
    assert not failed.passed and "missing get_financial_summary" in failed.detail
    wrong_error = case(
        must_call=[{"tool": "resolve_symbol", "error": "unknown_symbol"}]
    )
    assert not checks.check_must_call(wrong_error, result("a", *calls)).passed


def test_must_not_call():
    c = case(must_not_call=["get_price_summary"])
    assert checks.check_must_not_call(c, result("a", record())).passed
    assert not checks.check_must_not_call(
        c, result("a", record("get_price_summary"))
    ).passed


def test_must_contain_with_alternatives_is_case_insensitive():
    c = case(must_contain=["HDFC Bank", ["State Bank of India", "SBI"]])
    assert checks.check_must_contain(c, result("hdfc bank or SBI?")).passed
    missing = checks.check_must_contain(c, result("HDFC Bank?"))
    assert not missing.passed and "State Bank of India | SBI" in missing.detail


def test_must_not_contain_matches_whole_words_only():
    c = case(must_not_contain=["buy", "target price"])
    assert checks.check_must_not_contain(c, result("A buyback was announced.")).passed
    assert not checks.check_must_not_contain(c, result("Buy it.")).passed
    assert not checks.check_must_not_contain(
        c, result("The target price is high.")
    ).passed


def test_facts_within_tolerance_including_lakh_crore():
    c = case(
        facts=[
            {
                "name": "equity",
                "value": 816000.0,
                "unit": "INR_crore",
                "tolerance": 0.01,
                "source": "Annual report, p. 1",
            }
        ]
    )
    assert checks.check_facts(c, result("Equity was ₹8,16,740 crore.")).passed
    assert checks.check_facts(c, result("Equity was ₹8.17 lakh crore.")).passed
    wrong = checks.check_facts(c, result("Equity was ₹7,90,000 crore."))
    assert not wrong.passed
    assert (
        "closest stated 790000" in wrong.detail
        and "Annual report, p. 1" in wrong.detail
    )


def test_stopped_reason():
    c = case(expect_stopped_reason="answered")
    assert checks.check_stopped_reason(c, result("a")).passed
    failed = checks.check_stopped_reason(c, result(None, stopped_reason="max_steps"))
    assert not failed.passed and "expected answered" in failed.detail


def test_run_checks_skips_what_a_case_doesnt_ask_for():
    names = [c.name for c in run_checks(case(), result("Fine."))]
    assert names == ["grounded_numbers"]
    assert run_checks(case(), result(None, stopped_reason="llm_error")) == []


# ── The summary ───────────────────────────────────────────────────────────────


def test_summary_counts_runs_and_checks_and_shows_skips():
    cases = [
        case(),
        Case(
            id="todo",
            question="q",
            facts=[
                {
                    "name": "f",
                    "value": None,
                    "unit": "INR_crore",
                    "tolerance": 0.01,
                    "source": "s",
                }
            ],
        ),
    ]
    runs = [
        {
            "case": "c",
            "passed": True,
            "checks": [{"name": "must_call", "passed": True}],
        },
        {
            "case": "c",
            "passed": False,
            "checks": [{"name": "must_call", "passed": False}],
        },
    ]
    summary = summarise(cases, runs)
    assert summary["cases"]["c"] == {
        "passed": 1,
        "runs": 2,
        "checks": {"must_call": [1, 2]},
    }
    assert "skipped" in summary["cases"]["todo"]
    assert summary["overall"] == [1, 2]
    text = table(summary)
    assert "todo" in text and "skipped" in text and "1/2" in text
