"""Lists what is left in each resource type after the teardown.

Adapted from the M1 spike. Each listing prints JSON and the matching happens here, so it is tested
offline. A resource counts as left when its name holds the prefix csci599-a4 or it carries the label
app=csci599-a4. Cloud Storage buckets count as left whatever their name or label: the project is
Assignment 4's own and no bucket should outlive the teardown, and the M1 survey missed the regional
Cloud Build logs bucket because it matched names (the carried-forward item of
planning/evidence/m1-cloud-skeptic-20261121.json). Service accounts, IAM bindings and scheduler
jobs take no labels, so they are matched by name. The uptime checks and alert policies of
deploy/monitoring/ are matched by display name and by label (userLabels); when the Monitoring API
is not enabled, none of them can exist, so that answer counts as a listing that found nothing
and the row says so (api_disabled).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from . import commands, monitoring, names
from .commands import Argv
from .runner import Runner, shown


@dataclass(frozen=True)
class Found:
    name: str
    labels: Mapping[str, str]


@dataclass(frozen=True)
class Listing:
    kind: str
    argv: Argv
    extract: Callable[[Any], list[Found]]
    takes_labels: bool
    any_name: bool = False  # every item counts as left, whatever its name or label
    absent_when_disabled: bool = False  # the answer "the API is not enabled" means nothing of this type exists


def _items(data: Any) -> list[Mapping[str, Any]]:
    return [item for item in data if isinstance(item, Mapping)] if isinstance(data, list) else []


def _labels(value: Any) -> Mapping[str, str]:
    return {str(key): str(item) for key, item in value.items()} if isinstance(value, Mapping) else {}


def _last_segment(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1]


def _knative(data: Any) -> list[Found]:
    found = []
    for item in _items(data):
        metadata = item.get("metadata")
        if isinstance(metadata, Mapping) and metadata.get("name"):
            found.append(Found(str(metadata["name"]), _labels(metadata.get("labels"))))
    return found


def _sql_instances(data: Any) -> list[Found]:
    found = []
    for item in _items(data):
        settings = item.get("settings")
        labels = _labels(settings.get("userLabels")) if isinstance(settings, Mapping) else {}
        if item.get("name"):
            found.append(Found(str(item["name"]), labels))
    return found


def _resource_names(data: Any) -> list[Found]:
    """Secrets, repositories, buckets and scheduler jobs: a resource name whose last segment is the id."""
    return [
        Found(_last_segment(str(item["name"])), _labels(item.get("labels")))
        for item in _items(data)
        if item.get("name")
    ]


def _service_accounts(data: Any) -> list[Found]:
    return [Found(str(item["email"]).split("@", 1)[0], {}) for item in _items(data) if item.get("email")]


def _monitoring(data: Any) -> list[Found]:
    """Uptime checks and alert policies: the display name (the id when there is none) and the user labels."""
    return [
        Found(str(item.get("displayName") or _last_segment(str(item["name"]))), _labels(item.get("userLabels")))
        for item in _items(data)
        if item.get("name")
    ]


def _bindings(policy: Any) -> list[Found]:
    if not isinstance(policy, Mapping):
        return []
    found = []
    for binding in _items(policy.get("bindings", [])):
        members = binding.get("members", [])
        for member in members if isinstance(members, list) else []:
            found.append(Found(f"{binding.get('role', '')} {member}", {}))
    return found


def listings(project: str) -> list[Listing]:
    return [
        Listing("Cloud Run service", commands.list_services(project), _knative, True),
        Listing("Cloud Run job", commands.list_jobs(project), _knative, True),
        Listing("Cloud Scheduler job", commands.list_scheduler_jobs(project), _resource_names, False),
        Listing("Cloud SQL instance", commands.list_sql_instances(project), _sql_instances, True),
        Listing("Secret Manager secret", commands.list_secrets(project), _resource_names, True),
        Listing("Artifact Registry repository", commands.list_repositories(project), _resource_names, True),
        Listing("Service account", commands.list_service_accounts(project), _service_accounts, False),
        Listing("Project IAM binding", commands.project_policy(project), _bindings, False),
        Listing("Cloud Storage bucket", commands.list_buckets(project), _resource_names, True, any_name=True),
        Listing(
            "Cloud Monitoring alert policy",
            monitoring.list_alert_policies(project),
            _monitoring,
            True,
            absent_when_disabled=True,
        ),
        Listing(
            "Cloud Monitoring uptime check",
            monitoring.list_uptime_checks(project),
            _monitoring,
            True,
            absent_when_disabled=True,
        ),
    ]


def left_by_name(found: Found) -> bool:
    return names.PREFIX in found.name


def left_by_label(found: Found) -> bool:
    return found.labels.get(names.LABEL_KEY) == names.LABEL_VALUE


def survey(project: str, runner: Runner) -> dict[str, Any]:
    """Runs every listing and reports, per type, what is left by name and by label."""
    rows: list[dict[str, Any]] = []
    for listing in listings(project):
        outcome = runner.run(listing.argv)
        disabled = listing.absent_when_disabled and monitoring.api_disabled(outcome)
        row: dict[str, Any] = {
            "type": listing.kind,
            "command": shown(listing.argv),
            "listing_ok": outcome.ok or disabled,
            "takes_labels": listing.takes_labels,
            "any_name_counts": listing.any_name,
            "left_by_name": [],
            "left_by_label": [],
        }
        if disabled:
            row["api_disabled"] = True
        if outcome.ok:
            try:
                found = listing.extract(json.loads(outcome.stdout or "[]"))
            except ValueError:
                row["listing_ok"] = False
                found = []
            row["left_by_name"] = sorted(item.name for item in found if listing.any_name or left_by_name(item))
            row["left_by_label"] = sorted(item.name for item in found if left_by_label(item))
        rows.append(row)
    nothing_left = all(row["listing_ok"] and not row["left_by_name"] and not row["left_by_label"] for row in rows)
    return {
        "label": f"{names.LABEL_KEY}={names.LABEL_VALUE}",
        "prefix": names.PREFIX,
        "types": rows,
        "nothing_left": nothing_left,
    }


def describe(report: Mapping[str, Any]) -> list[str]:
    lines = []
    for row in report["types"]:
        if not row["listing_ok"]:
            lines.append(f"{row['type']}: the listing failed, so it is unknown what is left")
        elif row.get("api_disabled"):
            lines.append(f"{row['type']}: nothing left (the API is not enabled)")
        elif row["left_by_name"] or row["left_by_label"]:
            left = sorted(set(row["left_by_name"]) | set(row["left_by_label"]))
            lines.append(f"{row['type']}: LEFT: {', '.join(left)}")
        else:
            lines.append(f"{row['type']}: nothing left")
    return lines
