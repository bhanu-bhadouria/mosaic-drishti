"""
Agent 1's loop: the model decides what happens; this code decides whether it may continue.

    send question + tools
    loop:
        the model replies
        no tool calls -> that's the answer, stop
        else run every tool call, append the results, go round again

State is the input list, sent in full every turn (store=False): the
conversation lives in this process, not on OpenAI's servers. Each turn
appends all of response.output (including any reasoning items) and then one
function_call_output per call_id, in order, so no call is ever left open.

Budgets stop the ways an agent fails without crashing: max_steps model calls,
a guard against repeating the same call, and LLM errors after the client's own
retries. Every run ends with a stopped_reason, and run_agent() never raises.

Each run is also a trace (agents/tracing.py): one generation per model call
and one tool observation per tool call, tagged with the git commit and the
prompt version, so "did this prompt change help?" can be answered.
"""

import hashlib
import json
import logging
import time
from collections import Counter
from typing import Any, Literal

import openai
from pydantic import BaseModel, Field, ValidationError

from agents import tracing
from agents.fundamental.prompts import SYSTEM_PROMPT
from agents.tools.registry import AGENT_1_TOOLS, call_tool, to_openai_tools
from agents.tools.schemas import ToolError
from config.settings import settings

logger = logging.getLogger(__name__)

StoppedReason = Literal[
    "answered",
    "incomplete",
    "max_steps",
    "repeated_calls",
    "llm_error",
    "internal_error",
]

# The third identical call (same tool, same arguments) stops the run
MAX_IDENTICAL_CALLS = 3
REPEAT_NOTE = (
    "You already called this tool with these arguments; "
    "use the earlier result or try something different."
)

# Agent 1 sees, and may call, only its own tools, however large the registry grows
TOOLS = {spec.name: spec for spec in AGENT_1_TOOLS}
TOOL_DEFINITIONS = to_openai_tools(AGENT_1_TOOLS)


def prompt_version(system_prompt: str, tool_definitions: list[dict]) -> str:
    """A short hash of everything the model is told: the policy and the tool definitions."""
    text = system_prompt + json.dumps(tool_definitions, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


PROMPT_VERSION = prompt_version(SYSTEM_PROMPT, TOOL_DEFINITIONS)


class ToolCallRecord(BaseModel):
    step: int = Field(description="The model call that requested this tool call.")
    name: str
    arguments: str = Field(description="The arguments as the model sent them (JSON).")
    error: str | None = Field(
        description="The ToolError code, if the tool returned one."
    )
    output: str = Field(description="What the model was sent back (JSON).")
    duration_ms: int


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0


class AgentResult(BaseModel):
    answer: str | None = Field(description="The final answer; None unless answered.")
    stopped_reason: StoppedReason
    steps: int = Field(description="Model calls that returned a response.")
    tool_calls: list[ToolCallRecord]
    usage: Usage = Field(description="Tokens summed across all model calls.")
    error: str | None = Field(
        default=None, description="Why the run stopped, when it wasn't answered."
    )
    trace_id: str | None = Field(
        default=None, description="The run's Langfuse trace; None when tracing is off."
    )


# ── Logging: one INFO line per step for the terminal (the trace has the detail) ─


def _log_step(step: int, records: list[ToolCallRecord], usage: Any) -> None:
    tools = ", ".join(
        f"{r.name}" + (f" -> {r.error}" if r.error else "") for r in records
    )
    logger.info(
        "agent step %d: %s | tokens in=%s out=%s",
        step,
        tools or "answer",
        getattr(usage, "input_tokens", "?"),
        getattr(usage, "output_tokens", "?"),
    )


# ── Helpers ───────────────────────────────────────────────────────────────────


def _call_key(name: str, arguments: str) -> tuple[str, str]:
    """(name, arguments) with the JSON normalised, so whitespace or key order don't hide a repeat."""
    try:
        return name, json.dumps(json.loads(arguments), sort_keys=True)
    except (TypeError, ValueError):
        return name, arguments


def _why_incomplete(response: Any) -> str | None:
    """Why a reply can't be used, or None if it can.

    A reply that isn't status "completed" (e.g. cut off at max_output_tokens),
    or that has no tool calls and no visible text (e.g. only reasoning), must
    never be passed off as an answer.
    """
    status = getattr(response, "status", None)
    if status != "completed":
        details = getattr(response, "incomplete_details", None)
        error = getattr(response, "error", None)
        if getattr(details, "reason", None):
            cause = f": {details.reason}"
        elif error is not None:
            cause = f": {error.code}: {error.message}"
        else:
            cause = ""
        return f"The model's reply was not completed (status {status}{cause})."
    has_calls = any(item.type == "function_call" for item in response.output)
    if not has_calls and not (response.output_text or "").strip():
        return "The model stopped without tool calls or any answer text."
    return None


def _parse_arguments(arguments: str) -> Any:
    """The call's arguments as JSON for the trace, or the raw text if they aren't JSON."""
    try:
        return json.loads(arguments)
    except (TypeError, ValueError):
        return arguments


def _usage_details(usage: Any) -> dict[str, int] | None:
    if usage is None:
        return None
    return {"input": usage.input_tokens, "output": usage.output_tokens}


def _error_code(output: str) -> str | None:
    try:
        return ToolError.model_validate_json(output).error
    except ValidationError:
        return None


def _new_client() -> openai.OpenAI:
    return openai.OpenAI(
        timeout=settings.AGENT_TIMEOUT_SECONDS, max_retries=settings.AGENT_MAX_RETRIES
    )


# ── The loop ──────────────────────────────────────────────────────────────────


class _Run:
    """What the run has done so far, so any exit can report it."""

    def __init__(self, trace: tracing.RunTrace) -> None:
        self.trace = trace
        self.steps = 0
        self.tool_calls: list[ToolCallRecord] = []
        self.usage = Usage()

    def result(
        self,
        stopped_reason: StoppedReason,
        answer: str | None = None,
        error: str | None = None,
    ) -> AgentResult:
        logger.info(
            "agent stopped: %s after %d steps, %d tool calls, tokens in=%d out=%d",
            stopped_reason,
            self.steps,
            len(self.tool_calls),
            self.usage.input_tokens,
            self.usage.output_tokens,
        )
        return AgentResult(
            answer=answer,
            stopped_reason=stopped_reason,
            steps=self.steps,
            tool_calls=self.tool_calls,
            usage=self.usage,
            error=error,
            trace_id=self.trace.trace_id,
        )


def run_agent(
    question: str,
    *,
    client: Any = None,
    model: str | None = None,
    max_steps: int = 8,
    session_id: str | None = None,
    trace_metadata: dict[str, str] | None = None,
) -> AgentResult:
    """Answer one research question with Agent 1's tools. Never raises.

    session_id groups traces in Langfuse (e.g. one eval run); trace_metadata
    adds short string tags to the trace (e.g. the eval case).
    """
    model = model or settings.OPENAI_MODEL
    with tracing.trace_run(
        "fundamental_agent",
        input={"question": question},
        version=PROMPT_VERSION,
        session_id=session_id,
        metadata={
            **(trace_metadata or {}),
            "model": model,
            "git_sha": tracing.git_sha(),
            "prompt_version": PROMPT_VERSION,
            "max_steps": str(max_steps),
        },
    ) as trace:
        run = _Run(trace)
        try:
            result = _loop(run, question, client, model, max_steps)
        except Exception:
            logger.exception("agent failed unexpectedly")
            result = run.result(
                "internal_error", error="The agent hit an unexpected error."
            )
        trace.finish(
            output=result.answer if result.answer is not None else result.error,
            metadata={
                "stopped_reason": result.stopped_reason,
                "steps": str(result.steps),
            },
        )
    return result


def _loop(
    run: _Run, question: str, client: Any, model: str, max_steps: int
) -> AgentResult:
    if max_steps < 1:
        return run.result("max_steps", error="max_steps must be at least 1.")
    if not model:
        return run.result(
            "llm_error", error="No model configured: set OPENAI_MODEL in .env."
        )
    if client is None:
        try:
            client = _new_client()
        except openai.OpenAIError as e:  # e.g. no API key
            return run.result(
                "llm_error", error=f"Could not create the OpenAI client: {e}"
            )

    input_list: list[Any] = [{"role": "user", "content": question}]
    seen: Counter[tuple[str, str]] = Counter()

    for step in range(1, max_steps + 1):
        # The trace shows exactly what the model saw: the policy, then the input
        generation = run.trace.generation(
            f"step {step}",
            model=model,
            input=[{"role": "system", "content": SYSTEM_PROMPT}, *input_list],
        )
        try:
            response = client.responses.create(
                model=model,
                instructions=SYSTEM_PROMPT,  # not carried between requests: send every time
                input=input_list,
                tools=TOOL_DEFINITIONS,
                store=False,
            )
        except openai.APIError as e:  # after the client's own retries
            logger.error("agent step %d: LLM call failed: %r", step, e)
            generation.end(level="ERROR", status_message=str(e))
            return run.result("llm_error", error=f"The language model call failed: {e}")

        run.steps = step
        if response.usage is not None:
            run.usage.input_tokens += response.usage.input_tokens
            run.usage.output_tokens += response.usage.output_tokens

        incomplete = _why_incomplete(response)
        generation.end(
            output=response.output,
            usage_details=_usage_details(response.usage),
            level="WARNING" if incomplete else None,
            status_message=incomplete,
        )
        if incomplete:  # a cut-off or empty reply is never an answer
            _log_step(step, [], response.usage)
            return run.result("incomplete", error=incomplete)

        # Everything the model returned goes back, reasoning items included
        input_list += response.output
        calls = [item for item in response.output if item.type == "function_call"]
        if not calls:
            _log_step(step, [], response.usage)
            return run.result("answered", answer=response.output_text)

        if step == max_steps:  # these results could never be used
            _log_step(step, [], response.usage)
            return run.result(
                "max_steps",
                error=f"Stopped after {max_steps} model calls without a final answer.",
            )

        keys = [_call_key(c.name, c.arguments) for c in calls]
        repeated = [
            k for k, n in (seen + Counter(keys)).items() if n >= MAX_IDENTICAL_CALLS
        ]
        if repeated:
            name, arguments = repeated[0]
            return run.result(
                "repeated_calls",
                error=f"{name} was called {MAX_IDENTICAL_CALLS} times with {arguments}.",
            )

        records = _run_tool_calls(run.trace, step, calls, keys, seen, input_list)
        run.tool_calls += records
        _log_step(step, records, response.usage)

    raise AssertionError(
        "unreachable: the last step always returns"
    )  # pragma: no cover


def _run_tool_calls(
    trace: tracing.RunTrace,
    step: int,
    calls: list[Any],
    keys: list[tuple[str, str]],
    seen: Counter[tuple[str, str]],
    input_list: list[Any],
) -> list[ToolCallRecord]:
    """Run every call in order and append exactly one output per call_id, whatever the tool returned."""
    records = []
    for call, key in zip(calls, keys, strict=True):
        seen[key] += 1
        span = trace.tool(
            call.name,
            input=_parse_arguments(call.arguments),
            metadata={"step": step, "call_id": call.call_id},
        )
        started = time.perf_counter()
        output = call_tool(call.name, call.arguments, tools=TOOLS)
        duration_ms = round((time.perf_counter() - started) * 1000)
        error = _error_code(output)
        if seen[key] > 1:
            output = json.dumps({"warning": REPEAT_NOTE, "result": json.loads(output)})
        # call_tool always returns JSON; the span gets what the model was sent
        span.end(
            output=json.loads(output),
            level="WARNING" if error else None,
            status_message=error,
        )
        records.append(
            ToolCallRecord(
                step=step,
                name=call.name,
                arguments=call.arguments,
                error=error,
                output=output,
                duration_ms=duration_ms,
            )
        )
        input_list.append(
            {"type": "function_call_output", "call_id": call.call_id, "output": output}
        )
    return records
