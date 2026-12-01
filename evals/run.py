"""
Run Agent 1's evaluation set against the real model (manual or scheduled; not in CI).

    make eval                        every case, 3 runs each
    make eval CASE=q3_vague_bank     one case
    make eval-baseline               the same, then save it as the new baseline

Each case runs 3 times, because the same question can get different answers:
3/3 is a result, 1/1 is luck. The output is the pass rate of every case and
every check, the failures with links to their traces, and the change against
the committed baseline. Every check's result is also attached to the run's
Langfuse trace as a score (1 = pass), and all the runs share one session.

Results go to evals/fundamental/results/latest.json (not committed);
--save-baseline also writes baseline.json, which is committed so that every
prompt change can be compared with it.
"""

import argparse
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from agents import tracing
from agents.fundamental.agent import PROMPT_VERSION, run_agent
from config.logging_config import setup_logging
from config.settings import settings
from evals.checks import Case, load_cases, run_checks

HERE = Path(__file__).resolve().parent / "fundamental"
CASES = HERE / "cases.yaml"
LATEST = HERE / "results" / "latest.json"
BASELINE = HERE / "baseline.json"
REPEATS = 3

# Column order in the table; "-" where a case doesn't use a check
CHECK_ORDER = [
    "stopped_reason",
    "must_call",
    "must_not_call",
    "must_contain",
    "must_not_contain",
    "facts",
    "grounded_numbers",
]


def run_case(case: Case, repeat: int, repeats: int, session_id: str) -> dict:
    result = run_agent(
        case.question,
        session_id=session_id,
        trace_metadata={"eval_case": case.id, "eval_repeat": f"{repeat}/{repeats}"},
    )
    checks = run_checks(case, result)
    passed = all(c.passed for c in checks)
    for c in checks:
        tracing.score(result.trace_id, f"eval.{c.name}", float(c.passed), c.detail)
    tracing.score(result.trace_id, "eval.passed", float(passed), case.id)
    return {
        "case": case.id,
        "repeat": repeat,
        "passed": passed,
        "stopped_reason": result.stopped_reason,
        "checks": [c.model_dump() for c in checks],
        "answer": result.answer,
        "error": result.error,
        "tool_calls": [
            {"name": c.name, "arguments": c.arguments, "error": c.error}
            for c in result.tool_calls
        ],
        "tokens": result.usage.model_dump(),
        "trace_id": result.trace_id,
    }


def summarise(cases: list[Case], runs: list[dict]) -> dict:
    by_case: dict[str, dict] = {}
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for case in cases:
        if case.skip_reason:
            by_case[case.id] = {"skipped": case.skip_reason}
            continue
        mine = [r for r in runs if r["case"] == case.id]
        checks: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for r in mine:
            for c in r["checks"]:
                for tally in (checks[c["name"]], totals[c["name"]]):
                    tally[0] += c["passed"]
                    tally[1] += 1
        by_case[case.id] = {
            "passed": sum(r["passed"] for r in mine),
            "runs": len(mine),
            "checks": dict(checks),
        }
    ran = [v for v in by_case.values() if "runs" in v]
    return {
        "cases": by_case,
        "checks": dict(totals),
        "overall": [sum(v["passed"] for v in ran), sum(v["runs"] for v in ran)],
    }


def _rate(tally: list[int] | None) -> str:
    return f"{tally[0]}/{tally[1]}" if tally else "-"


def table(summary: dict) -> str:
    width = max(len(c) for c in summary["cases"]) + 2
    head = f"{'case':<{width}}{'passed':<8}" + "".join(
        f"{name:<{len(name) + 2}}" for name in CHECK_ORDER
    )
    lines = [head, "-" * len(head)]
    for case_id, s in summary["cases"].items():
        if "skipped" in s:
            lines.append(f"{case_id:<{width}}skipped: {s['skipped']}")
            continue
        lines.append(
            f"{case_id:<{width}}{_rate([s['passed'], s['runs']]):<8}"
            + "".join(
                f"{_rate(s['checks'].get(name)):<{len(name) + 2}}"
                for name in CHECK_ORDER
            )
        )
    lines.append("-" * len(head))
    lines.append(
        f"{'all checks':<{width}}{_rate(summary['overall']):<8}"
        + "".join(
            f"{_rate(summary['checks'].get(name)):<{len(name) + 2}}"
            for name in CHECK_ORDER
        )
    )
    return "\n".join(lines)


def failures(runs: list[dict]) -> str:
    lines = []
    for r in runs:
        for c in r["checks"]:
            if not c["passed"]:
                url = tracing.trace_url(r["trace_id"]) or r["trace_id"] or "no trace"
                lines.append(f"  {r['case']} #{r['repeat']} {c['name']}: {c['detail']}")
                lines.append(f"      trace: {url}")
    return "\n".join(lines) if lines else "  none"


def compare(summary: dict, baseline: dict) -> str:
    lines = [
        f"against the baseline ({baseline['git_sha']}, prompt {baseline['prompt_version']}):"
    ]
    for case_id, now in summary["cases"].items():
        before = baseline["summary"]["cases"].get(case_id)
        if "runs" not in now or not before or "runs" not in before:
            continue
        a, b = before["passed"] / before["runs"], now["passed"] / now["runs"]
        mark = "better" if b > a else "WORSE" if b < a else "same"
        lines.append(
            f"  {case_id}: {before['passed']}/{before['runs']} -> "
            f"{now['passed']}/{now['runs']}  {mark}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--case", action="append", help="run only this case id")
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument("--save-baseline", action="store_true")
    args = parser.parse_args(argv)

    setup_logging()
    cases = load_cases(CASES)
    if args.case:
        unknown = set(args.case) - {c.id for c in cases}
        if unknown:
            print(f"unknown case ids: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 2
        cases = [c for c in cases if c.id in args.case]

    started = datetime.now(UTC)
    session_id = f"eval-{started:%Y%m%d-%H%M%S}-{tracing.git_sha()}"
    runs = []
    try:
        for case in cases:
            if case.skip_reason:
                print(f"{case.id}: skipped ({case.skip_reason})")
                continue
            for repeat in range(1, args.repeats + 1):
                run = run_case(case, repeat, args.repeats, session_id)
                runs.append(run)
                failed = [c["name"] for c in run["checks"] if not c["passed"]]
                print(
                    f"{case.id} #{repeat}: "
                    + ("pass" if run["passed"] else f"FAIL ({', '.join(failed)})")
                )
    finally:
        tracing.flush()

    summary = summarise(cases, runs)
    results = {
        "created_at": started.isoformat(timespec="seconds"),
        "git_sha": tracing.git_sha(),
        "prompt_version": PROMPT_VERSION,
        "model": settings.OPENAI_MODEL,
        "repeats": args.repeats,
        "session_id": session_id,
        "summary": summary,
        "runs": runs,
    }
    LATEST.parent.mkdir(exist_ok=True)
    LATEST.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")

    print(
        f"\nAgent 1 eval: {args.repeats} runs per case, model {settings.OPENAI_MODEL}, "
        f"prompt {PROMPT_VERSION}, commit {tracing.git_sha()}\n"
    )
    print(table(summary))
    print("\nfailures:\n" + failures(runs))
    if BASELINE.exists() and not args.save_baseline:
        print("\n" + compare(summary, json.loads(BASELINE.read_text())))
    if args.save_baseline:
        BASELINE.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
        print(f"\nsaved the baseline: {BASELINE.relative_to(HERE.parent.parent)}")
    print(
        f"\nresults: {LATEST.relative_to(HERE.parent.parent)}; Langfuse session {session_id}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
