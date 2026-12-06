"""Monitoring as code: the uptime check and the alert policy of the deployment (M10; prepares check T-DEP-04).

    python -m deploy.cloud.monitoring --project ID [--channel ID] [--enable-api] [--delete] [--live] [--record FILE]

The definitions are files: deploy/monitoring/uptime-check.json (schema a4-uptime-check/1, one uptime check on the
health endpoint of a public service; counterparty is private, so the check targets desk or gate) and
deploy/monitoring/alert-policy.json (an AlertPolicy of the Cloud Monitoring API whose one condition opens an
incident when the uptime check fails from more than one region and closes it when the check passes again). Neither
file holds a host, a project id or a notification channel: the URL of the service is read at run time
(`gcloud run services describe --format=value(status.url)`), the uptime check's id replaces {check-id} in the policy's
filter after the check exists, and the notification channel is given at run time by its id (--channel, the last part
of its resource name, which the owner creates in the console). The channel is never written to a record or printed.

A run creates what is missing: the uptime check, then the policy with the channel. A resource of the same display name
that exists already is kept; a kept policy whose filter names another check fails the run (delete first, then create
again). --delete removes every alert policy and uptime check of the deployment (display name csci599-a4-... or label
app=csci599-a4), the policies first because a policy refers to its check; deleting and creating again is also how
the check is paused for a run that needs the services idle, since the files define everything it had. --enable-api
first enables monitoring.googleapis.com, which deploy/cloud/commands.py APIS does not list: enabling it is a change
of the shared project and the owner's decision, as is creating the resources (an uptime check on a public service
also wakes it every period, which matters to the runs that need the services scaled to zero).

Dry run is the default and prints every command with placeholders; --live acts and is the owner's to start. With
--record a live run writes its journal, schema a4-monitoring-record/1, to a new file: value-free views of the
resources (names, periods, regions, matchers, labels, the number of channels), the commands with the host and the
channel masked, and the project id and long digit runs redacted. Exit status: 0 when every step passed (or a dry run
printed its commands), 1 when one did not, 2 for wrong arguments. The live check of T-DEP-04 (incident opened and
closed in the drill window) lives under evals/release/; this module has not been run against the cloud yet.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from deploy import build_context

from . import commands, names
from .commands import Argv
from .records import CredentialShapeError, project_redactor, utc_now, write_record
from .runner import Outcome, Runner, SubprocessRunner, shown

SCHEMA = "a4-monitoring-record/1"
UPTIME_SCHEMA = "a4-uptime-check/1"
DEFINITIONS = build_context.ASSIGNMENT_DIR / "deploy" / "monitoring"
UPTIME_FILE = DEFINITIONS / "uptime-check.json"
POLICY_FILE = DEFINITIONS / "alert-policy.json"
MONITORING_API = "monitoring.googleapis.com"
CHECK_ID_PLACEHOLDER = "{check-id}"
HOST_PLACEHOLDER = "{service-host}"
CHANNEL_PLACEHOLDER = "<channel>"
CHECK_PASSED_METRIC = "monitoring.googleapis.com/uptime_check/check_passed"
PUBLIC_SERVICES = (names.DESK, names.GATE)
PERIODS_MINUTES = (1, 5, 10, 15)
REGIONS = ("usa-oregon", "usa-virginia", "usa-iowa", "europe", "south-america", "asia-pacific")
MIN_REGIONS = 3
STATUS_CLASSES = ("1xx", "2xx", "3xx", "4xx", "5xx", "any")
MATCHER_TYPES = ("contains-string", "matches-regex", "matches-json-path")
JSON_PATH_MATCHER_TYPES = ("exact-match", "regex-match")
UPTIME_KEYS = frozenset(
    {
        "schema",
        "description",
        "display_name",
        "service",
        "resource_type",
        "protocol",
        "port",
        "request_method",
        "validate_ssl",
        "path",
        "status_classes",
        "period_minutes",
        "timeout_seconds",
        "regions",
        "matcher",
        "user_labels",
    }
)
UPTIME_FORMAT = (
    "json(name,displayName,period,timeout,selectedRegions,checkerType,disabled,userLabels,monitoredResource.type,"
    "httpCheck.path,httpCheck.port,httpCheck.useSsl,httpCheck.validateSsl,httpCheck.requestMethod,"
    "httpCheck.acceptedResponseStatusCodes,contentMatchers)"
)
POLICY_FORMAT = (
    "json(name,displayName,enabled,combiner,severity,userLabels,conditions,alertStrategy,notificationChannels)"
)
API_DISABLED_MARKERS = ("SERVICE_DISABLED", "has not been used in project", "not enabled on project")
_DISPLAY_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)
_CHANNEL_ID = re.compile(r"[0-9]{1,32}", re.ASCII)
_DURATION = re.compile(r"([0-9]+)s", re.ASCII)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}", re.ASCII)
_PHONE = re.compile(
    r"\+[0-9][0-9 ().-]{6,}[0-9]|\([0-9]{3}\) ?[0-9]{3}-[0-9]{4}|\b[0-9]{3}-[0-9]{3}-[0-9]{4}\b", re.ASCII
)


class DefinitionError(ValueError):
    """A definition file under deploy/monitoring/ breaks a rule of this module."""


def contact_details(text: str) -> list[str]:
    """The kinds of contact detail in a text (an email address, a phone number); a definition holds none."""
    found = []
    if _EMAIL.search(text):
        found.append("an email address")
    if _PHONE.search(text):
        found.append("a phone number")
    return found


def _read(path: Path) -> tuple[str, Any]:
    try:
        text = path.read_text(encoding="ascii")
        return text, json.loads(text)
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise DefinitionError(f"{path.name}: unreadable ({type(error).__name__})") from error


def _require(ok: bool, path: Path, rule: str) -> None:
    if not ok:
        raise DefinitionError(f"{path.name}: {rule}")


def _seconds(text: Any) -> int | None:
    match = _DURATION.fullmatch(text) if isinstance(text, str) else None
    return int(match.group(1)) if match else None


def load_uptime_check(path: Path = UPTIME_FILE) -> dict[str, Any]:
    """The uptime check definition, validated; DefinitionError names the first rule it breaks."""
    text, check = _read(path)
    if not isinstance(check, dict):
        raise DefinitionError(f"{path.name}: the file holds one JSON object")
    _require(set(check) <= UPTIME_KEYS and UPTIME_KEYS - {"description"} <= set(check), path, "unknown or missing keys")
    _require(check["schema"] == UPTIME_SCHEMA, path, f"schema is {UPTIME_SCHEMA}")
    display = check["display_name"]
    _require(
        isinstance(display, str) and display.startswith(f"{names.PREFIX}-") and bool(_DISPLAY_NAME.fullmatch(display)),
        path,
        f"display_name is lowercase, hyphenated and starts with {names.PREFIX}-",
    )
    _require(check["service"] in PUBLIC_SERVICES, path, "service is desk or gate (counterparty is private)")
    _require(check["resource_type"] == "uptime-url", path, "resource_type is uptime-url")
    _require(check["protocol"] == "https" and check["port"] == 443, path, "the check uses HTTPS on port 443")
    _require(check["request_method"] == "get" and check["validate_ssl"] is True, path, "a GET that validates TLS")
    _require(check["path"] == names.HEALTH_PATH, path, f"path is {names.HEALTH_PATH}")
    classes = check["status_classes"]
    _require(
        isinstance(classes, list) and bool(classes) and set(classes) <= set(STATUS_CLASSES), path, "status classes"
    )
    _require(check["period_minutes"] in PERIODS_MINUTES, path, f"period_minutes is one of {PERIODS_MINUTES}")
    timeout = check["timeout_seconds"]
    _require(isinstance(timeout, int) and 1 <= timeout <= 60, path, "timeout_seconds is 1 to 60")
    regions = check["regions"]
    _require(
        isinstance(regions, list) and len(set(regions)) == len(regions) >= MIN_REGIONS and set(regions) <= set(REGIONS),
        path,
        f"regions are at least {MIN_REGIONS} distinct checker regions",
    )
    matcher = check["matcher"]
    _require(isinstance(matcher, dict) and matcher.get("type") in MATCHER_TYPES, path, "a known matcher type")
    _require(isinstance(matcher.get("content"), str) and bool(matcher["content"]), path, "the matcher has content")
    if matcher["type"] == "matches-json-path":
        _require(
            isinstance(matcher.get("json_path"), str)
            and matcher["json_path"].startswith("$.")
            and matcher.get("json_path_matcher_type") in JSON_PATH_MATCHER_TYPES,
            path,
            "a JSON path matcher names its path and its match type",
        )
        # The Monitoring API parses a JSON path matcher's content as a JSON value ("Unable to parse
        # 'required_content' as JSON value"), so a string is quoted: "\"ok\"" (ADR 0167).
        _require(_json_value(matcher["content"]), path, "a JSON path matcher's content is a JSON value")
    else:
        _require(set(matcher) == {"type", "content"}, path, "only a JSON path matcher has a path")
    _require(check["user_labels"] == names.LABELS, path, f"user_labels are {names.LABEL_KEY}={names.LABEL_VALUE}")
    _require(not contact_details(text), path, "no email address or phone number")
    return check


def _json_value(text: str) -> bool:
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def _conditions(policy: Mapping[str, Any]) -> list[Any]:
    conditions = policy.get("conditions")
    return conditions if isinstance(conditions, list) else []


def load_alert_policy(path: Path = POLICY_FILE, check: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The alert policy definition, validated against the uptime check; DefinitionError names the broken rule."""
    text, policy = _read(path)
    check = check if check is not None else load_uptime_check()
    if not isinstance(policy, dict):
        raise DefinitionError(f"{path.name}: the file holds one JSON object")
    _require("name" not in policy, path, "no resource name (the API assigns it)")
    _require("notificationChannels" not in policy, path, "no channel: it is given at run time, by reference")
    display = policy.get("displayName")
    _require(isinstance(display, str) and display.startswith(f"{names.PREFIX}-"), path, "displayName is csci599-a4-*")
    _require(policy.get("userLabels") == names.LABELS, path, f"userLabels are {names.LABEL_KEY}={names.LABEL_VALUE}")
    _require(policy.get("enabled") is True, path, "the policy is enabled")
    conditions = _conditions(policy)
    _require(len(conditions) == 1 and isinstance(conditions[0], dict), path, "exactly one condition")
    threshold = conditions[0].get("conditionThreshold")
    _require(isinstance(threshold, dict), path, "the condition is a threshold on the uptime check")
    condition_filter = threshold.get("filter")
    _require(
        isinstance(condition_filter, str)
        and condition_filter.count(CHECK_ID_PLACEHOLDER) == 1
        and f'metric.type="{CHECK_PASSED_METRIC}"' in condition_filter,
        path,
        f"the filter reads {CHECK_PASSED_METRIC} of the check {CHECK_ID_PLACEHOLDER}",
    )
    aggregations = threshold.get("aggregations")
    _require(isinstance(aggregations, list) and len(aggregations) == 1, path, "one aggregation")
    alignment = _seconds(aggregations[0].get("alignmentPeriod"))
    _require(
        alignment is not None and alignment > int(check["period_minutes"]) * 60,
        path,
        "the alignment period is longer than the check period, so every window holds a result",
    )
    strategy = policy.get("alertStrategy")
    prompts = strategy.get("notificationPrompts") if isinstance(strategy, dict) else None
    _require(
        isinstance(prompts, list) and {"OPENED", "CLOSED"} <= set(prompts), path, "notified on opening and closing"
    )
    _require(not contact_details(text), path, "no email address or phone number")
    return policy


def enable_api(project: str) -> Argv:
    return ("gcloud", "services", "enable", MONITORING_API, f"--project={project}")


def uptime_flags(check: Mapping[str, Any]) -> Argv:
    """The settings of the uptime check as flags of `gcloud monitoring uptime create`, from the definition."""
    matcher = check["matcher"]
    flags = [
        f"--protocol={check['protocol']}",
        f"--port={check['port']}",
        f"--request-method={check['request_method']}",
        f"--validate-ssl={'true' if check['validate_ssl'] else 'false'}",
        f"--path={check['path']}",
        f"--status-classes={','.join(check['status_classes'])}",
        f"--period={check['period_minutes']}",
        f"--timeout={check['timeout_seconds']}",
        f"--regions={','.join(check['regions'])}",
        f"--matcher-type={matcher['type']}",
        f"--matcher-content={matcher['content']}",
    ]
    if matcher["type"] == "matches-json-path":
        flags += [
            f"--json-path={matcher['json_path']}",
            f"--json-path-matcher-type={matcher['json_path_matcher_type']}",
        ]
    flags.append(f"--user-labels={commands.pairs(check['user_labels'])}")
    return tuple(flags)


def create_uptime_check(project: str, check: Mapping[str, Any], host: str) -> Argv:
    return (
        "gcloud",
        "monitoring",
        "uptime",
        "create",
        check["display_name"],
        f"--resource-type={check['resource_type']}",
        f"--resource-labels=host={host},project_id={project}",
        *uptime_flags(check),
        f"--project={project}",
        "--format=value(name)",
    )


def list_uptime_checks(project: str) -> Argv:
    return ("gcloud", "monitoring", "uptime", "list-configs", f"--project={project}", f"--format={UPTIME_FORMAT}")


def delete_uptime_check(project: str, check_id: str) -> Argv:
    return ("gcloud", "monitoring", "uptime", "delete", check_id, f"--project={project}", "--quiet")


def render_policy(policy: Mapping[str, Any], check_id: str) -> str:
    """The policy as one JSON line with the check's id in its filter."""
    return json.dumps(policy, separators=(",", ":")).replace(CHECK_ID_PLACEHOLDER, check_id)


def check_channel(channel: str) -> str:
    if not _CHANNEL_ID.fullmatch(channel):
        raise ValueError("the channel is the numeric id at the end of the channel's resource name")
    return channel


def create_alert_policy(project: str, policy_text: str, channel: str) -> Argv:
    return (
        "gcloud",
        "monitoring",
        "policies",
        "create",
        f"--policy={policy_text}",
        f"--notification-channels={check_channel(channel)}",
        f"--project={project}",
        "--format=value(name)",
    )


def list_alert_policies(project: str) -> Argv:
    return ("gcloud", "monitoring", "policies", "list", f"--project={project}", f"--format={POLICY_FORMAT}")


def delete_alert_policy(project: str, policy_id: str) -> Argv:
    return ("gcloud", "monitoring", "policies", "delete", policy_id, f"--project={project}", "--quiet")


def api_disabled(outcome: Outcome) -> bool:
    """Whether a failed command failed because the Cloud Monitoring API is not enabled (so nothing of it exists)."""
    return not outcome.ok and any(marker in outcome.stderr for marker in API_DISABLED_MARKERS)


def last_segment(name: Any) -> str:
    return str(name or "").rstrip("/").rsplit("/", 1)[-1]


def _labels(item: Mapping[str, Any]) -> dict[str, str]:
    labels = item.get("userLabels")
    return {str(k): str(v) for k, v in labels.items()} if isinstance(labels, Mapping) else {}


def ours(item: Mapping[str, Any]) -> bool:
    """A resource of the deployment: its display name starts with csci599-a4 or it carries app=csci599-a4."""
    return str(item.get("displayName", "")).startswith(names.PREFIX) or (
        _labels(item).get(names.LABEL_KEY) == names.LABEL_VALUE
    )


def uptime_view(item: Mapping[str, Any]) -> dict[str, Any]:
    """The value-free part of a listed uptime check (no host, no project id)."""
    http = item.get("httpCheck")
    http = http if isinstance(http, Mapping) else {}
    resource = item.get("monitoredResource")
    return {
        "check_id": last_segment(item.get("name")),
        "display_name": item.get("displayName"),
        "resource_type": resource.get("type") if isinstance(resource, Mapping) else None,
        "period": item.get("period"),
        "timeout": item.get("timeout"),
        "regions": sorted(str(region) for region in item.get("selectedRegions") or []),
        "disabled": item.get("disabled", False),
        "path": http.get("path"),
        "port": http.get("port"),
        "use_ssl": http.get("useSsl"),
        "validate_ssl": http.get("validateSsl"),
        "request_method": http.get("requestMethod"),
        "accepted_status": http.get("acceptedResponseStatusCodes"),
        "content_matchers": item.get("contentMatchers"),
        "user_labels": _labels(item),
    }


def policy_view(item: Mapping[str, Any]) -> dict[str, Any]:
    """The value-free part of a listed alert policy: the channels are counted, never kept (they name the project)."""
    channels = item.get("notificationChannels")
    filters = []
    for condition in _conditions(item):
        threshold = condition.get("conditionThreshold") if isinstance(condition, Mapping) else None
        if isinstance(threshold, Mapping):
            filters.append(threshold.get("filter"))
    return {
        "policy_id": last_segment(item.get("name")),
        "display_name": item.get("displayName"),
        "enabled": item.get("enabled"),
        "combiner": item.get("combiner"),
        "severity": item.get("severity"),
        "condition_filters": filters,
        "alert_strategy": item.get("alertStrategy"),
        "channels": len(channels) if isinstance(channels, list) else 0,
        "user_labels": _labels(item),
    }


def read_listing(runner: Runner, argv: Argv) -> tuple[list[dict[str, Any]], str | None, bool]:
    """The listed items, the reason the listing failed (or None), and whether the API is not enabled."""
    return parse_listing(runner.run(argv))


def parse_listing(outcome: Outcome) -> tuple[list[dict[str, Any]], str | None, bool]:
    """The items of a listing's outcome, the reason it failed (or None), and whether the API is not enabled."""
    if api_disabled(outcome):
        return [], None, True
    if not outcome.ok:
        return [], f"the listing exited {outcome.returncode}", False
    try:
        data = json.loads(outcome.stdout or "[]")
    except ValueError:
        return [], "the listing printed no JSON", False
    return [item for item in (data if isinstance(data, list) else []) if isinstance(item, dict)], None, False


def service_host(runner: Runner, project: str, service: str) -> str | None:
    outcome = runner.run(commands.service_url(project, service))
    host = urlsplit(outcome.stdout.strip()).hostname if outcome.ok else None
    return host if host and host.endswith(".run.app") else None


def masked(argv: Argv, host: str | None, channel: str | None) -> str:
    """The command as shown in a record: the host and the channel replaced by placeholders."""
    text = shown(argv)
    if host:
        text = text.replace(host, HOST_PLACEHOLDER)
    if channel:
        text = text.replace(f"--notification-channels={channel}", f"--notification-channels={CHANNEL_PLACEHOLDER}")
    return text


# What a deletion removes, in order: a policy refers to its uptime check, so the policies go first.
DELETION_ORDER: tuple[tuple[str, Callable[[str], Argv], Callable[[str, str], Argv], str], ...] = (
    ("alert policy", list_alert_policies, delete_alert_policy, "policy_id"),
    ("uptime check", list_uptime_checks, delete_uptime_check, "check_id"),
)


def delete_all(runner: Runner, project: str) -> dict[str, Any]:
    """Deletes every alert policy, then every uptime check, of the deployment; each deletion is tried."""
    steps: list[dict[str, Any]] = []
    for kind, listing, delete, key in DELETION_ORDER:
        found, error, disabled = read_listing(runner, listing(project))
        if disabled or error:
            steps.append({"kind": kind, "passed": disabled, "api_disabled": disabled, "error": error})
            continue
        targets = [last_segment(item.get("name")) for item in found if ours(item)]
        for target in targets:
            outcome = runner.run(delete(project, target))
            steps.append({"kind": kind, key: target, "command": shown(delete(project, target)), "passed": outcome.ok})
        if not targets:
            steps.append({"kind": kind, "passed": True, "found": 0})
    return {"action": "delete", "steps": steps, "passed": all(step["passed"] for step in steps)}


def _existing(items: Sequence[Mapping[str, Any]], display_name: str) -> list[Mapping[str, Any]]:
    return [item for item in items if item.get("displayName") == display_name]


def create_all(
    runner: Runner, project: str, check: Mapping[str, Any], policy: Mapping[str, Any], channel: str
) -> dict[str, Any]:
    """Creates the uptime check and the alert policy that are missing, then reads both back."""
    steps: list[dict[str, Any]] = []
    record: dict[str, Any] = {"action": "create", "steps": steps, "passed": False}
    host = service_host(runner, project, check["service"])
    if host is None:
        steps.append({"step": "read the service URL", "passed": False, "reason": "no run.app URL"})
        return record
    checks, error, disabled = read_listing(runner, list_uptime_checks(project))
    if error or disabled:
        reason = "the Monitoring API is not enabled (--enable-api)" if disabled else error
        steps.append({"step": "list the uptime checks", "passed": False, "reason": reason})
        return record
    present = _existing(checks, check["display_name"])
    if present:
        check_id = last_segment(present[0].get("name"))
        steps.append({"step": "uptime check", "check_id": check_id, "kept": True, "passed": len(present) == 1})
    else:
        argv = create_uptime_check(project, check, host)
        outcome = runner.run(argv)
        check_id = last_segment(outcome.stdout.strip()) if outcome.ok else ""
        steps.append({"step": "uptime check", "command": masked(argv, host, None), "passed": bool(check_id)})
        if not check_id:
            return record
    policies, error, _ = read_listing(runner, list_alert_policies(project))
    if error:
        steps.append({"step": "list the alert policies", "passed": False, "reason": error})
        return record
    kept = _existing(policies, policy["displayName"])
    wanted_filter = str(_conditions(policy)[0]["conditionThreshold"]["filter"]).replace(CHECK_ID_PLACEHOLDER, check_id)
    if kept:
        names_check = all(wanted_filter in policy_view(item)["condition_filters"] for item in kept)
        steps.append(
            {
                "step": "alert policy",
                "kept": True,
                "passed": len(kept) == 1 and names_check,
                "reason": None if names_check else "a kept policy names another check: --delete, then create again",
            }
        )
    else:
        argv = create_alert_policy(project, render_policy(policy, check_id), channel)
        outcome = runner.run(argv)
        steps.append({"step": "alert policy", "command": masked(argv, host, channel), "passed": outcome.ok})
    checks, _, _ = read_listing(runner, list_uptime_checks(project))
    policies, _, _ = read_listing(runner, list_alert_policies(project))
    record["uptime_checks"] = [uptime_view(item) for item in checks if ours(item)]
    record["alert_policies"] = [policy_view(item) for item in policies if ours(item)]
    read_back = (
        [view["check_id"] for view in record["uptime_checks"]] == [check_id]
        and len(record["alert_policies"]) == 1
        and wanted_filter in record["alert_policies"][0]["condition_filters"]
        and record["alert_policies"][0]["channels"] == 1
    )
    steps.append({"step": "read back one check and one policy on it with one channel", "passed": read_back})
    record["passed"] = all(step["passed"] for step in steps)
    return record


def dry_run_lines(project: str, check: Mapping[str, Any], policy: Mapping[str, Any], *, delete: bool) -> list[str]:
    if delete:
        return [
            shown(list_alert_policies(project)),
            shown(delete_alert_policy(project, "<policy-id>")),
            shown(list_uptime_checks(project)),
            shown(delete_uptime_check(project, "<check-id>")),
        ]
    return [
        shown(commands.service_url(project, check["service"])),
        shown(list_uptime_checks(project)),
        shown(create_uptime_check(project, check, HOST_PLACEHOLDER)),
        shown(list_alert_policies(project)),
        shown(create_alert_policy(project, render_policy(policy, CHECK_ID_PLACEHOLDER), "0")).replace(
            "--notification-channels=0", f"--notification-channels={CHANNEL_PLACEHOLDER}"
        ),
    ]


def main(argv: Sequence[str] | None = None, *, runner: Runner | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create or delete the uptime check and alert policy of A4.")
    parser.add_argument("--project", required=True, help="id of the Assignment 4 project (never stored in a file)")
    parser.add_argument("--channel", help="numeric id of the notification channel (never stored or printed)")
    parser.add_argument("--enable-api", action="store_true", help=f"first enable {MONITORING_API}")
    parser.add_argument("--delete", action="store_true", help="delete the policies and checks of the deployment")
    parser.add_argument("--live", action="store_true", help="act; without it the commands are only printed")
    parser.add_argument("--record", type=Path, help="write the journal of a live run to this new JSON file")
    args = parser.parse_args(argv)
    try:
        names.check_project_id(args.project)
        check = load_uptime_check()
        policy = load_alert_policy(check=check)
        if args.channel is not None:
            check_channel(args.channel)
    except ValueError as error:
        parser.error(str(error))
    if args.live and not args.delete and args.channel is None:
        parser.error("creating the alert policy needs --channel")
    if args.record is not None and not args.live:
        parser.error("--record belongs to --live")
    if args.record is not None and args.record.exists():
        parser.error("the record file exists; give a new path")
    if not args.live:
        lines = dry_run_lines(args.project, check, policy, delete=args.delete)
        if args.enable_api:
            lines.insert(0, shown(enable_api(args.project)))
        print("\n".join(lines))
        return 0
    active = runner or SubprocessRunner(cwd=build_context.ASSIGNMENT_DIR)
    record: dict[str, Any] = {"schema": SCHEMA, "started_utc": utc_now()}
    enabled = True
    if args.enable_api:
        enabled = active.run(enable_api(args.project)).ok
        record["enable_api"] = {"command": shown(enable_api(args.project)), "passed": enabled}
    if enabled and args.delete:
        record.update(delete_all(active, args.project))
    elif enabled:
        record.update(create_all(active, args.project, check, policy, args.channel))
    record["passed"] = enabled and bool(record.get("passed"))
    record["finished_utc"] = utc_now()
    print(f"monitoring {'delete' if args.delete else 'create'} {'passed' if record['passed'] else 'did not pass'}")
    if args.record is not None:
        try:
            write_record(args.record, record, project_redactor(args.project, None))
        except (OSError, CredentialShapeError) as error:
            print(f"the record could not be written: {type(error).__name__}", file=sys.stderr)
            return 1
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
