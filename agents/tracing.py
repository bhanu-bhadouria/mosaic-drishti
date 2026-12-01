"""
Traces of agent runs, in self-hosted Langfuse.

One run is one trace, shaped like a tree:

    agent       fundamental_agent    question -> answer; stopped_reason, steps,
    │                                model, git SHA, prompt_version
    ├── generation  step 1           the exact input the model saw, its output, tokens
    ├── tool        resolve_symbol   arguments -> result, error code
    └── generation  step 2

Three rules:
- Tracing never breaks the agent. Every call into Langfuse is guarded: a
  failure is logged as a warning and the run carries on. Export happens on a
  background thread, so a server that is down only loses the trace.
- Off unless configured: with tracing disabled (the unit tests do this) or no
  keys, there is no client, nothing is serialised and nothing touches the network.
- Data leaves in batches: a short-lived process must call flush() before it
  exits, or its traces are lost.

Logs stay as they are: traces are for investigating a run, logs for the terminal.
"""

import functools
import logging
import subprocess
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any

from config.settings import settings

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent

_UNSET = object()
_client: Any = _UNSET


# ── The client ────────────────────────────────────────────────────────────────


def get_client() -> Any:
    """The Langfuse client, created on first use; None when tracing is off."""
    global _client
    if _client is _UNSET:
        _client = _new_client()
    return _client


def set_client(client: Any) -> None:
    """Use this client (or None for no tracing). For tests and tools."""
    global _client
    _client = client


def _new_client() -> Any:
    if not settings.LANGFUSE_TRACING_ENABLED:
        return None
    if not (settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY):
        logger.info(
            "Tracing off: LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY aren't set."
        )
        return None
    try:
        from langfuse import Langfuse

        return Langfuse(
            public_key=settings.LANGFUSE_PUBLIC_KEY,
            secret_key=settings.LANGFUSE_SECRET_KEY,
            base_url=settings.LANGFUSE_BASE_URL,
            timeout=settings.LANGFUSE_TIMEOUT_SECONDS,
        )
    except Exception:
        logger.warning(
            "Tracing off: the Langfuse client could not be created.", exc_info=True
        )
        return None


def _guarded(what: str, fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Call into Langfuse; on any failure log a warning and return None."""
    try:
        return fn(*args, **kwargs)
    except Exception:
        logger.warning("Tracing: %s failed; the run continues.", what, exc_info=True)
        return None


def flush() -> None:
    """Send everything queued. Call before a short-lived process exits."""
    client = get_client()
    if client is not None:
        _guarded("flush", client.flush)


def trace_url(trace_id: str | None) -> str | None:
    """A link to the trace in the Langfuse UI, or None."""
    client = get_client()
    if client is None or not trace_id:
        return None
    return _guarded("trace url", client.get_trace_url, trace_id=trace_id)


def score(
    trace_id: str | None, name: str, value: float, comment: str | None = None
) -> None:
    """Attach a numeric score (e.g. an eval check, 1.0 = pass) to a trace."""
    client = get_client()
    if client is not None and trace_id:
        _guarded(
            f"score {name}",
            client.create_score,
            trace_id=trace_id,
            name=name,
            value=value,
            data_type="NUMERIC",
            comment=comment,
        )


# ── Versions: which code and which prompt produced a trace ────────────────────


@functools.cache
def git_sha() -> str:
    """The commit this process runs, with "+dirty" if tracked files have changed."""
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        ).stdout.strip()
        changed = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        ).stdout.strip()
        return sha + ("+dirty" if changed else "")
    except Exception:
        return "unknown"


# ── Serialising what the model and tools saw ─────────────────────────────────


def to_jsonable(value: Any) -> Any:
    """SDK objects, dicts and lists as plain JSON values. Encrypted reasoning is
    opaque to a reader, so it's replaced by a marker to keep traces readable."""
    if isinstance(value, dict):
        return {
            k: ("<encrypted>" if k == "encrypted_content" and v else to_jsonable(v))
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [to_jsonable(v) for v in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    if hasattr(value, "model_dump"):
        return to_jsonable(value.model_dump(mode="json", exclude_none=True))
    if hasattr(value, "__dict__"):
        return to_jsonable(vars(value))
    return str(value)


# ── Observations ──────────────────────────────────────────────────────────────


class Observation:
    """One node in the trace. With tracing off, every method does nothing."""

    def __init__(self, observation: Any = None) -> None:
        self._observation = observation

    def end(self, **fields: Any) -> None:
        """Record the result (output=, metadata=, level=, usage_details=, ...) and close."""
        if self._observation is None:
            return
        _guarded("update", self._update, fields)
        _guarded("end", self._observation.end)

    def _update(self, fields: dict[str, Any]) -> None:
        for key in ("input", "output"):
            if key in fields:
                fields[key] = to_jsonable(fields[key])
        self._observation.update(**{k: v for k, v in fields.items() if v is not None})


class RunTrace(Observation):
    """The root of one agent run: start children from it, finish it at the end."""

    @property
    def trace_id(self) -> str | None:
        trace_id = _guarded("trace id", getattr, self._observation, "trace_id", None)
        return trace_id if isinstance(trace_id, str) else None

    def generation(self, name: str, *, model: str, input: Any) -> Observation:
        return self._child(name, "generation", model=model, input=input)

    def tool(
        self, name: str, *, input: Any, metadata: dict | None = None
    ) -> Observation:
        return self._child(name, "tool", input=input, metadata=metadata)

    def _child(self, name: str, as_type: str, **fields: Any) -> Observation:
        if self._observation is None:
            return Observation()
        child = _guarded(
            f"start {name}",
            lambda: self._observation.start_observation(
                name=name,
                as_type=as_type,
                **{k: to_jsonable(v) for k, v in fields.items() if v is not None},
            ),
        )
        return Observation(child)

    def finish(self, *, output: Any, metadata: dict[str, str]) -> None:
        """Set the run's output and its outcome (e.g. stopped_reason) on the trace."""
        if self._observation is None:
            return

        def _set_trace_metadata() -> None:
            # Still inside the root's context: this tags the root, i.e. the trace
            from langfuse import propagate_attributes

            with propagate_attributes(metadata=metadata):
                pass

        _guarded("trace metadata", _set_trace_metadata)
        _guarded("update", self._update, {"output": output, "metadata": metadata})


@contextmanager
def trace_run(
    name: str,
    *,
    input: Any,
    version: str,
    metadata: dict[str, str],
    session_id: str | None = None,
) -> Iterator[RunTrace]:
    """One agent run as a trace. Yields a RunTrace that does nothing when tracing is off.

    metadata goes on the trace (filterable in Langfuse), so its values are
    short strings; version is the prompt version, Langfuse's version field.
    """
    client = get_client()
    stack = ExitStack()
    root = None
    if client is not None:
        try:
            from langfuse import propagate_attributes

            root = stack.enter_context(
                client.start_as_current_observation(
                    name=name,
                    as_type="agent",
                    input=to_jsonable(input),
                    version=version,
                )
            )
            stack.enter_context(
                propagate_attributes(
                    trace_name=name,
                    version=version,
                    metadata=metadata,
                    session_id=session_id,
                )
            )
        except Exception:
            logger.warning(
                "Tracing: could not start the trace; the run continues.", exc_info=True
            )
            _guarded("cleanup", stack.close)
            stack, root = ExitStack(), None
    try:
        yield RunTrace(root)
    finally:
        _guarded("closing the trace", stack.close)
