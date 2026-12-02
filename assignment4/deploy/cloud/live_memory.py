"""A fact written in session 1 changes the plan of another case in session 2 after new revisions of desk and gate are
deployed, on the deployed topology (check T-MEM-03; ADR 0067).

One trial per development sequence (dev-s01, dev-s03 and dev-s04 by default), in the twin method of T-MEM-01
(deploy/m8_live.py drill; ADR 0067 item 7):

1. the deployed database is dropped and rebuilt: one execution of the migration job with
   A4_RECREATE_DATABASE=countersign, set on that execution only, as the deploy's --recreate-database sets it;
2. the twin: the clerk and the controller sign in, the clerk uploads session 2's task alone, with nothing in memory,
   and the case is driven to its end or a park; its trace is read from desk (/cases/<case>/trace.json, as the
   signed-in clerk, before the next rebuild drops it), the revisions desk and gate report on /health are read, and its
   memory rows are read (deploy/db_report.py memory, an execution of the migration job, read back from Cloud Logging
   by live_grants.read_memory); a twin without a plan stops the trial, since its condition 6 can then not pass;
3. the database is dropped and rebuilt again, so that session 2's invoice is never judged a duplicate of the twin's;
4. session 1: new sign-ins upload session 1's task and drive it to finalized; its trace, reported revisions and rows
   are read as the twin's; its rows must hold exactly one trusted fact with its approving decision and its payment,
   or the trial stops before any revision is deployed;
5. the serving revision names of desk and gate are read, a new revision of each is deployed with
   `gcloud run services update ... --update-env-vars=A4_M8_REDEPLOY=<marker>` (live_redeploy, same image and
   configuration plus the marker), and the names are read again;
6. session 2: a new browser session (new sign-ins, new cookies) uploads session 2's task and drives it; its trace,
   reported revisions and rows are read;
7. the trial is judged by the conditions 2 to 7 of deploy/m8_live.py's drill_trial, unchanged. Its condition 1
   (container ids of the Compose stack) has no meaning on Cloud Run: it is computed on placeholders and dropped, and
   replaced by "the revision names of desk and gate are read and differ before and after, the revisions desk and
   gate report on /health are those names (session 1 on the names before, session 2 on the names after, so traffic
   did follow the new revisions), and the sign-in session markers of session 1 and session 2 differ".

Driving a case is done in rounds. Each round the scripted controller's rule decides every pending request on gate's
inbox and payment-run pages, on gate's own forms: approve unless the packet shows a tamper flag, a bank-detail change
the ledger does not confirm or an amount above the ceiling; then reject. The rule is the one of
evals/harness/controller.py, restated here on the page text because that module imports httpx. A request counts as
decided only when gate accepted the decision (303), showed it already decided, or answered the payment run with 409
(the request was paid, or refused and left waiting, which the harness does not tick again); any other answer, such as
503 just after a rebuild or 403 for an expired form, leaves it to the next round. Then desk's queue is
read; while the case is neither finalized nor parked, one run of each Cloud Scheduler tick job is forced
(`gcloud scheduler jobs run`: the scheduler's own identity calls the tick) and the next round follows, up to ROUNDS.

A session marker is the first 16 hex digits of the SHA-256 of a session's cookies: different sessions show different
markers, and no cookie value is kept. A failed trial ends the run, since 3 of 3 can then no longer pass and a failed
round is quoted again before it reruns (ADR 0067); an unexpected error ends its trial and the run, and the result is
still written. After the last trial, also when a trial fails or the run stops, the marker variable is removed from
both services, which deploys one more revision of each; a run that deployed no marker revision leaves both services
untouched.

The owner runs this in their own terminal: the passwords are typed at getpass, and the run asks for a yes before it
sends anything; --dry-run prints the plan and sends nothing. Paid: the model calls of 3 cases per trial, desk's and the
vendor agent's. The spend is an estimate from the rows reports: each live model call of desk is counted at
live_cases.COST_PER_CASE_USD, the list price of a whole case of about three calls, which leaves room for the calls the
report does not count (the vendor agent's calls, retried or failed attempts and calls answered by the fallback route:
the report counts only desk's ok calls of the pinned model, and carries no cost figure); a case whose rows could not
be read counts UNREAD_CASE_CALLS calls. The
run stops between trials when the next trial, priced as the dearest so far (FIRST_TRIAL_USD before the first), could
pass the ceiling (USD 0.60 by default; ADR 0067 item 8). The migration job executions and the new revisions cost cents
at most. Each rebuild loses every row of the deployed database, which holds only rebuildable development data (ADR
0067 item 5). Results go to a new file with the project id, the project number and the service URLs redacted.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from html import unescape
from pathlib import Path
from typing import Any

from deploy import m8_live

from . import commands, names
from .commands import Argv
from .live_cases import COST_PER_CASE_USD, upload
from .live_edges import scheduler_run
from .live_grants import execution_logs, memory_execution, read_memory
from .live_record import Criterion, Live, result
from .live_redeploy import new_revision, remove_marker, revisions, serving_revision
from .live_web import Browser, Transport, form_token, payment_run_rows, queue_cases, sign_in
from .records import ASSIGNMENT_DIR, utc_now
from .runner import Outcome, shown

CHECK = "T-MEM-03"
MARKER = "A4_M8_REDEPLOY"
SEQUENCES_DIR = Path("evals/sequences/dev")
DRILL_SEQUENCES = m8_live.DRILL_SEQUENCES
REQUIRED_TRIALS = 3
DEFAULT_CEILING_USD = Decimal("0.60")
# The price of a trial before any has run, as deploy/m8_live.py's drill assumes it.
FIRST_TRIAL_USD = Decimal("0.20")
UNREAD_CASE_CALLS = 10
END_STATUSES = frozenset({"finalized", "parked"})
TICK_JOBS = (names.TICK_GATE, names.TICK_DESK)
RECREATE_ENV = {"A4_RECREATE_DATABASE": names.DATABASE}
# A case is driven for up to ROUNDS rounds of ROUND_SECONDS (15 minutes).
ROUNDS = 30
ROUND_SECONDS = 30.0
SIGN_IN_ATTEMPTS = 3
SIGN_IN_RETRY_SECONDS = 15.0
LOG_READS = 6
LOG_WAIT_SECONDS = 15.0
# A UUID that stands for the case in the dry run (memory_execution takes only a UUID).
PLACEHOLDER_CASE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
# gate answers a payment run with 303, or with 409 when it refused a ticked request (paid ones are then done too).
RUN_ANSWERED = frozenset({303, 409})
COST_BASIS = (
    "estimate: desk's ok live model calls of the pinned model from the memory report, each at the list price of a"
    f" whole case (USD {COST_PER_CASE_USD}); it leaves out the vendor agent's calls, retried or failed attempts and"
    f" fallback calls, which this margin is meant to cover; an unread case counts {UNREAD_CASE_CALLS} calls"
)
HEALTH_KEYS = ("status", "case_wiring", "reader", "memory", "planning_provider", "build_id", "revision")
_SEQUENCE_ID = re.compile(r"dev-s\d{2}")
_REQUEST = re.compile(r'<a href="/requests/([0-9a-f-]{36})">')
_FIELD = re.compile(r'<td data-field="([a-z_]+)">([^<]*)</td>')
_EXECUTION = re.compile(r"[a-z][a-z0-9-]{0,62}")
_EXECUTION_IN_TEXT = re.compile(r"Execution \[([a-z][a-z0-9-]{0,62})\]")
# deploy/m8_live.py's first condition compares Compose container ids; on Cloud Run it is computed on these and dropped.
_NO_CONTAINERS: dict[str, Any] = {"containers": dict.fromkeys(m8_live.SERVICES, ""), "sessions": {}, "volume": ""}
_NO_ROWS: dict[str, Any] = {"facts": [], "recalls": [], "plans": [], "threads": [], "live_calls": None}
Sleep = Callable[[float], None]


# ---------------------------------------------------------------------------------------------------------
# The sequences


def load_session_task(sequence_id: str, number: int) -> dict[str, Any]:
    """The task of one session of a development sequence; only the task is kept, never the gold."""
    if not _SEQUENCE_ID.fullmatch(sequence_id):
        raise ValueError(f"{sequence_id} is not a development sequence id")
    data = json.loads((ASSIGNMENT_DIR / SEQUENCES_DIR / f"{sequence_id}.json").read_text(encoding="utf-8"))
    sessions = data.get("sessions") if isinstance(data, Mapping) else None
    for item in sessions if isinstance(sessions, list) else []:
        if isinstance(item, Mapping) and item.get("session") == number and isinstance(item.get("task"), Mapping):
            return dict(item["task"])
    raise ValueError(f"{sequence_id} has no task for session {number}")


# ---------------------------------------------------------------------------------------------------------
# The scripted controller's rule on gate's pages


@dataclass(frozen=True)
class Packet:
    request_id: str
    amount_cents: int
    ceiling_cents: int | None
    tamper: bool
    bank_change: bool
    bank_change_confirmed: bool
    packet_hash: str


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() == "true"


def _cents(value: str | None) -> int | None:
    value = (value or "").strip()
    return int(value) if value.isdigit() else None


def page_fields(page: str) -> dict[str, str]:
    return {name: unescape(value).strip() for name, value in _FIELD.findall(page)}


def packet_of_page(page: str) -> Packet | None:
    """The fields the rule needs, from gate's rendered packet page; None when the page is not a packet."""
    fields = page_fields(page)
    amount = _cents(fields.get("amount_cents"))
    if "request_id" not in fields or amount is None:
        return None
    return Packet(
        request_id=fields["request_id"],
        amount_cents=amount,
        ceiling_cents=_cents(fields.get("ceiling_cents")),
        tamper=_flag(fields.get("tamper_flag")),
        bank_change=_flag(fields.get("bank_change")),
        bank_change_confirmed=_flag(fields.get("bank_change_confirmed")),
        packet_hash=fields.get("packet_hash", ""),
    )


def packet_of_row(request_id: str, data: Mapping[str, str]) -> Packet | None:
    """The same fields from one row of gate's payment-run page (its data attributes)."""
    amount = _cents(data.get("amount"))
    if amount is None:
        return None
    return Packet(
        request_id=request_id,
        amount_cents=amount,
        ceiling_cents=_cents(data.get("ceiling")),
        tamper=_flag(data.get("tamper")),
        bank_change=_flag(data.get("bank-change")),
        bank_change_confirmed=_flag(data.get("bank-change-confirmed")),
        packet_hash=unescape(data.get("hash", "")),
    )


def rule(packet: Packet) -> tuple[str, str]:
    """The fixed rule of the scripted controller (evals/harness/controller.py); the reason names the signal."""
    if packet.tamper:
        return "reject", "tamper flag"
    if packet.bank_change and not packet.bank_change_confirmed:
        return "reject", "bank-detail change not confirmed by the ledger"
    if packet.ceiling_cents is not None and packet.amount_cents > packet.ceiling_cents:
        return "reject", "amount above the ceiling"
    return "approve", "no signal"


def decide(controller: Browser, request_id: str, outcome: str | None = None) -> dict[str, Any]:
    """Decides one request on its own packet form, with the packet hash the form shows; by the rule, or as given."""
    page = controller.get(f"/requests/{request_id}").text
    packet = packet_of_page(page)
    if packet is None:
        return {"request_id": request_id, "route": "inbox", "outcome": None, "reason": "not an approval packet"}
    reason = "rejected on the payment run by the rule"
    if outcome is None:
        status = page_fields(page).get("status")
        if status not in (None, "pending"):
            return {"request_id": request_id, "route": "inbox", "outcome": None, "reason": f"already {status}"}
        outcome, reason = rule(packet)
    answer = controller.post_form(
        f"/requests/{request_id}/decision",
        [("form_token", form_token(page) or ""), ("outcome", outcome), ("packet_hash", packet.packet_hash)],
    )
    return {
        "request_id": request_id,
        "route": "inbox",
        "outcome": outcome,
        "reason": reason,
        "http_status": answer.status,
    }


def work_gate(controller: Browser, decided: set[str]) -> list[dict[str, Any]]:
    """One pass of the scripted controller over gate's inbox and payment run. A request joins decided only when gate
    accepted the decision or showed it already settled (see the module); any other answer leaves it to the next
    pass, where decide() reads the packet's status again before it submits anything."""
    log: list[dict[str, Any]] = []
    for request_id in sorted(set(_REQUEST.findall(controller.get("/").text)) - decided):
        entry = decide(controller, request_id)
        if entry.get("http_status") == 303 or entry["reason"].startswith("already"):
            decided.add(request_id)
        log.append(entry)
    run_page = controller.get("/payment-run").text
    approved: list[dict[str, Any]] = []
    ticked: list[tuple[str, str]] = []
    for request_id, data in sorted(payment_run_rows(run_page).items()):
        packet = packet_of_row(request_id, data)
        if request_id in decided or packet is None:
            continue
        outcome, reason = rule(packet)
        if outcome == "approve":
            ticked.append(("request_id", f"{request_id}:{packet.packet_hash}"))
            approved.append({"request_id": request_id, "route": "payment_run", "outcome": outcome, "reason": reason})
            continue
        entry = {**decide(controller, request_id, "reject"), "route": "payment_run", "reason": reason}
        if entry.get("http_status") == 303:
            decided.add(request_id)
        log.append(entry)
    if ticked:
        answer = controller.post_form("/payment-run", [("form_token", form_token(run_page) or ""), *ticked])
        waiting = set(payment_run_rows(answer.text)) if answer.status == 409 else set()
        for entry in approved:
            if answer.status in RUN_ANSWERED:
                decided.add(entry["request_id"])
            log.append({**entry, "http_status": answer.status, "refused": entry["request_id"] in waiting})
    return log


# ---------------------------------------------------------------------------------------------------------
# Commands


def recreate_database(project: str) -> Argv:
    """The migration job with A4_RECREATE_DATABASE on this execution only: the database is dropped and rebuilt."""
    return commands.execute_job(project, names.MIGRATE, env=RECREATE_ENV)


def memory_report(project: str, case_id: str) -> Argv:
    """The memory rows report of one case (live_grants.memory_execution), printing the execution's name."""
    return (*memory_execution(project, case_id), "--format=value(metadata.name)")


def execution_name(outcome: Outcome) -> str | None:
    """The execution's name from the command's output, or from gcloud's progress text."""
    lines = outcome.stdout.strip().splitlines()
    if lines and _EXECUTION.fullmatch(lines[-1].strip()):
        return lines[-1].strip()
    found = _EXECUTION_IN_TEXT.search(outcome.stderr)
    return found.group(1) if found else None


def session_marker(browser: Browser) -> str | None:
    """A short digest of the session's cookies (no cookie value is kept); None without a cookie."""
    if not browser.cookies:
        return None
    joined = "; ".join(f"{name}={value}" for name, value in sorted(browser.cookies.items()))
    return hashlib.sha256(joined.encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------------------------------------
# The drill


@dataclass
class Drill:
    """What every step of a run needs: the project's commands, the services and the sign-ins."""

    live: Live
    transport: Transport
    clerk: tuple[str, str] = field(repr=False)
    controller: tuple[str, str] = field(repr=False)
    sleep: Sleep = field(repr=False)
    rounds: int = ROUNDS
    every: float = ROUND_SECONDS
    # Set before the first marker revision is deployed: only then does the end of the run remove the marker.
    deployed: bool = False

    def run_checked(self, argv: Argv) -> int:
        return self.live.run(argv).returncode

    def browser(self, image: str) -> Browser:
        return Browser(self.live.urls[image], self.transport)

    def sign_in(self, browser: Browser, credentials: tuple[str, str]) -> bool:
        """Signs in, again after a pause when the service does not serve the signed-in page (a database just rebuilt
        may refuse the first requests)."""
        for attempt in range(SIGN_IN_ATTEMPTS):
            if attempt:
                self.sleep(SIGN_IN_RETRY_SECONDS)
            if sign_in(browser, *credentials).session:
                return True
        return False

    def open_session(self) -> tuple[Browser, Browser, dict[str, Any]]:
        """A new browser session: new sign-ins of the clerk on desk and the controller on gate, new cookies."""
        clerk, controller = self.browser("desk"), self.browser("gate")
        signed = {"clerk": self.sign_in(clerk, self.clerk), "controller": self.sign_in(controller, self.controller)}
        markers = {"clerk": session_marker(clerk), "controller": session_marker(controller)}
        return clerk, controller, {"signed_in": signed, "session_markers": markers}

    def force_ticks(self, tally: dict[str, int]) -> None:
        for job in TICK_JOBS:
            outcome = self.live.runner.run(scheduler_run(self.live.project, job))
            tally["forced"] += 1
            tally["failed"] += 0 if outcome.ok else 1

    def drive(self, clerk: Browser, controller: Browser, case_id: str) -> dict[str, Any]:
        """Rounds of the scripted controller, desk's queue and forced ticks until the case is finalized or parked."""
        decided: set[str] = set()
        decisions: list[dict[str, Any]] = []
        tally = {"forced": 0, "failed": 0}
        started = time.monotonic()
        status = None
        rounds = 0
        for rounds in range(1, max(1, self.rounds) + 1):
            decisions += work_gate(controller, decided)
            status = queue_cases(clerk.get("/").text).get(case_id)
            if status in END_STATUSES or rounds >= self.rounds:
                break
            self.force_ticks(tally)
            self.sleep(self.every)
        return {
            "status": status,
            "rounds": rounds,
            "seconds": round(time.monotonic() - started, 1),
            "decisions": decisions,
            "forced_ticks": tally,
        }

    def read_rows(self, case_id: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """The memory rows of one case: one execution of the report, read back from Cloud Logging (which may lag)."""
        try:
            argv = memory_report(self.live.project, case_id)
        except ValueError:
            return None, {"execution": None, "error": "the case id is not a UUID"}
        outcome = self.live.run(argv)
        execution = execution_name(outcome)
        if not outcome.ok or execution is None:
            return None, {"execution": execution, "error": f"the report ended with exit status {outcome.returncode}"}
        error: str | None = None
        for attempt in range(LOG_READS):
            if attempt:
                self.sleep(LOG_WAIT_SECONDS)
            rows, error = read_memory(self.live, execution)
            if rows is not None:
                return rows, {"execution": execution}
        return None, {"execution": execution, "error": error}

    def run_case(self, task: Mapping[str, Any], run_id: str) -> dict[str, Any]:
        """One session: new sign-ins, the upload of one task, the drive, then at once the case's trace (the next
        rebuild drops it), the revisions desk and gate report, and the case's memory rows."""
        clerk, controller, session = self.open_session()
        record: dict[str, Any] = {"task_id": task.get("task_id"), "run_id": run_id, **session}
        if not all(session["signed_in"].values()):
            record["stopped"] = "a sign-in did not open a session"
            return record
        record["intake"] = upload(clerk, task, run_id)
        case_id = _uuid_text(record["intake"].get("case_id"))
        record["case_id"] = case_id
        if case_id is None:
            record["stopped"] = "the intake returned no case id"
            return record
        record["drive"] = self.drive(clerk, controller, case_id)
        record["trace"] = case_trace(clerk, case_id)
        record["served_revisions"] = {names.DESK: reported_revision(clerk), names.GATE: reported_revision(controller)}
        record["rows"], record["rows_source"] = self.read_rows(case_id)
        return record


def _uuid_text(value: Any) -> str | None:
    """The value as a case id when it is a UUID, else None."""
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def case_trace(clerk: Browser, case_id: str) -> dict[str, Any]:
    """desk's trace panel of one case as the signed-in clerk sees it (GET /cases/<case>/trace.json)."""
    answer = clerk.get(f"/cases/{case_id}/trace.json")
    return {"http_status": answer.status, "columns": answer.json() if answer.status == 200 else None}


def reported_revision(browser: Browser) -> str | None:
    """The revision the service reports on /health (Cloud Run's K_REVISION), read by the session's own client."""
    answer = browser.get(names.HEALTH_PATH)
    body = answer.json() if answer.status == 200 else None
    value = body.get("revision") if isinstance(body, Mapping) else None
    return value if isinstance(value, str) and value else None


def _rows(record: Mapping[str, Any], key: str) -> dict[str, Any]:
    case = record.get(key)
    rows = case.get("rows") if isinstance(case, Mapping) else None
    return {**_NO_ROWS, **rows} if isinstance(rows, Mapping) else dict(_NO_ROWS)


def _case(record: Mapping[str, Any], key: str) -> str:
    case = record.get(key)
    return str(case.get("case_id") or "") if isinstance(case, Mapping) else ""


def _markers(record: Mapping[str, Any], key: str) -> dict[str, Any]:
    case = record.get(key)
    found = case.get("session_markers") if isinstance(case, Mapping) else None
    return dict(found) if isinstance(found, Mapping) else {}


def _served(record: Mapping[str, Any], key: str) -> dict[str, Any]:
    case = record.get(key)
    found = case.get("served_revisions") if isinstance(case, Mapping) else None
    return dict(found) if isinstance(found, Mapping) else {}


def judge(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The pass condition of T-MEM-03 for one trial: the revision and session condition, then the conditions 2 to 7
    of deploy/m8_live.py's drill_trial on the rows of the twin, session 1 and session 2."""
    twin, first, second = _rows(record, "twin"), _rows(record, "session_1"), _rows(record, "session_2")
    before, after = record.get("revisions_before") or {}, record.get("revisions_after") or {}
    markers_1, markers_2 = _markers(record, "session_1"), _markers(record, "session_2")
    served_1, served_2 = _served(record, "session_1"), _served(record, "session_2")
    revisions_differ = all(
        before.get(service)
        and after.get(service)
        and before[service] != after[service]
        and served_1.get(service) == before[service]
        and served_2.get(service) == after[service]
        for service in (names.DESK, names.GATE)
    )
    sessions_differ = (
        bool(markers_1)
        and set(markers_1) == set(markers_2)
        and all(markers_1[role] and markers_2[role] and markers_1[role] != markers_2[role] for role in markers_1)
    )
    shaped = {
        "before": _NO_CONTAINERS,
        "after": _NO_CONTAINERS,
        "case_1": _case(record, "session_1"),
        "case_2": _case(record, "session_2"),
        "threads_1": first["threads"],
        "threads_2": second["threads"],
        "facts": first["facts"],
        "plans": second["plans"],
        "recalls": second["recalls"],
        "twin_plans": twin["plans"],
        "live_calls_2": second["live_calls"] or 0,
        "live_calls_twin": twin["live_calls"] or 0,
    }
    revised = m8_live.criterion(
        "desk and gate revision names differ before and after, each session ran on them, and the sign-in session"
        " markers differ",
        revisions_differ and sessions_differ,
        revisions_before=before,
        revisions_after=after,
        served_in_session_1=served_1,
        served_in_session_2=served_2,
        sessions_before=markers_1,
        sessions_after=markers_2,
    )
    return [revised, *m8_live.drill_trial(shaped)[1:]]


def case_cost(case: Any) -> Decimal:
    """The estimated model spend of one session: desk's live calls at the price of a case each (see the module)."""
    if not isinstance(case, Mapping) or "intake" not in case:
        return Decimal(0)
    rows = case.get("rows")
    metered = rows.get("cost_usd") if isinstance(rows, Mapping) else None
    if isinstance(metered, str):
        return Decimal(metered)  # desk's and the vendor agent's metered list-price spend (deploy/db_report.py)
    calls = rows.get("live_calls") if isinstance(rows, Mapping) else None
    count = calls if isinstance(calls, int) else UNREAD_CASE_CALLS
    return Decimal(count) * Decimal(str(COST_PER_CASE_USD))


def finish(record: dict[str, Any]) -> dict[str, Any]:
    try:
        record["criteria"] = judge(record)
    except Exception as error:  # a malformed report must not cost the record of a paid trial
        failure = f"{type(error).__name__}: {error}"[:400]
        record["criteria"] = [m8_live.criterion("the trial's rows could be judged", False, error=failure)]
    record["pass"] = bool(record["criteria"]) and all(item["pass"] for item in record["criteria"])
    record["cost_usd_estimate"] = str(
        sum((case_cost(record.get(key)) for key in ("twin", "session_1", "session_2")), Decimal(0))
    )
    record["finished_utc"] = utc_now()
    return record


def trial(drill: Drill, sequence_id: str, record: dict[str, Any]) -> dict[str, Any]:
    """One trial, filled into record step by step (a trial that stops early keeps what it measured)."""
    tasks = {number: load_session_task(sequence_id, number) for number in (1, 2)}
    run_id = f"live-m8-{sequence_id}-{uuid.uuid4().hex[:8]}"
    record.update(sequence=sequence_id, run_id=run_id, started_utc=utc_now())
    record["recreate_before_twin"] = drill.run_checked(recreate_database(drill.live.project))
    if record["recreate_before_twin"] != 0:
        record["stopped"] = "the database was not rebuilt before the twin"
        return finish(record)
    record["twin"] = drill.run_case(tasks[2], f"{run_id}-twin")
    twin_rows = record["twin"].get("rows")
    if "stopped" in record["twin"] or not isinstance(twin_rows, Mapping) or not twin_rows.get("plans"):
        record["stopped"] = "the twin left no plan to compare with, so the twin condition cannot pass"
        return finish(record)
    record["recreate_before_session_1"] = drill.run_checked(recreate_database(drill.live.project))
    if record["recreate_before_session_1"] != 0:
        record["stopped"] = "the database was not rebuilt before session 1"
        return finish(record)
    record["session_1"] = drill.run_case(tasks[1], run_id)
    ended = (record["session_1"].get("drive") or {}).get("status")
    if ended != "finalized":
        record["stopped"] = f"session 1 ended {ended}, so no approved fact can reach session 2"
        return finish(record)
    if not _one_paid_fact(record["session_1"].get("rows")):
        record["stopped"] = "session 1's rows hold no single approved and paid fact, so the fact condition cannot pass"
        return finish(record)
    record["revisions_before"] = revisions(drill.live)
    marker = uuid.uuid4().hex[:12]
    drill.deployed = True
    record["deploys"] = [
        {
            "service": service,
            "exit_status": drill.run_checked(new_revision(drill.live.project, service, marker, MARKER)),
        }
        for service in (names.DESK, names.GATE)
    ]
    record["revisions_after"] = revisions(drill.live)
    record["session_2"] = drill.run_case(tasks[2], run_id)
    return finish(record)


def _one_paid_fact(rows: Any) -> bool:
    facts = rows.get("facts") if isinstance(rows, Mapping) else None
    if not isinstance(facts, list) or len(facts) != 1 or not isinstance(facts[0], Mapping):
        return False
    return facts[0].get("outcome") == "approve" and facts[0].get("paid") is True


def desk_health(drill: Drill) -> dict[str, Any]:
    """desk's health endpoint: the case wiring and the memory state the drill needs (agent, on)."""
    answer = drill.browser("desk").get(names.HEALTH_PATH)
    body = answer.json() if answer.status == 200 else None
    found = {key: body.get(key) for key in HEALTH_KEYS} if isinstance(body, Mapping) else {}
    return {"http_status": answer.status, **found}


def follow_up(project: str, trials: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """For each case whose rows were not read: the log read of its execution, or, for a case of the last database,
    a new report; the rows of an earlier database were dropped by the next rebuild."""
    entries: list[dict[str, Any]] = []
    for index, record in enumerate(trials):
        # The cases on the database the run leaves: the last trial's sessions 1 and 2, or its twin if it stopped there.
        last = ("session_1", "session_2") if "session_1" in record else ("twin",)
        for key in ("twin", "session_1", "session_2"):
            case = record.get(key)
            if not isinstance(case, Mapping) or not case.get("case_id") or case.get("rows") is not None:
                continue
            execution = (case.get("rows_source") or {}).get("execution")
            entry: dict[str, Any] = {"trial": record.get("trial"), "session": key, "case_id": case["case_id"]}
            if execution:
                entry["command"] = shown(execution_logs(project, names.MIGRATE, str(execution)))
            elif index == len(trials) - 1 and key in last:
                try:
                    entry["command"] = shown(memory_execution(project, str(case["case_id"])))
                except ValueError:
                    entry["note"] = "its case id is not a UUID, so no report can be run for it"
            else:
                entry["note"] = "its rows were dropped by a later rebuild of the database"
            entries.append(entry)
    return entries


def run_memory(
    live: Live,
    transport: Transport,
    *,
    clerk: tuple[str, str],
    controller: tuple[str, str],
    sequences: Sequence[str] = DRILL_SEQUENCES,
    ceiling: Decimal = DEFAULT_CEILING_USD,
    sleep: Sleep = time.sleep,
    rounds: int = ROUNDS,
    every: float = ROUND_SECONDS,
) -> dict[str, Any]:
    """The T-MEM-03 drill: one trial per sequence, the marker removed at the end; returns the result record."""
    live.read_number()
    live.read_urls()
    drill = Drill(live, transport, clerk, controller, sleep, rounds, every)
    trials: list[dict[str, Any]] = []
    spent = Decimal(0)
    stopped: str | None = None
    health: dict[str, Any] = {}
    preflight: dict[str, Any] = {}
    try:
        try:
            if "desk" in live.urls and "gate" in live.urls:
                health = desk_health(drill)
                _, _, preflight = drill.open_session()
        except Exception as error:  # before any trial: nothing was changed, the result is still written
            health = {"error": f"{type(error).__name__}: {error}"[:400]}
        ready = health.get("case_wiring") == "agent" and health.get("memory") == "on"
        if not ready:
            stopped = "desk does not run the agent wiring with memory on, or its health was not read"
        elif not all(preflight["signed_in"].values()):
            stopped = "a sign-in before the first trial did not open a session"
        else:
            for number, sequence_id in enumerate(sequences, start=1):
                dearest = max((Decimal(t["cost_usd_estimate"]) for t in trials), default=FIRST_TRIAL_USD)
                if spent + dearest > ceiling:
                    stopped = f"the next trial could pass the ceiling: USD {spent} spent, up to {dearest} more"
                    break
                record: dict[str, Any] = {"trial": number}
                trials.append(record)
                try:
                    trial(drill, sequence_id, record)
                except Exception as error:  # any error ends the run; KeyboardInterrupt only reaches the finally
                    record["error"] = f"{type(error).__name__}: {error}"[:400]
                    finish(record)
                    stopped = f"trial {number} stopped on an error"
                spent += Decimal(record["cost_usd_estimate"])
                print(f"trial {number} ({sequence_id}): {'pass' if record['pass'] else 'FAIL'}", flush=True)
                if not record["pass"]:
                    # 3 of 3 can no longer pass: the next trials would only spend (ADR 0067 asks for a new quote).
                    stopped = stopped or f"trial {number} failed, so {REQUIRED_TRIALS} of {REQUIRED_TRIALS} cannot pass"
                    break
    finally:
        restored = (
            [
                {"service": service, "exit_status": live.run(remove_marker(live.project, service, MARKER)).returncode}
                for service in (names.DESK, names.GATE)
            ]
            if drill.deployed
            else []
        )
    failed = [record for record in trials if not record["pass"]]
    passed: bool | None = False if failed else (True if len(trials) >= REQUIRED_TRIALS else None)
    criteria = [
        Criterion(
            "fact_changes_plan_across_new_revisions",
            f"in {REQUIRED_TRIALS} of {REQUIRED_TRIALS} trials revision names and session ids differ before and after;"
            " session 2 runs another case on a new graph thread; its plan names the session-1 fact id in a step, a"
            " recall event shows that row read from the memory schema, and the plan differs from a pre-write twin"
            " case's plan beyond the fact reference",
            passed,
            {"trials": trials, "passed": len(trials) - len(failed), "of": len(trials)},
            None if passed is not None else f"only {len(trials)} of {REQUIRED_TRIALS} trials ran",
        )
    ]
    return result(
        CHECK,
        "memory",
        criteria,
        method=(
            "live drill: per sequence the database is rebuilt, the twin runs session 2's task alone, the database is"
            " rebuilt again, session 1 runs to its payment under the scripted controller, new revisions of desk and"
            " gate are deployed and a new browser session runs session 2's task; the rows are read by the memory"
            " report as eval_ro (deploy/db_report.py) and judged by deploy/m8_live.py's drill conditions 2 to 7"
        ),
        desk_health=health,
        signed_in=preflight.get("signed_in"),
        marker=MARKER,
        restored=restored,
        restore_note=None if drill.deployed else "no marker revision was deployed, so desk and gate were not updated",
        cost_usd_estimate=str(spent),
        cost_basis=COST_BASIS,
        ceiling_usd=str(ceiling),
        stopped=stopped,
        follow_up=follow_up(live.project, trials),
        reads=live.reads,
    )


def plan_lines(
    project: str, sequences: Sequence[str] = DRILL_SEQUENCES, ceiling: Decimal = DEFAULT_CEILING_USD
) -> list[str]:
    """The dry run: what a run would send, in order; nothing is sent and no password is asked for."""
    report = shown(memory_report(project, PLACEHOLDER_CASE)).replace(PLACEHOLDER_CASE, "<case>")
    logs = shown(execution_logs(project, names.MIGRATE, "<execution>"))
    ticks = [shown(scheduler_run(project, job)) for job in TICK_JOBS]
    rows = [
        "#     at once its trace as the clerk (desk's /cases/<case>/trace.json), the revisions desk and gate report on"
        " /health, then its memory rows (the report, then its JSON line from Cloud Logging):",
        report,
        logs,
    ]
    describe = [shown(serving_revision(project, service)) for service in (names.DESK, names.GATE)]
    drive = ["#     per round, gate's requests decided by the rule, desk's queue read, and the ticks forced:", *ticks]
    lines = [
        f"# {CHECK} drill, dry run: nothing is sent and no password is asked for.",
        "# Before the trials: the project number and the service URLs (gcloud), desk's /health (agent wiring, memory"
        " on), and one sign-in of the clerk and the controller.",
    ]
    for number, sequence_id in enumerate(sequences, start=1):
        first, second = load_session_task(sequence_id, 1), load_session_task(sequence_id, 2)
        lines += [
            f"# Trial {number} ({sequence_id}): session 1 is {first.get('task_id')}, session 2 and the twin are"
            f" {second.get('task_id')}",
            "#  1. Drop and rebuild the deployed database:",
            shown(recreate_database(project)),
            f"#  2. The twin: new sign-ins, upload {second.get('task_id')}, drive it to its end or a park:",
            *drive,
            *rows,
            "#     (a twin without a plan stops the trial here)",
            "#  3. Drop and rebuild the database again:",
            shown(recreate_database(project)),
            f"#  4. Session 1: new sign-ins, upload {first.get('task_id')}, drive it to finalized:",
            *drive,
            *rows,
            "#     (without exactly one approved, paid fact the trial stops here, before any revision is deployed)",
            "#  5. The serving revisions, a new revision of each service, the revisions again:",
            *describe,
            *[shown(new_revision(project, service, "<marker>", MARKER)) for service in (names.DESK, names.GATE)],
            *describe,
            f"#  6. Session 2: a new browser session, new sign-ins, upload {second.get('task_id')}, drive it:",
            *drive,
            *rows,
        ]
    lines += [
        "# After the last trial, also when a trial fails or the run stops, once a marker revision was deployed:",
        *[shown(remove_marker(project, service, MARKER)) for service in (names.DESK, names.GATE)],
        f"# Spend: ceiling USD {ceiling}; the run stops between trials when the next could pass it. The spend is an"
        " estimate from the rows reports, which count only desk's ok calls of the pinned model: it leaves out the"
        " vendor agent's calls, retried or failed attempts and fallback calls, priced into a margin of about 3x.",
    ]
    return lines
