"""
The tool registry: what the LLM sees, and the one safe way to run a tool.

Each tool is a ToolSpec: a name, a description, an input model and the plain
Python function. The description is a prompt: the LLM picks tools by reading
it, so it says what the tool is for and when not to use it. The input model's
constraints (enums, 1-8 periods) become part of the schema the LLM sees.

to_openai_tools() turns specs into OpenAI function tools in strict mode.
call_tool() is the only entry point the agent loop uses. It never raises:
every failure comes back as a ToolError, as JSON, and anything unexpected is
logged with its traceback.
"""

import json
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agents.tools.financials import get_financial_summary
from agents.tools.prices import Period, get_price_summary
from agents.tools.profile import get_company_profile
from agents.tools.schemas import ToolError
from agents.tools.symbols import resolve_symbol

logger = logging.getLogger(__name__)

SYMBOL_FIELD = 'Exchange symbol from resolve_symbol, e.g. "TCS.NS". Not a company name.'


# ── Input models ──────────────────────────────────────────────────────────────


class ToolInput(BaseModel):
    """Base for tool arguments: no extra keys, and no type coercion ("4" is not 4)."""

    model_config = ConfigDict(extra="forbid", strict=True)


class ResolveSymbolInput(ToolInput):
    query: str = Field(
        description='A company name, short form or symbol, e.g. "Infosys", "HUL", "tcs".'
    )


class CompanyProfileInput(ToolInput):
    symbol: str = Field(description=SYMBOL_FIELD)


class FinancialSummaryInput(ToolInput):
    symbol: str = Field(description=SYMBOL_FIELD)
    period_type: Literal["annual", "quarterly"] = Field(
        "annual",
        description="annual for ratios and the long-term picture (use this by default); quarterly for recent momentum.",
    )
    periods: int = Field(
        4,
        ge=1,
        le=8,
        description="How many of the most recent periods to return; 4 unless the user asks for more.",
    )


class PriceSummaryInput(ToolInput):
    symbol: str = Field(description=SYMBOL_FIELD)
    period: Period = Field(
        "1y",
        description="Look-back window ending on the latest trading day; 1y unless the user asks otherwise.",
    )


# ── Specs ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[ToolInput]
    function: Callable[..., BaseModel]


RESOLVE_SYMBOL = ToolSpec(
    name="resolve_symbol",
    description=(
        "Turn a company name, short form or uncertain symbol into the exact exchange symbol. "
        "Call this first whenever the user names a company; the other tools accept only the "
        "symbol it returns. Call it too for a vague reference such as 'the bank' (pass the "
        "key word, e.g. 'bank'): it returns the candidates. If it returns ambiguous_symbol, "
        "ask the user which company they mean, offering only its suggestions; don't pick one "
        "yourself or name companies it didn't return. If it returns unknown_symbol, the company isn't in the "
        "research universe: say so, and offer any suggestions it gives. When matched_by is "
        "alias or name, tell the user which company you took them to mean."
    ),
    input_model=ResolveSymbolInput,
    function=resolve_symbol,
)

GET_COMPANY_PROFILE = ToolSpec(
    name="get_company_profile",
    description=(
        "A company's sector, industry, latest closing price, and how much price and "
        "financial history is stored. Use it to orient yourself before analysing a company, "
        "or to answer what it does and what it trades at. It has no financials or returns: "
        "use get_financial_summary and get_price_summary for those."
    ),
    input_model=CompanyProfileInput,
    function=get_company_profile,
)

GET_FINANCIAL_SUMMARY = ToolSpec(
    name="get_financial_summary",
    description=(
        "Reported financials for the most recent periods, newest first: revenue, net income, "
        "EBIT, EPS, total debt, equity, total assets and current liabilities, and for annual "
        "periods ROE, ROCE, D/E, P/E and P/B. There are no margins or cash flows; you may "
        "compute a margin from the figures given, and say that you did. "
        "EPS and share prices are adjusted for bonus issues and splits, so EPS from "
        "before one is lower than first reported. "
        "Money is in ₹ crore; fractions are 0.2 = 20%. Ratios are annual only, so ask for "
        "annual periods when you need them. Every missing value carries a reason: quote it "
        "rather than estimating a number. Mention any caveats when you use the numbers they "
        "affect. Not for share price performance: use get_price_summary."
    ),
    input_model=FinancialSummaryInput,
    function=get_financial_summary,
)

GET_PRICE_SUMMARY = ToolSpec(
    name="get_price_summary",
    description=(
        "How the share price behaved over a look-back window: price return (share price "
        "only), total return (with dividends: what a shareholder earned), CAGR for windows "
        "of a year or more, high, low, drawdown from the high, and annualised volatility. "
        "Fractions are 0.2 = 20%. If period_covered differs from period_requested, the "
        "history is shorter than asked: say so. Not for valuation (P/E): use "
        "get_financial_summary."
    ),
    input_model=PriceSummaryInput,
    function=get_price_summary,
)

REGISTRY: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        RESOLVE_SYMBOL,
        GET_COMPANY_PROFILE,
        GET_FINANCIAL_SUMMARY,
        GET_PRICE_SUMMARY,
    )
}

# Each agent picks its own set from the shared registry
AGENT_1_TOOLS: tuple[ToolSpec, ...] = (
    RESOLVE_SYMBOL,
    GET_COMPANY_PROFILE,
    GET_FINANCIAL_SUMMARY,
    GET_PRICE_SUMMARY,
)


# ── OpenAI definitions ────────────────────────────────────────────────────────

# Pydantic writes these, but strict mode doesn't document them, and the LLM
# doesn't need them: titles repeat the field name, defaults are in descriptions
_DROPPED_KEYWORDS = {"title", "default"}


def _strict(schema: Any) -> Any:
    """Make a JSON schema strict-mode ready: every property required, no extras, no titles/defaults."""
    if isinstance(schema, list):
        return [_strict(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: _strict(v) for k, v in schema.items() if k not in _DROPPED_KEYWORDS}
    if out.get("type") == "object":
        out["additionalProperties"] = False
        out["required"] = list(out.get("properties", {}))
    return out


def to_openai_tools(specs: Iterable[ToolSpec]) -> list[dict]:
    """Function tools for the OpenAI Responses API, in strict mode."""
    return [
        {
            "type": "function",
            "name": spec.name,
            "description": spec.description,
            "parameters": _strict(spec.input_model.model_json_schema()),
            "strict": True,
        }
        for spec in specs
    ]


# ── The single entry point ────────────────────────────────────────────────────


def _summarize(error: ValidationError) -> str:
    """Pydantic's errors in one readable line, e.g. "periods: Input should be ... 8"."""
    parts = []
    for e in error.errors(include_url=False):
        where = ".".join(str(p) for p in e["loc"]) or "arguments"
        parts.append(f"{where}: {e['msg']}")
    return "; ".join(parts)


def _error(error: str, message: str) -> str:
    return ToolError(error=error, message=message).model_dump_json()


def call_tool(
    name: str, arguments_json: str, tools: Mapping[str, ToolSpec] = REGISTRY
) -> str:
    """Run one tool call from the LLM and return its result as JSON. Never raises."""
    try:
        spec = tools.get(name)
        if spec is None:
            return _error(
                "unknown_tool",
                f"There is no tool named {name!r}. Available: {', '.join(tools)}.",
            )

        try:
            arguments = json.loads(arguments_json)
        except (TypeError, ValueError):
            return _error("invalid_input", "The arguments are not valid JSON.")
        if not isinstance(arguments, dict):
            return _error("invalid_input", "The arguments must be a JSON object.")
        try:
            args = spec.input_model.model_validate(arguments)
        except ValidationError as e:
            return _error("invalid_input", f"Invalid arguments: {_summarize(e)}")

        result = spec.function(**args.model_dump())
        # Nulls kept: dropping them saves only ~11% of tokens and would hide
        # deliberate nulls like as_of (notebooks/exploration/03_tool_output_tokens.ipynb)
        return result.model_dump_json()
    except Exception:
        logger.exception("Tool %s failed; arguments: %s", name, arguments_json)
        return _error("internal_error", "Something went wrong looking this up.")
