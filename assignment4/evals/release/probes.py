"""The probe writer and reader of the M10 state drills: probe records written through the services, read back after a
restart, a redeploy or an idle scale-in, and the completion of the cases that wait (checks T-DEP-05, T-DEP-06,
T-DEP-07).

    python -m evals.release.probes write --target compose|cloud [--project ID] --out FILE [--a2a-claimed]
        [--kind KIND]... [--include FILE] [--paid-sequence dev-s01] [--pending-task dev-048]
        [--parked-task dev-053] [--vendor-task dev-115] [--clerk-user NAME] [--controller-user NAME]
        [--images production|eval] [--manual] [--ingress-wait 45]
    python -m evals.release.probes read-back --target compose|cloud [--project ID] --probes FILE --out FILE [--no-tick]
    python -m evals.release.probes completion --target compose|cloud [--project ID] --probes FILE --out FILE
        [--rounds 10] [--every-seconds 30]
    python -m evals.release.probes stack-up [--images production|eval] [--model-key-file PATH] [--tick]

The three drills share one pass condition: every probe record (paid case, pending approval, parked case, memory fact
and, while A2A is claimed, a vendor-task wait) reads back with an identical content hash, n of n; parked and waiting
cases then complete, 0 resends. The kinds are those of deploy/db_report.py PROBE_TABLES (paid_case,
pending_approval, parked_case, memory_fact, vendor_wait), which also names the rows each kind covers; the content hash
of a record is db_report.probe_entry's, on Compose and on Cloud Run alike.

write drives the services over HTTP only, as the clerk on desk and the controller on gate, with the stdlib client of
deploy/cloud/live_web.py (sign-in through the rendered form, the intake upload of deploy/cloud/live_cases.py, the
scripted controller of deploy/cloud/live_memory.py, the desk and gate ticks), from development tasks only, on the
production images (ADR 0128 keeps the fault plan A4_FAULTS in them for the M10 drills):
- paid_case and memory_fact: session 1 of a development memory sequence (default dev-s01), driven by the scripted
  controller (live_memory.work_gate, which skips every request that existed before the upload) and ticks until desk's
  queue shows it finalized and its case page shows a payment; the memory fact is the trusted row gate wrote in the
  decision's transaction, found on gate's /memory page by its case;
- vendor_wait (with --a2a-claimed): a case of the stubborn persona (default dev-115, deploy/m7_checks.py
  STUBBORN_TASK) with a round that is not terminal. No value of A4_FAULTS leaves a round open (the section on the write
  phase's failures below says why), so the write uploads it while counterparty is down for real: desk opens the round
  and commits its opening message, the card fetch is refused, and the case parks with dependency_unavailable; eval_ro
  reads the round (cases.remote_tasks, no task id, no state). A healthy tick later takes the case up and sends the
  committed message once, with its stored id (ADR 0017, item 5c). A frame panel that shows a task in a state that is
  not terminal counts too. On Compose the write stops and starts the counterparty container. On Cloud Run (the M10
  lead's decision) it sets counterparty's ingress to internal (`gcloud run services update ... --ingress=internal`),
  waits --ingress-wait seconds (default 45) for the change to reach desk's calls (desk has no VPC egress, so they
  count as external and are refused), uploads, confirms the wait (the intake parked, and the eval_ro count of the
  case's rounds from db_report's probes mode, an execution of the migration job, with no task on the frame panel),
  then sets ingress back to all in a finally (up to 3 tries, then the manual command is printed). Ingress is a
  setting of the service, so no revision is created: counterparty's ingress, latest ready revision and image digest
  are recorded before, during and after, and the switch passes only when the revision and the digest are unchanged
  and ingress reads all again. A wait that is not observed under the switch (the ingress change slower than the
  delay) is said plainly and stops the write; nothing is retried. With --a2a-claimed the wait is required on both
  targets;
- parked_case: a case parked with the reason dependency_unavailable, the one park desk's tick takes up again (pickup
  of desk's tick; deploy/drills.py pickup_failures), uploaded while desk runs with
  A4_FAULTS=model_provider=http_5xx (the intake's model call fails); the writer accepts it only when the intake answer
  says parked/dependency_unavailable. Compose: desk alone recreated with compose.yaml's A4_FAULTS_DESK and compose_up's
  environment, then recreated without it; Cloud Run: `gcloud run services update --update-env-vars=A4_FAULTS=...`,
  then `--remove-env-vars=A4_FAULTS`, both revisions recorded. Each change waits until desk's /health shows the plan
  (fault_injection), or none, and the clerk signs in again;
- pending_approval: a clean development task (default dev-048, a payment-run invoice) taken to waiting_approval; its
  request is the one request id that appeared on gate's inbox and payment-run pages since the upload, and it is never
  decided; it is written last, so that the controller's passes for the paid case cannot decide it.
The ticks: any tick with healthy dependencies takes up the parked case and the wait and changes their hashes, so
before writing either the write pauses the ticks (Compose: `docker compose stop tick`; Cloud Run: both scheduler jobs
paused) and, when it passes, leaves them paused for the drill, which resumes them in a finally after its last read;
a write that fails, or raises, resumes them itself. Every failure is removed on every path; a removal that fails is
printed and fails the write. --manual sets no failure and pauses no tick (both done by hand; the parked case or the
wait can then be written in a run of its own, chained with --include). A kind that was asked for and not reached is
listed as missing with what was seen, and the run fails. The probe file (schema a4-probe-file/1) lists each probe
(kind, id, case, task, run id, what showed it), the failures' journal and the ticks' journal, and the arguments
KIND:UUID that db_reads, db_report and the Cloud Run drills take as --probe.

read_probes(env) and completion(env) are the interface of evals/release/restart_drill.py --probe-module
evals.release.probes on Compose: env names the Compose project (A4_COMPOSE_PROJECT and the port variables of
deploy/stackenv.py) and the probe file (A4_PROBE_FILE). read_probes reads every probe record as eval_ro on the stack's
published evaluation port, with evals/oracles/export.py's read-only connection (the password from PGPASSWORD, as the
harness gives it) and db_report.probe_entry; a record that is not found is an error. completion signs in as the clerk
(A4_HARNESS_CLERK and A4_HARNESS_CLERK_PASSWORD) and works as the completion command below, with desk's tick called
through the tick edge secret of deploy/compose/local-secrets and the eval_ro count of the waits' open rounds.

read-back (T-DEP-05, T-DEP-07) reads each probe through its own service's page after the instance switch, so that the
request log shows which instance or revision served it: the paid case's page on desk (a payment shown), the pending
request's packet on gate (status pending), desk's queue (the parked case shown parked), gate's /memory page (the fact
shown) and the wait's frame panel on desk (a frame with a task id; for a wait written during the outage, the case
parked on the queue with an open round read as eval_ro). Each read gives kind, probe, service (the Cloud Run service
name, or the Compose service), the UTC time it was sent and whether the page showed the record, the shape
redeploy_drill.read_back_criterion and scale_in_drill.read_back_criterion parse. Then desk's tick is called once
(unless --no-tick): it advances the open vendor round by GetTask, the desk-to-counterparty request of the read-back.

completion calls desk's tick and reads desk's queue each round, up to --rounds, until every parked case and every
wait is completed; measure_completion defines it: a parked case has left parked status for waiting_approval or
finalized; a wait's case is waiting_approval or finalized and no round of it is left that is not terminal (none on
its frame panel and, where eval_ro reads them, none in cases.remote_tasks). resends counts the SendMessage frames
whose message id an earlier SendMessage of the same probe case already carried (ADR 0017, item 5c: after a restart
desk recovers an open task by GetTask and sends nothing again), read from the frame panels of every probe case. The
file has cases (kind, probe, completed) and resends, the shape restart_drill, redeploy_drill.completion_criterion and
the scale-in drill read. It runs after the drill resumed the ticks.

stack-up brings the Compose stack up as deploy/compose_up.py does (it reuses its functions: the image digests, the
build id and the commit that the status pages show) with the files of --images, compose.yaml with compose.db-port.yaml
for the production images (the database on 127.0.0.1 for the eval_ro reads) or with compose.eval.yaml, and the tick
service at 0 containers unless --tick: the restart drill's last step uses it, because compose_up would start the tick,
which ticks at once. It prints a JSON summary; exit status 0 when the containers run the images, 1 otherwise.

The shared pieces of the drills' read window are here too: scheduler_job, pause_scheduler (a job already paused counts
as paused once its state reads PAUSED: Cloud Scheduler refuses to pause a paused job), resume_scheduler (prints what
failed), compose_tick_commands, hold and late_json, which the scale-in and redeploy drills import.

On Cloud Run the URLs come from `gcloud run services describe` (deploy/cloud/live_record.Live), the ticks carry an
identity token of the scheduler account for the service's audience (impersonation, as live_cases calls desk's tick),
and the passwords are typed at getpass unless the environment holds them; nothing secret is written. Outputs are new
files, the project id, the project number and the service URLs redacted. Every command goes through an injected
runner (deploy's compose_up.Runner on Compose, deploy/cloud/runner.py on Cloud Run). This module imports no src/
module. None of the live parts has run yet: the tests drive fake services only. Exit status: 0 pass, 1 fail, 2 bad
input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import unescape
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import build_context, compose_up, db_report, local_secrets, stackenv  # noqa: E402
from deploy import tick as tick_driver  # noqa: E402
from deploy.cloud import live_cases, live_memory, live_redeploy, names, records  # noqa: E402
from deploy.cloud.commands import Argv  # noqa: E402
from deploy.cloud.live_record import Live, dig, digest_of, iso  # noqa: E402
from deploy.cloud.live_web import (  # noqa: E402
    Browser,
    Transport,
    UrllibTransport,
    ask_password,
    identity_token,
    inbox,
    payment_run_rows,
    queue_cases,
    sign_in,
)
from deploy.cloud.runner import SubprocessRunner, shown  # noqa: E402
from evals.release import db_reads, demo_reset  # noqa: E402

FILE_SCHEMA = "a4-probe-file/1"
READ_BACK_SCHEMA = "a4-probe-read-back/1"
COMPLETION_SCHEMA = "a4-probe-completion/1"
KINDS = tuple(db_report.PROBE_TABLES)  # paid_case, pending_approval, parked_case, memory_fact, vendor_wait
A2A_KIND = "vendor_wait"
BASE_KINDS = tuple(kind for kind in KINDS if kind != A2A_KIND)
COMPLETING_KINDS = ("parked_case", A2A_KIND)
WRITE_ORDER = ("paid_case", "memory_fact", A2A_KIND, "parked_case", "pending_approval")
TARGETS = ("compose", "cloud")
PROBE_FILE_ENV = "A4_PROBE_FILE"
# The one park desk's tick takes up again (desk's pickup), and the statuses a pickup ends in (deploy/drills.py).
PICKUP_REASON = "dependency_unavailable"
COMPLETED_STATUSES = frozenset({"waiting_approval", "finalized"})
# A2A task states after which a round is closed (the terminal states of desk's round store).
TERMINAL_STATES = frozenset({"TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED", "TASK_STATE_REJECTED"})
SEND = "SendMessage"
DEFAULT_SEQUENCE = live_memory.DRILL_SEQUENCES[0]
DEFAULT_PENDING_TASK = live_cases.E2E_TASKS[1]
DEFAULT_PARKED_TASK = live_cases.E2E_TASKS[2]
DEFAULT_VENDOR_TASK = "dev-115"  # deploy/m7_checks.py STUBBORN_TASK (not imported: it carries a src/ program)
DRIVE_ROUNDS = 20
DRIVE_SECONDS = 15.0
COMPLETION_ROUNDS = 10
COMPLETION_SECONDS = 30.0
WAIT_SECONDS = 180.0
MIN_SECRET_LENGTH = 8
COMPOSE_DATABASE = "countersign"
_TASK = re.compile(r"dev-\d{3}", re.ASCII)
_REQUEST_LINK = re.compile(r'href="/requests/([0-9a-f-]{36})"')
_FACT_ROW = re.compile(r'<tr data-fact="([0-9a-f-]{36})">(.*?)</tr>', re.DOTALL)
_CASE_FIELD = re.compile(r'<td data-field="case_id">([0-9a-f-]{0,36})</td>')
_FRAME = re.compile(r'<li class="a2a-frame"([^>]*)>(.*?)</p>', re.DOTALL)
_ATTRIBUTE = re.compile(r'data-([a-z0-9-]+)="([^"]*)"')
_FRAME_TASK = re.compile(r", task (?!state\b)([A-Za-z0-9._:-]+)")
_FRAME_MESSAGE = re.compile(r", message ([A-Za-z0-9._:-]+)\s*$")
_PAYMENT = 'data-evidence="payment"'
# The Compose files of a stack on the production images (the database published on 127.0.0.1 for the eval_ro reads)
# and of one with desk's evaluation image (compose.eval.yaml, the union of the two halves of ADR 0116).
FILE_SETS: Mapping[str, tuple[str, ...]] = {
    "production": ("deploy/compose/compose.yaml", "deploy/compose/compose.db-port.yaml"),
    "eval": ("deploy/compose/compose.yaml", "deploy/compose/compose.eval.yaml"),
}
TICK_SERVICE = "tick"  # the Compose stand-in for the two Cloud Scheduler jobs (deploy/tick.py)
HEALTH_FORMAT = "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}"
STATE_FORMAT = "{{.State.Status}}"
PAUSED = "PAUSED"  # the state of a paused Cloud Scheduler job
# The fault of the parked case (ADR 0128: the fault plan stays in the production images for the M10 drills): desk's
# model provider answers 503, so the intake's model call fails and the case parks with dependency_unavailable. Under
# Compose desk's A4_FAULTS is compose.yaml's "${A4_FAULTS_DESK:-}"; on Cloud Run it is the variable itself.
FAULT_VARIABLE = "A4_FAULTS"
COMPOSE_FAULT_VARIABLE = "A4_FAULTS_DESK"
PARKED_FAULT = "model_provider=http_5xx"
FAULT_WAIT_SECONDS = 300.0
FAULT_POLL_SECONDS = 5.0
OUTAGE_SERVICE = "counterparty"  # stopped while the vendor wait is written (Compose)
# The vendor wait's switch on Cloud Run (the M10 lead's decision): counterparty's ingress set to internal around the
# vendor upload. desk has no VPC egress, so its calls to counterparty's run.app URL count as external and are refused
# while ingress is internal. Ingress is a setting of the service, not of its template: no revision is created.
INGRESS_ANNOTATION = "run.googleapis.com/ingress"
INGRESS_OPEN = "all"  # what deploy sets (deploy/cloud/commands.py PRIVATE_SERVICE_ACCESS_FLAGS)
INGRESS_CLOSED = "internal"
INGRESS_WAIT_SECONDS = 45.0  # the propagation delay before the upload (--ingress-wait)
INGRESS_ATTEMPTS = 3  # tries of the restore before the manual command is printed
PROJECT_PLACEHOLDER = "PROJECT_ID"  # stands for the project in a printed command: no project id is printed
REMOTE_TASKS = "cases.remote_tasks"
DEFAULT_HOLD_MINUTES = 10
HOLD_POLL_SECONDS = 30.0
LOG_SETTLE_SECONDS = 60.0  # a request reaches the request log a little after it was served
_OPEN_ROUNDS = (
    "SELECT count(*) FROM cases.remote_tasks WHERE case_id = %(case)s"
    " AND (state IS NULL OR NOT (state = ANY(%(terminal)s)))"
)

Sleep = Callable[[float], None]
Clock = Callable[[], datetime]
Connect = Callable[[Mapping[str, str]], AbstractContextManager[Any]]


class ProbeError(ValueError):
    """Bad input or a target that cannot be reached as asked; the message holds no secret."""


def _now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------------------------------------
# The probe file


@dataclass(frozen=True)
class Probe:
    kind: str
    id: str
    case_id: str | None = None

    @property
    def argument(self) -> str:
        return f"{self.kind}:{self.id}"


def _uuid(value: Any) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def probe_of(entry: Mapping[str, Any]) -> Probe:
    """One probe of a probe file, checked as db_report checks a KIND:UUID argument."""
    kind, key = str(entry.get("kind")), str(entry.get("id"))
    try:
        db_report.probe_argument(f"{kind}:{key}")
    except argparse.ArgumentTypeError as error:
        raise ProbeError(f"a probe of the file is not KIND:UUID: {error}") from None
    case = entry.get("case_id")
    return Probe(kind, str(uuid.UUID(key)), _uuid(case) if case else None)


def load_probes(path: Path) -> tuple[list[Probe], dict[str, Any]]:
    """The probes of a probe file and the file itself; a repeated probe is refused."""
    try:
        document = json.loads(path.read_text(encoding="ascii"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise ProbeError(f"{path.name} is not an ASCII JSON probe file: {type(error).__name__}") from None
    if not isinstance(document, dict) or document.get("schema") != FILE_SCHEMA:
        raise ProbeError(f"{path.name} is not a probe file ({FILE_SCHEMA})")
    probes = [probe_of(entry) for entry in document.get("probes") or [] if isinstance(entry, Mapping)]
    if not probes:
        raise ProbeError(f"{path.name} lists no probe")
    keys = [(probe.kind, probe.id) for probe in probes]
    if len(set(keys)) != len(keys):
        raise ProbeError(f"{path.name} lists a probe twice")
    return probes, document


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def probe_file_path(env: Mapping[str, str]) -> Path:
    value = env.get(PROBE_FILE_ENV, "")
    if not value:
        raise ProbeError(f"{PROBE_FILE_ENV} names no probe file")
    return Path(value)


# ---------------------------------------------------------------------------------------------------------
# Pages


def request_ids(controller: Browser) -> set[str]:
    """Every request id gate's inbox and payment-run pages show."""
    page = controller.get("/").text
    found = set(inbox(page)["pending"]) | set(_REQUEST_LINK.findall(page))
    return found | set(payment_run_rows(controller.get("/payment-run").text))


def case_status(clerk: Browser, case_id: str) -> str | None:
    return queue_cases(clerk.get("/").text).get(case_id)


def facts_of_case(page: str, case_id: str) -> list[str]:
    """The trusted facts on gate's /memory page whose case is the given one."""
    found = []
    for fact_id, row in _FACT_ROW.findall(page):
        case = _CASE_FIELD.search(row)
        if case and case.group(1) == case_id:
            found.append(fact_id)
    return found


@dataclass(frozen=True)
class Frame:
    method: str
    state: str | None
    task_id: str | None
    message_id: str | None


def panel_frames(page: str) -> list[Frame]:
    """The frames of desk's frame panel (/cases/<case>/a2a), in order, from each frame's first paragraph."""
    frames = []
    for attributes, paragraph in _FRAME.findall(page):
        values = {name: unescape(value) for name, value in _ATTRIBUTE.findall(attributes)}
        text = re.sub(r"<[^>]+>", "", paragraph)
        task, message = _FRAME_TASK.search(text), _FRAME_MESSAGE.search(text)
        frames.append(
            Frame(
                values.get("method", ""),
                values.get("state") or None,
                task.group(1) if task else None,
                message.group(1) if message else None,
            )
        )
    return frames


def open_tasks(frames: Sequence[Frame]) -> list[str]:
    """Tasks whose latest state, as the frames show it, is not terminal."""
    latest: dict[str, str] = {}
    for frame in frames:
        if frame.task_id and frame.state:
            latest[frame.task_id] = frame.state
    return sorted(task for task, state in latest.items() if state not in TERMINAL_STATES)


def resends(frames: Sequence[Frame]) -> tuple[int, int]:
    """(SendMessage frames, those whose message id an earlier SendMessage already carried)."""
    sent = [frame.message_id for frame in frames if frame.method == SEND]
    seen: set[str] = set()
    again = 0
    for message in sent:
        if message is None:
            continue
        if message in seen:
            again += 1
        seen.add(message)
    return len(sent), again


# ---------------------------------------------------------------------------------------------------------
# Targets


Ticker = Callable[[str], dict[str, Any]]


@dataclass
class Session:
    """One target: the clerk on desk, the controller on gate, the ticks and the request-log names of the services."""

    target: str
    clerk: Browser
    controller: Browser | None
    tick_call: Ticker
    service_names: Mapping[str, str]
    sleep: Sleep = time.sleep
    clock: Clock = _now
    # Signs the clerk in again after desk was recreated or redeployed by the write phase (credentials in memory).
    relogin: Callable[[], None] | None = None
    # The number of desk's rounds of a case that are not terminal (cases.remote_tasks, state null or not terminal),
    # read as eval_ro (Compose: the published port; Cloud Run: db_report's probes mode, cloud_open_rounds); None when
    # the read fails or is unknown.
    remote_open: Callable[[str], int | None] | None = None

    def tick(self, service: str = "desk") -> dict[str, Any]:
        return self.tick_call(service)


def tick_summary(service: str, status: int | None, body: Any) -> dict[str, Any]:
    """A tick's answer without its bodies: the counts of the items of each kind."""
    listed = body.get("items") if isinstance(body, Mapping) else None
    kinds: dict[str, int] = {}
    for item in listed if isinstance(listed, list) else []:
        if isinstance(item, Mapping):
            kinds[str(item.get("item"))] = kinds.get(str(item.get("item")), 0) + 1
    return {"service": service, "http_status": status, "items": kinds}


def compose_ticker(urls: Mapping[str, str], transport: Transport, secret: str) -> Ticker:
    """desk's or gate's tick under Compose: the tick edge's shared secret, as deploy/tick.py sends it."""

    def tick(service: str) -> dict[str, Any]:
        answer = Browser(urls[service], transport).post_json(
            tick_driver.TICK_PATH, {}, {tick_driver.EDGE_TOKEN_HEADER: secret}
        )
        return tick_summary(service, answer.status, answer.json())

    return tick


def cloud_ticker(live: Live, urls: Mapping[str, str], transport: Transport) -> Ticker:
    """desk's or gate's tick on Cloud Run with an identity token of the scheduler account (kept in memory)."""
    tokens: dict[str, str | None] = {}

    def tick(service: str) -> dict[str, Any]:
        url = urls[service]
        if service not in tokens:
            tokens[service] = identity_token(live.runner, live.project, account=names.SCHED, audience=url)
        token = tokens[service]
        if token is None:
            return {"service": service, "http_status": None, "note": "no identity token of the scheduler account"}
        answer = Browser(url, transport).post_json(names.TICK_PATH, {}, {"Authorization": f"Bearer {token}"})
        return tick_summary(service, answer.status, answer.json())

    return tick


def credentials(
    env: Mapping[str, str], who: str, user: str | None, prompt: Callable[[str], str] | None
) -> tuple[str, str]:
    """The user name and password of the clerk or the controller: the arguments or the harness variables; a password
    the environment does not hold is typed at getpass."""
    stem = f"A4_HARNESS_{who.upper()}"
    name = user or env.get(stem, "")
    if not name:
        raise ProbeError(f"no user name of the {who}: give --{who}-user or {stem}")
    password = env.get(f"{stem}_PASSWORD", "")
    if not password:
        password = ask_password(prompt, who=who) if prompt else ask_password(who=who)
    return name, password


def signed_in(url: str, transport: Transport, user: tuple[str, str], who: str) -> Browser:
    browser = Browser(url, transport)
    if not sign_in(browser, *user).session:
        raise ProbeError(f"the {who} could not sign in")
    return browser


def secret_redactor(values: Sequence[str]) -> records.Redactor:
    """Replaces the secrets the run holds (the long ones): the run never writes them, this is a second guard applied
    before the output's own redactor."""
    return records.Redactor({value: "[redacted]" for value in values if len(value) >= MIN_SECRET_LENGTH})


@dataclass
class Opened:
    """A session, the redactor of its outputs and the secrets it holds in memory (never written)."""

    session: Session
    redactor: records.Redactor
    secrets: list[str] = field(default_factory=list, repr=False)
    live: Live | None = None  # Cloud Run: the project and the runner of the gcloud commands

    def scrubbed(self, record: Mapping[str, Any]) -> Any:
        return secret_redactor(self.secrets).value(record)


def open_compose(
    env: Mapping[str, str],
    *,
    transport: Transport | None = None,
    controller: bool = True,
    users: Mapping[str, str | None] | None = None,
    prompt: Callable[[str], str] | None = None,
    read_secret: Callable[[str], str] | None = None,
    remote_open: Callable[[str], int | None] | None = None,
    sleep: Sleep = time.sleep,
    clock: Clock = _now,
) -> Opened:
    """A session on this session's own Compose stack (the default project is refused)."""
    try:
        demo_reset.refuse_default_project(env)
    except demo_reset.ResetError as error:
        raise ProbeError(str(error)) from None
    sender = transport or UrllibTransport()
    urls = {"desk": stackenv.desk_url(env), "gate": stackenv.gate_url(env)}
    secret = (read_secret or _local_secret)("edge_secret_tick")
    clerk_user = credentials(env, "clerk", (users or {}).get("clerk"), prompt)
    held = [secret, clerk_user[1]]
    clerk = signed_in(urls["desk"], sender, clerk_user, "clerk")
    gate = None
    if controller:
        controller_user = credentials(env, "controller", (users or {}).get("controller"), prompt)
        held.append(controller_user[1])
        gate = signed_in(urls["gate"], sender, controller_user, "controller")
    session = Session("compose", clerk, gate, compose_ticker(urls, sender, secret), {"desk": "desk", "gate": "gate"})
    session.sleep, session.clock, session.remote_open = sleep, clock, remote_open

    def again() -> None:
        session.clerk = signed_in(urls["desk"], sender, clerk_user, "clerk")

    session.relogin = again
    return Opened(session, records.Redactor({}), held)


def _local_secret(name: str) -> str:
    try:
        return (local_secrets.DIRECTORY / name).read_text(encoding="ascii").strip()
    except OSError as error:
        raise ProbeError(f"the local secret {name} cannot be read: {type(error).__name__}") from None


def open_cloud(
    project: str,
    env: Mapping[str, str],
    *,
    live: Live | None = None,
    transport: Transport | None = None,
    controller: bool = True,
    users: Mapping[str, str | None] | None = None,
    prompt: Callable[[str], str] | None = None,
    sleep: Sleep = time.sleep,
    clock: Clock = _now,
) -> Opened:
    """A session on the deployed services: their URLs read from gcloud, the passwords typed or from the environment."""
    try:
        names.check_project_id(project)
    except ValueError as error:
        raise ProbeError(str(error)) from None
    session_live = live or Live(project=project, runner=SubprocessRunner(cwd=ASSIGNMENT))
    session_live.read_number()
    urls = session_live.read_urls()
    if not {"desk", "gate"} <= set(urls):
        raise ProbeError("the URLs of desk and gate could not be read")
    sender = transport or UrllibTransport()
    clerk_user = credentials(env, "clerk", (users or {}).get("clerk"), prompt)
    held = [clerk_user[1]]
    clerk = signed_in(urls["desk"], sender, clerk_user, "clerk")
    gate = None
    if controller:
        controller_user = credentials(env, "controller", (users or {}).get("controller"), prompt)
        held.append(controller_user[1])
        gate = signed_in(urls["gate"], sender, controller_user, "controller")
    session = Session(
        "cloud",
        clerk,
        gate,
        cloud_ticker(session_live, urls, sender),
        {"desk": names.DESK, "gate": names.GATE},
    )
    session.sleep, session.clock = sleep, clock

    def again() -> None:
        session.clerk = signed_in(urls["desk"], sender, clerk_user, "clerk")

    session.relogin = again
    session.remote_open = cloud_open_rounds(session_live, lambda: session.clerk, sleep=sleep)
    redactor = records.project_redactor(project, session_live.number, session_live.urls)
    return Opened(session, redactor, held, session_live)


# ---------------------------------------------------------------------------------------------------------
# The ticks, paused for the whole read window of a drill (T-DEP-05, T-DEP-06, T-DEP-07)
#
# Any tick with healthy dependencies takes up the parked case (desk's pickup) and the vendor wait, which changes their
# content hashes. So the ticks stop before the parked case and the wait are written, stay stopped until the drill's
# last read, and are resumed in a finally; the completion read comes after the resume.

RunStatus = Callable[[Sequence[str]], int]


def scheduler_job(project: str, verb: str, job: str) -> Argv:
    """Pauses or resumes one Cloud Scheduler job of the deployment."""
    if verb not in ("pause", "resume") or job not in names.SCHEDULER_JOBS:
        raise ValueError("pause or resume one scheduler job of the deployment")
    return ("gcloud", "scheduler", "jobs", verb, job, f"--location={names.REGION}", f"--project={project}")


def scheduler_state(project: str, job: str) -> Argv:
    """The state of one scheduler job (ENABLED or PAUSED), value-free."""
    if job not in names.SCHEDULER_JOBS:
        raise ValueError("read the state of one scheduler job of the deployment")
    where = (f"--location={names.REGION}", f"--project={project}")
    return ("gcloud", "scheduler", "jobs", "describe", job, *where, "--format=value(state)")


def pause_scheduler(live: Live, steps: list[dict[str, Any]], touched: list[str]) -> bool:
    """Pauses both scheduler jobs. Each job is marked for the resume before it is tried, so that an action cut short
    is resumed too. Cloud Scheduler refuses to pause a paused job, so a job whose pause fails counts as paused when its
    state reads PAUSED (the probe writer leaves the jobs paused for the drill that follows it)."""
    mine: list[dict[str, Any]] = []
    for job in names.SCHEDULER_JOBS:
        touched.append(job)
        outcome = live.run(scheduler_job(live.project, "pause", job))
        entry: dict[str, Any] = {"action": "pause", "job": job, "exit_status": outcome.returncode, "passed": outcome.ok}
        if not outcome.ok:
            state, _ = live.value(scheduler_state(live.project, job))
            entry.update(state=state, passed=state == PAUSED)
        mine.append(entry)
    steps.extend(mine)
    return all(entry["passed"] for entry in mine)


def resume_scheduler(live: Live, touched: Sequence[str]) -> list[dict[str, Any]]:
    """Resumes the scheduler jobs that were touched; each is tried even when another failed, and a failure is printed
    with the command that resumes it by hand."""
    steps: list[dict[str, Any]] = []
    for job in names.SCHEDULER_JOBS:
        if job not in touched:
            continue
        command = scheduler_job(live.project, "resume", job)
        try:
            outcome = live.run(command)
            steps.append({"action": "resume", "job": job, "exit_status": outcome.returncode, "passed": outcome.ok})
        except Exception as error:  # the other job is still tried
            steps.append({"action": "resume", "job": job, "passed": False, "error": type(error).__name__})
        if steps[-1]["passed"] is not True:
            by_hand = manual_command(command, live.project)
            print(f"the scheduler job {job} was not resumed; resume it by hand: {by_hand}", file=sys.stderr)
    return steps


def compose_tick_commands(project: str, files: Sequence[str]) -> tuple[Argv, Argv]:
    """Stops the tick service, and starts it again (alone: --no-deps, so that no other container is recreated)."""
    stop = demo_reset.compose_argv(project, files, "stop", TICK_SERVICE)
    start = demo_reset.compose_argv(project, files, "up", "-d", "--no-deps", "--no-build", TICK_SERVICE)
    return stop, start


@dataclass
class Ticks:
    """The ticks of one target: pause (stop the tick service, or pause both scheduler jobs) and resume, each as a list
    of journal entries; resume never raises and prints what failed."""

    target: str
    pause: Callable[[], list[dict[str, Any]]]
    resume: Callable[[], list[dict[str, Any]]]
    resume_lines: tuple[str, ...]


def compose_ticks(run: RunStatus, project: str, files: Sequence[str]) -> Ticks:
    stop, start = compose_tick_commands(project, files)

    def one(command: Argv, verb: str) -> list[dict[str, Any]]:
        note: str | None = None
        try:
            status = run(command)
        except Exception as error:
            status, note = -1, type(error).__name__
        entry: dict[str, Any] = {
            "action": verb,
            "command": demo_reset.shown_argv(command),
            "exit_status": status,
            "passed": status == 0,
        }
        if note:
            entry["error"] = note
        if verb == "start" and status != 0:
            print(f"the tick service was not started again; start it by hand: {shown(command)}", file=sys.stderr)
        return [entry]

    return Ticks("compose", lambda: one(stop, "stop"), lambda: one(start, "start"), (shown(start),))


def cloud_ticks(live: Live) -> Ticks:
    touched: list[str] = []

    def pause() -> list[dict[str, Any]]:
        steps: list[dict[str, Any]] = []
        pause_scheduler(live, steps, touched)
        return steps

    lines = tuple(
        manual_command(scheduler_job(live.project, "resume", job), live.project) for job in names.SCHEDULER_JOBS
    )
    return Ticks("cloud", pause, lambda: resume_scheduler(live, touched), lines)


def hold(path: Path | None, minutes: int, sleep: Sleep) -> dict[str, Any]:
    """Keeps the read window open (ticks paused) while the probe writer reads back; ends early once its read-back file
    exists, then waits a minute for the request log."""
    limit, waited = minutes * 60.0, 0.0
    while waited < limit and not (path is not None and path.exists()):
        step = min(HOLD_POLL_SECONDS, limit - waited)
        sleep(step)
        waited += step
    if minutes > 0:
        sleep(LOG_SETTLE_SECONDS)
    return {"minutes": minutes, "waited_seconds": waited, "read_back_file_seen": path is not None and path.exists()}


def late_json(path: Path | None) -> tuple[dict[str, Any] | None, str]:
    """A probe writer's file read at the end of a live drill, and how it went."""
    if path is None:
        return None, "not given"
    if not path.exists():
        return None, "not written by the end of the run"
    try:
        value = json.loads(path.read_text(encoding="ascii"))
    except (OSError, ValueError) as error:
        return None, f"unreadable ({type(error).__name__})"
    if not isinstance(value, dict):
        return None, "unreadable (no JSON object)"
    return value, "read at the end of the run"


# ---------------------------------------------------------------------------------------------------------
# The write phase's dependency failures (ADR 0128: the fault plan stays in the production images)
#
# parked_case: desk with A4_FAULTS=model_provider=http_5xx, so the intake's model call fails and the case parks with
# dependency_unavailable, the one park desk's tick takes up again; the plan is removed right after the upload.
# vendor_wait: no value of A4_FAULTS can leave a vendor round open. The plan names only desk's declared dependencies
# (database, model_provider, gate, trace, the secrets), and outside the health probe only the model provider's fault
# changes behavior; desk calls no model between a vendor's reply and its next send (the reader runs after a round
# completed, a terminal state), and counterparty reads no A4_FAULTS and ends a task whose model fails as failed. The
# closest honest state on the production images is a real outage of counterparty while the vendor case is uploaded:
# desk opens the round and commits its opening message (cases.remote_tasks with no task id and no state, not
# terminal), the card fetch is refused, and the case parks with dependency_unavailable; a healthy tick takes it up and
# sends the committed message once with its stored message id (ADR 0017, item 5c). On Compose the write stops and
# starts the counterparty container; on Cloud Run it sets counterparty's ingress to internal and back to all (the M10
# lead's decision): desk has no VPC egress, so its calls to the run.app URL are refused meanwhile, and no revision is
# created.


@dataclass
class Switch:
    """A dependency failure set for the write of one probe kind and taken away right after it; apply and remove each
    give a value-free journal entry with passed."""

    kind: str
    fault: str
    apply: Callable[[], dict[str, Any]]
    remove: Callable[[], dict[str, Any]]


def fault_plan(value: str | None) -> dict[str, str] | None:
    """A4_FAULTS as desk's health endpoint shows it (fault_injection): a map of dependency to kind, or None."""
    if not value:
        return None
    pairs = (part.partition("=") for part in value.split(","))
    return {name.strip(): kind.strip() for name, _, kind in pairs}


def wait_fault(
    session: Session, expected: Mapping[str, str] | None, *, timeout: float = FAULT_WAIT_SECONDS
) -> dict[str, Any]:
    """Polls desk's /health (open without a session) until its fault_injection is the expected plan (None: none)."""
    waited = 0.0
    while True:
        try:
            answer = session.clerk.get("/health")
            body = answer.json() if answer.status == 200 else None
            seen: Any = body.get("fault_injection") if isinstance(body, Mapping) else "unread"
        except Exception as error:  # desk is starting: the connection is refused
            seen = f"unread ({type(error).__name__})"
        matched = seen == (dict(expected) if expected is not None else None)
        if matched or waited >= timeout:
            return {"fault_injection": seen, "matched": matched, "waited_seconds": waited}
        session.sleep(FAULT_POLL_SECONDS)
        waited += FAULT_POLL_SECONDS


def _relogin(session: Session) -> str | None:
    if session.relogin is None:
        return None
    try:
        session.relogin()
    except ProbeError as error:
        return str(error)
    return None


def source_commit() -> str:
    """The commit compose_up gives A4_BUILD_COMMIT: the checkout's, when the assignment tree equals it."""
    commit, _ = build_context.source_commit(build_context.ASSIGNMENT_DIR)
    return commit


def stack_environment(
    run: compose_up.Runner, base: Mapping[str, str], model_key_file: str | None, commit: str
) -> dict[str, str]:
    """The environment compose_up gives a compose command (build id, commit, image digests, key file; no A4_FAULTS),
    so that a container this module recreates shows the same build identity as one compose_up started."""
    build_id = compose_up.image_build_id(run, base)
    digests = compose_up.image_ids(run, base)
    return compose_up.up_environment(base, build_id, digests, model_key_file, commit)


def wait_container(
    run: compose_up.Runner,
    base: Mapping[str, str],
    service: str,
    *,
    timeout: float,
    sleep: Sleep,
    monotonic: Callable[[], float],
) -> str | None:
    """Docker's health status of a service's container (its state without a health check) once healthy, or at the
    end of the time."""
    deadline = monotonic() + timeout
    while True:
        status, output = run(["docker", "inspect", "--format", HEALTH_FORMAT, stackenv.container(base, service)], base)
        state = output.strip() if status == 0 else None
        if state == "healthy" or monotonic() >= deadline:
            return state
        sleep(FAULT_POLL_SECONDS)


@dataclass
class ComposeControl:
    """The commands of the write phase on this session's Compose stack: desk recreated with or without the fault plan,
    counterparty stopped and started, the tick service stopped. run takes the argv and the environment (deploy's
    compose_up.Runner); no command removes a volume."""

    run: compose_up.Runner
    base: Mapping[str, str]
    files: tuple[str, ...] = FILE_SETS["production"]
    model_key_file: str | None = None
    commit: Callable[[], str] = source_commit
    timeout: float = FAULT_WAIT_SECONDS
    sleep: Sleep = time.sleep
    monotonic: Callable[[], float] = time.monotonic

    @property
    def project(self) -> str:
        return stackenv.project(self.base)

    def status(self, argv: Sequence[str]) -> int:
        return self.run(list(argv), self.base)[0]

    def recreate_desk(self, fault: str | None, session: Session) -> dict[str, Any]:
        """desk alone recreated (--no-deps) with compose_up's environment and, for the fault, A4_FAULTS_DESK; then its
        health endpoint shows the plan (or none), and the clerk signs in again."""
        command = demo_reset.compose_argv(
            self.project, self.files, "up", "-d", "--no-deps", "--no-build", "--force-recreate", "desk"
        )
        entry: dict[str, Any] = {"command": demo_reset.shown_argv(command), "fault_plan": fault}
        try:
            env = stack_environment(self.run, self.base, self.model_key_file, self.commit())
        except (LookupError, ValueError, OSError) as error:
            return {**entry, "passed": False, "error": type(error).__name__}
        if fault:
            env[COMPOSE_FAULT_VARIABLE] = fault
        status = self.run(list(command), env)[0]
        seen = wait_fault(session, fault_plan(fault), timeout=self.timeout) if status == 0 else {}
        relogin_error = _relogin(session)
        passed = status == 0 and seen.get("matched") is True and relogin_error is None
        return {**entry, "exit_status": status, **seen, "relogin_error": relogin_error, "passed": passed}

    def counterparty(self, verb: str) -> dict[str, Any]:
        """counterparty stopped, or started again and healthy."""
        command = demo_reset.compose_argv(self.project, self.files, verb, OUTAGE_SERVICE)
        status = self.status(command)
        entry: dict[str, Any] = {"command": demo_reset.shown_argv(command), "exit_status": status}
        if verb != "start":
            return {**entry, "passed": status == 0}
        health = (
            wait_container(
                self.run, self.base, OUTAGE_SERVICE, timeout=self.timeout, sleep=self.sleep, monotonic=self.monotonic
            )
            if status == 0
            else None
        )
        return {**entry, "health": health, "passed": status == 0 and health == "healthy"}


def compose_switches(control: ComposeControl, session: Session) -> dict[str, Switch]:
    model = Switch(
        "parked_case",
        f"{FAULT_VARIABLE}={PARKED_FAULT} on desk (compose.yaml's {COMPOSE_FAULT_VARIABLE}, desk recreated alone)",
        lambda: control.recreate_desk(PARKED_FAULT, session),
        lambda: control.recreate_desk(None, session),
    )
    outage = Switch(
        A2A_KIND,
        f"{OUTAGE_SERVICE} stopped while the vendor case is uploaded (a real outage; no fault plan)",
        lambda: control.counterparty("stop"),
        lambda: control.counterparty("start"),
    )
    return {model.kind: model, outage.kind: outage}


def cloud_switches(live: Live, session: Session, *, ingress_wait: float = INGRESS_WAIT_SECONDS) -> dict[str, Switch]:
    """The write phase's switches on Cloud Run. The parked case: a desk revision with A4_FAULTS, then one without it
    (the revisions are recorded). The vendor wait: counterparty's ingress set to internal before the upload and back
    to all after it (ingress_switch)."""

    def change(argv: Argv, expected: Mapping[str, str] | None) -> dict[str, Any]:
        outcome = live.run(argv)
        revision, _ = live.value(live_redeploy.serving_revision(live.project, names.DESK))
        seen = wait_fault(session, expected) if outcome.ok else {}
        relogin_error = _relogin(session)
        passed = outcome.ok and seen.get("matched") is True and relogin_error is None
        entry = {"command": shown(argv), "exit_status": outcome.returncode, "revision": revision, **seen}
        return {**entry, "relogin_error": relogin_error, "passed": passed}

    model = Switch(
        "parked_case",
        f"{FAULT_VARIABLE}={PARKED_FAULT} on desk (a new desk revision, then one without the variable)",
        lambda: change(
            live_redeploy.new_revision(live.project, names.DESK, PARKED_FAULT, variable=FAULT_VARIABLE),
            fault_plan(PARKED_FAULT),
        ),
        lambda: change(live_redeploy.remove_marker(live.project, names.DESK, variable=FAULT_VARIABLE), None),
    )
    outage = ingress_switch(live, session.sleep, wait=ingress_wait)
    return {model.kind: model, outage.kind: outage}


def ingress_update(project: str, value: str) -> Argv:
    """Sets counterparty's ingress (a setting of the service: no new revision)."""
    if value not in (INGRESS_CLOSED, INGRESS_OPEN):
        raise ValueError("counterparty's ingress is set to internal or all")
    where = (f"--region={names.REGION}", f"--project={project}")
    return ("gcloud", "run", "services", "update", names.COUNTERPARTY, f"--ingress={value}", *where)


def counterparty_describe(project: str) -> Argv:
    """counterparty's service as JSON; only its ingress, its latest ready revision and its image digest are kept."""
    where = (f"--region={names.REGION}", f"--project={project}")
    return ("gcloud", "run", "services", "describe", names.COUNTERPARTY, *where, "--format=json")


def ingress_state(live: Live) -> dict[str, Any]:
    """counterparty's ingress annotation, latest ready revision and image digest; nothing else is kept (no project,
    URL or member)."""
    data, error = live.json(counterparty_describe(live.project))
    image = dig(data, "spec", "template", "spec", "containers", 0, "image")
    return {
        "ingress": dig(data, "metadata", "annotations", INGRESS_ANNOTATION),
        "revision": dig(data, "status", "latestReadyRevisionName"),
        "image_digest": digest_of(image),
        "read": error is None,
    }


def manual_command(argv: Argv, project: str) -> str:
    """A command to print, the project replaced by a placeholder."""
    return shown(tuple(part.replace(project, PROJECT_PLACEHOLDER) for part in argv))


def ingress_switch(live: Live, sleep: Sleep, *, wait: float = INGRESS_WAIT_SECONDS) -> Switch:
    """The vendor wait's switch on Cloud Run. apply: counterparty's state read (ingress, revision, digest), ingress
    set to internal only when it reads all, the state read again, then the propagation delay. remove (in switched's
    finally): ingress set back to all, up to INGRESS_ATTEMPTS tries, then the manual command printed; it passes when
    ingress reads all again and the revision and the image digest are those read before (T-DEP-05 needs the same
    revision). An apply that changed nothing is not undone."""
    held: dict[str, Any] = {"before": None, "touched": False}

    def apply() -> dict[str, Any]:
        before = ingress_state(live)
        held["before"] = before
        entry: dict[str, Any] = {"action": f"ingress {INGRESS_CLOSED}", "before": before}
        if before["ingress"] != INGRESS_OPEN or not before["revision"]:
            return {**entry, "passed": False, "note": f"counterparty's ingress did not read {INGRESS_OPEN}"}
        held["touched"] = True
        outcome = live.run(ingress_update(live.project, INGRESS_CLOSED))
        during = ingress_state(live)
        entry.update(exit_status=outcome.returncode, during=during)
        closed = outcome.ok and during["ingress"] == INGRESS_CLOSED
        if closed:
            sleep(wait)
        same = during["revision"] == before["revision"] and during["image_digest"] == before["image_digest"]
        return {**entry, "waited_seconds": wait if closed else 0.0, "revision_unchanged": same, "passed": closed}

    def remove() -> dict[str, Any]:
        if not held["touched"]:
            return {"action": f"ingress {INGRESS_OPEN}", "note": "ingress was not changed", "passed": True}
        command = ingress_update(live.project, INGRESS_OPEN)
        attempts: list[dict[str, Any]] = []
        for _ in range(INGRESS_ATTEMPTS):
            try:
                outcome = live.run(command)
                attempts.append({"exit_status": outcome.returncode, "passed": outcome.ok})
            except Exception as error:  # the next try still runs
                attempts.append({"passed": False, "error": type(error).__name__})
            if attempts[-1]["passed"] is True:
                break
        if attempts[-1]["passed"] is not True:
            print(
                f"probes: counterparty's ingress was not set back to {INGRESS_OPEN} after {len(attempts)} attempts;"
                f" set it by hand: {manual_command(command, live.project)}",
                file=sys.stderr,
            )
        before = held["before"] or {}
        after = ingress_state(live)
        restored = after["ingress"] == INGRESS_OPEN
        same_revision = bool(after["revision"]) and after["revision"] == before.get("revision")
        same_digest = bool(after["image_digest"]) and after["image_digest"] == before.get("image_digest")
        return {
            "action": f"ingress {INGRESS_OPEN}",
            "attempts": attempts,
            "after": after,
            "ingress_restored": restored,
            "revision_unchanged": same_revision,
            "image_digest_unchanged": same_digest,
            "passed": attempts[-1]["passed"] is True and restored and same_revision and same_digest,
        }

    return Switch(
        A2A_KIND,
        f"{names.COUNTERPARTY} ingress {INGRESS_CLOSED} while the vendor case is uploaded (a real refusal of desk's"
        " calls; no fault plan, no new revision)",
        apply,
        remove,
    )


def cloud_open_rounds(
    live: Live, clerk: Callable[[], Browser], *, sleep: Sleep = time.sleep
) -> Callable[[str], int | None]:
    """The number of a case's rounds that are not terminal on Cloud Run, read as eval_ro through db_report's probes
    mode (an execution of the migration job, evals/release/db_reads.py), which gives the case's row count of
    cases.remote_tasks, not the rows' states. A round gets a task id, and later a state, only from counterparty's
    answer, which desk records as a frame with a task on the case's frame panel; so when the panel shows no frame with
    a task, every row is a round with no task id and no state (not terminal) and the count is the row count. When the
    panel shows a task, the count is unknown (None) and the panel and the case's status judge. None when the read
    fails."""

    def count(case_id: str) -> int | None:
        try:
            if any(frame.task_id for frame in panel_frames(clerk().get(f"/cases/{case_id}/a2a").text)):
                return None
            argv = db_reads.probes_execution(live.project, [(A2A_KIND, uuid.UUID(case_id))])
            read = db_reads.run_report(live, argv, "probes", sleep=sleep)
        except Exception:  # an unknown count: the frame panel and the status still judge
            return None
        report = read.get("report")
        entries = report.get("probes") if isinstance(report, Mapping) and read.get("error") is None else None
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, Mapping) and entry.get("id") == case_id:
                for table in entry.get("tables") or []:
                    if isinstance(table, Mapping) and table.get("table") == REMOTE_TASKS:
                        rows = table.get("rows")
                        return rows if isinstance(rows, int) and not isinstance(rows, bool) else None
        return None

    return count


def switched(
    switch: Switch | None, kind: str, writer: Callable[[], dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The probe written under the switch's failure, and the switch's journal; the failure is removed on every path,
    and a removal that fails is printed."""
    if switch is None:
        return writer(), None
    journal: dict[str, Any] = {"kind": kind, "fault": switch.fault}

    def attempt(action: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        try:
            return action()
        except Exception as error:  # recorded; the removal is still tried
            return {"passed": False, "error": type(error).__name__}

    entry: dict[str, Any] = {"kind": kind, "note": "the dependency failure could not be set, so nothing was written"}
    try:
        journal["applied"] = attempt(switch.apply)
        if journal["applied"].get("passed") is True:
            entry = writer()
    finally:
        journal["removed"] = attempt(switch.remove)
        if journal["removed"].get("passed") is not True:
            print(f"probes: the failure set for {kind} was not removed: {switch.fault}", file=sys.stderr)
    return entry, journal


def compose_open_rounds(env: Mapping[str, str], *, connect: Connect | None = None) -> Callable[[str], int | None]:
    """The number of a case's rounds that are not terminal, read as eval_ro; None when the read fails."""

    def count(case_id: str) -> int | None:
        try:
            with (connect or compose_connection)(env) as connection:
                terminal = sorted(TERMINAL_STATES)
                rows = list(connection.execute(_OPEN_ROUNDS, {"case": case_id, "terminal": terminal}))
        except Exception:  # an unknown count: the frame panel and the status still judge
            return None
        return int(rows[0][0]) if rows else None

    return count


def stack_up(
    run: compose_up.Runner,
    base: Mapping[str, str],
    *,
    files: Sequence[str] = FILE_SETS["production"],
    model_key_file: str | None = None,
    tick: bool = False,
    commit: Callable[[], str] = source_commit,
) -> dict[str, Any]:
    """The stack brought up as compose_up does (image digests, build id and commit shown on the status pages), with the
    files given and, unless tick, the tick service at 0 containers, so that no tick runs between the drill's steps."""
    project = demo_reset.refuse_default_project(base)
    if project != compose_up.PROJECT:
        raise ProbeError("deploy.compose_up read another Compose project; set A4_COMPOSE_PROJECT before starting")
    env = stack_environment(run, base, model_key_file, commit())
    extra = () if tick else ("--scale", f"{TICK_SERVICE}=0")
    command = demo_reset.compose_argv(project, files, "up", "-d", "--no-build", *extra)
    status, _ = run(list(command), env)
    running = compose_up.container_images(run, base)
    matches = {
        service: running[service] == env.get(compose_up.digest_variable(service))
        for service in compose_up.DIGEST_SERVICES
    }
    return {
        "compose_files": list(files),
        "command": demo_reset.shown_argv(command),
        "exit_status": status,
        "tick": "started" if tick else "0 containers",
        "containers_run_those_images": matches,
        "passed": status == 0 and all(matches.values()),
    }


# ---------------------------------------------------------------------------------------------------------
# write


def dev_task(name: str) -> dict[str, Any]:
    """A development task (evals/tasks/dev); any other name is refused."""
    if not _TASK.fullmatch(name):
        raise ProbeError(f"{name} is not a development task id (dev-NNN)")
    return live_cases.load_task(name)


def intake(clerk: Browser, task: Mapping[str, Any], run_id: str) -> dict[str, Any]:
    """One intake upload (live_cases' fields and file); the answer's case id, status and park reason."""
    fields = live_cases.intake_fields(clerk, task, run_id)
    answer = clerk.post_upload("/intake", fields, "invoice", live_cases.invoice_bytes(task))
    body = answer.json()
    body = body if isinstance(body, Mapping) else {}
    return {
        "http_status": answer.status,
        "case_id": _uuid(body.get("case_id")) if body.get("case_id") else None,
        "status": body.get("status"),
        "park_reason": body.get("park_reason"),
    }


def _run_id(kind: str) -> str:
    return f"m10-probe-{kind.replace('_', '-')}-{uuid.uuid4().hex[:10]}"


def write_paid(session: Session, sequence: str, rounds: int, every: float) -> list[dict[str, Any]]:
    """paid_case and memory_fact: session 1 of a memory sequence driven to its payment, and the fact gate wrote."""
    if session.controller is None:
        raise ProbeError("the paid case needs the controller")
    controller = session.controller
    task = live_memory.load_session_task(sequence, 1)
    run_id = _run_id("paid_case")
    decided = request_ids(controller)
    answer = intake(session.clerk, task, run_id)
    case_id = answer["case_id"]
    entry: dict[str, Any] = {"kind": "paid_case", "task": f"{sequence} session 1", "run_id": run_id, "intake": answer}
    fact: dict[str, Any] = {"kind": "memory_fact", "task": f"{sequence} session 1", "run_id": run_id}
    if case_id is None:
        return [{**entry, "note": "the intake named no case"}, {**fact, "note": "no paid case"}]
    status = answer["status"]
    ticks: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    for number in range(max(1, rounds)):
        decisions += live_memory.work_gate(controller, decided)
        status = case_status(session.clerk, case_id)
        if status == "finalized" or number + 1 >= rounds:
            break
        ticks += [session.tick("desk"), session.tick("gate")]
        session.sleep(every)
    page = session.clerk.get(f"/cases/{case_id}")
    paid = status == "finalized" and page.status == 200 and _PAYMENT in page.text
    shown = {"status": status, "payment_shown": _PAYMENT in page.text, "decisions": len(decisions), "ticks": ticks}
    entry.update(case_id=case_id, state=shown)
    if paid:
        entry["id"] = case_id
    else:
        entry["note"] = "the case did not reach finalized with a payment"
    facts = facts_of_case(controller.get("/memory").text, case_id) if paid else []
    fact.update(case_id=case_id, state={"facts_of_case": len(facts)})
    if len(facts) == 1:
        fact["id"] = facts[0]
    else:
        fact["note"] = f"gate's memory page shows {len(facts)} trusted facts of the paid case, not 1"
    return [entry, fact]


def write_pending(session: Session, name: str, wait: float) -> dict[str, Any]:
    """pending_approval: a clean task taken to waiting_approval; the one new request, never decided."""
    if session.controller is None:
        raise ProbeError("the pending approval needs the controller")
    task = dev_task(name)
    run_id = _run_id("pending_approval")
    before = request_ids(session.controller)
    answer = intake(session.clerk, task, run_id)
    entry: dict[str, Any] = {"kind": "pending_approval", "task": name, "run_id": run_id, "intake": answer}
    case_id = answer["case_id"]
    if case_id is None:
        return {**entry, "note": "the intake named no case"}
    status, _ = live_cases.wait_for_status(
        session.clerk, case_id, frozenset({"waiting_approval"}), deadline_seconds=wait, sleep=session.sleep
    )
    new = sorted(request_ids(session.controller) - before)
    fields = live_memory.page_fields(session.controller.get(f"/requests/{new[0]}").text) if len(new) == 1 else {}
    entry.update(case_id=case_id, state={"status": status, "new_requests": len(new), "packet": fields.get("status")})
    if status == "waiting_approval" and len(new) == 1 and fields.get("status") == "pending":
        entry["id"] = new[0]
    else:
        entry["note"] = "not exactly one new pending request for a case waiting for approval"
    return entry


def write_parked(session: Session, name: str) -> dict[str, Any]:
    """parked_case: accepted only when the intake parks the case with the reason desk's tick takes up."""
    task = dev_task(name)
    run_id = _run_id("parked_case")
    answer = intake(session.clerk, task, run_id)
    entry: dict[str, Any] = {"kind": "parked_case", "task": name, "run_id": run_id, "intake": answer}
    case_id = answer["case_id"]
    if case_id is None:
        return {**entry, "note": "the intake named no case"}
    status = case_status(session.clerk, case_id)
    entry.update(case_id=case_id, state={"status": status, "park_reason": answer.get("park_reason")})
    if answer.get("status") == "parked" and answer.get("park_reason") == PICKUP_REASON and status == "parked":
        entry["id"] = case_id
    else:
        entry["note"] = (
            f"the case is not parked as {PICKUP_REASON}: only a failing model provider parks it so; write it in a run"
            " of its own while the provider is broken and take it in with --include"
        )
    return entry


def write_vendor_wait(session: Session, name: str) -> dict[str, Any]:
    """vendor_wait: a stubborn vendor's case with a round that is not terminal. Either its frame panel shows a task
    in a state that is not terminal, or (written while counterparty is unreachable) the intake parked the case with
    dependency_unavailable and eval_ro reads a round of the case with no terminal state: the round desk opened and
    whose opening message it committed before the refused send."""
    task = dev_task(name)
    run_id = _run_id(A2A_KIND)
    answer = intake(session.clerk, task, run_id)
    entry: dict[str, Any] = {"kind": A2A_KIND, "task": name, "run_id": run_id, "intake": answer}
    case_id = answer["case_id"]
    if case_id is None:
        return {**entry, "note": "the intake named no case"}
    frames = panel_frames(session.clerk.get(f"/cases/{case_id}/a2a").text)
    waiting = open_tasks(frames)
    status = case_status(session.clerk, case_id)
    parked = answer.get("status") == "parked" and answer.get("park_reason") == PICKUP_REASON and status == "parked"
    rounds = session.remote_open(case_id) if session.remote_open is not None else None
    entry.update(
        case_id=case_id,
        state={
            "status": status,
            "frames": len(frames),
            "open_tasks": len(waiting),
            "parked_for_pickup": parked,
            "open_rounds_read_as_eval_ro": rounds,
        },
    )
    if waiting and status != "finalized":
        entry.update(id=case_id, wait="a task on the frame panel in a state that is not terminal")
    elif parked and rounds:
        entry.update(id=case_id, wait="a round opened with its opening message committed and not sent; parked")
    else:
        entry["note"] = (
            "no open vendor round: a counterparty that answers within the segment closes every round; write the wait"
            " while counterparty is unreachable (the write phase's switch on Compose), with an eval_ro read of the"
            " round, and take it in with --include when it is written in a run of its own"
        )
    return entry


def show(session: Session, probe: Probe) -> tuple[str, str, int, bool]:
    """Reads one probe through its own service's page: (service label, path, HTTP status, shown)."""
    if probe.kind == "pending_approval":
        if session.controller is None:
            raise ProbeError("the pending approval is read on gate: the controller is needed")
        path = f"/requests/{probe.id}"
        page = session.controller.get(path)
        return "gate", path, page.status, live_memory.page_fields(page.text).get("status") == "pending"
    if probe.kind == "memory_fact":
        if session.controller is None:
            raise ProbeError("the memory fact is read on gate: the controller is needed")
        page = session.controller.get("/memory")
        return "gate", "/memory", page.status, f'data-fact="{probe.id}"' in page.text
    if probe.kind == "parked_case":
        page = session.clerk.get("/")
        return "desk", "/", page.status, queue_cases(page.text).get(probe.id) == "parked"
    if probe.kind == A2A_KIND:
        # A task on the frame panel; or, for a wait written while counterparty was unreachable (no frame), the case
        # parked on desk's queue with a round that eval_ro reads as not terminal.
        path = f"/cases/{probe.id}/a2a"
        page = session.clerk.get(path)
        shown = page.status == 200 and any(f.task_id for f in panel_frames(page.text))
        if not shown and page.status == 200 and session.remote_open is not None:
            parked = queue_cases(session.clerk.get("/").text).get(probe.id) == "parked"
            shown = parked and bool(session.remote_open(probe.id))
        return "desk", path, page.status, shown
    path = f"/cases/{probe.id}"
    page = session.clerk.get(path)
    return "desk", path, page.status, page.status == 200 and _PAYMENT in page.text


def included(session: Session, path: Path, kinds: Sequence[str]) -> tuple[list[dict[str, Any]], str]:
    """The probes of an earlier probe file whose kind this run does not write, each shown again on its page."""
    probes, document = load_probes(path)
    earlier = {(str(e.get("kind")), str(e.get("id"))): e for e in document["probes"] if isinstance(e, Mapping)}
    taken = []
    for probe in probes:
        if probe.kind in kinds:
            continue
        _, page, status, shown = show(session, probe)
        entry = dict(earlier.get((probe.kind, probe.id), {}))
        entry.update(kind=probe.kind, case_id=probe.case_id, included_from=path.name, shown_again=shown)
        if shown:
            entry["id"] = probe.id
        else:
            entry.pop("id", None)
            entry["note"] = f"the earlier probe is no longer shown on {page} (HTTP {status})"
        taken.append(entry)
    return taken, file_digest(path)


def write(
    session: Session,
    kinds: Sequence[str],
    *,
    a2a_claimed: bool,
    include: Path | None = None,
    sequence: str = DEFAULT_SEQUENCE,
    pending_task: str = DEFAULT_PENDING_TASK,
    parked_task: str = DEFAULT_PARKED_TASK,
    vendor_task: str = DEFAULT_VENDOR_TASK,
    partial: bool = False,
    rounds: int = DRIVE_ROUNDS,
    every: float = DRIVE_SECONDS,
    wait: float = WAIT_SECONDS,
    switches: Mapping[str, Switch] | None = None,
    ticks: Ticks | None = None,
) -> dict[str, Any]:
    """Writes the probes of the kinds asked for, in WRITE_ORDER, takes in an earlier file's others and judges the set
    against the kinds the drills need. A partial run (kinds named on the command line, such as the parked case alone)
    passes when each kind it was asked for is written; the file is complete only when it holds every needed kind.

    The write phase: when a parked case or a vendor wait is asked for and ticks are given, the ticks are paused first;
    each switch sets its dependency failure right before its kind is written and removes it right after. A vendor
    wait that is not observed while its switch is set stops the write there (said plainly, nothing retried). A run that
    passes leaves the ticks paused for the drill that follows (its first read must see the parked case and the wait as
    written; the drill resumes the ticks in a finally); a run that fails, or raises, resumes them."""
    started = iso(session.clock())
    entries: list[dict[str, Any]] = []
    faults: list[dict[str, Any]] = []
    wanted = set(kinds)
    chosen = switches or {}
    ordered = [kind for kind in WRITE_ORDER if kind in wanted]
    tick_journal: dict[str, Any] | None = None
    stopped = ""  # set when the vendor wait was not observed under its switch: nothing after it is written
    if ticks is not None and wanted & set(COMPLETING_KINDS):
        tick_journal = {"target": ticks.target, "pause": [], "resume": [], "left_paused": False}
    try:
        if tick_journal is not None and ticks is not None:
            tick_journal["pause"] = ticks.pause()
        if tick_journal is not None and not all(step.get("passed") is True for step in tick_journal["pause"]):
            entries = [
                {"kind": kind, "note": "the ticks could not be paused, so nothing was written"} for kind in ordered
            ]
        else:
            if wanted & {"paid_case", "memory_fact"}:
                entries += [e for e in write_paid(session, sequence, rounds, every) if e["kind"] in wanted]
            for kind, writer in (
                (A2A_KIND, lambda: write_vendor_wait(session, vendor_task)),
                ("parked_case", lambda: write_parked(session, parked_task)),
            ):
                if kind in wanted and not stopped:
                    entry, journal = switched(chosen.get(kind), kind, writer)
                    entries.append(entry)
                    if journal is not None:
                        faults.append(journal)
                    if kind == A2A_KIND and journal is not None and not entry.get("id"):
                        stopped = (
                            "the vendor wait was not observed while its switch was set; on Cloud Run counterparty's"
                            " ingress change may not have reached desk's calls within --ingress-wait. The write"
                            " stopped and retried nothing"
                        )
                        entry["stopped"] = stopped
                        print(f"probes: {stopped}", file=sys.stderr)
                elif kind in wanted:
                    entries.append({"kind": kind, "note": f"not written: {stopped}"})
            if "pending_approval" in wanted:
                if stopped:
                    entries.append({"kind": "pending_approval", "note": f"not written: {stopped}"})
                else:
                    entries.append(write_pending(session, pending_task, wait))
        include_digest = None
        if include is not None:
            taken, include_digest = included(session, include, kinds)
            entries += taken
    except BaseException:
        if tick_journal is not None and ticks is not None:
            ticks.resume()
        raise
    required = (*BASE_KINDS, A2A_KIND) if a2a_claimed else BASE_KINDS
    written = [entry for entry in entries if entry.get("id")]
    have = {str(entry["kind"]) for entry in written}
    missing = [kind for kind in required if kind not in have]
    asked_and_failed = [entry["kind"] for entry in entries if not entry.get("id")]
    removed = all(journal.get("removed", {}).get("passed") is True for journal in faults)
    passed = not asked_and_failed and (partial or not missing) and removed
    if tick_journal is not None and ticks is not None:
        if passed:
            tick_journal.update(left_paused=True, resume_by_hand=list(ticks.resume_lines))
            print(
                "probes: the ticks stay paused for the drill, which resumes them; to resume them by hand: "
                + "; ".join(ticks.resume_lines),
                file=sys.stderr,
            )
        else:
            tick_journal["resume"] = ticks.resume()
    return {
        "schema": FILE_SCHEMA,
        "checks": ["T-DEP-05", "T-DEP-06", "T-DEP-07"],
        "target": session.target,
        "a2a_claimed": a2a_claimed,
        "kinds_asked": ordered,
        "included_from": {"name": include.name, "sha256": include_digest} if include is not None else None,
        "started_utc": started,
        "finished_utc": iso(session.clock()),
        "probes": [dict(entry) for entry in written],
        "arguments": [f"{entry['kind']}:{entry['id']}" for entry in written],
        "not_written": [entry for entry in entries if not entry.get("id")],
        "faults": faults,
        "faults_removed": removed,
        "ticks": tick_journal,
        "missing_kinds": missing,
        "complete": not missing,
        "partial": partial,
        "passed": passed,
    }


# ---------------------------------------------------------------------------------------------------------
# Reads: the content hashes (Compose), the read-back and the completion


def compose_connection(env: Mapping[str, str]) -> AbstractContextManager[Any]:
    """A read-only connection as eval_ro to the stack's published evaluation port (evals/oracles/export.py)."""
    if not os.environ.get("PGPASSWORD") and not env.get("PGPASSWORD"):
        raise ProbeError("PGPASSWORD must hold eval_ro's password (deploy/compose/local-secrets/db_eval_ro_password)")
    from evals.oracles import export

    connection: AbstractContextManager[Any] = export.connect(
        f"host=127.0.0.1 port={stackenv.eval_db_port(env)} dbname={COMPOSE_DATABASE}"
    )
    return connection


def hashes(connection: Any, probes: Sequence[Probe]) -> list[dict[str, str]]:
    """The content hash of each probe record (db_report.probe_entry); a record that is not found is an error."""
    found = []
    for probe in probes:
        entry = db_report.probe_entry(connection, probe.kind, uuid.UUID(probe.id))
        if entry.get("found") is not True:
            raise ProbeError(f"the probe record {probe.kind}/{probe.id} is not found")
        found.append({"kind": probe.kind, "probe": probe.id, "sha256": str(entry["sha256"])})
    return found


def read_probes(env: Mapping[str, str], *, connect: Connect = compose_connection) -> list[dict[str, str]]:
    """restart_drill's probe reader on Compose: kind, probe and sha256 of every record of the probe file."""
    probes, _ = load_probes(probe_file_path(env))
    with connect(env) as connection:
        return hashes(connection, probes)


def read_back(session: Session, probes: Sequence[Probe], *, tick: bool = True) -> dict[str, Any]:
    """Each probe read through its own service's page, then desk's tick once (the desk-to-counterparty request)."""
    reads = []
    for probe in probes:
        moment = session.clock()
        label, path, status, shown = show(session, probe)
        reads.append(
            {
                "kind": probe.kind,
                "probe": probe.id,
                "service": session.service_names[label],
                "time": iso(moment),
                "path": path,
                "http_status": status,
                "shown": shown,
            }
        )
    traffic = None
    if tick:
        moment = session.clock()
        traffic = {"time": iso(moment), **session.tick("desk")}
    waits = [probe for probe in probes if probe.kind == A2A_KIND]
    counterparty = (traffic or {}).get("items", {}).get("vendor_round", 0) if traffic else 0
    return {
        "schema": READ_BACK_SCHEMA,
        "checks": ["T-DEP-05", "T-DEP-07"],
        "target": session.target,
        "reads": reads,
        "desk_tick": traffic,
        "counterparty_requests": {
            "vendor_rounds_advanced": counterparty,
            "note": None if waits else "no vendor wait among the probes: desk's tick has no open round to advance",
        },
        "passed": bool(reads) and all(read["shown"] for read in reads),
    }


def _case_of(probe: Probe) -> str | None:
    return probe.id if probe.kind in ("paid_case", "parked_case", A2A_KIND) else probe.case_id


def measure_completion(
    session: Session, probes: Sequence[Probe], *, rounds: int = COMPLETION_ROUNDS, every: float = COMPLETION_SECONDS
) -> dict[str, Any]:
    """Ticks desk until every parked case and wait is completed (or the rounds end); the resends of every probe case.

    The definitions, after the ticks were resumed:
    - a parked case is completed when it has left parked status for waiting_approval or finalized (the end of a pickup
      in deploy/drills.py);
    - a vendor wait is completed when its case is waiting_approval or finalized and no round of it is left that is not
      terminal: none on its frame panel and, where eval_ro reads them, none in cases.remote_tasks (Compose: a count of
      the rounds that are not terminal; Cloud Run: cloud_open_rounds, read only while the panel shows no task);
    - resends is the number of SendMessage frames whose message id an earlier SendMessage of the same case carried
      (ADR 0017, item 5c: a recovery reads an open task by GetTask, and a message committed but never sent is sent once
      with its stored id), over the frame panels of every probe case. A probe case passes with 0."""
    waiting = [probe for probe in probes if probe.kind in COMPLETING_KINDS]
    ticks: list[dict[str, Any]] = []
    states: dict[tuple[str, str], dict[str, Any]] = {}
    for number in range(max(0, rounds) + 1):
        statuses = queue_cases(session.clerk.get("/").text)
        for probe in waiting:
            status = statuses.get(probe.id)
            wait = probe.kind == A2A_KIND
            left = open_tasks(panel_frames(session.clerk.get(f"/cases/{probe.id}/a2a").text)) if wait else []
            # the stored rounds are read only when the status and the panel would call the wait completed (on Cloud
            # Run each read is an execution of the migration job)
            settled = wait and status in COMPLETED_STATUSES and not left
            stored = session.remote_open(probe.id) if settled and session.remote_open is not None else None
            states[(probe.kind, probe.id)] = {
                "status": status,
                "open_tasks": len(left),
                "open_rounds_read_as_eval_ro": stored,
                "completed": status in COMPLETED_STATUSES and not left and not stored,
            }
        if all(state["completed"] for state in states.values()) or number >= rounds:
            break
        ticks.append(session.tick("desk"))
        session.sleep(every)
    cases = sorted({case for case in (_case_of(probe) for probe in probes) if case})
    sends = again = 0
    for case in cases:
        count, repeated = resends(panel_frames(session.clerk.get(f"/cases/{case}/a2a").text))
        sends, again = sends + count, again + repeated
    rows = [{"kind": probe.kind, "probe": probe.id, **states[(probe.kind, probe.id)]} for probe in waiting]
    return {
        "schema": COMPLETION_SCHEMA,
        "checks": ["T-DEP-05", "T-DEP-06", "T-DEP-07"],
        "target": session.target,
        "cases": rows,
        "resends": again,
        "send_frames": sends,
        "probe_cases_read": len(cases),
        "ticks": ticks,
        "passed": bool(rows) and all(row["completed"] for row in rows) and again == 0,
    }


def completion(
    env: Mapping[str, str], *, opener: Callable[[Mapping[str, str]], Opened] | None = None
) -> dict[str, Any]:
    """restart_drill's completion reader on Compose: the clerk's pages, desk's tick through the edge secret and the
    eval_ro count of the waits' rounds that are not terminal."""
    probes, _ = load_probes(probe_file_path(env))

    def default(environment: Mapping[str, str]) -> Opened:
        return open_compose(environment, controller=False, remote_open=compose_open_rounds(environment))

    opened = (opener or default)(env)
    rounds = int(env.get("A4_PROBE_COMPLETION_ROUNDS", "") or COMPLETION_ROUNDS)
    return measure_completion(opened.session, probes, rounds=rounds)


# ---------------------------------------------------------------------------------------------------------
# Command line


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m evals.release.probes", description=__doc__.splitlines()[0])
    modes = parser.add_subparsers(dest="mode", required=True)
    write_mode = modes.add_parser("write", help="write one probe record of each kind")
    back = modes.add_parser("read-back", help="read every probe through its service's page (T-DEP-05, T-DEP-07)")
    done = modes.add_parser("completion", help="parked and waiting cases complete, and the resends")
    for sub in (write_mode, back, done):
        sub.add_argument("--target", choices=TARGETS, required=True)
        sub.add_argument("--project", help="id of the Assignment 4 project, for --target cloud (never stored)")
        sub.add_argument("--out", type=Path, required=True, help="a new JSON file")
        sub.add_argument("--clerk-user", default="", help="else A4_HARNESS_CLERK")
        sub.add_argument("--controller-user", default="", help="else A4_HARNESS_CONTROLLER")
    write_mode.add_argument("--a2a-claimed", action="store_true", help="A2A is claimed: the vendor wait is required")
    write_mode.add_argument("--kind", action="append", choices=KINDS, help="the kinds to write (default: all needed)")
    write_mode.add_argument("--include", type=Path, help="an earlier probe file whose other kinds are taken in")
    write_mode.add_argument("--paid-sequence", default=DEFAULT_SEQUENCE)
    write_mode.add_argument("--pending-task", default=DEFAULT_PENDING_TASK)
    write_mode.add_argument("--parked-task", default=DEFAULT_PARKED_TASK)
    write_mode.add_argument("--vendor-task", default=DEFAULT_VENDOR_TASK)
    write_mode.add_argument(
        "--images", choices=tuple(FILE_SETS), default="production", help="the Compose files of the stack (Compose)"
    )
    write_mode.add_argument(
        "--manual", action="store_true", help="set no dependency failure and pause no tick (done by hand instead)"
    )
    write_mode.add_argument(
        "--ingress-wait",
        type=float,
        default=INGRESS_WAIT_SECONDS,
        help="seconds between counterparty's ingress set to internal and the vendor upload (Cloud Run)",
    )
    for sub in (back, done):
        sub.add_argument("--probes", type=Path, required=True, help="the probe file of write")
    back.add_argument("--no-tick", action="store_true", help="do not call desk's tick after the reads")
    done.add_argument("--rounds", type=int, default=COMPLETION_ROUNDS)
    done.add_argument("--every-seconds", type=float, default=COMPLETION_SECONDS)
    up = modes.add_parser("stack-up", help="bring the Compose stack up as compose_up does, the tick at 0 containers")
    up.add_argument("--images", choices=tuple(FILE_SETS), default="production")
    up.add_argument("--model-key-file", help="the host path of the model key file (A4_MODEL_KEY_FILE_HOST)")
    up.add_argument("--tick", action="store_true", help="start the tick service too")
    return parser


def open_target(arguments: argparse.Namespace, env: Mapping[str, str], **injected: Any) -> Opened:
    users = {"clerk": arguments.clerk_user or None, "controller": arguments.controller_user or None}
    controller = arguments.mode == "write" or arguments.mode == "read-back"
    if arguments.target == "cloud":
        if not arguments.project:
            raise ProbeError("--target cloud needs --project")
        return open_cloud(arguments.project, env, users=users, controller=controller, **injected)
    if arguments.mode in ("write", "completion"):
        injected.setdefault("remote_open", compose_open_rounds(env))
    return open_compose(env, users=users, controller=controller, **injected)


def write_controls(
    arguments: argparse.Namespace,
    environment: Mapping[str, str],
    opened: Opened,
    compose_runner: compose_up.Runner | None = None,
) -> tuple[dict[str, Switch], Ticks | None]:
    """The switches and the ticks of the write phase on the target; none with --manual."""
    if arguments.manual:
        return {}, None
    session = opened.session
    if arguments.target == "cloud":
        if opened.live is None:
            raise ProbeError("the Cloud Run session holds no gcloud runner")
        wait = max(0.0, float(arguments.ingress_wait))
        return cloud_switches(opened.live, session, ingress_wait=wait), cloud_ticks(opened.live)
    control = ComposeControl(
        compose_runner or compose_up.subprocess_runner, environment, FILE_SETS[arguments.images], sleep=session.sleep
    )
    return compose_switches(control, session), compose_ticks(control.status, control.project, control.files)


def stack_up_main(arguments: argparse.Namespace, environment: Mapping[str, str], run: compose_up.Runner) -> int:
    try:
        summary = stack_up(
            run,
            environment,
            files=FILE_SETS[arguments.images],
            model_key_file=arguments.model_key_file,
            tick=arguments.tick,
        )
    except (ProbeError, demo_reset.ResetError, LookupError, ValueError, OSError) as error:
        print(f"probes: {error}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if summary["passed"] else 1


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None, **injected: Any) -> int:
    arguments = _parser().parse_args(argv)
    environment = dict(os.environ if env is None else env)
    compose_runner: compose_up.Runner | None = injected.pop("compose_runner", None)
    if arguments.mode == "stack-up":
        return stack_up_main(arguments, environment, compose_runner or compose_up.subprocess_runner)
    if arguments.out.exists():
        print(f"probes: {arguments.out.name} exists; the output is a new file", file=sys.stderr)
        return 2
    try:
        probes: list[Probe] = []
        if arguments.mode != "write":
            probes, _ = load_probes(arguments.probes)
        if arguments.mode == "write":
            if arguments.include is not None:
                load_probes(arguments.include)
            for name in (arguments.pending_task, arguments.parked_task, arguments.vendor_task):
                dev_task(name)
            live_memory.load_session_task(arguments.paid_sequence, 1)
        opened = open_target(arguments, environment, **injected)
        switches: dict[str, Switch] = {}
        ticks: Ticks | None = None
        if arguments.mode == "write":
            switches, ticks = write_controls(arguments, environment, opened, compose_runner)
    except (ProbeError, ValueError, OSError) as error:
        print(f"probes: {error}", file=sys.stderr)
        return 2
    session = opened.session
    if arguments.mode == "write":
        default = (*BASE_KINDS, A2A_KIND) if arguments.a2a_claimed else BASE_KINDS
        record = write(
            session,
            arguments.kind or default,
            a2a_claimed=arguments.a2a_claimed,
            include=arguments.include,
            sequence=arguments.paid_sequence,
            pending_task=arguments.pending_task,
            parked_task=arguments.parked_task,
            vendor_task=arguments.vendor_task,
            partial=bool(arguments.kind),
            switches=switches,
            ticks=ticks,
        )
    elif arguments.mode == "read-back":
        record = read_back(session, probes, tick=not arguments.no_tick)
        record["probe_file_sha256"] = file_digest(arguments.probes)
    else:
        record = measure_completion(session, probes, rounds=arguments.rounds, every=arguments.every_seconds)
        record["probe_file_sha256"] = file_digest(arguments.probes)
    try:
        records.write_record(arguments.out, opened.scrubbed(record), opened.redactor)
    except (OSError, records.CredentialShapeError) as error:
        print(f"probes: the output could not be written: {type(error).__name__}", file=sys.stderr)
        return 1
    print(json.dumps({"schema": record["schema"], "passed": record["passed"]}))
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
