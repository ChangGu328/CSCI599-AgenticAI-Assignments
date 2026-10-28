"""Markdown tables for the live latency and cost sections of `docs/evaluation.md` (M9b).

The block between `BEGIN_MARKER` and `END_MARKER` is rendered from the M9b evidence
files it names on its first lines: the live run of the frozen set
(`src.eval.live_latency --online`) and the summary of the live runs M8 kept
(`src.eval.live_latency --from-records`). `tests/app/test_eval_doc.py` re-renders
it and fails if the block differs.

    uv run --frozen python -m src.eval.live_render <live run report> <records summary>
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

BEGIN_MARKER: Final = "<!-- BEGIN m9b-live (rendered by src.eval.live_render; do not edit) -->"
END_MARKER: Final = "<!-- END m9b-live -->"
# (field, label, divisor to seconds or None to keep milliseconds)
LATENCY_ROWS: Final = (
    ("client_ttft_s", "Time to first token, client (s)", 1.0),
    ("client_total_s", "Total, client (s)", 1.0),
    ("server_ttft_ms", "Time to first token, server (s)", 1000.0),
    ("server_total_ms", "Total, server (s)", 1000.0),
    ("llm_ms", "LLM calls (s)", 1000.0),
    ("retrieval_ms", "Retrieval (ms)", None),
    ("web_ms", "Web search and extract (s)", 1000.0),
    ("other_ms", "Everything else (s)", 1000.0),
)
SHARE_PARTS: Final = (
    ("llm_ms", "LLM calls"),
    ("retrieval_ms", "retrieval"),
    ("web_ms", "web"),
    ("tool_ms", "other tools"),
    ("other_ms", "everything else"),
)


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return lines


def _num(value: Any, divisor: float | None, digits: int = 2) -> str:
    if value is None:
        return "-"
    number = float(value) / divisor if divisor else float(value)
    return f"{number:.{digits if divisor else 0}f}"


def _usd(value: Any, digits: int = 4) -> str:
    return "-" if value is None else f"${float(value):.{digits}f}"


def latency_table(summary: Mapping[str, Any]) -> list[str]:
    rows = []
    for field, label, divisor in LATENCY_ROWS:
        s = summary["latency"].get(field) or {"n": 0}
        if not s["n"]:
            continue
        rows.append(
            [
                label,
                str(s["n"]),
                *(_num(s[k], divisor) for k in ("p50", "p90", "mean", "min", "max")),
            ]
        )
    return _table(["Measure", "n", "p50", "p90", "mean", "min", "max"], rows)


def share_line(turns: Sequence[Mapping[str, Any]]) -> str:
    """How the server total of the completed turns divides, as summed shares."""
    done = [t for t in turns if t.get("status") == "completed" and t.get("server_total_ms")]
    total = sum(float(t["server_total_ms"]) for t in done)
    if not total:
        return "Share of the server total: not available."
    parts = [
        f"{label} {100 * sum(float(t.get(field) or 0) for t in done) / total:.1f}%"
        for field, label in SHARE_PARTS
    ]
    return f"Share of the summed server time of {len(done)} turns: " + ", ".join(parts) + "."


def group_table(summary: Mapping[str, Any], label: str) -> list[str]:
    rows = [
        [
            name,
            str(g["n"]),
            _num(g["client_ttft_s_p50"], 1.0),
            _num(g["client_total_s_p50"], 1.0),
            _num(g["llm_ms_p50"], 1000.0),
            _num(g["retrieval_ms_p50"], None),
            _usd(g["cost_usd_mean"]),
        ]
        for name, g in summary["by_group"].items()
    ]
    return _table(
        [
            label,
            "n",
            "TTFT p50 (s)",
            "Total p50 (s)",
            "LLM p50 (s)",
            "Retrieval p50 (ms)",
            "Cost mean",
        ],
        rows,
    )


def cost_table(summary: Mapping[str, Any]) -> list[str]:
    s = summary["cost_per_query_usd"]
    return _table(
        ["Turns", "mean", "p50", "p90", "min", "max"],
        [[str(s["n"]), *(_usd(s[k]) for k in ("mean", "p50", "p90", "min", "max"))]],
    )


def role_table(summary: Mapping[str, Any]) -> list[str]:
    per_query = summary["cost_by_role_per_query_usd"]
    total = sum(per_query.values()) or 1.0
    seconds = summary["seconds_by_role"]
    rows = [
        [
            role,
            _usd(usd, 5),
            f"{100 * usd / total:.1f}%",
            _num((seconds.get(role) or {}).get("p50"), 1.0),
        ]
        for role, usd in per_query.items()
    ]
    return _table(["Role", "Cost per query", "Share", "Model time per turn p50 (s)"], rows)


def model_table(summary: Mapping[str, Any]) -> list[str]:
    rows = [
        [
            f"`{model}`",
            str(u["attempts"]),
            f"{u['input']:,}",
            f"{u['cached']:,}",
            f"{u['output']:,}",
            f"{u['reasoning']:,}",
            _usd(u["usd"]),
        ]
        for model, u in summary["usage_by_model"].items()
    ]
    return _table(
        [
            "Provider/model",
            "Attempts",
            "Input tokens",
            "Cached input",
            "Output",
            "Reasoning",
            "Cost",
        ],
        rows,
    )


def tavily_line(turns: Sequence[Mapping[str, Any]]) -> str:
    """Tavily calls of the completed turns, summed by tool from each turn's record."""
    done = [t for t in turns if t.get("status") == "completed"]
    calls: Counter[str] = Counter()
    for turn in done:
        calls.update(turn.get("tavily_calls") or {})
    if not calls:
        return f"Tavily calls in {len(done)} turns: none."
    listed = ", ".join(f"`{tool}` {n}" for tool, n in sorted(calls.items()))
    return (
        f"Tavily calls in {len(done)} turns: {listed}. They are not in the token cost: a "
        "search costs 1 credit (basic) or 2 (advanced) and an extract 1 or 2 per five URLs, "
        "within the free 1,000 credits a month, then USD 0.008 per credit."
    )


def routing_lines(summaries: Sequence[Mapping[str, Any]]) -> list[str]:
    rules: Counter[str] = Counter()
    answered: Counter[str] = Counter()
    for summary in summaries:
        rules.update(summary["route_rules"])
        answered.update(summary["answered_by_provider"])
    return [
        "Answered calls by provider: "
        + ", ".join(f"{p} {n}" for p, n in sorted(answered.items()))
        + ".",
        "Route rules that fired (route events): "
        + ", ".join(f"`{r}` {n}" for r, n in sorted(rules.items()))
        + ".",
    ]


def render(
    live: Mapping[str, Any], live_path: str, records: Mapping[str, Any], records_path: str
) -> str:
    summary = live["summary"]
    spend = live["spend"]
    health = live.get("health_before") or {}
    out = [
        BEGIN_MARKER,
        "",
        f"Live run: `{live_path}` (questions SHA-256 `{live['questions']['sha256'][:12]}...`, "
        f"{summary['completed']} of {summary['turns']} turns completed, passed: "
        f"{live['passed']}; spent {_usd(spend['server_usd'])} of a {_usd(spend['max_usd'])} cap; "
        f"instance replaced during the run: {live['instance_replaced']}; "
        f"`/health` before the run took {_num(health.get('seconds'), 1.0)} s).",
        "",
        f"Kept live records: `{records_path}` (from "
        + ", ".join(f"`{s['path']}`" for s in records["sources"])
        + ").",
        "",
        "#### Warm latency, frozen set on the deployed service (one turn at a time)",
        "",
        *latency_table(summary),
        "",
        share_line(live["turns"]),
        "",
        *group_table(summary, "Question type"),
        "",
        "#### Live turns kept by M8 (mixed query types, one turn at a time)",
        "",
        *latency_table(records["sequential"]),
        "",
        *group_table(records["sequential"], "Query"),
        "",
        "#### Ten concurrent turns kept by M8",
        "",
        *latency_table(records["concurrent"]),
        "",
        "#### Cost per query on the deployed service (provider-priced token usage)",
        "",
        "Frozen set:",
        "",
        *cost_table(summary),
        "",
        *role_table(summary),
        "",
        *model_table(summary),
        "",
        tavily_line(live["turns"]),
        "",
        "Mixed live turns kept by M8:",
        "",
        *cost_table(records["sequential"]),
        "",
        *role_table(records["sequential"]),
        "",
        tavily_line([t for t in records["turns"] if t.get("group") == "sequential"]),
        "",
        "#### Routing in these live turns",
        "",
        *routing_lines([summary, records["sequential"], records["concurrent"]]),
        "",
        END_MARKER,
    ]
    return "\n".join(out) + "\n"


def rendered_block(document: str) -> tuple[str, str, str] | None:
    """(live run path, records path, block) of the block in `document`, if present."""
    start = document.find(BEGIN_MARKER)
    if start < 0:
        return None
    end = document.index(END_MARKER, start) + len(END_MARKER) + 1
    block = document[start:end]
    live_path = block.split("Live run: `", 1)[1].split("`", 1)[0]
    records_path = block.split("Kept live records: `", 1)[1].split("`", 1)[0]
    return live_path, records_path, block


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2:
        print(__doc__)
        return 2
    live_path, records_path = args
    live = json.loads(Path(live_path).read_text(encoding="utf-8"))
    records = json.loads(Path(records_path).read_text(encoding="utf-8"))
    sys.stdout.write(render(live, live_path, records, records_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
