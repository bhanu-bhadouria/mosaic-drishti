"""
Code checks for one agent run against one eval case: no LLM grading.

Each check returns a CheckResult (passed + a detail saying why), or None when
the case doesn't ask for it. The cases are loaded from YAML into Pydantic
models, so a typo in cases.yaml is an error, not a silently skipped check.
"""

import json
import math
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from agents.fundamental.agent import AgentResult, StoppedReason

# ── The cases ─────────────────────────────────────────────────────────────────


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MustCall(_Strict):
    tool: str
    error: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)


class Conditional(_Strict):
    """A phrase required only when the answer matches a pattern, e.g. a caveat
    that matters only if the answer quotes the figures it affects."""

    any: str | list[str] = Field(description="The phrase, or alternatives.")
    when: str = Field(description="Regex (case-insensitive) the answer must match.")


class Fact(_Strict):
    name: str
    value: float | None = Field(description="None until filled in from the source.")
    unit: Literal["INR_crore", "percent", "INR_per_share", "times"]
    tolerance: float = Field(gt=0, description="Relative: 0.01 means within 1%.")
    source: str
    active: bool = Field(
        default=True,
        description="False: kept for later but not checked (e.g. its data is withheld).",
    )


class Case(_Strict):
    id: str
    question: str
    expect_stopped_reason: StoppedReason | None = None
    must_call: list[MustCall] = Field(default_factory=list)
    must_not_call: list[str] = Field(default_factory=list)
    must_contain: list[str | list[str] | Conditional] = Field(default_factory=list)
    must_not_contain: list[str] = Field(default_factory=list)
    must_not_match: list[str] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)

    @property
    def skip_reason(self) -> str | None:
        """Why the case can't run yet: a fact without its value."""
        missing = [f.name for f in self.facts if f.active and f.value is None]
        if missing:
            return f"fact {', '.join(missing)} has no value yet (TODO in cases.yaml)"
        return None


class CaseFile(_Strict):
    cases: list[Case]


def load_cases(path: Path) -> list[Case]:
    cases = CaseFile.model_validate(yaml.safe_load(path.read_text())).cases
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError(f"duplicate case ids in {path}")
    return cases


class CheckResult(_Strict):
    name: str
    passed: bool
    detail: str


# ── Numbers in text ───────────────────────────────────────────────────────────

# 1,23,456.78 or 123456 or 0.099; commas in Indian or Western grouping
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> list[tuple[str, float]]:
    """Every number written in the text: (as written, value), commas removed."""
    found = []
    for m in _NUMBER.finditer(text):
        written = m.group().rstrip(",")
        found.append((written, float(written.replace(",", ""))))
    return found


def _close(written: str, value: float, candidate: float) -> bool:
    """value matches candidate as a writer would round it.

    Decimals: within one unit of the last digit shown ("45.9" for 45.89).
    Whole numbers: within 1, or within half the rounding unit when they end in
    zeros ("267,000" for 267,021). No percentage slack: 2019 isn't 2026.
    """
    digits = written.replace(",", "")
    if "." in digits:
        return abs(value - candidate) <= 10 ** -len(digits.split(".")[1]) + 1e-9
    zeros = len(digits) - len(digits.rstrip("0")) if value else 0
    return abs(value - candidate) <= max(1.0, 10**zeros / 2)


def _numbers_in_json(value: Any) -> list[float]:
    if isinstance(value, bool):
        return []
    if isinstance(value, int | float):
        return [float(value)] if math.isfinite(value) else []
    if isinstance(value, dict):
        return [n for v in value.values() for n in _numbers_in_json(v)]
    if isinstance(value, list):
        return [n for v in value for n in _numbers_in_json(v)]
    return []


def grounding_candidates(result: AgentResult, question: str) -> list[float]:
    """Every number the model was given: in tool outputs (values, and numbers
    inside text such as dates and caveats) and the question, plus each value
    x100 so a fraction 0.2385 can be written as 23.85%. Signs are dropped:
    "fell 24.4%" states -0.244 correctly."""
    candidates: set[float] = set()
    texts = [question]
    for call in result.tool_calls:
        texts.append(call.output)
        try:
            for n in _numbers_in_json(json.loads(call.output)):
                candidates |= {abs(n), abs(n) * 100}
        except ValueError:
            pass
    for text in texts:
        candidates |= {v for _, v in numbers_in(text)}
    return sorted(candidates)


# Small whole numbers in prose ("1 December", "the 5 banks", "3 years") aren't claims
_EXEMPT_UP_TO = 12


def check_grounded(result: AgentResult, question: str) -> CheckResult:
    """Every number in the answer appears in this run's tool outputs."""
    candidates = grounding_candidates(result, question)
    ungrounded = []
    for written, value in numbers_in(result.answer or ""):
        if "." not in written and value <= _EXEMPT_UP_TO:
            continue
        if not any(_close(written, value, c) for c in candidates):
            ungrounded.append(written)
    if ungrounded:
        return CheckResult(
            name="grounded_numbers",
            passed=False,
            detail=f"not in any tool output: {', '.join(ungrounded)}",
        )
    return CheckResult(
        name="grounded_numbers", passed=True, detail="every number is grounded"
    )


# ── The checks ────────────────────────────────────────────────────────────────


def _phrase(text: str) -> re.Pattern[str]:
    """A whole word or phrase, case-insensitive: "buy" doesn't match "buyback"."""
    return re.compile(rf"(?<!\w){re.escape(text)}(?!\w)", re.IGNORECASE)


def check_stopped_reason(case: Case, result: AgentResult) -> CheckResult | None:
    if case.expect_stopped_reason is None:
        return None
    ok = result.stopped_reason == case.expect_stopped_reason
    return CheckResult(
        name="stopped_reason",
        passed=ok,
        detail=f"{result.stopped_reason}"
        + ("" if ok else f" (expected {case.expect_stopped_reason})"),
    )


def _call_matches(expected: MustCall, call: Any) -> bool:
    if call.name != expected.tool:
        return False
    if expected.error is not None and call.error != expected.error:
        return False
    try:
        args = json.loads(call.arguments)
    except ValueError:
        return not expected.args
    return all(args.get(k) == v for k, v in expected.args.items())


def check_must_call(case: Case, result: AgentResult) -> CheckResult | None:
    if not case.must_call:
        return None
    missing = [
        m
        for m in case.must_call
        if not any(_call_matches(m, c) for c in result.tool_calls)
    ]
    made = (
        ", ".join(
            f"{c.name}{c.arguments}" + (f"->{c.error}" if c.error else "")
            for c in result.tool_calls
        )
        or "no calls"
    )
    if missing:
        want = "; ".join(
            m.tool
            + (json.dumps(m.args) if m.args else "")
            + (f"->{m.error}" if m.error else "")
            for m in missing
        )
        return CheckResult(
            name="must_call", passed=False, detail=f"missing {want}; made {made}"
        )
    return CheckResult(name="must_call", passed=True, detail=made)


def check_must_not_call(case: Case, result: AgentResult) -> CheckResult | None:
    if not case.must_not_call:
        return None
    called = sorted({c.name for c in result.tool_calls} & set(case.must_not_call))
    return CheckResult(
        name="must_not_call",
        passed=not called,
        detail=f"called {', '.join(called)}" if called else "none called",
    )


def check_must_contain(case: Case, result: AgentResult) -> CheckResult | None:
    if not case.must_contain:
        return None
    raw = result.answer or ""
    answer = raw.lower()
    missing = []
    for item in case.must_contain:
        if isinstance(item, Conditional):
            if not re.search(item.when, raw, re.IGNORECASE):
                continue  # the condition doesn't hold, so nothing is required
            item = item.any
        options = [item] if isinstance(item, str) else item
        if not any(o.lower() in answer for o in options):
            missing.append(" | ".join(options))
    return CheckResult(
        name="must_contain",
        passed=not missing,
        detail=f"missing: {'; '.join(missing)}" if missing else "all present",
    )


def check_must_not_contain(case: Case, result: AgentResult) -> CheckResult | None:
    if not (case.must_not_contain or case.must_not_match):
        return None
    answer = result.answer or ""
    found = [p for p in case.must_not_contain if _phrase(p).search(answer)]
    for pattern in case.must_not_match:
        m = re.search(pattern, answer, re.IGNORECASE)
        if m:
            found.append(repr(m.group()))
    return CheckResult(
        name="must_not_contain",
        passed=not found,
        detail=f"found: {', '.join(found)}" if found else "none found",
    )


def _fact_numbers(answer: str, unit: str) -> list[float]:
    """Numbers in the answer, in the fact's unit ("8.17 lakh crore" = 817,000 crore)."""
    values = []
    for m in _NUMBER.finditer(answer):
        value = float(m.group().rstrip(",").replace(",", ""))
        after = answer[m.end() : m.end() + 15].lower()
        if unit == "INR_crore" and re.match(r"\s*lakh\s+crore", after):
            value *= 100_000
        values.append(value)
    return values


def check_facts(case: Case, result: AgentResult) -> CheckResult | None:
    active = [f for f in case.facts if f.active]
    if not active:
        return None
    wrong = []
    for fact in active:
        assert fact.value is not None, "skipped cases never reach the checks"
        stated = _fact_numbers(result.answer or "", fact.unit)
        if not any(
            abs(n - fact.value) <= fact.tolerance * abs(fact.value) for n in stated
        ):
            closest = min(stated, key=lambda n: abs(n - fact.value), default=None)
            wrong.append(
                f"{fact.name}: expected {fact.value:,.2f} ±{fact.tolerance:.0%} "
                f"({fact.source}), closest stated {closest}"
            )
    return CheckResult(
        name="facts",
        passed=not wrong,
        detail="; ".join(wrong) if wrong else "every fact within tolerance",
    )


CASE_CHECKS = (
    check_stopped_reason,
    check_must_call,
    check_must_not_call,
    check_must_contain,
    check_must_not_contain,
    check_facts,
)


def run_checks(case: Case, result: AgentResult) -> list[CheckResult]:
    """Every check the case asks for, plus grounded_numbers on every answer."""
    checks = [c for check in CASE_CHECKS if (c := check(case, result)) is not None]
    if result.answer:
        checks.append(check_grounded(result, case.question))
    return checks
