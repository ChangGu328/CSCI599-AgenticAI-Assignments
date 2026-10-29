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
    return (
        f"Share of the summed server time of {len(done)} turns: "
        + ", ".join(parts)
        + ". Tool calls of one agent round run at once, so the parts can add up to more "
        "than the total and the remainder can be negative."
    )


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
        [[str(s["n"]), *(_usd(s.get(k)) for k in ("mean", "p50", "p90", "min", "max"))]],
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
    return _table(["Role", "Cost per query", "Share", "Model time p50 in turns it ran (s)"], rows)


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


def cold_table(records: Mapping[str, Any]) -> list[str]:
    """One row per cold sample: how the instance was woken and what the first turn took."""
    turns = {t["key"]: t for t in records["turns"] if t.get("group") == "cold"}
    rows = []
    for source in records["sources"]:
        for sample in source.get("cold_samples") or []:
            turn = turns.get(sample["key"], {})
            web = sum((turn.get("tavily_calls") or {}).values())
            rows.append(
                [
                    str(sample.get("path")),
                    str(sample.get("new_instance")),
                    _num(sample.get("page_seconds"), 1.0),
                    _num(sample.get("ttfb_s"), 1.0),
                    _num(sample.get("first_token_s"), 1.0),
                    _num(sample.get("done_s"), 1.0),
                    "web" if web else "corpus",
                    _usd(turn.get("cost_usd")),
                ]
            )
    return _table(
        [
            "First request",
            "New instance",
            "Page load (s)",
            "TTFB (s)",
            "TTFT (s)",
            "Total (s)",
            "Question",
            "Cost",
        ],
        rows,
    )


def routing_table(groups: Sequence[tuple[str, Mapping[str, Any]]]) -> list[str]:
    providers = ("google", "openai", "anthropic")
    rows = []
    totals: Counter[str] = Counter()
    turns = 0
    for label, summary in groups:
        answered = summary["answered_by_provider"]
        totals.update(answered)
        turns += summary["completed"]
        rows.append(
            [label, str(summary["completed"]), *(str(answered.get(p, 0)) for p in providers)]
        )
    rows.append(["All live turns", str(turns), *(str(totals.get(p, 0)) for p in providers)])
    return _table(["Run", "Turns", "Google", "OpenAI", "Anthropic"], rows)


def rule_lines(groups: Sequence[Mapping[str, Any]]) -> list[str]:
    from src.llm.rules import RULES

    fired: Counter[str] = Counter()
    for summary in groups:
        fired.update(summary["route_rules"])
    never = [rule.rule_id for rule in RULES if rule.rule_id not in fired]
    return [
        "Route events by rule, all live turns: "
        + ", ".join(f"`{r}` {n}" for r, n in sorted(fired.items()))
        + ".",
        "",
        "Rules that never fired live: "
        + (", ".join(f"`{r}`" for r in never) if never else "none")
        + ".",
    ]


def render(
    live: Mapping[str, Any], live_path: str, records: Mapping[str, Any], records_path: str
) -> str:
    summary = live["summary"]
    spend = live["spend"]
    health = live.get("health_before") or {}
    heldout = [t for t in records["turns"] if t.get("group") == "heldout"]
    sequential = [t for t in records["turns"] if t.get("group") == "sequential"]
    source_ref = (records.get("captured") or {}).get("source_ref")
    # The summary was written before the M8 merge; say where the records are now.
    evidence = Path(records_path).parent
    merged = all((evidence / s["path"]).is_file() for s in records["sources"])
    out = [
        BEGIN_MARKER,
        "",
        f"Live run: `{live_path}` (questions SHA-256 `{live['questions']['sha256'][:12]}...`, "
        f"{summary['completed']} of {summary['turns']} turns completed, passed: "
        f"{live['passed']}; spent {_usd(spend['server_usd'])} of a {_usd(spend['max_usd'])} cap; "
        f"instance replaced during the run: {live['instance_replaced']}; "
        f"`/health` before the run took {_num(health.get('seconds'), 1.0)} s).",
        "",
        f"Kept live records: `{records_path}`, a summary of these M8 records: "
        + ", ".join(f"`{s['path']}`" for s in records["sources"])
        + f". The summary recorded where it read them: `{source_ref}`"
        + (
            "; they were merged with M8 (PR #36) and are now in `planning/evidence/`."
            if merged
            else "."
        ),
        "",
        "#### Warm steady-state latency: the frozen set, one turn at a time",
        "",
        *latency_table(summary),
        "",
        share_line(live["turns"]),
        "",
        *group_table(summary, "Question type"),
        "",
        "#### Held-out suite B on the deployed service, one turn at a time",
        "",
        *latency_table(records["heldout"]),
        "",
        share_line(heldout),
        "",
        *group_table(records["heldout"], "Category"),
        "",
        "#### Other live turns kept by M8 (client times and model time only)",
        "",
        *latency_table(records["sequential"]),
        "",
        *group_table(records["sequential"], "Query"),
        "",
        "#### Ten concurrent turns kept by M8",
        "",
        *latency_table(records["concurrent"]),
        "",
        "#### Cold start (minimum instances 0, one sample per entry path)",
        "",
        *cold_table(records),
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
        "Held-out suite B:",
        "",
        *cost_table(records["heldout"]),
        "",
        *role_table(records["heldout"]),
        "",
        tavily_line(heldout),
        "",
        "Other live turns kept by M8:",
        "",
        *cost_table(records["sequential"]),
        "",
        *role_table(records["sequential"]),
        "",
        tavily_line(sequential),
        "",
        "#### Routing in live turns (answered calls by provider)",
        "",
        *routing_table(
            [
                ("Frozen set (this run)", summary),
                ("Held-out suite B", records["heldout"]),
                ("Other M8 turns", records["sequential"]),
                ("Concurrent M8 turns", records["concurrent"]),
                ("Cold samples", records["cold"]),
            ]
        ),
        "",
        *rule_lines(
            [summary, *(records[g] for g in ("heldout", "sequential", "concurrent", "cold"))]
        ),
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
