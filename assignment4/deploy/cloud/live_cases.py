"""Cases on the deployed topology: one clean invoice end to end (check T-GATE-33) and the thin-slice gate A-9
(check T-DEP-03). Both call the real model through desk's reader, so both are paid runs that only the
owner starts, with the clerk's (and for e2e the controller's) password typed at getpass.

e2e. The build identifier first: GET /health on desk, gate and counterparty (counterparty admits only
an identity token, here the caller's own from `gcloud auth print-identity-token`), each compared with
the serving revision (latestReadyRevisionName), the image digest that revision runs and the build
tag of that digest in the repository. Then the clerk signs in, the footer of the clerk page is
read, the invoice of one task (default dev-013, a clean invoice on the payment-run route) is
uploaded through intake, the controller signs in, the footer of the controller page is read, the
one request that appeared on the payment-run page since the upload is ticked and the form is
submitted, and desk's queue is polled until the case is finalized. The page shows no payment row,
so the count of payment rows for the case comes from the rows report (deploy/db_report.py rows, an
execution of the migration job, judged by the `rows` subcommand); the e2e result names the command.
The footer and the health endpoints show the build identifier (a content digest of the staged
images), the commit the deploy read from Git (A4_BUILD_COMMIT; ADR 0057, item 5), the revision and
the image digest prefix; each is compared with what the serving revision runs.

a9. 20 timed segments: 20 tasks uploaded one by one, each intake request timed from the client;
each must end (201) under desk's request timeout, which is read from the service and recorded. Then
the kills, by one of two modes:

- replace (the default; the owner's choice of 2026-11-25): each attempt creates a new desk revision,
  moves the traffic to it and keeps the old revision behind a tag URL (deploy/cloud/live_kill.py);
  the clerk signs in at that tag URL with the password already typed, the upload starts there in a
  background thread with a long client time limit, and after --kill-after seconds (default 4, at
  most half the median timed segment, at least 1) the old revision is deleted, which ends its
  instance and the segment it runs. Without --kill-after the next attempt's limit moves 1 second
  later after a kill that came before the case opened and 1 second earlier after one that came
  after the segment ended, within those bounds. Latest routing and the marker variable are restored
  in a finally, also when the run stops early.
- disconnect: the upload goes to desk's URL with a client time limit of --kill-after seconds
  (default half the median timed segment, at least 1), at which the client closes the connection.
  On Cloud Run the server finishes the segment anyway, which the owner's first run showed.

desk's queue, read right after each kill, shows what it left: no new case (the kill came before the
case opened), a case already in an end state (finished before the kill) or a case still open. A
case still open counts as orphaned only if it does not leave open before the first scheduler tick
after its kill: it is read again 20 seconds after the kill (longer than what is left of a
segment), and a case that left open by then ended by its own segment (a drained request) and does
not count. Attempts go on, up to --max-kill-attempts, until 5 cases are open. Then the tick: --tick
wait waits for Cloud Scheduler's next tick after the last kill (every 5 minutes; polled every 5
seconds within a minute of it, every 15 otherwise); --tick call calls desk's tick once with an
identity token of the scheduler account (impersonation) and keeps its answer. The scheduler's tick
requests in desk's request log (time and status) are read for the window, and a logged tick takes
the place of the computed five-minute boundary. The criterion passes when at least 5 cases were
orphaned and each orphan left open only at or after the first tick after its kill and reached the
end status of the same task in an unkilled run, from --reference (a harness result; the default is
the Compose baseline run, which used the layout reader where the deployed desk uses the model
reader: a difference in the read shows as a different end state).
"""

from __future__ import annotations

import json
import statistics
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import names
from .commands import SERVICE_SPECS
from .live_grants import read_execution, rows_execution
from .live_inventory import images_listing, services_listing
from .live_kill import Replacer
from .live_record import Criterion, Live, dig, digest_of, iso, items, parse_time, result
from .live_web import (
    Browser,
    KilledError,
    Transport,
    footer,
    form_token,
    identity_token,
    payment_run_rows,
    queue_cases,
    sign_in,
)
from .records import ASSIGNMENT_DIR
from .runner import shown

E2E = "T-GATE-33"
A9 = "T-DEP-03"
TASKS_DIR = Path("evals/tasks/dev")
# Clean invoices on the payment-run route that the Compose baseline run settled (planning/evidence/
# m3-t-eval-01-baseline-compose-20261125.json): one per e2e run, since a paid invoice is a duplicate later.
E2E_TASKS = ("dev-013", "dev-048", "dev-053", "dev-061", "dev-100")
DEFAULT_REFERENCE = Path("planning/evidence/m3-t-eval-01-baseline-compose-20261125.json")
END_STATES = frozenset({"waiting_approval", "parked", "finalized", "waiting_vendor"})
# About 3 model calls per case with the agent wiring (reader, planner, clause reader): the A-7 pilot
# measured USD 0.00184 per case; rounded up.
COST_PER_CASE_USD = 0.003
TICK_MINUTES = 5
# A client limit below this would end the request before desk opens the case (the read alone takes longer).
MIN_KILL_AFTER_SECONDS = 1.0
Sleep = Callable[[float], None]
Clock = Callable[[], datetime]


def now_utc() -> datetime:
    return datetime.now(UTC)


def task_paths(names_: Sequence[str]) -> list[Path]:
    return [ASSIGNMENT_DIR / TASKS_DIR / f"{name}.json" for name in names_]


def default_a9_tasks(count: int) -> list[str]:
    """The development tasks in order, without the clean invoices kept for e2e runs."""
    found = sorted(path.stem for path in (ASSIGNMENT_DIR / TASKS_DIR).glob("dev-*.json"))
    return [name for name in found if name not in E2E_TASKS][:count]


def load_task(name: str) -> dict[str, Any]:
    task = json.loads((ASSIGNMENT_DIR / TASKS_DIR / f"{name}.json").read_text(encoding="utf-8"))
    if not isinstance(task, dict):
        raise ValueError(f"{name} is not a task")
    return task


def upload_fields(task: Mapping[str, Any], run_id: str) -> dict[str, str]:
    """The intake form's text fields of a task; the cover note only when the task carries one (the sequence tasks of
    T-MEM-03 do, as the harness sends it)."""
    fields = {"clerk_instruction": str(task.get("clerk_instruction", "")), "run_id": run_id}
    if task.get("cover_note"):
        fields["cover_note"] = str(task["cover_note"])
    upload = task.get("upload")
    if isinstance(upload, Mapping):
        fields.update({str(key): str(value) for key, value in upload.items()})
    return fields


def invoice_bytes(task: Mapping[str, Any]) -> bytes:
    return (ASSIGNMENT_DIR / str(dig(task, "invoice_file", "path"))).read_bytes()


def intake_fields(clerk: Browser, task: Mapping[str, Any], run_id: str) -> dict[str, str]:
    """The intake form's fields with the form token of the clerk's queue page (desk refuses an intake without it)."""
    return {**upload_fields(task, run_id), "form_token": form_token(clerk.get("/").text) or ""}


def upload(clerk: Browser, task: Mapping[str, Any], run_id: str, *, timeout: float | None = None) -> dict[str, Any]:
    """One intake request; the answer's case id and status, its HTTP status and the client seconds of the
    intake request alone."""
    return post_intake(clerk, task, intake_fields(clerk, task, run_id), timeout)


def post_intake(
    clerk: Browser, task: Mapping[str, Any], fields: Mapping[str, str], timeout: float | None
) -> dict[str, Any]:
    started = time.monotonic()
    answer = clerk.post_upload("/intake", fields, "invoice", invoice_bytes(task), timeout=timeout)
    body = answer.json()
    return {
        "task_id": task.get("task_id"),
        "http_status": answer.status,
        "case_id": body.get("case_id") if isinstance(body, Mapping) else None,
        "status": body.get("status") if isinstance(body, Mapping) else None,
        "client_seconds": round(time.monotonic() - started, 3),
    }


BUILD_KEYS = ("build_id", "commit", "revision", "image_digest_prefix")


def _env_value(env: Any, name: str) -> str | None:
    """A plain variable of a container's env list (a commit id; never a secret reference)."""
    for entry in items(env):
        if isinstance(entry, Mapping) and entry.get("name") == name and isinstance(entry.get("value"), str):
            return str(entry["value"])
    return None


# The containers' plain variables, read only to find A4_BUILD_COMMIT; nothing else of them is kept.
ENV_FORMAT = "json(metadata.name,spec.template.spec.containers[].env)"


def commit_listing(project: str) -> tuple[str, ...]:
    return (
        "gcloud",
        "run",
        "services",
        "list",
        f"--region={names.REGION}",
        f"--project={project}",
        f"--format={ENV_FORMAT}",
    )


def deployed_builds(live: Live) -> dict[str, dict[str, Any]]:
    """Per service: the serving revision, the digest it runs, the build tag of that digest and the timeout."""
    services, _ = live.json(services_listing(live.project))
    images, _ = live.json(images_listing(live.project))
    environments, _ = live.json(commit_listing(live.project))
    commits = {
        str(dig(item, "metadata", "name") or ""): _env_value(
            dig(item, "spec", "template", "spec", "containers", 0, "env"), "A4_BUILD_COMMIT"
        )
        for item in items(environments)
    }
    tags = {str(item.get("version")): [str(tag) for tag in item.get("tags") or []] for item in items(images)}
    builds: dict[str, dict[str, Any]] = {}
    for item in items(services):
        name = str(dig(item, "metadata", "name") or "")
        digest = digest_of(dig(item, "spec", "template", "spec", "containers", 0, "image"))
        build_tags = [tag for tag in tags.get(str(digest), []) if tag.startswith("build-")]
        builds[name] = {
            "revision": dig(item, "status", "latestReadyRevisionName"),
            "image_digest": digest,
            "image_digest_prefix": digest.removeprefix("sha256:")[:12] if digest else None,
            "build_id": build_tags[0] if len(build_tags) == 1 else None,
            "commit": commits.get(name),
            "timeout_seconds": dig(item, "spec", "template", "spec", "timeoutSeconds"),
        }
    return builds


def shows_build(shown_values: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    return all(shown_values.get(key) is not None and shown_values.get(key) == expected.get(key) for key in BUILD_KEYS)


def health_of(live: Live, transport: Transport, builds: Mapping[str, Any]) -> dict[str, Any]:
    """GET /health of the three services (counterparty with the caller's identity token)."""
    found: dict[str, Any] = {}
    for service in names.SERVICES:
        url = live.urls.get(names.IMAGE_OF_SERVICE[service])
        if not url:
            found[service] = {"read": False}
            continue
        headers = {}
        if not SERVICE_SPECS[service].serves_browsers:
            token = identity_token(live.runner, live.project, account=None, audience=None)
            headers = {"Authorization": f"Bearer {token}"} if token else {}
        answer = Browser(url, transport).get(names.HEALTH_PATH, headers=headers)
        body = answer.json() if answer.status == 200 else None
        values = {key: body.get(key) for key in BUILD_KEYS} if isinstance(body, Mapping) else {}
        found[service] = {
            "http_status": answer.status,
            "status": body.get("status") if isinstance(body, Mapping) else None,
            **values,
            "expected": {key: builds.get(service, {}).get(key) for key in BUILD_KEYS},
        }
        found[service]["shows_build"] = shows_build(values, builds.get(service, {}))
    return found


def wait_for_status(
    clerk: Browser, case_id: str, wanted: frozenset[str], *, deadline_seconds: float, sleep: Sleep, every: float = 10.0
) -> tuple[str | None, float]:
    """Polls desk's queue until the case's status is one of wanted, or the deadline passes."""
    started = time.monotonic()
    status = None
    while True:
        status = queue_cases(clerk.get("/").text).get(case_id)
        elapsed = time.monotonic() - started
        if status in wanted or elapsed >= deadline_seconds:
            return status, round(elapsed, 1)
        sleep(every)


def run_e2e(
    live: Live,
    transport: Transport,
    *,
    clerk: tuple[str, str],
    controller: tuple[str, str],
    task_name: str = E2E_TASKS[0],
    sleep: Sleep = time.sleep,
    finalize_seconds: float = 480.0,
) -> dict[str, Any]:
    """One clean invoice from upload to an approved payment on the deployed topology (T-GATE-33)."""
    live.read_number()
    urls = live.read_urls()
    builds = deployed_builds(live)
    health = health_of(live, transport, builds)
    task = load_task(task_name)
    run_id = f"live-e2e-{uuid.uuid4().hex[:12]}"
    steps: dict[str, Any] = {"task": task_name, "run_id": run_id}
    clerk_browser = Browser(urls["desk"], transport)
    clerk_sign_in = sign_in(clerk_browser, *clerk)
    controller_browser = Browser(urls["gate"], transport)
    controller_sign_in = sign_in(controller_browser, *controller)
    steps["sign_in"] = {
        "clerk": {"login_status": clerk_sign_in.status, "session": clerk_sign_in.session},
        "controller": {"login_status": controller_sign_in.status, "session": controller_sign_in.session},
    }
    pages: dict[str, Any] = {}
    case_id = None
    final_status = None
    if clerk_sign_in.session and controller_sign_in.session:
        clerk_page = clerk_browser.get("/")
        pages["clerk"] = {"http_status": clerk_page.status, **footer(clerk_page.text)}
        controller_page = controller_browser.get("/")
        pages["controller"] = {"http_status": controller_page.status, **footer(controller_page.text)}
        before = set(payment_run_rows(controller_browser.get("/payment-run").text))
        intake = upload(clerk_browser, task, run_id)
        steps["intake"] = intake
        case_id = intake.get("case_id")
        run_page = controller_browser.get("/payment-run")
        new = sorted(set(payment_run_rows(run_page.text)) - before)
        steps["new_payment_run_requests"] = len(new)
        if len(new) == 1:
            token = form_token(run_page.text) or ""
            # The value of the rendered checkbox: the request with the hash of its packet (ADR 0081 item 4).
            ticked = f"{new[0]}:{payment_run_rows(run_page.text)[new[0]].get('hash', '')}"
            answer = controller_browser.post_form("/payment-run", [("form_token", token), ("request_id", ticked)])
            steps["payment_run_form"] = {"http_status": answer.status, "request_id": new[0]}
            if case_id:
                final_status, waited = wait_for_status(
                    clerk_browser,
                    str(case_id),
                    frozenset({"finalized"}),
                    deadline_seconds=finalize_seconds,
                    sleep=sleep,
                )
                steps["finalize"] = {"status": final_status, "seconds_waited": waited}
    for role, page in pages.items():
        service = names.DESK if role == "clerk" else names.GATE
        page["shows_build"] = shows_build(page, builds.get(service, {}))
    follow_up = shown(rows_execution(live.project, str(case_id))) if case_id else None
    criteria = [
        Criterion(
            "one_payment_row_and_finalized_case",
            "exactly 1 payment row and a finalized case for the invoice, after the signed-in controller clicks the "
            "payment-run form",
            None,
            {
                "case_id": case_id,
                "case_status": final_status,
                "payment_run_form_status": dig(steps, "payment_run_form", "http_status"),
            },
            "the case status is read here; the payment rows need the rows report: run the command in follow_up, then "
            "`python -m deploy.cloud.live rows --case <case> --execution <its execution>`"
            if final_status == "finalized"
            else "the case did not reach finalized",
        ),
        Criterion(
            "pages_show_build",
            "the clerk page and the controller page show the build identifier of the revision that serves them",
            all(page.get("shows_build") for page in pages.values()) if len(pages) == 2 else None,
            pages,
            "the footer shows the build id, the commit, the revision and the image digest prefix, each compared with "
            "the serving revision",
        ),
        Criterion(
            "health_shows_build",
            "3 of 3 health endpoints show the build identifier of the revision that serves them",
            all(entry.get("shows_build") for entry in health.values()) and len(health) == 3,
            health,
        ),
    ]
    return result(
        E2E,
        "e2e",
        criteria,
        method="live check: the scripted controller drives the deployed intake and gate form with the real model",
        steps=steps,
        follow_up=follow_up,
        model_calls_estimate={"cases": 1, "list_price_usd": COST_PER_CASE_USD},
        reads=live.reads,
    )


def run_rows(
    live: Live, *, case_id: str, execution: str | None = None, rows_file: Path | None = None
) -> dict[str, Any]:
    """Judges the rows report of one case (exactly 1 payment row, the case finalized) for T-GATE-33."""
    live.read_number()
    if rows_file is not None:
        report: dict[str, Any] | None = json.loads(rows_file.read_text(encoding="utf-8"))
        error = None
    else:
        report, error = read_execution(live, names.MIGRATE, str(execution), "a4-db-report/1")
    case = dig(report, "case") if isinstance(report, Mapping) and report.get("ok") else None
    matches = isinstance(report, Mapping) and report.get("case_id") == case_id
    criteria = [
        Criterion(
            "one_payment_row_and_finalized_case",
            "exactly 1 payment row and a finalized case for the invoice",
            (dig(case, "payments") == 1 and dig(case, "status") == "finalized") if case and matches else None,
            {"case_id": case_id, "case": case, "totals": dig(report, "totals")},
            None if case and matches else (error or "no rows report for this case"),
        )
    ]
    return result(
        E2E,
        "rows",
        criteria,
        method=(
            "live check: the rows of the case read as eval_ro by deploy/db_report.py in an execution of the "
            "migration job"
        ),
        source={"execution": execution} if execution else "a saved file",
        reads=live.reads,
    )


def next_tick_after(moment: datetime) -> datetime:
    """The next five-minute boundary of the scheduler's cron (*/5, UTC) after the moment."""
    base = moment.replace(second=0, microsecond=0)
    minutes = TICK_MINUTES - base.minute % TICK_MINUTES
    return base + timedelta(minutes=minutes)


def tick_logs(project: str, since: str, until: str) -> tuple[str, ...]:
    query = (
        f'resource.type="cloud_run_revision" AND resource.labels.service_name="{names.DESK}" '
        f'AND httpRequest.requestMethod="POST" AND httpRequest.requestUrl:"{names.TICK_PATH}" '
        f'AND timestamp>="{since}" AND timestamp<="{until}"'
    )
    return (
        "gcloud",
        "logging",
        "read",
        query,
        f"--project={project}",
        "--limit=100",
        "--format=json(timestamp,httpRequest.status,httpRequest.userAgent,httpRequest.latency)",
    )


def reference_states(path: Path) -> dict[str, str]:
    """task id -> the end status of its segment in an unkilled harness run."""
    full = path if path.is_absolute() else ASSIGNMENT_DIR / path
    data = json.loads(full.read_text(encoding="utf-8"))
    return {
        str(row.get("task_id")): str(row.get("intake_status"))
        for row in items(dig(data, "tasks"))
        if row.get("task_id") and row.get("intake_status")
    }


KILL_MODES = ("replace", "disconnect")
OPEN_AFTER_KILL = "open after the kill"
DEFAULT_REPLACE_KILL_AFTER_SECONDS = 4.0
KILL_STEP_SECONDS = 1.0
UPLOAD_TIMEOUT_SECONDS = 120.0
ANSWER_WAIT_SECONDS = 45.0
# Longer than what is left of a segment after its kill, so that a drained request has ended by the re-check.
SETTLE_SECONDS = 20.0
NEAR_TICK_SECONDS = 60.0


def _moment(text: Any) -> datetime | None:
    return parse_time(text) if isinstance(text, str) else None


def classify_kill(
    before: Mapping[str, str], after: Mapping[str, str], outcome: Mapping[str, Any] | None = None
) -> tuple[str, str | None]:
    """What a killed request left, read from desk's queue right after the kill: (kind, case id)."""
    new = [case for case in after if case not in before]
    if outcome and outcome.get("answered") and outcome.get("http_status") == 201:
        case = outcome.get("case_id") or (new[0] if len(new) == 1 else None)
        return f"finished before the kill (answered {outcome.get('status')})", str(case) if case else None
    if not new:
        return "killed before a case opened", None
    if len(new) > 1:
        return "more than one new case (another client is uploading)", None
    status = after[new[0]]
    if status == "open":
        return OPEN_AFTER_KILL, new[0]
    return f"finished before the kill ({status})", new[0]


def upload_outcome(future: Future[dict[str, Any]], wait: float) -> dict[str, Any]:
    """The answer of an upload whose instance was killed: an error or a reset is expected."""
    try:
        answer = future.result(timeout=wait)
    except FutureTimeout:
        return {"answered": False, "error": f"no answer {wait:.0f} seconds after the kill"}
    except Exception as error:  # the connection ended with the instance
        return {"answered": False, "error": type(error).__name__}
    return {
        "answered": True,
        "http_status": answer["http_status"],
        "status": answer["status"],
        "case_id": answer["case_id"],
        "client_seconds": answer["client_seconds"],
    }


def observe(attempts: Sequence[dict[str, Any]], statuses: Mapping[str, str], moment: datetime) -> None:
    """Notes, for each case left open by a kill, when it was last seen open and when it left open."""
    for row in attempts:
        if row.get("kind") != OPEN_AFTER_KILL or row.get("left_open_at_utc"):
            continue
        status = statuses.get(str(row["case_id"]))
        if status == "open":
            row["last_seen_open_utc"] = iso(moment)
        elif status:
            row["left_open_at_utc"] = iso(moment)
            row["status_on_leaving_open"] = status


def drained(row: Mapping[str, Any]) -> bool:
    """A case that left open before the first tick after its kill: its own segment ended it, not a tick."""
    left, first = _moment(row.get("left_open_at_utc")), _moment(row.get("first_tick_utc"))
    return left is not None and first is not None and left < first


def open_candidates(attempts: Sequence[Mapping[str, Any]]) -> int:
    return sum(1 for row in attempts if row.get("kind") == OPEN_AFTER_KILL and not drained(row))


def next_limit(limit: float, kind: str, low: float, high: float) -> float:
    """Kills that came before the case opened move later; kills after the segment ended move earlier."""
    if kind == "killed before a case opened":
        return min(limit + KILL_STEP_SECONDS, high)
    if kind.startswith("finished before the kill"):
        return max(limit - KILL_STEP_SECONDS, low)
    return limit


def replace_kills(
    live: Live,
    transport: Transport,
    replacer: Replacer,
    *,
    clerk_browser: Browser,
    clerk: tuple[str, str],
    tasks: Sequence[str],
    run_id: str,
    kills: int,
    limit: float,
    adapt: tuple[float, float] | None,
    sleep: Sleep,
    clock: Clock,
) -> list[dict[str, Any]]:
    """Kills by instance replacement (deploy/cloud/live_kill.py) until enough cases stay open."""
    attempts: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max(1, len(tasks))) as pool:
        for attempt, name in enumerate(tasks, start=1):
            if open_candidates(attempts) >= kills:
                break
            before = queue_cases(clerk_browser.get("/").text)
            prepared = replacer.prepare(attempt)
            row: dict[str, Any] = {
                "attempt": attempt,
                "task_id": name,
                "mode": "replace",
                "kill_after_seconds": round(limit, 3),
                "old_revision": prepared.old,
                "new_revision": prepared.new,
                "tag": prepared.tag,
            }
            attempts.append(row)
            if not prepared.ok:
                row["kind"] = f"not run: {prepared.error}"
                break
            assert prepared.tag_url is not None
            tag_browser = Browser(prepared.tag_url, transport)
            if not sign_in(tag_browser, *clerk).session:
                row["kill"] = replacer.kill(prepared)
                row["kind"] = "not run: the clerk's sign-in at the old revision's tag URL was refused"
                break
            task = load_task(name)
            fields = intake_fields(tag_browser, task, run_id)
            row["upload_started_utc"] = iso(clock())
            future = pool.submit(post_intake, tag_browser, task, fields, UPLOAD_TIMEOUT_SECONDS)
            sleep(limit)
            row["kill"] = replacer.kill(prepared)
            killed_at = clock()
            after = queue_cases(clerk_browser.get("/").text)
            row["outcome"] = upload_outcome(future, ANSWER_WAIT_SECONDS)
            kind, case_id = classify_kill(before, after, row["outcome"])
            row.update(
                kind=kind,
                case_id=case_id,
                killed_at_utc=iso(killed_at),
                first_tick_utc=iso(next_tick_after(killed_at)),
                status_right_after_kill=after.get(case_id) if case_id else None,
            )
            if kind == OPEN_AFTER_KILL:
                row["last_seen_open_utc"] = iso(killed_at)
            if not row["kill"]["deleted"]:
                row["kind"] = f"not killed: the old revision could not be deleted ({kind})"
                break
            sleep(SETTLE_SECONDS)
            observe(attempts, queue_cases(clerk_browser.get("/").text), clock())
            if adapt is not None:
                limit = next_limit(limit, kind, *adapt)
    return attempts


def disconnect_kills(
    clerk_browser: Browser,
    *,
    tasks: Sequence[str],
    run_id: str,
    kills: int,
    limit: float,
    sleep: Sleep,
    clock: Clock,
) -> list[dict[str, Any]]:
    """Kills by client disconnect: the client gives up at the limit (on Cloud Run the segment goes on)."""
    attempts: list[dict[str, Any]] = []
    for attempt, name in enumerate(tasks, start=1):
        if open_candidates(attempts) >= kills:
            break
        before = queue_cases(clerk_browser.get("/").text)
        killed_at = clock()
        try:
            answer = upload(clerk_browser, load_task(name), run_id, timeout=limit)
            outcome: dict[str, Any] = {
                "answered": True,
                **{key: answer[key] for key in ("http_status", "status", "case_id")},
            }
        except KilledError:
            outcome = {"answered": False, "error": "KilledError"}
        sleep(3.0)
        after = queue_cases(clerk_browser.get("/").text)
        kind, case_id = classify_kill(before, after, outcome)
        row = {
            "attempt": attempt,
            "task_id": name,
            "mode": "disconnect",
            "kill_after_seconds": round(limit, 3),
            "kind": kind,
            "case_id": case_id,
            "killed_at_utc": iso(killed_at),
            "first_tick_utc": iso(next_tick_after(killed_at)),
            "outcome": outcome,
        }
        if kind == OPEN_AFTER_KILL:
            row["last_seen_open_utc"] = iso(clock())
        attempts.append(row)
    return attempts


def await_tick(
    live: Live,
    transport: Transport,
    clerk_browser: Browser,
    attempts: Sequence[dict[str, Any]],
    *,
    tick: str,
    desk_url: str,
    sleep: Sleep,
    clock: Clock,
) -> dict[str, Any]:
    """Waits for the first tick after the last kill (or calls desk's tick) and follows the open cases."""
    open_rows = [row for row in attempts if row.get("kind") == OPEN_AFTER_KILL and not row.get("left_open_at_utc")]
    record: dict[str, Any] = {"mode": tick}
    kill_times = [moment for moment in (_moment(row.get("killed_at_utc")) for row in attempts) if moment]
    last_kill = max(kill_times) if kill_times else clock()
    first_tick = next_tick_after(last_kill)
    record["first_tick_after_last_kill_utc"] = iso(first_tick)
    if open_rows and tick == "call":
        observe(attempts, queue_cases(clerk_browser.get("/").text), clock())
        token = identity_token(live.runner, live.project, account=names.SCHED, audience=desk_url)
        called = clock()
        if token:
            ticked = Browser(desk_url, transport).post_json(names.TICK_PATH, {}, {"Authorization": f"Bearer {token}"})
            record["call"] = {"at_utc": iso(called), "http_status": ticked.status, "answer": ticked.json()}
            first_tick = called
            for row in open_rows:
                if (_moment(row.get("first_tick_utc")) or called) > called:
                    row["first_tick_utc"] = iso(called)
        else:
            record["call"] = {"http_status": None, "note": "no identity token of the scheduler account"}
    deadline = first_tick + timedelta(minutes=TICK_MINUTES) + timedelta(seconds=90)
    while open_rows and clock() < deadline:
        observe(attempts, queue_cases(clerk_browser.get("/").text), clock())
        if all(row.get("left_open_at_utc") for row in open_rows):
            break
        near = abs((clock() - first_tick).total_seconds()) <= NEAR_TICK_SECONDS
        sleep(5.0 if near else 15.0)
    return record


def judge_orphans(
    attempts: Sequence[dict[str, Any]],
    final: Mapping[str, str],
    references: Mapping[str, str],
    ticks: Sequence[datetime],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The orphans (open after the kill and not left open before the first tick after it) and those of them
    that a tick resumed to the reference's end state. The first tick after a kill is the first one desk's
    request log shows (or the tick call), else the computed five-minute boundary."""
    orphans: list[dict[str, Any]] = []
    for row in attempts:
        if row.get("kind") != OPEN_AFTER_KILL:
            continue
        killed = _moment(row.get("killed_at_utc"))
        observed = sorted(moment for moment in ticks if killed is not None and moment > killed)
        if observed:
            row["first_tick_utc"] = iso(observed[0])
            row["first_tick_source"] = "desk's request log or the tick call"
        else:
            row["first_tick_source"] = "the five-minute boundary (no tick was logged after the kill)"
        row["end_status"] = final.get(str(row["case_id"]))
        row["reference_status"] = references.get(str(row["task_id"]))
        row["orphan"] = not drained(row)
        if row["orphan"]:
            orphans.append(row)
    resumed = [
        row
        for row in orphans
        if row.get("left_open_at_utc")
        and row["end_status"] is not None
        and row["end_status"] == row["reference_status"]
    ]
    return orphans, resumed


def run_a9(
    live: Live,
    transport: Transport,
    *,
    clerk: tuple[str, str],
    tasks: Sequence[str],
    segments: int = 20,
    kills: int = 5,
    max_kill_attempts: int = 10,
    kill_after: float | None = None,
    kill_mode: str = "replace",
    reference: Path = DEFAULT_REFERENCE,
    tick: str = "wait",
    sleep: Sleep = time.sleep,
    clock: Clock = now_utc,
) -> dict[str, Any]:
    """The A-9 gate on the deployed skeleton (T-DEP-03)."""
    if kill_mode not in KILL_MODES:
        raise ValueError(f"the kill mode must be one of {', '.join(KILL_MODES)}")
    if len(tasks) < segments + max_kill_attempts:
        raise ValueError(f"A-9 needs {segments + max_kill_attempts} distinct tasks; {len(tasks)} given")
    live.read_number()
    urls = live.read_urls()
    builds = deployed_builds(live)
    timeout = builds.get(names.DESK, {}).get("timeout_seconds")
    run_id = f"live-a9-{uuid.uuid4().hex[:12]}"
    clerk_browser = Browser(urls["desk"], transport)
    signed = sign_in(clerk_browser, *clerk)
    timed: list[dict[str, Any]] = []
    attempts: list[dict[str, Any]] = []
    tick_record: dict[str, Any] = {"mode": tick}
    references = reference_states(reference)
    replacer = Replacer(live, clock, run_id) if kill_mode == "replace" else None
    restore: dict[str, Any] | None = None
    if signed.session:
        for name in tasks[:segments]:
            timed.append(upload(clerk_browser, load_task(name), run_id))
        durations = [row["client_seconds"] for row in timed if row["http_status"] == 201]
        half = 0.5 * statistics.median(durations) if durations else DEFAULT_REPLACE_KILL_AFTER_SECONDS
        kill_tasks = tasks[segments : segments + max_kill_attempts]
        if replacer is not None:
            high = max(half, MIN_KILL_AFTER_SECONDS)
            limit = kill_after if kill_after is not None else min(DEFAULT_REPLACE_KILL_AFTER_SECONDS, high)
            limit = max(limit, MIN_KILL_AFTER_SECONDS)
            try:
                attempts = replace_kills(
                    live,
                    transport,
                    replacer,
                    clerk_browser=clerk_browser,
                    clerk=clerk,
                    tasks=kill_tasks,
                    run_id=run_id,
                    kills=kills,
                    limit=limit,
                    adapt=None if kill_after is not None else (MIN_KILL_AFTER_SECONDS, high),
                    sleep=sleep,
                    clock=clock,
                )
            finally:
                if replacer.started:
                    restore = replacer.restore()
        else:
            limit = max(kill_after if kill_after is not None else half, MIN_KILL_AFTER_SECONDS)
            attempts = disconnect_kills(
                clerk_browser, tasks=kill_tasks, run_id=run_id, kills=kills, limit=limit, sleep=sleep, clock=clock
            )
        if any(row.get("kind") == OPEN_AFTER_KILL for row in attempts):
            tick_record = await_tick(
                live, transport, clerk_browser, attempts, tick=tick, desk_url=urls["desk"], sleep=sleep, clock=clock
            )
            window_start = min(str(row["killed_at_utc"]) for row in attempts if row.get("killed_at_utc"))
            entries, error = live.json(tick_logs(live.project, window_start[:19] + "Z", iso(clock())[:19] + "Z"))
            tick_record["scheduler_ticks"] = [
                {"at": entry.get("timestamp"), "status": dig(entry, "httpRequest", "status")}
                for entry in items(entries)
                if "Google-Cloud-Scheduler" in str(dig(entry, "httpRequest", "userAgent") or "")
            ]
            tick_record["log_error"] = error
    ticks = [
        moment for moment in (_moment(item.get("at")) for item in tick_record.get("scheduler_ticks", [])) if moment
    ]
    called = _moment(dig(tick_record, "call", "at_utc")) if dig(tick_record, "call", "http_status") == 200 else None
    if called is not None:
        ticks.append(called)
    final = queue_cases(clerk_browser.get("/").text) if signed.session else {}
    orphans, resumed = judge_orphans(attempts, final, references, ticks)
    finished = [row for row in timed if row["http_status"] == 201]
    under = [row for row in finished if isinstance(timeout, int) and row["client_seconds"] < timeout]
    criteria = [
        Criterion(
            "segments_under_timeout",
            f"{segments} of {segments} run segments finish under the configured desk request timeout, whose value "
            "is recorded",
            (len(timed) == segments and len(under) == segments)
            if signed.session and isinstance(timeout, int)
            else None,
            {
                "desk_timeout_seconds": timeout,
                "finished": len(finished),
                "under_timeout": len(under),
                "of": segments,
                "max_seconds": max((row["client_seconds"] for row in timed), default=None),
                "segments": timed,
            },
            None if signed.session else "the clerk's sign-in was refused",
        ),
        Criterion(
            "killed_cases_resumed",
            f"for each of {kills} requests killed mid-segment, the first tick afterwards resumes the case and it "
            "reaches the same end state as an unkilled run",
            (len(orphans) >= kills and len(resumed) == len(orphans)) if orphans else None,
            {
                "kill_mode": kill_mode,
                "orphaned": len(orphans),
                "resumed_by_a_tick_to_the_reference_state": len(resumed),
                "of": kills,
                "attempts": attempts,
                "finished_before_the_kill": sum(
                    1 for row in attempts if str(row.get("kind", "")).startswith("finished before the kill")
                ),
                "tick": tick_record,
                "reference": reference.as_posix(),
            },
            None if orphans else "no kill left a case open until the first tick after it",
        ),
    ]
    extra: dict[str, Any] = {}
    if replacer is not None:
        extra = {
            "revisions": replacer.revisions,
            "revision_steps": replacer.steps,
            "restore": restore,
            "restore_note": (
                "a9 restored latest routing and removed A4_A9_KILL at its end (one more revision); the final deploy "
                "sets desk's environment in full again"
            ),
        }
    return result(
        A9,
        "a9",
        criteria,
        method=(
            "live check: development cases on the deployed skeleton, some requests killed in the middle of a segment"
            + (" by deleting the revision that serves them" if kill_mode == "replace" else " by a client disconnect")
        ),
        run_id=run_id,
        model_calls_estimate={
            "cases": len(timed) + len(attempts),
            "list_price_usd": round((len(timed) + len(attempts)) * COST_PER_CASE_USD, 4),
        },
        note="desk's tick resumes a case orphaned mid-segment from its last checkpoint (ADR 0057, item 6)",
        reads=live.reads,
        **extra,
    )
