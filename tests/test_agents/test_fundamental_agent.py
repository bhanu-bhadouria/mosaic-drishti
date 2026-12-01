"""Agent 1's loop with a fake LLM: scripted responses, no OpenAI call.

resolve_symbol needs no database, so it stands in as the real tool in these tests.
"""

import json
import logging
from types import SimpleNamespace

import httpx
import openai
import pytest

from agents.fundamental import agent as agent_module
from agents.fundamental.agent import REPEAT_NOTE, run_agent
from agents.fundamental.prompts import SYSTEM_PROMPT


# ── The fake client ───────────────────────────────────────────────────────────


def call(call_id, query, name="resolve_symbol"):
    return SimpleNamespace(
        type="function_call",
        call_id=call_id,
        name=name,
        arguments=json.dumps({"query": query}),
    )


def reasoning(item_id="rs_1"):
    return SimpleNamespace(type="reasoning", id=item_id, encrypted_content="opaque")


def message(text):
    return SimpleNamespace(type="message", content=text)


def response(
    *items, text="", tokens=(10, 5), status="completed", reason=None, error=None
):
    return SimpleNamespace(
        output=list(items),
        output_text=text,
        status=status,
        incomplete_details=SimpleNamespace(reason=reason) if reason else None,
        error=error,
        usage=SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1]),
    )


def answer(text="TCS is profitable.", tokens=(10, 5)):
    return response(message(text), text=text, tokens=tokens)


class FakeClient:
    """responses.create returns the scripted replies in order (or raises them),
    and records a snapshot of every request."""

    def __init__(self, *script):
        self.script = list(script)
        self.requests = []
        self.responses = self

    def create(self, **kwargs):
        self.requests.append({**kwargs, "input": list(kwargs["input"])})
        reply = self.script.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def run(client, **kwargs):
    return run_agent("How is TCS doing?", client=client, model="test-model", **kwargs)


def outputs(request):
    return [
        i
        for i in request["input"]
        if isinstance(i, dict) and i.get("type") == "function_call_output"
    ]


# ── The eight cases from the spec ─────────────────────────────────────────────


def test_1_direct_answer_without_tools():
    client = FakeClient(answer("Hello."))
    result = run(client)
    assert (result.stopped_reason, result.answer, result.steps) == (
        "answered",
        "Hello.",
        1,
    )
    assert result.tool_calls == []
    assert result.error is None


def test_2_one_tool_call_then_an_answer():
    tool_call = call("call_1", "tcs")
    client = FakeClient(response(tool_call), answer())
    result = run(client)

    assert result.stopped_reason == "answered" and result.steps == 2
    second = client.requests[1]["input"]
    assert second[0] == {"role": "user", "content": "How is TCS doing?"}
    assert second[1] is tool_call  # the model's call, passed back as returned
    assert second[2]["type"] == "function_call_output"
    assert second[2]["call_id"] == "call_1"
    assert json.loads(second[2]["output"])["symbol"] == "TCS.NS"
    assert len(second) == 3


def test_3_three_parallel_calls_with_the_middle_one_failing():
    client = FakeClient(
        response(call("a", "tcs"), call("b", "NOTACOMPANY"), call("c", "infy")),
        answer(),
    )
    result = run(client)

    outs = outputs(client.requests[1])
    assert [o["call_id"] for o in outs] == [
        "a",
        "b",
        "c",
    ]  # every call answered, in order
    assert json.loads(outs[1]["output"])["error"] == "unknown_symbol"
    assert [r.error for r in result.tool_calls] == [None, "unknown_symbol", None]
    assert result.stopped_reason == "answered"
    # The outputs follow all three calls, as the Responses API expects
    kinds = [
        getattr(i, "type", None) or i.get("type")
        for i in client.requests[1]["input"][1:]
    ]
    assert kinds == ["function_call"] * 3 + ["function_call_output"] * 3


def test_4_reasoning_items_are_passed_back():
    thought = reasoning()
    client = FakeClient(response(thought, call("call_1", "tcs")), answer())
    run(client)
    second = client.requests[1]["input"]
    assert second.index(thought) < next(
        i for i, item in enumerate(second) if getattr(item, "call_id", None) == "call_1"
    )


def test_5_a_model_that_never_stops_hits_max_steps():
    client = FakeClient(*[response(call(f"c{i}", f"query {i}")) for i in range(3)])
    result = run(client, max_steps=3)
    assert (result.stopped_reason, result.answer, result.steps) == (
        "max_steps",
        None,
        3,
    )
    assert "3 model calls" in result.error
    # The calls from the last step aren't run: their results could never be used
    assert [r.step for r in result.tool_calls] == [1, 2]


def test_6_the_same_call_three_times_stops_the_run():
    client = FakeClient(*[response(call(f"c{i}", "tcs")) for i in range(3)])
    result = run(client)
    assert result.stopped_reason == "repeated_calls"
    assert result.answer is None
    assert len(result.tool_calls) == 2  # the third identical call isn't run
    assert "resolve_symbol was called 3 times" in result.error


def test_6b_a_repeat_is_still_run_but_carries_a_warning():
    client = FakeClient(
        response(call("c1", "tcs")), response(call("c2", "tcs")), answer()
    )
    result = run(client)
    assert result.stopped_reason == "answered"
    first, second = outputs(client.requests[2])
    assert "warning" not in json.loads(first["output"])
    repeated = json.loads(second["output"])
    assert repeated["warning"] == REPEAT_NOTE
    assert repeated["result"]["symbol"] == "TCS.NS"


def test_6c_whitespace_or_key_order_does_not_hide_a_repeat():
    spaced = SimpleNamespace(
        type="function_call",
        call_id="c2",
        name="resolve_symbol",
        arguments='{ "query" : "tcs" }',
    )
    client = FakeClient(
        response(call("c1", "tcs")), response(spaced), response(call("c3", "tcs"))
    )
    assert run(client).stopped_reason == "repeated_calls"


def test_7_an_api_error_is_llm_error_and_never_raised():
    error = openai.APIConnectionError(
        request=httpx.Request("POST", "https://api.openai.com")
    )
    client = FakeClient(response(call("c1", "tcs")), error)
    result = run(client)
    assert result.stopped_reason == "llm_error"
    assert (result.answer, result.steps, len(result.tool_calls)) == (None, 1, 1)
    assert "Connection error" in result.error


def test_8_usage_is_summed_across_turns():
    client = FakeClient(
        response(call("c1", "tcs"), tokens=(100, 20)),
        response(call("c2", "infy"), tokens=(250, 30)),
        answer(tokens=(400, 80)),
    )
    result = run(client)
    assert (result.usage.input_tokens, result.usage.output_tokens) == (750, 130)


# ── The request itself ────────────────────────────────────────────────────────


def test_every_request_sends_the_policy_agent_1_tools_and_store_false():
    client = FakeClient(response(call("c1", "tcs")), answer())
    run(client)
    for request in client.requests:
        assert request["model"] == "test-model"
        assert request["instructions"] == SYSTEM_PROMPT
        assert request["store"] is False
        assert [t["name"] for t in request["tools"]] == [
            "resolve_symbol",
            "get_company_profile",
            "get_financial_summary",
            "get_price_summary",
        ]


def test_a_tool_outside_agent_1_is_unknown_even_if_registered(monkeypatch):
    monkeypatch.setattr(
        agent_module, "TOOLS", {}
    )  # as if the registry grew but Agent 1 didn't
    client = FakeClient(response(call("c1", "tcs")), answer())
    result = run(client)
    assert result.tool_calls[0].error == "unknown_tool"


def test_the_model_comes_from_settings(monkeypatch):
    monkeypatch.setattr(agent_module.settings, "OPENAI_MODEL", "model-from-env")
    client = FakeClient(answer())
    run_agent("q", client=client)
    assert client.requests[0]["model"] == "model-from-env"


def test_no_model_configured_is_llm_error(monkeypatch):
    monkeypatch.setattr(agent_module.settings, "OPENAI_MODEL", "")
    client = FakeClient()
    result = run_agent("q", client=client)
    assert result.stopped_reason == "llm_error"
    assert "OPENAI_MODEL" in result.error
    assert client.requests == []


def test_a_bug_in_the_loop_is_internal_error_logged_not_raised(caplog):
    client = FakeClient(
        SimpleNamespace(output=None, output_text="", usage=None, status="completed")
    )
    with caplog.at_level(logging.ERROR, logger="agents.fundamental.agent"):
        result = run(client)
    assert result.stopped_reason == "internal_error"
    assert caplog.records[0].exc_info is not None  # traceback in the log


def test_each_step_is_logged(caplog):
    client = FakeClient(
        response(call("a", "tcs"), call("b", "NOTACOMPANY"), tokens=(100, 20)), answer()
    )
    with caplog.at_level(logging.INFO, logger="agents.fundamental.agent"):
        run(client)
    assert (
        "agent step 1: resolve_symbol, resolve_symbol -> unknown_symbol | tokens in=100 out=20"
        in caplog.text
    )
    assert "agent stopped: answered after 2 steps, 2 tool calls" in caplog.text


@pytest.mark.parametrize("max_steps", [0, -1])
def test_max_steps_below_one(max_steps):
    client = FakeClient()
    assert run(client, max_steps=max_steps).stopped_reason == "max_steps"
    assert client.requests == []


# ── Replies that aren't answers ───────────────────────────────────────────────


def test_a_cut_off_reply_is_incomplete_not_answered():
    partial = "TCS's net income rose from"
    client = FakeClient(
        response(
            message(partial),
            text=partial,
            status="incomplete",
            reason="max_output_tokens",
        )
    )
    result = run(client)
    assert (result.stopped_reason, result.answer) == ("incomplete", None)
    assert "status incomplete: max_output_tokens" in result.error
    assert result.usage.output_tokens == 5  # the tokens were still spent


@pytest.mark.parametrize(
    "reply",
    [
        response(reasoning()),  # reasoning only, no message
        response(reasoning(), message("  "), text="  \n"),  # whitespace only
    ],
    ids=["reasoning-only", "whitespace-only"],
)
def test_a_reply_with_no_answer_text_is_incomplete(reply):
    result = run(FakeClient(reply))
    assert (result.stopped_reason, result.answer) == ("incomplete", None)
    assert "without tool calls or any answer text" in result.error


def test_a_failed_reply_reports_its_error():
    error = SimpleNamespace(code="server_error", message="The model failed.")
    result = run(FakeClient(response(status="failed", error=error)))
    assert result.stopped_reason == "incomplete"
    assert "status failed: server_error: The model failed." in result.error


def test_tool_calls_in_a_cut_off_reply_are_not_run():
    # The arguments of a cut-off call may themselves be truncated
    cut = response(call("c1", "tcs"), status="incomplete", reason="max_output_tokens")
    result = run(FakeClient(cut))
    assert result.stopped_reason == "incomplete"
    assert result.tool_calls == []
