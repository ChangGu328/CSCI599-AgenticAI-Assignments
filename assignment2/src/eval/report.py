"""Aggregation for the M9a report: metric means under the NaN, failure, and refusal
rules, the per-configuration comparison, per-call-site cost and latency, and the
routing distribution of the routed configuration (ADR 0061 Section 6).

Every function here is pure: it reads sample entries (plain dictionaries written by
the runner) and returns plain dictionaries.

A sample entry has `question_id`, `question_type`, `configuration`, `status`
("answered" or "failed"), `record` (the turn record), and `judges` (judge provider
-> `JudgeResult.as_record()`, or empty when the sample was not scored).
"""

from __future__ import annotations

import math
import statistics
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from src.eval.judges import JUDGE_PROVIDERS, METRICS, cross_provider_judge, primary_judge
from src.llm.rules import FALLBACK_RULE_ID, RULES

# The pseudo-judge of the headline: each sample scored by a judge from a provider that
# did not write its final answer (ADR 0065).
CROSS: str = "cross_provider"


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def percentile(values: Sequence[float], q: float) -> float | None:
    """Nearest-rank percentile (q in 0..100); None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


def _score(entry: Mapping[str, Any], judge: str, metric: str) -> float | None:
    """The finite score, or None for NaN, an unscored sample, or a missing judge."""
    result = (entry.get("judges") or {}).get(judge)
    if not result:
        return None
    value = (result.get("scores") or {}).get(metric)
    return float(value) if value is not None and math.isfinite(float(value)) else None


def with_cross_provider(configuration: str, entry: Mapping[str, Any]) -> dict[str, Any]:
    """The entry with a `cross_provider` judge record: the judge chosen for this sample
    from its actual answer writer (`cross_provider_judge`), or none if that judge did
    not score it."""
    writer = (entry.get("record") or {}).get("answer_writer")
    chosen = cross_provider_judge(configuration, writer)
    judges = dict(entry.get("judges") or {})
    if chosen in judges:
        judges[CROSS] = judges[chosen] | {"chosen_judge": chosen}
    return {**entry, "judges": judges}


def metric_summary(
    entries: Sequence[Mapping[str, Any]], judge: str, metric: str, total: int
) -> dict[str, Any]:
    """Mean over finite values with n; the NaN, failed, and not-scored IDs; and the
    conservative mean that counts every NaN, failed, not-scored, or missing sample as 0.
    A not-scored sample is an answered one that this judge never scored (the run
    stopped first); it is not a NaN (ADR 0065)."""
    finite: list[float] = []
    nan_ids: list[str] = []
    failed_ids: list[str] = []
    not_scored_ids: list[str] = []
    for entry in entries:
        if entry["status"] != "answered":
            failed_ids.append(entry["question_id"])
            continue
        if judge not in (entry.get("judges") or {}):
            not_scored_ids.append(entry["question_id"])
            continue
        value = _score(entry, judge, metric)
        if value is None:
            nan_ids.append(entry["question_id"])
        else:
            finite.append(value)
    return {
        "mean": _round(statistics.fmean(finite)) if finite else None,
        "n": len(finite),
        "nan_ids": nan_ids,
        "failed_ids": failed_ids,
        "not_scored_ids": not_scored_ids,
        "conservative_mean": _round(sum(finite) / total) if total else None,
        "min": _round(min(finite)) if finite else None,
    }


def refusals(entries: Iterable[Mapping[str, Any]]) -> list[str]:
    return [e["question_id"] for e in entries if (e.get("record") or {}).get("refusal")]


def faithfulness_without_refusals(
    entries: Sequence[Mapping[str, Any]], judge: str
) -> dict[str, Any]:
    kept = [
        e
        for e in entries
        if e["status"] == "answered" and not (e.get("record") or {}).get("refusal")
    ]
    values = [v for e in kept if (v := _score(e, judge, "faithfulness")) is not None]
    return {"mean": _round(statistics.fmean(values)) if values else None, "n": len(values)}


def _turn_costs(entries: Sequence[Mapping[str, Any]]) -> list[float]:
    return [
        float(e["record"].get("cost_usd") or 0.0)
        + float(e["record"].get("embedding_cost_usd") or 0.0)
        for e in entries
        if e.get("record")
    ]


def _latency(entries: Sequence[Mapping[str, Any]], key: str) -> dict[str, float | None]:
    values = [float(v) for e in entries if (v := (e.get("record") or {}).get(key)) is not None]
    return {
        "p50": _round(percentile(values, 50), 2),
        "p95": _round(percentile(values, 95), 2),
        "mean": _round(statistics.fmean(values), 2) if values else None,
        "n": len(values),
    }


def configuration_summary(
    configuration: str, entries: Sequence[Mapping[str, Any]], total: int
) -> dict[str, Any]:
    """Quality (cross-provider headline and both judges), refusals, failures, cost,
    latency, and label hits."""
    entries = [with_cross_provider(configuration, e) for e in entries]
    quality = {
        judge: {
            "self_judged_samples": [
                e["question_id"]
                for e in entries
                if ((e.get("judges") or {}).get(judge) or {}).get("self_judged")
            ],
            "metrics": {
                metric: metric_summary(entries, judge, metric, total) for metric in METRICS
            },
            "faithfulness_without_refusals": faithfulness_without_refusals(entries, judge),
        }
        for judge in (CROSS, *JUDGE_PROVIDERS)
    }
    quality[CROSS]["chosen_judges"] = dict(
        Counter(str(e["judges"][CROSS]["chosen_judge"]) for e in entries if CROSS in e["judges"])
    )
    costs = _turn_costs(entries)
    judge_costs = [
        float(result.get("cost_usd") or 0.0)
        for e in entries
        for name, result in (e.get("judges") or {}).items()
        if name != CROSS
    ]
    answered = [e for e in entries if e["status"] == "answered"]
    hits = [(e.get("record") or {}).get("label_hits") or {} for e in answered]
    by_type: dict[str, dict[str, Any]] = {}
    for kind in sorted({str(e.get("question_type")) for e in entries}):
        subset = [e for e in entries if e.get("question_type") == kind]
        by_type[kind] = {
            metric: metric_summary(subset, CROSS, metric, len(subset))["mean"] for metric in METRICS
        } | {"questions": len(subset)}
    status = {e["question_id"]: (e.get("record") or {}).get("answer_status") for e in answered}
    return {
        "configuration": configuration,
        "primary_judge": primary_judge(configuration),
        "questions": total,
        "records": len(entries),
        "answered": len(answered),
        "failed": [
            {"id": e["question_id"], "reason": e.get("failure")}
            for e in entries
            if e["status"] != "answered"
        ],
        "refusals": refusals(entries),
        "partial_refusals": [
            e["question_id"] for e in answered if e["record"].get("partial_refusal")
        ],
        "partial_ids": [q for q, value in status.items() if value == "partial"],
        "fallback_ids": [q for q, value in status.items() if value == "fallback"],
        "answer_writers": dict(
            Counter(str((e.get("record") or {}).get("answer_writer")) for e in answered)
        ),
        "quality": quality,
        "quality_by_question_type_cross_provider": by_type,
        "answer_cost_usd": {
            "total": _round(sum(costs), 6),
            "per_query_mean": _round(statistics.fmean(costs), 6) if costs else None,
            "per_query_p50": _round(percentile(costs, 50), 6),
            "per_query_max": _round(max(costs), 6) if costs else None,
        },
        "judge_cost_usd": _round(sum(judge_costs), 6),
        "local_latency_seconds": {
            "turn": _latency(entries, "turn_seconds"),
            "first_token": _latency(entries, "first_token_seconds"),
        },
        "label_hits": {
            "document_hit_rate": _round(
                sum(1 for h in hits if h.get("document_hit")) / len(hits) if hits else None
            ),
            "section_hit_rate": _round(
                sum(1 for h in hits if h.get("section_hit")) / len(hits) if hits else None
            ),
        },
        "failed_provider_attempts": dict(
            Counter(
                f"{a.get('provider')}:{a.get('failure_kind')}"
                for e in entries
                for call in (e.get("record") or {}).get("llm_calls") or []
                for a in call.get("attempts") or []
                if a.get("outcome") == "failed"
            )
        ),
        "contexts_per_answer_mean": _round(
            statistics.fmean([len(e["record"].get("contexts") or []) for e in answered])
            if answered
            else None,
            2,
        ),
    }


def call_site_summary(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Per call site: calls, answering providers, cost, and call time (successful attempts)."""
    sites: dict[str, dict[str, Any]] = {}
    for entry in entries:
        for call in (entry.get("record") or {}).get("llm_calls") or []:
            site = sites.setdefault(
                str(call.get("call_site")),
                {"calls": 0, "providers": Counter(), "cost_usd": 0.0, "seconds": []},
            )
            site["calls"] += 1
            site["cost_usd"] += float(call.get("total_cost_usd") or 0.0)
            for attempt in call.get("attempts") or []:
                if attempt.get("outcome") == "success":
                    site["providers"][str(attempt.get("provider"))] += 1
                    if attempt.get("seconds") is not None:
                        site["seconds"].append(float(attempt["seconds"]))
    return {
        name: {
            "calls": site["calls"],
            "providers": dict(site["providers"]),
            "cost_usd": _round(site["cost_usd"], 6),
            "cost_per_call_usd": _round(site["cost_usd"] / site["calls"], 6)
            if site["calls"]
            else None,
            "seconds_p50": _round(percentile(site["seconds"], 50), 2),
        }
        for name, site in sorted(sites.items())
    }


def routing_distribution(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """T-ROUTE-04 input from the routed configuration only: route decisions per
    provider and rule, fallbacks, answering providers, and rules that never fired."""
    decisions = [d for e in entries for d in (e.get("record") or {}).get("route_decisions") or []]
    first = [d for d in decisions if (d.get("attempt") or 1) == 1]
    fallbacks = [d for d in decisions if d.get("rule_id") == FALLBACK_RULE_ID]
    answered = Counter(
        str(a.get("provider"))
        for e in entries
        for call in (e.get("record") or {}).get("llm_calls") or []
        for a in call.get("attempts") or []
        if a.get("outcome") == "success"
    )
    fired = Counter(str(d.get("rule_id")) for d in first)
    all_rules = [rule.rule_id for rule in RULES]
    return {
        "route_decisions": len(decisions),
        "first_attempt_by_provider": dict(Counter(str(d.get("provider")) for d in first)),
        "first_attempt_by_rule": {rule: fired.get(rule, 0) for rule in all_rules}
        | ({FALLBACK_RULE_ID: fired[FALLBACK_RULE_ID]} if fired.get(FALLBACK_RULE_ID) else {}),
        "fallback_decisions": len(fallbacks),
        "fallbacks": [
            {k: d.get(k) for k in ("call_site", "provider", "fallback_from", "matched_rule_id")}
            for d in fallbacks
        ],
        "successful_calls_by_provider": dict(answered),
        "rules_never_fired": [rule for rule in all_rules if not fired.get(rule)],
    }
