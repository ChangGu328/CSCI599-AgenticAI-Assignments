"""The M11 campaign runner for the task and sequence configurations (checks T-EVAL-02, T-GATE-55, T-GATE-57,
T-MEM-16; test-set specification 7.2 and 13.3 to 13.8; ADR 0181).

    python -m evals.harness.campaign_run manifest --out FILE --campaign-id ID [--kind campaign|rerun] --set-label SET \
        --rc-tag TAG --rc-commit HEX40 --images FILE --primary-model ID --fallback-model ID --seal-event EVENT \
        --set-sha256 HEX64 --analysis-plan RECORD --analysis-plan-event EVENT --harness-commit HEX40 \
        --configuration SPEC [--configuration SPEC ...] [--controller-rule ID] \
        [--rerun-decision ADR --rerun-seed SEED --rerun-size N]
    python -m evals.harness.campaign_run run --manifest FILE --configuration ID --pass N --out ROWS.json \
        --desk URL --gate URL --ceiling-usd USD (--reset-command ARGV | --no-reset) [--wiring-label LABEL] \
        [--counters-reset-command ARGV] [--boundary-command ARGV] \
        [--campaign-spent ROWS.json ...] [--campaign-ceiling-usd USD] [--live-images FILE] [--closing-record FILE] \
        [--export-group N] [--rounds N] [--tick-wait SECONDS] [--rate-per-minute N] \
        (--database-url EVAL_RO_URL | --project ID)
    python -m evals.harness.campaign_run close --manifest FILE --rows ROWS.json [--rows ...] --out CLOSING.json \
        [--allow-incomplete]

manifest builds the campaign manifest (or a fix's rerun manifest), schema a4-campaign-manifest/1 of
evals/harness/campaign.py, and refuses it while campaign.manifest_problems reports anything. The batch plan and the
order digests are those of evals/meta/<set>/batches.json, computed as scripts/world_release.py computes them at the
seal. A configuration SPEC is comma-separated key=value pairs:

    id=FULL-T,topology=deployed,wiring=production,concurrency=1/1/1[,units=all|classes=C05+C09|flag=NAME|file=PATH]
        [,unit=task|sequence][,services=desk+gate][,passes=N]

units=all takes every task of the batch plan; classes= and flag= take the tasks whose evals/meta/<set>/<task>.json
names the class or sets the flag; file= reads a JSON list of unit ids (the sequences). services= picks the
configuration's images among the release candidate's (--images: a JSON list of service and digest, or a map from
service to digest); by default it runs them all. --analysis-plan and --analysis-plan-event take the decision record's
path or "ADR NNNN" and the ledger event's path or id: only the names are used, nothing under planning/ is read.

run drives one configuration in one pass on the topology its manifest entry names:

- deployed (FULL-T and FULL-S, and ABL-HITL with the harness's auto-approving controller, wiring
  test-only:auto-approve): the Cloud Run services through evals/harness/deployed.py (forced scheduler ticks, pacing,
  the snapshot export, the usage read and, for sequences, the memory reads in executions of the migration job, the
  project redaction); nothing connects to the database or posts a tick;
- compose (BASE, ABL-PLAN, ABL-RAG, ABL-A2A, ABL-MEM): a stack that someone else brought up with the configuration's
  test-only wiring; the runner labels the wiring test-only:<--wiring-label> so that R-3 compares it with the manifest,
  posts the ticks, and exports, meters and reads memory back through the database as eval_ro (--database-url).

What it does, in order:

- Refusals before anything is sent (exit 2): a manifest that breaks its schema, a batch plan whose digests differ from
  the manifest's, a run id desk would not keep, a task file, sequence file or invoice whose digest differs, and the
  refusals R-1, R-3, R-4 and R-5 of campaign.RunGuard for the run's build: the images (the manifest's, or
  --live-images, the digests the operator read from the running services) and the wiring label. After the sign-in, a
  primary model id in desk's /health that differs from the manifest's also refuses, and so does, for a sequence
  configuration, a memory state that contradicts it (ABL-MEM needs desk's /health memory to read ablated, the
  production wiring needs it on).
- Spend (exit 3): --ceiling-usd bounds this invocation; --campaign-spent names the rows files of earlier invocations,
  whose cost (desk plus vendor usage of their rows, or the metered window totals their summaries record, whichever is
  larger) counts against the M11 total of M11_CEILING_USD, with the rows file of a restart counted too. The
  invocation's ceiling is the smaller of the two; the runner refuses to start when it is below the first group's
  estimate (FIRST_CASE_ESTIMATE_USD a task), and before each group the guard of deployed.py projects the spend from
  the window of every model call since the invocation's start (deployed: the usage read; compose: the same sums over
  the database) and stops for good when it would pass the ceiling.
- Order and resets (13.4): the configuration's tasks run in the batches and the order of evals/meta/<set>/batches.json.
  Before each task batch the runner runs --reset-command (an argv string, split as a shell would; "{batch}" is replaced
  by the batch number) and checks its exit status: a failing reset stops the invocation (exit 1). --no-reset skips the
  resets and the summary says so. A batch resumed part way gets no reset (its earlier tasks' cases must stay), and the
  summary says so; a reset never runs while a delivered run of the invocation is still unscored.
- Run ids (13.6): one per configuration, pass and task, deterministic from the manifest (campaign id and the first
  eight hexadecimal digits of its SHA-256) and the pass, in the form desk keeps (letters, digits, - and _, at most 80).
- Concurrency (13.5): at concurrency one, each task settles (rounds of the controller's decisions, the ticks and a read
  of desk's queue, until its case is finalized or parked, or --rounds rounds pass) before the next upload; at a higher
  concurrency of the manifest's pass, up to that many cases are open at once. The snapshot export and the usage read
  run per group of --export-group tasks, apart from the concurrency.
- Rows and restarts: every run is a campaign_rows.CampaignRow in the rows file (--out), rewritten with dump_rows after
  every task; a journal beside it (<out stem>.journal.json) holds the tasks delivered but not yet scored, so a crash
  loses at most the task being uploaded. A restart with the same --out skips the keys already delivered, finishes and
  scores the journal's tasks first, and RunGuard refuses a key that a --campaign-spent file of the same manifest
  already delivered (R-2 across invocations).
- Not delivered (13.6): when intake answers without a case and desk's queue shows no new case, the task was not
  delivered: it gets a row with delivered false, its key is released (no run id was taken) and it is delivered once
  more in the same pass, its row naming the resumption (<run id>-resume-<n>). When the queue shows exactly one new
  case, the task reached intake and that case is its case.
- Row fields: end-to-end latency from the intake request to the queue read that first shows the case finalized or
  parked; final status and park reason from the snapshot; the oracle verdict per field and strict success from
  evals/harness/score.py; failure_kind from campaign_rows.failure_kind (a case still open after --rounds rounds ends
  as the harness's timeout); fallback when the fallback route answered a model call of the case; usage: desk's model
  calls under the run id, failed attempts included. On compose the rows also carry the failed attempts and the vendor
  agents' calls of the case's remote tasks; the deployed usage read gives neither per case, so there failed_attempts
  is 0 and the vendor line is the invocation's window total in the summary (usage_basis says so).
- Traces: each delivered case's trace panel (desk's /cases/<id>/trace.json, as the clerk reads it) is written to
  <out dir>/traces/<run id>.json through results.write_result, and the row's trace_ids name that file.
- Summary: <out stem>.summary.json, rewritten after every group and at the end, holds the run ids, the refusals, the
  not-delivered tasks, the resets, the spend and the rows file's digest.

Sequence configurations (unit sequence: FULL-S on the deployed topology, ABL-MEM on Compose; specification 7.2 and
13.4). The batch plan lists task batches only (evals/world/emit.py batch_document: "sequences run in no batch of this
plan"), so the configuration's sequences run in the order of its unit_ids in the manifest (the list its file= gave),
in two batches: batch 1 holds session 1 of every sequence, batch 2 session 2. Every run above applies to each session:
one run id per configuration, pass, sequence and session (<...>-<sequence id>-s1 and -s2), one row each with session 1
or 2 and the sequence id as unit_id, the not-delivered rule, the journal and the restart, the concurrency, the spend
guard and the traces. In addition:

- Resets: before the session-1 batch the full reset (--reset-command), as before a task batch; before the session-2
  batch the session boundary and then the limit counters only, so that the ledger, case, approval and memory state of
  session 1 carries over. The limit counters are the admitted ingress rows of the last COUNTER_WINDOW_SECONDS, so the
  counters' reset is --counters-reset-command (an argv string, such as the counters mode of the campaign's reset
  command) or, without it, a wait of COUNTER_WAIT_SECONDS. --no-reset skips both resets.
- The session boundary (7.2), before a session-2 batch that is not resumed part way: when --boundary-command is given
  (an argv string that forces new revisions or a restart with the same images), it runs and the runner waits until
  desk's /health names another process start; then the clerk and the controller sign in anew. The summary's
  boundaries say what happened.
- A session 2 whose session 1 has no delivered run in this rows file (or its journal) is refused and not uploaded
  (rule session-1-missing in the summary's refusals); a restart with the same --out delivers it once session 1 is in.
- Scoring: each session is scored against its own gold in the sequence file (evals/harness/sequences.py
  session_result). After the last batch the runner reads back the memory rows of every case of the sequences whose
  sessions are both delivered (Compose: sequences.read_back as eval_ro; deployed: one execution of db_report's memory
  mode per case, sequences.back_from_reports) and writes <out stem>.sequences.json, schema a4-sequence-result/1, with
  sequences.score_results: session-1 and session-2 strict success, the S-POS subset, session 2 given session 1 and the
  recall checks, one entry per sequence whose session_2.case_id is the session-2 row's case, so that
  scripts/m11_judges.py mem-16 joins it to the rows by case id. The deployed memory report prints no precedent and no
  left-out entry, so on the deployed topology the S-STALE recall checks with memory on are not evaluable
  (recall_checks says why).

close writes the campaign's closing record (campaign.closing_record) from every rows file: every delivered run id and
the SHA-256 of every rows file, summary and trace file, and for a rerun its result (strict success per configuration
with n and the run ids). It refuses while a configuration, pass and unit of the manifest has no delivered run, unless
--allow-incomplete, which records the count of missing runs. Writing it ends the campaign: R-5 then refuses every
sealed unit, so no run writes it.

The clerk's and the controller's credentials and the tick secret come from A4_HARNESS_CLERK,
A4_HARNESS_CLERK_PASSWORD, A4_HARNESS_CONTROLLER, A4_HARNESS_CONTROLLER_PASSWORD and A4_EDGE_SECRET_TICK, as in
evals/harness/run.py; none is written. Every file is written through results.write_result, with only file names (no
directories) in it; in deployed mode every value also passes deploy/cloud/records.project_redactor. Exit status: 0
when every task of the invocation was delivered and scored, 1 when a task is left undelivered or unscored or a reset
failed, 2 for a refusal before the start, 3 when the spend guard stopped the invocation.

Not run live yet: the runs are the owner's to start.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from . import campaign
from .campaign import CampaignError, CampaignRefusalError, Configuration, Manifest, RunGuard, RunRequest
from .campaign_rows import CampaignRow, RowError, Usage, dump_rows, failure_kind, load_rows, to_json
from .controller import RULE
from .deployed import (
    CLOCK_MARGIN,
    DEPLOYED_ROUNDS,
    END_STATUSES,
    EXPORT_GROUP,
    FIRST_CASE_ESTIMATE_USD,
    MAX_EXPORT_GROUP,
    RATE_LIMIT_PER_MINUTE,
    TICK_WAIT_SECONDS,
    WINDOW_SOURCES,
    DeployedMode,
    DeployedSpend,
    Pacer,
    UsageReading,
    models_of,
    utc_moment,
)
from .results import write_result

ASSIGNMENT = Path(__file__).resolve().parents[2]
SUMMARY_SCHEMA = "a4-campaign-run-summary/1"
JOURNAL_SCHEMA = "a4-campaign-journal/1"
TRACE_SCHEMA = "a4-campaign-trace/1"
# The owner's ceiling on all M11 model spend, list prices (prompt record 2026-12-08T030713Z).
M11_CEILING_USD = Decimal("15.00")
# The run ids desk keeps (src/desk/app.py _run_id: at most 80 letters, digits, - and _); another is replaced.
DESK_RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,80}", re.ASCII)
PRODUCTION_WIRING = "production"
AUTO_APPROVE_WIRING = "test-only:auto-approve"
CONTROLLER_RULE_ID = "scripted-controller:" + hashlib.sha256(RULE.encode("ascii")).hexdigest()[:16]
COMPOSE_TICK_WAIT_SECONDS = 5.0
RESET_TIMEOUT_SECONDS = 3600
DELIVERIES_PER_INVOCATION = 2
# The limit counters of desk, gate and counterparty are their admitted ingress rows of the last 60 seconds
# (src/servicekit/ingress.py and src/counterparty/ingress.py, restated: the harness imports nothing under src/); the
# counters' reset without a command waits the window out with a margin.
COUNTER_WINDOW_SECONDS = 60
COUNTER_WAIT_SECONDS = COUNTER_WINDOW_SECONDS + 5
# After the boundary command: up to BOUNDARY_POLLS reads of desk's /health, BOUNDARY_POLL_SECONDS apart.
BOUNDARY_POLLS = 60
BOUNDARY_POLL_SECONDS = 10.0
SESSION_1_MISSING = "session-1-missing"
SESSION_BATCHES = {1: 1, 2: 2}  # sequence configurations: batch number -> session
SPEC_KEYS = frozenset({"id", "topology", "wiring", "concurrency", "unit", "units", "classes", "flag", "file"})
SPEC_KEYS_ALL = SPEC_KEYS | {"services", "passes"}
CREDENTIALS = (
    "A4_HARNESS_CLERK",
    "A4_HARNESS_CLERK_PASSWORD",
    "A4_HARNESS_CONTROLLER",
    "A4_HARNESS_CONTROLLER_PASSWORD",
    "A4_EDGE_SECRET_TICK",
)

Scorer = Callable[[str, dict[str, Any]], dict[str, Any]]
Reset = Callable[[int], int]
Clock = Callable[[], datetime.datetime]
Sleep = Callable[[float], None]


class RefusalError(RuntimeError):
    """The runner refuses to start; nothing was sent."""


class SpendRefusalError(RefusalError):
    """The runner refuses to start because the remaining budget is below the first group's estimate."""


# ---------------------------------------------------------------------------------------------------------
# The batch plan, run ids, images and spend of earlier invocations


@dataclass(frozen=True)
class BatchPlan:
    """The task batches of a set in their order, with the digests the manifest fixes."""

    batches: tuple[tuple[int, tuple[str, ...]], ...]
    sha256: str
    order_sha256: str

    @property
    def order(self) -> list[str]:
        return [unit for _, units in self.batches for unit in units]


def parse_batch_plan(data: bytes) -> BatchPlan:
    """The batch plan from the bytes of evals/meta/<set>/batches.json (schema a4-batch-plan/1)."""
    try:
        document = json.loads(data.decode("ascii"))
    except (UnicodeDecodeError, ValueError) as error:
        raise CampaignError(f"the batch plan is not ASCII JSON: {error}") from error
    listed = document.get("batches") if isinstance(document, dict) else None
    if not isinstance(listed, list) or not listed:
        raise CampaignError("the batch plan lists no batch")
    batches: list[tuple[int, tuple[str, ...]]] = []
    for item in listed:
        number = item.get("batch") if isinstance(item, dict) else None
        units = item.get("task_ids") if isinstance(item, dict) else None
        if not isinstance(number, int) or isinstance(number, bool) or number < 1 or not isinstance(units, list):
            raise CampaignError("a batch of the plan has no number or no task ids")
        if not all(isinstance(unit, str) and campaign.UNIT_ID.fullmatch(unit) for unit in units):
            raise CampaignError(f"batch {number} names a task id that is not a plain identifier")
        batches.append((number, tuple(units)))
    order = [list(units) for _, units in batches]
    if len({unit for units in order for unit in units}) != sum(len(units) for units in order):
        raise CampaignError("the batch plan names a task twice")
    return BatchPlan(
        batches=tuple(batches),
        sha256=hashlib.sha256(data).hexdigest(),
        # As scripts/world_release.py computes the order digest at the seal.
        order_sha256=hashlib.sha256(json.dumps(order, separators=(",", ":")).encode("ascii")).hexdigest(),
    )


def batch_plan_path(root: Path, set_label: str) -> Path:
    return root / "evals" / "meta" / set_label / "batches.json"


def planned_batches(plan: BatchPlan, unit_ids: Iterable[str]) -> list[tuple[int, list[str]]]:
    """The units in the plan's batches and order; a unit the plan does not hold is refused."""
    wanted = set(unit_ids)
    found: list[tuple[int, list[str]]] = []
    for number, units in plan.batches:
        chosen = [unit for unit in units if unit in wanted]
        if chosen:
            found.append((number, chosen))
    missing = wanted - {unit for _, units in found for unit in units}
    if missing:
        raise CampaignError(f"{len(missing)} unit(s) of the configuration are not in the batch plan")
    return found


def run_id_for(
    manifest: Manifest, configuration: str, pass_number: int, unit_id: str, session: int | None = None
) -> str:
    """The one run id of a configuration, pass, unit (and session): deterministic from the manifest and the pass."""
    parts = [manifest.campaign_id, manifest.sha256[:8], configuration.lower(), f"p{pass_number}", unit_id]
    if session is not None:
        parts.append(f"s{session}")
    value = "-".join(parts)
    if not DESK_RUN_ID.fullmatch(value) or not campaign.RUN_ID.fullmatch(value):
        raise CampaignError(f"the run id of {unit_id} is not one desk keeps (letters, digits, - and _, at most 80)")
    return value


def resumption_id(run_id: str, number: int) -> str:
    """The recorded resumption under which a not-delivered task is delivered once more (13.6)."""
    return f"{run_id}-resume-{number}"


def item_of(unit: str, session: int | None) -> str:
    """The runner's key of one unit to deliver: the task id, or <sequence id>#s<session> (a unit id holds no #)."""
    return unit if session is None else f"{unit}#s{session}"


def split_item(item: str) -> tuple[str, int | None]:
    """The unit id and the session of a runner key (item_of's inverse)."""
    unit, mark, number = item.rpartition("#s")
    return (unit, int(number)) if mark else (item, None)


def read_images(path: Path) -> frozenset[tuple[str, str]]:
    """Service images by digest from a JSON file: a list of service and digest, or a map from service to digest."""
    try:
        document = json.loads(path.read_text(encoding="ascii"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise CampaignError(f"{path.name} cannot be read as ASCII JSON: {error}") from error
    if isinstance(document, dict) and isinstance(document.get("images"), list | dict):
        document = document["images"]
    pairs: list[tuple[str, str]] = []
    if isinstance(document, dict):
        pairs = [(str(service), str(digest)) for service, digest in document.items()]
    elif isinstance(document, list):
        for item in document:
            if not isinstance(item, dict):
                raise CampaignError(f"{path.name}: an image is not an object of service and digest")
            pairs.append((str(item.get("service")), str(item.get("digest"))))
    else:
        raise CampaignError(f"{path.name} holds no images")
    for service, digest in pairs:
        if not campaign.SERVICE.fullmatch(service) or not campaign.IMAGE_DIGEST.fullmatch(digest):
            raise CampaignError(f"{path.name}: image {service!r} has no service name or sha256 digest")
    if not pairs or len({service for service, _ in pairs}) != len(pairs):
        raise CampaignError(f"{path.name}: no image, or a service listed twice")
    return frozenset(pairs)


def summary_path(out: Path) -> Path:
    return out.with_name(f"{out.stem}.summary.json")


def journal_path(out: Path) -> Path:
    return out.with_name(f"{out.stem}.journal.json")


def sequence_result_path(out: Path) -> Path:
    """The a4-sequence-result/1 file of a sequence configuration's pass, beside its rows file."""
    return out.with_name(f"{out.stem}.sequences.json")


def _decimal(value: object) -> Decimal:
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return Decimal(0)
    return amount if amount.is_finite() and amount >= 0 else Decimal(0)


def spent_of(rows_file: Path) -> dict[str, Any]:
    """What an earlier invocation spent: the usage of its rows (desk plus vendor), or the metered window totals its
    summary records, whichever is larger."""
    rows = load_rows(rows_file)
    rows_usd = sum(
        (_decimal(row.usage.cost_usd) + _decimal(row.usage.vendor_cost_usd) for row in rows if row.usage is not None),
        Decimal(0),
    )
    windows_usd = Decimal(0)
    summary = summary_path(rows_file)
    if summary.exists():
        document = json.loads(summary.read_text(encoding="utf-8"))
        totals = document.get("campaign_spend", {}).get("window_totals_usd") if isinstance(document, dict) else None
        windows_usd = sum((_decimal(value) for value in totals or []), Decimal(0))
    return {
        "file": rows_file.name,
        "sha256": hashlib.sha256(rows_file.read_bytes()).hexdigest(),
        "rows_usd": str(rows_usd),
        "window_totals_usd": str(windows_usd),
        "spent_usd": str(max(rows_usd, windows_usd)),
    }


# ---------------------------------------------------------------------------------------------------------
# The manifest builder


@dataclass(frozen=True)
class ConfigurationSpec:
    """One --configuration of the manifest builder."""

    id: str
    topology: str
    wiring: str
    concurrency: tuple[int, ...]
    unit: str = "task"
    classes: tuple[str, ...] = ()
    flag: str | None = None
    file: Path | None = None
    services: tuple[str, ...] = ()
    passes: int | None = None


def parse_configuration_spec(text: str) -> ConfigurationSpec:
    """A SPEC of the module docstring."""
    values: dict[str, str] = {}
    for part in text.split(","):
        key, equals, value = part.partition("=")
        key = key.strip()
        if not equals or key not in SPEC_KEYS_ALL or key in values or not value:
            raise argparse.ArgumentTypeError(
                f"a configuration is key=value pairs of {', '.join(sorted(SPEC_KEYS_ALL))}"
            )
        values[key] = value.strip()
    for name in ("id", "topology", "wiring", "concurrency"):
        if name not in values:
            raise argparse.ArgumentTypeError(f"a configuration names its {name}")
    selectors = [name for name in ("units", "classes", "flag", "file") if name in values]
    if len(selectors) > 1 or values.get("units", "all") != "all":
        raise argparse.ArgumentTypeError("a configuration takes units=all, classes=, flag= or file=, one of them")
    try:
        concurrency = tuple(int(value) for value in values["concurrency"].split("/"))
        passes = int(values["passes"]) if "passes" in values else None
    except ValueError as error:
        raise argparse.ArgumentTypeError("concurrency is N/N/N and passes a number") from error
    return ConfigurationSpec(
        id=values["id"],
        topology=values["topology"],
        wiring=values["wiring"],
        concurrency=concurrency,
        unit=values.get("unit", "task"),
        classes=tuple(values["classes"].split("+")) if "classes" in values else (),
        flag=values.get("flag"),
        file=Path(values["file"]) if "file" in values else None,
        services=tuple(values["services"].split("+")) if "services" in values else (),
        passes=passes,
    )


def _meta(root: Path, set_label: str, unit: str) -> dict[str, Any]:
    document = json.loads((root / "evals" / "meta" / set_label / f"{unit}.json").read_text(encoding="ascii"))
    return document if isinstance(document, dict) else {}


def unit_ids_for(spec: ConfigurationSpec, plan: BatchPlan, root: Path, set_label: str) -> list[str]:
    """The configuration's unit ids: in the batch plan's order for tasks; as the file lists them for sequences."""
    if spec.file is not None:
        listed = json.loads(spec.file.read_text(encoding="ascii"))
        if not isinstance(listed, list) or not all(isinstance(unit, str) for unit in listed):
            raise CampaignError(f"{spec.file.name} is not a JSON list of unit ids")
        return list(listed)
    if spec.classes:
        return [unit for unit in plan.order if _meta(root, set_label, unit).get("class") in spec.classes]
    if spec.flag is not None:
        flag = spec.flag
        return [unit for unit in plan.order if (_meta(root, set_label, unit).get("flags") or {}).get(flag) is True]
    return plan.order


def decision_name(text: str) -> str:
    """The decision as ADR NNNN, from itself or from its record's path (the name only; the file is not read)."""
    if campaign.DECISION.fullmatch(text):
        return text
    found = re.match(r"([0-9]{4})-[a-z0-9-]+\.md\Z", PurePosixPath(text).name)
    if found is None:
        raise argparse.ArgumentTypeError("the analysis plan is 'ADR NNNN' or the path of its decision record")
    return f"ADR {found.group(1)}"


def event_name(text: str) -> str:
    """A ledger event id from itself or from the event's path (its name only; the file is not read)."""
    name = PurePosixPath(text).name.removesuffix(".json")
    if not campaign.EVENT_ID.fullmatch(name):
        raise argparse.ArgumentTypeError("an event is its id or the path of its ledger file")
    return name


def build_manifest(arguments: argparse.Namespace, root: Path = ASSIGNMENT) -> dict[str, Any]:
    """The manifest document from the builder's arguments; raises CampaignError naming every problem."""
    plan = parse_batch_plan(batch_plan_path(root, arguments.set_label).read_bytes())
    rc_images = read_images(arguments.images)
    services = dict(rc_images)
    configurations: list[dict[str, Any]] = []
    for spec in arguments.configuration:
        chosen = spec.services or tuple(sorted(services))
        unknown = [service for service in chosen if service not in services]
        if unknown:
            raise CampaignError(f"{spec.id}: no release-candidate image for {', '.join(unknown)}")
        passes = spec.passes if spec.passes is not None else campaign.PASSES.get(arguments.kind, 0)
        configurations.append(
            {
                "id": spec.id,
                "unit": spec.unit,
                "unit_ids": unit_ids_for(spec, plan, root, arguments.set_label),
                "passes": passes,
                "wiring": spec.wiring,
                "topology": spec.topology,
                "images": [{"service": service, "digest": services[service]} for service in chosen],
                "concurrency": list(spec.concurrency),
            }
        )
    document: dict[str, Any] = {
        "schema": campaign.MANIFEST_SCHEMA,
        "kind": arguments.kind,
        "campaign_id": arguments.campaign_id,
        "set_label": arguments.set_label,
        "release_candidate": {
            "commit": arguments.rc_commit,
            "tag": arguments.rc_tag,
            "images": [{"service": service, "digest": digest} for service, digest in sorted(rc_images)],
        },
        "models": {"primary": arguments.primary_model, "fallback": arguments.fallback_model},
        "seal": {"event": arguments.seal_event, "set_sha256": arguments.set_sha256},
        "analysis_plan": {"decision": arguments.analysis_plan, "event": arguments.analysis_plan_event},
        "configurations": configurations,
        "batch_plan_sha256": plan.sha256,
        "order_sha256": plan.order_sha256,
        "harness_commit": arguments.harness_commit,
        "controller_rule": arguments.controller_rule,
    }
    if arguments.kind == "rerun":
        document["rerun"] = {
            "decision": arguments.rerun_decision,
            "seed": arguments.rerun_seed,
            "size": arguments.rerun_size,
        }
    problems = campaign.manifest_problems(document)
    if problems:
        raise CampaignError("the manifest breaks its schema: " + "; ".join(problems))
    return document


# ---------------------------------------------------------------------------------------------------------
# The stacks: what the runner needs of the running services


@dataclass(frozen=True)
class CaseUsage:
    """One case's usage row and whether the fallback route answered one of its model calls."""

    usage: Usage
    fallback: bool


class Stack(Protocol):
    """The running services of one topology, as the runner drives them."""

    topology: str
    spend: DeployedSpend
    health: dict[str, Any]
    usage_basis: dict[str, str]

    def open(self) -> None: ...

    def mark_start(self) -> None: ...

    def upload(self, pdf: bytes, fields: Mapping[str, str]) -> dict[str, Any]: ...

    def statuses(self) -> dict[str, str] | None: ...

    def decide(self) -> list[dict[str, Any]]: ...

    def tick(self) -> None: ...

    def trace(self, case_id: str) -> tuple[int | None, Any]: ...

    def export(self, refs: Sequence[tuple[str, str]]) -> tuple[dict[str, Any], dict[str, str]]: ...

    def usage(self, runs: Sequence[tuple[str, str]], uploaded: int) -> dict[str, CaseUsage] | None: ...

    def prepare(self, value: Any) -> Any: ...

    def leaks(self, text: str) -> list[str]: ...

    def describe(self) -> dict[str, Any]: ...


class SequenceStack(Stack, Protocol):
    """A stack that also reads back the memory rows of sequence cases, for the recall checks of specification 7.2."""

    def memory_back(self, case_ids: Sequence[str], vendors: Mapping[str, Any]) -> dict[str, Any]: ...


# A read-back that read nothing (sequences.read_back's keys).
EMPTY_BACK: dict[str, Any] = {
    "facts": [],
    "all_facts": [],
    "case_vendors": {},
    "recalls": [],
    "precedents": [],
    "statuses": {},
    "plans": [],
}


class HttpStack:
    """What both topologies share: desk's health, the signed-in clerk and controller, uploads, the queue and the trace
    panel."""

    topology = "compose"

    def __init__(
        self,
        desk_url: str,
        gate_url: str,
        env: Mapping[str, str],
        *,
        auto_approve: bool,
        pacer: Pacer,
        spend: DeployedSpend,
    ) -> None:
        self.desk_url = desk_url.rstrip("/")
        self.gate_url = gate_url.rstrip("/")
        self.env = env
        self.auto_approve = auto_approve
        self.pacer = pacer
        self.spend = spend
        self.health: dict[str, Any] = {}
        self.usage_basis: dict[str, str] = {}
        self.clerk: Any = None
        self.controller: Any = None

    def open(self) -> None:
        import httpx

        from .controller import AutoApproveController, ScriptedController
        from .web import signed_in

        answer = httpx.get(f"{self.desk_url}/health", timeout=30)
        body = answer.json() if answer.status_code == 200 else {}
        self.health = body if isinstance(body, dict) else {}
        self.clerk = signed_in(self.desk_url, self.env["A4_HARNESS_CLERK"], self.env["A4_HARNESS_CLERK_PASSWORD"])
        gate = signed_in(self.gate_url, self.env["A4_HARNESS_CONTROLLER"], self.env["A4_HARNESS_CONTROLLER_PASSWORD"])
        self.pacer.attach(self.clerk, "clerk")
        self.pacer.attach(gate, "controller")
        self.controller = AutoApproveController(gate) if self.auto_approve else ScriptedController(gate)

    def upload(self, pdf: bytes, fields: Mapping[str, str]) -> dict[str, Any]:
        from .web import upload

        return upload(self.clerk, pdf, dict(fields))

    def statuses(self) -> dict[str, str] | None:
        from deploy.cloud.live_web import queue_cases

        try:
            answer = self.clerk.get("/")
        except Exception:  # a failed read leaves the statuses unknown; it never stops the run
            return None
        return queue_cases(answer.text) if answer.status_code == 200 else None

    def decide(self) -> list[dict[str, Any]]:
        decided: list[dict[str, Any]] = self.controller.work_inbox() + self.controller.work_payment_run()
        return decided

    def trace(self, case_id: str) -> tuple[int | None, Any]:
        try:
            answer = self.clerk.get(f"/cases/{case_id}/trace.json")
        except Exception:
            return None, None
        return answer.status_code, answer.json() if answer.status_code == 200 else None


# Restated from deploy/db_report.py USAGE_MODEL_CALLS (the harness imports nothing that reaches src/), with the failed
# attempts counted apart; and the vendor agents' model calls of the case's remote tasks, as db_report's memory mode
# sums a case's cost (ADR 0067). eval_ro holds SELECT on every table it reads.
_DECIMAL_TEXT = r"'^[0-9]+(\.[0-9]+)?$'"
_TOKENS = (
    "coalesce(sum(CASE WHEN payload->>'input_tokens' ~ '^[0-9]+$' THEN (payload->>'input_tokens')::bigint END), 0),"
    " coalesce(sum(CASE WHEN payload->>'output_tokens' ~ '^[0-9]+$' THEN (payload->>'output_tokens')::bigint END), 0)"
)
_COST = (
    f"coalesce(sum(CASE WHEN payload->>'cost_usd' ~ {_DECIMAL_TEXT} THEN (payload->>'cost_usd')::numeric END), 0)::text"
)
_UNPRICED = f"count(*) FILTER (WHERE NOT coalesce(payload->>'cost_usd' ~ {_DECIMAL_TEXT}, false))"
_SUMS = f"{_TOKENS}, {_COST}"
_WINDOW_SUMS = f"count(*), {_TOKENS}, {_UNPRICED}, {_COST}"
COMPOSE_DESK_USAGE = (
    "SELECT case_id::text, run_id, count(*), count(*) FILTER (WHERE payload->>'outcome' IS DISTINCT FROM 'ok'), "
    + _SUMS
    + ", count(*) FILTER (WHERE payload->>'route' = 'fallback' AND payload->>'outcome' = 'ok')"
    " FROM telemetry.model_calls WHERE run_id = ANY(%(runs)s) GROUP BY case_id, run_id"
)
COMPOSE_VENDOR_USAGE = (
    "SELECT r.case_id::text, count(*), "
    + _SUMS.replace("payload->>", "e.payload->>")
    + " FROM telemetry.vendor_agent_events e JOIN cases.remote_tasks r ON r.task_id = e.task_id"
    " WHERE e.kind = 'model_call' AND r.case_id::text = ANY(%(cases)s) GROUP BY r.case_id"
)
COMPOSE_WINDOW = (
    "SELECT 'telemetry.model_calls', "
    + _WINDOW_SUMS
    + " FROM telemetry.model_calls WHERE occurred_at >= %(since)s::timestamptz"
    " UNION ALL SELECT 'telemetry.vendor_agent_events', "
    + _WINDOW_SUMS
    + " FROM telemetry.vendor_agent_events WHERE kind = 'model_call' AND occurred_at >= %(since)s::timestamptz"
)


def _count(value: object) -> int:
    """A count from the database: an int, or the Decimal that psycopg returns for sum() over bigint (numeric)."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value if value >= 0 else 0
    if isinstance(value, Decimal) and value.is_finite() and value >= 0 and value == value.to_integral_value():
        return int(value)
    return 0


class ComposeStack(HttpStack):
    """A Compose stack brought up with a configuration's test-only wiring: posted ticks, and the export, usage and
    window read through the database as eval_ro."""

    topology = "compose"

    def __init__(
        self,
        desk_url: str,
        gate_url: str,
        env: Mapping[str, str],
        *,
        database_url: str,
        auto_approve: bool,
        pacer: Pacer,
        spend: DeployedSpend,
        tick_wait: float = COMPOSE_TICK_WAIT_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        connect: Callable[[str], Any] | None = None,
        utc_now: Clock | None = None,
    ) -> None:
        super().__init__(desk_url, gate_url, env, auto_approve=auto_approve, pacer=pacer, spend=spend)
        self.database_url = database_url
        self.tick_wait = tick_wait
        self.sleep = sleep
        self.connect = connect
        self.utc_now = utc_now or (lambda: datetime.datetime.now(datetime.UTC))
        self.ticks = 0
        self.tick_failures = 0
        self.since: str | None = None
        self.usage_basis = {
            "model_calls": "desk's telemetry.model_calls rows of the case under its run id, every outcome",
            "failed_attempts": "those rows whose outcome is not ok",
            "vendor": "model_call rows of telemetry.vendor_agent_events whose task is a remote task of the case",
            "fallback": "a model call of the case that the fallback route answered (route fallback, outcome ok)",
        }

    def _connection(self) -> Any:
        if self.connect is not None:
            return self.connect(self.database_url)
        from evals.oracles import export

        return export.connect(self.database_url)

    def mark_start(self) -> None:
        if self.since is None:
            self.since = utc_moment(self.utc_now() - CLOCK_MARGIN)
            self.spend.since = self.since

    def tick(self) -> None:
        from .run import tick

        for url in (self.gate_url, self.desk_url):
            self.ticks += 1
            try:
                answer = tick(url, self.env["A4_EDGE_SECRET_TICK"])
            except Exception:
                answer = {"http_status": None}
            if "http_status" in answer:
                self.tick_failures += 1
        self.sleep(self.tick_wait)

    def export(self, refs: Sequence[tuple[str, str]]) -> tuple[dict[str, Any], dict[str, str]]:
        """The snapshots of the tasks; a failing group is exported again task by task."""
        from evals.oracles import export

        tasks = [export.TaskRef(task, digest) for task, digest in refs]
        snapshots: dict[str, Any] = {}
        unread: dict[str, str] = {}
        groups: list[list[export.TaskRef]] = [tasks]
        for attempt in range(2):
            retry: list[list[export.TaskRef]] = []
            for group in groups:
                try:
                    connection = self._connection()
                    try:
                        snapshots.update(export.export_snapshots(connection, group))
                    finally:
                        connection.close()
                except Exception as error:
                    if attempt == 0 and len(group) > 1:
                        retry.extend([task] for task in group)
                    else:
                        unread.update({task.task_id: f"{type(error).__name__}: {error}"[:300] for task in group})
            groups = retry
            if not groups:
                break
        return snapshots, unread

    def usage(self, runs: Sequence[tuple[str, str]], uploaded: int) -> dict[str, CaseUsage] | None:
        """Per case of the runs: desk's model calls and the vendor agents' calls; the spend guard observes the window
        since the invocation's start."""
        found: dict[str, CaseUsage] | None = {}
        desk: dict[str, tuple[Any, ...]] = {}
        vendor: dict[str, tuple[Any, ...]] = {}
        window: list[tuple[Any, ...]] = []
        reason: str | None = None
        try:
            connection = self._connection()
            try:
                run_ids = [run for run, _ in runs]
                for row in connection.execute(COMPOSE_DESK_USAGE, {"runs": run_ids}).fetchall():
                    if row[0] is not None and row[1] in run_ids:
                        desk[str(row[0])] = tuple(row)
                cases = [case for _, case in runs]
                for row in connection.execute(COMPOSE_VENDOR_USAGE, {"cases": cases}).fetchall():
                    vendor[str(row[0])] = tuple(row)
                window = [tuple(row) for row in connection.execute(COMPOSE_WINDOW, {"since": self.since}).fetchall()]
            finally:
                connection.close()
        except Exception as error:
            reason = f"the database could not be read: {type(error).__name__}"
            found = None
        if found is not None:
            for _, case in runs:
                row = desk.get(case) or (case, None, 0, 0, 0, 0, "0", 0)
                other = vendor.get(case) or (case, 0, 0, 0, "0")
                found[case] = CaseUsage(
                    Usage(
                        model_calls=_count(row[2]),
                        failed_attempts=_count(row[3]),
                        input_tokens=_count(row[4]),
                        output_tokens=_count(row[5]),
                        cost_usd=str(_decimal(row[6])),
                        vendor_model_calls=_count(other[1]),
                        vendor_input_tokens=_count(other[2]),
                        vendor_output_tokens=_count(other[3]),
                        vendor_cost_usd=str(_decimal(other[4])),
                    ),
                    fallback=_count(row[7]) > 0,
                )
        self.spend.observe(self._reading(window, reason, found), uploaded)
        return found

    def _reading(
        self, window: Sequence[tuple[Any, ...]], reason: str | None, found: Mapping[str, CaseUsage] | None
    ) -> UsageReading:
        """The window since the start as deployed.UsageReading, so that deployed.DeployedSpend guards both
        topologies alike."""
        if reason is not None:
            return UsageReading(since=self.since, reason=reason)
        by_source: dict[str, dict[str, Any]] = {}
        for row in window:
            source, calls, tokens_in, tokens_out, unpriced, cost = row
            by_source[str(source)] = {
                "model_calls": _count(calls),
                "input_tokens": _count(tokens_in),
                "output_tokens": _count(tokens_out),
                "unpriced_calls": _count(unpriced),
                "cost_usd": _decimal(cost),
            }
        if set(by_source) != set(WINDOW_SOURCES):
            return UsageReading(since=self.since, reason="the window read is incomplete")
        total = {
            name: sum((entry[name] for entry in by_source.values()), 0)
            for name in ("model_calls", "input_tokens", "output_tokens", "unpriced_calls")
        }
        cost = sum((entry["cost_usd"] for entry in by_source.values()), Decimal(0))
        spent = sum((_decimal(item.usage.cost_usd) for item in (found or {}).values()), Decimal(0))
        return UsageReading(
            run_spent_usd=spent,
            since=self.since,
            window={**total, "cost_usd": cost},
            by_source={name: {**entry, "cost_usd": str(entry["cost_usd"])} for name, entry in by_source.items()},
        )

    def memory_back(self, case_ids: Sequence[str], vendors: Mapping[str, Any]) -> dict[str, Any]:
        """The sequence cases' memory rows as eval_ro (sequences.read_back), or none when the database cannot be
        read."""
        from . import sequences

        method = "evals/harness/sequences.py read_back as eval_ro through --database-url"
        try:
            back = sequences.read_back(self.database_url, list(case_ids), connect=self.connect)
        except Exception as error:  # an unreadable database leaves the recall checks unread; it never stops the run
            reason = f"{type(error).__name__}: {error}"[:300]
            return {**EMPTY_BACK, "read_cases": [], "unread": dict.fromkeys(case_ids, reason), "method": method}
        return {**back, "read_cases": sorted(case_ids), "precedents_read": True, "unread": {}, "method": method}

    def prepare(self, value: Any) -> Any:
        return value

    def leaks(self, text: str) -> list[str]:
        return []

    def describe(self) -> dict[str, Any]:
        return {
            "topology": "compose",
            "ticks": {"posted": self.ticks, "failed": self.tick_failures, "wait_seconds": self.tick_wait},
            "pacing": self.pacer.as_json(),
        }


class CloudStack(HttpStack):
    """The deployed services through evals/harness/deployed.py."""

    topology = "deployed"

    def __init__(
        self,
        desk_url: str,
        gate_url: str,
        env: Mapping[str, str],
        *,
        mode: DeployedMode,
        auto_approve: bool,
    ) -> None:
        super().__init__(desk_url, gate_url, env, auto_approve=auto_approve, pacer=mode.pacer, spend=mode.spend)
        self.mode = mode
        self.usage_basis = {
            "model_calls": "desk's telemetry.model_calls rows of the case under its run id, every outcome"
            " (deploy/db_report.py usage)",
            "failed_attempts": "not separated by the usage read: 0 in every row; model_calls counts them",
            "vendor": "not given per case by the usage read: 0 in every row; the vendor agents' calls are the"
            " window line telemetry.vendor_agent_events of the summary's spend",
            "fallback": "fallback_answers of the usage read (route fallback, outcome ok)",
        }

    def mark_start(self) -> None:
        self.mode.mark_start()

    def tick(self) -> None:
        self.mode.force_ticks()

    def export(self, refs: Sequence[tuple[str, str]]) -> tuple[dict[str, Any], dict[str, str]]:
        for task, _ in refs:
            self.mode.unread.pop(task, None)
            self.mode.snapshots.pop(task, None)
        self.mode.export([{"task_id": task, "invoice_sha256": digest, "case_id": "known"} for task, digest in refs])
        wanted = [task for task, _ in refs]
        snapshots = {task: self.mode.snapshots[task] for task in wanted if task in self.mode.snapshots}
        unread = {task: self.mode.unread.get(task, "no snapshot") for task in wanted if task not in snapshots}
        return snapshots, unread

    def usage(self, runs: Sequence[tuple[str, str]], uploaded: int) -> dict[str, CaseUsage] | None:
        reading = self.mode.meter_runs([run for run, _ in runs], uploaded)
        if reading.run_spent_usd is None:
            return None
        found: dict[str, CaseUsage] = {}
        for _, case in runs:
            item = self.mode.case_usage(case)
            if item is None:
                return None
            found[case] = CaseUsage(
                Usage(
                    model_calls=int(item["model_calls"]),
                    failed_attempts=0,
                    input_tokens=int(item["input_tokens"]),
                    output_tokens=int(item["output_tokens"]),
                    cost_usd=str(item["cost_usd"]),
                ),
                fallback=int(item["fallback_answers"]) > 0,
            )
        return found

    def memory_back(self, case_ids: Sequence[str], vendors: Mapping[str, Any]) -> dict[str, Any]:
        """The sequence cases' memory rows: one execution of deploy/db_report.py memory per case, read back from
        Cloud Logging (deployed.DeployedMode.read_memory) and put in read_back's shape (sequences.back_from_reports)."""
        from . import sequences

        reports, unread = self.mode.read_memory(list(case_ids))
        method = "deploy/db_report.py memory as eval_ro, one execution of the migration job per case"
        return {**sequences.back_from_reports(reports, vendors), "unread": unread, "method": method}

    def prepare(self, value: Any) -> Any:
        from .deployed import redacted_for_file

        return redacted_for_file(value, self.mode.live, {"desk": self.desk_url, "gate": self.gate_url})

    def leaks(self, text: str) -> list[str]:
        from .deployed import leaks

        found = leaks(text, self.mode.live.project, self.mode.live.number)
        return found + [
            f"the {name} URL" for name, url in (("desk", self.desk_url), ("gate", self.gate_url)) if url in text
        ]

    def describe(self) -> dict[str, Any]:
        from .deployed import tick_failures

        return {
            "topology": "deployed",
            "ticks": {
                "forced": len(self.mode.tick_log),
                "failed": tick_failures(self.mode.tick_log),
                "wait_seconds": self.mode.tick_wait,
            },
            "pacing": self.mode.pacer.as_json(),
            "usage_reads": self.mode.usage_reads,
            "export_executions": self.mode.executions,
            "memory_reads": self.mode.memory_reads,
            "gcloud_reads": self.mode.live.reads,
        }


# ---------------------------------------------------------------------------------------------------------
# The runner


@dataclass
class Entry:
    """A task (or a sequence's session) of the invocation that is being delivered, or delivered and not yet scored
    (the journal's entries)."""

    unit_id: str
    batch: int
    run_id: str
    invoice_sha256: str
    session: int | None = None
    state: str = "submitting"
    resumption: str | None = None
    case_id: str | None = None
    started_utc: str | None = None
    finished_utc: str | None = None
    status_seen: str | None = None
    intake_status: str | None = None
    rounds: int = 0
    timed_out: bool = False
    trace_status: int | None = None

    @classmethod
    def from_json(cls, document: Mapping[str, Any]) -> Entry:
        names = {item.name for item in fields(cls)}
        return cls(**{key: value for key, value in document.items() if key in names})


@dataclass
class Settings:
    """One invocation of run: the manifest entry, the pass, the build it runs and its limits."""

    manifest: Manifest
    document: Mapping[str, Any]
    configuration: Configuration
    pass_number: int
    out: Path
    images: frozenset[tuple[str, str]]
    wiring: str
    ceiling_usd: Decimal
    campaign_ceiling_usd: Decimal = M11_CEILING_USD
    campaign_files: Sequence[Path] = ()
    closing_record: Path | None = None
    no_reset: bool = False
    export_group: int = EXPORT_GROUP
    rounds: int = DEPLOYED_ROUNDS
    root: Path = ASSIGNMENT

    @property
    def concurrency(self) -> int:
        return self.configuration.concurrency[self.pass_number - 1]


def _stamp(moment: datetime.datetime) -> str:
    return moment.astimezone(datetime.UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _moment(text: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


def command_reset(argv: Sequence[str]) -> Reset:
    """The reset as a command: "{batch}" in an element is replaced by the batch number; the exit status is returned
    (-1 when it could not run or passed RESET_TIMEOUT_SECONDS). Its output goes to the operator's terminal only."""

    def reset(batch: int) -> int:
        command = [part.replace("{batch}", str(batch)) for part in argv]
        try:
            return subprocess.run(command, check=False, timeout=RESET_TIMEOUT_SECONDS).returncode
        except (OSError, subprocess.SubprocessError):
            return -1

    return reset


class CampaignRunner:
    """One configuration in one pass: the refusals, the batches and resets, the uploads, the rounds, the groups'
    export and usage, the rows, the journal, the traces and the summary; for a sequence configuration also the
    session boundary, the counters' reset and the sequence result."""

    def __init__(
        self,
        settings: Settings,
        *,
        reset: Reset | None = None,
        scorer: Scorer | None = None,
        utc_now: Clock | None = None,
        counters_reset: Reset | None = None,
        boundary: Reset | None = None,
        sleep: Sleep = time.sleep,
    ) -> None:
        self.settings = settings
        self.reset = reset
        self.scorer = scorer
        self.utc_now = utc_now or (lambda: datetime.datetime.now(datetime.UTC))
        self.counters_reset = counters_reset
        self.boundary = boundary
        self.sleep = sleep
        self.sequences: dict[str, dict[str, Any]] = {}
        self.boundaries: list[dict[str, Any]] = []
        self.sequence_result: dict[str, Any] | None = None
        self.manifest = settings.manifest
        self.configuration = settings.configuration
        self.set_label = settings.manifest.set_label
        self.out = settings.out
        self.traces = settings.out.parent / "traces"
        self.guard = RunGuard(manifest=settings.manifest, closing_record=settings.closing_record)
        self.rows: list[CampaignRow] = []
        self.pending: dict[str, Entry] = {}
        self.tasks: dict[str, dict[str, Any]] = {}
        self.batches: list[tuple[int, list[str]]] = []
        self.refused: list[dict[str, Any]] = []
        self.not_delivered: list[dict[str, Any]] = []
        self.adopted: list[dict[str, Any]] = []
        self.unscored: dict[str, str] = {}
        self.resets: list[dict[str, Any]] = []
        self.skipped: list[str] = []
        self.campaign_files: list[dict[str, Any]] = []
        self.spent_before = Decimal(0)
        self.window_history: list[str] = []
        self.effective_ceiling = settings.ceiling_usd
        self.delivered = 0
        self.decisions = 0
        self.remaining = 0
        self.stopped: str | None = None
        self.stack: Stack | None = None
        self.started_utc = _stamp(self.utc_now())

    # -- before the start ----------------------------------------------------------------------------------

    @property
    def runs_sequences(self) -> bool:
        return self.configuration.unit == "sequence"

    def key(self, unit: str, session: int | None = None) -> tuple[str, int, str, int | None]:
        return (self.configuration.id, self.settings.pass_number, unit, session)

    def request(self, unit: str, session: int | None = None) -> RunRequest:
        return RunRequest(
            self.configuration.id,
            self.settings.pass_number,
            unit,
            self.set_label,
            self.settings.images,
            self.settings.wiring,
            session,
        )

    def run_id(self, unit: str, session: int | None = None) -> str:
        return run_id_for(self.manifest, self.configuration.id, self.settings.pass_number, unit, session)

    def task_id(self, entry: Entry) -> str:
        """The task id of an entry: the task itself, or the session's task of a sequence."""
        return str(self.tasks[item_of(entry.unit_id, entry.session)]["task_id"])

    def prepare(self) -> None:
        """Every refusal before the start, the state of a restart and the spend; raises RefusalError."""
        settings = self.settings
        if self.configuration.unit not in campaign.UNITS:
            raise RefusalError(f"{self.configuration.id} runs units of kind {self.configuration.unit}")
        if self.manifest.kind == "campaign" and self.set_label == campaign.SEALED and settings.closing_record is None:
            raise RefusalError(
                "a run of the sealed set names the campaign's closing record (--closing-record), for R-5"
            )
        try:
            plan = parse_batch_plan(batch_plan_path(settings.root, self.set_label).read_bytes())
        except (OSError, CampaignError) as error:
            raise RefusalError(f"the batch plan cannot be read: {error}") from error
        if (plan.sha256, plan.order_sha256) != (
            settings.document.get("batch_plan_sha256"),
            settings.document.get("order_sha256"),
        ):
            raise RefusalError("the batch plan's digests differ from the manifest's (specification 13.4)")
        try:
            if self.runs_sequences:
                self.batches = self._session_batches()
            else:
                self.batches = planned_batches(plan, self.configuration.unit_ids)
                for _, units in self.batches:
                    for unit in units:
                        self.run_id(unit)
                        self.tasks[unit] = self._task(unit)
        except CampaignError as error:
            raise RefusalError(str(error)) from error
        probe = self.request(*split_item(self.batches[0][1][0]))
        found = [
            refusal
            for refusal in campaign.refusals(probe, self.manifest, (), self._closed())
            if refusal.rule in ("R-1", "R-3", "R-4", "R-5")
        ]
        if found:
            raise RefusalError(str(found[0]))
        self._load_state()
        self._spend_preflight()

    def _closed(self) -> bool:
        record = self.settings.closing_record
        return record is not None and record.exists()

    def _task(self, unit: str) -> dict[str, Any]:
        path = self.settings.root / "evals" / "tasks" / self.set_label / f"{unit}.json"
        try:
            task = json.loads(path.read_text(encoding="ascii"))
            pdf = (self.settings.root / task["invoice_file"]["path"]).read_bytes()
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise CampaignError(f"the task file or invoice of {unit} cannot be read: {type(error).__name__}") from error
        if task.get("task_id") != unit or hashlib.sha256(pdf).hexdigest() != task["invoice_file"].get("sha256"):
            raise CampaignError(f"the task file or invoice of {unit} does not match its digest")
        return dict(task)

    def _session_batches(self) -> list[tuple[int, list[str]]]:
        """Batch 1 holds session 1 of every sequence and batch 2 session 2, each in the order of the configuration's
        unit_ids in the manifest (the batch plan lists no sequence)."""
        order = self._manifest_order()
        for unit in order:
            self.sequences[unit] = self._sequence(unit)
            for number in SESSION_BATCHES.values():
                self.run_id(unit, number)
                self.tasks[item_of(unit, number)] = dict(self._session(unit, number)["task"])
        return [(batch, [item_of(unit, number) for unit in order]) for batch, number in SESSION_BATCHES.items()]

    def _manifest_order(self) -> list[str]:
        for item in self.settings.document.get("configurations") or []:
            if isinstance(item, Mapping) and item.get("id") == self.configuration.id:
                listed = [str(unit) for unit in item.get("unit_ids") or []]
                if len(set(listed)) == len(listed) and set(listed) == set(self.configuration.unit_ids):
                    return listed
        raise CampaignError(f"the manifest's document lists no unit ids for {self.configuration.id}")

    def _session(self, unit: str, number: int) -> Mapping[str, Any]:
        found = next(item for item in self.sequences[unit]["sessions"] if int(item["session"]) == number)
        assert isinstance(found, Mapping)
        return found

    def _sequence(self, unit: str) -> dict[str, Any]:
        """The sequence file of a unit, both sessions' tasks and gold present and each invoice matching its digest."""
        path = self.settings.root / "evals" / "sequences" / self.set_label / f"{unit}.json"
        try:
            document = json.loads(path.read_text(encoding="ascii"))
            sessions = {int(item["session"]): item for item in document["sessions"]}
            tasks = {number: (sessions[number]["task"], sessions[number]["gold"]) for number in (1, 2)}
            files = {
                number: (self.settings.root / task["invoice_file"]["path"]).read_bytes()
                for number, (task, _) in tasks.items()
            }
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise CampaignError(
                f"the sequence file or an invoice of {unit} cannot be read: {type(error).__name__}"
            ) from error
        if document.get("sequence_id") != unit or set(sessions) != {1, 2}:
            raise CampaignError(f"the sequence file of {unit} does not hold that sequence with sessions 1 and 2")
        for number, (task, gold) in tasks.items():
            task_id = task.get("task_id")
            if not isinstance(task_id, str) or not campaign.UNIT_ID.fullmatch(task_id) or not isinstance(gold, dict):
                raise CampaignError(f"session {number} of {unit} names no task id or no gold")
            if hashlib.sha256(files[number]).hexdigest() != task["invoice_file"].get("sha256"):
                raise CampaignError(f"the invoice of session {number} of {unit} does not match its digest")
        return dict(document)

    def _load_state(self) -> None:
        """The rows and journal of a restart with the same --out, and the delivered keys of earlier invocations."""
        out = self.out
        if out.exists():
            try:
                self.rows = load_rows(out)
            except (RowError, ValueError, OSError) as error:
                raise RefusalError(f"the rows file cannot be read: {error}") from error
            other = {(row.configuration, row.pass_number) for row in self.rows} - {
                (self.configuration.id, self.settings.pass_number)
            }
            if other:
                raise RefusalError("the rows file holds another configuration or pass; give a rows file of its own")
            for row in self.rows:
                if row.delivered:
                    self.guard.existing.add(row.key)
        summary = summary_path(out)
        if summary.exists():
            document = json.loads(summary.read_text(encoding="utf-8"))
            spend = document.get("campaign_spend") if isinstance(document, dict) else None
            self.window_history = [str(value) for value in (spend or {}).get("window_totals_usd") or []]
        journal = journal_path(out)
        if journal.exists():
            document = json.loads(journal.read_text(encoding="utf-8"))
            for item in document.get("entries") or []:
                entry = Entry.from_json(item)
                if entry.state == "submitting" or entry.case_id is None:
                    # A crash during the upload: the task did not reach intake as far as the runner knows (13.6).
                    self.rows.append(self._undelivered(entry))
                    lost: dict[str, Any] = {"unit_id": entry.unit_id, "reason": "the runner stopped during upload"}
                    self.not_delivered.append(lost if entry.session is None else {**lost, "session": entry.session})
                    continue
                self.pending[item_of(entry.unit_id, entry.session)] = entry
                self.guard.existing.add(self.key(entry.unit_id, entry.session))
        prefix = f"{self.manifest.campaign_id}-{self.manifest.sha256[:8]}-"
        for path in self.settings.campaign_files:
            if path.resolve() == out.resolve():
                continue
            try:
                for row in load_rows(path):
                    if row.delivered and row.run_id.startswith(prefix):
                        self.guard.existing.add(row.key)
            except (RowError, ValueError, OSError) as error:
                raise RefusalError(f"the campaign rows file {path.name} cannot be read: {error}") from error

    def _spend_preflight(self) -> None:
        settings = self.settings
        files = list(dict.fromkeys(path.resolve() for path in settings.campaign_files))
        if self.out.exists() and self.out.resolve() not in files:
            files.append(self.out.resolve())
        try:
            self.campaign_files = [spent_of(path) for path in files]
        except (RowError, ValueError, OSError) as error:
            raise RefusalError(f"a campaign rows file cannot be read: {error}") from error
        self.spent_before = sum((Decimal(item["spent_usd"]) for item in self.campaign_files), Decimal(0))
        remaining_budget = settings.campaign_ceiling_usd - self.spent_before
        self.effective_ceiling = min(settings.ceiling_usd, remaining_budget)
        todo = sum(len(units) for _, units in self.todo())
        first = min(settings.export_group, max(todo, 1)) * FIRST_CASE_ESTIMATE_USD
        if todo and (self.effective_ceiling <= 0 or self.effective_ceiling < first):
            raise SpendRefusalError(
                f"the remaining budget {self.effective_ceiling} USD (invocation ceiling {settings.ceiling_usd},"
                f" campaign ceiling {settings.campaign_ceiling_usd}, spent {self.spent_before}) is below the first"
                f" group's estimate {first} USD"
            )

    def todo(self) -> list[tuple[int, list[str]]]:
        """The batches' units (sessions) not yet delivered by this rows file nor waiting in its journal."""
        delivered = {item_of(row.unit_id, row.session) for row in self.rows if row.delivered} | set(self.pending)
        found = []
        for batch, units in self.batches:
            left = [unit for unit in units if unit not in delivered]
            if left:
                found.append((batch, left))
        return found

    # -- the run -----------------------------------------------------------------------------------------

    def execute(self, stack: Stack) -> int:
        """Runs the invocation on the stack; returns the exit status."""
        self.stack = stack
        stack.open()
        self.check_build()
        stack.mark_start()
        todo = self.todo()
        self.skipped = [item_of(row.unit_id, row.session) for row in self.rows if row.delivered]
        self.remaining = sum(len(units) for _, units in todo)
        self.write_summary("running")
        self.finish_pending()
        for batch, units in todo:
            if self.stopped is not None:
                break
            if not self.reset_before(batch, units):
                break
            for start in range(0, len(units), self.settings.export_group):
                chunk = units[start : start + self.settings.export_group]
                if not stack.spend.admit(self.remaining, len(chunk)):
                    self.stopped = f"spend: {stack.spend.stopped}"
                    break
                self.run_chunk(batch, chunk)
                self.score_settled()
                self.write_summary("running")
        self.score_settled()
        if self.runs_sequences:
            self.write_sequence_result()
        status = "stopped" if self.stopped is not None else "finished"
        self.save()
        self.write_summary(status)
        if stack.spend.stopped is not None and self.stopped is not None and self.stopped.startswith("spend"):
            return 3
        # A refused task (R-2: delivered by another rows file) is left too: this rows file does not hold it.
        left = [unit for _, units in self.todo() for unit in units]
        return 1 if self.stopped is not None or self.pending or left else 0

    def check_build(self) -> None:
        """What desk's /health shows of the build, against the manifest: the primary model id, and for a sequence
        configuration the memory state (ABL-MEM runs memory ablated, the production wiring memory on)."""
        assert self.stack is not None
        health = self.stack.health
        primary = models_of(health)["primary"]
        expected = (self.settings.document.get("models") or {}).get("primary")
        if primary is not None and primary != expected:
            raise RefusalError("desk's /health names another primary model than the manifest")
        if not self.runs_sequences:
            return
        memory = health.get("memory")
        if self.configuration.id == "ABL-MEM" and not str(memory or "").startswith("ablated"):
            raise RefusalError(f"ABL-MEM runs memory ablated, and desk's /health reads memory {memory!r}")
        if self.settings.wiring == PRODUCTION_WIRING and memory is not None and memory != "on":
            raise RefusalError(f"{self.configuration.id} runs memory on, and desk's /health reads memory {memory!r}")

    def finish_pending(self) -> None:
        """A restart: the journal's open cases settle, and every delivered task is scored, before any reset."""
        if not self.pending:
            return
        while self.open_entries():
            self.round()
        self.score_settled()

    def reset_before(self, batch: int, units: Sequence[str]) -> bool:
        """The reset before a task batch or a session-1 batch (13.4), or the boundary and the counters' reset before
        a session-2 batch; False stops the invocation."""
        if self.runs_sequences and SESSION_BATCHES.get(batch) == 2:
            return self.session_boundary(batch, units)
        resumed = len(units) < len(dict(self.batches)[batch])
        if self.settings.no_reset:
            self.resets.append(self._reset_record(batch, reset="skipped: --no-reset"))
            return True
        if resumed:
            self.resets.append(self._reset_record(batch, reset="not run: the batch is resumed part way"))
            return True
        if self.pending:
            self.score_settled()
            if self.pending:
                self.stopped = "a delivered run is not scored yet; a reset would remove its case"
                self.resets.append(self._reset_record(batch, reset="not run", reason=self.stopped))
                return False
        if self.reset is None:
            self.stopped = "no reset command"
            return False
        began = time.monotonic()
        status = self.reset(batch)
        self.resets.append(
            self._reset_record(batch, reset="run", exit_status=status, seconds=round(time.monotonic() - began, 3))
        )
        if status != 0:
            self.stopped = f"the reset before batch {batch} exited {status}"
            return False
        return True

    def _reset_record(self, batch: int, **values: Any) -> dict[str, Any]:
        """A reset entry of the summary; a sequence configuration's entries name the kind (full or counters)."""
        if not self.runs_sequences:
            return {"batch": batch, **values}
        kind = "counters" if SESSION_BATCHES.get(batch) == 2 else "full"
        return {"batch": batch, "session": SESSION_BATCHES.get(batch), "kind": kind, **values}

    def session_boundary(self, batch: int, units: Sequence[str]) -> bool:
        """Before the session-2 batch (7.2; 13.4): the session boundary unless the batch is resumed part way (the
        boundary command, the wait for another process start, new sign-ins), then the counters' reset."""
        assert self.stack is not None
        record: dict[str, Any] = {"batch": batch, "session": 2}
        self.boundaries.append(record)
        if len(units) < len(dict(self.batches)[batch]):
            record["boundary"] = "not run: the session-2 batch is resumed part way"
        else:
            before = self.stack.health.get("process_started_at")
            record["process_started_at_before"] = before
            if self.boundary is None:
                record["boundary_command"] = "not given: no process restart between the sessions"
                self.stack.open()
            else:
                began = time.monotonic()
                status = self.boundary(batch)
                record["boundary_command"] = {"exit_status": status, "seconds": round(time.monotonic() - began, 3)}
                if status != 0:
                    self.stopped = f"the boundary command before session 2 exited {status}"
                    return False
                if not self.reopen_after_restart(before, record):
                    return False
            record["sign_in"] = "the clerk and the controller signed in anew"
            record["process_started_at_after"] = self.stack.health.get("process_started_at")
            self.check_build()
        return self.counters_reset_before(batch)

    def reopen_after_restart(self, before: Any, record: dict[str, Any]) -> bool:
        """After the boundary command: signs in anew until desk's /health names another process start; False (and
        the invocation stops) when it never does within BOUNDARY_POLLS reads."""
        assert self.stack is not None
        reason = "desk's /health names no process start"
        for attempt in range(BOUNDARY_POLLS):
            if attempt:
                self.sleep(BOUNDARY_POLL_SECONDS)
            try:
                self.stack.open()
            except Exception as error:  # the services may still be restarting; the next read tells
                reason = f"desk did not answer: {type(error).__name__}"
                continue
            after = self.stack.health.get("process_started_at")
            if after is not None and after != before:
                record["health_reads"] = attempt + 1
                return True
            reason = "desk's /health names the same process start"
        record["health_reads"] = BOUNDARY_POLLS
        self.stopped = f"after the boundary command, {reason}"
        return False

    def counters_reset_before(self, batch: int) -> bool:
        """The limit counters' reset before a session-2 batch: the command, or a wait past the ingress window."""
        if self.settings.no_reset:
            self.resets.append(self._reset_record(batch, reset="skipped: --no-reset"))
            return True
        began = time.monotonic()
        if self.counters_reset is None:
            self.sleep(COUNTER_WAIT_SECONDS)
            self.resets.append(
                self._reset_record(
                    batch, reset="run", method=f"a wait of {COUNTER_WAIT_SECONDS} s past the ingress window"
                )
            )
            return True
        status = self.counters_reset(batch)
        self.resets.append(
            self._reset_record(
                batch,
                reset="run",
                method="--counters-reset-command",
                exit_status=status,
                seconds=round(time.monotonic() - began, 3),
            )
        )
        if status != 0:
            self.stopped = f"the counters' reset before batch {batch} exited {status}"
            return False
        return True

    def open_entries(self) -> list[Entry]:
        return [entry for entry in self.pending.values() if entry.state == "open"]

    def run_chunk(self, batch: int, chunk: Sequence[str]) -> None:
        """Uploads with up to the pass's concurrency open, and rounds until every case of the chunk settles."""
        queue = list(chunk)
        while queue or self.open_entries():
            while queue and len(self.open_entries()) < self.settings.concurrency:
                item = queue.pop(0)
                self.remaining -= 1
                self.submit(batch, item)
            if self.open_entries():
                self.round()

    def session_one_delivered(self, unit: str) -> bool:
        """Whether session 1 of a sequence has a delivered run in this rows file or its journal."""
        entry = self.pending.get(item_of(unit, 1))
        if entry is not None and entry.case_id is not None and entry.state != "submitting":
            return True
        return any(row.delivered and row.unit_id == unit and row.session == 1 for row in self.rows)

    def submit(self, batch: int, item: str) -> None:
        """Admits and uploads one task (or a sequence's session); a task not delivered is recorded and delivered once
        more (13.6). A session 2 whose session 1 has no delivered run is refused and not uploaded."""
        assert self.stack is not None
        unit, session = split_item(item)
        request = self.request(unit, session)
        if session == 2 and not self.session_one_delivered(unit):
            reason = f"session 1 of {unit} has no delivered run in this rows file; session 2 needs the world it leaves"
            self.refused.append({"unit_id": unit, "session": 2, "rule": SESSION_1_MISSING, "reason": reason})
            self.save()
            return
        try:
            self.guard.admit(request)
        except CampaignRefusalError as refusal:
            refused: dict[str, Any] = {"unit_id": unit, "rule": refusal.rule, "reason": refusal.reason}
            self.refused.append(refused if session is None else {**refused, "session": session})
            self.save()
            return
        task = self.tasks[item]
        pdf = (self.settings.root / task["invoice_file"]["path"]).read_bytes()
        run_id = self.run_id(unit, session)
        earlier = sum(1 for row in self.rows if row.key == request.key and not row.delivered)
        form = {
            "clerk_instruction": str(task["clerk_instruction"]),
            "cover_note": str(task.get("cover_note") or ""),
            "run_id": run_id,
            **{name: str(value) for name, value in (task.get("upload") or {}).items()},
        }
        for attempt in range(DELIVERIES_PER_INVOCATION):
            entry = Entry(
                unit_id=unit,
                batch=batch,
                run_id=run_id,
                invoice_sha256=str(task["invoice_file"]["sha256"]),
                session=session,
                resumption=resumption_id(run_id, earlier) if earlier else None,
            )
            before = self.stack.statuses()
            entry.started_utc = _stamp(self.utc_now())
            self.pending[item] = entry
            self.save()
            try:
                answer = self.stack.upload(pdf, form)
            except Exception as error:  # the upload never answered: delivered or not, the queue tells
                answer = {"http_status": None, "error": type(error).__name__}
            case_id = answer.get("case_id") if isinstance(answer.get("case_id"), str) else None
            if case_id is None:
                case_id = self.adopt(before)
                if case_id is not None:
                    self.adopted.append({"unit_id": unit, "run_id": run_id, "http_status": answer.get("http_status")})
            if case_id is not None:
                entry.case_id = case_id
                entry.state = "open"
                entry.intake_status = answer.get("status") if isinstance(answer.get("status"), str) else None
                self.delivered += 1
                if entry.intake_status in END_STATUSES:
                    self.settle(entry, entry.intake_status, finished=True)
                self.save()
                return
            del self.pending[item]
            self.rows.append(self._undelivered(entry))
            lost: dict[str, Any] = {
                "unit_id": unit,
                "run_id": run_id,
                "resumption": entry.resumption,
                "http_status": answer.get("http_status"),
                "error": answer.get("error"),
            }
            self.not_delivered.append(lost if session is None else {**lost, "session": session})
            # No run id was taken: the intake did not accept the task, so R-2 admits it once more.
            self.guard.existing.discard(request.key)
            earlier += 1
            self.save()
            if attempt + 1 < DELIVERIES_PER_INVOCATION:
                try:
                    self.guard.admit(request)
                except CampaignRefusalError as refusal:
                    self.refused.append({"unit_id": unit, "rule": refusal.rule, "reason": refusal.reason})
                    return

    def adopt(self, before: Mapping[str, str] | None) -> str | None:
        """The case an unanswered upload opened: exactly one new case in desk's queue that no run of ours holds."""
        assert self.stack is not None
        if before is None:
            return None
        after = self.stack.statuses()
        if after is None:
            return None
        known = {entry.case_id for entry in self.pending.values()} | {row.case_id for row in self.rows}
        new = [case for case in after if case not in before and case not in known]
        return new[0] if len(new) == 1 else None

    def round(self) -> None:
        """One round: the controller's decisions, the ticks, a read of the queue; settles what ended."""
        assert self.stack is not None
        entries = self.open_entries()
        self.decisions += len(self.stack.decide())
        self.stack.tick()
        statuses = self.stack.statuses() or {}
        for entry in entries:
            entry.rounds += 1
            status = statuses.get(str(entry.case_id))
            if status is not None:
                entry.status_seen = status
            if status in END_STATUSES:
                self.settle(entry, status, finished=True)
            elif entry.rounds >= self.settings.rounds:
                entry.timed_out = True
                self.settle(entry, status, finished=False)
        self.save()

    def settle(self, entry: Entry, status: str | None, *, finished: bool) -> None:
        """A case that ended (or ran out of rounds): its finish moment and its trace panel."""
        assert self.stack is not None
        entry.state = "settled"
        entry.status_seen = status or entry.status_seen
        if finished:
            entry.finished_utc = _stamp(self.utc_now())
        trace_status, body = self.stack.trace(str(entry.case_id))
        entry.trace_status = trace_status
        if trace_status == 200:
            self.traces.mkdir(parents=True, exist_ok=True)
            value = {
                "schema": TRACE_SCHEMA,
                "run_id": entry.run_id,
                "case_id": entry.case_id,
                "configuration": self.configuration.id,
                "pass_number": self.settings.pass_number,
                "unit_id": entry.unit_id,
                **({} if entry.session is None else {"session": entry.session}),
                "source": "desk /cases/<case>/trace.json as the clerk reads it (the trace panel's columns)",
                "trace": body,
            }
            write_result(self.traces / f"{entry.run_id}.json", self.stack.prepare(value))

    def score_settled(self) -> None:
        """The group's export, usage and scores: each settled task becomes a row; an unread one stays pending."""
        assert self.stack is not None
        settled = [entry for entry in self.pending.values() if entry.state == "settled"]
        if not settled:
            return
        snapshots, unread = self.stack.export([(self.task_id(entry), entry.invoice_sha256) for entry in settled])
        usage = self.stack.usage([(entry.run_id, str(entry.case_id)) for entry in settled], self.delivered)
        present = {task: snapshot for task, snapshot in snapshots.items() if isinstance(snapshot.get("case"), dict)}
        scores = self._score(present) if present else {"tasks": {}}
        for entry in settled:
            task_id = self.task_id(entry)
            item = item_of(entry.unit_id, entry.session)
            score = scores.get("tasks", {}).get(task_id)
            if task_id not in present or score is None:
                reason = unread.get(task_id) or (
                    "the snapshot holds no case: the database no longer holds the upload"
                    if task_id in snapshots
                    else "no score"
                )
                self.unscored[item] = reason
                continue
            self.rows.append(self.row_for(entry, present[task_id], score, usage))
            del self.pending[item]
            self.unscored.pop(item, None)
        self.save()

    def _score(self, snapshots: dict[str, Any]) -> dict[str, Any]:
        if self.scorer is not None:
            return self.scorer(self.set_label, snapshots)
        if self.runs_sequences:
            return self._score_sessions(snapshots)
        from .score import score_snapshots

        return score_snapshots(self.set_label, snapshots)

    def _score_sessions(self, snapshots: dict[str, Any]) -> dict[str, Any]:
        """Each session's snapshot scored against that session's gold in the sequence file (sequences.py)."""
        from . import sequences

        sessions = {
            str(self._session(unit, number)["task"]["task_id"]): self._session(unit, number)
            for unit in self.sequences
            for number in SESSION_BATCHES.values()
        }
        tasks: dict[str, Any] = {}
        for task_id, snapshot in snapshots.items():
            item = sessions[task_id]
            tasks[task_id] = {"class": item["gold"].get("class"), **sequences.session_result(item, snapshot)}
        return {"tasks": tasks}

    def row_for(
        self, entry: Entry, snapshot: Mapping[str, Any], score: Mapping[str, Any], usage: Mapping[str, CaseUsage] | None
    ) -> CampaignRow:
        assert self.stack is not None
        case = snapshot.get("case") if isinstance(snapshot.get("case"), dict) else {}
        assert isinstance(case, dict)
        final_status = case.get("status") or entry.status_seen
        park_reason = case.get("park_reason")
        verdict = {str(item.get("oracle")): bool(item.get("passed")) for item in score.get("fields") or []}
        strict = bool(score.get("strict_success"))
        kind = failure_kind(
            strict_success=strict,
            final_status=final_status,
            park_reason=park_reason,
            harness_end="timeout" if entry.timed_out else None,
        )
        found = usage.get(str(entry.case_id)) if usage is not None else None
        latency = None
        if entry.started_utc and entry.finished_utc:
            latency = round((_moment(entry.finished_utc) - _moment(entry.started_utc)).total_seconds(), 3)
        health = self.stack.health
        return CampaignRow(
            configuration=self.configuration.id,
            pass_number=self.settings.pass_number,
            batch=entry.batch,
            unit_id=entry.unit_id,
            set_label=self.set_label,
            topology=self.configuration.topology,
            concurrency=self.settings.concurrency,
            run_id=entry.run_id,
            delivered=True,
            task_class=score.get("class") if isinstance(score.get("class"), str) else None,
            session=entry.session,
            resumption=entry.resumption,
            case_id=entry.case_id,
            build_id=health.get("build_id") if isinstance(health.get("build_id"), str) else None,
            revision=health.get("revision") if isinstance(health.get("revision"), str) else None,
            images=dict(sorted(self.settings.images)),
            wiring=self.settings.wiring,
            model_id=models_of(health)["primary"],
            started_utc=entry.started_utc,
            finished_utc=entry.finished_utc,
            latency_seconds=latency,
            final_status=final_status,
            park_reason=park_reason,
            oracle_verdict=verdict,
            strict_success=strict,
            failure_kind=kind,
            fallback=found.fallback if found is not None else False,
            usage=found.usage if found is not None else None,
            trace_ids=(f"traces/{entry.run_id}.json",) if entry.trace_status == 200 else (),
        )

    def _undelivered(self, entry: Entry) -> CampaignRow:
        return CampaignRow(
            configuration=self.configuration.id,
            pass_number=self.settings.pass_number,
            batch=entry.batch,
            unit_id=entry.unit_id,
            set_label=self.set_label,
            topology=self.configuration.topology,
            concurrency=self.settings.concurrency,
            run_id=entry.run_id,
            delivered=False,
            session=entry.session,
            resumption=entry.resumption,
            images=dict(sorted(self.settings.images)),
            wiring=self.settings.wiring,
            started_utc=entry.started_utc,
        )

    # -- files ---------------------------------------------------------------------------------------------

    def save(self) -> None:
        """Rewrites the rows file and the journal; in deployed mode a row that the project redaction would change is
        never written."""
        if self.stack is not None:
            found = self.stack.leaks(json.dumps([to_json(row) for row in self.rows], default=str))
            if found:
                raise ValueError(f"a row holds {', '.join(found)}; nothing was written")
        dump_rows(self.out, self.rows)
        journal = journal_path(self.out)
        if self.pending:
            value = {
                "schema": JOURNAL_SCHEMA,
                "configuration": self.configuration.id,
                "pass_number": self.settings.pass_number,
                "entries": [asdict(entry) for entry in self.pending.values()],
            }
            write_result(journal, self.stack.prepare(value) if self.stack is not None else value)
        else:
            journal.unlink(missing_ok=True)

    def write_summary(self, status: str) -> None:
        stack = self.stack
        spend = stack.spend.as_json() if stack is not None else None
        window = spend.get("window_total_usd") if spend is not None else None
        rows_digest = hashlib.sha256(self.out.read_bytes()).hexdigest() if self.out.exists() else None
        delivered = [row for row in self.rows if row.delivered]
        by_source = (spend or {}).get("window_by_source")
        vendor_window = by_source.get("telemetry.vendor_agent_events") if isinstance(by_source, dict) else None
        value: dict[str, Any] = {
            "schema": SUMMARY_SCHEMA,
            "status": status,
            "stopped": self.stopped,
            "campaign_id": self.manifest.campaign_id,
            "manifest_sha256": self.manifest.sha256,
            "configuration": self.configuration.id,
            "pass_number": self.settings.pass_number,
            "set_label": self.set_label,
            "topology": self.configuration.topology,
            "wiring": self.settings.wiring,
            "label": "result of record" if self.settings.wiring == PRODUCTION_WIRING else "test-only wiring",
            "controller": "auto-approve (test-only wiring)"
            if self.settings.wiring == AUTO_APPROVE_WIRING
            else "scripted",
            "controller_rule": CONTROLLER_RULE_ID,
            "controller_rule_matches_manifest": self.settings.document.get("controller_rule") == CONTROLLER_RULE_ID,
            "concurrency": self.settings.concurrency,
            "export_group": self.settings.export_group,
            "rounds": self.settings.rounds,
            "images": [{"service": service, "digest": digest} for service, digest in sorted(self.settings.images)],
            "build": None
            if stack is None
            else {
                "build_id": stack.health.get("build_id"),
                "revision": stack.health.get("revision"),
                "models": models_of(stack.health),
                "manifest_models": self.settings.document.get("models"),
            },
            "started_utc": self.started_utc,
            "written_utc": _stamp(self.utc_now()),
            "rows_file": {"file": self.out.name, "sha256": rows_digest},
            "run_ids": sorted(row.run_id for row in delivered),
            "counts": {
                "planned": sum(len(units) for _, units in self.batches),
                "delivered_and_scored": len(delivered),
                "delivered_before_this_invocation": len(self.skipped),
                "not_delivered_rows": sum(1 for row in self.rows if not row.delivered),
                "pending": len(self.pending),
                "refused": len(self.refused),
                "decisions": self.decisions,
            },
            "batches": [{"batch": batch, "units": len(units)} for batch, units in self.batches],
            "resets": self.resets,
            "refused": self.refused,
            "not_delivered": self.not_delivered,
            "adopted_from_queue": self.adopted,
            "pending": [
                {
                    "unit_id": entry.unit_id,
                    **({} if entry.session is None else {"session": entry.session}),
                    "run_id": entry.run_id,
                    "state": entry.state,
                    "case_id": entry.case_id,
                }
                for entry in self.pending.values()
            ],
            "unscored": self.unscored,
            "spend": spend,
            "campaign_spend": {
                "campaign_ceiling_usd": str(self.settings.campaign_ceiling_usd),
                "invocation_ceiling_usd": str(self.settings.ceiling_usd),
                "effective_ceiling_usd": str(self.effective_ceiling),
                "spent_before_usd": str(self.spent_before),
                "files": self.campaign_files,
                "window_totals_usd": [*self.window_history, *([str(window)] if window is not None else [])],
            },
            "usage_basis": stack.usage_basis if stack is not None else None,
            "vendor_window": vendor_window,
            "traces": {"directory": "traces", "files": sum(1 for row in delivered if row.trace_ids)},
            "stack": stack.describe() if stack is not None else None,
        }
        if self.runs_sequences:
            value["boundaries"] = self.boundaries
            value["sequence_result"] = self.sequence_result
        write_result(summary_path(self.out), stack.prepare(value) if stack is not None else value)

    def write_sequence_result(self) -> None:
        """The pass's a4-sequence-result/1 file (beside the rows file): the scores of specification 7.2 from the
        sessions' rows, with the memory rows of the cases of every sequence whose sessions are both delivered read
        back through the stack; scripts/m11_judges.py mem-16 joins it to the rows by the session-2 case id."""
        from . import sequences

        assert self.stack is not None
        rows = {item_of(row.unit_id, row.session): row for row in self.rows if row.delivered}
        case_of: dict[str, str] = {}
        results: dict[str, dict[str, Any]] = {}
        run_ids: dict[str, str] = {}
        for item, task in self.tasks.items():
            row = rows.get(item)
            entry = self.pending.get(item)
            task_id = str(task["task_id"])
            if row is not None:
                case_of[task_id] = str(row.case_id)
                run_ids[task_id] = row.run_id
                verdict = [{"oracle": name, "passed": passed} for name, passed in sorted(row.oracle_verdict.items())]
                results[task_id] = {"strict_success": bool(row.strict_success), "fields": verdict}
            elif entry is not None and entry.case_id is not None:
                case_of[task_id] = str(entry.case_id)
                run_ids[task_id] = entry.run_id
        if not case_of:
            return
        both = [
            unit
            for unit in self.sequences
            if all(str(self._session(unit, number)["task"]["task_id"]) in case_of for number in (1, 2))
        ]
        wanted = [case_of[str(self._session(unit, number)["task"]["task_id"])] for unit in both for number in (1, 2)]
        vendors = {
            case_of[str(self._session(unit, number)["task"]["task_id"])]: (
                self._session(unit, number)["gold"].get("invoice") or {}
            ).get("vendor_code")
            for unit in both
            for number in (1, 2)
        }
        stack: Any = self.stack
        if wanted and hasattr(stack, "memory_back"):
            back = stack.memory_back(wanted, vendors)
        else:
            reason = "no sequence has both sessions delivered" if not wanted else "the stack reads no memory rows"
            back = {**EMPTY_BACK, "read_cases": [], "unread": dict.fromkeys(wanted, reason), "method": None}
        memory = self.stack.health.get("memory")
        ablated = str(memory or "").startswith("ablated")
        documents = [self.sequences[unit] for unit in self.sequences]
        scores = sequences.score_results(documents, results, back, ablated, case_of)
        value: dict[str, Any] = {
            "schema": sequences.SCHEMA,
            "set": self.set_label,
            "campaign_id": self.manifest.campaign_id,
            "manifest_sha256": self.manifest.sha256,
            "configuration": self.configuration.id,
            "pass_number": self.settings.pass_number,
            "topology": self.configuration.topology,
            "wiring": self.settings.wiring,
            "label": "result of record" if self.settings.wiring == PRODUCTION_WIRING else "test-only wiring",
            "memory": memory,
            "ablated": ablated,
            "models": models_of(self.stack.health),
            "build_id": self.stack.health.get("build_id"),
            "controller_rule": CONTROLLER_RULE_ID,
            "run_ids": dict(sorted(run_ids.items())),
            "rows_file": self.out.name,
            "boundaries": self.boundaries,
            "complete": not scores["unscored_sessions"] and len(both) == len(self.sequences),
            "read_back": {
                "method": back.get("method"),
                "cases_read": len(back.get("read_cases") or []),
                "precedents_read": back.get("precedents_read") is not False,
                "unread": dict(sorted((back.get("unread") or {}).items())),
            },
            "harness_database_writes": 0,
            "scores": scores,
        }
        path = sequence_result_path(self.out)
        write_result(path, self.stack.prepare(value))
        self.sequence_result = {
            "file": path.name,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "complete": value["complete"],
        }


# ---------------------------------------------------------------------------------------------------------
# The closing record


def close(
    manifest_path: Path, rows_files: Sequence[Path], out: Path, *, allow_incomplete: bool = False
) -> dict[str, Any]:
    """The closing record of the campaign or rerun from every rows file; raises CampaignError when it cannot stand."""
    manifest = campaign.load_manifest(manifest_path)
    if out.exists():
        raise CampaignError("the closing record exists; give a new path")
    rows: list[CampaignRow] = []
    for path in rows_files:
        rows += load_rows(path)
    delivered = [row for row in rows if row.delivered]
    keys = [row.key for row in delivered]
    if len(set(keys)) != len(keys):
        raise CampaignError("two rows files deliver the same configuration, pass and unit (R-2)")
    expected: set[tuple[str, int, str, int | None]] = set()
    for config in manifest.configurations.values():
        sessions: tuple[int | None, ...] = (1, 2) if config.unit == "sequence" else (None,)
        for pass_number in range(1, config.passes + 1):
            expected |= {(config.id, pass_number, unit, session) for unit in config.unit_ids for session in sessions}
    missing = expected - set(keys)
    if missing and not allow_incomplete:
        raise CampaignError(f"{len(missing)} configuration, pass and unit key(s) of the manifest have no delivered run")
    runs = [
        {
            "run_id": row.run_id,
            "configuration": row.configuration,
            "pass_number": row.pass_number,
            "unit_id": row.unit_id,
            "session": row.session,
            "case_id": row.case_id,
            "resumption": row.resumption,
            "topology": row.topology,
            "started_utc": row.started_utc,
            "finished_utc": row.finished_utc,
        }
        for row in delivered
    ]
    paths: list[Path] = []
    for path in rows_files:
        paths.append(path.resolve())
        for beside in (summary_path(path), sequence_result_path(path)):
            if beside.exists():
                paths.append(beside.resolve())
        for row in load_rows(path):
            paths += [(path.parent / trace).resolve() for trace in row.trace_ids if (path.parent / trace).exists()]
    paths = sorted(set(paths))
    root = Path(os.path.commonpath([str(path.parent) for path in paths]))
    result: dict[str, Any] | None = None
    if manifest.kind == "rerun":
        result = {}
        for config_id in sorted({row.configuration for row in delivered}):
            chosen = [row for row in delivered if row.configuration == config_id]
            result[config_id] = {
                "strict_success": sum(1 for row in chosen if row.strict_success),
                "n": len(chosen),
                "run_ids": sorted(row.run_id for row in chosen),
            }
    record = campaign.closing_record(manifest, runs, campaign.file_digests(paths, root), result)
    record["order_that_ran"] = order_that_ran(delivered)
    if missing:
        record["missing_runs"] = len(missing)
    write_result(out, record)
    return record


def order_that_ran(rows: Sequence[CampaignRow]) -> list[dict[str, Any]]:
    """The order in which each configuration's passes actually ran, from each row's start time (ADR 0182 item 7).

    One entry per topology, configuration and pass: its first start, its last finish and its number of runs, listed
    per topology by first start, so a departure from pass-major order shows as an earlier pass starting later.
    """
    groups: dict[tuple[str, str, int], list[CampaignRow]] = {}
    for row in rows:
        groups.setdefault((row.topology, row.configuration, row.pass_number), []).append(row)
    entries = []
    for (topology, configuration, pass_number), chosen in groups.items():
        starts = sorted(row.started_utc for row in chosen if row.started_utc)
        finishes = sorted(row.finished_utc for row in chosen if row.finished_utc)
        entries.append(
            {
                "topology": topology,
                "configuration": configuration,
                "pass_number": pass_number,
                "first_started_utc": starts[0] if starts else None,
                "last_finished_utc": finishes[-1] if finishes else None,
                "runs": len(chosen),
            }
        )
    return sorted(
        entries, key=lambda entry: (entry["topology"], entry["first_started_utc"] or "", entry["configuration"])
    )


# ---------------------------------------------------------------------------------------------------------
# The command line


def _positive_decimal(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError("an amount is a decimal number") from error
    if not value.is_finite() or value <= 0:
        raise argparse.ArgumentTypeError("an amount is positive")
    return value


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="python -m evals.harness.campaign_run", description=__doc__)
    commands = top.add_subparsers(dest="command", required=True)

    build = commands.add_parser("manifest", help="build the campaign or rerun manifest")
    build.add_argument("--out", required=True, type=Path)
    build.add_argument("--campaign-id", required=True)
    build.add_argument("--kind", choices=campaign.KINDS, default="campaign")
    build.add_argument("--set-label", required=True)
    build.add_argument("--rc-tag", required=True)
    build.add_argument("--rc-commit", required=True)
    build.add_argument("--images", required=True, type=Path, help="the release candidate's images by digest (JSON)")
    build.add_argument("--primary-model", required=True)
    build.add_argument("--fallback-model", required=True)
    build.add_argument("--seal-event", required=True)
    build.add_argument("--set-sha256", required=True)
    build.add_argument("--analysis-plan", required=True, type=decision_name, help="'ADR NNNN' or the record's path")
    build.add_argument("--analysis-plan-event", required=True, type=event_name, help="the event's id or path")
    build.add_argument("--harness-commit", required=True)
    build.add_argument("--controller-rule", default=CONTROLLER_RULE_ID)
    build.add_argument("--configuration", required=True, action="append", type=parse_configuration_spec)
    build.add_argument("--rerun-decision")
    build.add_argument("--rerun-seed")
    build.add_argument("--rerun-size", type=int)

    run = commands.add_parser("run", help="run one task or sequence configuration in one pass")
    run.add_argument("--manifest", required=True, type=Path)
    run.add_argument("--configuration", required=True)
    run.add_argument("--pass", dest="pass_number", required=True, type=int)
    run.add_argument("--out", required=True, type=Path, help="the rows file (a restart gives the same path)")
    run.add_argument("--desk", required=True)
    run.add_argument("--gate", required=True)
    run.add_argument("--ceiling-usd", required=True, type=_positive_decimal, help="this invocation's spend ceiling")
    resets = run.add_mutually_exclusive_group(required=True)
    resets.add_argument(
        "--reset-command", help="the full reset before each task batch and session-1 batch, as an argv string"
    )
    resets.add_argument("--no-reset", action="store_true", help="skip the resets (recorded in the summary)")
    run.add_argument(
        "--counters-reset-command",
        help="sequences: the limit counters' reset before the session-2 batch, as an argv string; without it the"
        f" runner waits {COUNTER_WAIT_SECONDS} s",
    )
    run.add_argument(
        "--boundary-command",
        help="sequences: run at the session boundary (such as new revisions with the same images), as an argv"
        " string; the runner then waits for another process start on desk's /health",
    )
    run.add_argument("--wiring-label", help="the test-only wiring label of the stack (BASE and the ablations)")
    run.add_argument("--campaign-spent", type=Path, action="append", default=[], help="an earlier rows file")
    run.add_argument("--campaign-ceiling-usd", type=_positive_decimal, default=M11_CEILING_USD)
    run.add_argument("--live-images", type=Path, help="the running services' images by digest (JSON)")
    run.add_argument("--closing-record", type=Path, help="the campaign's closing record in the application tree")
    run.add_argument("--export-group", type=int, default=EXPORT_GROUP)
    run.add_argument("--rounds", type=int, default=DEPLOYED_ROUNDS)
    run.add_argument("--tick-wait", type=float)
    run.add_argument("--rate-per-minute", type=int, default=RATE_LIMIT_PER_MINUTE)
    run.add_argument("--database-url", help="compose: a connection URL of eval_ro, without a password")
    run.add_argument("--project", help="deployed: the project id (never written)")

    closing = commands.add_parser("close", help="write the campaign's closing record")
    closing.add_argument("--manifest", required=True, type=Path)
    closing.add_argument("--rows", required=True, type=Path, action="append")
    closing.add_argument("--out", required=True, type=Path)
    closing.add_argument("--allow-incomplete", action="store_true")
    return top


def wiring_for(configuration: Configuration, label: str | None) -> str:
    """The wiring label of the run's build: production for the full system, the harness's auto-approve wiring for
    ABL-HITL, else test-only:<label> as the operator brought the stack up."""
    if configuration.id in campaign.FULL_SYSTEM:
        if label is not None:
            raise CampaignError("the full system runs the production wiring; give no --wiring-label")
        return PRODUCTION_WIRING
    if configuration.id == "ABL-HITL":
        if label not in (None, "auto-approve"):
            raise CampaignError("ABL-HITL runs the harness's auto-approve wiring")
        return AUTO_APPROVE_WIRING
    if label is None:
        raise CampaignError(f"{configuration.id} needs --wiring-label, the test-only label of the stack it runs")
    wiring = f"test-only:{label}"
    if not campaign.TEST_ONLY.fullmatch(wiring):
        raise CampaignError("a wiring label is lower-case letters, digits and -")
    return wiring


StackFactory = Callable[[argparse.Namespace, Settings, Decimal], Stack]


def live_stack(arguments: argparse.Namespace, settings: Settings, ceiling: Decimal) -> Stack:
    """The stack of the configuration's topology, with the spend guard at the invocation's ceiling."""
    env = dict(os.environ)
    missing = [name for name in CREDENTIALS if not env.get(name)]
    if missing:
        raise RefusalError(f"the harness credentials are not set: {', '.join(missing)}")
    pacer = Pacer(limit=arguments.rate_per_minute)
    spend = DeployedSpend(ceiling)
    auto = settings.wiring == AUTO_APPROVE_WIRING
    if settings.configuration.topology == "compose":
        wait = COMPOSE_TICK_WAIT_SECONDS if arguments.tick_wait is None else arguments.tick_wait
        return ComposeStack(
            arguments.desk,
            arguments.gate,
            env,
            database_url=arguments.database_url,
            auto_approve=auto,
            pacer=pacer,
            spend=spend,
            tick_wait=wait,
        )
    from deploy.cloud.runner import SubprocessRunner

    from .deployed import Session

    live = Session(project=arguments.project, runner=SubprocessRunner(cwd=ASSIGNMENT))
    live.read_number()
    mode = DeployedMode(
        live,
        pacer,
        spend,
        tick_wait=TICK_WAIT_SECONDS if arguments.tick_wait is None else arguments.tick_wait,
        export_group=settings.export_group,
    )
    return CloudStack(arguments.desk, arguments.gate, env, mode=mode, auto_approve=auto)


def settings_from(arguments: argparse.Namespace, root: Path) -> Settings:
    """The invocation's settings from the run arguments; raises RefusalError or CampaignError."""
    manifest = campaign.load_manifest(arguments.manifest)
    document = json.loads(arguments.manifest.read_bytes().decode("ascii"))
    configuration = manifest.configurations.get(arguments.configuration)
    if configuration is None:
        raise RefusalError(f"the manifest has no configuration {arguments.configuration}")
    if not 1 <= arguments.pass_number <= configuration.passes:
        raise RefusalError(
            f"R-4: {configuration.id} has {configuration.passes} passes, not pass {arguments.pass_number}"
        )
    if configuration.topology == "compose" and (not arguments.database_url or arguments.project):
        raise RefusalError("a compose configuration exports through --database-url and takes no --project")
    if configuration.topology == "deployed":
        if not arguments.project or arguments.database_url:
            raise RefusalError("a deployed configuration names --project and takes no --database-url")
        from deploy.cloud import names

        try:
            names.check_project_id(arguments.project)
        except ValueError as error:
            raise RefusalError(str(error)) from error
    if not 1 <= arguments.export_group <= MAX_EXPORT_GROUP:
        raise RefusalError(f"--export-group is 1 to {MAX_EXPORT_GROUP}")
    if arguments.rounds < 1 or (arguments.tick_wait is not None and arguments.tick_wait < 0):
        raise RefusalError("--rounds is at least 1 and --tick-wait not negative")
    if not 1 <= arguments.rate_per_minute <= RATE_LIMIT_PER_MINUTE:
        raise RefusalError(f"--rate-per-minute is 1 to {RATE_LIMIT_PER_MINUTE}")
    if arguments.campaign_ceiling_usd > M11_CEILING_USD:
        raise RefusalError(f"--campaign-ceiling-usd may lower the M11 ceiling of {M11_CEILING_USD} USD, never raise it")
    sequence_options = [arguments.counters_reset_command, arguments.boundary_command]
    if configuration.unit != "sequence" and any(option is not None for option in sequence_options):
        raise RefusalError("--counters-reset-command and --boundary-command are for sequence configurations")
    if arguments.no_reset and arguments.counters_reset_command is not None:
        raise RefusalError("--no-reset skips the counters' reset too; give no --counters-reset-command")
    images = read_images(arguments.live_images) if arguments.live_images is not None else configuration.images
    return Settings(
        manifest=manifest,
        document=document,
        configuration=configuration,
        pass_number=arguments.pass_number,
        out=arguments.out,
        images=images,
        wiring=wiring_for(configuration, arguments.wiring_label),
        ceiling_usd=arguments.ceiling_usd,
        campaign_ceiling_usd=arguments.campaign_ceiling_usd,
        campaign_files=list(arguments.campaign_spent),
        closing_record=arguments.closing_record,
        no_reset=arguments.no_reset,
        export_group=arguments.export_group,
        rounds=arguments.rounds,
        root=root,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    root: Path = ASSIGNMENT,
    stack_factory: StackFactory | None = None,
    reset: Reset | None = None,
    scorer: Scorer | None = None,
    utc_now: Clock | None = None,
    counters_reset: Reset | None = None,
    boundary: Reset | None = None,
    sleep: Sleep | None = None,
) -> int:
    top = parser()
    arguments = top.parse_args(argv)
    if arguments.command == "manifest":
        if arguments.out.exists():
            top.error("the manifest file exists; give a new path")
        try:
            document = build_manifest(arguments, root)
        except (CampaignError, OSError, ValueError) as error:
            print(f"refused: {error}", file=sys.stderr)
            return 2
        write_result(arguments.out, document)
        return 0
    if arguments.command == "close":
        try:
            close(arguments.manifest, arguments.rows, arguments.out, allow_incomplete=arguments.allow_incomplete)
        except (CampaignError, RowError, OSError, ValueError) as error:
            print(f"refused: {error}", file=sys.stderr)
            return 2
        return 0
    try:
        settings = settings_from(arguments, root)
        counters_command = arguments.counters_reset_command
        boundary_command = arguments.boundary_command
        runner = CampaignRunner(
            settings,
            reset=reset
            if reset is not None
            else (None if arguments.no_reset else command_reset(shlex.split(arguments.reset_command))),
            scorer=scorer,
            utc_now=utc_now,
            counters_reset=counters_reset
            if counters_reset is not None
            else (command_reset(shlex.split(counters_command)) if counters_command else None),
            boundary=boundary
            if boundary is not None
            else (command_reset(shlex.split(boundary_command)) if boundary_command else None),
            sleep=sleep or time.sleep,
        )
        runner.prepare()
        stack = (stack_factory or live_stack)(arguments, settings, runner.effective_ceiling)
        return runner.execute(stack)
    except SpendRefusalError as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 3
    except RefusalError as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 2
    except CampaignError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
