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
5 kills: the next task is uploaded with a client time limit of --kill-after seconds (default half the
median of the timed segments, at least one second); at the limit the client closes the connection
(KilledError). desk's queue, read before and after, shows which case the killed request opened: no
new case means the kill came before the case opened (during the read), a new case already
waiting_approval, parked or finalized means the segment finished anyway, and a new case still open
is a case orphaned mid-segment, which counts. Up to --max-kill-attempts uploads are tried for 5
orphaned cases. Then the tick: --tick wait waits for Cloud Scheduler's next tick (every 5 minutes)
and polls the queue until each orphaned case leaves open or two ticks have passed; --tick call calls
desk's tick once with an identity token of the scheduler account (impersonation) and keeps its
answer. The scheduler's tick requests in
desk's request log (time and status) are read for the window. Each orphaned case must reach the
end status that an unkilled run of the same task reached, from --reference (a harness result; the
default is the Compose baseline run, which used the layout reader where the deployed desk uses the
model reader: a difference in the read shows as a different end state). A case that left open
before the first tick after its kill was finished by its own abandoned segment, not by the tick,
and does not count.

Known gap (application, not this script): desk's tick (src/desk/app.py) runs the boundary probe
only and picks up no orphaned case, so the second criterion of A-9 is expected to fail until the tick
resumes cases left open by a killed request.
"""

from __future__ import annotations

import json
import statistics
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import names
from .commands import SERVICE_SPECS
from .live_grants import read_execution, rows_execution
from .live_inventory import images_listing, services_listing
from .live_record import Criterion, Live, dig, digest_of, items, result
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
    fields = {"clerk_instruction": str(task.get("clerk_instruction", "")), "run_id": run_id}
    upload = task.get("upload")
    if isinstance(upload, Mapping):
        fields.update({str(key): str(value) for key, value in upload.items()})
    return fields


def invoice_bytes(task: Mapping[str, Any]) -> bytes:
    return (ASSIGNMENT_DIR / str(dig(task, "invoice_file", "path"))).read_bytes()


def upload(clerk: Browser, task: Mapping[str, Any], run_id: str, *, timeout: float | None = None) -> dict[str, Any]:
    """One intake request with the form token of the clerk's queue page (desk refuses an intake without it); the
    answer's case id and status, its HTTP status and the client seconds of the intake request alone."""
    fields = {**upload_fields(task, run_id), "form_token": form_token(clerk.get("/").text) or ""}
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
            answer = controller_browser.post_form("/payment-run", [("form_token", token), ("request_id", new[0])])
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


def classify_kill(before: Mapping[str, str], after: Mapping[str, str]) -> tuple[str, str | None]:
    """What a killed request left: (kind, case id)."""
    new = [case for case in after if case not in before]
    if not new:
        return "killed before a case opened", None
    if len(new) > 1:
        return "more than one new case (another client is uploading)", None
    status = after[new[0]]
    if status == "open":
        return "orphaned mid-segment", new[0]
    return f"segment finished anyway ({status})", new[0]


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
    reference: Path = DEFAULT_REFERENCE,
    tick: str = "wait",
    sleep: Sleep = time.sleep,
    clock: Clock = now_utc,
) -> dict[str, Any]:
    """The A-9 gate on the deployed skeleton (T-DEP-03)."""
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
    killed: list[dict[str, Any]] = []
    tick_record: dict[str, Any] = {"mode": tick}
    references = reference_states(reference)
    if signed.session:
        for name in tasks[:segments]:
            timed.append(upload(clerk_browser, load_task(name), run_id))
        durations = [row["client_seconds"] for row in timed if row["http_status"] == 201]
        limit = kill_after if kill_after is not None else (0.5 * statistics.median(durations) if durations else 5.0)
        limit = max(limit, MIN_KILL_AFTER_SECONDS)
        tick_record["kill_after_seconds"] = round(limit, 3)
        for name in tasks[segments : segments + max_kill_attempts]:
            if sum(1 for row in killed if row["kind"] == "orphaned mid-segment") >= kills:
                break
            before = queue_cases(clerk_browser.get("/").text)
            started = clock()
            try:
                answer = upload(clerk_browser, load_task(name), run_id, timeout=limit)
                outcome = {"answered": True, "http_status": answer["http_status"], "status": answer["status"]}
            except KilledError:
                outcome = {"answered": False}
            sleep(3.0)
            after = queue_cases(clerk_browser.get("/").text)
            kind, case_id = classify_kill(before, after)
            if outcome["answered"]:
                kind = "answered before the time limit"
            killed.append(
                {
                    "task_id": name,
                    "killed_at_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "kind": kind,
                    "case_id": case_id,
                    **outcome,
                }
            )
        orphaned = [row for row in killed if row["kind"] == "orphaned mid-segment"]
        if orphaned:
            last_kill = clock()
            first_tick = next_tick_after(last_kill)
            tick_record["first_tick_after_last_kill_utc"] = first_tick.strftime("%Y-%m-%dT%H:%M:%SZ")
            if tick == "call":
                token = identity_token(live.runner, live.project, account=names.SCHED, audience=urls["desk"])
                if token:
                    ticked = Browser(urls["desk"], transport).post_json(
                        names.TICK_PATH, {}, {"Authorization": f"Bearer {token}"}
                    )
                    tick_record["call"] = {"http_status": ticked.status, "answer": ticked.json()}
                    first_tick = clock()
                else:
                    tick_record["call"] = {"http_status": None, "note": "no identity token of the scheduler account"}
            deadline = first_tick + timedelta(minutes=TICK_MINUTES) + timedelta(seconds=90)
            pending = {row["case_id"]: row for row in orphaned}
            while pending and clock() < deadline:
                statuses = queue_cases(clerk_browser.get("/").text)
                moment = clock()
                for case_id in list(pending):
                    status = statuses.get(str(case_id))
                    if status and status != "open":
                        pending[case_id]["left_open_at_utc"] = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
                        pending[case_id]["left_open_after_first_tick"] = moment >= first_tick
                        pending.pop(case_id)
                if pending:
                    sleep(15.0)
            final = queue_cases(clerk_browser.get("/").text)
            for row in orphaned:
                row["end_status"] = final.get(str(row["case_id"]))
                row["reference_status"] = references.get(row["task_id"])
            window_start = min(row["killed_at_utc"] for row in orphaned)
            entries, error = live.json(tick_logs(live.project, window_start, clock().strftime("%Y-%m-%dT%H:%M:%SZ")))
            tick_record["scheduler_ticks"] = [
                {"at": entry.get("timestamp"), "status": dig(entry, "httpRequest", "status")}
                for entry in items(entries)
                if "Google-Cloud-Scheduler" in str(dig(entry, "httpRequest", "userAgent") or "")
            ]
            tick_record["log_error"] = error
    finished = [row for row in timed if row["http_status"] == 201]
    under = [row for row in finished if isinstance(timeout, int) and row["client_seconds"] < timeout]
    orphaned = [row for row in killed if row["kind"] == "orphaned mid-segment"]
    resumed = [
        row
        for row in orphaned
        if row.get("left_open_after_first_tick") is True
        and row.get("end_status") is not None
        and row.get("end_status") == row.get("reference_status")
    ]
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
            (len(orphaned) >= kills and len(resumed) >= kills) if orphaned else None,
            {
                "orphaned": len(orphaned),
                "resumed_by_a_tick_to_the_reference_state": len(resumed),
                "of": kills,
                "attempts": killed,
                "tick": tick_record,
                "reference": reference.as_posix(),
            },
            None if orphaned else "no kill orphaned a case mid-segment; raise or lower --kill-after",
        ),
    ]
    return result(
        A9,
        "a9",
        criteria,
        method=(
            "live check: development cases on the deployed skeleton, some requests killed in the middle of a segment"
        ),
        run_id=run_id,
        model_calls_estimate={
            "cases": len(timed) + len(killed),
            "list_price_usd": round((len(timed) + len(killed)) * COST_PER_CASE_USD, 4),
        },
        note="desk's tick resumes a case orphaned mid-segment from its last checkpoint (ADR 0057, item 6)",
        reads=live.reads,
    )
