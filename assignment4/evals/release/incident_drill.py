"""The incident drill of T-DEP-04 on the deployed release candidate: the monitoring definitions read back, a contact
scan of deploy/, an induced failure of gate that must open an incident and close it on recovery, and the structured
log entries of the three services in the drill window.

    python3 -m evals.release.incident_drill --project ID [--region R] [--live --out FILE]
        [--open-timeout MIN] [--close-timeout MIN] [--build-id ID | --build-id SERVICE=ID ...] [--log-since TIME]
    python3 -m evals.release.incident_drill static [--out FILE]

Pass condition of T-DEP-04 (planning/TEST_PLAN.md): "Structured JSON logs with severity and build id for 3 of 3
services; >= 1 uptime check on a health endpoint; >= 1 alert policy whose channel opened an incident on an induced
failure in the drill window and closed it on recovery; all defined in deploy/, the channel by reference, 0 email
addresses or phone numbers there." This module covers both halves: the monitoring half (criteria 1 to 6 below) and
the structured-log half (criterion 7). What stays out of scope here: whether every line a service writes is JSON
(the drill needs at least one structured entry per service; tests/test_app_m10_structured_logs.py checks every line
offline).

Method (the owner's choice; prompt record
planning/prompts/2026-12-06T013452Z-owner-chooses-the-public-access-toggle-as-the-induced-failure.md): the uptime
check is gate's /health every 15 minutes from 3 US regions with the content match status == "ok"
(deploy/monitoring/uptime-check.json), the alert policy is deploy/monitoring/alert-policy.json, and the induced
failure removes gate's public access, the allUsers binding of roles/run.invoker, and then adds it back:
`gcloud run services remove-iam-policy-binding|add-iam-policy-binding csci599-a4-gate --member=allUsers
--role=roles/run.invoker --region R --project P --format=none --quiet`. Cloud Run then refuses every request without
authentication, the uptime check's included. The first method, setting gate's ingress to internal, was dropped: the
Cloud Run ingress documentation lists synthetic monitors, including uptime checks, among the sources that internal
ingress still admits (same project, default run.app URL), so it could never fail the check. The IAM policy is a
setting of the service, so neither a new revision nor a new image may appear; the drill reads gate's latest ready and
latest created revision and its image before and after, and fails a criterion if one changed.

What the drill affects: during the window every unauthenticated request to gate is refused, so the controller's pages
too, and desk's calls to gate and the scheduler ticks may also be refused. It runs while no case is running; the owner
confirms that before starting, and the drill does not measure it. If every attempt to add the binding back fails, gate
stays closed to the public until the command printed on standard error is run.

A live run, in order: (1) scan the git-tracked text files under deploy/ (`git ls-files`; outside a Git checkout,
every file under deploy/ except caches and the ignored local secrets); (2) list the uptime checks and the alert
policies with the value-free formats of deploy/cloud/monitoring.py; (3) list the alerts of the policy with
`gcloud monitoring alerts list --filter=policy.display_name="<the policy file's displayName>"` and the format
json(state,openTime,closeTime,policy.displayName), so no alert or policy resource name, which holds the project id,
is ever read; read gate's revisions and image, and gate's IAM policy (`get-iam-policy --format=json(bindings)`,
parsed in memory: only whether allUsers holds roles/run.invoker is kept, never a member, an etag or an address);
(4) only when criteria 1 and 2 passed, those reads succeeded, no incident of the policy is open and gate is public,
remove the binding (with --format=none, so gcloud prints no policy; no standard output or error of an IAM command is
ever recorded), then read the IAM policy again (expected: not public); (5) poll the alerts every 60 seconds until one
opened at or after the removal (--open-timeout, 40 minutes by default); (6) add the binding back inside a `finally`,
so on every path (error, timeout, interrupt), with up to 3 attempts, then read the IAM policy again (expected:
public); (7) poll until that incident is CLOSED with a closeTime after the restore (--close-timeout, 60 minutes by
default); (8) read gate's revisions and image again; (9) read the structured log entries of desk, gate and
counterparty in the window, one `gcloud logging read` per service with the filter resource.type="cloud_run_revision",
resource.labels.service_name, jsonPayload.build_id:* and the window's timestamps, and the value-free format
json(severity,timestamp,resource.labels.service_name,resource.labels.revision_name,jsonPayload.build_id,
jsonPayload.service), so no message text is ever read. The window starts when the drill starts, or at --log-since (an
RFC 3339 time up to 24 hours earlier: the services scale to zero, so counterparty, which only desk calls during a case,
may write nothing while no case runs) and ends after step 8. A timeout leaves the incident criterion failed with a
note; an interrupt (Ctrl-C) stops the waiting, restores public access and still writes the result.

Criteria: uptime_check_defined (an uptime check of the deployment on a /health path whose listed path, period,
regions and matcher equal the file), alert_policy_with_channel (an enabled alert policy of the file's display name
with at least 1 notification channel, counted and never kept, whose condition filter names that check),
no_contact_details_in_deploy (0 email addresses and 0 phone numbers in the git-tracked text files under deploy/; a
finding is reported by file and line only, never by the matched text; a service-account identity such as
<account>@<project>.iam.gserviceaccount.com is an id, not a contact, and is listed apart), gate_unchanged (the same
latest ready and latest created revision and the same image before and after), public_access_restored (gate public
before, not public after the removal, public after the restore), incident_opened_and_closed (an alert of the policy
with openTime at or after the moment the binding was removed, state CLOSED and closeTime after the moment it was
added back), structured_logs (for each of desk, gate and counterparty, at least 1 entry in the window whose severity is
set, neither empty nor DEFAULT, and whose jsonPayload.build_id equals the expected build id: the release-candidate
record's build id given with --build-id, one for all three services or SERVICE=ID per image name; without it the
entries are read and reported and the criterion is not measured). The services write one JSON object per line with
severity, message, time, logger, service, build_id and revision (src/servicekit/logjson.py for desk and gate,
src/counterparty/__main__.py for counterparty); that Cloud Run parses such a line into jsonPayload with the severity is
what this criterion confirms live.

The result has the form of deploy/cloud/live_record.result and goes through write_result to a new file, with the
project id and every run of 10 or more digits redacted (the project number is not read). Without --live the plan is
printed and nothing runs; a live run changes the shared deployment (gate refuses public requests for roughly 15 to 40
minutes) and is the owner's to start. static runs the contact scan alone, offline. This module imports no src/ module
and has not been run against the cloud yet. Exit status: 0 pass, 1 fail or incomplete, 2 bad input.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy.cloud import monitoring, names  # noqa: E402
from deploy.cloud.commands import RUN_INVOKER, Argv  # noqa: E402
from deploy.cloud.live_record import (  # noqa: E402
    Criterion,
    Live,
    LiveCheckError,
    dig,
    iso,
    items,
    parse_time,
    result,
    write_result,
)
from deploy.cloud.records import CredentialShapeError, project_redactor, write_record  # noqa: E402
from deploy.cloud.runner import SubprocessRunner, shown  # noqa: E402

CHECK = "T-DEP-04"
SUBCOMMAND = "incident-drill"
STATIC_SUBCOMMAND = "incident-drill-static"
REMOVE = "remove"
ADD = "add"
PUBLIC_MEMBER = "allUsers"
OPEN = "OPEN"
CLOSED = "CLOSED"
ALERT_FORMAT = "json(state,openTime,closeTime,policy.displayName)"
GATE_FORMAT = (
    "json(status.latestReadyRevisionName,status.latestCreatedRevisionName,spec.template.spec.containers[].image)"
)
IAM_FORMAT = "json(bindings)"
POLL_SECONDS = 60.0
OPEN_TIMEOUT_MINUTES = 40.0
CLOSE_TIMEOUT_MINUTES = 60.0
MAX_TIMEOUT_MINUTES = 24 * 60.0
RESTORE_ATTEMPTS = 3
RESTORE_PAUSE_SECONDS = 20.0
SCAN_ROOT = "deploy"
LOCAL_SECRETS = "deploy/compose/local-secrets/"
SERVICE_IDENTITY_SUFFIX = ".gserviceaccount.com"
UPTIME_KEYS = ("path", "period", "regions", "matcher")
OUT_OF_SCOPE = (
    "whether every line a service writes is JSON: the drill needs at least 1 structured entry per service in the "
    "window; tests/test_app_m10_structured_logs.py checks every line offline"
)
STATIC_OUT_OF_SCOPE = "every live criterion (the monitoring half and the structured logs): they need a live run"
LOG_FIELDS = (
    "severity",
    "timestamp",
    "resource.labels.service_name",
    "resource.labels.revision_name",
    "jsonPayload.build_id",
    "jsonPayload.service",
)
LOG_FORMAT = f"json({','.join(LOG_FIELDS)})"
LOG_LIMIT = 200
MAX_LOG_LOOKBACK = timedelta(hours=24)
# A severity Cloud Logging sets from a structured line; DEFAULT (or none) means the line was not read as one.
SET_SEVERITIES = frozenset({"DEBUG", "INFO", "NOTICE", "WARNING", "ERROR", "CRITICAL", "ALERT", "EMERGENCY"})
_BUILD_ID = re.compile(r"[A-Za-z0-9._:+-]{1,80}", re.ASCII)
_OFFSET_END = re.compile(r"(?:Z|[+-][0-9]{2}:?[0-9]{2})$", re.ASCII)
PRECONDITION = "no case is running during the drill: the owner's word before the start; the drill does not measure it"

# Conservative shapes for a scan of code and configuration: an address with a dotted domain that ends in letters (an
# image reference such as name@sha256:<hex> has no dot after the at sign), and a phone number written as +<8 to 15
# digits> with spaces, hyphens or parentheses, as (NXX) NXX-XXXX or as NXX-NXX-XXXX. Digits joined to a word, a dot or
# a plus (a version such as 1.0.0+20261205, a time offset, a revision or a UUID segment) never start a phone number.
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}", re.ASCII)
PHONE = re.compile(
    r"(?<![\w.+])\+[1-9](?:[ ()-]{0,2}[0-9]){7,14}(?![0-9])"
    r"|(?<![\w.(-])\([2-9][0-9]{2}\) ?[0-9]{3}-[0-9]{4}(?![\w-])"
    r"|(?<![\w.(-])[2-9][0-9]{2}-[0-9]{3}-[0-9]{4}(?![\w-])",
    re.ASCII,
)
CONTACT_KINDS = ("email_addresses", "phone_numbers")
CONTACT_LABELS = {"email_addresses": "an email address", "phone_numbers": "a phone number"}
_REGION = re.compile(r"[a-z]+-[a-z]+[0-9]+", re.ASCII)

Sleep = Callable[[float], None]
Clock = Callable[[], datetime]


def utc_clock() -> datetime:
    return datetime.now(UTC)


def check_region(region: str) -> str:
    if not _REGION.fullmatch(region):
        raise ValueError("a region looks like us-central1")
    return region


# The commands. Every one names the project and the region explicitly.


def public_access(project: str, region: str, verb: str) -> Argv:
    """Removes or adds gate's allUsers binding of roles/run.invoker, a setting of the service (no new revision).
    --format=none: gcloud prints no policy (it holds service-account addresses with the project id)."""
    if verb not in (REMOVE, ADD):
        raise ValueError(f"the verb is {REMOVE} or {ADD}")
    return (
        "gcloud",
        "run",
        "services",
        f"{verb}-iam-policy-binding",
        names.GATE,
        f"--member={PUBLIC_MEMBER}",
        f"--role={RUN_INVOKER}",
        f"--region={region}",
        f"--project={project}",
        "--format=none",
        "--quiet",
    )


def gate_policy(project: str, region: str) -> Argv:
    """gate's IAM bindings; parsed in memory, never recorded."""
    return (
        "gcloud",
        "run",
        "services",
        "get-iam-policy",
        names.GATE,
        f"--region={region}",
        f"--project={project}",
        f"--format={IAM_FORMAT}",
    )


def gate_state(project: str, region: str) -> Argv:
    """gate's latest ready and latest created revision and its image, nothing else of the service."""
    return (
        "gcloud",
        "run",
        "services",
        "describe",
        names.GATE,
        f"--region={region}",
        f"--project={project}",
        f"--format={GATE_FORMAT}",
    )


def alert_filter(display_name: str) -> str:
    return f'policy.display_name="{display_name}"'


def list_alerts(project: str, display_name: str) -> Argv:
    """The alerts of the policy, value-free: no alert or policy resource name (they hold the project id)."""
    return (
        "gcloud",
        "monitoring",
        "alerts",
        "list",
        f"--filter={alert_filter(display_name)}",
        f"--project={project}",
        f"--format={ALERT_FORMAT}",
    )


def log_filter(service: str, start: str, end: str) -> str:
    """The structured entries (those with a jsonPayload.build_id) of one service's revisions in the window."""
    return (
        f'resource.type="cloud_run_revision" AND resource.labels.service_name="{service}" '
        f'AND jsonPayload.build_id:* AND timestamp>="{start}" AND timestamp<="{end}"'
    )


def read_logs(project: str, service: str, start: str, end: str) -> Argv:
    """The structured log entries of one service in the window, value-free: only the named fields, never message
    text; the newest LOG_LIMIT entries."""
    if service not in names.SERVICES:
        raise ValueError(f"not a service of the deployment: {service}")
    return (
        "gcloud",
        "logging",
        "read",
        log_filter(service, start, end),
        f"--project={project}",
        f"--limit={LOG_LIMIT}",
        f"--format={LOG_FORMAT}",
    )


# Criterion 3: the contact scan of deploy/.


def contact_lines(text: str) -> dict[str, list[int]]:
    """The numbers of the lines that hold an email address, a phone number or a service-account identity."""
    found: dict[str, list[int]] = {"email_addresses": [], "phone_numbers": [], "service_identities": []}
    for number, line in enumerate(text.splitlines(), start=1):
        addresses = EMAIL.findall(line)
        if any(not address.lower().endswith(SERVICE_IDENTITY_SUFFIX) for address in addresses):
            found["email_addresses"].append(number)
        if any(address.lower().endswith(SERVICE_IDENTITY_SUFFIX) for address in addresses):
            found["service_identities"].append(number)
        if PHONE.search(line):
            found["phone_numbers"].append(number)
    return found


def deploy_files(assignment: Path = ASSIGNMENT) -> tuple[list[str], str]:
    """The git-tracked files under deploy/, relative to the assignment, and how they were listed. Outside a Git
    checkout (git missing, or no file of deploy/ tracked), every file under deploy/ except caches and the ignored
    local secrets."""
    try:
        done = subprocess.run(
            ["git", "-C", str(assignment), "ls-files", "-z", "--", SCAN_ROOT],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        done = None
    if done is not None and done.returncode == 0:
        tracked = sorted(path for path in done.stdout.split("\0") if path)
        if tracked:
            return tracked, "git ls-files"
    walked = []
    for path in sorted((assignment / SCAN_ROOT).rglob("*")):
        relative = path.relative_to(assignment).as_posix()
        if "__pycache__" in path.parts or path.suffix == ".pyc" or relative.startswith(LOCAL_SECRETS):
            continue
        if path.is_file() and not path.is_symlink():
            walked.append(relative)
    return walked, "directory walk (no Git checkout)"


def scan_contacts(assignment: Path, files: Sequence[str]) -> dict[str, Any]:
    """Each line of the text files that holds a contact detail, by file and line only (never the matched text)."""
    scan: dict[str, Any] = {"files_scanned": 0, "not_text": [], "service_identities": []}
    scan.update({kind: [] for kind in CONTACT_KINDS})
    for relative in files:
        path = assignment / relative
        if path.is_symlink() or not path.is_file():
            continue
        try:
            text = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            scan["not_text"].append(relative)
            continue
        scan["files_scanned"] += 1
        for kind, lines in contact_lines(text).items():
            scan[kind].extend({"file": relative, "line": line} for line in lines)
    return scan


def contacts_criterion(scan: Mapping[str, Any]) -> Criterion:
    emails, phones = scan.get("email_addresses") or [], scan.get("phone_numbers") or []
    scanned = int(scan.get("files_scanned") or 0)
    return Criterion(
        "no_contact_details_in_deploy",
        "0 email addresses or phone numbers in the git-tracked text files under deploy/",
        scanned > 0 and not emails and not phones,
        {
            "listing": scan.get("listing"),
            "files_scanned": scanned,
            "email_addresses": len(emails),
            "phone_numbers": len(phones),
            "findings": {"email_addresses": list(emails), "phone_numbers": list(phones)},
            "service_identities_not_counted": list(scan.get("service_identities") or []),
            "not_text": list(scan.get("not_text") or []),
        },
        None if scanned else "no file was scanned",
    )


# Criteria 1 and 2: the uptime check and the alert policy as listed.


def _enum(value: Any) -> str | None:
    """An API enum value (USA_IOWA, MATCHES_JSON_PATH) in the definition file's spelling (usa-iowa)."""
    return str(value).lower().replace("_", "-") if value is not None else None


def listed_matcher(matchers: Any) -> dict[str, Any] | None:
    """The one content matcher of a listed uptime check in the definition file's form, or None."""
    entries = items(matchers)
    if len(entries) != 1:
        return None
    entry = entries[0]
    matcher: dict[str, Any] = {"type": _enum(entry.get("matcher")), "content": entry.get("content")}
    if matcher["type"] == "matches-json-path":
        matcher["json_path"] = dig(entry, "jsonPathMatcher", "jsonPath")
        matcher["json_path_matcher_type"] = _enum(dig(entry, "jsonPathMatcher", "jsonMatcher"))
    return matcher


def definition_view(check: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "path": check["path"],
        "period": f"{int(check['period_minutes']) * 60}s",
        "regions": sorted(str(region) for region in check["regions"]),
        "matcher": dict(check["matcher"]),
    }


def check_rows(listing: Mapping[str, Any], check: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Each listed uptime check of the deployment, compared with the definition."""
    wanted = definition_view(check)
    rows = []
    for view in listing.get("views") or []:
        row = {
            "check_id": view.get("check_id"),
            "display_name": view.get("display_name"),
            "path": view.get("path"),
            "period": view.get("period"),
            "regions": sorted(str(_enum(region)) for region in view.get("regions") or []),
            "matcher": listed_matcher(view.get("content_matchers")),
            "disabled": view.get("disabled"),
        }
        row["equal"] = row["display_name"] == check["display_name"] and all(
            row[key] == wanted[key] for key in UPTIME_KEYS
        )
        rows.append(row)
    return rows


def uptime_criterion(listing: Mapping[str, Any], check: Mapping[str, Any]) -> Criterion:
    clause = (
        "an uptime check of the deployment on a /health path whose listed path, period, regions and matcher equal "
        "deploy/monitoring/uptime-check.json"
    )
    wanted = definition_view(check)
    if listing.get("error"):
        return Criterion(
            "uptime_check_defined", clause, None, {"definition": wanted}, f"not listed: {listing['error']}"
        )
    rows = check_rows(listing, check)
    passed = wanted["path"] == names.HEALTH_PATH and any(row["equal"] for row in rows)
    note = "the Cloud Monitoring API is not enabled, so no uptime check exists" if listing.get("api_disabled") else None
    return Criterion("uptime_check_defined", clause, passed, {"definition": wanted, "listed": rows}, note)


def names_check(filters: Sequence[Any], check_id: str) -> bool:
    """Whether a condition filter reads the check_passed metric of this uptime check."""
    clause = re.compile(r'metric\.label\.check_id\s*=\s*"' + re.escape(check_id) + '"')
    return any(
        isinstance(text, str) and monitoring.CHECK_PASSED_METRIC in text and clause.search(text) is not None
        for text in filters
    )


def policy_row(item: Mapping[str, Any]) -> dict[str, Any]:
    """monitoring.policy_view without the policy's numeric id; its channels are only counted."""
    return {key: value for key, value in monitoring.policy_view(item).items() if key != "policy_id"}


def policy_criterion(listing: Mapping[str, Any], policy: Mapping[str, Any], check_ids: Sequence[str]) -> Criterion:
    clause = (
        "an enabled alert policy of deploy/monitoring/alert-policy.json with at least 1 notification channel whose "
        "condition filter names that uptime check"
    )
    if listing.get("error"):
        return Criterion("alert_policy_with_channel", clause, None, None, f"not listed: {listing['error']}")
    rows = []
    for view in listing.get("views") or []:
        filters = list(view.get("condition_filters") or [])
        rows.append(
            {
                "display_name": view.get("display_name"),
                "enabled": view.get("enabled"),
                "channels": view.get("channels"),
                "condition_filters": filters,
                "names_the_check": any(names_check(filters, check_id) for check_id in check_ids),
            }
        )
    passed = any(
        row["display_name"] == policy["displayName"]
        and row["enabled"] is True
        and isinstance(row["channels"], int)
        and row["channels"] >= 1
        and row["names_the_check"]
        for row in rows
    )
    note = None
    if listing.get("api_disabled"):
        note = "the Cloud Monitoring API is not enabled, so no alert policy exists"
    elif not check_ids:
        note = "no listed uptime check equals the definition"
    return Criterion("alert_policy_with_channel", clause, passed, {"listed": rows, "check_ids": list(check_ids)}, note)


def read_listing(session: Live, argv: Argv, view: Callable[[Mapping[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """The value-free views of the deployment's resources in a monitoring listing, its error and the API state."""
    found, error, disabled = monitoring.parse_listing(session.run(argv))
    return {"views": [view(item) for item in found if monitoring.ours(item)], "error": error, "api_disabled": disabled}


# Criterion 4: gate's revisions and image.


GATE_KEYS = ("latest_ready_revision", "latest_created_revision", "image_path", "image_digest")


def gate_snapshot(data: Any, error: str | None) -> dict[str, Any]:
    """gate's revisions and image; the image reference is kept as its path and its digest apart, which together
    equal the reference, so that no at sign enters the record."""
    ready = dig(data, "status", "latestReadyRevisionName")
    created = dig(data, "status", "latestCreatedRevisionName")
    image = dig(data, "spec", "template", "spec", "containers", 0, "image")
    path, _, digest = image.partition("@") if isinstance(image, str) else ("", "", "")
    return {
        "read": error is None and isinstance(ready, str) and isinstance(image, str),
        "error": error,
        "latest_ready_revision": ready,
        "latest_created_revision": created,
        "image_path": path or None,
        "image_digest": digest or None,
    }


def gate_criterion(before: Mapping[str, Any], after: Mapping[str, Any]) -> Criterion:
    clause = "no new revision and no image change for gate across the drill (latest ready and created revision, image)"
    measured: dict[str, Any] = {"before": dict(before), "after": dict(after)}
    if not (before.get("read") and after.get("read")):
        return Criterion("gate_unchanged", clause, None, measured, "gate was not read both before and after")
    unchanged = {key: before.get(key) == after.get(key) for key in GATE_KEYS}
    measured["unchanged"] = unchanged
    return Criterion("gate_unchanged", clause, all(unchanged.values()), measured)


# Criterion 5: gate's public access.


def all_users_invoker(policy: Any) -> bool:
    """Whether allUsers holds roles/run.invoker in an IAM policy (only this boolean is ever kept)."""
    return any(
        binding.get("role") == RUN_INVOKER
        and isinstance(binding.get("members"), list)
        and PUBLIC_MEMBER in binding["members"]
        for binding in items(dig(policy, "bindings"))
    )


def read_public(session: Live, project: str, region: str) -> dict[str, Any]:
    """Whether gate is public, read from its IAM policy in memory. Neither the policy nor the command's error output
    is kept: a policy holds members and an etag, and an error may name an account."""
    outcome = session.run(gate_policy(project, region), keep_error=False)
    if not outcome.ok:
        return {"read": False, "public": None, "error": f"exit status {outcome.returncode}"}
    try:
        policy = json.loads(outcome.stdout or "null")
    except ValueError:
        return {"read": False, "public": None, "error": "the policy is not JSON"}
    if not isinstance(policy, Mapping):
        return {"read": False, "public": None, "error": "the policy is not a JSON object"}
    return {"read": True, "public": all_users_invoker(policy), "error": None}


def public_criterion(before: Mapping[str, Any], window: Mapping[str, Any]) -> Criterion:
    clause = (
        "gate is public before the drill, not public after the binding is removed and public after it is added back"
    )
    if not window.get("induced"):
        return Criterion("public_access_restored", clause, None, {"before": before.get("public")}, "not induced")
    during, after = window.get("public_during") or {}, window.get("public_after") or {}
    measured = {"before": before.get("public"), "during": during.get("public"), "after": after.get("public")}
    passed = measured["before"] is True and measured["during"] is False and measured["after"] is True
    note = None
    if measured["after"] is not True:
        note = "gate is not public after the restore: run the restore command printed on standard error"
    elif measured["during"] is not False:
        note = "gate was not read as closed after the removal"
    return Criterion("public_access_restored", clause, passed, measured, note)


# Criterion 6: the incident.


def alert_view(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "state": item.get("state"),
        "open_time": item.get("openTime"),
        "close_time": item.get("closeTime"),
        "policy": dig(item, "policy", "displayName"),
    }


def read_alerts(session: Live, argv: Argv, display_name: str) -> tuple[list[dict[str, Any]], str | None]:
    """The alerts of the policy (state and times only), or the reason they could not be read."""
    data, error = session.json(argv)
    if error is not None:
        return [], error
    if not isinstance(data, list):
        return [], "the alerts listing is not a JSON list"
    return [view for view in (alert_view(item) for item in items(data)) if view["policy"] == display_name], None


def opened_since(alert: Mapping[str, Any], moment: datetime) -> bool:
    opened = parse_time(alert.get("open_time"))
    return opened is not None and opened >= moment


def closed_after(alert: Mapping[str, Any], opened_from: datetime, restored: datetime) -> bool:
    closed = parse_time(alert.get("close_time"))
    return (
        opened_since(alert, opened_from) and alert.get("state") == CLOSED and closed is not None and closed > restored
    )


def incident_note(window: Mapping[str, Any]) -> str:
    for key in ("interrupted", "error"):
        if window.get(key):
            return f"the drill stopped: {window[key]}"
    if not window.get("removed_at"):
        return f"gate's public access was not removed (exit status {window.get('removal_exit_status')})"
    if window.get("still_public"):
        return "gate was still public after the removal, so the drill did not wait for an incident"
    if not dig(window, "restore", "passed"):
        return "gate's public access could not be restored"
    if not dig(window, "open_wait", "seen"):
        return f"no incident of the policy opened within {window.get('open_timeout_minutes'):g} minutes"
    if dig(window, "close_wait", "timed_out"):
        return f"the incident did not close within {window.get('close_timeout_minutes'):g} minutes of the restore"
    return "no alert of the policy opened after the failure and closed after the restore"


def incident_criterion(window: Mapping[str, Any]) -> Criterion:
    clause = (
        "an alert of the policy opened at or after gate's public access was removed, and is CLOSED with a close time "
        "after it was restored"
    )
    if not window.get("induced"):
        reasons = "; ".join(window.get("not_induced_because") or []) or "unknown"
        return Criterion("incident_opened_and_closed", clause, None, None, f"the failure was not induced: {reasons}")
    removed_at, restored_at = parse_time(window.get("removed_at")), parse_time(window.get("restored_at"))
    alerts = list(window.get("alerts") or [])
    matching = (
        [alert for alert in alerts if closed_after(alert, removed_at, restored_at)]
        if removed_at is not None and restored_at is not None
        else []
    )
    measured = {
        "removed_at": window.get("removed_at"),
        "restored_at": window.get("restored_at"),
        "alert": matching[0] if matching else None,
        "alerts_listed": len(alerts),
    }
    passed = bool(matching)
    return Criterion("incident_opened_and_closed", clause, passed, measured, None if passed else incident_note(window))


def wait_for_alert(
    session: Live,
    window: dict[str, Any],
    key: str,
    accept: Callable[[Mapping[str, Any]], bool],
    *,
    display_name: str,
    deadline: datetime,
    sleep: Sleep,
    clock: Clock,
    poll_seconds: float,
) -> bool:
    """Polls the alerts of the policy until one is accepted or the deadline passes; the progress and the last
    successful listing stay in the window, so an interrupt keeps them."""
    progress: dict[str, Any] = {"deadline": iso(deadline), "polls": 0, "seen": False, "last_error": None}
    window[key] = progress
    argv = list_alerts(session.project, display_name)
    while True:
        alerts, error = read_alerts(session, argv, display_name)
        progress["polls"] += 1
        if error is None:
            window["alerts"] = alerts
            hit = next((alert for alert in alerts if accept(alert)), None)
            if hit is not None:
                progress.update(seen=True, seen_at=iso(clock()), alert=hit)
                return True
        else:
            progress["last_error"] = error
        if clock() >= deadline:
            progress["timed_out"] = True
            return False
        sleep(poll_seconds)


def restore_public_access(session: Live, region: str, *, sleep: Sleep, clock: Clock) -> dict[str, Any]:
    """Adds gate's allUsers binding of roles/run.invoker back, with up to RESTORE_ATTEMPTS attempts; an interrupt or
    an error of one attempt goes on to the next. When every attempt failed, gate stays closed to the public, and the
    command to run by hand goes to standard error."""
    argv = public_access(session.project, region, ADD)
    attempts: list[dict[str, Any]] = []
    for attempt in range(1, RESTORE_ATTEMPTS + 1):
        try:
            requested = clock()
            outcome = session.run(argv, keep_error=False)
            attempts.append({"attempt": attempt, "requested": iso(requested), "exit_status": outcome.returncode})
            if outcome.ok:
                return {"passed": True, "restored_at": iso(clock()), "attempts": attempts}
            if attempt < RESTORE_ATTEMPTS:
                sleep(RESTORE_PAUSE_SECONDS)
        except KeyboardInterrupt:
            attempts.append({"attempt": attempt, "interrupted": True})
        except Exception as error:
            attempts.append({"attempt": attempt, "error": type(error).__name__})
    print(f"gate stays closed to the public until this command is run: {shown(argv)}", file=sys.stderr)
    return {"passed": False, "restored_at": None, "attempts": attempts}


def _read_public_after(session: Live, region: str) -> dict[str, Any]:
    try:
        return read_public(session, session.project, region)
    except KeyboardInterrupt:
        return {"read": False, "public": None, "error": "interrupted"}
    except Exception as error:
        return {"read": False, "public": None, "error": type(error).__name__}


def induce_and_recover(
    session: Live,
    region: str,
    display_name: str,
    *,
    open_timeout: timedelta,
    close_timeout: timedelta,
    sleep: Sleep,
    clock: Clock,
    poll_seconds: float,
) -> dict[str, Any]:
    """Removes gate's public access, waits for the incident, restores the access in a finally, then waits for the
    incident to close. Returns the window: the times, the public reads, the waits, the restore and the last listing of
    the alerts."""
    window: dict[str, Any] = {
        "induced": True,
        "open_timeout_minutes": open_timeout.total_seconds() / 60,
        "close_timeout_minutes": close_timeout.total_seconds() / 60,
        "alerts": [],
    }
    removed_at: datetime | None = None
    try:
        window["removal_requested"] = iso(clock())
        outcome = session.run(public_access(session.project, region, REMOVE), keep_error=False)
        window["removal_exit_status"] = outcome.returncode
        if outcome.ok:
            removed_at = clock()
            window["removed_at"] = iso(removed_at)
            window["public_during"] = read_public(session, session.project, region)
            if window["public_during"]["public"] is True:
                window["still_public"] = True
            else:
                since: datetime = removed_at
                wait_for_alert(
                    session,
                    window,
                    "open_wait",
                    lambda alert: opened_since(alert, since),
                    display_name=display_name,
                    deadline=since + open_timeout,
                    sleep=sleep,
                    clock=clock,
                    poll_seconds=poll_seconds,
                )
    except KeyboardInterrupt:
        window["interrupted"] = "interrupted while gate was closed to the public"
    except Exception as error:
        window["error"] = f"{type(error).__name__} while gate was closed to the public"
    finally:
        window["restore"] = restore_public_access(session, region, sleep=sleep, clock=clock)
        window["restored_at"] = window["restore"]["restored_at"]
        window["public_after"] = _read_public_after(session, region)
    restored_at = parse_time(window["restored_at"])
    stopped = window.get("interrupted") or window.get("error")
    if removed_at is None or restored_at is None or stopped or not dig(window, "open_wait", "seen"):
        return window
    opened_from: datetime = removed_at
    restored: datetime = restored_at
    try:
        wait_for_alert(
            session,
            window,
            "close_wait",
            lambda alert: closed_after(alert, opened_from, restored),
            display_name=display_name,
            deadline=restored + close_timeout,
            sleep=sleep,
            clock=clock,
            poll_seconds=poll_seconds,
        )
    except KeyboardInterrupt:
        window["interrupted"] = "interrupted while waiting for the incident to close (public access was restored)"
    except Exception as error:
        window["error"] = f"{type(error).__name__} while waiting for the incident to close"
    return window


# Criterion 7: the structured logs of the three services.


def log_row(entry: Mapping[str, Any]) -> dict[str, Any]:
    """The value-free view of one log entry: the named fields only."""
    return {
        "severity": entry.get("severity"),
        "timestamp": entry.get("timestamp"),
        "service_name": dig(entry, "resource", "labels", "service_name"),
        "revision": dig(entry, "resource", "labels", "revision_name"),
        "build_id": dig(entry, "jsonPayload", "build_id"),
        "service_field": dig(entry, "jsonPayload", "service"),
    }


def read_service_logs(session: Live, service: str, start: str, end: str) -> dict[str, Any]:
    """The rows of one service's structured entries in the window, or the reason they could not be read."""
    data, error = session.json(read_logs(session.project, service, start, end))
    if error is not None:
        return {"rows": [], "error": error}
    if not isinstance(data, list):
        return {"rows": [], "error": "the log listing is not a JSON list"}
    return {"rows": [log_row(entry) for entry in items(data)], "error": None}


def _distinct(rows: Sequence[Mapping[str, Any]], key: str) -> list[str]:
    return sorted({str(row[key]) for row in rows if row.get(key) is not None})


def logs_criterion(
    logs: Mapping[str, Mapping[str, Any]], expected: Mapping[str, str], window: Mapping[str, Any]
) -> Criterion:
    clause = (
        "for each of desk, gate and counterparty, at least 1 log entry in the drill window whose severity is set and "
        "whose jsonPayload.build_id equals the release-candidate build id"
    )
    per_service: dict[str, Any] = {}
    unread: list[str] = []
    for service in names.SERVICES:
        image = names.IMAGE_OF_SERVICE[service]
        read = logs.get(service) or {"rows": [], "error": "not read"}
        rows = [row for row in read.get("rows") or [] if row.get("service_name") == service]
        wanted = expected.get(image)
        matching = [
            row
            for row in rows
            if row.get("severity") in SET_SEVERITIES and wanted is not None and row.get("build_id") == wanted
        ]
        if read.get("error"):
            unread.append(image)
        per_service[image] = {
            "error": read.get("error"),
            "entries_read": len(rows),
            "matching": len(matching),
            "expected_build_id": wanted,
            "build_ids_seen": _distinct(rows, "build_id"),
            "severities_seen": _distinct(rows, "severity"),
            "revisions_seen": _distinct(rows, "revision"),
            "service_fields_seen": _distinct(rows, "service_field"),
            "earliest_matching": matching[-1]["timestamp"] if matching else None,
        }
    measured = {"window": dict(window), "services": per_service}
    missing = [image for image in names.IMAGE_OF_SERVICE.values() if image not in expected]
    if missing:
        absent = f"no expected build id was given for {', '.join(missing)} (--build-id): the entries are only reported"
        return Criterion("structured_logs", clause, None, measured, absent)
    if unread:
        return Criterion("structured_logs", clause, None, measured, f"the logs of {', '.join(unread)} were not read")
    short = [image for image, row in per_service.items() if row["matching"] < 1]
    note = f"no matching structured entry for {', '.join(short)}" if short else None
    return Criterion("structured_logs", clause, not short, measured, note)


def parse_build_ids(values: Sequence[str]) -> dict[str, str]:
    """The expected build id per image name from --build-id values: one ID for all three services, or SERVICE=ID per
    image name (desk, gate, counterparty), not both. Raises ValueError on a malformed or repeated value."""
    images = tuple(names.IMAGE_OF_SERVICE.values())
    found: dict[str, str] = {}
    for value in values:
        image, sep, build_id = value.rpartition("=")
        if not _BUILD_ID.fullmatch(build_id):
            raise ValueError("a build id is 1 to 80 characters of letters, digits and ._:+-")
        targets = (image,) if sep else images
        if sep and image not in images:
            raise ValueError(f"--build-id SERVICE=ID names one of {', '.join(images)}")
        for target in targets:
            if target in found:
                raise ValueError(f"the build id of {target} is given twice")
            found[target] = build_id
    return found


def precondition_failures(
    uptime: Criterion,
    policy: Criterion,
    alerts: Sequence[Mapping[str, Any]],
    alerts_error: str | None,
    before: Mapping[str, Any],
    public: Mapping[str, Any],
) -> list[str]:
    """Why the failure must not be induced; empty when the drill may go on."""
    reasons = [f"{criterion.id} did not pass" for criterion in (uptime, policy) if criterion.passed is not True]
    if alerts_error is not None:
        reasons.append("the alerts of the policy could not be listed")
    elif any(alert.get("state") == OPEN for alert in alerts):
        reasons.append("an incident of the policy is open already")
    if not before.get("read"):
        reasons.append("gate's revisions and image could not be read")
    if not public.get("read"):
        reasons.append("gate's IAM policy could not be read")
    elif public.get("public") is not True:
        reasons.append("gate is not public (allUsers does not hold roles/run.invoker), so it is never touched")
    return reasons


def run_drill(
    session: Live,
    *,
    region: str,
    check: Mapping[str, Any],
    policy: Mapping[str, Any],
    scan: Mapping[str, Any],
    open_timeout: timedelta,
    close_timeout: timedelta,
    sleep: Sleep,
    clock: Clock,
    poll_seconds: float = POLL_SECONDS,
    build_ids: Mapping[str, str] | None = None,
    log_since: datetime | None = None,
) -> tuple[list[Criterion], dict[str, Any]]:
    """The live drill: the reads, the induced failure when the preconditions hold, the structured log entries of the
    window, and the seven criteria."""
    project = session.project
    display_name = str(policy["displayName"])
    drill_start = clock()
    observations: dict[str, Any] = {"region": region, "poll_seconds": poll_seconds}
    observations["uptime_checks"] = read_listing(
        session, monitoring.list_uptime_checks(project), monitoring.uptime_view
    )
    observations["alert_policies"] = read_listing(session, monitoring.list_alert_policies(project), policy_row)
    uptime = uptime_criterion(observations["uptime_checks"], check)
    check_ids = [str(row["check_id"]) for row in check_rows(observations["uptime_checks"], check) if row["equal"]]
    alert_policy = policy_criterion(observations["alert_policies"], policy, check_ids)
    alerts, alerts_error = read_alerts(session, list_alerts(project, display_name), display_name)
    observations["alerts_before"] = {
        "listed": len(alerts),
        "open": sum(alert.get("state") == OPEN for alert in alerts),
        "error": alerts_error,
    }
    before = gate_snapshot(*session.json(gate_state(project, region)))
    public_before = read_public(session, project, region)
    observations["public_before"] = public_before
    reasons = precondition_failures(uptime, alert_policy, alerts, alerts_error, before, public_before)
    if reasons:
        window: dict[str, Any] = {"induced": False, "not_induced_because": reasons}
    else:
        window = induce_and_recover(
            session,
            region,
            display_name,
            open_timeout=open_timeout,
            close_timeout=close_timeout,
            sleep=sleep,
            clock=clock,
            poll_seconds=poll_seconds,
        )
    observations["window"] = window
    after = gate_snapshot(*session.json(gate_state(project, region)))
    log_window = {
        "start": iso(log_since or drill_start),
        "end": iso(clock()),
        "starts_at": "--log-since" if log_since is not None else "the drill's start",
    }
    logs = {
        service: read_service_logs(session, service, log_window["start"], log_window["end"])
        for service in names.SERVICES
    }
    criteria = [
        uptime,
        alert_policy,
        contacts_criterion(scan),
        gate_criterion(before, after),
        public_criterion(public_before, window),
        incident_criterion(window),
        logs_criterion(logs, build_ids or {}, log_window),
    ]
    return criteria, observations


def current_scan(assignment: Path = ASSIGNMENT) -> dict[str, Any]:
    files, listing = deploy_files(assignment)
    return {"listing": listing, **scan_contacts(assignment, files)}


def plan_lines(project: str, region: str, display_name: str, open_minutes: float, close_minutes: float) -> list[str]:
    alerts = shown(list_alerts(project, display_name))
    policy = shown(gate_policy(project, region))
    return [
        "# T-DEP-04 incident drill (dry run: nothing runs). Precondition: no case is running.",
        "# 1. scan the git-tracked text files under deploy/ for email addresses and phone numbers (offline):",
        "python3 -m evals.release.incident_drill static",
        "# 2. read the uptime checks and the alert policies (value-free formats):",
        shown(monitoring.list_uptime_checks(project)),
        shown(monitoring.list_alert_policies(project)),
        "# 3. no incident of the policy may be open; read gate's revisions and image, and whether gate is public:",
        alerts,
        shown(gate_state(project, region)),
        policy,
        "# 4. induce the failure (a setting of the service: no new revision), then expect gate not public:",
        shown(public_access(project, region, REMOVE)),
        policy,
        f"# 5. every {POLL_SECONDS:g} s for at most {open_minutes:g} minutes, until an alert opened at or after "
        "<t-removed>:",
        alerts,
        f"# 6. always (finally: error, timeout, interrupt), up to {RESTORE_ATTEMPTS} attempts; then expect public:",
        shown(public_access(project, region, ADD)),
        policy,
        f"# 7. every {POLL_SECONDS:g} s for at most {close_minutes:g} minutes, until that alert is CLOSED with a "
        "closeTime after <t-restored>:",
        alerts,
        "# 8. read gate's revisions and image again:",
        shown(gate_state(project, region)),
        "# 9. read the structured log entries of each service in the window (value-free format, no message text):",
        *(shown(read_logs(project, service, "<t-start>", "<t-end>")) for service in names.SERVICES),
    ]


def check_log_since(text: str, now: datetime) -> datetime:
    """The start of the log window from --log-since: an RFC 3339 time with its offset, not in the future and at most
    MAX_LOG_LOOKBACK before now."""
    moment = parse_time(text)
    if moment is None or not _OFFSET_END.search(text.strip()):
        raise ValueError("--log-since is an RFC 3339 time with its offset, such as 2026-12-05T18:00:00Z")
    if moment > now or now - moment > MAX_LOG_LOOKBACK:
        raise ValueError("--log-since lies in the past, at most 24 hours before now")
    return moment


def _minutes(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number of minutes: {text!r}") from None
    if not 0 < value <= MAX_TIMEOUT_MINUTES:
        raise argparse.ArgumentTypeError(f"a timeout is more than 0 and at most {MAX_TIMEOUT_MINUTES:g} minutes")
    return value


def main(
    argv: Sequence[str] | None = None, *, live: Live | None = None, sleep: Sleep = time.sleep, clock: Clock = utc_clock
) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["static"]:
        return static_main(arguments[1:])
    parser = argparse.ArgumentParser(
        prog="python3 -m evals.release.incident_drill", description=__doc__.splitlines()[0]
    )
    parser.add_argument("--project", required=True, help="id of the Assignment 4 project (never stored)")
    parser.add_argument("--region", default=names.REGION, help=f"gate's region (default {names.REGION})")
    parser.add_argument("--live", action="store_true", help="run the drill; without it the plan is printed")
    parser.add_argument("--out", type=Path, help="the new JSON file of the result (with --live)")
    parser.add_argument("--open-timeout", type=_minutes, default=OPEN_TIMEOUT_MINUTES, metavar="MIN")
    parser.add_argument("--close-timeout", type=_minutes, default=CLOSE_TIMEOUT_MINUTES, metavar="MIN")
    parser.add_argument(
        "--build-id",
        action="append",
        default=[],
        metavar="[SERVICE=]ID",
        help="the release-candidate record's build id, for all three services or per image name (repeatable)",
    )
    parser.add_argument("--log-since", metavar="TIME", help="start the log window earlier: an RFC 3339 time (UTC)")
    args = parser.parse_args(arguments)
    try:
        names.check_project_id(args.project)
        check_region(args.region)
        check = monitoring.load_uptime_check()
        policy = monitoring.load_alert_policy(check=check)
        build_ids = parse_build_ids(args.build_id)
        log_since = check_log_since(args.log_since, clock()) if args.log_since is not None else None
    except ValueError as error:
        parser.error(str(error))
    if args.out is not None and not args.live:
        parser.error("--out belongs to --live")
    if not args.live:
        lines = plan_lines(args.project, args.region, policy["displayName"], args.open_timeout, args.close_timeout)
        print("\n".join(lines))
        return 0
    if args.out is None or args.out.exists():
        parser.error("a live run needs a new --out file")
    session = live or Live(project=args.project, runner=SubprocessRunner(cwd=ASSIGNMENT))
    criteria, observations = run_drill(
        session,
        region=args.region,
        check=check,
        policy=policy,
        scan=current_scan(),
        open_timeout=timedelta(minutes=args.open_timeout),
        close_timeout=timedelta(minutes=args.close_timeout),
        sleep=sleep,
        clock=clock,
        build_ids=build_ids,
        log_since=log_since,
    )
    outcome = result(
        CHECK,
        SUBCOMMAND,
        criteria,
        method=(
            "drill: value-free listings of the uptime checks, the alert policies and the alerts of the policy; gate's "
            "allUsers binding of roles/run.invoker removed and added back; whether gate is public read before, during "
            "and after; gate's revisions and image before and after; the structured log entries of the three services "
            "in the window, value-free (no message text)"
        ),
        out_of_scope=OUT_OF_SCOPE,
        precondition=PRECONDITION,
        observations=observations,
        reads_made=session.reads,
    )
    try:
        write_result(args.out, outcome, session)
    except (OSError, CredentialShapeError, LiveCheckError) as error:
        print(f"the result could not be written: {type(error).__name__}", file=sys.stderr)
        return 1
    print(f"{CHECK}: {'passed' if outcome['passed'] else 'did not pass'}")
    return 0 if outcome["passed"] else 1


def static_main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m evals.release.incident_drill static",
        description="the contact scan of the git-tracked text files under deploy/, offline",
    )
    parser.add_argument("--out", type=Path, help="a new JSON file for the result")
    args = parser.parse_args(argv)
    if args.out is not None and args.out.exists():
        parser.error("the output file exists; give a new path")
    scan = current_scan()
    criterion = contacts_criterion(scan)
    for kind in CONTACT_KINDS:
        for finding in scan[kind]:
            print(f"{finding['file']}:{finding['line']}: {CONTACT_LABELS[kind]}")
    print(
        f"{scan['files_scanned']} files scanned ({scan['listing']}): {len(scan['email_addresses'])} email addresses, "
        f"{len(scan['phone_numbers'])} phone numbers"
    )
    if args.out is not None:
        record = result(
            CHECK,
            STATIC_SUBCOMMAND,
            [criterion],
            method="static scan of the git-tracked text files under deploy/; findings by file and line only",
            out_of_scope=STATIC_OUT_OF_SCOPE,
        )
        try:
            write_record(args.out, record, project_redactor("<no-project>", None))
        except (OSError, CredentialShapeError) as error:
            print(f"the result could not be written: {type(error).__name__}", file=sys.stderr)
            return 1
    return 0 if criterion.passed else 1


if __name__ == "__main__":
    sys.exit(main())
