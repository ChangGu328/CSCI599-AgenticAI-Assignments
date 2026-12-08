#!/usr/bin/env python3
"""The dependency inventory of the release-candidate tree: every dependency of desk, gate and counterparty, its kind,
where it was found and whether the drill tables of M3 cover it.

Prepares check T-GATE-42 (its first clause: a script lists each RC dependency, of the seven kinds database, model
routes, peers, secrets, schema, weights and start-up files; none left out). The failure cases of the release
candidate are built from this list by the drill milestone; this script builds no case and runs nothing.

Usage, from the assignment directory:

    python3 scripts/dependency_inventory.py --out FILE [--root DIR]

Inputs, read when the script runs (--root names another assignment directory for the files; the cloud plan and the
drill tables are always this tree's modules):

- the Compose files deploy/compose/*.yaml, parsed with deploy/compose_subset.py: compose.yaml is the stack of the
  release candidate. Per service: the environment (the A4_DB_ variables and URLs naming the database host are the
  database, a URL naming another service a peer, a URL naming the service itself its own address, a /run/secrets/
  path the secret file it names), the secrets (a target starting with A4_ is a secret variable, which the image's
  entry point exports; a file target is the secret that a variable naming its path reads; a file that no variable
  names has no kind), depends_on (migrate is the schema, db the database, another service a peer) and the other
  keys (build, ports, healthcheck and the like are no dependency; any key not known here has no kind). The ports
  are matched against the host port variables of deploy/stackenv.py. The other Compose files are test and
  evaluation overlays that no deploy uses: each is listed with its digest, whether it parses and the keys and
  variable names it adds to the three services; they add no dependency of the release candidate.
- the cloud plan deploy/cloud/commands.py: SERVICE_SPECS (db_role with the Cloud SQL attachment of deploy_service
  is the database; secret_env, model_secret_env and secret_files are secrets, the model keys also the model routes;
  peer_url_env names peers and the service's own address) and deploy_migrate_job (the schema). A field of
  ServiceSpec not known here has no kind.
- the images: deploy/build_context.py SERVICE_PACKAGES (the packages each image copies, filtered by its IGNORED
  rule), WEIGHTS_IMAGES and deploy/launch.sh, the entry point. The non-Python files of the packages and the entry
  point are the start-up files (with their digests); a model_routes.json among them is the model routes; the pinned
  embedding weights (read from src/desk/embedding/pins.py by its syntax tree, never imported) are the weights; the
  SQL files of db/ are the schema that the migration job applies.
- the drill tables, imported read-only from deploy/drills.py (a frozen interface): SERVICE_SECRETS, OTHER_MOUNTS,
  NETWORK_DEPENDENCIES, HEALTH_DEPENDENCIES and HTTP_DEPENDENCIES. A dependency is covered when a table names it: the
  database and peers by NETWORK_DEPENDENCIES and HEALTH_DEPENDENCIES, the model routes by their model_provider
  entry, a secret variable by a SERVICE_SECRETS target. OTHER_MOUNTS names mounts that are kept and not drilled; the
  schema, the weights and the start-up files have no table there.
- the case tables of T-GATE-42's Compose runner, imported read-only from evals/release/gate42_compose.py
  (NEW_DEPENDENCIES, read through its covers()): a dependency that no drill table names is covered when that table
  names it (the schema, the weights, the start-up files, the model key and vendor token files, the model keys,
  counterparty's model routes and counterparty as desk's peer). The drill tables are read first and kept as they are.

Output: JSON (schema a4-dependency-inventory/1) written to a new file: per service each dependency with its id,
kind, the places it was found and its drill coverage; the list of uncovered dependencies; the findings without a
kind; the files read (path and sha256). No value of an environment variable or a secret is written: names only.

Exit status: 0 when every dependency found has a kind, 1 when one has none, 2 when an input cannot be read (a
missing or unparsable compose.yaml, a service missing from it, an existing output file).
"""

from __future__ import annotations

import argparse
import ast
import dataclasses
import hashlib
import json
import os
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ASSIGNMENT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import build_context, compose_subset, drills, stackenv  # noqa: E402
from deploy.cloud import commands, names  # noqa: E402
from evals.release import gate42_compose  # noqa: E402

SCHEMA = "a4-dependency-inventory/1"
KINDS: dict[str, str] = {
    "database": "database",
    "model_routes": "model routes",
    "peer": "peers",
    "secret": "secrets",
    "schema": "schema",
    "weights": "weights",
    "startup_file": "start-up files",
}
SERVICES = drills.SERVICES
COMPOSE_DIR = "deploy/compose"
STACK_FILE = "compose.yaml"
PINS_FILE = "src/desk/embedding/pins.py"
SCHEMA_DIR = "db"
ENTRY_POINT = "deploy/launch.sh"
ROUTES_FILE = "model_routes.json"
SECRETS_PATH = "/run/secrets/"
DATABASE_HOST = "db"
MIGRATION_SERVICE = "migrate"
# Compose keys of a service that hold no dependency: how the image is built and run, and its host ports.
NOT_DEPENDENCY_KEYS = frozenset({"build", "image", "read_only", "tmpfs", "ports", "healthcheck", "restart", "command"})
# Fields of ServiceSpec that hold no dependency: the name and image, the callers it accepts (inbound), its access
# and its memory limit.
NOT_DEPENDENCY_FIELDS = frozenset({"name", "image", "edge_callers", "serves_browsers", "memory"})
DEPENDENCY_FIELDS = frozenset({"db_role", "secret_env", "model_secret_env", "peer_url_env", "secret_files"})
PLAN_SOURCE = "deploy/cloud/commands.py"
GATE42_SOURCE = "evals/release/gate42_compose.py"
PLACEHOLDER_PROJECT = "example-project"
_INTERPOLATED = re.compile(r"\$\{([A-Z0-9_]+)")


class InventoryError(ValueError):
    """An input cannot be read; the message names it."""


@dataclass(frozen=True)
class Finding:
    """One place that shows a dependency of a service."""

    service: str
    dependency: str
    kind: str | None
    where: str
    detail: Mapping[str, Any] = field(default_factory=dict)


@dataclass
class Collected:
    findings: list[Finding] = field(default_factory=list)
    configuration: dict[str, list[str]] = field(default_factory=dict)
    compose_files: list[dict[str, Any]] = field(default_factory=list)
    sources: dict[str, str] = field(default_factory=dict)  # path -> sha256

    def add(self, *found: Finding) -> None:
        self.findings.extend(found)

    def note(self, service: str, text: str) -> None:
        self.configuration.setdefault(service, []).append(text)


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


# ---------------------------------------------------------------------------------------------------------
# Compose


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _mounts(value: Any) -> list[tuple[str, str]]:
    """(source, target) of each secret mount; a bare name mounts the secret under its own name."""
    found = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, str):
            found.append((item, item))
        elif isinstance(item, dict) and isinstance(item.get("source"), str):
            target = item.get("target")
            found.append((item["source"], target if isinstance(target, str) else item["source"]))
    return found


def host_ports(service: str, value: Any) -> list[str]:
    """What the published ports interpolate: a host port variable of deploy/stackenv.py, or none."""
    shown = []
    for port in value if isinstance(value, list) else []:
        variables = _INTERPOLATED.findall(str(port))
        known = [variable for variable in variables if variable in stackenv.PORT_VARIABLES]
        shown.append(
            f"published port of {service}: host port variable {known[0]} (deploy/stackenv.py)"
            if known
            else f"published port of {service}: no host port variable of deploy/stackenv.py"
        )
    return shown


def compose_service(collected: Collected, short: str, block: Mapping[str, Any], stack: Iterable[str]) -> None:
    """The findings of one service of compose.yaml."""
    base = f"{COMPOSE_DIR}/{STACK_FILE} services.{short}"
    others = set(stack) - {short}
    environment = _mapping(block.get("environment"))
    files: dict[str, str] = {}  # file name under /run/secrets/ -> the variable that names it
    for variable, raw in environment.items():
        value = str(raw)
        where = f"{base}.environment.{variable}"
        host = urlsplit(value).hostname if value.startswith(("http://", "https://")) else None
        if variable.startswith("A4_DB_"):
            collected.add(Finding(short, "database", "database", where))
        elif value.startswith(SECRETS_PATH):
            files[value.removeprefix(SECRETS_PATH)] = variable
        elif host is not None:
            if host == short:
                collected.note(short, f"{variable}: the service's own address, not a dependency")
            elif host == DATABASE_HOST:
                collected.add(Finding(short, "database", "database", where))
            elif host in others and host in SERVICES:
                collected.add(Finding(short, f"peer:{host}", "peer", where))
            else:
                collected.add(Finding(short, f"host:{host}", None, where))
        else:
            collected.note(short, f"{variable}: configuration, not a dependency")
    for source, target in _mounts(block.get("secrets")):
        where = f"{base}.secrets[{source} -> {target}]"
        if target.startswith("A4_"):
            collected.add(Finding(short, f"secret:{target}", "secret", where, {"compose_source": source}))
        elif target in files:
            variable = files[target]
            detail = {"compose_source": source, "file": target, "variable": variable}
            collected.add(Finding(short, f"secret:{variable}", "secret", where, detail))
        else:
            collected.add(Finding(short, f"mount:{target}", None, where, {"compose_source": source}))
    for name, condition in _mapping(block.get("depends_on")).items():
        where = f"{base}.depends_on.{name} ({_mapping(condition).get('condition', 'started')})"
        if name == MIGRATION_SERVICE:
            collected.add(Finding(short, "schema", "schema", where))
        elif name == DATABASE_HOST:
            collected.add(Finding(short, "database", "database", where))
        elif name in SERVICES and name != short:
            collected.add(Finding(short, f"peer:{name}", "peer", where))
        else:
            collected.add(Finding(short, f"service:{name}", None, where))
    for key in block:
        if key in {"environment", "secrets", "depends_on"}:
            continue
        if key == "ports":
            for text in host_ports(short, block[key]):
                collected.note(short, text)
        elif key not in NOT_DEPENDENCY_KEYS:
            collected.add(Finding(short, f"compose:{key}", None, f"{base}.{key}"))


def overlay_additions(document: Mapping[str, Any]) -> dict[str, list[str]]:
    """The keys and variable names an overlay adds to the three services (names only, never values)."""
    services = _mapping(document.get("services"))
    added: dict[str, list[str]] = {}
    for short in SERVICES:
        block = _mapping(services.get(short))
        if not block:
            continue
        shown = [f"{key}" for key in block if key != "environment"]
        shown += [f"environment.{variable}" for variable in _mapping(block.get("environment"))]
        added[short] = sorted(shown)
    return added


def compose_findings(collected: Collected, root: Path) -> None:
    folder = root / COMPOSE_DIR
    stack_path = folder / STACK_FILE
    try:
        stack = compose_subset.parse(stack_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, compose_subset.ComposeSyntaxError) as error:
        raise InventoryError(f"{COMPOSE_DIR}/{STACK_FILE} cannot be read: {error}") from None
    services = _mapping(stack.get("services"))
    missing = [short for short in SERVICES if not isinstance(services.get(short), dict)]
    if missing:
        raise InventoryError(f"{COMPOSE_DIR}/{STACK_FILE} has no service {', '.join(missing)}")
    collected.sources[f"{COMPOSE_DIR}/{STACK_FILE}"] = sha256_of(stack_path)
    for short in SERVICES:
        compose_service(collected, short, services[short], services)
    drill_stack = {Path(path).name for path in drills.COMPOSE_FILES}
    for path in sorted(folder.glob("*.yaml")):
        entry: dict[str, Any] = {
            "path": f"{COMPOSE_DIR}/{path.name}",
            "sha256": sha256_of(path),
            "role": "the release-candidate stack"
            if path.name == STACK_FILE
            else "overlay of the drill stack (deploy/drills.py COMPOSE_FILES)"
            if path.name in drill_stack
            else "test or evaluation overlay; no deploy uses it",
        }
        if path.name != STACK_FILE:
            try:
                entry["adds_to_services"] = overlay_additions(compose_subset.parse(path.read_text(encoding="utf-8")))
                entry["parsed"] = True
            except (OSError, UnicodeDecodeError, compose_subset.ComposeSyntaxError) as error:
                entry["parsed"] = False
                entry["reason"] = str(error)
        else:
            entry["parsed"] = True
        collected.compose_files.append(entry)


# ---------------------------------------------------------------------------------------------------------
# the cloud plan


def plan_findings(collected: Collected, specs: Mapping[str, Any]) -> None:
    for name, spec in specs.items():
        short = names.IMAGE_OF_SERVICE.get(name, str(getattr(spec, "image", name)))
        base = f"{PLAN_SOURCE} SERVICE_SPECS[{name}]"
        attached = name in commands.SERVICE_SPECS and any(
            part.startswith("--set-cloudsql-instances=") for part in commands.deploy_service(PLACEHOLDER_PROJECT, name)
        )
        if getattr(spec, "db_role", ""):
            where = f"{base}.db_role" + (" with --set-cloudsql-instances in deploy_service" if attached else "")
            collected.add(Finding(short, "database", "database", where, {"role": spec.db_role}))
            collected.add(Finding(short, "schema", "schema", f"{PLAN_SOURCE} deploy_migrate_job ({names.MIGRATE})"))
        for variable, secret in dict(getattr(spec, "secret_env", {})).items():
            collected.add(
                Finding(
                    short,
                    f"secret:{variable}",
                    "secret",
                    f"{base}.secret_env[{variable}]",
                    {"secret_manager_name": secret},
                )
            )
        model_keys = dict(getattr(spec, "model_secret_env", {}))
        for variable, secret in model_keys.items():
            where = f"{base}.model_secret_env[{variable}]"
            collected.add(Finding(short, f"secret:{variable}", "secret", where, {"secret_manager_name": secret}))
        if model_keys:
            collected.add(Finding(short, "model_routes", "model_routes", f"{base}.model_secret_env (the model keys)"))
        for variable, secret in dict(getattr(spec, "secret_files", {})).items():
            detail = {"secret_manager_name": secret, "mount": names.SECRET_FILE_PATH.get(secret)}
            collected.add(Finding(short, f"secret:{variable}", "secret", f"{base}.secret_files[{variable}]", detail))
        for variable, peer in dict(getattr(spec, "peer_url_env", {})).items():
            if peer == name:
                collected.note(short, f"{variable} (cloud): the service's own address, not a dependency")
            else:
                peer_short = names.IMAGE_OF_SERVICE.get(peer, peer)
                collected.add(Finding(short, f"peer:{peer_short}", "peer", f"{base}.peer_url_env[{variable}]"))
        if dataclasses.is_dataclass(spec):
            for item in dataclasses.fields(spec):
                if item.name in NOT_DEPENDENCY_FIELDS | DEPENDENCY_FIELDS:
                    continue
                if getattr(spec, item.name):
                    collected.add(Finding(short, f"plan:{item.name}", None, f"{base}.{item.name}"))


# ---------------------------------------------------------------------------------------------------------
# the images


def package_files(root: Path, package: str) -> list[Path]:
    """The non-Python files the image copies from one package, by deploy/build_context.py's IGNORED rule."""
    found: list[Path] = []
    top = root / package
    for directory, folders, files in os.walk(top):
        ignored = build_context.IGNORED(directory, [*folders, *files])
        folders[:] = sorted(name for name in folders if name not in ignored)
        found += [Path(directory) / name for name in sorted(files) if name not in ignored and not name.endswith(".py")]
    return found


def routes_summary(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [{"error": "the routes file cannot be read"}]
    return [
        {
            "role": role,
            "provider": data[role].get("provider"),
            "model": data[role].get("model"),
            "timeout_seconds": data[role].get("timeout_seconds"),
        }
        for role in ("primary", "fallback")
        if isinstance(data, dict) and isinstance(data.get(role), dict)
    ]


def pinned_weights(root: Path) -> dict[str, Any]:
    """The weights pins, read from the syntax tree of pins.py (never imported)."""
    path = root / PINS_FILE
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return {"pins": PINS_FILE, "error": "the pins cannot be read"}
    constants: dict[str, Any] = {}
    files: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign | ast.Assign) and isinstance(node.value, ast.Constant):
            targets = [node.target] if isinstance(node, ast.AnnAssign) else node.targets
            for target in targets:
                if isinstance(target, ast.Name) and target.id in {"REPOSITORY", "REVISION", "WEIGHTS_NAME"}:
                    constants[target.id.lower()] = node.value.value
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "PinnedFile":
            values = {
                keyword.arg: keyword.value.value
                for keyword in node.keywords
                if keyword.arg in {"name", "sha256", "size"} and isinstance(keyword.value, ast.Constant)
            }
            if "name" in values and "sha256" in values:
                files.append({"path": str(values["name"]), "sha256": str(values["sha256"]), "size": values.get("size")})
    return {"pins": PINS_FILE, **constants, "files": files}


def image_findings(collected: Collected, root: Path) -> None:
    entry_point = root / ENTRY_POINT
    for short in SERVICES:
        startup: list[dict[str, str]] = []
        if entry_point.is_file():
            startup.append({"path": ENTRY_POINT, "sha256": sha256_of(entry_point)})
        for package in build_context.SERVICE_PACKAGES.get(short, ()):
            for path in package_files(root, package):
                shown = relative(path, root)
                startup.append({"path": shown, "sha256": sha256_of(path)})
                if path.name == ROUTES_FILE:
                    collected.sources[shown] = sha256_of(path)
                    collected.add(
                        Finding(short, "model_routes", "model_routes", shown, {"routes": routes_summary(path)})
                    )
        where = "deploy/build_context.py SERVICE_PACKAGES (non-Python files) and deploy/Dockerfile ENTRYPOINT"
        collected.add(Finding(short, "startup_files", "startup_file", where, {"files": startup}))
        if short in build_context.WEIGHTS_IMAGES:
            collected.add(
                Finding(short, "weights", "weights", "deploy/build_context.py WEIGHTS_IMAGES", pinned_weights(root))
            )


def schema_files(root: Path) -> list[dict[str, str]]:
    return [
        {"path": relative(path, root), "sha256": sha256_of(path)} for path in sorted((root / SCHEMA_DIR).glob("*.sql"))
    ]


# ---------------------------------------------------------------------------------------------------------
# drill coverage


def coverage(short: str, dependency: str, detail: Mapping[str, Any]) -> dict[str, Any]:
    """Whether the drill tables of deploy/drills.py, or else the case tables of T-GATE-42's Compose runner, name the
    dependency, and which entries do."""
    health = drills.HEALTH_DEPENDENCIES.get(short, ())
    network = drills.NETWORK_DEPENDENCIES.get(short, ())
    by: list[str] = []
    note = None
    if dependency in {"database", "model_routes"} or dependency.startswith("peer:"):
        entry = {"database": "database", "model_routes": "model_provider"}.get(dependency, dependency[5:])
        by += [
            f"{table}[{short}]: {entry}"
            for table, listed in (("HEALTH_DEPENDENCIES", health), ("NETWORK_DEPENDENCIES", network))
            if entry in listed
        ]
        if by and entry in drills.HTTP_DEPENDENCIES:
            by.append(f"HTTP_DEPENDENCIES: {entry}")
    elif dependency.startswith("secret:"):
        variable = dependency[7:]
        by += [
            f"SERVICE_SECRETS[{short}]: {mount.label} ({mount.dependency})"
            for mount in drills.SERVICE_SECRETS.get(short, ())
            if mount.target == variable
        ]
        files = {str(item) for item in detail.get("files", [])} | {
            str(item) for item in detail.get("compose_sources", [])
        }
        kept = [
            f"{source} -> {target}"
            for source, target in drills.OTHER_MOUNTS.get(short, ())
            if source in files or target in files
        ]
        if kept and not by:
            note = f"OTHER_MOUNTS[{short}] keeps it and does not drill it: {', '.join(kept)}"
    if not by:
        by += gate42_compose.covers(short, dependency)
        if by:
            note = None
    if not by and note is None:
        note = "no drill table names it"
    found: dict[str, Any] = {"covered": bool(by), "by": by}
    if note and not by:
        found["note"] = note
    return found


def drill_entries(short: str, ids: set[str]) -> list[dict[str, Any]]:
    """Each entry of the health and network tables for the service and the inventory dependencies it maps to (none:
    the table names something the inventory did not find)."""
    rows = []
    secrets_of: dict[str, list[str]] = {}
    for mount in drills.SERVICE_SECRETS.get(short, ()):
        secrets_of.setdefault(mount.dependency, []).append(f"secret:{mount.target}")
    for table, listed in (
        ("HEALTH_DEPENDENCIES", drills.HEALTH_DEPENDENCIES.get(short, ())),
        ("NETWORK_DEPENDENCIES", drills.NETWORK_DEPENDENCIES.get(short, ())),
    ):
        for entry in listed:
            if entry == "model_provider":
                targets = ["model_routes"]
            elif entry == "trace":
                targets = ["database"]  # the trace store writes to the database's telemetry schema
            elif entry.startswith("secret:"):
                targets = secrets_of.get(entry, [entry])
            elif entry in SERVICES:
                targets = [f"peer:{entry}"]
            else:
                targets = [entry]
            rows.append({"table": table, "entry": entry, "maps_to": [target for target in targets if target in ids]})
    return rows


# ---------------------------------------------------------------------------------------------------------
# the inventory


def merge(findings: Sequence[Finding]) -> dict[str, dict[str, dict[str, Any]]]:
    """The findings grouped per service and dependency, with every place and detail kept."""
    merged: dict[str, dict[str, dict[str, Any]]] = {short: {} for short in SERVICES}
    for finding in findings:
        entry = merged.setdefault(finding.service, {}).setdefault(
            finding.dependency, {"id": finding.dependency, "kinds": set(), "found_in": [], "detail": {}}
        )
        entry["kinds"].add(finding.kind)
        if finding.where not in entry["found_in"]:
            entry["found_in"].append(finding.where)
        for key, value in finding.detail.items():
            if key == "compose_source":
                entry["detail"].setdefault("compose_sources", []).append(value)
            elif key == "file":
                entry["detail"].setdefault("files", []).append(value)
            else:
                entry["detail"][key] = value
    return merged


def inventory(root: Path = ASSIGNMENT, specs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    collected = Collected()
    compose_findings(collected, root)
    plan_findings(collected, commands.SERVICE_SPECS if specs is None else specs)
    image_findings(collected, root)
    schema = schema_files(root)
    merged = merge(collected.findings)
    services: dict[str, Any] = {}
    uncovered: list[dict[str, Any]] = []
    unclassified: list[dict[str, Any]] = []
    kinds_found: dict[str, int] = dict.fromkeys(KINDS, 0)
    for short, dependencies in merged.items():
        listed = []
        for dependency_id in sorted(dependencies):
            entry = dependencies[dependency_id]
            kinds = entry.pop("kinds")
            kind = next(iter(kinds)) if len(kinds) == 1 else None
            if dependency_id == "schema":
                entry["detail"]["sql_files"] = schema
            entry["kind"] = kind
            entry["kind_label"] = KINDS.get(kind) if kind else None
            if kind is None:
                unclassified.append({"service": short, "id": dependency_id, "found_in": entry["found_in"]})
                entry["drills"] = {"covered": False, "by": [], "note": "no kind: not judged"}
            else:
                kinds_found[kind] += 1
                entry["drills"] = coverage(short, dependency_id, entry["detail"])
                if not entry["drills"]["covered"]:
                    uncovered.append(
                        {"service": short, "id": dependency_id, "kind": kind, "note": entry["drills"].get("note")}
                    )
            listed.append(entry)
        services[short] = {
            "dependencies": listed,
            "not_dependencies": sorted(set(collected.configuration.get(short, []))),
            "drill_entries": drill_entries(short, set(dependencies)),
        }
    for source in (PLAN_SOURCE, "deploy/stackenv.py", "deploy/drills.py", "deploy/build_context.py", GATE42_SOURCE):
        collected.sources[source] = sha256_of(ASSIGNMENT / source)
    if (root / PINS_FILE).is_file():
        collected.sources[PINS_FILE] = sha256_of(root / PINS_FILE)
    commit, note = build_context.source_commit(root)
    return {
        "schema": SCHEMA,
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tree": {"commit": commit or None, "note": note},
        "kinds": [{"kind": kind, "label": label} for kind, label in KINDS.items()],
        "sources": [{"path": path, "sha256": digest} for path, digest in sorted(collected.sources.items())],
        "compose_files": collected.compose_files,
        "services": services,
        "kinds_found": kinds_found,
        "kinds_missing": [kind for kind, count in kinds_found.items() if count == 0],
        "uncovered": uncovered,
        "unclassified": unclassified,
        "passed": not unclassified,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 scripts/dependency_inventory.py", description=__doc__.splitlines()[0] if __doc__ else None
    )
    parser.add_argument("--out", type=Path, required=True, help="the inventory, a new JSON file")
    parser.add_argument("--root", type=Path, default=ASSIGNMENT, help="the assignment directory to read")
    arguments = parser.parse_args(argv)
    if arguments.out.exists():
        print(f"{arguments.out.name} exists; the inventory is a new file", file=sys.stderr)
        return 2
    try:
        found = inventory(arguments.root)
        text = json.dumps(found, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
        arguments.out.parent.mkdir(parents=True, exist_ok=True)
        with arguments.out.open("x", encoding="ascii") as handle:
            handle.write(text)
    except (InventoryError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2
    for item in found["unclassified"]:
        print(f"no kind: {item['service']} {item['id']} ({'; '.join(item['found_in'])})", file=sys.stderr)
    print(
        f"{sum(found['kinds_found'].values())} dependencies, {len(found['uncovered'])} not covered by the drill or"
        f" T-GATE-42 tables, {len(found['unclassified'])} without a kind: wrote {arguments.out.name}"
    )
    return 0 if found["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
