"""The tool registry: strict-mode definitions, the snapshot of what the LLM sees, and call_tool."""

import json
import logging
import os
from pathlib import Path

import pytest

from agents.tools.registry import (
    AGENT_1_TOOLS,
    REGISTRY,
    ResolveSymbolInput,
    ToolSpec,
    call_tool,
    to_openai_tools,
)
from agents.tools.schemas import ToolError
from agents.tools.symbols import SymbolMatch

SNAPSHOT = Path(__file__).parent / "snapshots" / "openai_tools.json"


def objects(schema):
    """Every object schema inside a JSON schema, including nested ones."""
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            yield schema
        for value in schema.values():
            yield from objects(value)
    elif isinstance(schema, list):
        for item in schema:
            yield from objects(item)


# ── Definitions ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "tool", to_openai_tools(REGISTRY.values()), ids=lambda t: t["name"]
)
def test_definitions_follow_strict_mode_rules(tool):
    assert tool["type"] == "function"
    assert tool["strict"] is True
    assert tool["description"]
    params = tool["parameters"]
    assert params["type"] == "object" and "anyOf" not in params  # root rules
    for obj in objects(params):
        assert obj["additionalProperties"] is False
        assert obj["required"] == list(obj["properties"])
    text = json.dumps(params)
    assert '"title"' not in text and '"default"' not in text


def test_definitions_match_the_snapshot():
    """Descriptions are prompts: changing one must be a deliberate, reviewed diff.

    After an intended change: UPDATE_SNAPSHOTS=1 poetry run pytest tests/test_agents/test_registry.py
    """
    current = (
        json.dumps(to_openai_tools(REGISTRY.values()), indent=2, ensure_ascii=False)
        + "\n"
    )
    if os.environ.get("UPDATE_SNAPSHOTS"):
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(current)
    assert current == SNAPSHOT.read_text()


def test_agent_1_has_the_four_tools_from_the_registry():
    assert [s.name for s in AGENT_1_TOOLS] == [
        "resolve_symbol",
        "get_company_profile",
        "get_financial_summary",
        "get_price_summary",
    ]
    assert all(REGISTRY[s.name] is s for s in AGENT_1_TOOLS)


# ── call_tool ─────────────────────────────────────────────────────────────────


def error_of(output: str) -> ToolError:
    return ToolError.model_validate_json(output)


def test_happy_path_returns_json_that_parses_back():
    result = SymbolMatch.model_validate_json(
        call_tool("resolve_symbol", '{"query": "tcs"}')
    )
    assert result.symbol == "TCS.NS"
    assert '"as_of":null' in call_tool(
        "resolve_symbol", '{"query": "tcs"}'
    )  # nulls kept


def test_a_tool_error_passes_through_as_json():
    err = error_of(call_tool("resolve_symbol", '{"query": "Tata"}'))
    assert err.error == "ambiguous_symbol"


def test_unknown_tool():
    err = error_of(call_tool("get_news", "{}"))
    assert err.error == "unknown_tool"
    assert "resolve_symbol" in err.message  # lists what's available


@pytest.mark.parametrize("bad", ['{"query": ', "", "null", "[]", '"tcs"'])
def test_arguments_that_are_not_a_json_object(bad):
    assert error_of(call_tool("resolve_symbol", bad)).error == "invalid_input"


def test_missing_argument():
    err = error_of(call_tool("get_price_summary", '{"period": "1y"}'))
    assert err.error == "invalid_input"
    assert err.message == "Invalid arguments: symbol: Field required"


@pytest.mark.parametrize(
    "arguments, where",
    [
        ('{"symbol": "TCS.NS", "period_type": "annual", "periods": "4"}', "periods"),
        ('{"symbol": "TCS.NS", "period_type": "annual", "periods": true}', "periods"),
        ('{"symbol": "TCS.NS", "period_type": "annual", "periods": 9}', "periods"),
        ('{"symbol": "TCS.NS", "period_type": "yearly", "periods": 4}', "period_type"),
        ('{"symbol": 532540, "period_type": "annual", "periods": 4}', "symbol"),
        ('{"symbol": "TCS.NS", "period_type": "annual", "periods": 4, "x": 1}', "x"),
    ],
)
def test_wrong_arguments_name_the_field(arguments, where):
    err = error_of(call_tool("get_financial_summary", arguments))
    assert err.error == "invalid_input"
    assert err.message.startswith(f"Invalid arguments: {where}: ")
    assert "pydantic" not in err.message  # no docs links or internals


def explode(query: str):
    raise RuntimeError("database is on fire")


EXPLODING = {
    "explode": ToolSpec("explode", "Always fails.", ResolveSymbolInput, explode)
}


def test_an_unexpected_exception_is_internal_error_and_logged(caplog):
    with caplog.at_level(logging.ERROR, logger="agents.tools.registry"):
        output = call_tool("explode", '{"query": "tcs"}', tools=EXPLODING)

    err = error_of(output)
    assert err.error == "internal_error"
    assert err.message == "Something went wrong looking this up."
    assert "database is on fire" not in output and "Traceback" not in output

    (record,) = caplog.records
    assert record.exc_info[0] is RuntimeError  # the traceback is in the log
    assert "Traceback" in caplog.text and "database is on fire" in caplog.text
    assert 'explode failed; arguments: {"query": "tcs"}' in record.getMessage()


def test_tools_outside_the_given_set_are_unknown():
    assert error_of(
        call_tool("resolve_symbol", '{"query": "tcs"}', tools=EXPLODING)
    ).error == ("unknown_tool")
