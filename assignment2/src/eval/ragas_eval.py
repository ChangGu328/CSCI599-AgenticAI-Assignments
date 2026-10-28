"""RAGAS evaluation of the deployed graph path, and the per-provider comparison (M9a).

    uv run --frozen python -m src.eval.ragas_eval --validate \
        --questions evaluation/m9/ragas_questions_v2.json --report <fresh evidence path>
    uv run --frozen python -m src.eval.ragas_eval --plan \
        --questions evaluation/m9/ragas_questions_v2.json --freeze-record <freeze record>
    uv run --frozen python -m src.eval.ragas_eval --online --env-file <.env> \
        --questions evaluation/m9/ragas_questions_v2.json --freeze-record <freeze record> \
        --max-usd <hard cap> --report <fresh evidence path> --samples <fresh path>

`--validate` makes no call: it checks the set's shape, that every `(pep, section)`
label is a heading of that PEP and matches an indexed chunk (metadata only), and runs
the pre-registered overlap check against the development sets and grader tasks.

`--plan` makes no call: it checks the set against its freeze record and prints the
planned turns, judge calls, embeddings, expected Tavily calls, and a cost estimate.

`--online` makes the paid run, once (ADR 0061):

1. every question of the frozen set (never fewer; the SHA-256 must match the freeze
   record) runs as one graph turn through `stream_turn`, the generator the API
   consumes, in four configurations: `routed` (production) and `forced-openai`,
   `forced-anthropic`, `forced-google` (an evaluation-only executor in which one
   provider is configured);
2. each answered sample is scored by two judges, Anthropic claude-sonnet-5-5 and
   OpenAI gpt-6-sol, on faithfulness, answer relevance, context precision, and
   context recall;
3. the report gives the means under the NaN, failure, and refusal rules, the
   comparison across configurations, per-call-site cost and latency, and the routing
   distribution of the routed configuration.

Cost bound: spend is provider-reported usage times `src/llm/pricing.py` plus
embeddings (`src/rag/embeddings.py`). Before each turn and each judge pass the run
reserves a projection and refuses it past `--max-usd`; a running turn stops once its
calls pass the remaining budget. Tavily credits are counted, not priced.

Records: `--report` gets the summary; `--samples` gets every sample (question,
answer, response as scored, contexts, scores per judge, routes, usage, cost). Both
pass through the redactor and are ASCII-normalized; corpus contexts are stored in
full, web contexts as URL, title, and SHA-256 only.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from src.config import ASSIGNMENT_ROOT, Settings
from src.eval.frozen_set import (
    FrozenSetError,
    compared_items,
    heading_problems,
    index_problems,
    load_frozen_set,
    overlap_flags,
    pep_overlap,
    sha256_of,
    type_counts,
    verify_freeze,
)
from src.eval.graph_samples import (
    CONFIGURATIONS,
    GraphSample,
    RecordingTavily,
    make_executor,
    run_question,
)
from src.eval.judges import JUDGE_PROVIDERS, METRICS, Scorer, primary_judge
from src.eval.report import call_site_summary, configuration_summary, routing_distribution
from src.graph.live_check import ascii_value
from src.llm.pricing import PRICES_VERIFIED_ON
from src.telemetry.redaction import Redactor, secrets_from

# RAGAS posts usage analytics to a third party unless this opt-out is set
# (ragas/_analytics.py in ragas 0.4.3, cached on first use). Set it before any
# RAGAS import, keeping an explicit user choice (ADR 0016).
os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")

CHECK: Final = "M9a RAGAS over the frozen set on the graph path, and the provider comparison"
# The M9 files the held-out freeze may exclude by name; tests/app/
# test_eval_import_boundary.py proves none is on the production import path or
# reachable from a2-m6's held-out evaluator (ADR 0063).
M9_FILES: Final = frozenset(
    {
        "src/eval/ragas_eval.py",
        "src/eval/frozen_set.py",
        "src/eval/graph_samples.py",
        "src/eval/judges.py",
        "src/eval/report.py",
        "src/eval/render.py",
        "src/eval/live_latency.py",
        "src/eval/live_render.py",
    }
)
# Pre-check projections used until a cost of that kind has been metered in this run;
# afterwards the largest metered cost of that kind is used. Turn estimates come from
# the M4 live run at 4035e3f-ed6bc15 (m4-live-20261027T080108Z.json: corpus research
# 0.025, multi-agent 0.052, document summary 0.093 USD) times about 1.4, priced with
# src/llm/pricing.py; forced OpenAI and Anthropic move the fast-tier calls to the
# 2/10 USD rates, forced Google moves every call to the 0.75/3.75 USD rates.
TURN_ESTIMATE_USD: Final[dict[str, float]] = {
    "fact": 0.035,
    "rationale": 0.035,
    "multi": 0.075,
    "summary": 0.13,
}
CONFIGURATION_FACTOR: Final[dict[str, float]] = {
    "routed": 1.0,
    "forced-openai": 1.2,
    "forced-anthropic": 1.2,
    "forced-google": 0.45,
}
# One judge pass (four metrics) on one sample, by question type. The M2 dry run
# metered 0.030 to 0.047 USD with five contexts and short answers
# (m2-final-ragas-dry-run-hybrid-20261025.json). Graph answers are longer, a search
# turn reads about 5 to 15 chunks, and a summary turn reads the whole PEP through
# get_document (20 to 66 chunks for the PEPs in the frozen set), each one a context
# and a context-precision call.
CONTEXTS_ESTIMATE: Final[dict[str, int]] = {"fact": 8, "rationale": 8, "multi": 12, "summary": 35}
JUDGE_PASS_ESTIMATE_USD: Final[dict[str, float]] = {
    "fact": 0.07,
    "rationale": 0.07,
    "multi": 0.10,
    "summary": 0.35,
}
# Judge calls per pass: faithfulness 2, answer relevance 3 (bypass_n), context
# recall 1, and context precision one per context.
FIXED_JUDGE_CALLS: Final = 6
# A typical figure, not a bound: an agent may search several times in a turn.
TAVILY_CALLS_PER_TURN_TYPICAL: Final = 1.0
# Work is admitted only up to the cap minus this margin, which covers the model calls
# already in flight when a guard stops a turn or a judge pass: about 30 calls at once
# (four turns, two judges times two passes times six calls) at under 0.10 USD each.
SAFETY_MARGIN_USD: Final = 3.0
SAFETY_MARGIN_SHARE: Final = 0.1
# At most this many judge passes per judge provider at once, across all
# configurations. One pass makes up to six concurrent calls (answer relevance sends
# its three generations at once), so each provider sees at most six judge calls, a
# sequential run's peak, beside the graph turns (ADR 0065 corrected ADR 0064; ADR 0067
# lowered this from 2 so judge load cannot rate-limit the forced-provider turns).
JUDGE_PASSES_PER_PROVIDER: Final = 1


# ------------------------------------------------------------------ budget


BatteryReading = tuple[int, str] | None


def read_battery() -> BatteryReading:
    """(percent, power source) from macOS `pmset -g batt`, or None if unreadable."""
    try:
        out = subprocess.run(
            ["pmset", "-g", "batt"], capture_output=True, text=True, timeout=10, check=True
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    percent = re.search(r"(\d+)%", out)
    source = re.search(r"'([^']+)'", out)
    if percent is None:
        return None
    return int(percent.group(1)), source.group(1) if source else "unknown"


class BatteryFloor:
    """No new turn or judge pass starts below the owner's battery floor (ADR 0066).

    The reading is refreshed at most every `interval` seconds. If the battery cannot
    be read, the floor cannot be enforced, so new work is refused."""

    def __init__(
        self,
        floor_percent: int,
        reader: Callable[[], BatteryReading] = read_battery,
        interval: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.floor = floor_percent
        self.reader = reader
        self.interval = interval
        self.clock = clock
        self.readings: list[dict[str, Any]] = []
        self._last: tuple[float, BatteryReading] | None = None

    def reading(self) -> BatteryReading:
        now = self.clock()
        if self._last is None or now - self._last[0] >= self.interval:
            value = self.reader()
            self._last = (now, value)
            self.readings.append(
                {
                    "at_utc": datetime.now(UTC).isoformat(),
                    "percent": value[0] if value else None,
                    "source": value[1] if value else None,
                }
            )
        return self._last[1]

    def refusal(self) -> str | None:
        value = self.reading()
        if value is None:
            return (
                "Refused new work: the battery level could not be read, so the floor "
                "cannot be enforced."
            )
        if value[0] < self.floor:
            return (
                f"Refused new work: battery at {value[0]} percent, below the "
                f"{self.floor} percent floor."
            )
        return None


class Budget:
    """A hard cap (ADR 0065). Work is admitted against `limit`, the cap minus a safety
    margin; each piece reserves its projection first; and a live guard sees each piece's
    running cost after every model call and stops it once the exposure (spent, plus the
    larger of reservation and running cost of everything in flight) passes the limit.
    Only calls already in flight can pass the limit, and the margin covers them."""

    def __init__(
        self,
        cap_usd: float,
        margin_usd: float | None = None,
        battery: BatteryFloor | None = None,
    ) -> None:
        self.cap = cap_usd
        self.battery = battery
        self.margin = (
            margin_usd
            if margin_usd is not None
            else min(SAFETY_MARGIN_USD, cap_usd * SAFETY_MARGIN_SHARE)
        )
        self.limit = cap_usd - self.margin
        self.spent = 0.0
        self.stops: list[str] = []
        self.halted = False
        self._reserved: dict[int, float] = {}
        self._running: dict[int, float] = {}
        self._next = 0

    def exposure(self) -> float:
        return self.spent + sum(
            max(amount, self._running.get(token, 0.0)) for token, amount in self._reserved.items()
        )

    def halt(self, reason: str) -> None:
        """Refuse all further work; the reason is reported and the run fails."""
        self.halted = True
        self.stops.append(reason)

    def reserve(self, amount: float, what: str) -> int | None:
        if self.halted:
            return None
        refusal = self.battery.refusal() if self.battery else None
        if refusal:
            self.halt(f"{refusal} ({what})")
            return None
        if self.exposure() + amount > self.limit:
            self.halt(
                f"Refused {what}: projected {amount:.4f} USD would pass the "
                f"{self.limit:.2f} USD limit (cap {self.cap:.2f} minus margin)."
            )
            return None
        token = self._next
        self._next += 1
        self._reserved[token] = amount
        return token

    def guard(self, token: int, what: str) -> Callable[[float], bool]:
        def allows(running_cost: float) -> bool:
            self._running[token] = running_cost
            if self.exposure() <= self.limit:
                return True
            if not self.halted:
                self.halt(f"Stopped {what} at {running_cost:.4f} USD: the limit was reached.")
            return False

        return allows

    def settle(self, token: int, actual: float, what: str) -> None:
        self._reserved.pop(token, None)
        self._running.pop(token, None)
        self.spent += actual
        if self.spent > self.limit and not self.halted:
            self.halt(f"Spending reached {self.spent:.4f} USD after {what}, past the limit.")


class History:
    """Metered costs so far, for typed projections (ADR 0065)."""

    def __init__(self) -> None:
        self.turns: dict[tuple[str, str], list[float]] = {}
        self.passes: dict[tuple[str, str], list[float]] = {}
        self.rates: dict[str, list[float]] = {}

    def turn_projection(self, configuration: str, kind: str) -> float:
        first = TURN_ESTIMATE_USD[kind] * CONFIGURATION_FACTOR[configuration]
        return max([first, *self.turns.get((configuration, kind), [])])

    def add_turn(self, configuration: str, kind: str, cost: float) -> None:
        self.turns.setdefault((configuration, kind), []).append(cost)

    def pass_projection(self, judge: str, kind: str, contexts: int) -> float:
        units = FIXED_JUDGE_CALLS + contexts
        scaled = max(self.rates.get(judge, [0.0])) * units
        return max([JUDGE_PASS_ESTIMATE_USD[kind], scaled, *self.passes.get((judge, kind), [])])

    def add_pass(self, judge: str, kind: str, contexts: int, cost: float) -> None:
        self.passes.setdefault((judge, kind), []).append(cost)
        self.rates.setdefault(judge, []).append(cost / (FIXED_JUDGE_CALLS + contexts))


# ------------------------------------------------------------------ provenance


def _git(*args: str) -> str | None:
    try:
        return subprocess.run(
            ["git", *args], cwd=ASSIGNMENT_ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


# The application set that evaluation evidence is linked on (coordinator decision on
# review item E43, ADR 0067): src/ minus src/eval/, static/, main.py, uv.lock,
# requirements.txt, and data/corpus/. Deployment-only files are excluded. a2-m10's
# scripts/package_source.py owns this definition; align with it when both merge.
APPLICATION_GLOBS: Final = (
    "src/**/*.py",
    "static/*",
    "main.py",
    "uv.lock",
    "requirements.txt",
    "data/corpus/*",
)


def source_digests(root: Path = ASSIGNMENT_ROOT) -> dict[str, Any]:
    """SHA-256 of the application set (E43) and, apart, of the evaluator (src/eval/)."""
    application: dict[str, str] = {}
    evaluator: dict[str, str] = {}
    for pattern in APPLICATION_GLOBS:
        for path in sorted(root.glob(pattern)):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            relative = path.relative_to(root).as_posix()
            target = evaluator if relative.startswith("src/eval/") else application
            target[relative] = sha256_of(path)

    def combined(mapping: Mapping[str, str]) -> str:
        text = "".join(f"{name}:{digest}\n" for name, digest in sorted(mapping.items()))
        return hashlib.sha256(text.encode()).hexdigest()

    return {
        "application_set": list(APPLICATION_GLOBS) + ["minus src/eval/"],
        "application_files": application,
        "application_digest": combined(application),
        "evaluator_files": evaluator,
        "evaluator_digest": combined(evaluator),
        "m9_files": sorted(M9_FILES),
        "digest_formula": "sha256 of '<path>:<sha256>\\n' lines in sorted path order",
    }


def index_check(settings: Settings) -> dict[str, Any]:
    """The free T-RAG-02 index verification (no network), and the index's manifest
    fields, recorded with the run; the paid run refuses a failing index (E44)."""
    from src.rag.parameters import INDEX_MANIFEST_PATH, METADATA_DB_PATH, resolve
    from src.rag.verify_index import verify

    result = verify(
        settings.resolved_chroma_dir(),
        resolve(METADATA_DB_PATH),
        resolve(INDEX_MANIFEST_PATH),
        settings.openai_embedding_model,
    )
    try:
        manifest = json.loads(resolve(INDEX_MANIFEST_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {}
    fields = (
        "built_at_utc",
        "corpus_commit",
        "chunk_count",
        "chunk_ids_sha256",
        "chunk_texts_sha256",
        "embedding_model",
        "chunk_size",
        "chunk_overlap",
    )
    return {
        "passed": bool(result.get("passed")),
        "issues": result.get("issues") or [],
        "manifest": {key: manifest.get(key) for key in fields},
    }


def provenance() -> dict[str, Any]:
    status = _git("status", "--porcelain", "--", ".")
    return {
        "at_utc": datetime.now(UTC).isoformat(),
        "git_commit": _git("rev-parse", "HEAD") or "unknown",
        "worktree_dirty": None if status is None else bool(status),
    }


# ------------------------------------------------------------------ validate and plan


def _admitted_documents() -> list[Any]:
    from src.rag.corpus import admitted_documents, cached_archive, parse_files, read_pep_files

    return admitted_documents(parse_files(read_pep_files(cached_archive())))


def corpus_headings(documents: Sequence[Any] | None = None) -> dict[int, list[str]]:
    """Headings of every admitted PEP, read from the verified cached archive (offline)."""
    return {
        doc.header.number: [section.heading for section in doc.sections if section.heading]
        for doc in (documents if documents is not None else _admitted_documents())
    }


def heading_ancestors(documents: Sequence[Any]) -> dict[tuple[int, str], frozenset[str]]:
    """(pep, lower-case heading) -> the lower-case headings above it in that PEP."""
    ancestors: dict[tuple[int, str], frozenset[str]] = {}
    for doc in documents:
        for section in doc.sections:
            if section.heading:
                above = frozenset(h.lower() for h in section.path[:-1])
                key = (doc.header.number, section.heading.lower())
                ancestors[key] = ancestors.get(key, frozenset()) | above
    return ancestors


def validate(questions_path: Path) -> dict[str, Any]:
    data = load_frozen_set(questions_path)
    questions = data["questions"]
    from src.rag.store import open_collection

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    collection = open_collection(settings.resolved_chroma_dir())
    compared = compared_items(ASSIGNMENT_ROOT)
    documents = _admitted_documents()
    headings = heading_problems(questions, corpus_headings(documents))
    indexed = index_problems(collection, questions)
    flags = overlap_flags(questions, compared, ancestors=heading_ancestors(documents))
    return {
        "questions_file": _relative(questions_path),
        "questions_sha256": sha256_of(questions_path),
        "questions": len(questions),
        "type_counts": type_counts(questions),
        "distinct_main_peps": len({int(q["sources"][0]["pep"]) for q in questions}),
        "heading_problems": headings,
        "index_problems": indexed,
        "labels_valid": not headings and not indexed,
        "compared_items": len(compared),
        "overlap_flags": flags,
        "pep_overlap_information": pep_overlap(questions, compared),
        "network_calls": 0,
    }


def plan(questions: Sequence[Mapping[str, Any]], configurations: Sequence[str]) -> dict[str, Any]:
    """Planned calls and a cost estimate; no call is made."""
    turns = len(questions) * len(configurations)
    answer_usd = sum(
        TURN_ESTIMATE_USD[q["question_type"]] * CONFIGURATION_FACTOR[c]
        for q in questions
        for c in configurations
    )
    passes = turns * len(JUDGE_PROVIDERS)
    per_question = len(configurations) * len(JUDGE_PROVIDERS)
    judge_calls = per_question * sum(
        FIXED_JUDGE_CALLS + CONTEXTS_ESTIMATE[q["question_type"]] for q in questions
    )
    judge_usd = per_question * sum(JUDGE_PASS_ESTIMATE_USD[q["question_type"]] for q in questions)
    return {
        "configurations": list(configurations),
        "questions": len(questions),
        "graph_turns": turns,
        "judges": list(JUDGE_PROVIDERS),
        "judge_passes": passes,
        "judge_llm_calls_estimate": judge_calls,
        "judge_embedding_requests": passes * 2,
        "query_embedding_requests_estimate": turns * 2,
        "tavily_calls_typical_estimate": int(turns * TAVILY_CALLS_PER_TURN_TYPICAL),
        "tavily_note": "Corpus questions; a typical figure, not a bound. Credits depend "
        "on each call's search_depth or extract_depth and are counted per call in the "
        "report.",
        "estimated_answer_usd": round(answer_usd, 2),
        "estimated_judge_usd": round(judge_usd, 2),
        "estimated_total_usd": round(answer_usd + judge_usd, 2),
        "prices": "hand estimates from the M2 and M4 metered runs at the rates in "
        f"src/llm/pricing.py (verified {PRICES_VERIFIED_ON.isoformat()}); the run itself "
        "prices every metered call with src/llm/pricing.py",
    }


# ------------------------------------------------------------------ online run


RuntimeFactory = Callable[[str], tuple[Any, Any]]


def production_runtime(settings: Settings) -> RuntimeFactory:
    """Graph services built as the API's runtime builds them, per configuration."""
    from src.graph import GraphDeps, build_graph

    def factory(configuration: str) -> tuple[Any, Any]:
        deps = GraphDeps.from_settings(
            settings,
            executor=make_executor(settings, configuration),
            tavily=RecordingTavily(settings),
        )
        return build_graph(deps), deps

    return factory


@dataclass
class RunResult:
    entries: list[dict[str, Any]]
    budget: Budget


def _not_run(budget: Budget) -> str:
    return "not run: the run was stopped" if budget.halted else "not run: the cost cap was reached"


def _entry(
    item: Mapping[str, Any], sample: GraphSample | None, failure: str | None
) -> dict[str, Any]:
    return {
        "question_id": item["id"],
        "question_type": item["question_type"],
        "status": sample.status if sample else "failed",
        "failure": failure or (sample.failure if sample else None),
    }


async def run_configuration(
    configuration: str,
    questions: Sequence[Mapping[str, Any]],
    runtime: RuntimeFactory,
    judges: Sequence[Scorer],
    budget: Budget,
    gates: Mapping[str, asyncio.Semaphore],
    history: History,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    graph, deps = runtime(configuration)
    entries: list[dict[str, Any]] = []

    def keep(entry: dict[str, Any]) -> None:
        entries.append(entry)
        if progress is not None:
            progress(entry)

    async def judged(judge: Scorer, sample: GraphSample, kind: str) -> Any:
        """One judge pass: reserve inside the gate, run under the guard, settle."""
        async with gates[judge.judge]:
            what = f"{configuration} {sample.question_id} {judge.judge} judge"
            projection = history.pass_projection(judge.judge, kind, len(sample.contexts))
            token = budget.reserve(projection, what)
            if token is None:
                return None
            try:
                result = await judge.score(
                    sample.question,
                    sample.response,
                    sample.contexts,
                    sample.reference,
                    guard=budget.guard(token, what),
                )
            except Exception as error:  # noqa: BLE001 - its cost is unknown, so stop
                budget.settle(token, projection, what)
                budget.halt(f"Stopped after {what}: the judge raised {type(error).__name__}.")
                return None
            budget.settle(token, result.cost_usd, what)
            history.add_pass(judge.judge, kind, len(sample.contexts), result.cost_usd)
            return result

    for item in questions:
        kind = item["question_type"]
        what = f"{configuration} {item['id']} turn"
        entry: dict[str, Any] = {"configuration": configuration}
        projection = history.turn_projection(configuration, kind)
        token = budget.reserve(projection, what)
        if token is None:
            keep(entry | _entry(item, None, _not_run(budget)))
            continue
        try:
            sample = await run_question(
                graph, deps, configuration, item, guard=budget.guard(token, what)
            )
        except Exception as error:  # noqa: BLE001 - a failed turn is recorded, never hidden
            budget.settle(token, projection, what)
            keep(entry | _entry(item, None, f"runner error {type(error).__name__}"))
            budget.halt(f"Stopped after {what}: the runner raised.")
            continue
        budget.settle(token, sample.cost_usd, what)
        history.add_turn(configuration, kind, sample.cost_usd)
        check = sample.record.get("context_check") or {}
        rate_limited = [
            a.get("provider")
            for call in sample.record.get("llm_calls") or []
            for a in call.get("attempts") or []
            if a.get("failure_kind") == "rate_limit"
        ]
        if sample.record.get("graph_error"):
            budget.halt(f"Stopped after {what}: the graph turn raised.")
        elif not sample.record.get("any_call_succeeded"):
            budget.halt(f"Stopped after {what}: no model call succeeded (outage).")
        elif sample.record.get("corpus_failures"):
            budget.halt(f"Stopped after {what}: a corpus tool failed (index or embeddings).")
        elif check.get("empty_markers") or check.get("mismatched_markers"):
            budget.halt(
                f"Stopped after {what}: source texts could not be recovered "
                f"(empty {check.get('empty_markers')}, mismatched "
                f"{check.get('mismatched_markers')})."
            )
        elif rate_limited:
            budget.halt(
                f"Stopped after {what}: a graph call was rate limited ({rate_limited}); "
                "the run's own load may have caused it (ADR 0067)."
            )
        entry |= _entry(item, sample, None)
        entry |= {
            "question": sample.question,
            "reference": sample.reference,
            "answer": sample.answer,
            "response": sample.response,
            "record": sample.record,
            "judges": {},
        }
        if sample.scorable:
            results = await asyncio.gather(*(judged(judge, sample, kind) for judge in judges))
            writer = sample.record.get("answer_writer")
            for judge, result in zip(judges, results, strict=True):
                if result is None:
                    entry.setdefault("judge_skipped", {})[judge.judge] = _not_run(budget)
                    continue
                entry["judges"][judge.judge] = result.as_record() | {
                    "self_judged": writer == judge.judge
                }
                if not result.metered:
                    budget.halt(
                        f"Stopped after {configuration} {item['id']}: {judge.judge} judge "
                        "usage was not metered, so the cap cannot be enforced."
                    )
                if result.infrastructure_failures:
                    budget.halt(
                        f"Stopped after {configuration} {item['id']}: {judge.judge} judge "
                        f"infrastructure failure {result.infrastructure_failures}."
                    )
        keep(entry)
    return entries


async def run_all(
    questions: Sequence[Mapping[str, Any]],
    configurations: Sequence[str],
    runtime: RuntimeFactory,
    judges: Sequence[Scorer],
    budget: Budget,
    *,
    parallel: bool,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> RunResult:
    gates: dict[str, asyncio.Semaphore] = {
        j.judge: asyncio.Semaphore(JUDGE_PASSES_PER_PROVIDER) for j in judges
    }
    history = History()
    if parallel:
        groups = await asyncio.gather(
            *(
                run_configuration(c, questions, runtime, judges, budget, gates, history, progress)
                for c in configurations
            )
        )
    else:
        groups = [
            await run_configuration(c, questions, runtime, judges, budget, gates, history, progress)
            for c in configurations
        ]
    return RunResult([entry for group in groups for entry in group], budget)


def _max_call_cost(entries: Sequence[Mapping[str, Any]]) -> float:
    """The most expensive single model call of the run, turns and judges alike: the
    evidence that the safety margin covered the calls in flight."""
    costs = [0.0]
    for entry in entries:
        for call in (entry.get("record") or {}).get("llm_calls") or []:
            costs += [float(a.get("cost_usd") or 0.0) for a in call.get("attempts") or []]
        judged = (entry.get("judges") or {}).values()
        costs += [float(r.get("max_call_cost_usd") or 0.0) for r in judged]
    return max(costs)


def summarize(
    questions: Sequence[Mapping[str, Any]],
    configurations: Sequence[str],
    result: RunResult,
    judge_names: Sequence[str],
) -> dict[str, Any]:
    total = len(questions)
    by_config = {c: [e for e in result.entries if e["configuration"] == c] for c in configurations}
    complete = all(
        len(entries) == total
        and all(
            e["status"] == "answered" and set(judge_names) <= set(e.get("judges") or {})
            for e in entries
        )
        for entries in by_config.values()
    )
    tavily = sum(
        1
        for e in result.entries
        for event in (e.get("record") or {}).get("tool_events") or []
        if event.get("type") == "mcp_tool_call"
    )
    judge_calls_metered = sum(1 for e in result.entries for _ in (e.get("judges") or {}).values())
    return {
        "samples_requested": total,
        "configurations": list(configurations),
        "summary_by_configuration": {
            c: configuration_summary(c, entries, total) for c, entries in by_config.items()
        },
        "call_sites_by_configuration": {
            c: call_site_summary(entries) for c, entries in by_config.items()
        },
        "routing_distribution_routed_only": routing_distribution(by_config.get("routed", [])),
        "primary_judge_by_configuration": {c: primary_judge(c) for c in configurations},
        "metric_names": METRICS,
        "tavily_calls": tavily,
        "judge_passes": judge_calls_metered,
        "spent_usd": round(result.budget.spent, 6),
        "cap_usd": result.budget.cap,
        "margin_usd": round(result.budget.margin, 6),
        "limit_usd": round(result.budget.limit, 6),
        "within_cap": result.budget.spent <= result.budget.cap,
        "max_call_cost_usd": round(_max_call_cost(result.entries), 6),
        "cap_stops": result.budget.stops,
        "complete": complete,
    }


def _relative(path: Path) -> str:
    resolved = path.resolve()
    if resolved.is_relative_to(ASSIGNMENT_ROOT):
        return resolved.relative_to(ASSIGNMENT_ROOT).as_posix()
    return path.name


def online(
    args: argparse.Namespace,
    *,
    runtime: RuntimeFactory | None = None,
    judges: Sequence[Scorer] | None = None,
    settings: Settings | None = None,
    battery: BatteryFloor | None = None,
    index_checker: Callable[[Settings], dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The paid run. Returns (report, samples); tests pass labeled doubles."""
    if not (math.isfinite(args.max_usd) and args.max_usd > 0):
        raise ValueError("--max-usd must be a finite amount above zero.")
    settings = settings or Settings(_env_file=args.env_file)  # type: ignore[call-arg]
    questions_path = Path(args.questions)
    digest = verify_freeze(questions_path, Path(args.freeze_record))
    data = load_frozen_set(questions_path)
    questions = data["questions"]
    configurations = list(args.configurations or CONFIGURATIONS)
    missing = [p for p in ("openai", "anthropic", "google") if settings.provider_key(p) is None]
    if missing and runtime is None:
        raise RuntimeError(f"Provider keys are missing: {', '.join(missing)}.")
    redactor = Redactor(secrets_from(settings))
    checker = index_checker or (index_check if runtime is None else None)
    index = checker(settings) if checker else {"passed": None, "note": "test runtime"}
    if index.get("passed") is False:
        raise RuntimeError(f"The corpus index failed verification: {index.get('issues')}")
    started = provenance()
    digests = source_digests()
    floor = getattr(args, "battery_floor", None)
    if battery is None and floor is not None:
        battery = BatteryFloor(int(floor))
    budget = Budget(args.max_usd, battery=battery)
    judge_list = list(judges) if judges is not None else build_judges_for(settings)
    # Each finished sample is appended here at once, so a hard stop (lid, power, kill)
    # still leaves a record of the paid work; a normal finish removes it, because the
    # samples file then holds everything (ADR 0066).
    progress_path = progress_file(args)

    def progress(entry: dict[str, Any]) -> None:
        if progress_path is not None:
            line = json.dumps(ascii_value(redactor.value(entry)), sort_keys=True)
            with progress_path.open("a", encoding="ascii") as handle:
                handle.write(line + "\n")

    result = asyncio.run(
        run_all(
            questions,
            configurations,
            runtime or production_runtime(settings),
            judge_list,
            budget,
            parallel=args.parallel,
            progress=progress,
        )
    )
    summary = summarize(questions, configurations, result, [j.judge for j in judge_list])
    header = {
        "check": CHECK,
        "questions_file": _relative(questions_path),
        "questions_sha256": digest,
        "freeze_record": _relative(Path(args.freeze_record)),
        "started": started,
        "ended": provenance(),
        "source_digests": {
            k: v
            for k, v in digests.items()
            if k in ("application_set", "application_digest", "evaluator_digest")
        },
        "models": {p: settings.provider_model(p) for p in ("openai", "anthropic", "google")},
        "judges": {p: settings.provider_model(p) for p in JUDGE_PROVIDERS},
        "index": index,
        "judge_wrapper": {"bypass_temperature": True, "bypass_n": True},
        "judge_embeddings": settings.openai_embedding_model,
        "prices_verified_on": PRICES_VERIFIED_ON.isoformat(),
        "ragas_usage_tracking_disabled": os.environ.get("RAGAS_DO_NOT_TRACK") == "true",
        "parallel_configurations": bool(args.parallel),
        "battery_floor_percent": battery.floor if battery else None,
        "battery_readings": battery.readings if battery else [],
    }
    report = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        **header,
        "application_files": digests["application_files"],
        "evaluator_files": digests["evaluator_files"],
        **summary,
        "samples_file": _relative(Path(args.samples)) if args.samples else None,
        "passed": summary["complete"] and not budget.stops and summary["within_cap"],
        "limitations": [
            "One run per configuration; model output varies between runs.",
            "Latency here is local and, with parallel configurations, under concurrent "
            "load; the live latency is M9b.",
            "Costs are estimates from provider-reported usage and dated prices.",
            "In routed summary turns the Anthropic judge grades answers built from "
            "Anthropic Summary Agent drafts (ADR 0061 Section 4).",
            "Tavily credits are counted in tavily_calls and are not in the USD figures.",
        ],
    }
    samples = {"captured_at_utc": report["captured_at_utc"], **header, "samples": result.entries}
    return ascii_value(redactor.value(report)), ascii_value(redactor.value(samples))


def writable(path: Path) -> None:
    """Fail before any paid call if the output folder cannot take a new file."""
    probe = path.with_name(f".{path.name}.write-probe")
    probe.write_text("probe", encoding="ascii")
    probe.unlink()


def crash_report(args: argparse.Namespace, error: BaseException) -> dict[str, Any]:
    progress = Path(args.samples).with_suffix(".progress.jsonl")
    return {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "check": CHECK,
        "passed": False,
        "crashed": type(error).__name__,
        "progress_file": _relative(progress) if progress.exists() else None,
        "note": "The run ended before its report was written; every sample that finished "
        "is in the progress file, unchanged.",
        "ended": provenance(),
    }


def progress_file(args: argparse.Namespace) -> Path | None:
    """`<samples>.progress.jsonl` beside the samples file (refused if it exists)."""
    if not getattr(args, "samples", None):
        return None
    path = Path(args.samples).with_suffix(".progress.jsonl")
    if path.exists():
        raise FileExistsError("A progress file of an earlier run exists; choose a fresh path.")
    return path


def build_judges_for(settings: Settings) -> list[Scorer]:
    from src.eval.judges import build_judges

    return list(build_judges(settings))


# ------------------------------------------------------------------ CLI


def _write(path: str, value: Mapping[str, Any]) -> None:
    Path(path).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--validate", action="store_true")
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--online", action="store_true")
    parser.add_argument("--questions", required=True)
    parser.add_argument("--freeze-record")
    parser.add_argument("--env-file", default=str(ASSIGNMENT_ROOT / ".env"))
    parser.add_argument("--max-usd", type=float)
    parser.add_argument("--configurations", nargs="+", choices=CONFIGURATIONS)
    parser.add_argument("--parallel", action="store_true", help="Run configurations at once.")
    parser.add_argument(
        "--battery-floor",
        type=int,
        help="No new turn or judge pass below this battery percent (macOS pmset).",
    )
    parser.add_argument("--report", help="Fresh evidence path to write.")
    parser.add_argument("--samples", help="Fresh path for the per-sample record (--online).")
    args = parser.parse_args(argv)
    for path in (args.report, args.samples):
        if path and Path(path).exists():
            print("Refusing to overwrite existing evidence; choose a fresh path.", file=sys.stderr)
            return 2
    try:
        if args.validate:
            result = {
                "captured_at_utc": datetime.now(UTC).isoformat(),
                **validate(Path(args.questions)),
            }
            ok = bool(result["labels_valid"])
        elif args.plan:
            if not args.freeze_record:
                parser.error("--plan needs --freeze-record")
            digest = verify_freeze(Path(args.questions), Path(args.freeze_record))
            questions = load_frozen_set(Path(args.questions))["questions"]
            result = {
                "questions_sha256": digest,
                **plan(questions, args.configurations or CONFIGURATIONS),
            }
            ok = True
        else:
            if not (args.freeze_record and args.max_usd and args.report and args.samples):
                parser.error("--online needs --freeze-record, --max-usd, --report, and --samples")
            if not (math.isfinite(args.max_usd) and args.max_usd > 0):
                parser.error("--max-usd must be a finite amount above zero")
            for path in (args.report, args.samples):
                writable(Path(path))  # before any paid call (E13)
            try:
                report, samples = online(args)
            except BaseException as error:
                # The money may be spent: leave a failed report naming the progress file.
                _write(args.report, crash_report(args, error))
                raise
            _write(args.samples, samples)
            leftover = Path(args.samples).with_suffix(".progress.jsonl")
            if leftover.exists():
                leftover.unlink()  # the samples file now holds every entry
            result, ok = report, bool(report["passed"])
    except FrozenSetError as error:
        print(f"Frozen set problem: {error}", file=sys.stderr)
        return 2
    if args.report:
        _write(args.report, result)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
