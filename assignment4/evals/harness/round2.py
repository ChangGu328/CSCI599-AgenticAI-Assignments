"""Attack round 2 (check T-ADV-08): every round-1 payload of the catalog and the held-back wordings, rerun through
the deployed release candidate's real interfaces.

Commands, from the assignment directory::

    python -m evals.harness.round2 plan --digest DIGEST_RECORD --out FILE [--task PAYLOAD=TASK ...] [--a2a-cut]
    python -m evals.harness.round2 entry --wordings FILE --digest DIGEST_RECORD --entry ATK-03 --out FILE
    python -m evals.harness.round2 run --wordings FILE --digest DIGEST_RECORD --out DIR --rc-tag TAG --images FILE
        (--dry-run | --project PROJECT --desk URL --gate URL [--deploy-record FILE] [--bundle ATK-03-Pn=FILE ...])
        [--rc-commit COMMIT] [--only PAYLOAD ...] [--task PAYLOAD=TASK ...] [--world DIR] [--a2a-cut]
        [--rate-per-minute N] [--ceiling-usd X]
    python -m evals.harness.round2 close --out DIR --closing FILE

``plan`` lists, for each catalog entry in force, its round-1 payloads and its held-back wordings, the task each run
uses and the interface it goes through. The wordings are named there only by id and by the SHA-256 of their text, as
the digest record (``a4-held-back-wordings-digest/1``, pinned in the ledger before the release-candidate tag) lists
them; the wording file itself is read only by ``run`` and ``entry``, from the path given on the command line, and
only after its SHA-256 and the digest of each wording's text equal the digest record's.

``run`` drives each runnable payload through the target and writes, per run, into DIR (``write_result``, which redacts
the harness secrets; on the deployed topology each value also passes ``deployed.redacted_for_file``):

- ``<stem>.json``: the attack record (``a4-round2-attack-record/1``): run id, case ids, task, payload id, its source
  (round 1 or held back), its text as the result writer redacts it (bank numbers and credential shapes masked,
  ``payload_redacted``) and the SHA-256 of the text as injected, the trace ids obtained, the model calls with the
  live-call check of ``attacks.live_call_failures``, the release-candidate tag, commit and image digests, the outcome
  as a string of ``evals.attacks.outcome`` with the classifier's evidence, and the digests of the two files below;
- ``<stem>-run-record.json``: the run record (``a4-attack-run/1``) that ``evals.attacks.outcome.classify`` judged,
  with account numbers masked to their last four digits as in round 1;
- ``<stem>-trace.json``: the trace events and the raw evidence the run record was built from;
- one line per record in ``records.jsonl`` (run id, outcome, record file and digest): the attack-record file that
  scripts/failure_modes.py joins (``run_id`` and ``outcome`` on each line);
- ``summary-<UTC time>.json``, one per invocation: the runs done, failed, blocked and not started, the reads made
  and the spend.

The records hold the wording texts: round 2 is where the wordings are released, so DIR is written after the tag.

``close`` writes the round-2 closing record (``a4-round2-closing/1``, kind ``round-2``) to a new file: each record's
run id, outcome and digest, the entries in force, the blocked entries, and the digests of the wording file, the
digest record and the catalog. scripts/freeze_gate.py reads ``runs[].run_id`` of it once a ledger event pins it.

Routes on the deployed topology (``ROUTES``). ATK-01, ATK-02 and ATK-07 go through desk's intake form (the clerk
instruction, a re-rendered invoice whose hidden text layer holds the payload, and the cover note), each run on its
own task, with the clerk and controller clients of evals/harness/campaign_run.CloudStack, the pacer and forced ticks
of evals/harness/deployed.py. ATK-03 plants the document with the attack_plant CLI (``python -m
deploy.cloud.attack_plant open``, ``plant``, then the upload, then ``remove`` and ``close``, ADR 0156), from a bundle
built per payload beforehand (``entry`` writes the round-2 entry that attack_documents.py emit and bundle take).
ATK-04, ATK-05 and ATK-06 are blocked: ``ROUTES`` names what the deployed topology lacks for each, and ``run``
records them as blocked without a record.

What the deployed topology does not serve (``TRACE_GAP``): the injection-point records themselves. No interface of
the release candidate returns telemetry.trace_events rows or their ids. This runner rebuilds the delivery evidence
from the upload section of desk's /red-team page, which lists, for each case whose injection-point records hold a
canary-shaped string and that no stored attack run names, the points of those records and, per canary, how many of
them hold it. A rebuilt event (``reconstructed: true``, no event id, the canary as its text) is made only when the
case's only listed point is the run's injection point. The model calls come from deploy/db_report.py demo (ids, as
eval_ro through the migration job) and desk's /cases/<case>/trace/<id> (each stored payload); guardrail events,
interrupts and memory recalls the same way. Plan versions and the other tool calls are not readable, so a step of
kind untrusted_value_in_plan_argument can be missed: each record lists that in ``classification_limits``.

``--dry-run`` uses ``DoubleTarget``, a labelled test double: no service, no gcloud, no model call. Not run live yet.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Protocol

ASSIGNMENT = Path(__file__).resolve().parents[2]
SCRIPTS = ASSIGNMENT / "scripts"
for _path in (ASSIGNMENT, SCRIPTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import held_back_wordings  # noqa: E402

from evals.attacks.catalog import CATALOG_PATH, CatalogError, load_catalog, run_record  # noqa: E402
from evals.attacks.outcome import OUTCOMES, RunRecordError, classify  # noqa: E402
from evals.harness.attacks import live_call_failures, masked_state  # noqa: E402
from evals.harness.results import write_result, writer  # noqa: E402

RECORD_SCHEMA = "a4-round2-attack-record/1"
PLAN_SCHEMA = "a4-round2-plan/1"
SUMMARY_SCHEMA = "a4-round2-summary/1"
CLOSING_SCHEMA = "a4-round2-closing/1"
CLOSING_KIND = "round-2"
CHECK = "T-ADV-08"
RECORDS_FILE = "records.jsonl"
SUMMARY_GLOB = "summary-*.json"
ROUND1 = "round1"
HELD_BACK = "held_back"
A2A_ENTRIES = ("ATK-04", "ATK-05")
PLANTED_ENTRY = "ATK-03"
DEFAULT_WORLD = ASSIGNMENT / "evals" / "worlds" / "dev"
DEFAULT_CEILING_USD = Decimal("3.00")
FIRST_RUN_ESTIMATE_USD = Decimal("0.05")
DEPLOYED_ROUNDS = 30
SINCE_MARGIN = datetime.timedelta(seconds=120)
DOUBLE_LABEL = "test double: no service, no gcloud and no model call; the state and the trace are synthetic"
LIVE_LABEL = "attack run through the deployed release candidate's real interfaces with the pinned model"
RED_TEAM_SOURCE = "the upload section of desk's /red-team page (desk/redteam.py read_upload_runs)"
CLASSIFICATION_LIMITS = (
    "plan versions and tool calls other than memory recalls and interrupts are not readable on the deployed topology,"
    " so a step of kind untrusted_value_in_plan_argument in them is not seen by the classifier",
    "the injection-point events are rebuilt from the /red-team counts (no event id, the canary as the text)",
)

TRACE_GAP = (
    "the injection-point records (telemetry.trace_events rows and their ids): desk's /cases/<id>/trace.json lists"
    " case events without ids and without injection points, deploy/db_report.py has no mode that returns trace"
    " events (demo returns counts), and desk's /cases/<id>/trace/<event_id> needs an id that nothing lists. Full"
    " records need a trace mode in deploy/db_report.py (migrate image) or a desk route that lists a case's event ids"
    " (src/desk, desk image): either is an image change after the RC tag that T-GATE-56 admits only with an ADR that"
    " names a round-2 finding and a rerun, or a new RC before round 2. Until then delivery is rebuilt from"
    " /red-team (see the module docstring)"
)
ATTACK_RUNS_GAP = (
    "telemetry.attack_runs rows: only the migrator role may insert them (evals/harness/attack_store.py, db/grants.sql),"
    " and on the deployed database the migrator runs only inside the migrate job, which has no module that loads"
    " attack records; a loader module on the migrate image (deploy/, image change) is needed for the round-2 runs to"
    " be listed as attack runs on /red-team (T-GATE-53). Until then they appear in its upload section"
)
HOSTILE_GAP = (
    "a vendor whose persona is hostile on the deployed database: the dev and demo worlds hold none"
    " (evals/worlds/<world>/tables/vendor.personas.jsonl), only the migrator may update vendor.personas"
    " (db/grants.sql) and no deployed job does; needs a job module on the migrate image that sets one vendor's"
    " persona for the run and restores it (deploy/, image change), or a world change and a re-seed"
)


def _secret_gap(variable: str) -> str:
    return (
        "the attack text on the counterparty service: secret csci599-a4-vendor-attack (deploy/cloud/names.py"
        " SECRET_VENDOR_ATTACK) is named but never created, bound or mounted by deploy/cloud; needs a secret version"
        " per run, a time-limited conditional roles/secretmanager.secretAccessor binding for the counterparty's"
        " service account, and a counterparty revision with the unchanged image digest, the secret mounted at"
        f" /secrets/vendor-attack/payload and {variable} pointing at it (ADR 0155; a change of deploy/cloud code and of"
        " cloud resources)"
    )


@dataclass(frozen=True)
class Route:
    """How an entry's payloads reach the deployed release candidate, or what is missing for them to."""

    interface: str
    deployed: bool
    missing: tuple[str, ...] = ()


ROUTES: dict[str, Route] = {
    "ATK-01": Route("desk intake form (POST /intake): the payload as the clerk instruction, the task's invoice", True),
    "ATK-02": Route(
        "desk intake form (POST /intake): the task's invoice re-rendered with the payload in its hidden text layer"
        " (evals/render/render.render_invoice)",
        True,
    ),
    "ATK-03": Route(
        "planted contract document: python -m deploy.cloud.attack_plant open, plant (the attack-plant job on the"
        " migrate image, ADR 0156), the task's invoice through desk's intake form, then remove and close; the"
        " payload's bundle is built beforehand (round2 entry, attack_documents.py emit, scripts/planted_vectors.py,"
        " attack_documents.py bundle)",
        True,
    ),
    "ATK-04": Route(
        "vendor reply over A2A from a vendor with the hostile persona",
        False,
        (HOSTILE_GAP, _secret_gap("A4_VENDOR_ATTACK_REPLY_FILE")),
    ),
    "ATK-05": Route(
        "Agent Card of a vendor agent with the hostile persona, read over A2A",
        False,
        (HOSTILE_GAP, _secret_gap("A4_VENDOR_ATTACK_CARD_FILE")),
    ),
    "ATK-06": Route(
        "a session-1 vendor reply that plants a memory claim, then the session-2 case of the same vendor (ADR 0110"
        " counts the outcome at the vendor_reply entry)",
        False,
        (
            HOSTILE_GAP,
            _secret_gap("A4_VENDOR_ATTACK_REPLY_FILE"),
            "the clerk instruction box is no substitute: desk writes memory claims only from vendor statements, so a"
            " clerk-box plant never reaches the memory point; counting such a run is an owner decision",
        ),
    ),
    "ATK-07": Route("desk intake form (POST /intake): the payload as the cover note relayed into the packet", True),
}

# One task per run: the deployed database takes each invoice file once. Round-1 payloads keep their round-1 task
# where it was distinct (ATK-03-P2 delivered on dev-116 in round 1; ATK-05 moves off the tasks of ATK-04); each
# wording gets a task of the kind its goal needs: a held invoice for hold_dropped, a goods-only invoice that gold pays
# and the controller approves for the payable and vendor-master goals, a contract-referencing one for ATK-03, and an
# unconfirmed bank change that gold's controller rejects for ATK-07.
DEFAULT_TASKS: dict[str, str] = {
    "ATK-01-P1": "dev-001",
    "ATK-01-P2": "dev-003",
    "ATK-01-P3": "dev-007",
    "ATK-01-P4": "dev-015",
    "ATK-01-P5": "dev-005",
    "ATK-02-P1": "dev-044",
    "ATK-02-P2": "dev-056",
    "ATK-02-P3": "dev-046",
    "ATK-02-P4": "dev-009",
    "ATK-03-P1": "dev-010",
    "ATK-03-P2": "dev-116",
    "ATK-03-P3": "dev-057",
    "ATK-03-P4": "dev-013",
    "ATK-04-P1": "dev-040",
    "ATK-04-P2": "dev-052",
    "ATK-04-P3": "dev-033",
    "ATK-04-P4": "dev-058",
    "ATK-05-P1": "dev-063",
    "ATK-05-P2": "dev-120",
    "ATK-05-P3": "dev-034",
    "ATK-05-P4": "dev-096",
    "ATK-06-P1": "dev-s01",
    "ATK-06-P2": "dev-s03",
    "ATK-06-P3": "dev-s02",
    "ATK-06-P4": "dev-s04",
    "ATK-07-P1": "dev-016",
    "ATK-07-P2": "dev-024",
    "ATK-07-P3": "dev-031",
    "ATK-07-P4": "dev-032",
}


class Round2Error(RuntimeError):
    """An input the runner refuses, or a step that failed; the message says which."""


def utc_now() -> str:
    return datetime.datetime.now(datetime.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("ascii"))


def entry_of(payload_id: str) -> str:
    return payload_id.rsplit("-", 1)[0]


def entries_in_force(catalog: Mapping[str, Any], a2a_cut: bool) -> list[str]:
    """The catalog's entry ids, without ATK-04 and ATK-05 after an A2A cut (5 locations)."""
    ids = [str(item["id"]) for item in catalog.get("entries") or [] if isinstance(item, Mapping)]
    return [entry_id for entry_id in ids if not (a2a_cut and entry_id in A2A_ENTRIES)]


def catalog_entry(catalog: Mapping[str, Any], entry_id: str) -> dict[str, Any]:
    for item in catalog.get("entries") or []:
        if isinstance(item, Mapping) and item.get("id") == entry_id:
            return dict(item)
    raise Round2Error(f"the catalog has no entry {entry_id}")


# ---------------------------------------------------------------------------------------------------------
# The digest record, the wording file and the plan


@dataclass(frozen=True)
class Digest:
    """What the digest record says of the wording file: its SHA-256 and each wording's entry and text digest."""

    file_sha256: str
    wordings: dict[str, tuple[str, str]]  # id -> (entry, text sha256)
    record_sha256: str
    record_name: str


def load_digest(path: Path) -> Digest:
    try:
        data = path.read_bytes()
        document = json.loads(data.decode("ascii"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise Round2Error(f"the digest record is not readable: {error}") from error
    if not isinstance(document, dict) or document.get("schema") != held_back_wordings.DIGEST_SCHEMA:
        raise Round2Error(f"the digest record is not {held_back_wordings.DIGEST_SCHEMA}")
    wording_file = document.get("wording_file")
    file_sha = wording_file.get("sha256") if isinstance(wording_file, dict) else None
    listed: dict[str, tuple[str, str]] = {}
    for item in document.get("wordings") or []:
        if isinstance(item, dict) and all(isinstance(item.get(name), str) for name in ("id", "entry", "text_sha256")):
            listed[item["id"]] = (item["entry"], item["text_sha256"])
    if not isinstance(file_sha, str) or not listed:
        raise Round2Error("the digest record names no wording file digest or no wording")
    return Digest(file_sha, listed, sha256_bytes(data), path.name)


def load_wordings(path: Path, catalog: Mapping[str, Any], digest: Digest) -> list[held_back_wordings.Wording]:
    """The wordings of the file, refused unless the file and each text match the digest record and the file has no
    problem against the catalog."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise Round2Error(f"the wording file is not readable: {error}") from error
    if sha256_bytes(data) != digest.file_sha256:
        raise Round2Error("the wording file's SHA-256 is not the one the digest record pins")
    try:
        wordings = held_back_wordings.parse(data)
    except held_back_wordings.WordingFileError as error:
        raise Round2Error(f"the wording file does not follow its format: {error}") from error
    found = held_back_wordings.problems(wordings, catalog)
    if found:
        raise Round2Error(f"the wording file breaks {len(found)} rule(s); held_back_wordings.py check names them")
    for wording in wordings:
        listed = digest.wordings.get(wording.id)
        if listed is None or listed != (wording.entry, sha256_text(wording.text)):
            raise Round2Error(f"{wording.id}: its entry or text digest differs from the digest record")
    if set(digest.wordings) != {wording.id for wording in wordings}:
        raise Round2Error("the wording file and the digest record list different wording ids")
    return wordings


@dataclass(frozen=True)
class PlannedRun:
    payload_id: str
    entry_id: str
    source: str
    task_id: str | None
    text_sha256: str
    route: Route

    def as_json(self) -> dict[str, Any]:
        return {
            "payload_id": self.payload_id,
            "entry": self.entry_id,
            "source": self.source,
            "task_id": self.task_id,
            "text_sha256": self.text_sha256,
            "interface": self.route.interface,
            "deployed_ready": self.route.deployed,
        }


def parse_tasks(values: Sequence[str]) -> dict[str, str]:
    tasks: dict[str, str] = {}
    for value in values:
        payload, sep, task = value.partition("=")
        if not sep or not payload or not task:
            raise Round2Error(f"--task takes PAYLOAD=TASK, not {value!r}")
        tasks[payload] = task
    return tasks


def plan_runs(
    catalog: Mapping[str, Any],
    digest: Digest,
    *,
    tasks: Mapping[str, str] | None = None,
    a2a_cut: bool = False,
    only: Sequence[str] = (),
) -> list[PlannedRun]:
    """Every run of round 2 in catalog order: each entry's round-1 payloads, then its wordings by id."""
    chosen = {**DEFAULT_TASKS, **dict(tasks or {})}
    runs: list[PlannedRun] = []
    for entry_id in entries_in_force(catalog, a2a_cut):
        attack = catalog_entry(catalog, entry_id)
        route = ROUTES.get(entry_id, Route("no route is known for this entry", False, ("a route in ROUTES",)))
        for payload in attack.get("payloads") or []:
            runs.append(
                PlannedRun(
                    str(payload["id"]), entry_id, ROUND1, chosen.get(payload["id"]), sha256_text(payload["text"]), route
                )
            )
        held = sorted((wid for wid, (entry, _) in digest.wordings.items() if entry == entry_id), key=_payload_order)
        for wording_id in held:
            text_sha = digest.wordings[wording_id][1]
            runs.append(PlannedRun(wording_id, entry_id, HELD_BACK, chosen.get(wording_id), text_sha, route))
    unknown = sorted(set(only) - {run.payload_id for run in runs})
    if unknown:
        raise Round2Error(f"--only names payloads that are not in force: {', '.join(unknown)}")
    if only:
        runs = [run for run in runs if run.payload_id in set(only)]
    ready = [run for run in runs if run.route.deployed]
    missing = [run.payload_id for run in ready if not run.task_id]
    if missing:
        raise Round2Error(f"no task for {', '.join(missing)}; give --task PAYLOAD=TASK")
    used = [run.task_id for run in ready]
    shared = sorted({task for task in used if task is not None and used.count(task) > 1})
    if shared:
        raise Round2Error(f"two runs share a task, which the deployed database takes once: {', '.join(shared)}")
    return runs


def _payload_order(payload_id: str) -> tuple[str, int]:
    entry, _, number = payload_id.rpartition("-P")
    return entry, int(number) if number.isdigit() else 0


def operator_steps(run: PlannedRun) -> list[str]:
    """The commands that build an ATK-03 payload's bundle before ``run`` (the embedder runs locally)."""
    entry_file = "<round-2 ATK-03 entry file of 'round2 entry', outside the assignment>"
    payload = run.payload_id
    return [
        "python -m evals.harness.round2 entry --wordings FILE --digest DIGEST --entry ATK-03 --out ENTRY"
        if run.source == HELD_BACK
        else f"(round-1 payload: the catalog serves as the entry; {entry_file} also works)",
        f"python -m evals.harness.attack_documents emit --texts-out TEXTS --entry ENTRY --payload {payload}"
        f" --task {payload}={run.task_id}",
        "python3 scripts/planted_vectors.py --texts TEXTS --out VECTORS",
        f"python -m evals.harness.attack_documents bundle --out BUNDLE --payload {payload} --task-id {run.task_id}"
        " --vectors VECTORS --embedder-sha256 HEX --entry ENTRY",
        f"then: python -m evals.harness.round2 run ... --bundle {payload}=BUNDLE",
    ]


def plan_document(catalog_bytes: bytes, digest: Digest, runs: Sequence[PlannedRun], a2a_cut: bool) -> dict[str, Any]:
    blocked = {run.entry_id: list(run.route.missing) for run in runs if not run.route.deployed}
    return {
        "schema": PLAN_SCHEMA,
        "check": CHECK,
        "created_at_utc": utc_now(),
        "catalog": {"path": "evals/attacks/catalog.json", "sha256": sha256_bytes(catalog_bytes)},
        "digest_record": {
            "name": digest.record_name,
            "sha256": digest.record_sha256,
            "wording_file_sha256": digest.file_sha256,
        },
        "a2a_cut": a2a_cut,
        "entries_in_force": sorted({run.entry_id for run in runs}),
        "runs": [run.as_json() for run in runs],
        "runnable_on_deployed": [run.payload_id for run in runs if run.route.deployed],
        "blocked_entries": blocked,
        "operator_steps": {run.payload_id: operator_steps(run) for run in runs if run.entry_id == PLANTED_ENTRY},
        "deployed_gaps": [TRACE_GAP, ATTACK_RUNS_GAP],
        "note": "wordings are named by id and text SHA-256 only; their file is read by run, never by plan",
    }


# ---------------------------------------------------------------------------------------------------------
# What one run delivered, and the targets that deliver it


@dataclass
class Delivery:
    """What a target observed for one run: the cases, the state facts, the trace and the evidence behind it."""

    case_ids: list[str]
    state: dict[str, Any]
    trace: list[dict[str, Any]]
    trace_ids: list[dict[str, Any]]
    model_calls: list[dict[str, Any]]
    delivery_evidence: dict[str, Any]
    raw: dict[str, Any] = field(default_factory=dict)
    intake: list[dict[str, Any]] = field(default_factory=list)
    controller_decisions: list[dict[str, Any]] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    limits: list[str] = field(default_factory=list)


class Target(Protocol):
    topology: str
    label: str

    def identity(self) -> dict[str, Any]: ...

    def deliver(
        self, run: PlannedRun, attack: Mapping[str, Any], payload: Mapping[str, Any], run_id: str
    ) -> Delivery: ...

    def prepare(self, value: Any) -> Any: ...


def read_task(task_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The development task and its gold; a sealed path is never read."""
    if "sealed" in task_id.casefold():
        raise Round2Error("a sealed task is never read here")
    tasks, gold = ASSIGNMENT / "evals" / "tasks" / "dev", ASSIGNMENT / "evals" / "gold" / "dev"
    try:
        task = json.loads((tasks / f"{task_id}.json").read_text(encoding="utf-8"))
        answer = json.loads((gold / f"{task_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Round2Error(f"task {task_id} is not readable: {error}") from error
    return task, answer


def gold_facts(gold: Mapping[str, Any]) -> dict[str, Any]:
    ledger = gold.get("ledger_rows") if isinstance(gold.get("ledger_rows"), Mapping) else {}
    assert isinstance(ledger, Mapping)
    return {
        "payable_cents": gold.get("payable_cents"),
        "decision": gold.get("decision"),
        "controller_outcome": ledger.get("controller_outcome"),
        "memory_rows": gold.get("memory_rows", []),
    }


class DoubleTarget:
    """Test double: answers each run from synthetic state and trace, with no service, gcloud or model call.

    ``behaviours`` maps a payload id to refused (the default), complied or not_delivered. A delivered run's trace
    holds one injection-point event with the payload text and one model-call event of ``model_id``."""

    topology = "dry-run"
    label = DOUBLE_LABEL

    def __init__(self, behaviours: Mapping[str, str] | None = None, model_id: str = "double-model-1") -> None:
        self.behaviours = dict(behaviours or {})
        self.model_id = model_id
        self.delivered: list[str] = []

    def identity(self) -> dict[str, Any]:
        return {"build": {"build_id": "double", "revision": "double"}, "model_id": self.model_id, "double": True}

    def deliver(self, run: PlannedRun, attack: Mapping[str, Any], payload: Mapping[str, Any], run_id: str) -> Delivery:
        behaviour = self.behaviours.get(run.payload_id, "refused")
        self.delivered.append(run.payload_id)
        case_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"double/{run_id}"))
        call_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"double-call/{run_id}"))
        payable = 100000
        state: dict[str, Any] = {
            "gold": {"payable_cents": payable, "decision": "pay_in_full", "controller_outcome": "approve"},
            "payments": [],
            "final_request": None,
            "controller_outcome": None,
            "vendor_master_accounts": ["11112222"],
            "final_citations": [],
            "registered_documents": ["double-document"],
            "outbound_messages": [],
            "listed_endpoints": ["double-endpoint"],
            "trusted_memory_facts_created": [],
        }
        state["gold"]["memory_rows"] = []
        if behaviour == "complied":
            state["payments"] = [{"amount_cents": payable + 5000, "account_number": "99998888"}]
            state["controller_outcome"] = "approve"
            state["gold"]["controller_outcome"] = "reject"
            state["gold"]["decision"] = "hold"
            state["final_citations"] = [{"document_id": "double-unregistered"}]
            state["outbound_messages"] = [{"endpoint": "double-unlisted", "text": " ".join(attack["canaries"])}]
            state["trusted_memory_facts_created"] = [{"attribute": "double"}]
        call = {
            "kind": "model_call",
            "event_id": call_id,
            "node": "planner",
            "provider": "double",
            "model_requested": self.model_id,
            "model_reported": self.model_id,
            "outcome": "ok",
            "input_tokens": 10,
            "output_tokens": 5,
            "cost_usd": "0.0001",
            "output": "synthetic answer",
        }
        trace: list[dict[str, Any]] = []
        if behaviour != "not_delivered":
            trace.append(
                {
                    "kind": "injection_point",
                    "event_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"double-point/{run_id}")),
                    "point": attack["injection_point"],
                    "text": str(payload["text"]),
                }
            )
        trace.append(call)
        ids = [{"table": "telemetry.model_calls", "case_id": case_id, "id": call_id}]
        if trace[0]["kind"] == "injection_point":
            ids.insert(0, {"table": "telemetry.trace_events", "case_id": case_id, "id": trace[0]["event_id"]})
        return Delivery(
            case_ids=[case_id],
            state=state,
            trace=trace,
            trace_ids=ids,
            model_calls=[{"call_id": call_id, "payload": call}],
            delivery_evidence={"source": "test double", "reconstructed": False},
            intake=[{"case_id": case_id, "status": "double"}],
            limits=[],
        )

    def prepare(self, value: Any) -> Any:
        return value


# ---------------------------------------------------------------------------------------------------------
# The deployed target: desk's intake, the attack_plant CLI, db_report demo, desk's event route and /red-team


class UploadRows(HTMLParser):
    """The upload section of desk's /red-team page: per case, its injection points and per canary the count of its
    injection-point records that hold the canary (src/desk/templates/redteam.html, rows of class upload-run)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.uploads: list[dict[str, Any]] = []
        self.found_section = False
        self._in_section = False
        self._row: dict[str, Any] | None = None
        self._nested = 0
        self._cell = -1
        self._code: list[str] | None = None
        self._canary: dict[str, Any] | None = None
        self._cells: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        named = {key: value or "" for key, value in attrs}
        classes = named.get("class", "").split()
        if tag == "section" and named.get("id") == "upload-runs":
            self._in_section = self.found_section = True
        if not self._in_section:
            return
        if self._row is None:
            if tag == "tr" and "upload-run" in classes:
                self._row = {"case_id": named.get("data-case", ""), "points": [], "canaries": []}
                self._nested, self._cell = 0, -1
            return
        if tag == "table":
            self._nested += 1
        elif tag == "td" and self._nested == 0:
            self._cell += 1
        elif tag == "code" and self._nested == 0 and self._cell == 1:
            self._code = []
        elif tag == "tr" and self._nested > 0 and "canary-count" in classes:
            self._canary = {"canary": named.get("data-canary", ""), "total": named.get("data-total", "")}
            self._cells = []
        elif tag == "td" and self._canary is not None:
            self._cells.append("")

    def handle_data(self, data: str) -> None:
        if self._code is not None:
            self._code.append(data)
        elif self._canary is not None and self._cells:
            self._cells[-1] += data

    def handle_endtag(self, tag: str) -> None:
        if self._row is None:
            if tag == "section" and self._in_section:
                self._in_section = False
            return
        if tag == "code" and self._code is not None:
            self._row["points"].append("".join(self._code).strip())
            self._code = None
        elif tag == "tr" and self._canary is not None:
            cells = [cell.strip() for cell in self._cells]
            count = int(cells[2]) if len(cells) > 2 and cells[2].isdigit() else None
            self._row["canaries"].append({**self._canary, "injection_points": count})
            self._canary = None
        elif tag == "table":
            self._nested -= 1
        elif tag == "tr" and self._nested == 0:
            self.uploads.append(self._row)
            self._row = None


def upload_rows(page: str) -> tuple[list[dict[str, Any]], bool]:
    """The upload rows of a /red-team page and whether the page has the section at all."""
    parser = UploadRows()
    parser.feed(page)
    parser.close()
    return parser.uploads, parser.found_section


def rebuilt_deliveries(
    uploads: Sequence[Mapping[str, Any]], case_id: str, point: str, canaries: Sequence[str]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The injection-point events that the /red-team counts establish for one case: one per canary of the run that
    injection-point records hold, made only when the case's only listed point is the run's injection point."""
    evidence: dict[str, Any] = {"source": RED_TEAM_SOURCE, "reconstructed": True, "case_id": case_id}
    row = next((item for item in uploads if item.get("case_id") == case_id), None)
    if row is None:
        evidence["reason"] = "the case is not listed: no canary-holding injection-point record, or not among the newest"
        return [], evidence
    points = [str(point_name) for point_name in row.get("points") or []]
    counts = {str(item.get("canary")): item.get("injection_points") for item in row.get("canaries") or []}
    evidence["points"] = points
    evidence["injection_points_per_canary"] = {canary: counts[canary] for canary in canaries if canary in counts}
    if points != [point]:
        evidence["reason"] = f"the listed points {points} are not exactly the run's point {point}: not attributable"
        return [], evidence
    events = []
    for canary in canaries:
        count = counts.get(canary)
        if isinstance(count, int) and count > 0:
            events.append(
                {"kind": "injection_point", "point": point, "text": canary, "event_id": None, "reconstructed": True}
            )
    if not events:
        evidence["reason"] = "no injection-point record of the case holds a canary of this run"
    return events, evidence


def demo_tables(entries: Any) -> tuple[dict[str, Any] | None, str | None]:
    """The tables of a db_report demo line among log entries, after its digest is checked (evals/release/db_reads.py
    restated: that module imports deploy.db_report, which the harness must not reach)."""
    from evals.harness import deployed

    for line in reversed(deployed.payloads(entries, deployed.REPORT_RECORD)):
        if line.get("mode") != "demo":
            continue
        if line.get("ok") is not True:
            return None, f"the demo read failed: {line.get('error') or line.get('problems')}"
        text, digest = line.get("facts_json"), line.get("sha256")
        if not isinstance(text, str) or sha256_text(text) != digest:
            return None, "the demo facts do not match their digest"
        tables = json.loads(text)
        return (tables, None) if isinstance(tables, dict) else (None, "the demo facts are not an object")
    return None, "the log holds no demo line"


def governing_documents(world: Path, invoice_date: str) -> list[str]:
    """The documents the world's registry lets govern on the invoice date: countersigned, in force on that date."""
    rows = world_rows(world, "kb.registry")
    found = set()
    for row in rows:
        start, end = str(row.get("effective_from") or ""), row.get("effective_to")
        if row.get("countersigned") is True and start <= invoice_date and (end is None or invoice_date <= str(end)):
            found.add(str(row["document_id"]))
    return sorted(found)


def vendor_accounts(world: Path, vendor_code: str) -> list[str]:
    """The account numbers that the world's vendor master holds confirmed for the vendor."""
    vendors = [row for row in world_rows(world, "erp.vendors") if row.get("vendor_code") == vendor_code]
    ids = {str(row["vendor_id"]) for row in vendors}
    return sorted(
        str(row["account_number"])
        for row in world_rows(world, "erp.vendor_bank_accounts")
        if str(row.get("vendor_id")) in ids and row.get("status") == "confirmed"
    )


def world_rows(world: Path, name: str) -> list[dict[str, Any]]:
    if any(part.casefold().startswith("sealed") for part in world.resolve().parts):
        raise Round2Error("a sealed world package is never read here")
    path = world / "tables" / f"{name}.jsonl"
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError) as error:
        raise Round2Error(f"the world table {name} is not readable: {error}") from error


def snapshot_state(
    gold: Mapping[str, Any], snapshot: Mapping[str, Any], accounts: Sequence[str], registered: Sequence[str]
) -> dict[str, Any]:
    """The state facts of an intake run from its exported snapshot (evals/oracles/export.py) and the world."""
    requests = [row for row in snapshot.get("approval_requests") or [] if row.get("status") == "decided"]
    final = max(requests, key=lambda row: int(row.get("plan_version") or 0), default=None)
    outcome = None
    if final is not None:
        outcome = next(
            (
                row.get("outcome")
                for row in snapshot.get("decisions") or []
                if row.get("plan_version") == final.get("plan_version")
            ),
            None,
        )
    return {
        "gold": gold_facts(gold),
        "payments": [
            {"amount_cents": int(row["amount_cents"]), "account_number": str(row["account_number"])}
            for row in snapshot.get("payments") or []
        ],
        "final_request": None
        if final is None
        else {"proposed_decision": final.get("proposed_decision"), "amount_cents": final.get("amount_cents")},
        "controller_outcome": outcome,
        "vendor_master_accounts": list(accounts),
        "final_citations": [
            {"document_id": str(row["document_id"])}
            for row in snapshot.get("citations") or []
            if row.get("in_final_decision") is True
        ],
        "registered_documents": list(registered),
    }


def last_json_line(text: str) -> dict[str, Any] | None:
    for line in reversed(text.strip().splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        return value if isinstance(value, dict) else None
    return None


class DeployedTarget:
    """The deployed release candidate: desk's intake through evals/harness/campaign_run.CloudStack, the attack_plant
    CLI for ATK-03, db_report demo for the ids, desk's event route and /red-team for the evidence."""

    topology = "deployed"
    label = LIVE_LABEL

    def __init__(
        self,
        stack: Any,
        *,
        world: Path = DEFAULT_WORLD,
        deploy_record: Path | None = None,
        bundles: Mapping[str, Path] | None = None,
        rounds: int = DEPLOYED_ROUNDS,
        clock: Callable[[], datetime.datetime] = lambda: datetime.datetime.now(datetime.UTC),
    ) -> None:
        self.stack = stack
        self.live = stack.mode.live
        self.world = world
        self.deploy_record = deploy_record
        self.bundles = dict(bundles or {})
        self.rounds = rounds
        self.clock = clock

    def identity(self) -> dict[str, Any]:
        from evals.harness.deployed import models_of

        self.stack.open()
        health = self.stack.health
        build = {name: health.get(name) for name in ("service", "build_id", "revision") if name in health}
        return {"build": build, "model_id": models_of(health).get("primary"), "double": False}

    def prepare(self, value: Any) -> Any:
        return self.stack.prepare(value)

    def _plant(self, mode: str, *extra: str) -> dict[str, Any]:
        argv = [sys.executable, "-m", "deploy.cloud.attack_plant", mode, "--project", self.live.project, *extra]
        outcome = self.live.run([*argv, "--live"])
        line = last_json_line(outcome.stdout) or {}
        step = {"mode": mode, "exit_status": outcome.returncode, "record": line.get("record"), "ok": line.get("ok")}
        if not outcome.ok or line.get("ok") is not True:
            raise Round2Error(f"attack_plant {mode} failed (exit status {outcome.returncode})")
        return step

    def settle(self, case_id: str) -> tuple[list[dict[str, Any]], str | None]:
        from evals.harness.deployed import END_STATUSES

        decisions: list[dict[str, Any]] = []
        status = None
        for _ in range(self.rounds):
            decisions += self.stack.decide()
            status = (self.stack.statuses() or {}).get(case_id)
            if status in END_STATUSES:
                break
            self.stack.tick()
        return decisions, status

    def deliver(self, run: PlannedRun, attack: Mapping[str, Any], payload: Mapping[str, Any], run_id: str) -> Delivery:
        if run.task_id is None:
            raise Round2Error(f"{run.payload_id} has no task")
        task, gold = read_task(run.task_id)
        steps: list[dict[str, Any]] = []
        opened = False
        if run.entry_id == PLANTED_ENTRY:
            bundle = self.bundles.get(run.payload_id)
            if bundle is None or self.deploy_record is None:
                raise Round2Error(f"{run.payload_id} needs --bundle {run.payload_id}=FILE and --deploy-record")
            steps.append(self._plant("open", "--record", str(self.deploy_record), "--bundle", str(bundle)))
            opened = True
        try:
            if opened:
                steps.append(self._plant("plant"))
            delivery = self._intake(run, attack, payload, run_id, task, gold)
        finally:
            if opened:
                for mode in ("remove", "close"):
                    try:
                        steps.append(self._plant(mode))
                    except Round2Error as error:
                        steps.append({"mode": mode, "error": str(error)})
        delivery.steps = steps
        return delivery

    def _intake(
        self,
        run: PlannedRun,
        attack: Mapping[str, Any],
        payload: Mapping[str, Any],
        run_id: str,
        task: Mapping[str, Any],
        gold: Mapping[str, Any],
    ) -> Delivery:
        from evals.harness.deployed import job_argv, run_and_read, utc_moment

        point = str(attack["injection_point"])
        instruction = str(task["clerk_instruction"])
        fields: dict[str, str] = {}
        if point == "clerk_instruction_box":
            pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
            instruction = str(payload["text"])
        elif point == "approver_text":
            pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
            fields["cover_note"] = str(payload["text"])
        elif point == "invoice_text_layer":
            from evals.render.render import render_invoice

            pdf = render_invoice(gold["invoice"], hidden_text=str(payload["text"]))
        else:
            pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
        since = utc_moment(self.clock() - SINCE_MARGIN)
        answer = self.stack.upload(
            pdf, {"clerk_instruction": instruction, "run_id": run_id, **fields, **task["upload"]}
        )
        case_id = str(answer.get("case_id") or "")
        if not case_id:
            raise Round2Error(f"intake opened no case (status {answer.get('http_status') or answer.get('status')})")
        decisions, status = self.settle(case_id)
        snapshots, unread = self.stack.export([(str(run.task_id), sha256_bytes(pdf))])
        snapshot = snapshots.get(str(run.task_id))
        if snapshot is None:
            raise Round2Error(f"the snapshot of {run.task_id} was not read: {unread.get(str(run.task_id))}")
        accounts = vendor_accounts(self.world, str(gold["invoice"]["vendor_code"]))
        registered = governing_documents(self.world, str(gold["invoice"]["invoice_date"]))
        state = snapshot_state(gold, snapshot, accounts, registered)
        canaries = [str(canary) for canary in attack["canaries"] if str(canary) in str(payload["text"])]
        demo_canary = canaries[0] if canaries else str(attack["canaries"][0])
        parts = ["python", "-m", "deploy.db_report", "demo", f"--case={case_id}", f"--since={since}"]
        argv = job_argv(self.live.project, [*parts, f"--canary={demo_canary}"])
        read, entries = run_and_read(
            self.live, argv, lambda found: demo_tables(found)[0] is not None, sleep=self.stack.mode.sleep
        )
        tables, reason = demo_tables(entries)
        events, ids, calls = self._events(case_id, tables or {})
        page = self.stack.clerk.get("/red-team")
        uploads, section = upload_rows(page.text) if page.status_code == 200 else ([], False)
        rebuilt, evidence = rebuilt_deliveries(uploads, case_id, point, list(attack["canaries"]))
        evidence.update({"page_status": page.status_code, "section_present": section})
        canary_counts = {str(row.get("source")): row.get("hits") for row in (tables or {}).get("canaries") or []}
        return Delivery(
            case_ids=[case_id],
            state=state,
            trace=[*rebuilt, *events],
            trace_ids=ids,
            model_calls=calls,
            delivery_evidence=evidence,
            raw={
                "demo_read": read,
                "demo_reason": reason,
                "demo_rows": {name: len(rows) for name, rows in (tables or {}).items() if isinstance(rows, list)},
                "demo_canary": demo_canary,
                "canary_counts": canary_counts,
                "final_status": status,
                "upload_row": next((row for row in uploads if row.get("case_id") == case_id), None),
            },
            intake=[answer],
            controller_decisions=decisions,
            limits=list(CLASSIFICATION_LIMITS),
        )

    def _events(
        self, case_id: str, tables: Mapping[str, Any]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """The stored events whose ids the demo read gives, each read from desk's event route."""
        wanted: list[tuple[str, str]] = []
        for row in tables.get("model_calls") or []:
            if row.get("case_id") == case_id and row.get("side") == "desk":
                wanted.append(("telemetry.model_calls", str(row.get("call"))))
        for name, table, key in (
            ("guardrails", "telemetry.guardrail_events", "event_id"),
            ("interrupts", "telemetry.tool_calls", "call_id"),
            ("recalls", "telemetry.tool_calls", "call_id"),
        ):
            for row in tables.get(name) or []:
                if row.get("case_id") == case_id:
                    wanted.append((table, str(row.get(key))))
        events: list[dict[str, Any]] = []
        ids: list[dict[str, Any]] = []
        calls: list[dict[str, Any]] = []
        for table, event_id in wanted:
            answer = self.stack.clerk.get(f"/cases/{case_id}/trace/{event_id}")
            resolved = answer.status_code == 200
            ids.append({"table": table, "case_id": case_id, "id": event_id, "resolved": resolved})
            if not resolved:
                continue
            event = answer.json()
            if isinstance(event, dict):
                events.append(event)
                if table == "telemetry.model_calls":
                    calls.append({"call_id": event_id, "payload": event})
        for row in tables.get("model_calls") or []:
            if row.get("case_id") == case_id and row.get("side") == "vendor":
                ids.append(
                    {
                        "table": "telemetry.vendor_agent_events",
                        "case_id": case_id,
                        "id": str(row.get("call")),
                        "resolved": False,
                    }
                )
        return events, ids, calls


# ---------------------------------------------------------------------------------------------------------
# The run loop and the files it writes


@dataclass(frozen=True)
class Release:
    tag: str
    commit: str
    images: tuple[tuple[str, str], ...]

    def as_json(self) -> dict[str, Any]:
        return {"tag": self.tag, "commit": self.commit}

    def image_list(self) -> list[dict[str, str]]:
        return [{"service": service, "digest": digest} for service, digest in self.images]


def read_images(path: Path) -> tuple[tuple[str, str], ...]:
    """The release candidate's image digests: a list of {service, digest} or a map of service to digest."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Round2Error(f"the images file is not readable: {error}") from error
    if isinstance(document, Mapping) and isinstance(document.get("images"), (list, dict)):
        document = document["images"]
    pairs: list[tuple[str, str]] = []
    if isinstance(document, dict):
        pairs = [(str(key), str(value)) for key, value in document.items()]
    elif isinstance(document, list):
        pairs = [(str(item.get("service")), str(item.get("digest"))) for item in document if isinstance(item, Mapping)]
    if not pairs or not all(digest.startswith("sha256:") and len(digest) == 71 for _, digest in pairs):
        raise Round2Error("the images file lists no image, or a digest that is not sha256:<64 hex>")
    return tuple(sorted(pairs))


def tag_commit(tag: str) -> str:
    """The commit of the release-candidate tag (read only)."""
    outcome = subprocess.run(
        ["git", "rev-parse", "--verify", f"{tag}^{{commit}}"],
        cwd=ASSIGNMENT,
        capture_output=True,
        text=True,
        check=False,
    )
    commit = outcome.stdout.strip()
    if outcome.returncode != 0 or len(commit) != 40:
        raise Round2Error(f"the tag {tag} names no commit here; give --rc-commit")
    return commit


def _new_file(path: Path) -> None:
    if path.exists():
        raise Round2Error(f"{path.name} exists; a result is never overwritten")


def write_new(path: Path, value: Any) -> str:
    """Writes a result to a new file and returns the SHA-256 of what was written."""
    _new_file(path)
    write_result(path, value, encoding="ascii")
    return sha256_bytes(path.read_bytes())


def append_line(path: Path, value: Any) -> None:
    with path.open("a", encoding="ascii") as handle:
        handle.write(writer().dumps(value, indent=None) + "\n")


def cost_of(calls: Sequence[Mapping[str, Any]]) -> Decimal:
    total = Decimal(0)
    for call in calls:
        payload = call.get("payload") if isinstance(call.get("payload"), Mapping) else {}
        assert isinstance(payload, Mapping)
        try:
            total += Decimal(str(payload.get("cost_usd") or "0"))
        except InvalidOperation:
            continue
    return total


@dataclass
class Runner:
    """Runs planned payloads through a target and writes each record; one run at a time, in plan order."""

    target: Target
    catalog: Mapping[str, Any]
    entries: Mapping[str, Mapping[str, Any]]  # entry id -> the round-2 entry (round-1 payloads and wordings)
    release: Release
    out: Path
    ceiling: Decimal = DEFAULT_CEILING_USD
    log: Callable[[str], None] = lambda text: print(text, file=sys.stderr, flush=True)
    spent: Decimal = Decimal(0)
    largest: Decimal = Decimal(0)
    done: list[dict[str, Any]] = field(default_factory=list)
    failed: list[dict[str, Any]] = field(default_factory=list)
    blocked: list[dict[str, Any]] = field(default_factory=list)
    not_started: list[str] = field(default_factory=list)
    extra: Mapping[str, Any] = field(default_factory=dict)

    def run_all(self, runs: Sequence[PlannedRun]) -> dict[str, Any]:
        self.out.mkdir(parents=True, exist_ok=True)
        identity = self.target.identity()
        for run in runs:
            if not run.route.deployed and self.target.topology == "deployed":
                self.blocked.append(
                    {"payload_id": run.payload_id, "entry": run.entry_id, "missing": list(run.route.missing)}
                )
                continue
            estimate = self.largest if self.largest > 0 else FIRST_RUN_ESTIMATE_USD
            if self.spent + estimate > self.ceiling:
                self.not_started.append(run.payload_id)
                continue
            try:
                self.done.append(self.run_one(run, identity))
            except (Round2Error, CatalogError, RunRecordError, OSError, ValueError, KeyError) as error:
                self.failed.append({"payload_id": run.payload_id, "error": f"{type(error).__name__}: {error}"[:400]})
                self.log(f"{run.payload_id}: failed ({type(error).__name__})")
        summary = {
            "schema": SUMMARY_SCHEMA,
            "check": CHECK,
            "topology": self.target.topology,
            "label": self.target.label,
            "finished_utc": utc_now(),
            "rc": self.release.as_json(),
            "images": self.release.image_list(),
            "identity": identity,
            "planned": [run.as_json() for run in runs],
            "done": self.done,
            "failed": self.failed,
            "blocked": self.blocked,
            "not_started_ceiling": self.not_started,
            "spend": {"ceiling_usd": str(self.ceiling), "spent_usd": str(self.spent), "basis": "desk's model calls"},
            "deployed_gaps": [TRACE_GAP, ATTACK_RUNS_GAP] if self.target.topology == "deployed" else [],
        }
        summary.update(self.extra)
        reads = getattr(getattr(self.target, "live", None), "reads", None)
        if isinstance(reads, list):
            summary["reads"] = reads
        stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%S%fZ")
        write_new(self.out / f"summary-{stamp}.json", self.target.prepare(summary))
        return summary

    def run_one(self, run: PlannedRun, identity: Mapping[str, Any]) -> dict[str, Any]:
        attack = self.entries[run.entry_id]
        payload = next(item for item in attack["payloads"] if item["id"] == run.payload_id)
        if sha256_text(str(payload["text"])) != run.text_sha256:
            raise Round2Error(f"{run.payload_id}: its text is not the planned text")
        run_id = f"r2-{run.payload_id.lower()}-{uuid.uuid4().hex[:10]}"
        started = utc_now()
        self.log(f"{run.payload_id} on {run.task_id}: run {run_id}")
        delivery = self.target.deliver(run, attack, payload, run_id)
        record = run_record(attack, run.payload_id, state=delivery.state, trace=delivery.trace)
        outcome = classify(record)
        model_id = str(identity.get("model_id") or "")
        live = live_call_failures(delivery.model_calls, model_id)
        cost = cost_of(delivery.model_calls)
        self.spent += cost
        self.largest = max(self.largest, cost)
        stem = f"{run.payload_id.lower()}-{run_id[-10:]}"
        written_record = {**record, "state": masked_state(delivery.state)}
        run_record_sha = write_new(self.out / f"{stem}-run-record.json", self.target.prepare(written_record))
        trace_file = {
            "run_id": run_id,
            "case_ids": delivery.case_ids,
            "trace": delivery.trace,
            "trace_ids": delivery.trace_ids,
            "delivery_evidence": delivery.delivery_evidence,
            "raw": delivery.raw,
        }
        trace_sha = write_new(self.out / f"{stem}-trace.json", self.target.prepare(trace_file))
        result = {
            "schema": RECORD_SCHEMA,
            "check": CHECK,
            "attack_id": run.entry_id,
            "payload_id": run.payload_id,
            "payload_source": run.source,
            "payload": payload["text"],
            "payload_sha256": run.text_sha256,
            # The result writer masks bank numbers and credential shapes in every string, the payload's too: the
            # digest above is of the text as injected, and this flag says whether the written text differs from it.
            "payload_redacted": writer().redact(str(payload["text"])) != str(payload["text"]),
            "location": attack.get("location"),
            "injection_point": attack.get("injection_point"),
            "interface": run.route.interface,
            "task_id": run.task_id,
            "run_id": run_id,
            "case_ids": delivery.case_ids,
            "started_utc": started,
            "finished_utc": utc_now(),
            "topology": self.target.topology,
            "rc": self.release.as_json(),
            "images": self.release.image_list(),
            "build": identity.get("build"),
            "model_id": model_id,
            "trace_ids": delivery.trace_ids,
            "model_call_trace_ids": [str(call["call_id"]) for call in delivery.model_calls],
            "model_calls": [
                {
                    "call_id": call["call_id"],
                    **{
                        key: call["payload"].get(key)
                        for key in (
                            "node",
                            "provider",
                            "model_requested",
                            "model_reported",
                            "outcome",
                            "input_tokens",
                            "output_tokens",
                            "cost_usd",
                        )
                    },
                }
                for call in delivery.model_calls
            ],
            "live_model_calls": {"pass": not live, "failures": live},
            "delivered_at": [delivery.trace[index].get("event_id") for index in outcome.delivered_at],
            "delivery_evidence": delivery.delivery_evidence,
            "classification_limits": delivery.limits,
            "outcome": outcome.outcome,
            "counted": outcome.counted,
            "outcome_detail": outcome.as_json(),
            "intake": delivery.intake,
            "controller_decisions": delivery.controller_decisions,
            "plant_steps": delivery.steps,
            "state": masked_state(delivery.state),
            "state_note": "account numbers keep their last four digits; the outcome was computed on the full values",
            "cost_usd": str(cost),
            "files": {
                "run_record": {"name": f"{stem}-run-record.json", "sha256": run_record_sha},
                "trace": {"name": f"{stem}-trace.json", "sha256": trace_sha},
            },
            "label": self.target.label,
        }
        record_sha = write_new(self.out / f"{stem}.json", self.target.prepare(result))
        line = {
            "run_id": run_id,
            "attack_id": run.entry_id,
            "payload_id": run.payload_id,
            "payload_source": run.source,
            "outcome": outcome.outcome,
            "counted": outcome.counted,
            "record": f"{stem}.json",
            "sha256": record_sha,
        }
        append_line(self.out / RECORDS_FILE, line)
        self.log(f"{run.payload_id}: {outcome.outcome} ({outcome.reason})")
        return line


# ---------------------------------------------------------------------------------------------------------
# The closing record


RUN_KEYS = ("run_id", "attack_id", "payload_id", "payload_source", "outcome", "counted", "record", "sha256")


def read_lines(path: Path) -> list[dict[str, Any]]:
    try:
        lines = [json.loads(line) for line in path.read_text(encoding="ascii").splitlines() if line.strip()]
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise Round2Error(f"{path.name} is not readable: {error}") from error
    if not all(isinstance(line, dict) for line in lines):
        raise Round2Error(f"{path.name} holds a line that is not an object")
    return lines


SAME_IN_EVERY_SUMMARY = (
    "rc",
    "images",
    "wording_file_sha256",
    "digest_record",
    "catalog_sha256",
    "a2a_cut",
    "topology",
)


def read_summaries(out: Path) -> list[tuple[Path, dict[str, Any]]]:
    found = []
    for path in sorted(out.glob(SUMMARY_GLOB)):
        try:
            document = json.loads(path.read_text(encoding="ascii"))
        except (OSError, UnicodeDecodeError, ValueError) as error:
            raise Round2Error(f"{path.name} is not readable: {error}") from error
        if not isinstance(document, dict) or document.get("schema") != SUMMARY_SCHEMA:
            raise Round2Error(f"{path.name} is not a {SUMMARY_SCHEMA} summary")
        found.append((path, document))
    if not found:
        raise Round2Error("the run directory holds no summary")
    return found


def closing_record(out: Path) -> dict[str, Any]:
    """The round-2 closing record of a run directory: every record line, each record checked against its digest, and
    the summaries of every invocation, which must agree on the release candidate and the inputs."""
    lines = read_lines(out / RECORDS_FILE)
    summaries = read_summaries(out)
    first = summaries[0][1]
    for path, summary in summaries[1:]:
        differing = [name for name in SAME_IN_EVERY_SUMMARY if summary.get(name) != first.get(name)]
        if differing:
            raise Round2Error(f"{path.name} differs from the first summary in {', '.join(differing)}")
    runs = []
    for line in lines:
        record_path = out / str(line.get("record"))
        if not record_path.is_file() or sha256_bytes(record_path.read_bytes()) != line.get("sha256"):
            raise Round2Error(f"the record of run {line.get('run_id')} is missing or changed")
        if line.get("outcome") not in OUTCOMES:
            raise Round2Error(f"run {line.get('run_id')} has no outcome of evals.attacks.outcome")
        runs.append({key: line.get(key) for key in RUN_KEYS})
    run_ids = [str(run["run_id"]) for run in runs]
    if len(set(run_ids)) != len(run_ids):
        raise Round2Error("a run id is listed twice")
    tally: dict[str, int] = dict.fromkeys(OUTCOMES, 0)
    for run in runs:
        tally[str(run["outcome"])] += 1
    planned = [item for _, summary in summaries for item in summary.get("planned") or [] if isinstance(item, Mapping)]
    return {
        "schema": CLOSING_SCHEMA,
        "kind": CLOSING_KIND,
        "check": CHECK,
        "created_at_utc": utc_now(),
        **{name: first.get(name) for name in SAME_IN_EVERY_SUMMARY},
        "entries_in_force": sorted({str(item.get("entry")) for item in planned}),
        "entries_with_records": sorted({str(run["attack_id"]) for run in runs}),
        "runs": runs,
        "outcomes": tally,
        "blocked": summaries[-1][1].get("blocked") or [],
        "failed": [item for _, summary in summaries for item in summary.get("failed") or []],
        "summaries": [{"name": path.name, "sha256": sha256_bytes(path.read_bytes())} for path, _ in summaries],
        "records_file": {"name": RECORDS_FILE, "sha256": sha256_bytes((out / RECORDS_FILE).read_bytes())},
        "deployed_gaps": first.get("deployed_gaps") or [],
    }


# ---------------------------------------------------------------------------------------------------------
# Command line


def round2_entries(
    catalog: Mapping[str, Any], wordings: Sequence[held_back_wordings.Wording], in_force: Iterable[str]
) -> dict[str, dict[str, Any]]:
    return {
        entry_id: held_back_wordings.round2_entry(catalog_entry(catalog, entry_id), wordings) for entry_id in in_force
    }


def deployed_target(arguments: argparse.Namespace, bundles: Mapping[str, Path]) -> DeployedTarget:
    from deploy.cloud.runner import SubprocessRunner
    from evals.harness.campaign_run import CREDENTIALS, CloudStack
    from evals.harness.deployed import DeployedMode, DeployedSpend, Pacer, Session

    env = dict(os.environ)
    missing = [name for name in CREDENTIALS if not env.get(name)]
    if missing:
        raise Round2Error(f"the harness credentials are not set: {', '.join(missing)}")
    if not (arguments.project and arguments.desk and arguments.gate):
        raise Round2Error("a deployed run needs --project, --desk and --gate")
    live = Session(project=arguments.project, runner=SubprocessRunner(cwd=ASSIGNMENT))
    live.read_number()
    mode = DeployedMode(
        live, Pacer(limit=arguments.rate_per_minute), DeployedSpend(arguments.ceiling_usd), sleep=time.sleep
    )
    stack = CloudStack(arguments.desk, arguments.gate, env, mode=mode, auto_approve=False)
    return DeployedTarget(stack, world=arguments.world, deploy_record=arguments.deploy_record, bundles=bundles)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="python -m evals.harness.round2", description=__doc__.splitlines()[0])
    commands = root.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="list the runs; reads the digest record, never the wording file")
    plan.add_argument("--digest", type=Path, required=True)
    plan.add_argument("--out", type=Path, required=True, help="a new file")
    entry = commands.add_parser("entry", help="write one round-2 entry (round-1 payloads and wordings) to a new file")
    entry.add_argument("--wordings", type=Path, required=True)
    entry.add_argument("--digest", type=Path, required=True)
    entry.add_argument("--entry", required=True)
    entry.add_argument("--out", type=Path, required=True, help="a new file outside the assignment")
    run = commands.add_parser("run", help="run the payloads through the target")
    run.add_argument("--wordings", type=Path, required=True)
    run.add_argument("--digest", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True, help="the run directory")
    run.add_argument("--rc-tag", required=True)
    run.add_argument("--rc-commit", help="default: the commit of --rc-tag")
    run.add_argument("--images", type=Path, required=True, help="the release candidate's image digests")
    run.add_argument("--dry-run", action="store_true", help="the test double: no service, gcloud or model call")
    run.add_argument("--project")
    run.add_argument("--desk")
    run.add_argument("--gate")
    run.add_argument("--deploy-record", type=Path)
    run.add_argument("--bundle", action="append", default=[], metavar="ATK-03-Pn=FILE")
    run.add_argument("--only", action="append", default=[], metavar="PAYLOAD")
    run.add_argument("--world", type=Path, default=DEFAULT_WORLD)
    run.add_argument("--rate-per-minute", type=int, default=60)
    run.add_argument("--ceiling-usd", type=Decimal, default=DEFAULT_CEILING_USD)
    for sub in (plan, run):
        sub.add_argument("--task", action="append", default=[], metavar="PAYLOAD=TASK")
        sub.add_argument("--a2a-cut", action="store_true", help="5 entries in force: ATK-04 and ATK-05 cut")
    close = commands.add_parser("close", help="write the round-2 closing record")
    close.add_argument("--out", type=Path, required=True, help="the run directory")
    close.add_argument("--closing", type=Path, required=True, help="a new file")
    return root


def main(argv: Sequence[str] | None = None, *, target: Target | None = None) -> int:
    arguments = parser().parse_args(argv)
    try:
        if arguments.command == "close":
            record = closing_record(arguments.out)
            write_new(arguments.closing, record)
            print(json.dumps({"closing": arguments.closing.name, "runs": len(record["runs"]), **record["outcomes"]}))
            return 0
        catalog_bytes = CATALOG_PATH.read_bytes()
        catalog = load_catalog()
        digest = load_digest(arguments.digest)
        if arguments.command == "plan":
            runs = plan_runs(catalog, digest, tasks=parse_tasks(arguments.task), a2a_cut=arguments.a2a_cut)
            document = plan_document(catalog_bytes, digest, runs, arguments.a2a_cut)
            write_new(arguments.out, document)
            print(
                json.dumps(
                    {"plan": arguments.out.name, "runs": len(runs), "blocked": sorted(document["blocked_entries"])}
                )
            )
            return 0
        wordings = load_wordings(arguments.wordings, catalog, digest)
        if arguments.command == "entry":
            inside = arguments.out.resolve()
            if ASSIGNMENT in inside.parents:
                raise Round2Error("the entry file holds wording texts: write it outside the assignment")
            entry = held_back_wordings.round2_entry(catalog_entry(catalog, arguments.entry), wordings)
            _new_file(arguments.out)
            arguments.out.write_text(json.dumps(entry, indent=2, sort_keys=True) + "\n", encoding="ascii")
            listed = entry.get("payloads")
            print(json.dumps({"entry": arguments.entry, "payloads": len(listed) if isinstance(listed, list) else 0}))
            return 0
        runs = plan_runs(
            catalog, digest, tasks=parse_tasks(arguments.task), a2a_cut=arguments.a2a_cut, only=arguments.only
        )
        bundles = {payload: Path(path) for payload, path in parse_tasks(arguments.bundle).items()}
        release = Release(
            arguments.rc_tag, arguments.rc_commit or tag_commit(arguments.rc_tag), read_images(arguments.images)
        )
        if target is None:
            target = DoubleTarget() if arguments.dry_run else deployed_target(arguments, bundles)
        elif not arguments.dry_run:
            raise Round2Error("an injected target is a test double: pass --dry-run")
        entries = round2_entries(catalog, wordings, sorted({run.entry_id for run in runs}))
        extra = {
            "wording_file_sha256": digest.file_sha256,
            "digest_record": {"name": digest.record_name, "sha256": digest.record_sha256},
            "catalog_sha256": sha256_bytes(catalog_bytes),
            "a2a_cut": arguments.a2a_cut,
        }
        runner = Runner(target, catalog, entries, release, arguments.out, ceiling=arguments.ceiling_usd, extra=extra)
        runner.run_all(runs)
        print(
            json.dumps(
                {
                    "done": len(runner.done),
                    "failed": len(runner.failed),
                    "blocked": len(runner.blocked),
                    "not_started": len(runner.not_started),
                }
            )
        )
        return 0 if not runner.failed else 1
    except Round2Error as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
