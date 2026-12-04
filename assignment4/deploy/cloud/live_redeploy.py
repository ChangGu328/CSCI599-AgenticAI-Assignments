"""A pending approval survives new revisions of desk and gate on the deployed topology (check T-HITL-08; ADR 0081).

Each trial: the clerk uploads one development task through the deployed intake; when the case waits at approval
and its request is on gate's inbox, the serving revisions of desk and gate are read; a new revision of each is
deployed with `gcloud run services update ... --update-env-vars=A4_M6_REDEPLOY=<marker>` (same image, same
configuration plus the marker, so the node names stay as they are); the revision names are read again; the
request must still be pending on gate's packet and the case still waiting on desk's queue; then the controller
approves on gate's rendered form, with the packet hash the form shows, and desk's queue is polled until the case
is finalized. gate's packet then shows the decision and the payment. The exact payment row count of each case comes
from the rows report (deploy/db_report.py rows, an execution of the migration job), whose command the result names
under follow_up, as for T-GATE-33. After the last trial the marker is removed from both services, which deploys one
more revision of each with the configuration of the deploy.

The owner runs this in their own terminal: the clerk's and the controller's passwords are typed at getpass (never
echoed, stored or put on the command line), and the run asks for a yes before it sends anything. Paid: each case
runs desk's model reader and thin agent (about USD 0.003 per case, COST_PER_CASE_USD of live_cases); the new
revisions cost nothing beyond Cloud Run's per-request billing. Results go to a new file with the project id, the
project number and the service URLs redacted.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from . import names
from .commands import Argv
from .live_cases import COST_PER_CASE_USD, load_task, upload, wait_for_status
from .live_grants import rows_execution
from .live_record import Criterion, Live, result
from .live_web import Browser, Transport, form_token, sign_in
from .runner import shown

CHECK = "T-HITL-08"
MARKER = "A4_M6_REDEPLOY"
# Development tasks whose gold pays on the individual-approval route. The deployed agent may propose something else: a
# task whose case does not wait at approval on a paying proposal is skipped and the next one is tried.
DEFAULT_TASKS = ("dev-004", "dev-006", "dev-010", "dev-011", "dev-014", "dev-017")
_REQUEST = re.compile(r'<a href="/requests/([0-9a-f-]{36})">')
_FIELD = re.compile(r'<td data-field="([a-z_]+)">([^<]*)</td>')
Sleep = Callable[[float], None]


def _where(project: str) -> tuple[str, str]:
    return f"--region={names.REGION}", f"--project={project}"


def serving_revision(project: str, service: str) -> Argv:
    return (
        "gcloud",
        "run",
        "services",
        "describe",
        service,
        *_where(project),
        "--format=value(status.latestReadyRevisionName)",
    )


def new_revision(project: str, service: str, marker: str, variable: str = MARKER) -> Argv:
    """A new revision of the service with the same image and configuration plus the marker; traffic follows it.

    The marker variable is A4_M6_REDEPLOY for this check; another drill (T-MEM-03) names its own."""
    return ("gcloud", "run", "services", "update", service, f"--update-env-vars={variable}={marker}", *_where(project))


def remove_marker(project: str, service: str, variable: str = MARKER) -> Argv:
    return ("gcloud", "run", "services", "update", service, f"--remove-env-vars={variable}", *_where(project))


def fields(page: str) -> dict[str, str]:
    return {name: value.strip() for name, value in _FIELD.findall(page)}


def revisions(live: Live) -> dict[str, str | None]:
    found = {}
    for service in (names.DESK, names.GATE):
        value, _ = live.value(serving_revision(live.project, service))
        found[service] = value
    return found


def trial(
    live: Live,
    clerk: Browser,
    controller: Browser,
    task_name: str,
    *,
    sleep: Sleep,
    wait_seconds: float,
) -> dict[str, Any]:
    record: dict[str, Any] = {"task": task_name}
    before = set(_REQUEST.findall(controller.get("/").text))
    intake = upload(clerk, load_task(task_name), f"live-m6-{uuid.uuid4().hex[:10]}")
    case_id = str(intake.get("case_id") or "")
    record["case_id"] = case_id
    status, waited = wait_for_status(
        clerk,
        case_id,
        frozenset({"waiting_approval", "parked", "finalized"}),
        deadline_seconds=wait_seconds,
        sleep=sleep,
    )
    record["parked_status"] = status
    new = sorted(set(_REQUEST.findall(controller.get("/").text)) - before)
    if status != "waiting_approval" or len(new) != 1:
        record["skipped"] = f"the case is {status} with {len(new)} new inbox request(s)"
        return record
    request_id = new[0]
    record["request_id"] = request_id
    proposed = fields(controller.get(f"/requests/{request_id}").text).get("proposed_decision")
    if proposed not in ("pay_in_full", "pay_in_part"):
        record["skipped"] = f"the proposal is {proposed}, which pays nothing"
        return record
    record["revisions_before"] = revisions(live)
    marker = uuid.uuid4().hex[:12]
    record["deploys"] = [
        {"service": service, "exit_status": live.run(new_revision(live.project, service, marker)).returncode}
        for service in (names.DESK, names.GATE)
    ]
    record["revisions_after"] = revisions(live)
    page = controller.get(f"/requests/{request_id}").text
    shown_fields = fields(page)
    record["pending_after_deploy"] = shown_fields.get("status") == "pending"
    record["case_after_deploy"], _ = wait_for_status(
        clerk, case_id, frozenset({"waiting_approval"}), deadline_seconds=1, sleep=sleep
    )
    answer = controller.post_form(
        f"/requests/{request_id}/decision",
        [
            ("form_token", form_token(page) or ""),
            ("outcome", "approve"),
            ("packet_hash", shown_fields.get("packet_hash", "")),
        ],
    )
    record["approve_status"] = answer.status
    final, waited_final = wait_for_status(
        clerk, case_id, frozenset({"finalized"}), deadline_seconds=wait_seconds, sleep=sleep
    )
    record["final_status"] = final
    after = fields(controller.get(f"/requests/{request_id}").text)
    record["decision_shown"] = after.get("decision_outcome")
    record["paid_shown"] = after.get("paid_cents")
    record["amount"] = shown_fields.get("amount_cents")
    record["seconds_waited"] = {"to_approval": waited, "to_finalized": waited_final}
    record["pass_shown"] = (
        all(value for value in record["revisions_after"].values())
        and all(
            record["revisions_before"][service] != record["revisions_after"][service]
            for service in (names.DESK, names.GATE)
        )
        and record["pending_after_deploy"]
        and record["case_after_deploy"] == "waiting_approval"
        and answer.status == 303
        and final == "finalized"
        and record["decision_shown"] == "approve"
        and record["paid_shown"] == record["amount"]
    )
    return record


def run_redeploy(
    live: Live,
    transport: Transport,
    *,
    clerk: tuple[str, str],
    controller: tuple[str, str],
    tasks: Sequence[str] = DEFAULT_TASKS,
    trials: int = 3,
    sleep: Sleep = time.sleep,
    wait_seconds: float = 480.0,
) -> dict[str, Any]:
    """Three trials of a pending approval across new revisions of desk and gate (T-HITL-08)."""
    live.read_number()
    urls = live.read_urls()
    clerk_browser = Browser(urls["desk"], transport)
    controller_browser = Browser(urls["gate"], transport)
    signed = {
        "clerk": sign_in(clerk_browser, *clerk).session,
        "controller": sign_in(controller_browser, *controller).session,
    }
    records: list[dict[str, Any]] = []
    try:
        if all(signed.values()):
            for task_name in tasks:
                if sum(1 for record in records if "skipped" not in record) >= trials:
                    break
                records.append(
                    trial(live, clerk_browser, controller_browser, task_name, sleep=sleep, wait_seconds=wait_seconds)
                )
    finally:
        restored = [
            {"service": service, "exit_status": live.run(remove_marker(live.project, service)).returncode}
            for service in (names.DESK, names.GATE)
        ]
    done = [record for record in records if "skipped" not in record]
    cases = [str(record["case_id"]) for record in done if record.get("case_id")]
    failed = [record for record in done if not record.get("pass_shown")]
    measured = None if not failed and len(done) < trials else not failed
    criteria = [
        Criterion(
            "pending_approval_survives_new_revisions",
            f"in {trials} of {trials} trials the revision names of desk and gate differ before and after, the request"
            " is still pending after the deploy, and the approval ends with the decision and the payment on gate's"
            " packet and a finalized case",
            measured,
            {"trials": done, "skipped": [record for record in records if "skipped" in record]},
            None if measured is not None else f"only {len(done)} of {trials} trials ran",
        ),
        Criterion(
            "exactly_one_decision_and_one_payment",
            f"exactly 1 decision and 1 payment row for each of the {trials} cases",
            None,
            {"cases": cases},
            "the row counts need the rows report: run the commands in follow_up and judge them with `live rows`",
        ),
    ]
    return result(
        CHECK,
        "redeploy",
        criteria,
        method="live check: new revisions of desk and gate deployed while a case waits at approval",
        signed_in=signed,
        restored=restored,
        follow_up=[shown(rows_execution(live.project, case)) for case in cases],
        model_calls_estimate={"cases": len(records), "list_price_usd": round(len(records) * COST_PER_CASE_USD, 4)},
        reads=live.reads,
    )
