"""The JSON documents the harness writes: the preregistration, and one result file per candidate.

Both are written atomically (a temporary file renamed into place), as ASCII with sorted keys and
without NaN or Infinity, so that a reviewed copy can serve as evidence under planning/evidence.

A gate verdict is pass, fail or incomplete. The case gate is pass or fail only when every case
reached its own verdict: a case not measured because of rate limiting or a billing stop, or not run
at all, makes it incomplete. The sustained-rate gate is pass or fail only when the measurement ran
its whole window. The A-3 gate is incomplete when either is, otherwise pass when both pass.
"""

import hashlib
import json
import math
import secrets
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from .cases import TOOL_CHOICE_SCOPE, TOOL_PASS_RULE, RequestStyle
from .config import PACKAGE_DIRECTORY, BakeoffConfig, Candidate, ConfigError, Gate, Price, SustainedRate, file_digest
from .harness import CandidateRun, CasePhase, CaseRecord, ProbePhase, RateRecord
from .providers import reported_tier

PREREGISTRATION_NAME = "preregistration.json"
PREREGISTRATION_SCHEMA = "a4-a3-bakeoff-preregistration/4"
RESULT_SCHEMA = "a4-a3-bakeoff-result/4"
# The name under which prior spend outside the approved routes is given; it counts against the cap only.
OTHER_SPEND = "other"
LATENCY_METHOD = (
    "nearest-rank percentile of wall-clock milliseconds; an attempt is one request that got an answer or failed for "
    "a reason other than a rate limit; a case runs from the start of its first request to the end of its last, "
    "pauses and rate-limit waits included"
)
PROBE_SCOPE = (
    "a short window only: the probe case sent by concurrency workers for window_seconds, at most max_requests "
    "requests of at most max_output_tokens of output each, so the rate it can show is at most max_requests per "
    "window; the measurement cannot see per-day or longer quotas or trial credits, so a met threshold says that "
    "the route kept the rate during that window, not that it can carry the whole evaluation campaign"
)
RATE_LIMIT_RULE = (
    "a rate-limit answer (HTTP 429, and 529 overloaded from the Claude API) uses no attempt and counts as no model "
    "failure; the request is sent again after the longer of the provider's Retry-After and the exponential backoff; "
    "a case whose waits would pass max_wait_per_case_seconds is not measured, and its case phase stops; a Claude "
    "spend-limit 429 (error_code enforced_spend_limit_reached) is not waited out but is a billing stop"
)
BILLING_STOP_RULE = (
    "a Claude API answer that the account cannot pay for any further request stops the whole run at once, with the "
    "reason recorded: no further case, no sustained-rate measurement and no other candidate. It is matched on the "
    "documented fields first, error.details.error_code enforced_spend_limit_reached (the spend-limit 429) and the "
    "error type billing_error or HTTP 402, then on the message 'Your credit balance is too low to access the "
    "Anthropic API' that the claude-api skill quotes; it uses no attempt, costs nothing and leaves its case unmeasured"
)
VERDICT_RULE = (
    "pass_gate is pass or fail only when every case reached its own verdict, and incomplete otherwise (a case not "
    "measured because of rate limiting or a billing stop, or not run); sustained_rate_gate is pass or fail only when "
    "the measurement ran its whole window; a3_gate is incomplete when either is, otherwise pass when both pass"
)
GateVerdict = Literal["pass", "fail", "incomplete"]


def timestamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def nearest_rank(values: Sequence[float], fraction: float) -> float | None:
    """The smallest value that at least the given fraction of all values are at or below."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(fraction * len(ordered) - 1e-9), 1) - 1]


def usd_ceiling(amount: float) -> float:
    """An amount rounded up to the micro-dollar, so that recorded spend never under-counts."""
    return math.ceil(amount * 1_000_000 - 1e-6) / 1_000_000


def required_passes(gate: Gate, cases: int) -> int:
    """The fewest passes that reach the gate's fraction: 48 of 50 at 95 percent."""
    return math.ceil(gate.min_pass_fraction * cases - 1e-9)


def source_digest() -> str:
    """SHA-256 of the harness's Python source, tests excluded, so that a preregistration pins its code."""
    digest = hashlib.sha256()
    for path in sorted(PACKAGE_DIRECTORY.glob("*.py")):
        digest.update(path.name.encode("ascii") + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def write_json(path: Path, document: dict[str, Any]) -> str:
    """Write the document atomically and return the SHA-256 of the bytes written."""
    text = json.dumps(document, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n"
    data = text.encode("ascii")
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(6)}.partial")
    temporary.write_bytes(data)
    temporary.replace(path)
    return file_digest(data)


def read_json_document(path: Path, what: str) -> tuple[dict[str, Any], str]:
    """A JSON object read from path and the SHA-256 of its bytes."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise ConfigError(f"cannot read the {what} {path}: {error.strerror}") from None
    try:
        document = json.loads(data)
    except (ValueError, RecursionError):
        raise ConfigError(f"the {what} {path} is not JSON") from None
    if not isinstance(document, dict):
        raise ConfigError(f"the {what} {path} is not a JSON object")
    return document, file_digest(data)


def recorded_spend(directory: Path, preregistration_sha256: str) -> dict[str, float]:
    """The list-price cost that the result files in directory record, by provider; each cites the preregistration.

    Every *.json file but the preregistration is read as a result. A marker (.<candidate id>.started) and a
    partial write (.<name>.<random>.partial) have other suffixes, so they are never read here.
    """
    totals: dict[str, float] = {}
    for path in sorted(directory.glob("*.json")):
        if path.name == PREREGISTRATION_NAME:
            continue
        document, _ = read_json_document(path, "result")
        if document.get("schema") != RESULT_SCHEMA:
            raise ConfigError(f"{path} is not a result of this harness; the directory holds one bake-off only")
        if document.get("preregistration", {}).get("sha256") != preregistration_sha256:
            raise ConfigError(f"{path} belongs to another preregistration")
        try:
            provider = str(document["candidate"]["provider"])
            cost = float(document["summary"]["cost_usd"])
        except (KeyError, TypeError, ValueError):
            raise ConfigError(f"{path} records no provider or no cost") from None
        totals[provider] = totals.get(provider, 0.0) + cost
    return totals


def holds_result(path: Path, candidate_id: str, preregistration_sha256: str) -> bool:
    """Whether path is a result file of this harness for the candidate under the preregistration."""
    try:
        document, _ = read_json_document(path, "result")
    except ConfigError:  # not a readable JSON object: a directory, another file, a partial write
        return False
    candidate = document.get("candidate")
    preregistration = document.get("preregistration")
    return (
        document.get("schema") == RESULT_SCHEMA
        and isinstance(candidate, dict)
        and candidate.get("id") == candidate_id
        and isinstance(preregistration, dict)
        and preregistration.get("sha256") == preregistration_sha256
    )


def style_document(style: RequestStyle) -> dict[str, Any]:
    """A request style as the records state it: what its route is sent, and the one tool rule it shares."""
    return {
        "name": style.name,
        "description": style.description,
        "names_expected_tool": True,
        "tool_pass_rule": style.tool_pass_rule,
        "tool_choice": TOOL_CHOICE_SCOPE,
    }


def preregistration_document(
    *,
    created_at: datetime,
    config: BakeoffConfig,
    digests: dict[str, str],
    prior_spend_usd: dict[str, float],
    remaining_cap_usd: float,
    routes: list[dict[str, Any]],
    paid_worst_case_usd: float,
    cases: int,
    candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema": PREREGISTRATION_SCHEMA,
        "created_at": timestamp(created_at),
        "purpose": (
            "Spike A-3 (plan Section 13; ADR 0006, ADR 0036). Written before any model call, so that the gate, the "
            "sustained-rate threshold and what each paid candidate may spend are fixed before the bake-off starts."
        ),
        "inputs": digests,
        "gate": {
            "cases": cases,
            "max_attempts": config.gate.max_attempts,
            "min_pass_fraction": config.gate.min_pass_fraction,
            "required_passes": required_passes(config.gate, cases),
            "pass_rule": "a case passes when it ends with a schema-valid tool call or structured output",
            "tool_pass_rule": TOOL_PASS_RULE,
            "tool_choice": TOOL_CHOICE_SCOPE,
            "verdict_rule": VERDICT_RULE,
        },
        "rate_limits": {**config.rate_limits.model_dump(mode="json"), "rule": RATE_LIMIT_RULE},
        "billing_stop_rule": BILLING_STOP_RULE,
        "request_timeout_seconds": config.request_timeout_seconds,
        "request_timeout_source": config.request_timeout_source,
        "sustained_rate": {**config.sustained_rate.model_dump(mode="json"), "scope": PROBE_SCOPE},
        "spend": {
            "cap_usd": config.spend_cap.usd,
            "cap_source": config.spend_cap.source,
            "approved_spend": [approval.model_dump(mode="json") for approval in config.approved_spend],
            "prior_spend_usd": prior_spend_usd,
            "remaining_cap_usd": remaining_cap_usd,
            "routes": routes,
            "paid_worst_case_total_usd": usd_ceiling(paid_worst_case_usd),
            "admission_rule": (
                "a paid candidate is admitted when its worst case fits in the remaining approved spend of its route "
                "and in the remaining cap, after the worst cases of the paid candidates admitted before it in this "
                "order; prior spend counts against its route's approval and the cap, and spend under 'other' against "
                "the cap only"
            ),
        },
        "candidates": candidates,
    }


def gate_verdicts(run: CandidateRun, gate: Gate, cases: int) -> tuple[GateVerdict, GateVerdict, GateVerdict]:
    """The case gate, the sustained-rate gate and the A-3 gate, each pass, fail or incomplete."""
    measured = [case for case in run.cases if case.measured]
    pass_gate: GateVerdict
    if len(measured) < cases:
        pass_gate = "incomplete"
    else:
        pass_gate = "pass" if sum(case.passed for case in measured) >= required_passes(gate, cases) else "fail"
    probe = run.probe_phase
    rate_gate: GateVerdict
    if probe is None or probe.status != "complete" or probe.rate is None:
        rate_gate = "incomplete"
    else:
        rate_gate = "pass" if probe.rate.meets_threshold else "fail"
    a3_gate: GateVerdict
    if "incomplete" in (pass_gate, rate_gate):
        a3_gate = "incomplete"
    else:
        a3_gate = "pass" if pass_gate == rate_gate == "pass" else "fail"
    return pass_gate, rate_gate, a3_gate


def key_tier(run: CandidateRun) -> dict[str, str]:
    """The key's tier: unknown, unless a quota that a rate-limit answer named states it."""
    events = [event for case in run.cases for event in case.rate_limit_events]
    if run.rate is not None:
        events += run.rate.rate_limit_events
    for name in (name for event in events for name in event.quota):
        tier = reported_tier([name])
        if tier is not None:
            return {"tier": tier, "source": f"named by the quota {name} in a rate-limit answer"}
    return {
        "tier": "unknown",
        "source": "not reported by the provider; the harness cannot see a key's tier, its daily limits or its credits",
    }


def summarize(run: CandidateRun, gate: Gate, sustained: SustainedRate, cases: int) -> dict[str, Any]:
    """The figures the gate is read from: n, passes, p95 latency and sustained requests per minute."""
    attempts = [attempt for case in run.cases for attempt in case.attempts]
    latencies = [attempt.latency_ms for attempt in attempts]
    passes = sum(case.passed for case in run.cases)
    needed = required_passes(gate, cases)
    pass_gate, rate_gate, a3_gate = gate_verdicts(run, gate, cases)
    failures = [case for case in run.cases if case.measured and not case.passed]
    tool_cases = [case for case in run.cases if case.expected_tool is not None]
    return {
        "n": cases,
        "cases_run": len(run.cases),
        "cases_measured": sum(case.measured for case in run.cases),
        "cases_not_measured_rate_limited": sum(case.not_measured_rate_limited for case in run.cases),
        "cases_not_measured_billing_stop": sum(case.billing_stop is not None for case in run.cases),
        "cases_not_run": cases - len(run.cases),
        "billing_stop": run.billing_stop,
        "passes": passes,
        "first_attempt_passes": sum(1 for case in run.cases if case.attempts and case.attempts[0].passed),
        "required_passes": needed,
        "measured_failures": len(failures),
        "measured_failures_without_an_answer": sum(
            1 for case in failures if not any(attempt.reply_received for attempt in case.attempts)
        ),
        "failures_allowed": cases - needed,
        "pass_gate": pass_gate,
        "pass_gate_met": pass_gate == "pass",
        "p95_latency_ms": nearest_rank(latencies, 0.95),
        "median_latency_ms": nearest_rank(latencies, 0.5),
        "p95_case_latency_ms": nearest_rank([case.latency_ms for case in run.cases], 0.95),
        "latency_method": LATENCY_METHOD,
        "requests": len(attempts),
        "rate_limit_answers": sum(len(case.rate_limit_events) for case in run.cases),
        "rate_limit_wait_seconds": round(sum(case.rate_limit_wait_seconds for case in run.cases), 3),
        "sustained_requests_per_minute": None if run.rate is None else round(run.rate.sustained_rpm, 2),
        "sustained_rate_threshold_rpm": sustained.threshold_rpm,
        "sustained_rate_gate": rate_gate,
        "sustained_rate_met": rate_gate == "pass",
        "sustained_rate_scope": PROBE_SCOPE,
        "a3_gate": a3_gate,
        "a3_gate_met": a3_gate == "pass",
        "verdict_rule": VERDICT_RULE,
        "key_tier": key_tier(run),
        "tokens": {
            "input": sum(attempt.input_tokens or 0 for attempt in attempts),
            "output": sum(attempt.output_tokens or 0 for attempt in attempts),
            "reasoning": sum(attempt.reasoning_tokens or 0 for attempt in attempts),
            "attempts_without_usage": sum(1 for attempt in attempts if not attempt.usage_reported),
        },
        "cases_cost_usd": usd_ceiling(sum(attempt.cost_usd for attempt in attempts)),
        "cost_usd": usd_ceiling(run.committed_usd),
        "cost_basis": (
            "list price times reported tokens: every prompt token at the input price, without cache discounts, "
            "prompt-cache writes at twice it, thinking tokens as output; unreported usage at the bound"
        ),
        "outcomes": dict(sorted(Counter(attempt.outcome for attempt in attempts).items())),
        "tool_cases": len(tool_cases),
        "expected_tool_called": sum(1 for case in tool_cases if case.expected_tool_called),
        "model_versions": sorted({attempt.model_version for attempt in attempts if attempt.model_version}),
    }


def _phase_document(phase: CasePhase | ProbePhase, pause_before_seconds: float) -> dict[str, Any]:
    return {
        "status": phase.status,
        "error": phase.error,
        "started_at": timestamp(phase.started_at),
        "finished_at": timestamp(phase.finished_at),
        "pause_before_seconds": pause_before_seconds,
    }


def _rate_document(rate: RateRecord | None) -> dict[str, Any] | None:
    if rate is None:
        return None
    return {
        **asdict(rate),
        "sustained_rpm": round(rate.sustained_rpm, 2),
        "meets_threshold": rate.meets_threshold,
        "first_rate_limit_detail": rate.first_rate_limit_detail,
        "scope": PROBE_SCOPE,
    }


def _case_document(case: CaseRecord) -> dict[str, Any]:
    return {**asdict(case), "expected_tool_called": case.expected_tool_called, "measured": case.measured}


def result_document(
    *,
    candidate: Candidate,
    price: Price,
    style: RequestStyle,
    run: CandidateRun,
    gate: Gate,
    sustained: SustainedRate,
    cases: int,
    preregistration: dict[str, str],
    spend: dict[str, Any],
    model_identity: dict[str, Any] | None,
) -> dict[str, Any]:
    """One candidate's result. model_identity is what the Models API said of a Claude model, or None when not read."""
    probe = run.probe_phase
    return {
        "schema": RESULT_SCHEMA,
        "candidate": candidate.model_dump(mode="json"),
        "price": price.model_dump(mode="json"),
        "request_style": style_document(style),
        "model_identity": model_identity,
        "preregistration": preregistration,
        "status": run.status,
        "error": run.error,
        "started_at": timestamp(run.started_at),
        "finished_at": timestamp(run.finished_at),
        "phases": {
            "cases": _phase_document(run.case_phase, run.pause_before_cases_seconds),
            "sustained_rate": None if probe is None else _phase_document(probe, run.pause_before_probe_seconds),
        },
        "spend": spend,
        "summary": summarize(run, gate, sustained, cases),
        "sustained_rate": _rate_document(run.rate),
        "cases": [_case_document(case) for case in run.cases],
    }
