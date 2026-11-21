"""Lists what is left of the spike in each resource type, by name prefix and by label.

Each listing command prints JSON and the matching happens here, so that it is tested offline. The
label match uses purpose=m1-spike, which only the spike's resources carry: app=csci599-a4 will
also mark the resources of later milestones. Service accounts and IAM bindings take no labels, so
they are listed by name only.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from . import commands, names
from .commands import Argv
from .runner import Runner, shown

SPIKE_LABEL_KEY = "purpose"
SPIKE_LABEL_VALUE = names.LABELS[SPIKE_LABEL_KEY]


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


def _items(data: Any) -> list[Mapping[str, Any]]:
    return [item for item in data if isinstance(item, Mapping)] if isinstance(data, list) else []


def _labels(value: Any) -> Mapping[str, str]:
    return {str(key): str(item) for key, item in value.items()} if isinstance(value, Mapping) else {}


def _last_segment(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1]


def _knative(data: Any) -> list[Found]:
    """Cloud Run services and jobs: metadata.name and metadata.labels."""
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
    """Secrets, repositories and buckets: a resource name whose last segment is the id, and labels."""
    return [
        Found(_last_segment(str(item["name"])), _labels(item.get("labels")))
        for item in _items(data)
        if item.get("name")
    ]


def _service_accounts(data: Any) -> list[Found]:
    return [Found(str(item["email"]).split("@", 1)[0], {}) for item in _items(data) if item.get("email")]


def _bindings(policy: Any) -> list[Found]:
    """Each member of each binding of the project policy, as 'role member'."""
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
        Listing("Cloud SQL instance", commands.list_sql_instances(project), _sql_instances, True),
        Listing("Secret Manager secret", commands.list_secrets(project), _resource_names, True),
        Listing("Artifact Registry repository", commands.list_repositories(project), _resource_names, True),
        Listing("Service account", commands.list_service_accounts(project), _service_accounts, False),
        Listing("Project IAM binding", commands.project_policy(project), _bindings, False),
        Listing("Cloud Storage bucket", commands.list_buckets(project), _resource_names, True),
    ]


def left_by_name(found: Found, project: str) -> bool:
    """The spike prefix, or the bucket in which Cloud Build staged the spike's source."""
    return names.PREFIX in found.name or found.name == names.build_bucket(project)


def left_by_label(found: Found) -> bool:
    return found.labels.get(SPIKE_LABEL_KEY) == SPIKE_LABEL_VALUE


def survey(project: str, runner: Runner) -> dict[str, Any]:
    """Runs every listing and reports, per type, what is left by name and by label."""
    rows: list[dict[str, Any]] = []
    for listing in listings(project):
        outcome = runner.run(listing.argv)
        row: dict[str, Any] = {
            "type": listing.kind,
            "command": shown(listing.argv),
            "listing_ok": outcome.ok,
            "takes_labels": listing.takes_labels,
            "left_by_name": [],
            "left_by_label": [],
        }
        if outcome.ok:
            try:
                found = listing.extract(json.loads(outcome.stdout or "[]"))
            except ValueError:
                row["listing_ok"] = False
                found = []
            row["left_by_name"] = sorted(item.name for item in found if left_by_name(item, project))
            row["left_by_label"] = sorted(item.name for item in found if left_by_label(item))
        rows.append(row)
    nothing_left = all(row["listing_ok"] and not row["left_by_name"] and not row["left_by_label"] for row in rows)
    return {
        "label": f"{SPIKE_LABEL_KEY}={SPIKE_LABEL_VALUE}",
        "prefix": names.PREFIX,
        "types": rows,
        "nothing_left": nothing_left,
    }


def describe(report: Mapping[str, Any]) -> list[str]:
    """One line per resource type, for the terminal."""
    lines = []
    for row in report["types"]:
        if not row["listing_ok"]:
            lines.append(f"{row['type']}: the listing failed, so it is unknown what is left")
        elif row["left_by_name"] or row["left_by_label"]:
            left = sorted(set(row["left_by_name"]) | set(row["left_by_label"]))
            lines.append(f"{row['type']}: LEFT: {', '.join(left)}")
        else:
            lines.append(f"{row['type']}: nothing left")
    return lines
