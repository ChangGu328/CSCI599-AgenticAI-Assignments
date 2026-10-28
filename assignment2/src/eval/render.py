"""Markdown tables for `docs/evaluation.md`, rendered from an M9a run report.

`docs/evaluation.md` carries the rendered block between `BEGIN_MARKER` and
`END_MARKER`, after a line naming the report (`Report: <path>`).
`tests/app/test_eval_doc.py` re-renders that report and fails if the block differs,
so the published numbers cannot drift from the recorded run.

    uv run --frozen python -m src.eval.render <report path>
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from src.eval.judges import JUDGE_PROVIDERS, METRICS

BEGIN_MARKER: Final = "<!-- BEGIN m9a-results (rendered by src.eval.render; do not edit) -->"
END_MARKER: Final = "<!-- END m9a-results -->"
JUDGE_LABEL: Final = {"anthropic": "Anthropic judge", "openai": "OpenAI judge"}


def _num(value: Any, digits: int = 3) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _usd(value: Any) -> str:
    return "-" if value is None else f"${float(value):.4f}"


def _ids(values: Sequence[str]) -> str:
    return ", ".join(values) if values else "none"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return lines


def ragas_table(summary: Mapping[str, Any]) -> list[str]:
    """Headline RAGAS numbers of one configuration under both judges."""
    rows = []
    for metric, label in METRICS.items():
        for judge in JUDGE_PROVIDERS:
            item = summary["quality"][judge]["metrics"][metric]
            primary = " (primary)" if judge == summary["primary_judge"] else ""
            rows.append(
                [
                    label,
                    JUDGE_LABEL[judge] + primary,
                    _num(item["mean"]),
                    str(item["n"]),
                    _num(item["conservative_mean"]),
                    _ids(item["nan_ids"]),
                    _ids(item["failed_ids"]),
                ]
            )
    return _table(
        ["Metric", "Judge", "Mean", "n", "Conservative mean", "NaN IDs", "Failed IDs"], rows
    )


def by_type_table(summary: Mapping[str, Any]) -> list[str]:
    rows = [
        [kind, str(values["questions"]), *(_num(values[m]) for m in METRICS)]
        for kind, values in summary["quality_by_question_type_primary_judge"].items()
    ]
    return _table(["Question type", "Questions", *METRICS.values()], rows)


def comparison_table(report: Mapping[str, Any]) -> list[str]:
    rows = []
    for configuration in report["configurations"]:
        summary = report["summary_by_configuration"][configuration]
        for judge in JUDGE_PROVIDERS:
            quality = summary["quality"][judge]
            means = [_num(quality["metrics"][m]["mean"]) for m in METRICS]
            mark = " (self)" if quality["self_judged"] else ""
            rows.append([f"`{configuration}`", JUDGE_LABEL[judge] + mark, *means])
    return _table(["Configuration", "Judge", *METRICS.values()], rows)


def cost_latency_table(report: Mapping[str, Any]) -> list[str]:
    rows = []
    for configuration in report["configurations"]:
        s = report["summary_by_configuration"][configuration]
        cost = s["answer_cost_usd"]
        latency = s["local_latency_seconds"]
        rows.append(
            [
                f"`{configuration}`",
                f"{s['answered']}/{s['questions']}",
                str(len(s["refusals"])),
                _usd(cost["per_query_mean"]),
                _usd(cost["per_query_max"]),
                _num(latency["turn"]["p50"], 1),
                _num(latency["turn"]["p95"], 1),
                _num(latency["first_token"]["p50"], 1),
                _num(s["label_hits"]["section_hit_rate"], 2),
                _num(s["contexts_per_answer_mean"], 1),
                ", ".join(f"{k} {v}" for k, v in sorted(s["failed_provider_attempts"].items()))
                or "none",
            ]
        )
    return _table(
        [
            "Configuration",
            "Answered",
            "Refusals",
            "Cost per query (mean)",
            "Cost per query (max)",
            "Turn s p50",
            "Turn s p95",
            "First token s p50",
            "Section hit rate",
            "Contexts per answer",
            "Failed provider attempts",
        ],
        rows,
    )


def call_site_table(report: Mapping[str, Any]) -> list[str]:
    rows = []
    for configuration in report["configurations"]:
        for site, item in report["call_sites_by_configuration"][configuration].items():
            providers = ", ".join(f"{p} {n}" for p, n in sorted(item["providers"].items()))
            rows.append(
                [
                    f"`{configuration}`",
                    f"`{site}`",
                    str(item["calls"]),
                    providers or "-",
                    _usd(item["cost_per_call_usd"]),
                    _num(item["seconds_p50"], 1),
                ]
            )
    return _table(
        ["Configuration", "Call site", "Calls", "Answered by", "Cost per call", "Call s p50"],
        rows,
    )


def routing_table(report: Mapping[str, Any]) -> list[str]:
    routing = report["routing_distribution_routed_only"]
    rows = [[f"`{rule}`", str(count)] for rule, count in routing["first_attempt_by_rule"].items()]
    lines = _table(["Rule (first attempt)", "Route decisions"], rows)
    providers = ", ".join(
        f"{p} {n}" for p, n in sorted(routing["successful_calls_by_provider"].items())
    )
    lines += [
        "",
        f"- Successful calls by provider: {providers or 'none'}.",
        f"- Fallback decisions: {routing['fallback_decisions']}.",
        f"- Rules that never fired: {_ids([f'`{r}`' for r in routing['rules_never_fired']])}.",
    ]
    return lines


def render(report: Mapping[str, Any], report_path: str) -> str:
    routed = report["summary_by_configuration"]["routed"]
    faith = routed["quality"][routed["primary_judge"]]["faithfulness_without_refusals"]
    lines = [
        BEGIN_MARKER,
        "",
        f"Report: `{report_path}` (questions SHA-256 `{report['questions_sha256'][:12]}...`, "
        f"commit `{report['started']['git_commit'][:12]}`, worktree dirty: "
        f"{report['started']['worktree_dirty']}; passed: {report['passed']}; spent "
        f"{_usd(report['spent_usd'])} of a {_usd(report['cap_usd'])} cap; Tavily calls: "
        f"{report['tavily_calls']}).",
        "",
        "#### RAGAS, routed configuration (the deployed system)",
        "",
        *ragas_table(routed),
        "",
        f"- Refusals: {len(routed['refusals'])} ({_ids(routed['refusals'])}). Faithfulness "
        f"without refusals, primary judge: {_num(faith['mean'])} (n = {faith['n']}).",
        f"- Failed samples: {len(routed['failed'])}.",
        "",
        "#### By question type (routed, primary judge)",
        "",
        *by_type_table(routed),
        "",
        "#### Quality by configuration",
        "",
        *comparison_table(report),
        "",
        "#### Cost and local latency by configuration",
        "",
        *cost_latency_table(report),
        "",
        "#### Cost and time per call site",
        "",
        *call_site_table(report),
        "",
        "#### Routing in the routed configuration",
        "",
        *routing_table(report),
        "",
        END_MARKER,
    ]
    return "\n".join(lines) + "\n"


def rendered_block(document: str) -> tuple[str, str] | None:
    """(report path, block) from a document, or None when it has no rendered block."""
    if BEGIN_MARKER not in document:
        return None
    start = document.index(BEGIN_MARKER)
    end = document.index(END_MARKER, start) + len(END_MARKER)
    block = document[start:end] + "\n"
    line = next(text for text in block.splitlines() if text.startswith("Report: `"))
    return line.split("`")[1], block


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 1:
        print("usage: python -m src.eval.render <report path>", file=sys.stderr)
        return 2
    path = Path(args[0])
    print(render(json.loads(path.read_text(encoding="utf-8")), args[0]), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
