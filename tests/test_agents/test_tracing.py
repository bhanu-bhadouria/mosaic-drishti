"""Tracing: the shape of a run's trace, and that tracing can never break a run.

A real Langfuse client is built with an in-memory OpenTelemetry exporter, so
the spans it would send are inspected here and nothing leaves the process.
"""

import json
import logging
import time
import uuid
from unittest import mock

import httpx
import openai
import pytest
from langfuse import Langfuse
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from agents import tracing
from agents.fundamental import agent as agent_module
from agents.fundamental.agent import PROMPT_VERSION, prompt_version, run_agent
from agents.fundamental.prompts import SYSTEM_PROMPT
from config.settings import settings
from scripts import ask
from tests.test_agents.test_fundamental_agent import (
    FakeClient,
    answer,
    call,
    response,
)


@pytest.fixture(autouse=True)
def _no_client_leaks():
    yield
    tracing.set_client(None)


def enabled_client(monkeypatch, **kwargs):
    """A real Langfuse client with tracing on. The SDK itself honours the
    LANGFUSE_TRACING_ENABLED=false that conftest sets, so lift it while building.
    Langfuse keeps one client per public key, so each gets its own key."""
    monkeypatch.setenv("LANGFUSE_TRACING_ENABLED", "true")
    client = Langfuse(
        public_key=f"pk-test-{uuid.uuid4()}",
        secret_key="sk-test",
        base_url="http://127.0.0.1:9",
        **kwargs,
    )
    monkeypatch.setenv("LANGFUSE_TRACING_ENABLED", "false")
    assert client._tracing_enabled
    return client


@pytest.fixture
def spans(monkeypatch):
    """Trace into memory; returns a function giving the finished spans by name."""
    exporter = InMemorySpanExporter()
    client = enabled_client(
        monkeypatch, span_exporter=exporter, tracer_provider=TracerProvider()
    )
    tracing.set_client(client)

    def finished():
        client.flush()
        return {s.name: s for s in exporter.get_finished_spans()}

    return finished


def attr(span, key):
    return span.attributes.get(f"langfuse.{key}")


def run(client, **kwargs):
    return run_agent("How is TCS doing?", client=client, model="test-model", **kwargs)


# ── Off by configuration ──────────────────────────────────────────────────────


def test_tracing_is_off_in_unit_tests():
    assert settings.LANGFUSE_TRACING_ENABLED is False
    assert tracing._new_client() is None


def test_with_tracing_off_a_run_has_no_trace():
    tracing.set_client(None)
    result = run(FakeClient(answer()))
    assert (result.stopped_reason, result.trace_id) == ("answered", None)


def test_no_keys_means_no_client(monkeypatch):
    monkeypatch.setattr(settings, "LANGFUSE_TRACING_ENABLED", True)
    monkeypatch.setattr(settings, "LANGFUSE_PUBLIC_KEY", "")
    assert tracing._new_client() is None


# ── The shape of a trace ──────────────────────────────────────────────────────


def test_a_run_is_a_tree_of_generations_and_tool_calls(spans):
    result = run(FakeClient(response(call("c1", "tcs"), tokens=(100, 20)), answer()))
    by_name = spans()

    assert set(by_name) == {"fundamental_agent", "step 1", "resolve_symbol", "step 2"}
    root = by_name["fundamental_agent"]
    assert root.parent is None and attr(root, "observation.type") == "agent"
    for name, kind in [
        ("step 1", "generation"),
        ("resolve_symbol", "tool"),
        ("step 2", "generation"),
    ]:
        assert by_name[name].parent.span_id == root.context.span_id
        assert attr(by_name[name], "observation.type") == kind
    assert result.trace_id == format(root.context.trace_id, "032x")


def test_a_generation_has_the_exact_input_output_model_and_tokens(spans):
    run(FakeClient(response(call("c1", "tcs"), tokens=(100, 20)), answer()))
    by_name = spans()
    first, second = by_name["step 1"], by_name["step 2"]

    sent = json.loads(attr(first, "observation.input"))
    assert sent == [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "How is TCS doing?"},
    ]
    assert attr(first, "observation.model.name") == "test-model"
    assert json.loads(attr(first, "observation.usage_details")) == {
        "input": 100,
        "output": 20,
    }
    assert json.loads(attr(first, "observation.output"))[0]["name"] == "resolve_symbol"
    # The second step saw the tool call and its result
    kinds = [i.get("type") for i in json.loads(attr(second, "observation.input"))]
    assert kinds[-2:] == ["function_call", "function_call_output"]


def test_a_tool_span_has_arguments_result_and_error_code(spans):
    run(FakeClient(response(call("c1", "NOTACOMPANY")), answer()))
    tool = spans()["resolve_symbol"]
    assert json.loads(attr(tool, "observation.input")) == {"query": "NOTACOMPANY"}
    assert json.loads(attr(tool, "observation.output"))["error"] == "unknown_symbol"
    assert attr(tool, "observation.level") == "WARNING"
    assert attr(tool, "observation.status_message") == "unknown_symbol"


def test_the_trace_carries_versions_and_how_the_run_ended(spans):
    run(FakeClient(response(call("c1", "tcs")), answer("TCS is fine.")))
    root = spans()["fundamental_agent"]

    def meta(key):
        return json.loads(attr(root, f"trace.metadata.{key}"))

    assert meta("stopped_reason") == "answered"
    assert meta("steps") == "2"
    assert meta("model") == "test-model"
    assert meta("prompt_version") == PROMPT_VERSION
    assert meta("git_sha") == tracing.git_sha() != ""
    assert attr(root, "version") == PROMPT_VERSION
    assert attr(root, "observation.output") == "TCS is fine."  # strings stay raw


def test_an_llm_error_is_an_error_generation(spans):
    error = openai.APIConnectionError(request=httpx.Request("POST", "https://x"))
    result = run(FakeClient(error))
    by_name = spans()
    assert result.stopped_reason == "llm_error"
    assert attr(by_name["step 1"], "observation.level") == "ERROR"
    root = by_name["fundamental_agent"]
    assert json.loads(attr(root, "trace.metadata.stopped_reason")) == "llm_error"


def test_encrypted_reasoning_is_masked():
    item = {"type": "reasoning", "encrypted_content": "gAAAA...", "summary": []}
    assert tracing.to_jsonable([item])[0]["encrypted_content"] == "<encrypted>"


# ── Tracing never breaks the agent ────────────────────────────────────────────


def test_langfuse_down_the_run_still_completes(monkeypatch):
    # A real client and exporter whose server can't be reached (pytest-socket
    # blocks the socket too); the export fails on Langfuse's background thread
    tracing.set_client(enabled_client(monkeypatch, timeout=1))
    started = time.perf_counter()
    result = run(FakeClient(response(call("c1", "tcs")), answer()))
    tracing.flush()
    tracing.score(result.trace_id, "check", 1.0)
    tracing.get_client().shutdown()  # within the test, while sockets are still blocked
    assert result.trace_id is not None  # traced, not silently off
    assert result.stopped_reason == "answered"
    assert result.answer == "TCS is profitable."
    assert time.perf_counter() - started < 10


@pytest.mark.parametrize(
    "broken", ["start_as_current_observation", "start_observation"]
)
def test_a_tracing_error_never_reaches_the_agent(broken, caplog):
    client = mock.MagicMock()
    root = client.start_as_current_observation.return_value.__enter__.return_value
    failing = {
        "start_as_current_observation": client.start_as_current_observation,
        "start_observation": root.start_observation,
    }[broken]
    failing.side_effect = RuntimeError("langfuse exploded")
    tracing.set_client(client)

    with caplog.at_level(logging.WARNING, logger="agents.tracing"):
        result = run(FakeClient(response(call("c1", "tcs")), answer()))
    assert result.stopped_reason == "answered"
    assert len(result.tool_calls) == 1
    assert "the run continues" in caplog.text


def test_failing_flush_and_score_are_swallowed():
    client = mock.MagicMock()
    client.flush.side_effect = RuntimeError("down")
    client.create_score.side_effect = RuntimeError("down")
    tracing.set_client(client)
    tracing.flush()
    tracing.score("abc", "check", 1.0)


# ── Versions ──────────────────────────────────────────────────────────────────


def test_prompt_version_changes_with_the_prompt_or_a_tool_description():
    tools = agent_module.TOOL_DEFINITIONS
    assert prompt_version(SYSTEM_PROMPT, tools) == PROMPT_VERSION
    assert len(PROMPT_VERSION) == 12
    assert prompt_version(SYSTEM_PROMPT + " ", tools) != PROMPT_VERSION
    edited = [dict(tools[0], description=tools[0]["description"] + "!"), *tools[1:]]
    assert prompt_version(SYSTEM_PROMPT, edited) != PROMPT_VERSION


# ── scripts/ask.py flushes before exiting ─────────────────────────────────────


@pytest.mark.parametrize("fails", [False, True])
def test_ask_flushes_even_when_the_run_fails(monkeypatch, fails):
    def fake_run_agent(question):
        if fails:
            raise RuntimeError("boom")
        return run(FakeClient(answer()))

    flush = mock.Mock()
    monkeypatch.setattr(ask, "run_agent", fake_run_agent)
    monkeypatch.setattr(ask.tracing, "flush", flush)
    monkeypatch.setattr(ask, "setup_logging", lambda: None)
    monkeypatch.setattr("sys.argv", ["ask", "How is TCS?"])
    if fails:
        with pytest.raises(RuntimeError):
            ask.main()
    else:
        assert ask.main() == 0
    flush.assert_called_once()
