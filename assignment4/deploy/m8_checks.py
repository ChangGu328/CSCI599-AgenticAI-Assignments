"""The M8 integration checks on the local Docker Compose stack (no model provider is called).

    python3 -m deploy.m8_checks --out DIR --check T-MEM-04 [--check ...]

The stack is the one `python3 -m deploy.compose_up` starts, under the project and host ports that
deploy/stackenv.py reads (A4_COMPOSE_PROJECT and the port variables), so that it does not touch another
session's stack. Each check writes a JSON result into DIR, which must lie outside the repository.

- T-MEM-04: `docker inspect` of the running stack: ReadonlyRootfs of desk, gate and counterparty, the named
  volumes of every container (only the database mounts one), and a write to the root file system in each of the
  three application containers, which must fail.

No secret value is read or written by these checks.
"""

from __future__ import annotations

import argparse
import datetime
import importlib
import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parent.parent
APPLICATION_SERVICES = ("desk", "gate", "counterparty")
DATABASE_SERVICE = "db"
DEFAULT_PROJECT = "csci599-a4"
EROFS = 30
WRITE_PROBE = "\n".join(
    (
        "import sys",
        "try:",
        "    open('/a4-m8-root-write-probe', 'w').write('x')",
        "except OSError as error:",
        "    print(type(error).__name__, error.errno)",
        "    sys.exit(3)",
        "print('written')",
    )
)


def project(env: Mapping[str, str]) -> str:
    """The project of the stack to inspect; a name that this build cannot honor is refused, never replaced."""
    try:
        stackenv = importlib.import_module("deploy.stackenv")
    except ModuleNotFoundError as error:
        if error.name != "deploy.stackenv":
            raise
        wanted = env.get("A4_COMPOSE_PROJECT", "")
        if wanted and wanted != DEFAULT_PROJECT:
            raise RuntimeError(f"this build runs only project {DEFAULT_PROJECT}, not {wanted}") from None
        return DEFAULT_PROJECT
    return str(stackenv.project(env))


def utc_now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def docker(*arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    done = subprocess.run(["docker", *arguments], capture_output=True, text=True, check=False, timeout=120)
    if check and done.returncode != 0:
        raise RuntimeError(f"docker {' '.join(arguments[:3])} failed: {done.stderr.strip()[-300:]}")
    return done


def containers(name: str) -> dict[str, str]:
    """The running containers of the project, by Compose service name."""
    listed = docker("ps", "--filter", f"label=com.docker.compose.project={name}", "--format", "{{json .}}")
    found = {}
    for line in listed.stdout.splitlines():
        row = json.loads(line)
        labels = dict(item.split("=", 1) for item in str(row.get("Labels", "")).split(",") if "=" in item)
        service = labels.get("com.docker.compose.service")
        if service:
            found[service] = str(row["Names"])
    return found


def mounts_of(container: str) -> list[dict[str, Any]]:
    inspected = json.loads(docker("inspect", container).stdout)[0]
    return [
        {
            "type": mount.get("Type"),
            "name": mount.get("Name"),
            "destination": mount.get("Destination"),
            "read_write": mount.get("RW"),
        }
        for mount in inspected.get("Mounts") or []
    ]


def read_only_root(container: str) -> bool:
    inspected = json.loads(docker("inspect", container).stdout)[0]
    return bool(inspected.get("HostConfig", {}).get("ReadonlyRootfs"))


def write_attempt(container: str) -> dict[str, Any]:
    # As root, so that the answer is the file system's and not the permission of an unprivileged user.
    done = docker("exec", "-u", "0", container, "python", "-c", WRITE_PROBE, check=False)
    words = done.stdout.split()
    read_only = done.returncode == 3 and words[-1:] == [str(EROFS)]
    return {"exit_status": done.returncode, "output": done.stdout.strip()[-200:], "refused": read_only}


def check_t_mem_04(env: Mapping[str, str]) -> dict[str, Any]:
    name = project(env)
    running = containers(name)
    services: dict[str, dict[str, Any]] = {}
    for service, container in sorted(running.items()):
        services[service] = {
            "container": container,
            "mounts": mounts_of(container),
            "read_only_root": read_only_root(container),
        }
    for service in APPLICATION_SERVICES:
        if service in services:
            services[service]["root_write"] = write_attempt(services[service]["container"])
    named = [
        (service, mount["name"])
        for service, entry in services.items()
        for mount in entry["mounts"]
        if mount["type"] == "volume"
    ]
    criteria = [
        {
            "criterion": "ReadonlyRootfs is true for desk, gate and counterparty",
            "passed": all(services.get(s, {}).get("read_only_root") is True for s in APPLICATION_SERVICES),
        },
        {
            "criterion": "the only named volume is mounted by the PostgreSQL service",
            "passed": bool(named) and all(service == DATABASE_SERVICE for service, _ in named),
        },
        {
            "criterion": "a write to the root file system fails in 3 of 3 application containers",
            "passed": sum(1 for s in APPLICATION_SERVICES if services.get(s, {}).get("root_write", {}).get("refused"))
            == 3,
        },
    ]
    return {
        "schema": "a4-m8-check/1",
        "check": "T-MEM-04",
        "method": "integration test: docker inspect of the running Compose stack and a write attempt in each "
        "application container",
        "project": name,
        "run_utc": utc_now(),
        "services": services,
        "named_volumes": [{"service": service, "volume": volume} for service, volume in named],
        "criteria": criteria,
        "passed": all(item["passed"] for item in criteria),
    }


CHECKS = {"T-MEM-04": check_t_mem_04}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--check", action="append", choices=sorted(CHECKS), required=True)
    arguments = parser.parse_args(argv)
    out = arguments.out.resolve()
    if out == ASSIGNMENT or ASSIGNMENT in out.parents:
        print("--out must lie outside the repository", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    status = 0
    for check in arguments.check:
        result = CHECKS[check](dict(os.environ))
        path = out / f"{check.lower()}.json"
        path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="ascii")
        print(f"{check}: {'pass' if result['passed'] else 'FAIL'} ({path.name})")
        status |= 0 if result["passed"] else 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
