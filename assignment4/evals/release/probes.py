"""The probe writer and reader of the M10 state drills: probe records written through the services, read back after a
restart, a redeploy or an idle scale-in, and the completion of the cases that wait (checks T-DEP-05, T-DEP-06,
T-DEP-07).

    python -m evals.release.probes write --target compose|cloud [--project ID] --out FILE [--a2a-claimed]
        [--kind KIND]... [--include FILE] [--paid-sequence dev-s01] [--pending-task dev-048]
        [--parked-task dev-053] [--vendor-task dev-115] [--clerk-user NAME] [--controller-user NAME]
    python -m evals.release.probes read-back --target compose|cloud [--project ID] --probes FILE --out FILE [--no-tick]
    python -m evals.release.probes completion --target compose|cloud [--project ID] --probes FILE --out FILE
        [--rounds 10] [--every-seconds 30]

The three drills share one pass condition: every probe record (paid case, pending approval, parked case, memory fact
and, while A2A is claimed, a vendor-task wait) reads back with an identical content hash, n of n; parked and waiting
cases then complete, 0 resends. The kinds are those of deploy/db_report.py PROBE_TABLES (paid_case,
pending_approval, parked_case, memory_fact, vendor_wait), which also names the rows each kind covers; the content hash
of a record is db_report.probe_entry's, on Compose and on Cloud Run alike.

write drives the services over HTTP only, as the clerk on desk and the controller on gate, with the stdlib client of
deploy/cloud/live_web.py (sign-in through the rendered form, the intake upload of deploy/cloud/live_cases.py, the
scripted controller of deploy/cloud/live_memory.py, the desk and gate ticks), from development tasks only:
- paid_case and memory_fact: session 1 of a development memory sequence (default dev-s01), driven by the scripted
  controller (live_memory.work_gate, which skips every request that existed before the upload) and ticks until desk's
  queue shows it finalized and its case page shows a payment; the memory fact is the trusted row gate wrote in the
  decision's transaction, found on gate's /memory page by its case;
- pending_approval: a clean development task (default dev-048, a payment-run invoice) taken to waiting_approval; its
  request is the one request id that appeared on gate's inbox and payment-run pages since the upload, and it is never
  decided; it is written last, so that the controller's passes for the paid case cannot decide it;
- parked_case: a case parked with the reason dependency_unavailable, the one park that desk's tick takes up again
  (pickup of desk's tick; deploy/drills.py pickup_failures). The intake answer names the park; the writer accepts the
  upload of --parked-task only when that answer says parked/dependency_unavailable, which happens only while desk's
  model provider fails. A healthy stack therefore parks nothing: the other kinds are written first (a partial run with
  --kind), then the parked case in a run of its own while the provider is broken (on Compose as deploy/drills.py
  breaks it), with --kind parked_case and --include of the first file. It comes last because any tick after it, with
  the provider back, completes it (as it does any wait): no tick may run between the write and the drill's first read;
- vendor_wait (with --a2a-claimed): a case of the stubborn persona (default dev-115, deploy/m7_checks.py
  STUBBORN_TASK) whose frame panel (/cases/<case>/a2a) shows a task in a state that is not terminal, so that desk's
  tick advances it by GetTask; this traffic is also the desk-to-counterparty traffic the drills need. A counterparty
  that answers within the segment closes every round, so on a healthy stack the wait is reached only with the
  kill-point wiring of T-A2A-08 (deploy/m7_drills.py), in a run of its own after the paid case (whose drive
  ticks desk and would advance it), chained with --include like the parked case.
A kind that was asked for and not reached is listed as missing with what was seen, and the run fails. The probe file
(schema a4-probe-file/1) lists each probe (kind, id, case, task, run id, what showed it) and the arguments KIND:UUID
that db_reads, db_report and the Cloud Run drills take as --probe.

read_probes(env) and completion(env) are the interface of evals/release/restart_drill.py --probe-module
evals.release.probes on Compose: env names the Compose project (A4_COMPOSE_PROJECT and the port variables of
deploy/stackenv.py) and the probe file (A4_PROBE_FILE). read_probes reads every probe record as eval_ro on the stack's
published evaluation port, with evals/oracles/export.py's read-only connection (the password from PGPASSWORD, as the
harness gives it) and db_report.probe_entry; a record that is not found is an error. completion signs in as the clerk
(A4_HARNESS_CLERK and A4_HARNESS_CLERK_PASSWORD) and works as the completion command below, with desk's tick called
through the tick edge secret of deploy/compose/local-secrets.

read-back (T-DEP-05, T-DEP-07) reads each probe through its own service's page after the instance switch, so that the
request log shows which instance or revision served it: the paid case's page on desk (a payment shown), the pending
request's packet on gate (status pending), desk's queue (the parked case shown parked), gate's /memory page (the fact
shown) and the wait's frame panel on desk (a frame with a task id). Each read gives kind, probe, service (the Cloud Run
service name, or the Compose service), the UTC time it was sent and whether the page showed the record, the shape
redeploy_drill.read_back_criterion and scale_in_drill.read_back_criterion parse. Then desk's tick is called once
(unless --no-tick): it advances the open vendor round by GetTask, the desk-to-counterparty request of the read-back.

completion calls desk's tick and reads desk's queue each round, up to --rounds, until every parked case and every
wait is completed: its status is waiting_approval or finalized (the end of a pickup in deploy/drills.py) and, for a
wait, no task of its frame panel is left in a state that is not terminal. resends counts the SendMessage frames whose
message id an earlier SendMessage of the same probe case already carried (ADR 0017, item 5c: after a restart desk
recovers an open task by GetTask and sends nothing again), read from the frame panels of every probe case. The file
has cases (kind, probe, completed) and resends, the shape restart_drill, redeploy_drill.completion_criterion and the
scale-in drill read.

On Cloud Run the URLs come from `gcloud run services describe` (deploy/cloud/live_record.Live), the ticks carry an
identity token of the scheduler account for the service's audience (impersonation, as live_cases calls desk's tick),
and the passwords are typed at getpass unless the environment holds them; nothing secret is written. Outputs are new
files, the project id, the project number and the service URLs redacted. This module imports no src/ module. None of
the live parts has run yet: the tests drive fake services only. Exit status: 0 pass, 1 fail, 2 bad input.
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

from deploy import db_report, local_secrets, stackenv  # noqa: E402
from deploy import tick as tick_driver  # noqa: E402
from deploy.cloud import live_cases, live_memory, names, records  # noqa: E402
from deploy.cloud.live_record import Live, iso  # noqa: E402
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
from deploy.cloud.runner import SubprocessRunner  # noqa: E402
from evals.release import demo_reset  # noqa: E402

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
    session.sleep, session.clock = sleep, clock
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
    redactor = records.project_redactor(project, session_live.number, session_live.urls)
    return Opened(session, redactor, held)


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
    """vendor_wait: a stubborn vendor's case whose frame panel shows a task in a state that is not terminal."""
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
    entry.update(case_id=case_id, state={"status": status, "frames": len(frames), "open_tasks": len(waiting)})
    if waiting and status != "finalized":
        entry["id"] = case_id
    else:
        entry["note"] = (
            "no open vendor task: a counterparty that answers within the segment closes every round; write the wait"
            " with the kill-point wiring of T-A2A-08 and take it in with --include"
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
        path = f"/cases/{probe.id}/a2a"
        page = session.clerk.get(path)
        return "desk", path, page.status, page.status == 200 and any(f.task_id for f in panel_frames(page.text))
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
) -> dict[str, Any]:
    """Writes the probes of the kinds asked for, in WRITE_ORDER, takes in an earlier file's others and judges the set
    against the kinds the drills need. A partial run (kinds named on the command line, such as the parked case alone)
    passes when each kind it was asked for is written; the file is complete only when it holds every needed kind."""
    started = iso(session.clock())
    entries: list[dict[str, Any]] = []
    wanted = set(kinds)
    if wanted & {"paid_case", "memory_fact"}:
        entries += [e for e in write_paid(session, sequence, rounds, every) if e["kind"] in wanted]
    if A2A_KIND in wanted:
        entries.append(write_vendor_wait(session, vendor_task))
    if "parked_case" in wanted:
        entries.append(write_parked(session, parked_task))
    if "pending_approval" in wanted:
        entries.append(write_pending(session, pending_task, wait))
    include_digest = None
    if include is not None:
        taken, include_digest = included(session, include, kinds)
        entries += taken
    required = (*BASE_KINDS, A2A_KIND) if a2a_claimed else BASE_KINDS
    written = [entry for entry in entries if entry.get("id")]
    have = {str(entry["kind"]) for entry in written}
    missing = [kind for kind in required if kind not in have]
    asked_and_failed = [entry["kind"] for entry in entries if not entry.get("id")]
    return {
        "schema": FILE_SCHEMA,
        "checks": ["T-DEP-05", "T-DEP-06", "T-DEP-07"],
        "target": session.target,
        "a2a_claimed": a2a_claimed,
        "kinds_asked": [kind for kind in WRITE_ORDER if kind in wanted],
        "included_from": {"name": include.name, "sha256": include_digest} if include is not None else None,
        "started_utc": started,
        "finished_utc": iso(session.clock()),
        "probes": [dict(entry) for entry in written],
        "arguments": [f"{entry['kind']}:{entry['id']}" for entry in written],
        "not_written": [entry for entry in entries if not entry.get("id")],
        "missing_kinds": missing,
        "complete": not missing,
        "partial": partial,
        "passed": not asked_and_failed and (partial or not missing),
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
    """Ticks desk until every parked case and wait is completed (or the rounds end); the resends of every probe case."""
    waiting = [probe for probe in probes if probe.kind in COMPLETING_KINDS]
    ticks: list[dict[str, Any]] = []
    states: dict[tuple[str, str], dict[str, Any]] = {}
    for number in range(max(0, rounds) + 1):
        statuses = queue_cases(session.clerk.get("/").text)
        for probe in waiting:
            status = statuses.get(probe.id)
            left = (
                open_tasks(panel_frames(session.clerk.get(f"/cases/{probe.id}/a2a").text))
                if probe.kind == A2A_KIND
                else []
            )
            states[(probe.kind, probe.id)] = {
                "status": status,
                "open_tasks": len(left),
                "completed": status in COMPLETED_STATUSES and not left,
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
    """restart_drill's completion reader on Compose: the clerk's pages and desk's tick through the edge secret."""
    probes, _ = load_probes(probe_file_path(env))
    opened = (opener or (lambda environment: open_compose(environment, controller=False)))(env)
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
    for sub in (back, done):
        sub.add_argument("--probes", type=Path, required=True, help="the probe file of write")
    back.add_argument("--no-tick", action="store_true", help="do not call desk's tick after the reads")
    done.add_argument("--rounds", type=int, default=COMPLETION_ROUNDS)
    done.add_argument("--every-seconds", type=float, default=COMPLETION_SECONDS)
    return parser


def open_target(arguments: argparse.Namespace, env: Mapping[str, str], **injected: Any) -> Opened:
    users = {"clerk": arguments.clerk_user or None, "controller": arguments.controller_user or None}
    controller = arguments.mode == "write" or arguments.mode == "read-back"
    if arguments.target == "cloud":
        if not arguments.project:
            raise ProbeError("--target cloud needs --project")
        return open_cloud(arguments.project, env, users=users, controller=controller, **injected)
    return open_compose(env, users=users, controller=controller, **injected)


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None, **injected: Any) -> int:
    arguments = _parser().parse_args(argv)
    environment = dict(os.environ if env is None else env)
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
