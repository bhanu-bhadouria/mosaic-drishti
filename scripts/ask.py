"""
Ask Agent 1 one question against the real model (manual check, not in CI).

    make ask Q="How profitable is TCS compared to last year?"

Prints the answer, why the run stopped, every tool call, and the token totals.
Needs OPENAI_API_KEY and OPENAI_MODEL in .env, and an ingested database.
With Langfuse running (make langfuse-up), the run is also a trace: its link is printed.
"""

import sys

from agents import tracing
from agents.fundamental.agent import AgentResult, run_agent
from config.logging_config import setup_logging


def report(question: str, result: AgentResult) -> str:
    lines = [f"Q: {question}", "", result.answer or "(no answer)", ""]
    lines.append(
        f"stopped_reason: {result.stopped_reason}  ({result.steps} model calls)"
    )
    if result.error:
        lines.append(f"error: {result.error}")
    lines.append("tool calls:")
    for r in result.tool_calls:
        status = f"  -> {r.error}" if r.error else ""
        lines.append(
            f"  step {r.step}: {r.name} {r.arguments} ({r.duration_ms} ms){status}"
        )
    if not result.tool_calls:
        lines.append("  (none)")
    lines.append(
        f"tokens: {result.usage.input_tokens} in, {result.usage.output_tokens} out"
    )
    if result.trace_id is None:
        lines.append("trace: (tracing off)")
    else:
        url = tracing.trace_url(result.trace_id)
        lines.append(
            f"trace: {url or result.trace_id + ' (Langfuse unreachable: no link)'}"
        )
    return "\n".join(lines)


def main() -> int:
    question = " ".join(sys.argv[1:]).strip()
    if not question:
        print('Usage: make ask Q="your question"')
        return 2
    setup_logging()
    try:
        result = run_agent(question)
        print("\n" + report(question, result))
    finally:
        tracing.flush()  # traces are sent in the background: a short run must wait for them
    return 0 if result.stopped_reason == "answered" else 1


if __name__ == "__main__":
    sys.exit(main())
