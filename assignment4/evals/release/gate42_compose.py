"""The Compose half of check T-GATE-42: the failure drills of T-GATE-36 to T-GATE-39 on the release-candidate images,
with one (service, dependency, failure kind, phase) case for every dependency of the dependency inventory.

Prepares check T-GATE-42 (its Compose half: "each (service, dependency, failure kind, phase) case meets its T-GATE-36
to 39 condition", all four phases under Docker Compose, cases built from a dependency inventory of the RC tree). The
Cloud Run half (start-up on the deployed topology) is another module. The live run has not happened yet: the M10 lead
runs it on the release-candidate images; the tests run no Docker.

    python3 -m evals.release.gate42_compose --inventory FILE --out DIR [--check ID]... [--case TEXT]...
        [--model placeholder|double] [--double-script FILE] [--model-key-file PATH] [--images-from TEXT] [--dry-run]

Inputs:
- --inventory FILE: the JSON of scripts/dependency_inventory.py (schema a4-dependency-inventory/1) on the RC tree.
  Its SHA-256 and the case list built from it are written into every result.
- the release candidate's production images under this runner's own Compose project (built beforehand, for example
  with `A4_COMPOSE_PROJECT=csci599-a4-m10-gate42 A4_DESK_HOST_PORT=58580 A4_GATE_HOST_PORT=58581
  A4_COUNTERPARTY_HOST_PORT=58582 A4_EVAL_DB_HOST_PORT=55520 python3 -m deploy.compose_up --build`), the local
  secrets of deploy/compose/local-secrets/, and the fixture sign-in users of A4_HARNESS_CLERK,
  A4_HARNESS_CLERK_PASSWORD, A4_HARNESS_CONTROLLER and A4_HARNESS_CONTROLLER_PASSWORD (as deploy/drills.py needs).

The stack. Project csci599-a4-m10-gate42 only (PROJECT), desk, gate and counterparty on 127.0.0.1:58580-58582 and the
database on 127.0.0.1:55520 (deploy/stackenv.py variables, set for every command). Files: deploy/compose/compose.yaml
(the production images) and compose.db-port.yaml (the eval_ro reads), plus a guard overlay written into DIR that
resolves the two provider hosts to the container's own loopback address in desk and in counterparty (as
compose.drill.yaml does for desk), so no model call can leave. With --model double the guard is
deploy/compose/compose.double.yaml instead and the labelled model double of deploy/model_double.py runs in a
container of this project's tick image under the alias model-double, scripted with --double-script (posted to it on
standard input with `docker exec -i`, no host port, and posted again whenever the double is started again). The
script is built by scripts/gate42_double_script.py (`uv run --no-sync python scripts/gate42_double_script.py --out
FILE`), which this module never imports: the builder reaches src/ through deploy/, and this module imports no src/
module. The model key file is a placeholder for each provider (deploy/drills.py
placeholder_key_text) unless --model-key-file names another.

Before any Docker command the runner runs read-only checks (`docker ps -a` filtered on the project label, `lsof` on
the four host ports, `docker system df`) and refuses when a port is taken while the project has no container of this
runner (DIR/gate42-state.json lists the containers it started), or when the project holds a container it did not
start. Every command goes through a guard that refuses the default project csci599-a4, any name of another
csci599-a4-* project or image (csci599-a4-m8-desk, csci599-a4-m9-*, the default project's images), every prune, and a
compose command whose -p is not PROJECT; `down -v` therefore only ever reaches this project's own volume.

Reuse. deploy/drills.py is a frozen interface and is not edited: this module imports its case lists, tables, Stack,
Drill (case running, stub, tarpit, health and page probes, the in-flight cases, the ticks, SIGTERM) and its T-GATE-36
to 39 judges. Its hard-coded values (ports 8080-8082, database port 55434, project csci599-a4, its compose files, the
stub image and container names) are module globals read at call time; for the run they are rebound to this runner's
values by bound() and put back afterwards (CONTAINER_OF also gains counterparty, so the drills' stop, pause and stub
machinery breaks counterparty as a peer of desk). deploy.compose_up.PROJECT is rebound likewise.

Cases. Each inventory dependency that the drill tables of deploy/drills.py name keeps the drills' cases (database,
desk's model routes as the model provider, the peers gate and desk, the Compose secrets); each other dependency gets
the cases of NEW_DEPENDENCIES. A dependency in neither has no case: it is listed as uncovered and fails the criterion
of every phase. Failure kinds per dependency kind (the kinds of the rows: T-GATE-36 refused and hung for network
dependencies, absent and malformed for secrets; T-GATE-37 and T-GATE-38 refused, hung, 429 and 5xx; T-GATE-39 refused
and hung):
- peer (desk -> counterparty, the A2A vendor agents): refused (container stopped), hung (paused), 429 and 5xx (a stub
  under the alias counterparty), each in the kinds of each row: T-GATE-36 and T-GATE-39 refused and hung, T-GATE-37
  and T-GATE-38 all four, run by the drills' own episode, request, tick and shutdown code;
- secrets (A4_MODEL_KEY_FILE, A4_VENDOR_TOKEN_FILE, and ANTHROPIC_API_KEY and GEMINI_API_KEY inside the model key
  file): absent and malformed at start-up. desk and counterparty read both files once at start (A4_MODEL_KEY_FILE
  and A4_VENDOR_TOKEN_FILE name files under /run/secrets/), so the override is the file's Compose mount: absent drops
  the mount (the variable then names a missing file), malformed mounts a file that holds the drills' malformed value
  and no NAME=VALUE line; a missing key is a key file without that key's line, a malformed key is that line with
  the malformed value;
- schema: absent (a fresh volume of this project with the migration not applied; the services start with
  --no-deps) and malformed (one table that the service's database probe reads is renamed away as the database
  superuser on the database container's socket, and renamed back to restore). The services treat no schema as a
  database failure: without the migration the roles have no password, so the case is judged on the health entry
  database; a missing table degrades database by name (the guardrail tables of each service's probe);
- weights (desk): absent (A4_EMBEDDING_WEIGHTS_DIR names a folder that does not exist) and malformed (a folder of
  pinned file names holding the malformed value, bind-mounted read-only and named by A4_EMBEDDING_WEIGHTS_DIR), at
  start-up and at request time (T-GATE-37 with the in-flight intake, whose retrieval loads the embedder);
- model routes (counterparty) and start-up files: absent (an empty file bind-mounted read-only over the file in the
  container) and malformed (a corrupt file: "{malformed" for JSON, "{% malformed %}" for templates, the malformed
  value otherwise), at start-up. A file cannot be removed from a read-only image layer, so an empty file is the
  nearest a mount gives to absent.
Not applicable, stated in each result's not_applicable list and never made into a case: T-GATE-37 to 39 for secrets,
the schema, start-up files and counterparty's model routes (no failure kind of those rows applies to a file, a secret
or a schema read once at start-up; a database lost during operation is the database cases), T-GATE-38 and 39 for the
weights (read on first use by a request; the rows' kinds are network kinds), and the entry point deploy/launch.sh
among the start-up files (without it no process starts, so no clause of T-GATE-36 can be observed).

How a case is judged. The start-up cases use T-GATE-36's condition: 0 restarts 60 s after start, within 30 s a health
answer 200 under the drills' reason rule, pages needing no broken dependency answer 200, and an all-ok report within
60 s of the restore (the same process when the break is undone in place: containers, table renames, the migration).
A dependency with a health entry of its own is judged on that entry (HEALTH_ENTRY). One without (the vendor token file
of desk, GEMINI_API_KEY of desk, the weights, the start-up files) is judged on its markers: some configuration problem,
degraded reason or listed health field names it, and every degraded entry names it. The request, tick and shutdown
cases are the drills' own (T-GATE-37 to 39 conditions, recorded timeouts plus 5 s; desk's send timeout of
src/desk/vendors/peer.py for counterparty, desk's model call deadline for the weights). A weights request case also
needs the health field retrieval_embedder to show that the case reached the embedder.

The pages of a start-up file case. A page rendered from a template file needs that file, so the needs table of the
page clause says so: for a case whose file is a template, each page of deploy/drills.py STARTUP_PAGES that renders it
directly, through extends or include, or (a signed-in page) through the sign-in page login.html and the base.html it
extends, needs the file (page_files). ROUTE_TEMPLATES is the static table of the template each page renders (checked
against the routes' render calls by tests/test_m10_dependency_naming.py); extends and include are read from the
template files as text (TEMPLATE_DIRS), never by importing src/. For the case, REQUEST_NEEDS of deploy/drills.py is
rebound with the file's path added to those pages' needs and put back afterwards (request_needs, as bound() rebinds
the drills' globals), and startup_pages and startup_verdict run unchanged on a page case whose broken dependency is
that path: pages needing no broken dependency still answer 200. The pages needing the file, which startup_pages
skips, are then requested and judged as the runner judges a page that needs the broken dependency (deploy/drills.py
request_failures: within 15 s, never 500 or a reset, 503 with a reason), and the reason must name the file
(broken_page_failures). A signed-in page whose sign-in needs the file is not requested; its sign-in page is judged.
The tables of deploy/drills.py are unchanged: its own cases never break a start-up file.

The in-flight cases under the model double. The drills' task pool takes any development task, but under the double's
script some never reach an approval request even with every dependency healthy (the double's chooser judges no
text, so a payment term it cites may be refused and the case parks with evidence_gap); such a task cannot be an
in-flight case that "ends after recovery". So a --model double run with a case of T-GATE-37 to 39 first calibrates
the tasks (CALIBRATION_RULE, Gate42Drill.calibrate_tasks): on a fresh healthy stack each task's intake, its request
and, after the controller's approval, whether the case ended. Each phase then takes its tasks from the calibrated
ones (CalibratedTaskPool), and records the calibration's counts and every task left out. A case's route also
depends on what the volume has paid before, so a phase's volume can run out of tasks that reach a payment-run
request; when the drill finds no task for a case (SUPPLY_ERRORS), the case runs again once on a fresh volume, and its
result says so (fresh_volume). The judges are unchanged.

The double as the broken model provider. The drills break the provider through desk's configuration, so desk made
again with its normal configuration restores it (restore_model, and the restart of deploy/drills.py shutdown_case
before its parked case must finish). With the double, refused and hung stop and pause the double itself, which
therefore comes back whenever desk is made again with its normal configuration, right after desk (Gate42Stack.
recreate), as the drills remove the tarpit after desk: a call that hung in the old process dies with it.

Outputs, into DIR (outside the repository): one JSON per phase, t-gate-36.json to t-gate-39.json (schema
a4-gate42-compose/1; a run with --case writes names of its own), each holding the inventory's file name and SHA-256,
the planned cases of the phase built from it, the not-applicable list, the coverage (every inventory dependency and
whether it has a case), the stack, the task calibration's summary, the results and the criterion; and the task
calibration itself, gate42-task-calibration.json. Each file is scrubbed of the local secret values as
deploy/drills.py scrubs. Case overrides and files are written under DIR/overrides/. --dry-run prints the cases and
the Docker commands and runs nothing.

Exit status: 0 when every phase run passes, 1 when one fails (or a dry run finds an uncovered dependency), 2 on bad
input, a refused pre-flight check or missing images.

Expected run time on one machine: start-up about 80 episodes of 2 to 3 minutes (about 3 hours), request about 24
cases of 3 to 5 minutes, background work about 20 cases of 2 to 4 minutes, shutdown about 14 cases of 2 to 4 minutes:
6 to 7 hours in all.

Known limits. desk's production image runs the agent with the model reader, so a case that must reach an approval
request needs a working model path: with --model placeholder no intake gets past the model and the in-flight set-up of
T-GATE-37 to 39 fails as a drill error; --model double (the M10 lead's choice for those phases) needs the builder's
script (--double-script; without it the runner prints the builder command). The note of each entry says how the
service reports that dependency (the M10 naming fixes: desk's counterparty and weights entries, the key form checks,
the start-up checks of the packaged files); the runner judges every case as the row states and passes none by
default. A page whose template (or one it extends or includes) does not parse, cannot be read or is empty answers a
built-in page with HTTP 503 whose notice names the template in the words of the start-up problem
(src/servicekit/web.py render), which is what the needs-broken page rule above reads. An empty or corrupt base.html
or login.html breaks the sign-in, so the signed-in pages need those files and are not requested; GET /login (and
GET /status for base.html) answers that 503 page.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import functools
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parent.parent.parent
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import build_context, compose_up, drills, stackenv  # noqa: E402
from deploy.compose_prepare import COMPOSE_FILE  # noqa: E402

SCHEMA = "a4-gate42-compose/1"
INVENTORY_SCHEMA = "a4-dependency-inventory/1"
CHECK_ID = "T-GATE-42"
CHECKS = ("T-GATE-36", "T-GATE-37", "T-GATE-38", "T-GATE-39")
PHASES = {"T-GATE-36": "start-up", "T-GATE-37": "request time", "T-GATE-38": "background work", "T-GATE-39": "shutdown"}
SERVICES = drills.SERVICES
PROJECT = "csci599-a4-m10-gate42"
HOST_PORTS: dict[str, int] = {
    "A4_DESK_HOST_PORT": 58580,
    "A4_GATE_HOST_PORT": 58581,
    "A4_COUNTERPARTY_HOST_PORT": 58582,
    "A4_EVAL_DB_HOST_PORT": 55520,
}
SERVICE_PORT_VARIABLES = {
    "desk": "A4_DESK_HOST_PORT",
    "gate": "A4_GATE_HOST_PORT",
    "counterparty": "A4_COUNTERPARTY_HOST_PORT",
}
DB_PORT_FILE = "deploy/compose/compose.db-port.yaml"
DOUBLE_FILE = "deploy/compose/compose.double.yaml"
DOUBLE_SOURCE = ASSIGNMENT / "deploy" / "model_double.py"
DOUBLE_ALIAS = "model-double"
STATE_FILE = "gate42-state.json"
ENTRY_POINT = "deploy/launch.sh"
CONTAINER_ROOT = "/app"
MODEL_PLACEHOLDER, MODEL_DOUBLE = "placeholder", "double"
RESTART, SAME_PROCESS = "restart with the normal configuration", "same process"
REFUSE, HANG, HTTP_429, HTTP_5XX = drills.REFUSE, drills.HANG, drills.HTTP_429, drills.HTTP_5XX
ABSENT, MALFORMED = drills.ABSENT, drills.MALFORMED
ROW_KINDS: dict[str, tuple[str, ...]] = {
    "T-GATE-36": (REFUSE, HANG),
    "T-GATE-37": (REFUSE, HANG, HTTP_429, HTTP_5XX),
    "T-GATE-38": (REFUSE, HANG, HTTP_429, HTTP_5XX),
    "T-GATE-39": (REFUSE, HANG),
}
FILE_KINDS = (ABSENT, MALFORMED)
PASS_CONDITIONS = {
    "T-GATE-36": "the container runs with 0 restarts 60 s after start; within 30 s the health endpoint answers HTTP 200"
    " naming that dependency degraded and the others ok (the drills' reason rule); pages needing no broken"
    " dependency answer 200; once restored, the same process reports ok within 60 s (a break read at start-up is"
    " restored by a restart with the normal configuration)",
    "T-GATE-37": "every request is answered within the dependency's recorded timeout plus 5 s; those not needing it"
    " keep their healthy-baseline status, the rest get 503 with a reason, never 500 or a reset; each in-flight case is"
    " parked with a reason and ends after recovery (0 lost)",
    "T-GATE-38": "every tick call returns HTTP 200 with per-item outcomes within the recorded tick deadline; items"
    " needing the broken dependency stay pending with a recorded reason; after recovery the next tick completes each"
    " exactly once (0 lost, 0 duplicate deliveries or payments)",
    "T-GATE-39": "the process exits with code 0 within 10 s of SIGTERM and logs 0 unhandled exceptions; the in-flight"
    " case is completed or parked with a reason, and a parked case finishes after the next start (0 lost)",
}
NOT_APPLICABLE_READ_AT_START = (
    "no failure kind of this row (refused, hung, 429, 5xx) applies to it: it is read once at start-up and cannot fail"
    " while the process runs without a restart, which is the start-up case of T-GATE-36"
)
NOT_APPLICABLE_SCHEMA = (
    "no failure kind of this row applies to a schema; a database lost during operation is the database case of this row"
)
NOT_APPLICABLE_WEIGHTS = (
    "the weights are local files read on first use by a request (drilled at request time, T-GATE-37); this row's"
    " kinds are network kinds"
)
NOT_APPLICABLE_ENTRY_POINT = (
    "the image's entry point: without it no process starts, so no clause of T-GATE-36 can be observed"
)
# The tables that each service's database probe reads (its GUARDRAIL_TABLES), one per service: renamed away for the
# malformed schema case and renamed back to restore.
SCHEMA_TABLES = {"desk": "kb.sections", "gate": "approvals.outbox", "counterparty": "telemetry.vendor_ingress_requests"}
# The model key file and the vendor token file as Compose mounts (deploy/drills.py OTHER_MOUNTS holds the same pairs).
SECRET_FILE_MOUNTS = {
    "secret:A4_MODEL_KEY_FILE": ("model_keys", "model-keys.env"),
    "secret:A4_VENDOR_TOKEN_FILE": ("vendor_tokens", "vendor-tokens.env"),
}
KEY_SECRETS = {"secret:ANTHROPIC_API_KEY": "ANTHROPIC_API_KEY", "secret:GEMINI_API_KEY": "GEMINI_API_KEY"}
WEIGHTS_ABSENT_DIR = "/gate42-weights-absent"
WEIGHTS_MOUNT_DIR = "/gate42-weights"
REPORT_FIELDS = ("status", "retrieval_embedder", "vendor_agents_listed")
# Timeouts the drill tables do not record: (service, dependency) -> (source file, constant, what it bounds).
EXTRA_TIMEOUTS: dict[tuple[str, str], tuple[str, str, str]] = {
    ("desk", "counterparty"): ("src/desk/vendors/peer.py", "SEND_TIMEOUT_SECONDS", "one blocking A2A send"),
    ("desk", "weights"): (
        "src/desk/model_factory.py",
        "CALL_DEADLINE_SECONDS",
        "the weights have no timeout of their own; a request that reaches retrieval is bounded by the model deadline",
    ),
}


class Gate42Error(RuntimeError):
    """The runner cannot go on: bad input, a refused pre-flight check, a refused command."""


# ---------------------------------------------------------------------------------------------------------
# The case tables of the dependencies that deploy/drills.py does not name


@dataclass(frozen=True)
class NewDependency:
    """One dependency of the inventory that the drill tables do not name, and how T-GATE-42 drills it."""

    service: str
    dependency: str
    kind: str
    phases: Mapping[str, tuple[str, ...]]
    method: str
    health_entry: str | None
    markers: tuple[str, ...] = ()
    health_fields: tuple[str, ...] = ()
    not_applicable: Mapping[str, str] = field(default_factory=dict)
    note: str = ""


def _start_only(*, rest: str = NOT_APPLICABLE_READ_AT_START) -> dict[str, Any]:
    return {
        "phases": {"T-GATE-36": FILE_KINDS},
        "not_applicable": dict.fromkeys(CHECKS[1:], rest),
    }


_KEY_FILE = (
    "the model key file's Compose mount: absent drops it (A4_MODEL_KEY_FILE names a missing file), malformed mounts a"
    " file with no NAME=VALUE line"
)
_TOKEN_FILE = (
    "the vendor token file's Compose mount: absent drops it (A4_VENDOR_TOKEN_FILE names a missing file), malformed"
    " mounts a file with no A4_VENDOR_TOKEN_ line"
)
_KEY = "the model key file mounted with that key's line left out (absent) or holding the malformed value (malformed)"
_FILES = (
    "per file of the inventory's list: an empty file (absent) or a corrupt one (malformed) bind-mounted read-only"
    " over the file in the container"
)
_SCHEMA = (
    "absent: a fresh volume with the migration not applied, the services started with --no-deps; malformed: one"
    " table of the service's database probe renamed away (SCHEMA_TABLES)"
)
_FORM_NOTE = (
    "desk and counterparty check a key's form at start-up (KEY_FORM of src/desk/model_factory.py and"
    " src/counterparty/voice.py: one token of 20 to 512 letters, digits, '.', '-' or '_') and name the variable,"
    " never the value; the key is still used"
)
_FILE_NOTE = (
    "the services check their packaged files at start-up and name a broken one as a configuration problem: every"
    " template and the trace schema file (src/servicekit/web.py ServiceRuntime), desk's schema files"
    " (src/desk/app.py SCHEMA_FILES) and desk's model routes (src/desk/model_factory.py load_routes, also in the"
    " model_provider reason); a page whose template fails or is empty answers a built-in 503 page that names it, and"
    " the pages that need a broken template are judged as needing the broken dependency (page_files)"
)

NEW_DEPENDENCIES: dict[tuple[str, str], NewDependency] = {
    (entry.service, entry.dependency): entry
    for entry in (
        NewDependency(
            "desk",
            "peer:counterparty",
            "peer",
            {check: ROW_KINDS[check] for check in CHECKS},
            "the counterparty container stopped (refused), paused (hung), or replaced by the drills' stub under the"
            " alias counterparty answering 429 or 503",
            "counterparty",
            note="desk's health endpoint has a counterparty entry whenever its wiring contacts vendors (src/desk/app.py"
            " _counterparty_dependency): counterparty's liveness endpoint, read on every report as gate's is",
        ),
        NewDependency(
            "desk",
            "schema",
            "schema",
            method=_SCHEMA,
            health_entry="database",
            **_start_only(rest=NOT_APPLICABLE_SCHEMA),
        ),
        NewDependency(
            "desk",
            "secret:A4_MODEL_KEY_FILE",
            "secret",
            method=_KEY_FILE,
            health_entry="model_provider",
            **_start_only(),
        ),
        NewDependency(
            "desk",
            "secret:A4_VENDOR_TOKEN_FILE",
            "secret",
            method=_TOKEN_FILE,
            health_entry=None,
            markers=("A4_VENDOR_TOKEN_FILE", "vendor token"),
            **_start_only(),
        ),
        NewDependency(
            "desk",
            "secret:ANTHROPIC_API_KEY",
            "secret",
            method=_KEY,
            health_entry="model_provider",
            note=_FORM_NOTE,
            **_start_only(),
        ),
        NewDependency(
            "desk",
            "secret:GEMINI_API_KEY",
            "secret",
            method=_KEY,
            health_entry=None,
            markers=("GEMINI_API_KEY",),
            note="the fallback route's key: desk lists a missing or malformed one as a configuration problem naming"
            " GEMINI_API_KEY; " + _FORM_NOTE,
            **_start_only(),
        ),
        NewDependency(
            "desk", "startup_files", "startup_file", method=_FILES, health_entry=None, note=_FILE_NOTE, **_start_only()
        ),
        NewDependency(
            "desk",
            "weights",
            "weights",
            {"T-GATE-36": FILE_KINDS, "T-GATE-37": FILE_KINDS},
            "absent: A4_EMBEDDING_WEIGHTS_DIR names a folder that does not exist; malformed: a folder of the pinned"
            " file names holding the malformed value, bind-mounted read-only and named by A4_EMBEDDING_WEIGHTS_DIR",
            None,
            markers=("WeightsError", "weights", "embedder"),
            health_fields=("retrieval_embedder",),
            not_applicable={"T-GATE-38": NOT_APPLICABLE_WEIGHTS, "T-GATE-39": NOT_APPLICABLE_WEIGHTS},
            note="desk checks the pinned files' sizes and SHA-256 digests at start-up without loading the model"
            " (src/desk/memory/service.py LazyPinnedEmbedder.check_files) and reports a weights health entry, which"
            " also names a load that fails later; the embedder itself still loads on first use",
        ),
        NewDependency(
            "gate",
            "schema",
            "schema",
            method=_SCHEMA,
            health_entry="database",
            **_start_only(rest=NOT_APPLICABLE_SCHEMA),
        ),
        NewDependency(
            "gate", "startup_files", "startup_file", method=_FILES, health_entry=None, note=_FILE_NOTE, **_start_only()
        ),
        NewDependency(
            "counterparty",
            "model_routes",
            "model_routes",
            method="src/counterparty/model_routes.json: an empty file (absent) or a corrupt one (malformed)"
            " bind-mounted read-only over it",
            health_entry="a2a_link",
            note="counterparty reads its routes while it builds the vendor link; a file it cannot read is named on"
            " a2a_link (src/counterparty/voice.py read_routes) and the service starts without routes",
            **_start_only(),
        ),
        NewDependency(
            "counterparty",
            "schema",
            "schema",
            method=_SCHEMA,
            health_entry="database",
            **_start_only(rest=NOT_APPLICABLE_SCHEMA),
        ),
        NewDependency(
            "counterparty",
            "secret:A4_MODEL_KEY_FILE",
            "secret",
            method=_KEY_FILE,
            health_entry="a2a_link",
            **_start_only(),
        ),
        NewDependency(
            "counterparty",
            "secret:A4_VENDOR_TOKEN_FILE",
            "secret",
            method=_TOKEN_FILE,
            health_entry="a2a_link",
            **_start_only(),
        ),
        NewDependency(
            "counterparty",
            "secret:ANTHROPIC_API_KEY",
            "secret",
            method=_KEY,
            health_entry="a2a_link",
            note="the vendor agents need one key of the two: with this one absent they run on the other, and"
            " counterparty names the absent key on a2a_link (src/counterparty/voice.py key_problems); " + _FORM_NOTE,
            **_start_only(),
        ),
        NewDependency(
            "counterparty",
            "secret:GEMINI_API_KEY",
            "secret",
            method=_KEY,
            health_entry="a2a_link",
            note="as ANTHROPIC_API_KEY: one key of the two is enough for the vendor agents, and an absent one is named"
            " on a2a_link; " + _FORM_NOTE,
            **_start_only(),
        ),
        NewDependency(
            "counterparty",
            "startup_files",
            "startup_file",
            method=_FILES,
            health_entry=None,
            note=_FILE_NOTE,
            **_start_only(),
        ),
    )
}


def covers(service: str, dependency: str) -> list[str]:
    """The entries of this module's tables that name the dependency (scripts/dependency_inventory.py reads them)."""
    entry = NEW_DEPENDENCIES.get((service, dependency))
    if entry is None:
        return []
    phases = ", ".join(f"{check} {'/'.join(kinds)}" for check, kinds in entry.phases.items())
    return [f"evals/release/gate42_compose.py NEW_DEPENDENCIES[{service}, {dependency}]: {phases}"]


# ---------------------------------------------------------------------------------------------------------
# Cases built from the inventory


@dataclass(frozen=True)
class Gate42Case:
    check: str
    service: str
    dependency: str  # the inventory id
    dependency_kind: str  # the inventory kind
    failure_kind: str
    source: str  # "drills" (deploy/drills.py tables) or "gate42" (NEW_DEPENDENCIES)
    method: str
    drill_dependency: str | None = None  # the drills' name, when the drills' code runs the case
    secret_label: str | None = None
    target: str | None = None  # the file of a start-up file case
    health_entry: str | None = None
    markers: tuple[str, ...] = ()
    health_fields: tuple[str, ...] = ()
    note: str = ""

    @property
    def case_id(self) -> str:
        shown = self.dependency if self.target is None else f"{self.dependency}[{self.target}]"
        return f"{self.check}:{self.service}/{shown}/{self.failure_kind}"

    def drill_case(self) -> drills.Case:
        """The drills' case that runs this one (its dependency name is the drills' or this module's)."""
        return drills.Case(
            self.check, self.service, self.drill_dependency or self.dependency, self.failure_kind, self.secret_label
        )

    def as_dict(self) -> dict[str, Any]:
        found: dict[str, Any] = {
            "case": self.case_id,
            "check": self.check,
            "phase": PHASES[self.check],
            "service": self.service,
            "dependency": self.dependency,
            "dependency_kind": self.dependency_kind,
            "failure_kind": self.failure_kind,
            "source": self.source,
            "method": self.method,
            "pass_condition": PASS_CONDITIONS[self.check],
            "judged_on": f"health entry {self.health_entry}"
            if self.health_entry
            else f"markers {list(self.markers)}"
            if self.markers
            else "the drills' judge",
        }
        if self.target is not None:
            found["target"] = self.target
        if self.drill_dependency is not None:
            found["drill_dependency"] = self.drill_dependency
        if self.secret_label is not None:
            found["secret_label"] = self.secret_label
        if self.note:
            found["note"] = self.note
        return found


@dataclass
class CasePlan:
    cases: list[Gate42Case] = field(default_factory=list)
    not_applicable: list[dict[str, Any]] = field(default_factory=list)
    coverage: list[dict[str, Any]] = field(default_factory=list)

    @property
    def uncovered(self) -> list[dict[str, Any]]:
        return [item for item in self.coverage if not item["cases"]]


def drill_mapping(service: str, dependency: str) -> list[tuple[str, str | None]]:
    """The drills' (dependency, secret label) pairs that an inventory dependency is, by the drills' tables."""
    network = drills.NETWORK_DEPENDENCIES.get(service, ())
    if dependency == "database" and "database" in network:
        return [("database", None)]
    if dependency == "model_routes" and "model_provider" in network:
        return [("model_provider", None)]
    if dependency.startswith("peer:") and dependency[5:] in network:
        return [(dependency[5:], None)]
    if dependency.startswith("secret:"):
        return [
            (mount.dependency, mount.label)
            for mount in drills.SERVICE_SECRETS.get(service, ())
            if mount.target == dependency[7:]
        ]
    return []


def drill_cases_of(check: str) -> list[drills.Case]:
    return {
        "T-GATE-36": drills.startup_cases,
        "T-GATE-37": drills.request_cases,
        "T-GATE-38": drills.tick_cases,
        "T-GATE-39": drills.shutdown_cases,
    }[check]()


def routes_file(entry: Mapping[str, Any]) -> str | None:
    for place in entry.get("found_in", []):
        if str(place).endswith("model_routes.json") and " " not in str(place):
            return str(place)
    return None


def startup_targets(entry: Mapping[str, Any]) -> list[str]:
    files = entry.get("detail", {}).get("files", [])
    return [str(item["path"]) for item in files if isinstance(item, Mapping) and item.get("path")]


def build_cases(inventory: Mapping[str, Any]) -> CasePlan:
    """Every (service, dependency, failure kind, phase) case of the inventory, the not-applicable entries and the
    coverage of each dependency."""
    plan = CasePlan()
    drill_lists = {check: drill_cases_of(check) for check in CHECKS}
    services = inventory.get("services", {})
    for service in SERVICES:
        for entry in services.get(service, {}).get("dependencies", []):
            dependency, kind = str(entry["id"]), str(entry.get("kind"))
            made: list[Gate42Case] = []
            mapped = drill_mapping(service, dependency)
            if mapped:
                for check in CHECKS:
                    found = [
                        case
                        for case in drill_lists[check]
                        if case.service == service and (case.dependency, case.secret) in mapped
                    ]
                    made += [
                        Gate42Case(
                            check,
                            service,
                            dependency,
                            kind,
                            case.kind,
                            "drills",
                            "deploy/drills.py " + drills_method(case),
                            drill_dependency=case.dependency,
                            secret_label=case.secret,
                        )
                        for case in found
                    ]
                    if not found:
                        reason = (
                            NOT_APPLICABLE_READ_AT_START
                            if dependency.startswith("secret:")
                            else f"{service} has no background work (no tick endpoint)"
                            if check == "T-GATE-38"
                            else "the drill tables hold no case of this row"
                        )
                        plan.not_applicable.append(
                            {"check": check, "service": service, "dependency": dependency, "reason": reason}
                        )
            elif (service, dependency) in NEW_DEPENDENCIES:
                made, skipped = new_cases(NEW_DEPENDENCIES[(service, dependency)], entry)
                plan.not_applicable += skipped
            plan.cases += made
            plan.coverage.append(
                {
                    "service": service,
                    "dependency": dependency,
                    "kind": kind,
                    "source": "drills" if mapped else "gate42" if made else None,
                    "cases": len(made),
                }
            )
    return plan


def new_cases(table: NewDependency, entry: Mapping[str, Any]) -> tuple[list[Gate42Case], list[dict[str, Any]]]:
    made: list[Gate42Case] = []
    skipped = [
        {"check": check, "service": table.service, "dependency": table.dependency, "reason": reason}
        for check, reason in table.not_applicable.items()
    ]
    targets: list[str | None] = [None]
    if table.kind == "startup_file":
        listed = startup_targets(entry)
        if ENTRY_POINT in listed:
            skipped.append(
                {
                    "check": "T-GATE-36",
                    "service": table.service,
                    "dependency": table.dependency,
                    "target": ENTRY_POINT,
                    "reason": NOT_APPLICABLE_ENTRY_POINT,
                }
            )
        targets = [path for path in listed if path != ENTRY_POINT]
    elif table.kind == "model_routes":
        targets = [routes_file(entry) or f"src/{table.service}/model_routes.json"]
    drill_dependency = table.dependency[5:] if table.kind == "peer" else None
    if table.kind == "weights":
        drill_dependency = "weights"
    for check, kinds in table.phases.items():
        for target in targets:
            markers = table.markers or ((Path(target).name,) if target and table.health_entry is None else ())
            made += [
                Gate42Case(
                    check,
                    table.service,
                    table.dependency,
                    table.kind,
                    kind,
                    "gate42",
                    table.method,
                    drill_dependency=drill_dependency,
                    target=target if table.kind in ("startup_file", "model_routes") else None,
                    health_entry=table.health_entry,
                    markers=markers,
                    health_fields=table.health_fields,
                    note=table.note,
                )
                for kind in kinds
            ]
    return made, skipped


def drills_method(case: drills.Case) -> str:
    return {
        "T-GATE-36": "Drill.startup_episode",
        "T-GATE-37": "Drill.request_case",
        "T-GATE-38": "Drill.desk_tick_case" if case.service == "desk" else "Drill.gate_tick_case",
        "T-GATE-39": "Drill.shutdown_case",
    }[case.check]


def runs_in_drill_episode(case: Gate42Case) -> bool:
    """Start-up cases that deploy/drills.py startup_episode runs as they are: its network breaks and its secrets."""
    return case.source == "drills" or case.dependency_kind == "peer"


def episode_key(case: Gate42Case) -> tuple[str, str, str]:
    """Start-up cases of this module with the same break run together (one per service in an episode)."""
    if case.dependency_kind == "schema":
        return ("schema", "" if case.failure_kind == ABSENT else case.service, case.failure_kind)
    if case.target is not None:
        return ("file", case.target, case.failure_kind)
    return (case.dependency, "", case.failure_kind)


def grouped(cases: Sequence[Gate42Case]) -> list[tuple[tuple[str, str, str], list[Gate42Case]]]:
    groups: dict[tuple[str, str, str], list[Gate42Case]] = {}
    for case in cases:
        groups.setdefault(episode_key(case), []).append(case)
    return list(groups.items())


def selected(cases: Sequence[Gate42Case], checks: Sequence[str], texts: Sequence[str]) -> list[Gate42Case]:
    return [
        case for case in cases if case.check in checks and (not texts or any(text in case.case_id for text in texts))
    ]


# ---------------------------------------------------------------------------------------------------------
# Breaks of this module's start-up cases (pure: the runner and the dry run use the same plan)


@dataclass
class BreakPlan:
    override_text: str = ""
    files: dict[Path, bytes] = field(default_factory=dict)
    sql_break: list[str] = field(default_factory=list)
    sql_restore: list[str] = field(default_factory=list)
    fresh_without_schema: bool = False
    restore_mode: str = RESTART
    description: list[str] = field(default_factory=list)


def corrupt_content(path: str) -> bytes:
    if path.endswith(".json"):
        return b"{" + drills.MALFORMED_VALUE.encode("ascii")
    if path.endswith(".html"):
        return b"{% " + drills.MALFORMED_VALUE.encode("ascii") + b" %}"
    return drills.MALFORMED_VALUE.encode("ascii")


def key_file_text(dropped: str | None = None, malformed: str | None = None) -> str:
    """A model key file: a placeholder for each provider, without one key's line or with it malformed."""
    lines = []
    for name in drills.KEY_NAMES:
        if name == dropped:
            continue
        lines.append(f"{name}={drills.MALFORMED_VALUE if name == malformed else drills.PLACEHOLDER}\n")
    return "".join(lines)


def slug(text: str) -> str:
    return "".join(character if character.isalnum() else "-" for character in text.lower()).strip("-")


def container_path(path: str) -> str:
    return f"{CONTAINER_ROOT}/{path}"


def break_plan(group: Sequence[Gate42Case], folder: Path) -> BreakPlan:
    """The Compose override, the files, the SQL and the restore of one start-up episode of this module."""
    plan = BreakPlan()
    blocks: dict[str, dict[str, Any]] = {}
    secret_files: dict[str, Path] = {}
    first = group[0]
    kind = first.failure_kind
    if first.dependency_kind == "schema":
        if kind == ABSENT:
            plan.fresh_without_schema = True
            plan.restore_mode = SAME_PROCESS
            plan.description.append("down -v of this project, the database alone, the services with --no-deps")
            plan.description.append("restore: the migration run (docker compose up migrate), then the same process")
        else:
            plan.restore_mode = SAME_PROCESS
            for case in group:
                table = SCHEMA_TABLES[case.service]
                schema_name, _, name = table.partition(".")
                plan.sql_break.append(f"ALTER TABLE {table} RENAME TO {name}_gate42_hidden")
                plan.sql_restore.append(f"ALTER TABLE {schema_name}.{name}_gate42_hidden RENAME TO {name}")
                plan.description.append(f"{case.service}: table {table} renamed away, renamed back to restore")
        return plan
    for case in group:
        block = blocks.setdefault(case.service, {"secrets": None, "volumes": [], "environment": {}})
        if case.dependency in SECRET_FILE_MOUNTS or case.dependency in KEY_SECRETS:
            mount = SECRET_FILE_MOUNTS.get(case.dependency, SECRET_FILE_MOUNTS["secret:A4_MODEL_KEY_FILE"])
            kept = [(m.source, m.target) for m in drills.SERVICE_SECRETS[case.service]]
            kept += list(drills.OTHER_MOUNTS[case.service])
            if case.dependency in SECRET_FILE_MOUNTS and kind == ABSENT:
                kept = [pair for pair in kept if pair != mount]
                plan.description.append(f"{case.service}: the mount {mount[0]} -> {mount[1]} dropped")
            else:
                source = f"gate42_{slug(case.dependency)}_{kind}"
                if case.dependency in KEY_SECRETS:
                    variable = KEY_SECRETS[case.dependency]
                    text = key_file_text(
                        dropped=variable if kind == ABSENT else None, malformed=variable if kind == MALFORMED else None
                    )
                else:
                    text = drills.MALFORMED_VALUE
                path = folder / f"{source}.txt"
                plan.files[path] = text.encode("ascii")
                secret_files[source] = path
                kept = [(source, target) if (src, target) == mount else (src, target) for src, target in kept]
                plan.description.append(f"{case.service}: {mount[1]} mounted from {path.name}")
            block["secrets"] = kept
        elif case.dependency_kind == "weights":
            if kind == ABSENT:
                block["environment"]["A4_EMBEDDING_WEIGHTS_DIR"] = WEIGHTS_ABSENT_DIR
                plan.description.append(f"desk: A4_EMBEDDING_WEIGHTS_DIR={WEIGHTS_ABSENT_DIR} (no such folder)")
            else:
                directory = folder / "weights-malformed"
                for name in weights_names():
                    plan.files[directory / name] = drills.MALFORMED_VALUE.encode("ascii")
                block["volumes"].append(f"{directory.as_posix()}:{WEIGHTS_MOUNT_DIR}:ro")
                block["environment"]["A4_EMBEDDING_WEIGHTS_DIR"] = WEIGHTS_MOUNT_DIR
                plan.description.append(f"desk: corrupt weights mounted at {WEIGHTS_MOUNT_DIR}")
        elif case.target is not None:
            path = folder / f"file-{slug(case.target)}-{kind}{Path(case.target).suffix}"
            plan.files[path] = b"" if kind == ABSENT else corrupt_content(case.target)
            entry = f"{path.as_posix()}:{container_path(case.target)}:ro"
            if entry not in block["volumes"]:
                block["volumes"].append(entry)
            plan.description.append(f"{case.service}: {container_path(case.target)} {kind} (bind mount)")
        else:
            raise Gate42Error(f"no break is known for {case.case_id}")
    plan.override_text = override_text(blocks, secret_files)
    return plan


def weights_names() -> tuple[str, ...]:
    return ("model.onnx", "tokenizer.json")


def override_text(blocks: Mapping[str, Mapping[str, Any]], secret_files: Mapping[str, Path]) -> str:
    lines = ["services:"]
    for service, block in blocks.items():
        lines.append(f"  {service}:")
        if block.get("secrets") is not None:
            kept = block["secrets"]
            lines.append("    secrets: !override" + ("" if kept else " []"))
            for source, target in kept:
                lines += [f"      - source: {source}", f"        target: {target}"]
        if block.get("volumes"):
            lines.append("    volumes:")
            lines += [f'      - "{entry}"' for entry in block["volumes"]]
        if block.get("environment"):
            lines.append("    environment:")
            lines += [f'      {name}: "{value}"' for name, value in block["environment"].items()]
    if secret_files:
        lines.append("secrets:")
        for source, path in secret_files.items():
            lines += [f"  {source}:", f'    file: "{path.as_posix()}"']
    return "\n".join(lines) + "\n"


def guard_text() -> str:
    """The guard overlay of the placeholder model path: the provider hosts resolve to the container's loopback address
    in desk and in counterparty."""
    lines = ["services:"]
    for service in ("desk", "counterparty"):
        lines += [f"  {service}:", "    extra_hosts:"]
        lines += [f'      - "{host}:127.0.0.1"' for host in drills.PROVIDER_HOSTS]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------------------
# Judges of this module's start-up cases (the drills' judges do the rest)


def names_by_markers(report: Any, markers: Sequence[str], fields: Sequence[str] = ()) -> bool:
    """A dependency without a health entry of its own: a configuration problem, a degraded reason or a listed field
    names it, and every degraded entry names it."""
    body = drills.mapping(report)
    reasons = [
        str(drills.mapping(entry).get("reason") or "")
        for entry in drills.mapping(body.get("dependencies")).values()
        if drills.mapping(entry).get("state") != "ok"
    ]
    problems = body.get("configuration_problems")
    texts = [str(item) for item in problems] if isinstance(problems, list) else []
    texts += reasons + [str(body[name]) for name in fields if body.get(name)]

    def holds(text: str) -> bool:
        return any(marker.lower() in text.lower() for marker in markers)

    return bool(markers) and any(holds(text) for text in texts) and all(holds(reason) for reason in reasons)


MARKER_SENTINEL = "gate42:judged-on-markers"

# ---------------------------------------------------------------------------------------------------------
# The pages of a start-up file case that need the broken file (the needs table of T-GATE-36's page clause)

# The template folders of each service in the order of its loader (src/servicekit/web.py template_environment: the
# service's own folder first, then the kit's). Read as text here; no src/ module is imported.
TEMPLATE_DIRS: dict[str, tuple[str, ...]] = {
    "desk": ("src/desk/templates", "src/servicekit/templates"),
    "gate": ("src/gate/templates", "src/servicekit/templates"),
    "counterparty": (),
}
# The template that each page of deploy/drills.py STARTUP_PAGES renders (its route's render call; the status page
# renders the service's status template), () for a page that renders none. tests/test_m10_dependency_naming.py checks
# this table against the routes' actual render calls in src/desk and src/gate.
ROUTE_TEMPLATES: dict[tuple[str, str], tuple[str, ...]] = {
    **{(service, page): () for service in SERVICES for page in ("GET /health", "GET /health/live")},
    ("counterparty", "GET /status"): (),
    ("desk", "GET /status"): ("desk_status.html",),
    ("desk", "GET /login"): ("login.html",),
    ("desk", "GET /"): ("queue.html",),
    ("gate", "GET /status"): ("status.html",),
    ("gate", "GET /login"): ("login.html",),
    ("gate", "GET /"): ("inbox.html",),
    ("gate", "GET /payment-run"): ("payment_run.html",),
}
# The sign-in of the signed-in pages (deploy/drills.py Drill.sign_in): GET /login renders its form, a POST that
# succeeds is a redirect.
SIGN_IN_PAGE = "GET /login"
_TEMPLATE_REFERENCE = re.compile(r"""\{%-?\s*(?:extends|include|import|from)\s+["']([^"']+)["']""")
# How long a page that needs the broken file may take to answer: the drills' page request timeout.
BROKEN_PAGE_BOUND_SECONDS = 15.0


def template_path(service: str, name: str) -> str | None:
    """The file (relative to the assignment) that the service's loader finds for a template name, or None."""
    for folder in TEMPLATE_DIRS.get(service, ()):
        if (ASSIGNMENT / folder / name).is_file():
            return f"{folder}/{name}"
    return None


@functools.cache
def template_files(service: str, name: str) -> frozenset[str]:
    """The files of a template and of every template it extends, includes or imports, transitively, read as text
    from the tree (the healthy files: a case breaks a mounted copy, never these)."""
    found: set[str] = set()
    todo = [name]
    seen: set[str] = set()
    while todo:
        current = todo.pop()
        if current in seen:
            continue
        seen.add(current)
        path = template_path(service, current)
        if path is None:
            continue
        found.add(path)
        todo += _TEMPLATE_REFERENCE.findall((ASSIGNMENT / path).read_text(encoding="utf-8"))
    return frozenset(found)


def signed_in_page(service: str, page: str) -> bool:
    """A page that deploy/drills.py startup_pages requests through the sign-in (it needs something)."""
    return bool(drills.REQUEST_NEEDS.get((service, page)))


def page_files(service: str, page: str) -> frozenset[str]:
    """The template files a page needs: those it renders directly, through extends or include, and for a signed-in
    page those of the sign-in page (login.html and base.html)."""
    names = list(ROUTE_TEMPLATES.get((service, page), ()))
    if signed_in_page(service, page):
        names += ROUTE_TEMPLATES[(service, SIGN_IN_PAGE)]
    files: set[str] = set()
    for name in names:
        files |= template_files(service, name)
    return frozenset(files)


def pages_needing(service: str, target: str) -> list[str]:
    """The pages of STARTUP_PAGES that need the file."""
    return [page for page in drills.STARTUP_PAGES.get(service, ()) if target in page_files(service, page)]


def file_request_needs(target: str) -> dict[tuple[str, str], frozenset[str]]:
    """deploy/drills.py REQUEST_NEEDS with the file added to the needs of each page of STARTUP_PAGES that needs it
    (the file's path is the broken dependency's name in the page case of a start-up file case)."""
    return {
        (service, page): needs | {target} if page in pages_needing(service, target) else needs
        for (service, page), needs in drills.REQUEST_NEEDS.items()
    }


@contextmanager
def request_needs(needs: Mapping[tuple[str, str], frozenset[str]] | None) -> Iterator[None]:
    """deploy/drills.py REQUEST_NEEDS rebound to the given table (as bound() rebinds the drills' globals), put back
    on exit; None leaves it as it is."""
    if needs is None:
        yield
        return
    saved = drills.REQUEST_NEEDS
    try:
        drills.REQUEST_NEEDS = dict(needs)
        yield
    finally:
        drills.REQUEST_NEEDS = saved


def broken_target(case: Gate42Case) -> str | None:
    """The file of a start-up file case, the broken dependency of its page case; None for any other case."""
    return case.target if case.dependency_kind == "startup_file" else None


def broken_page_failures(case: Gate42Case, pages: Sequence[Mapping[str, Any]]) -> list[str]:
    """The pages of a start-up file case that need the broken file, judged as the runner judges a page that needs
    the broken dependency (deploy/drills.py request_failures: answered within the bound, never 500 or a reset, 503
    with a reason), and the reason names the file (the case's markers). A signed-in page whose sign-in needs the
    file is not requested: its sign-in page is judged instead."""
    if broken_target(case) is None:
        return []
    failures: list[str] = []
    for page in pages:
        if not page.get("needs_broken") or page.get("skipped"):
            continue
        found = drills.request_failures(page, baseline_status=None, bound=BROKEN_PAGE_BOUND_SECONDS)
        reason = str(page.get("reason") or "")
        if not found and not any(marker.lower() in reason.lower() for marker in case.markers):
            found.append(f"{page.get('request')}: needs the broken file but its reason does not name it ({reason})")
        failures += found
    return failures


def case_test(case: Gate42Case) -> Callable[[Any], bool]:
    if case.health_entry:
        return functools.partial(drills.names_only, broken=case.health_entry)
    return functools.partial(names_by_markers, markers=case.markers, fields=case.health_fields)


def startup_judgement(case: Gate42Case, observation: Mapping[str, Any]) -> dict[str, Any]:
    """T-GATE-36 for one case of this module: deploy/drills.py startup_verdict on the case's health entry; for a case
    judged on markers, the same verdict with its health clause replaced by the marker test."""
    pages = observation.get("pages", [])
    if case.health_entry:
        verdict = drills.startup_verdict(observation, case.health_entry)
        failures = [*verdict["failures"], *broken_page_failures(case, pages)]
        return {**verdict, "pass": not failures, "failures": failures}
    verdict = drills.startup_verdict(observation, MARKER_SENTINEL)
    failures = [text for text in verdict["failures"] if not text.startswith("no health report within")]
    matched = drills.first_poll(observation.get("polls", []), case_test(case), drills.HEALTH_WITHIN_SECONDS)
    if matched is None:
        failures.insert(
            0,
            f"no health report within {drills.HEALTH_WITHIN_SECONDS:g} s named the dependency (markers"
            f" {list(case.markers)}) in a configuration problem, a degraded reason or the fields"
            f" {list(case.health_fields)}, with every degraded entry naming it",
        )
    failures += broken_page_failures(case, pages)
    found: dict[str, Any] = {
        "pass": not failures,
        "failures": failures,
        "health_match_seconds": matched.get("t") if matched else None,
        "degraded_naming_the_cause": [],
        "restored_ok_seconds": verdict["restored_ok_seconds"],
    }
    if broken_target(case) is not None:
        found["pages_needing_the_file"] = [page.get("request") for page in pages if page.get("needs_broken")]
    return found


def embedder_failures(state: str | None) -> list[str]:
    """A weights request case: the case's retrieval reached the embedder, whose state then names the failure."""
    if state is None or not state.startswith(("unavailable", "failed on a query")):
        return [
            f"the in-flight case did not reach the embedder (retrieval_embedder: {state}); the weights were not used"
        ]
    return []


def coverage_failures(plan: CasePlan) -> list[str]:
    return [f"{item['service']} {item['dependency']} has no case" for item in plan.uncovered]


# ---------------------------------------------------------------------------------------------------------
# The guard, the pre-flight checks and the rebinding of deploy/drills.py


def refused_argument(arguments: Sequence[str], project: str = PROJECT) -> str | None:
    """Why a command is refused, or None: another project, its images or containers, a prune, a foreign -p."""
    default = stackenv.DEFAULT_PROJECT
    for index, token in enumerate(arguments):
        if token == "prune":
            return "a prune"
        if token == default or (token.startswith(f"{default}-") and not token.startswith(project)):
            return f"another project's name: {token}"
        if token in ("-p", "--project-name") and (index + 1 >= len(arguments) or arguments[index + 1] != project):
            return "a compose command for another project"
    if "compose" in arguments and "-p" not in arguments and "--project-name" not in arguments:
        return "a compose command without -p"
    return None


Runner = Callable[[Sequence[str]], tuple[int, str]]


def subprocess_runner(arguments: Sequence[str]) -> tuple[int, str]:
    completed = subprocess.run(list(arguments), capture_output=True, text=True, check=False, timeout=60)
    return completed.returncode, completed.stdout


def preflight_commands(project: str = PROJECT, ports: Mapping[str, int] = HOST_PORTS) -> list[list[str]]:
    return [
        ["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={project}", "--format", "{{.Names}}"],
        *[["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"] for port in ports.values()],
        ["docker", "system", "df"],
    ]


def read_state(out: Path) -> list[str]:
    path = out / STATE_FILE
    if not path.is_file():
        return []
    loaded = json.loads(path.read_text(encoding="utf-8"))
    return [str(name) for name in loaded.get("containers", [])] if isinstance(loaded, dict) else []


def write_state(out: Path, containers: Sequence[str]) -> None:
    payload = {"project": PROJECT, "containers": sorted(set(containers)), "written_utc": utc_text()}
    (out / STATE_FILE).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="ascii")


def preflight(run: Runner, started: Sequence[str], project: str = PROJECT) -> dict[str, Any]:
    """Read-only checks before any Docker command; refused when the stack is not this runner's to use."""
    refusals: list[str] = []
    if project == stackenv.DEFAULT_PROJECT or refused_argument(["-p", project], project):
        refusals.append(f"the project {project} is not a private project")
    commands = preflight_commands(project)
    rows: list[dict[str, Any]] = []
    status, output = run(commands[0])
    rows.append({"command": commands[0], "exit": status, "output": output.strip().splitlines()})
    containers = [line.strip() for line in output.splitlines() if line.strip()] if status == 0 else []
    if status != 0:
        refusals.append("docker ps failed: Docker is not available")
    foreign = sorted(set(containers) - set(started))
    if foreign:
        refusals.append(f"the project {project} holds containers this runner did not start: {', '.join(foreign)}")
    for command, (variable, port) in zip(commands[1:-1], HOST_PORTS.items(), strict=True):
        status, output = run(command)
        taken = bool(output.strip())
        rows.append({"command": command, "exit": status, "port": port, "taken": taken})
        if taken and not containers:
            refusals.append(f"port {port} ({variable}) is taken and the project has no container of this runner")
    status, output = run(commands[-1])
    rows.append({"command": commands[-1], "exit": status, "output": output.strip().splitlines()})
    if status != 0:
        refusals.append("docker system df failed")
    return {"pass": not refusals, "refusals": refusals, "checks": rows, "containers_of_this_runner": list(started)}


def stack_env(base: Mapping[str, str]) -> dict[str, str]:
    """The environment of every command: the base without fault plans, digests or stack variables, then this
    runner's project and ports."""
    dropped = ("A4_FAULTS", "A4_IMAGE_DIGEST", "A4_COMPOSE_PROJECT", *HOST_PORTS)
    env = {name: value for name, value in base.items() if not name.startswith(dropped)}
    env.pop("A4_READER", None)
    env.pop("A4_CASE_WIRING", None)
    env["A4_COMPOSE_PROJECT"] = PROJECT
    env.update({name: str(port) for name, port in HOST_PORTS.items()})
    return env


def base_urls() -> dict[str, str]:
    return {service: f"http://127.0.0.1:{HOST_PORTS[variable]}" for service, variable in SERVICE_PORT_VARIABLES.items()}


@contextmanager
def bound(files: Sequence[str]) -> Iterator[None]:
    """deploy/drills.py and deploy/compose_up.py with this runner's project, ports and files, put back on exit."""
    values: dict[str, Any] = {
        "BASE_URLS": base_urls(),
        "DATABASE": {**drills.DATABASE, "port": str(HOST_PORTS["A4_EVAL_DB_HOST_PORT"])},
        "PROJECT": PROJECT,
        "NETWORK": f"{PROJECT}_default",
        "STUB": f"{PROJECT}-drill-stub",
        "TARPIT": f"{PROJECT}-drill-tarpit",
        "COMPOSE_FILES": tuple(files),
        "STUB_IMAGE": f"{PROJECT}-tick",
        "CONTAINER_OF": {**drills.CONTAINER_OF, "counterparty": "counterparty"},
    }
    saved = {name: getattr(drills, name) for name in values}
    saved_project = compose_up.PROJECT
    try:
        compose_up.PROJECT = PROJECT
        for name, value in values.items():
            setattr(drills, name, value)
        yield
    finally:
        compose_up.PROJECT = saved_project
        for name, value in saved.items():
            setattr(drills, name, value)


def compose_files(out: Path, model: str) -> list[str]:
    guard = DOUBLE_FILE if model == MODEL_DOUBLE else (out / "overrides" / "gate42-guard.yaml").as_posix()
    return [COMPOSE_FILE, DB_PORT_FILE, guard]


def utc_text() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------------------------------------
# The stack and the drill (live; run by the M10 lead)


class Gate42Stack(drills.Stack):
    """The drills' Stack on this runner's project: its own environment, every command through the guard, and the
    model double when the run uses it."""

    def __init__(self, model_key_file: Path, *, double: bool = False) -> None:
        env = stack_env(os.environ)
        runner = compose_up.subprocess_runner
        self.build_id = compose_up.image_build_id(runner, env)
        self.image_ids = compose_up.image_ids(runner, env)
        commit, _ = build_context.source_commit(ASSIGNMENT)
        self.env = compose_up.up_environment(env, self.build_id, self.image_ids, str(model_key_file), commit)
        self.double = double
        self.double_script: str | None = None
        # The double's life: started (start_double) until removed (remove_double); broken while a model case has
        # stopped or paused it (Gate42Drill.break_model) and until it is revived.
        self.double_started = False
        self.double_broken = False

    def run(
        self,
        arguments: Sequence[str],
        *,
        extra: Mapping[str, str] | None = None,
        timeout: float = 600.0,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        refusal = refused_argument(arguments)
        if refusal is not None:
            raise drills.DrillError(f"refused by the guard ({refusal}): {' '.join(arguments[:4])}")
        return super().run(arguments, extra=extra, timeout=timeout, check=check)

    @property
    def double_container(self) -> str:
        return f"{PROJECT}-gate42-double"

    def start_double(self) -> None:
        if not self.double:
            return
        self.remove_double()
        self.docker(
            "run",
            "-d",
            "--name",
            self.double_container,
            "--network",
            f"{PROJECT}_default",
            "--network-alias",
            DOUBLE_ALIAS,
            "--read-only",
            "--tmpfs",
            "/tmp",
            "--label",
            "app=csci599-a4",
            "--label",
            "a4.test-double=model-provider",
            "--entrypoint",
            "python",
            f"{PROJECT}-tick",
            "-c",
            DOUBLE_SOURCE.read_text(encoding="utf-8"),
            "8080",
        )
        self.double_started, self.double_broken = True, False
        self.post_double_script()

    def post_double_script(self) -> None:
        """The script, posted to the double from inside its container on standard input (the body is larger than
        one command-line argument may be); retried while the double starts. A double that was stopped and started
        again has lost its script, so every revival posts it again."""
        if not self.double or self.double_script is None:
            return
        arguments = ["docker", "exec", "-i", self.double_container, "python", "-c", POST_SCRIPT]
        refusal = refused_argument(arguments)
        if refusal is not None:
            raise drills.DrillError(f"refused by the guard ({refusal})")
        for _ in range(30):
            done = subprocess.run(
                arguments,
                input=self.double_script,
                env=self.env,
                cwd=ASSIGNMENT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if done.returncode == 0:
                return
            time.sleep(1.0)
        raise drills.DrillError("the model double did not take its script")

    def revive_double(self) -> None:
        """The double back after a model case stopped or paused it. A double that was removed (remove_double: the
        teardown, a fresh volume) is not revived: there is no container to start, and start_double makes a new
        one when the stack needs it."""
        if not self.double or not self.double_started:
            return
        self.docker("unpause", self.double_container, check=False)
        self.docker("start", self.double_container, check=False)
        self.post_double_script()
        self.double_broken = False

    def remove_double(self) -> None:
        self.docker("rm", "-f", self.double_container, check=False)
        self.double_started = self.double_broken = False

    def recreate(
        self, services: Sequence[str], *, overrides: Sequence[Path] = (), extra: Mapping[str, str] | None = None
    ) -> None:
        """deploy/drills.py Stack.recreate; when desk is made again with the normal configuration while a model
        case has the double stopped or paused, the double comes back right after it. The drills' model breaks are
        a configuration of desk, so desk's next start with the normal configuration restores the provider (that is
        how deploy/drills.py shutdown_case restores it before the parked case must finish); with the double the
        break is the double itself, which therefore comes back at that start. It comes back after desk is made
        again, as the drills' restore_model removes the tarpit after it: a model call that hung in the old process
        dies with it and is not answered late."""
        super().recreate(services, overrides=overrides, extra=extra)
        if self.double_broken and "desk" in services and not overrides and not extra:
            self.revive_double()

    def containers(self) -> list[str]:
        listed = self.docker(
            "ps", "-a", "--filter", f"label=com.docker.compose.project={PROJECT}", "--format", "{{.Names}}", check=False
        )
        return [line.strip() for line in listed.stdout.splitlines() if line.strip()]

    def psql(self, sql: str) -> None:
        database = self.container("db")
        self.docker("exec", database, "psql", "-U", "postgres", "-d", "countersign", "-v", "ON_ERROR_STOP=1", "-c", sql)

    def heal(self) -> None:
        self.revive_double()
        super().heal()

    def fresh(self) -> None:
        self.remove_double()
        super().fresh()
        self.start_double()

    def fresh_without_schema(self) -> None:
        """A new volume with the database alone: the migration is not applied."""
        self.remove_double()
        for service in ("db", *SERVICES):
            self.unpause(service)
        self.remove_stub()
        self.remove_tarpit()
        self.compose("down", "-v", timeout=300)
        self.compose("up", "-d", "--no-build", "db", timeout=600)
        if not self.wait_database():
            raise drills.DrillError("the database of the schema case did not come up")
        self.start_double()

    def run_migration(self) -> None:
        self.compose("up", "-d", "--no-build", "migrate", timeout=900)
        waited = self.docker("wait", self.container("migrate"), timeout=900)
        if waited.stdout.strip() != "0":
            raise drills.DrillError(f"the migration exited {waited.stdout.strip()}")


POST_SCRIPT = (
    "import sys, urllib.request\n"
    "request = urllib.request.Request('http://127.0.0.1:8080/script', data=sys.stdin.read().encode(),"
    " headers={'content-type': 'application/json'})\n"
    "urllib.request.urlopen(request, timeout=30).read()\n"
)
DOUBLE_SCRIPT_COMMAND = "uv run --no-sync python scripts/gate42_double_script.py --out {out}"


def double_script_command(out: Path) -> str:
    """The command that builds the double's script (scripts/gate42_double_script.py), run from the assignment
    directory; this module never imports the builder, which reaches src/."""
    return DOUBLE_SCRIPT_COMMAND.format(out=shlex.quote((out / "gate42-double-script.json").as_posix()))


def read_double_script(path: Path) -> str:
    """The script's text when it is a body the builder writes (keyed replies and a clause pool); Gate42Error else."""
    try:
        text = path.read_text(encoding="utf-8")
        loaded = json.loads(text)
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise Gate42Error(f"the double script cannot be read: {type(error).__name__}") from None
    if not isinstance(loaded, dict) or not all(
        isinstance(loaded.get(name), list) and loaded.get(name) for name in ("keyed_replies", "clause_pool")
    ):
        raise Gate42Error("the double script holds no keyed_replies or no clause_pool")
    return text


def poll_rich(service: str, started: float, within: float, test: Callable[[Any], bool]) -> list[dict[str, Any]]:
    """deploy/drills.py poll_health with the health fields of REPORT_FIELDS kept in each poll's report."""
    polls: list[dict[str, Any]] = []
    while time.monotonic() - started <= within:
        now = time.monotonic()
        row = drills.health(service, timeout=5.0)
        entry = drills.poll_row(now - started, row)
        body = drills.mapping(row.get("body"))
        if "report" in entry:
            entry["report"].update({name: body.get(name) for name in REPORT_FIELDS if name in body})
        polls.append(entry)
        if entry.get("http_status") == 200 and test(entry.get("report")):
            break
        time.sleep(max(0.0, 1.0 - (time.monotonic() - now)))
    return polls


# ---------------------------------------------------------------------------------------------------------
# The development tasks that reach an approval request under the model double (the in-flight cases' supply)

CALIBRATION_FILE = "gate42-task-calibration.json"
ROUTES = ("individual_approval", "payment_run")
CALIBRATION_RULE = (
    "a development task is offered for an in-flight case of T-GATE-37 to 39 only when, on a fresh healthy stack of"
    " this run with the same model double and script, its intake reached a pending approval request (that route)"
    " and the case then ended (finalized) when the controller approved it; the drills' task pool"
    " (deploy/drills.py TaskPool) takes any development task, and under the double's script some never reach an"
    " approval request even with every dependency healthy (the double's chooser judges no text, so a payment term"
    " it cites may be refused and the case parks with evidence_gap), so such a case could not end after recovery"
    " whatever the failure; the judges are unchanged"
)


def calibration_order(pool: drills.TaskPool) -> list[str]:
    """Every development task, in the order the drills' pool offers them (deploy/drills.py TaskPool.take)."""
    return list(
        dict.fromkeys(
            task
            for task in (*drills.INDIVIDUAL_HINTS, *drills.PAYMENT_RUN_HINTS, *sorted(pool.tasks))
            if task in pool.tasks
        )
    )


def viable_tasks(rows: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    """The calibrated tasks per route: intake reached a pending request on the route and the case ended."""
    viable: dict[str, list[str]] = {route: [] for route in ROUTES}
    for row in rows:
        route = row.get("route")
        if (
            row.get("status") == "waiting_approval"
            and row.get("request_status") == "pending"
            and route in viable
            and row.get("after") == "finalized"
        ):
            viable[str(route)].append(str(row["task"]))
    return viable


def calibration_summary(payload: Mapping[str, Any]) -> dict[str, Any]:
    """What a phase records of the calibration: the rule, the counts and every task left out with its outcome."""
    viable = payload.get("viable", {})
    taken = {task for tasks in viable.values() for task in tasks}
    return {
        "file": CALIBRATION_FILE,
        "rule": CALIBRATION_RULE,
        "started_utc": payload.get("started_utc"),
        "tasks_tried": len(payload.get("tasks", [])),
        "viable_per_route": {route: len(tasks) for route, tasks in viable.items()},
        "left_out": [
            {
                key: row.get(key)
                for key in ("task", "http", "status", "park_reason", "route", "after", "after_park_reason")
            }
            for row in payload.get("tasks", [])
            if row.get("task") not in taken
        ],
    }


# The errors of deploy/drills.py (open_case, TaskPool.take) and of CalibratedTaskPool when a volume has no task left
# for a case: the drill's supply, never an answer of a service.
SUPPLY_ERRORS = (
    "no case reached a pending ",
    "no unused development task is left",
    "no development task calibrated to reach an approval request is left",
)


def supply_ran_out(error: BaseException) -> bool:
    return str(error).startswith(SUPPLY_ERRORS)


class CalibratedTaskPool(drills.TaskPool):
    """deploy/drills.py TaskPool restricted to the calibrated tasks: those of the asked route first, then those of
    the other route (a case on either route ends when the controller approves it), the drills' hints of the asked
    route first among them (a case's route also depends on what the volume has paid before: an invoice whose
    order an earlier case has paid can raise an exception that sends it to an individual approval); a task the
    calibration left out is never offered."""

    def __init__(self, viable: Mapping[str, Sequence[str]]) -> None:
        super().__init__()
        self.viable = {route: [task for task in tasks if task in self.tasks] for route, tasks in viable.items()}

    def order(self, route: str) -> list[str]:
        hints = drills.PAYMENT_RUN_HINTS if route == "payment_run" else drills.INDIVIDUAL_HINTS
        other = [task for name, tasks in self.viable.items() if name != route for task in tasks]
        return [
            *self.viable.get(route, ()),
            *(task for task in other if task in hints),
            *(task for task in other if task not in hints),
        ]

    def take(self, route: str) -> dict[str, Any]:
        for task_id in self.order(route):
            if task_id not in self.used:
                self.used.add(task_id)
                return dict(self.tasks[task_id])
        raise drills.DrillError(f"no development task calibrated to reach an approval request is left ({route})")


@dataclass
class Gate42Drill(drills.Drill):
    """The drills' Drill with this module's breaks: counterparty as desk's peer (through the rebound CONTAINER_OF),
    the weights, the model double, and the start-up episodes of NEW_DEPENDENCIES."""

    double: bool = False
    weights_state: dict[str, str | None] = field(default_factory=dict)
    calibration: dict[str, Any] | None = None
    calibration_error: str | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        for key, (path, name, _) in EXTRA_TIMEOUTS.items():
            self.timeouts[key] = drills.read_constant((ASSIGNMENT / path).read_text(encoding="utf-8"), name)

    @property
    def gstack(self) -> Gate42Stack:
        assert isinstance(self.stack, Gate42Stack)
        return self.stack

    # -- breaks

    def break_network(self, dependency: str, kind: str) -> None:
        if dependency == "weights":
            plan = break_plan([weights_case(kind)], self.out / "overrides")
            override = self.write_plan(plan, f"weights-{kind}")
            self.stack.recreate(["desk"], overrides=override)
            self.stack.wait_live(["desk"])
            return
        super().break_network(dependency, kind)

    def restore_network(self, dependency: str, kind: str) -> None:
        if dependency == "weights":
            body = drills.mapping(drills.health("desk").get("body"))
            state = body.get("retrieval_embedder")
            self.weights_state[kind] = str(state) if state is not None else None
            self.stack.recreate(["desk"])
            self.stack.wait_live(["desk"])
            return
        super().restore_network(dependency, kind)

    def break_model(self, kind: str) -> None:
        if not self.double or kind in (HTTP_429, HTTP_5XX):
            super().break_model(kind)
            return
        self.gstack.double_broken = True
        if kind == REFUSE:
            self.stack.docker("stop", "-t", "5", self.gstack.double_container)
        else:
            self.stack.docker("pause", self.gstack.double_container)

    def restore_model(self) -> None:
        """deploy/drills.py restore_model (desk made again with the normal configuration), then the double back.
        The order is the drills': their restore makes desk again and only then removes the tarpit, so a run that
        hung on the provider dies with the old process and the next tick takes its case up (T-GATE-38). Reviving
        the double first would let the old process's hung call be answered and finish the case behind the
        tick's back."""
        super().restore_model()
        if self.double and self.gstack.double_broken:  # Gate42Stack.recreate has revived it already otherwise
            self.gstack.revive_double()

    def write_plan(self, plan: BreakPlan, name: str) -> list[Path]:
        for path, data in plan.files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o644)
        if not plan.override_text:
            return []
        override = self.out / "overrides" / f"gate42-{slug(name)}.yaml"
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text(plan.override_text, encoding="utf-8")
        return [override]

    # -- start-up

    def gate42_startup_episode(self, key: tuple[str, str, str], group: Sequence[Gate42Case]) -> list[dict[str, Any]]:
        stack = self.gstack
        services = [service for service in SERVICES if any(case.service == service for case in group)]
        plan = break_plan(group, self.out / "overrides")
        stack.heal()
        overrides = self.write_plan(plan, "-".join(key))
        if plan.fresh_without_schema:
            stack.fresh_without_schema()
        for sql in plan.sql_break:
            stack.psql(sql)
        since = drills.utc_now()
        stack.recreate(services, overrides=overrides)
        started = time.monotonic()
        observations: dict[str, dict[str, Any]] = {
            service: {"container": {"first": stack.inspect(service)}, "break": plan.description} for service in services
        }
        tests = {service: [case_test(case) for case in group if case.service == service] for service in services}
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(services)) as pool:
            futures = {
                service: pool.submit(
                    poll_rich,
                    service,
                    started,
                    drills.HEALTH_WITHIN_SECONDS,
                    functools.partial(all_pass, tests=tests[service]),
                )
                for service in services
            }
            for service, future in futures.items():
                observations[service]["polls"] = future.result()
        for service in services:
            observations[service]["pages"] = self.case_pages(next(case for case in group if case.service == service))
        time.sleep(max(0.0, started + drills.RUNNING_AFTER_SECONDS + 1 - time.monotonic()))
        for service in services:
            container = observations[service]["container"]
            container["after_60s_seconds"] = round(time.monotonic() - started, 3)
            container["after_60s"] = stack.inspect(service)
        if plan.fresh_without_schema:
            stack.run_migration()
        for sql in plan.sql_restore:
            stack.psql(sql)
        if plan.restore_mode == RESTART:
            stack.recreate(services)
        restored = time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(services)) as pool:
            futures = {
                service: pool.submit(poll_rich, service, restored, drills.RESTORE_WITHIN_SECONDS, drills.all_ok)
                for service in services
            }
            for service, future in futures.items():
                observations[service]["restore"] = {"mode": plan.restore_mode, "polls": future.result()}
        results = []
        for service in services:
            log = stack.logs(service, since)
            observations[service]["log"] = {
                "unhandled_exceptions": drills.count_unhandled(log),
                "tail": log.splitlines()[-25:],
            }
        for case in group:
            verdict = startup_judgement(case, observations[case.service])
            results.append({**case.as_dict(), **verdict, "observation": observations[case.service]})
            self.log(f"  {case.case_id}: {'pass' if verdict['pass'] else 'FAIL ' + '; '.join(verdict['failures'])}")
        return results

    def case_pages(self, case: Gate42Case) -> list[dict[str, Any]]:
        """The page probes of a start-up episode for the case's service: deploy/drills.py startup_pages on the case's
        page case; for a start-up file case with the file added to the needs of the pages that need it
        (request_needs) and those pages requested afterwards (broken_file_pages)."""
        target = broken_target(case)
        broken = target or case.health_entry or case.dependency
        page_case = drills.Case("T-GATE-36", case.service, broken, case.failure_kind)
        try:
            with request_needs(file_request_needs(target) if target else None):
                pages = self.startup_pages(page_case)
        except drills.DrillError as error:  # a sign-in page the break spoiled is a page that did not answer
            pages = [{"request": "sign-in", "needs_broken": False, "error": str(error)}]
        return self.broken_file_pages(case.service, target, pages) if target else pages

    def broken_file_pages(self, service: str, target: str, pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The pages that need the broken file of a start-up file case, which deploy/drills.py startup_pages skips,
        requested as it requests pages (judged by broken_page_failures). A signed-in page whose sign-in needs the file
        stays skipped: its sign-in page is one of the pages and is judged."""
        sign_in_files = page_files(service, SIGN_IN_PAGE)
        signed: Any = None
        for entry in pages:
            if not entry.get("needs_broken"):
                continue
            name = str(entry["request"])
            method, path = name.split(" ", 1)
            signed_page = signed_in_page(service, name)
            if signed_page and target in sign_in_files:
                entry["skipped"] = "the sign-in needs the broken file; GET /login is judged"
                continue
            entry.pop("skipped", None)
            if signed_page:
                try:
                    if signed is None:
                        signed = self.sign_in(service, attempts=10)
                except drills.DrillError as error:
                    entry["error"] = f"sign-in: {error}"
                    continue
                row = drills.call(signed, method, path, timeout=BROKEN_PAGE_BOUND_SECONDS)
            else:
                with drills.client(service) as http:
                    row = drills.call(http, method, path, timeout=BROKEN_PAGE_BOUND_SECONDS)
            entry.update({key: row.get(key) for key in ("http_status", "seconds", "error", "reason")})
        if signed is not None:
            signed.close()
        return pages

    # -- the in-flight cases' supply

    def calibrate_tasks(self) -> dict[str, Any]:
        """CALIBRATION_RULE on a fresh healthy stack: every development task's intake, its request and, after the
        controller's approval (deploy/drills.py finish), whether the case ended; written to CALIBRATION_FILE. The
        phases start on fresh volumes of their own, so the tasks used here are used again there."""
        payload: dict[str, Any] = {"schema": SCHEMA, "check": CHECK_ID, "rule": CALIBRATION_RULE}
        payload["started_utc"] = drills.utc_now()
        self.stack.fresh()
        people = self.people()
        pool = drills.TaskPool()
        rows: list[dict[str, Any]] = []
        for task_id in calibration_order(pool):
            answer = self.intake(people.clerk, pool.tasks[task_id])
            body = drills.mapping(answer.get("body"))
            case_id = str(body["case_id"]) if body.get("case_id") else None
            request = self.remembered(case_id) if case_id else None
            row: dict[str, Any] = {
                "task": task_id,
                "http": answer.get("http_status"),
                "seconds": answer.get("seconds"),
                "status": body.get("status"),
                "park_reason": body.get("park_reason"),
                "route": request["route"] if request else None,
                "request_status": request["status"] if request else None,
            }
            if case_id:
                final = self.finish(people, case_id)
                row.update(after=final.get("status"), after_park_reason=final.get("park_reason"))
            rows.append(row)
        payload.update(tasks=rows, viable=viable_tasks(rows), finished_utc=drills.utc_now())
        self.write(CALIBRATION_FILE, payload)
        self.calibration = payload
        self.log(f"task calibration: {calibration_summary(payload)['viable_per_route']}")
        return payload

    def task_pool(self) -> drills.TaskPool:
        if self.calibration is None:
            return drills.TaskPool()
        return CalibratedTaskPool(self.calibration["viable"])

    # -- phases

    def phase_header(self, check: str, context: PhaseContext) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "check": CHECK_ID,
            "row": check,
            "phase": PHASES[check],
            "started_utc": drills.utc_now(),
            "case_filter": list(self.texts),
            "pass_condition": PASS_CONDITIONS[check],
            "reason_rule": drills.REASON_RULE,
            "inventory": context.inventory_record,
            "stack": {
                "project": PROJECT,
                "host_ports": [{"variable": name, "port": port} for name, port in HOST_PORTS.items()],
                "compose_files": [Path(name).name for name in context.files],
                "build_id": self.stack.build_id,
                "image_ids": self.stack.image_ids,
                "images_from": self.images_from or "the local images of the project, as found",
                "model": context.model_label,
                "tick_container": "stopped during the drills; ticks are direct calls with the tick edge secret",
            },
            "recorded_timeouts": [
                {"service": service, "dependency": dependency, "seconds": seconds}
                for (service, dependency), seconds in sorted(self.timeouts.items())
            ],
            "cases_planned": [case.as_dict() for case in context.plan.cases if case.check == check],
            "not_applicable": [item for item in context.plan.not_applicable if item["check"] == check],
            "coverage": context.plan.coverage,
            "uncovered": context.plan.uncovered,
            "task_calibration": calibration_summary(self.calibration)
            if self.calibration is not None and check != "T-GATE-36"
            else None,
        }

    def run_phase(self, check: str, cases: Sequence[Gate42Case], context: PhaseContext) -> dict[str, Any]:
        payload = self.phase_header(check, context)
        results: list[dict[str, Any]] = []

        def save() -> None:
            payload.update(cases=results, summary=drills.summary(results), finished_utc=drills.utc_now())
            payload["criterion"] = criterion(results, cases, context.plan)
            self.write(self.result_name(check), payload)

        if self.calibration_error is not None and check != "T-GATE-36" and cases:
            results += [
                failed(case, f"drill error: the task calibration failed: {self.calibration_error}") for case in cases
            ]
            save()
            return payload
        self.stack.fresh()
        context.record_containers(self.gstack.containers())
        self.tasks = self.task_pool()
        baseline: Mapping[str, Any] = {}
        if check == "T-GATE-37" and cases:
            try:
                baseline = self.request_baseline(self.people())
                payload["healthy_baseline"] = baseline
            except (drills.DrillError, subprocess.TimeoutExpired, KeyError, LookupError) as error:
                results += [failed(case, f"the healthy baseline could not be read: {error}") for case in cases]
                save()
                return payload
        for label, group in self.units(check, cases):
            self.log(f"{check} {label}: {[case.case_id for case in group]}")
            try:
                try:
                    results += self.run_unit(check, group, baseline)
                except drills.DrillError as error:
                    if check == "T-GATE-36" or not supply_ran_out(error):
                        raise
                    # The drill found no development task for the case on this volume: the supply is spent, which
                    # no request of the case has judged. A fresh volume (fresh undoes every break) and the case
                    # again, once; the result's note says so.
                    self.log(f"  {error}: a fresh volume and the case again")
                    self.stack.fresh()
                    context.record_containers(self.gstack.containers())
                    self.tasks = self.task_pool()
                    note = f"run on a fresh volume after the phase's volume had no task left for it ({error})"
                    results += [{**result, "fresh_volume": note} for result in self.run_unit(check, group, baseline)]
            except (drills.DrillError, subprocess.TimeoutExpired, KeyError, LookupError, OSError) as error:
                results += [failed(case, f"drill error: {error}") for case in group]
                self.log(f"  drill error: {error}")
                self.stack.heal()
            save()
        save()
        return payload

    def units(self, check: str, cases: Sequence[Gate42Case]) -> list[tuple[str, list[Gate42Case]]]:
        if check != "T-GATE-36":
            return [(case.case_id, [case]) for case in cases]
        drilled = [case for case in cases if runs_in_drill_episode(case)]
        own = [case for case in cases if not runs_in_drill_episode(case)]
        units: list[tuple[str, list[Gate42Case]]] = []
        for key, group in drills.episodes([case.drill_case() for case in drilled]):
            ids = {drill.case_id for drill in group}
            units.append(("drills " + "/".join(key), [case for case in drilled if case.drill_case().case_id in ids]))
        # The schema case without a migration replaces the volume: it runs last.
        ordered = sorted(grouped(own), key=lambda item: item[0] == ("schema", "", ABSENT))
        units += [("gate42 " + "/".join(part for part in key if part), group) for key, group in ordered]
        return units

    def run_unit(self, check: str, group: Sequence[Gate42Case], baseline: Mapping[str, Any]) -> list[dict[str, Any]]:
        first = group[0]
        if check == "T-GATE-36":
            if runs_in_drill_episode(first):
                drilled = [case.drill_case() for case in group]
                found = self.startup_episode(drills.episode_key(drilled[0]), drilled)
                by_id = {case.drill_case().case_id: case for case in group}
                return [{**result, **by_id[str(result["case"])].as_dict()} for result in found]
            return self.gate42_startup_episode(episode_key(first), group)
        drill = first.drill_case()
        if check == "T-GATE-37":
            result = self.request_case(drill, baseline)
            if first.dependency_kind == "weights":
                state = self.weights_state.get(first.failure_kind)
                extra = embedder_failures(state)
                result["retrieval_embedder_during"] = state
                result["failures"] = [*result["failures"], *extra]
                result["pass"] = not result["failures"]
        elif check == "T-GATE-38":
            result = self.desk_tick_case(drill) if first.service == "desk" else self.gate_tick_case(drill)
        else:
            result = self.shutdown_case(drill)
            self.stack.heal()
        return [{**result, **first.as_dict()}]


def weights_case(kind: str) -> Gate42Case:
    table = NEW_DEPENDENCIES[("desk", "weights")]
    return Gate42Case(
        "T-GATE-37", "desk", "weights", "weights", kind, "gate42", table.method, drill_dependency="weights"
    )


def all_pass(report: Any, tests: Sequence[Callable[[Any], bool]]) -> bool:
    return all(test(report) for test in tests)


def failed(case: Gate42Case, text: str) -> dict[str, Any]:
    return {**case.as_dict(), "pass": False, "failures": [text]}


def criterion(results: Sequence[Mapping[str, Any]], cases: Sequence[Gate42Case], plan: CasePlan) -> dict[str, Any]:
    """The phase passes when every planned case of it has a passing result and every inventory dependency a case."""
    done = {str(result.get("case")) for result in results}
    missing = [case.case_id for case in cases if case.case_id not in done]
    failures = coverage_failures(plan) + [f"{case} has no result" for case in missing]
    failures += [f"{result.get('case')} failed" for result in results if not result.get("pass")]
    name = "each case meets its row's condition; no inventory dependency without a case"
    return {"name": name, "pass": not failures, "failures": failures}


@dataclass
class PhaseContext:
    plan: CasePlan
    files: Sequence[str]
    inventory_record: Mapping[str, Any]
    model_label: str
    out: Path
    started: list[str] = field(default_factory=list)

    def record_containers(self, names: Sequence[str]) -> None:
        self.started = sorted({*self.started, *names})
        write_state(self.out, self.started)


# ---------------------------------------------------------------------------------------------------------
# The dry run and the command line


def read_inventory(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """The inventory and its record (file name, SHA-256, tree); Gate42Error when it is not an inventory."""
    try:
        data = path.read_bytes()
        loaded = json.loads(data.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise Gate42Error(f"the inventory cannot be read: {type(error).__name__}") from None
    if not isinstance(loaded, dict) or loaded.get("schema") != INVENTORY_SCHEMA:
        raise Gate42Error(f"the inventory is not of schema {INVENTORY_SCHEMA}")
    services = loaded.get("services")
    if not isinstance(services, dict) or any(not isinstance(services.get(name), dict) for name in SERVICES):
        raise Gate42Error("the inventory does not list desk, gate and counterparty")
    record = {
        "file": path.name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "schema": INVENTORY_SCHEMA,
        "tree": loaded.get("tree"),
        "passed": loaded.get("passed"),
    }
    return loaded, record


def drill_actions(case: Gate42Case) -> list[list[str]]:
    """The break and restore commands of a case that the drills' code runs (shown by the dry run)."""
    dependency = case.drill_dependency or case.dependency
    container = drills.CONTAINER_OF.get(dependency)
    if case.secret_label is not None:
        return [["docker", "compose", "-p", PROJECT, "up", "-d", "--force-recreate", case.service, "(secret override)"]]
    if dependency == "model_provider":
        return [["(desk recreated with", f"A4_FAULTS_DESK=model_provider={case.failure_kind}", "or the model path)"]]
    if dependency == "weights":
        return [["docker", "compose", "-p", PROJECT, "up", "-d", "--force-recreate", "desk", "(weights override)"]]
    if container is None:
        return []
    name = drills.Stack.container(container)
    if case.failure_kind == REFUSE:
        return [["docker", "stop", "-t", "10", name], ["docker", "start", name]]
    if case.failure_kind == HANG:
        return [["docker", "pause", name], ["docker", "unpause", name]]
    stub = ["docker", "run", "-d", "--name", drills.STUB, "--network-alias", container, drills.STUB_IMAGE]
    return [["docker", "stop", "-t", "10", name], stub, ["docker", "rm", "-f", drills.STUB], ["docker", "start", name]]


def dry_run(plan: CasePlan, cases: Sequence[Gate42Case], out: Path, files: Sequence[str]) -> list[str]:
    lines = ["pre-flight (read-only):"]
    lines += [f"  $ {shlex.join(command)}" for command in preflight_commands()]
    lines.append("each phase starts on a fresh volume of this project:")
    lines += [
        f"  $ {shlex.join(compose_up.compose_arguments(files, 'down', '-v'))}",
        f"  $ {shlex.join(compose_up.compose_arguments(files, 'up', '-d', '--no-build'))}",
    ]
    for check in CHECKS:
        mine = [case for case in cases if case.check == check]
        lines.append(f"{check} ({PHASES[check]}): {len(mine)} cases")
        for case in mine:
            lines.append(f"  {case.case_id} [{case.source}] {case.method}")
            if case.source == "gate42" and check == "T-GATE-36" and not runs_in_drill_episode(case):
                planned = break_plan([case], out / "overrides")
                lines += [f"    - {text}" for text in planned.description]
                target = broken_target(case)
                if target is not None:
                    needing = pages_needing(case.service, target)
                    lines.append(f"    - pages needing the file (503 naming it): {', '.join(needing) or 'none'}")
                lines += [f"    $ psql: {sql}" for sql in planned.sql_break]
                if planned.override_text:
                    recreate = compose_up.compose_arguments(
                        [*files, "<override>"], "up", "-d", "--no-deps", "--no-build", "--force-recreate", case.service
                    )
                    lines.append(f"    $ {shlex.join(recreate)}")
            else:
                lines += [f"    $ {shlex.join(command)}" for command in drill_actions(case)]
    for item in plan.not_applicable:
        target = f"[{item['target']}]" if item.get("target") else ""
        lines.append(
            f"not applicable: {item['check']} {item['service']} {item['dependency']}{target}: {item['reason']}"
        )
    for item in plan.uncovered:
        lines.append(f"UNCOVERED: {item['service']} {item['dependency']} ({item['kind']}) has no case")
    return lines


def needs_calibration(model: str, cases: Sequence[Gate42Case]) -> bool:
    """The model double runs the agent to an approval request, so the in-flight cases of T-GATE-37 to 39 come from
    the calibrated tasks (CALIBRATION_RULE); with the placeholder no intake gets past the model."""
    return model == MODEL_DOUBLE and any(case.check != "T-GATE-36" for case in cases)


HARNESS_VARIABLES = (
    "A4_HARNESS_CLERK",
    "A4_HARNESS_CLERK_PASSWORD",
    "A4_HARNESS_CONTROLLER",
    "A4_HARNESS_CONTROLLER_PASSWORD",
)


def main(argv: Sequence[str] | None = None, run: Runner = subprocess_runner) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m evals.release.gate42_compose", description=__doc__.splitlines()[0] if __doc__ else None
    )
    parser.add_argument("--inventory", type=Path, required=True, help="the dependency inventory JSON of the RC tree")
    parser.add_argument("--out", type=Path, required=True, help="the folder of the results, outside the repository")
    parser.add_argument("--check", action="append", choices=CHECKS, help="run only this row's phase; repeatable")
    parser.add_argument("--case", action="append", default=[], help="run only the cases whose id holds this text")
    parser.add_argument("--model", choices=(MODEL_PLACEHOLDER, MODEL_DOUBLE), default=MODEL_PLACEHOLDER)
    parser.add_argument("--double-script", type=Path, help="with --model double: the JSON script of the model double")
    parser.add_argument("--model-key-file", type=Path, help="the model key file (default: a placeholder in --out)")
    parser.add_argument("--images-from", help="where the images were built from, recorded in each result")
    parser.add_argument("--dry-run", action="store_true", help="print the cases and the Docker commands; run nothing")
    arguments = parser.parse_args(argv)
    out = arguments.out.resolve()
    if out == ASSIGNMENT or ASSIGNMENT in out.parents:
        print("--out must lie outside the repository", file=sys.stderr)
        return 2
    try:
        inventory, record = read_inventory(arguments.inventory)
    except Gate42Error as error:
        print(str(error), file=sys.stderr)
        return 2
    double_text: str | None = None
    if arguments.model == MODEL_DOUBLE and arguments.double_script is None:
        print(
            "--model double needs --double-script; build it from the assignment directory with:\n  "
            + double_script_command(out),
            file=sys.stderr,
        )
        return 2
    if arguments.double_script is not None:
        try:
            double_text = read_double_script(arguments.double_script)
        except Gate42Error as error:
            print(f"{error}; build it with:\n  {double_script_command(out)}", file=sys.stderr)
            return 2
    plan = build_cases(inventory)
    checks = list(arguments.check or CHECKS)
    cases = selected(plan.cases, checks, arguments.case)
    files = compose_files(out, arguments.model)
    if arguments.dry_run:
        with bound(files):
            print("\n".join(dry_run(plan, cases, out, files)))
        return 1 if plan.uncovered else 0
    missing = [name for name in HARNESS_VARIABLES if not os.environ.get(name)]
    if missing:
        print(f"set {', '.join(missing)}", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    checked = preflight(run, read_state(out))
    (out / "gate42-preflight.json").write_text(json.dumps(checked, indent=2, sort_keys=True) + "\n", encoding="ascii")
    if not checked["pass"]:
        print("refused: " + "; ".join(checked["refusals"]), file=sys.stderr)
        return 2
    overrides = out / "overrides"
    overrides.mkdir(parents=True, exist_ok=True)
    (overrides / "gate42-guard.yaml").write_text(guard_text(), encoding="ascii")
    key_file = arguments.model_key_file
    if key_file is None:
        key_file = out / "model-keys.placeholder"
        key_file.write_text(drills.placeholder_key_text(), encoding="ascii")
    passed = True
    with bound(files):
        try:
            stack = Gate42Stack(key_file.resolve(), double=arguments.model == MODEL_DOUBLE)
        except (LookupError, ValueError, OSError) as error:
            print(f"the images of {PROJECT} cannot be read: {error}", file=sys.stderr)
            return 2
        stack.double_script = double_text
        try:
            drill = Gate42Drill(
                out=out,
                stack=stack,
                browser=None,
                texts=arguments.case,
                images_from=arguments.images_from,
                double=arguments.model == MODEL_DOUBLE,
            )
        except (OSError, LookupError) as error:
            print(f"the local secrets or a recorded timeout cannot be read: {type(error).__name__}", file=sys.stderr)
            return 2
        model_label = (
            "the labelled model double (deploy/model_double.py) under the alias model-double, scripted by the runner;"
            " the provider hosts resolve to the loopback address (compose.double.yaml)"
            if arguments.model == MODEL_DOUBLE
            else "a placeholder key for each provider; the provider hosts resolve to the loopback address in desk and"
            " counterparty (the guard overlay), so no model call can leave; 429 and 5xx come from A4_FAULTS"
        )
        context = PhaseContext(plan, files, record, model_label, out, read_state(out))
        try:
            if needs_calibration(arguments.model, cases):
                try:
                    drill.calibrate_tasks()
                except (drills.DrillError, subprocess.TimeoutExpired, KeyError, LookupError, OSError) as error:
                    drill.calibration_error = str(error)
                    drill.log(f"task calibration failed: {error}")
                finally:
                    context.record_containers(stack.containers())
            for check in checks:
                payload = drill.run_phase(check, [case for case in cases if case.check == check], context)
                passed = passed and bool(payload.get("criterion", {}).get("pass"))
        finally:
            stack.remove_double()
            stack.heal()
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
