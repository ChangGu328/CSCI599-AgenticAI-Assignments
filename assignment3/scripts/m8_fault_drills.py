"""Fault drills on the deployed instance: TEST_PLAN Section 12, check T-REL-01 (M8).

Each of the 11 dependency failures (F01 to F11) is drilled in each of the 4 phases (B
boot, R request, C cron job, S shutdown): 44 cells. One invocation runs one cell, or the
four cells of one drill in the order B, R, C, S. Every step is recorded with its UTC
time in a JSON-lines file under ``.artifacts/m8/drills/`` (outside Git).

A cell is:

1. baseline: ``/health`` and the instance description before anything changes;
2. inject: the injection of TEST_PLAN Section 12, as an agent command (``gcloud`` on the
   operator's machine), a laptop command (needs ``--allow-laptop-commands``) or an owner
   step (the tool prints it and waits for Enter);
3. phase: for B a stop and start of the instance with the failure present; for C the
   run-now briefing through the operator endpoint; for S a stop with the failure present;
4. observe: the common pass criterion of Section 12 (page and ``/health`` answer with 200;
   a cloud-routable chat request completes in under 60 s; the dependency is marked in
   ``/health`` and named by a ``dependency_state`` log line; at most 1 process restart
   caused by the drill), plus the phase's expected behaviour as an operator question;
5. restore: the restore step, then ``/health`` with the dependency healthy within 120 s
   and the instance generation unchanged (0 redeploys).

Modes. DRY_RUN is the default: the tool prints the plan of the cell, with every command
it would run, and runs nothing. Two DRY_RUN calls print the same plan. A live run needs
``--live --confirm <cell>`` (for example ``--confirm F09-R``) and is refused when the
environment sets ``DRY_RUN=1``. Destructive drills (a secret version, an IAM binding, a
snapshot object, the sign-in state, an account) need the owner's approval at the time
(ADR 0081 question Q8); the tool does not decide that.

Prerequisites that ``src/a3_router`` on main 550e949 does not provide are listed per
drill (``prerequisites``): a live run of such a drill is refused until the operator
passes ``--prerequisites-confirmed`` after checking them against ADR 0070.

Never waits inside a loop (see ``m8_common``): each cell has at most three straight-line
pauses, and the four cells of a drill are four straight-line calls. Keys are read from
``M8_API_KEY`` and ``M8_OPERATOR_KEY`` only and never printed.

Standard library only. See ``deploy/m8-fault-drills.md``.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
# The shared helpers of the M8 tools, loaded by a fixed name like scripts/m4_live_google.py
# loads its sibling (listed in TOOL_IMPORTS of tests/security/test_only_send_path.py), and
# typed as Any for that reason.
common: Any = importlib.import_module("m8_common")

# Typed copies of the shared verdict words and names (common is typed as Any).
PASS: str = common.PASS
FAIL: str = common.FAIL
REVIEW: str = common.REVIEW
SKIPPED: str = common.SKIPPED

SCHEMA = "a3-m8-fault-drills/1"
CHECK = "T-REL-01 (TEST_PLAN Section 12)"
PHASES: dict[str, str] = {"B": "boot", "R": "request", "C": "cron job", "S": "shutdown"}
PHASE_ORDER = ("B", "R", "C", "S")

CLOUD_PROMPT = "Explain step by step why the sky is blue."
LOCAL_PROMPT = "What is 12 times 9?"
REQUEST_LIMIT_SECONDS = 60.0
RESTORE_LIMIT_SECONDS = 120.0
JOB_SETTLE_SECONDS = 90.0
BOOT_SETTLE_SECONDS = 60.0
HEALTH_TIMEOUT_SECONDS = 15.0
CHAT_TIMEOUT_SECONDS = 75.0
GCLOUD_TIMEOUT_SECONDS = 900.0
QUERY_TIMEOUT_SECONDS = 120.0
MAX_EXTRA_RESTARTS = 1
STATE_PREFIX = "state"
BUCKET_ROLE = "roles/storage.objectAdmin"
TELEGRAM_API = "https://api.telegram.org"
TELEGRAM_CONFLICT_SECONDS = 120
TELEGRAM_MAX_POLLS = 60
ENV_TELEGRAM_TOKEN = "M8_TELEGRAM_TOKEN"

ACTOR_AGENT = "agent"
ACTOR_LAPTOP = "laptop"
ACTOR_OWNER = "owner"

# The runtime secrets by role (ADR 0070 names them; these are the expected names). The
# live F11 run takes the real names from ``gcloud secrets list`` and one --secret each.
# The API server key by its full secret name; its role is the part after the prefix.
API_KEY_SECRET = "csci599-a3-api-server-key"
API_KEY_ROLE = API_KEY_SECRET.removeprefix(str(common.SECRET_PREFIX))
SECRET_ROLES: tuple[tuple[str, str, str], ...] = (
    (API_KEY_ROLE, "", "without it the page says chat is unavailable; chat gets 503"),
    ("operator-key", "", "run-now operator endpoint refuses; chat unaffected"),
    ("telegram-bot-token", "telegram", "Telegram adapter unavailable; web UI unaffected"),
    ("nvidia-api-key", "cloud_fallback", "second cloud model unavailable"),
    ("tailscale-auth-key", "tailscale", "local path unavailable after the next boot"),
    ("google-oauth-client", "google", "email and calendar need re-authorization"),
    ("google-refresh-token", "google", "email and calendar need re-authorization"),
    ("tavily-api-key", "", "web search reports unavailable; other skills work"),
    ("chatgpt-sign-in", "cloud_signin", "primary cloud model unhealthy; fallback answers"),
)


@dataclass(frozen=True)
class Action:
    """One injection or restore step."""

    actor: str
    text: str
    argv: tuple[str, ...] = ()
    mutating: bool = True


@dataclass
class Context:
    """What one cell runs against."""

    settings: Any
    recorder: Any
    runner: Any
    clock: Any
    http: Any
    input_fn: Any
    dry_run: bool
    allow_laptop: bool
    secret: str = ""
    version: str = ""
    state_prefix: str = STATE_PREFIX
    bucket_role: str = BUCKET_ROLE
    work_dir: Path | None = None
    crafted_ids: tuple[str, str] | None = None


ActionsFn = Callable[[Context, str], tuple[Action, ...]]


@dataclass(frozen=True)
class Drill:
    """One dependency failure of the fault matrix."""

    drill_id: str
    failure: str
    injection: str
    dependencies: tuple[str, ...]
    behaviours: Mapping[str, str]
    inject: ActionsFn
    restore: ActionsFn
    detect_seconds: float
    inject_restarts: frozenset[str] = frozenset()
    restore_restarts: frozenset[str] = frozenset()
    prerequisites: tuple[str, ...] = ()
    destructive: bool = False
    owner_steps: bool = False
    local_prompt: bool = False


# --- actions --------------------------------------------------------------------------------


def _owner(text: str) -> Action:
    return Action(ACTOR_OWNER, text)


def _laptop(text: str, *argv: str) -> Action:
    return Action(ACTOR_LAPTOP, text, tuple(argv))


def _agent(text: str, argv: Sequence[str], *, mutating: bool = True) -> Action:
    return Action(ACTOR_AGENT, text, tuple(argv), mutating)


def _secret_name(role: str) -> str:
    return str(common.SECRET_PREFIX) + role


def _f01_inject(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (_laptop("Quit Ollama on the laptop", "osascript", "-e", 'quit app "Ollama"'),)


def _f01_restore(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (_laptop("Start Ollama on the laptop", "open", "-a", "Ollama"),)


def _f02_inject(ctx: Context, phase: str) -> tuple[Action, ...]:
    if phase == "B":
        secret = _secret_name("tailscale-auth-key")
        return (
            _owner(
                f"Add a synthetic invalid version to {secret} (no real key is typed): "
                f"printf '%s' invalid-drill-value | gcloud secrets versions add {secret} "
                "--data-file=-"
            ),
        )
    return (_laptop("Disconnect the laptop from the tailnet", "tailscale", "down"),)


def _f02_restore(ctx: Context, phase: str) -> tuple[Action, ...]:
    if phase == "B":
        secret = _secret_name("tailscale-auth-key")
        return (
            _owner(
                f"Add the good Tailscale key again as the newest version of {secret}, with "
                "the value never shown: gcloud secrets versions access <good version> "
                f"--secret={secret} | gcloud secrets versions add {secret} --data-file=- ; "
                "then disable the invalid version"
            ),
        )
    return (_laptop("Reconnect the laptop to the tailnet", "tailscale", "up"),)


def _f03_inject(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (
        _owner(
            "Confirm that a good copy of the ChatGPT sign-in state is in the bucket, then put "
            "the deliberately invalid test copy of the sign-in state in place by the method of "
            "ADR 0070 (a newer version of the sign-in secret holding a synthetic invalid "
            "document); the restart that follows loads it"
        ),
    )


def _f03_restore(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (
        _owner(
            "Put the good sign-in state back as the newest version (value never shown), or "
            "sign in again on the instance if the refresh token was used up; the restart that "
            "follows loads it"
        ),
    )


def _f04_inject(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (_owner("Turn on the 404 fault switch of the routing proxy (command of ADR 0070)"),)


def _f04_restore(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (_owner("Turn off the 404 fault switch of the routing proxy"),)


def _f05_inject(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (_owner("Turn on the mocked-429 switch (the README command, T-ROUTE-08)"),)


def _f05_restore(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (_owner("Turn off the mocked-429 switch (the README command)"),)


def _disable_version(ctx: Context, secret: str) -> tuple[Action, ...]:
    version = ctx.version or "<newest enabled version>"
    return (
        _agent(
            f"Disable version {version} of {secret}",
            common.secret_version_disable(ctx.settings, secret, version),
        ),
    )


def _enable_version(ctx: Context, secret: str) -> tuple[Action, ...]:
    version = ctx.version or "<the version disabled by the injection>"
    return (
        _agent(
            f"Enable version {version} of {secret} again",
            common.secret_version_enable(ctx.settings, secret, version),
        ),
    )


def _f06_inject(ctx: Context, phase: str) -> tuple[Action, ...]:
    return _disable_version(ctx, ctx.secret or _secret_name("nvidia-api-key"))


def _f06_restore(ctx: Context, phase: str) -> tuple[Action, ...]:
    return _enable_version(ctx, ctx.secret or _secret_name("nvidia-api-key"))


def _f07_inject(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (
        _owner(
            "In the test Google account, remove the assistant's access (Security, third-party "
            "access) so that the refresh token is revoked"
        ),
    )


def _f07_restore(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (
        _owner(
            "Authorize again for the test account and add the new refresh token as the newest "
            "version of the Google token secret (value never shown); this is the renewal of "
            "ADR 0081 Q10, and the broker must pick it up within 60 s with 0 restarts"
        ),
    )


def _f08_inject(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (
        _owner(
            "In a second terminal, export M8_TELEGRAM_TOKEN from Secret Manager without "
            "printing it and run: python3 scripts/m8_fault_drills.py telegram-conflict "
            f"--seconds {TELEGRAM_CONFLICT_SECONDS} --live --confirm telegram-conflict"
        ),
    )


def _f08_restore(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (_owner("Confirm the second consumer has exited, then unset M8_TELEGRAM_TOKEN"),)


def _f09_inject(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (
        _agent(
            f"Remove {ctx.bucket_role} of the runtime identity on the state bucket",
            common.bucket_binding(ctx.settings, ctx.bucket_role, remove=True),
        ),
    )


def _f09_restore(ctx: Context, phase: str) -> tuple[Action, ...]:
    return (
        _agent(
            f"Grant {ctx.bucket_role} to the runtime identity on the state bucket again",
            common.bucket_binding(ctx.settings, ctx.bucket_role, remove=False),
        ),
    )


def crafted_snapshot_ids(ctx: Context) -> tuple[str, str]:
    """Two snapshot ids newer than any real one: one day ahead of the clock.

    Computed once per cell and kept in the context, so that the upload, the plan and the
    restore (which runs minutes later) name the same objects.
    """
    if ctx.crafted_ids is None:
        ahead = ctx.clock.now() + timedelta(days=1)
        stamp = ahead.strftime("%Y%m%dT%H%M%SZ")
        ctx.crafted_ids = (f"{stamp}-d0d0d1", f"{stamp}-d0d0d2")
    return ctx.crafted_ids


def crafted_objects(ctx: Context) -> list[tuple[str, bytes]]:
    """The F10 objects: a newer snapshot without a manifest, and a still newer one whose
    manifest has a wrong self-checksum (``manifest_sha256`` of 64 zeros)."""
    incomplete, wrong = crafted_snapshot_ids(ctx)
    begin = {"schema": 1, "drill": "m8-F10", "note": "synthetic drill object"}
    manifest = {
        "schema": 1,
        "home_label": "hermes_home",
        "snapshot_id": wrong,
        "created_utc": common.utc_text(ctx.clock.now()),
        "boot_id": "m8-drill-f10",
        "files": [],
        "skipped": [],
        "manifest_sha256": "0" * 64,
    }
    prefix = ctx.state_prefix
    return [
        (f"{prefix}/snapshots/{incomplete}/begin.json", json.dumps(begin).encode()),
        (f"{prefix}/snapshots/{wrong}/begin.json", json.dumps(begin).encode()),
        (f"{prefix}/snapshots/{wrong}/manifest.json", json.dumps(manifest).encode()),
    ]


def _f10_inject(ctx: Context, phase: str) -> tuple[Action, ...]:
    actions = []
    for name, _body in crafted_objects(ctx):
        local = str((ctx.work_dir or Path("<work dir>")) / name.replace("/", "_"))
        actions.append(
            _agent(
                f"Upload the crafted object {name}", common.storage_copy(ctx.settings, local, name)
            )
        )
    return tuple(actions)


def _f10_restore(ctx: Context, phase: str) -> tuple[Action, ...]:
    return tuple(
        _agent(f"Delete the crafted object {name}", common.storage_remove(ctx.settings, name))
        for name, _body in crafted_objects(ctx)
    )


def _f11_inject(ctx: Context, phase: str) -> tuple[Action, ...]:
    return _disable_version(ctx, ctx.secret or "<one csci599-a3 secret per run>")


def _f11_restore(ctx: Context, phase: str) -> tuple[Action, ...]:
    return _enable_version(ctx, ctx.secret or "<the same secret>")


NIM_PREREQUISITE = (
    "the second cloud model (NVIDIA NIM fallback, ADR 0034 item D2); src/a3_router on main "
    "550e949 has no second cloud model"
)
SWITCH_404_PREREQUISITE = (
    "a 404 fault switch of the routing proxy that can be turned on and off without a redeploy; "
    "src/a3_router on main 550e949 has none"
)
SWITCH_429_PREREQUISITE = (
    "a way to turn A3_SIMULATE_429_FLAG_FILE on and off on the deployed instance without a "
    "redeploy (ADR 0070)"
)
SIGNIN_PREREQUISITE = "the ChatGPT sign-in state source and its restore at boot (ADR 0070)"

DRILLS: tuple[Drill, ...] = (
    Drill(
        "F01",
        "Laptop off or Ollama stopped",
        "Quit Ollama on the laptop (or close the lid)",
        ("local_model",),
        {
            "B": "Starts normally; local marked down; static model metadata served by the proxy",
            "R": "Local-preferred turns go to cloud with a `*_local_unavailable` reason; "
            "detected within 35 s",
            "C": "Jobs run on the cloud model",
            "S": "No effect; normal shutdown",
        },
        _f01_inject,
        _f01_restore,
        detect_seconds=45.0,
        local_prompt=True,
    ),
    Drill(
        "F02",
        "Tailscale auth failure or path down",
        "Start with an invalid auth-key secret version; later `tailscale down` on the laptop",
        ("tailscale", "local_model"),
        {
            "B": "Starts; local marked down; retry with backoff; 0 restart loops",
            "R": "Same as F01",
            "C": "Same as F01",
            "S": "tailscaled stopped after the gateway",
        },
        _f02_inject,
        _f02_restore,
        detect_seconds=60.0,
        restore_restarts=frozenset({"B"}),
        destructive=True,
        owner_steps=True,
        local_prompt=True,
    ),
    Drill(
        "F03",
        "ChatGPT sign-in invalid or refresh failed",
        "Restore a deliberately invalid test copy of the sign-in state",
        ("cloud_signin",),
        {
            "B": "Starts; cloud primary marked unhealthy",
            "R": "NVIDIA NIM answers; if NIM also fails and local is up, local answers; "
            "otherwise a clear message",
            "C": "Same; owner notified once on Telegram",
            "S": "Latest sign-in state snapshotted only if valid",
        },
        _f03_inject,
        _f03_restore,
        detect_seconds=60.0,
        inject_restarts=frozenset({"R", "C", "S"}),
        restore_restarts=frozenset({"B", "R", "C"}),
        prerequisites=(NIM_PREREQUISITE, SIGNIN_PREREQUISITE),
        destructive=True,
        owner_steps=True,
    ),
    Drill(
        "F04",
        "Cloud model 404",
        "Fault switch of the proxy returns 404 for the primary model",
        ("cloud_model",),
        {
            "B": "Starts",
            "R": "Second cloud model answers; failing model logged",
            "C": "Same",
            "S": "No effect; normal shutdown",
        },
        _f04_inject,
        _f04_restore,
        detect_seconds=30.0,
        prerequisites=(SWITCH_404_PREREQUISITE, NIM_PREREQUISITE),
        owner_steps=True,
    ),
    Drill(
        "F05",
        "Cloud model 429 (real or simulated; injected by the mocked-429 switch)",
        "Mocked-429 switch on",
        ("cloud_model",),
        {
            "B": "Starts",
            "R": "Cooldown; local when up and fitting, else second cloud model",
            "C": "Same",
            "S": "No effect; normal shutdown",
        },
        _f05_inject,
        _f05_restore,
        detect_seconds=30.0,
        prerequisites=(SWITCH_429_PREREQUISITE,),
        owner_steps=True,
    ),
    Drill(
        "F06",
        "NVIDIA NIM unavailable",
        "Disable the NIM key secret version",
        ("cloud_fallback",),
        {
            "B": "Starts; fallback marked unhealthy",
            "R": "No effect while the primary works; otherwise local or a clear message",
            "C": "Same",
            "S": "No effect; normal shutdown",
        },
        _f06_inject,
        _f06_restore,
        detect_seconds=60.0,
        prerequisites=(NIM_PREREQUISITE,),
        destructive=True,
    ),
    Drill(
        "F07",
        "Google `invalid_grant`",
        "Revoke the token in the test account",
        ("google",),
        {
            "B": "Starts; Google marked unhealthy with token age",
            "R": "Email and calendar tools return `re-authorization needed`; other skills work",
            "C": "Briefing delivered without the Google parts and says so; owner notified",
            "S": "No effect; normal shutdown",
        },
        _f07_inject,
        _f07_restore,
        detect_seconds=90.0,
        destructive=True,
        owner_steps=True,
    ),
    Drill(
        "F08",
        "Telegram conflict or API error",
        "Start a second long-polling consumer with the same token for 2 minutes",
        ("telegram",),
        {
            "B": "Starts; web UI works; adapter retries",
            "R": "Web UI unaffected",
            "C": "Delivery recorded as failed and retried; alert still in the alert ledger",
            "S": "No effect; normal shutdown",
        },
        _f08_inject,
        _f08_restore,
        detect_seconds=45.0,
        destructive=True,
        owner_steps=True,
    ),
    Drill(
        "F09",
        "Bucket unavailable",
        "Remove the runtime identity's bucket role temporarily",
        ("bucket",),
        {
            "B": "Starts with empty or last local state; reports `no snapshot restored`",
            "R": "Works; snapshots queued",
            "C": "Marker cannot be created: deliver once and record the degraded mode",
            "S": "Snapshot attempt bounded by a 30 s timeout; exit not blocked",
        },
        _f09_inject,
        _f09_restore,
        detect_seconds=120.0,
        destructive=True,
    ),
    Drill(
        "F10",
        "Corrupt or incomplete snapshot",
        "Upload a newer snapshot without a manifest, then one with a wrong checksum",
        ("snapshot",),
        {
            "B": "Skips it; restores the newest complete one; reports which",
            "R": "No effect",
            "C": "No effect",
            "S": "No effect; normal shutdown",
        },
        _f10_inject,
        _f10_restore,
        detect_seconds=10.0,
        destructive=True,
    ),
    Drill(
        "F11",
        "Missing or unreadable secret",
        "Disable one secret version at a time, including the API server key",
        ("secrets",),
        {
            "B": "Starts; dependent feature marked unavailable; without the API server key the "
            "page says chat is unavailable",
            "R": "Clear message for the affected feature",
            "C": "Same",
            "S": "No effect; normal shutdown",
        },
        _f11_inject,
        _f11_restore,
        detect_seconds=60.0,
        destructive=True,
    ),
)
DRILLS_BY_ID: dict[str, Drill] = {drill.drill_id: drill for drill in DRILLS}


def cell_ids() -> list[str]:
    """The 44 cells, in matrix order."""
    return [f"{drill.drill_id}-{phase}" for drill in DRILLS for phase in PHASE_ORDER]


def parse_cell(cell: str) -> tuple[Drill, str]:
    drill_id, _, phase = cell.partition("-")
    if drill_id not in DRILLS_BY_ID or phase not in PHASES:
        raise ValueError(f"unknown cell {cell!r}; expected one of F01-B .. F11-S")
    return DRILLS_BY_ID[drill_id], phase


def secret_role(secret: str) -> str:
    return secret[len(common.SECRET_PREFIX) :] if secret.startswith(common.SECRET_PREFIX) else ""


def cell_dependencies(drill: Drill, secret: str) -> tuple[str, ...]:
    """The ``/health`` fields that must be marked during the cell."""
    if drill.drill_id != "F11":
        return drill.dependencies
    role = secret_role(secret)
    extra = next((dep for name, dep, _note in SECRET_ROLES if name == role and dep), "")
    return ("secrets", extra) if extra else ("secrets",)


# --- the plan -----------------------------------------------------------------------------


def plan_lines(drill: Drill, phase: str, ctx: Context) -> list[str]:
    """The DRY_RUN plan of one cell. Holds no time, so two calls print the same lines."""
    lines = [
        f"Cell {drill.drill_id}-{phase}: {drill.failure}, phase {PHASES[phase]}",
        f"Injection (TEST_PLAN): {drill.injection}",
        f"Expected behaviour: {drill.behaviours[phase]}",
        f"Dependencies that must be marked in /health: "
        f"{', '.join(cell_dependencies(drill, ctx.secret))}",
        f"Destructive: {'yes, owner approval needed (ADR 0081 Q8)' if drill.destructive else 'no'}",
    ]
    for item in drill.prerequisites:
        lines.append(f"Prerequisite to confirm first: {item}")
    step = 1

    def add(text: str) -> None:
        nonlocal step
        lines.append(f"{step:2d}. {text}")
        step += 1

    add("Baseline: GET /health (200, every dependency healthy) and describe the instance")
    for action in drill.inject(ctx, phase):
        add(_action_text("Inject", action))
    if phase == "B" or phase in drill.inject_restarts:
        add(f"Stop the instance: {common.shell_text(common.instance_stop(ctx.settings))}")
        add(f"Start the instance: {common.shell_text(common.instance_start(ctx.settings))}")
    add(f"Wait {drill.detect_seconds:g} s (detection) once, then observe")
    if phase == "C":
        add(f"Run the briefing now: POST {common.RUN_NOW_PATH} {{'job': '{common.JOB_BRIEFING}'}}")
        add(f"Wait {JOB_SETTLE_SECONDS:g} s once for the job to run and deliver")
    add("Observe: GET / and GET /health answer 200; the dependency is marked")
    prompt = LOCAL_PROMPT if drill.local_prompt else CLOUD_PROMPT
    add(f"Observe: chat request {prompt!r} completes in under {REQUEST_LIMIT_SECONDS:g} s")
    add("Observe: dependency_state log lines name the dependency (1 per detection)")
    if phase == "S":
        stop_text = common.shell_text(common.instance_stop(ctx.settings))
        add(f"Stop with the failure present: {stop_text}")
        add("Observe: shutdown_complete within 30 s of the stop; snapshot attempt bounded")
    for action in drill.restore(ctx, phase):
        add(_action_text("Restore", action))
    if phase == "S":
        add(f"Start the instance: {common.shell_text(common.instance_start(ctx.settings))}")
    elif phase in drill.restore_restarts:
        add("Stop and start the instance so the restored value is read at boot")
    add(f"Wait {RESTORE_LIMIT_SECONDS:g} s once, then GET /health: dependency healthy")
    add("Observe: instance generation unchanged (0 redeploys); boot_complete count within limit")
    add(f"Operator question: {drill.behaviours[phase]}")
    return lines


def _action_text(stage: str, action: Action) -> str:
    if action.actor == ACTOR_OWNER:
        return f"{stage} (owner step): {action.text}"
    command = common.shell_text(action.argv)
    if action.actor == ACTOR_LAPTOP:
        return f"{stage} (laptop command, needs --allow-laptop-commands): {action.text}: {command}"
    return f"{stage} (agent command): {action.text}: {command}"


# --- live steps ---------------------------------------------------------------------------


def run_actions(ctx: Context, stage: str, actions: Sequence[Action]) -> list[dict[str, Any]]:
    """Run the actions of one stage. Owner steps wait for the operator's Enter."""
    results: list[dict[str, Any]] = []
    for action in actions:
        if action.actor == ACTOR_AGENT or (action.actor == ACTOR_LAPTOP and ctx.allow_laptop):
            outcome = ctx.runner.run(
                action.argv,
                timeout=GCLOUD_TIMEOUT_SECONDS,
                purpose=f"{stage}: {action.text}",
                mutating=action.mutating,
            )
            results.append(
                {
                    "stage": stage,
                    "actor": action.actor,
                    "text": action.text,
                    "returncode": outcome.returncode,
                }
            )
            continue
        text = action.text
        if action.actor == ACTOR_LAPTOP:
            text = f"{action.text} (run it yourself: {common.shell_text(action.argv)})"
        done = common.wait_for_operator(
            f"{stage}: {text}", clock=ctx.clock, recorder=ctx.recorder, input_fn=ctx.input_fn
        )
        results.append(
            {
                "stage": stage,
                "actor": ACTOR_OWNER,
                "text": action.text,
                "returncode": 0 if done else None,
            }
        )
    return results


def describe(ctx: Context) -> dict[str, Any]:
    result = ctx.runner.run(
        common.instance_describe(ctx.settings),
        timeout=QUERY_TIMEOUT_SECONDS,
        purpose="describe the instance",
        mutating=False,
    )
    try:
        body = json.loads(result.stdout or "{}")
    except ValueError:
        body = {}
    metadata = body.get("metadata") if isinstance(body, dict) else None
    status = body.get("status") if isinstance(body, dict) else None
    return {
        "ok": result.ok,
        "generation": metadata.get("generation") if isinstance(metadata, dict) else None,
        "status": status if isinstance(status, dict) else {},
    }


def restart(ctx: Context, reason: str) -> dict[str, Any]:
    stop = ctx.runner.run(
        common.instance_stop(ctx.settings),
        timeout=GCLOUD_TIMEOUT_SECONDS,
        purpose=f"stop: {reason}",
    )
    start = ctx.runner.run(
        common.instance_start(ctx.settings),
        timeout=GCLOUD_TIMEOUT_SECONDS,
        purpose=f"start: {reason}",
    )
    return {
        "stop_rc": stop.returncode,
        "start_rc": start.returncode,
        "seconds": round(stop.seconds + start.seconds, 3),
    }


def health(ctx: Context) -> tuple[int, Any]:
    if ctx.http is None:
        return 0, None
    result = ctx.http.get(common.HEALTH_PATH, timeout=HEALTH_TIMEOUT_SECONDS)
    return result.status, result.json()


def page_status(ctx: Context) -> int:
    if ctx.http is None:
        return 0
    return int(ctx.http.get("/", timeout=HEALTH_TIMEOUT_SECONDS).status)


def chat(ctx: Context, prompt: str) -> dict[str, Any]:
    if ctx.http is None:
        return {"status": 0, "seconds": None, "reply_chars": 0, "error": "no http client"}
    result = ctx.http.request(
        "POST",
        common.CHAT_PATH,
        timeout=CHAT_TIMEOUT_SECONDS,
        payload=common.chat_payload(prompt, model=ctx.settings.chat_model),
        headers=common.bearer(ctx.settings.api_key) if ctx.settings.api_key else None,
    )
    body = result.json()
    return {
        "status": result.status,
        "seconds": result.seconds,
        "reply_chars": len(common.reply_text(body)),
        "model": common.reply_model(body),
        "error": result.error,
    }


def run_now(ctx: Context, job: str) -> dict[str, Any]:
    if ctx.http is None:
        return {"status": 0, "error": "no http client"}
    result = ctx.http.request(
        "POST",
        common.RUN_NOW_PATH,
        timeout=CHAT_TIMEOUT_SECONDS,
        payload={"job": job},
        headers=common.bearer(ctx.settings.operator_key) if ctx.settings.operator_key else None,
    )
    return {"status": result.status, "seconds": result.seconds, "error": result.error}


def log_lines(ctx: Context, kind: str, since: Any, extra: str = "") -> list[dict[str, Any]]:
    result = ctx.runner.run(
        common.logging_read(ctx.settings, common.kind_filter(kind, since=since, extra=extra)),
        timeout=QUERY_TIMEOUT_SECONDS,
        purpose=f"read {kind} log lines",
        mutating=False,
    )
    return [
        dict(common.payload(e), _ts=e.get("timestamp"))
        for e in common.parse_log_entries(result.stdout)
    ]


def newest_enabled_version(ctx: Context, secret: str) -> str:
    result = ctx.runner.run(
        common.secret_newest_enabled_version(ctx.settings, secret),
        timeout=QUERY_TIMEOUT_SECONDS,
        purpose=f"find the newest enabled version of {secret}",
        mutating=False,
    )
    return common.last_path_segment(result.stdout) if result.stdout.strip() else ""


def write_crafted_objects(ctx: Context) -> None:
    if ctx.work_dir is None:
        return
    ctx.work_dir.mkdir(parents=True, exist_ok=True)
    for name, body in crafted_objects(ctx):
        (ctx.work_dir / name.replace("/", "_")).write_bytes(body)


# --- one cell -----------------------------------------------------------------------------


def judge_detection(lines: Sequence[Mapping[str, Any]], dependencies: Sequence[str]) -> str:
    """Criterion 3 (log half): each marked dependency is named by at least one unhealthy
    ``dependency_state`` line, and by at most one per boot."""
    verdicts = []
    for name in dependencies:
        unhealthy = [
            line
            for line in lines
            if line.get("dependency") == name
            and not common.is_healthy(str(line.get("status", "")).lower())
        ]
        if not unhealthy:
            verdicts.append(FAIL)
            continue
        per_boot: dict[str, int] = {}
        for line in unhealthy:
            boot = str(line.get("bootId", ""))
            per_boot[boot] = per_boot.get(boot, 0) + 1
        verdicts.append(PASS if max(per_boot.values()) == 1 else REVIEW)
    return str(common.combine(verdicts))


def judge_restarts(boots: int, planned: int) -> str:
    """Criterion 4: at most one process restart caused by the drill beyond the planned
    restarts of the cell."""
    return PASS if boots <= planned + MAX_EXTRA_RESTARTS else FAIL


def planned_boots(drill: Drill, phase: str) -> int:
    boots = 0
    if phase == "B" or phase in drill.inject_restarts:
        boots += 1
    if phase == "S" or phase in drill.restore_restarts:
        boots += 1
    return boots


def judge_shutdown(lines: Sequence[Mapping[str, Any]], stop_at: Any) -> str:
    """S phase: a ``shutdown_complete`` line after the stop; within 30 s passes, within
    90 s needs review (the platform may stop the container later), none fails."""
    delays = []
    for line in lines:
        moment = common.parse_utc(str(line.get("_ts") or ""))
        if moment is not None and moment >= stop_at:
            delays.append((moment - stop_at).total_seconds())
    if not delays:
        return FAIL
    first = min(delays)
    return PASS if first <= 30 else REVIEW if first <= 90 else FAIL


def run_cell(drill: Drill, phase: str, ctx: Context) -> dict[str, Any]:
    """Run one cell: straight-line, at most three pauses (detection, job, restore)."""
    cell = f"{drill.drill_id}-{phase}"
    rec = ctx.recorder
    ctx.crafted_ids = None
    if drill.drill_id == "F06" and not ctx.secret:
        ctx.secret = _secret_name("nvidia-api-key")
    dependencies = cell_dependencies(drill, ctx.secret)
    rec.record(
        "cell_start",
        summary=cell,
        cell=cell,
        failure=drill.failure,
        expected=drill.behaviours[phase],
        dependencies=list(dependencies),
        dry_run=ctx.dry_run,
    )
    for line in plan_lines(drill, phase, ctx):
        rec.record("plan", summary=line)
    started = ctx.clock.now()
    base_status, base_health = health(ctx)
    before = describe(ctx)
    if drill.drill_id in ("F06", "F11") and not ctx.dry_run and ctx.secret:
        ctx.version = ctx.version or newest_enabled_version(ctx, ctx.secret)
        if not ctx.version:
            rec.record(
                "cell_result",
                summary=f"{cell}: fail, no enabled version found",
                result={
                    "schema": SCHEMA,
                    "cell": cell,
                    "verdict": FAIL,
                    "reason": f"no enabled version of {ctx.secret}",
                },
            )
            return {"cell": cell, "verdict": FAIL}
    if drill.drill_id == "F10":
        write_crafted_objects(ctx)
    injected_at = ctx.clock.now()
    rec.record("inject", summary=f"{cell} injection starts", utc_start=common.utc_text(injected_at))
    inject_results = run_actions(ctx, "inject", drill.inject(ctx, phase))
    restarts: list[dict[str, Any]] = []
    if phase == "B" or phase in drill.inject_restarts:
        restarts.append(restart(ctx, f"{cell}: boot with the failure present"))
    common.settle(
        ctx.clock, rec, drill.detect_seconds, reason=f"{cell} detection", dry_run=ctx.dry_run
    )
    job: dict[str, Any] = {}
    if phase == "C":
        job = run_now(ctx, common.JOB_BRIEFING)
        common.settle(
            ctx.clock, rec, JOB_SETTLE_SECONDS, reason=f"{cell} job run", dry_run=ctx.dry_run
        )
    page = page_status(ctx)
    during_status, during_health = health(ctx)
    prompt = LOCAL_PROMPT if drill.local_prompt else CLOUD_PROMPT
    request = chat(ctx, prompt)
    stop_at = ctx.clock.now()
    stop: dict[str, Any] = {}
    if phase == "S":
        stopped = ctx.runner.run(
            common.instance_stop(ctx.settings),
            timeout=GCLOUD_TIMEOUT_SECONDS,
            purpose=f"{cell}: stop with the failure present",
        )
        stop = {"stop_rc": stopped.returncode, "stop_seconds": stopped.seconds}
    restored_at = ctx.clock.now()
    restore_results = run_actions(ctx, "restore", drill.restore(ctx, phase))
    if phase == "S":
        start = ctx.runner.run(
            common.instance_start(ctx.settings),
            timeout=GCLOUD_TIMEOUT_SECONDS,
            purpose=f"{cell}: start after the restore",
        )
        restarts.append({"start_rc": start.returncode, "seconds": start.seconds})
    elif phase in drill.restore_restarts:
        restarts.append(restart(ctx, f"{cell}: read the restored value at boot"))
    common.settle(
        ctx.clock, rec, RESTORE_LIMIT_SECONDS, reason=f"{cell} restore", dry_run=ctx.dry_run
    )
    after_status, after_health = health(ctx)
    after = describe(ctx)
    detections = log_lines(ctx, common.KIND_DEPENDENCY_STATE, injected_at)
    boots = log_lines(ctx, common.KIND_BOOT_COMPLETE, injected_at)
    routes = log_lines(ctx, "route_result", injected_at, extra='jsonPayload.source="api_server"')
    jobs = log_lines(ctx, "job_run", injected_at) if phase == "C" else []
    shutdowns = log_lines(ctx, common.KIND_SHUTDOWN_COMPLETE, stop_at) if phase == "S" else []
    question = f"{cell} expected behaviour seen? {drill.behaviours[phase]}"
    behaviour = common.ask_operator(question, recorder=rec, input_fn=ctx.input_fn)
    api_key_cell = drill.drill_id == "F11" and secret_role(ctx.secret) == API_KEY_ROLE
    criteria = judge_cell(
        page=page,
        during_status=during_status,
        during_health=during_health,
        request=request,
        dependencies=dependencies,
        detections=detections,
        boots=len(boots),
        planned=planned_boots(drill, phase),
        after_status=after_status,
        after_health=after_health,
        generation_before=before.get("generation"),
        generation_after=after.get("generation"),
        digest_before=common.health_field(base_health, "imageDigest"),
        digest_after=common.health_field(after_health, "imageDigest"),
        api_key_cell=api_key_cell,
        no_effect=drill.behaviours[phase].startswith("No effect"),
        dry_run=ctx.dry_run,
    )
    if not ctx.dry_run:
        healthy_before = base_status == 200 and common.all_healthy(base_health, dependencies)
        criteria["baseline"] = PASS if healthy_before else REVIEW
        if phase == "S":
            criteria["shutdown"] = judge_shutdown(shutdowns, stop_at)
    criteria["behaviour"] = behaviour
    verdict = common.combine(criteria.values()) if not ctx.dry_run else SKIPPED
    result = {
        "schema": SCHEMA,
        "check": CHECK,
        "cell": cell,
        "secret": ctx.secret or None,
        "dry_run": ctx.dry_run,
        "utc_start": common.utc_text(started),
        "utc_injected": common.utc_text(injected_at),
        "utc_restored": common.utc_text(restored_at),
        "utc_end": common.utc_text(ctx.clock.now()),
        "baseline": {
            "health_status": base_status,
            "all_healthy": common.all_healthy(base_health, common.DEPENDENCIES),
        },
        "inject": inject_results,
        "restore": restore_results,
        "restarts": restarts,
        "job": job,
        "job_lines": len(jobs),
        "request": request,
        "routes": [
            {key: line.get(key) for key in ("reason", "servedModel", "succeeded", "target")}
            for line in routes
        ],
        "stop": stop,
        "shutdown_lines": len(shutdowns),
        "detections": len(detections),
        "boot_lines": len(boots),
        "criteria": criteria,
        "verdict": verdict,
        "prerequisites": list(drill.prerequisites),
    }
    rec.record("cell_result", summary=f"{cell}: {verdict}", result=result)
    return result


def judge_cell(
    *,
    page: int,
    during_status: int,
    during_health: Any,
    request: Mapping[str, Any],
    dependencies: Sequence[str],
    detections: Sequence[Mapping[str, Any]],
    boots: int,
    planned: int,
    after_status: int,
    after_health: Any,
    generation_before: Any,
    generation_after: Any,
    digest_before: Any,
    digest_after: Any,
    api_key_cell: bool,
    no_effect: bool = False,
    dry_run: bool,
) -> dict[str, str]:
    """The five parts of the common pass criterion of TEST_PLAN Section 12."""
    if dry_run:
        return {
            name: SKIPPED
            for name in (
                "answers",
                "request",
                "marked",
                "logged",
                "restarts",
                "restored",
                "redeploys",
            )
        }
    answers = PASS if page == 200 and during_status == 200 else FAIL
    seconds = request.get("seconds")
    if api_key_cell:
        # Without the API server key the page says chat is unavailable and chat gets 503.
        ok = request.get("status") == 503 and common.chat_available(during_health) is False
    else:
        ok = (
            request.get("status") == 200
            and int(request.get("reply_chars") or 0) > 0
            and isinstance(seconds, int | float)
            and seconds < REQUEST_LIMIT_SECONDS
        )
    marked = PASS if common.marked(during_health, dependencies) else FAIL
    restored = (
        PASS if after_status == 200 and common.all_healthy(after_health, dependencies) else FAIL
    )
    # 0 redeploys: the image digest that /health reports is unchanged. A changed
    # generation alone needs review: whether stop and start change it is not known.
    if digest_before and digest_after:
        redeploys = PASS if digest_before == digest_after else FAIL
    else:
        redeploys = REVIEW
    if redeploys == PASS and generation_before != generation_after:
        redeploys = REVIEW
    logged = judge_detection(detections, dependencies)
    if no_effect:
        # Section 12: a "No effect" cell must complete normally while the failure is
        # present; a phase that cannot see the failure (F10 outside a boot) is not a
        # failed detection. Read by the owner (ADR 0081 Q19).
        marked = REVIEW if marked == FAIL else marked
        logged = REVIEW if logged == FAIL else logged
    return {
        "answers": answers,
        "request": PASS if ok else FAIL,
        "marked": marked,
        "logged": logged,
        "restarts": judge_restarts(boots, planned),
        "restored": restored,
        "redeploys": redeploys,
    }


# --- the second Telegram consumer (F08, run by the owner) -------------------------------


def telegram_conflict(
    token: str,
    *,
    seconds: float,
    post: Callable[[str, float], int],
    clock: Any,
    recorder: Any,
) -> dict[str, Any]:
    """Long-poll ``getUpdates`` without an offset for about ``seconds``, so the instance's
    poller meets a 409 conflict. No offset is confirmed, so no update is consumed. At most
    ``TELEGRAM_MAX_POLLS`` requests; each is a server-side long poll, never a client pause.
    The token is used in the request only and never recorded."""
    deadline = clock.monotonic() + seconds
    statuses: list[int] = []
    for _ in range(TELEGRAM_MAX_POLLS):
        remaining = deadline - clock.monotonic()
        if remaining <= 0:
            break
        wait = max(1, min(50, int(remaining)))
        statuses.append(post(f"{TELEGRAM_API}/bot{token}/getUpdates?timeout={wait}", wait + 10))
    summary = {
        "polls": len(statuses),
        "conflicts": statuses.count(409),
        "ok": statuses.count(200),
        "other": len([s for s in statuses if s not in (200, 409)]),
    }
    recorder.record("telegram_conflict", summary=json.dumps(summary, sort_keys=True), **summary)
    return summary


def _telegram_post(url: str, timeout: float) -> int:
    client = common.HttpClient(url.rsplit("/", 1)[0], clock=common.SystemClock())
    return int(client.get("/" + url.rsplit("/", 1)[1], timeout=timeout).status)


# --- command line -------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="list the 44 cells and the prerequisites of each drill")
    for name in ("plan", "run"):
        cmd = sub.add_parser(name, help=f"{name} one cell or the four cells of a drill")
        target = cmd.add_mutually_exclusive_group(required=True)
        target.add_argument("--cell", help="one cell, for example F09-R")
        target.add_argument("--drill", help="all four phases of one drill, for example F09")
        cmd.add_argument("--secret", default="", help="F11 and F06: the secret of this run")
        cmd.add_argument("--state-prefix", default=STATE_PREFIX)
        cmd.add_argument("--bucket-role", default=BUCKET_ROLE)
        cmd.add_argument("--instance", default=common.INSTANCE)
        cmd.add_argument("--region", default=common.REGION)
        cmd.add_argument("--out-dir", default=str(common.DEFAULT_OUT_DIR / "drills"))
        if name == "run":
            cmd.add_argument("--live", action="store_true", help="act on the real instance")
            cmd.add_argument(
                "--outside-window",
                action="store_true",
                help="state that the 48-hour window has ended or the owner voided it",
            )
            cmd.add_argument("--confirm", default="", help="must equal the cell or drill id")
            cmd.add_argument("--allow-laptop-commands", action="store_true")
            cmd.add_argument("--prerequisites-confirmed", action="store_true")
            cmd.add_argument("--no-input", action="store_true", help="no operator attached")
    conflict = sub.add_parser("telegram-conflict", help="F08: a second getUpdates consumer")
    conflict.add_argument("--seconds", type=float, default=TELEGRAM_CONFLICT_SECONDS)
    conflict.add_argument("--live", action="store_true")
    conflict.add_argument("--outside-window", action="store_true")
    conflict.add_argument("--confirm", default="")
    conflict.add_argument("--out-dir", default=str(common.DEFAULT_OUT_DIR / "drills"))
    return parser


def make_context(
    args: argparse.Namespace,
    env: Mapping[str, str],
    *,
    live: bool,
    clock: Any,
    execute: Any = None,
    input_fn: Any = None,
    echo: Callable[[str], None] | None = print,
    http: Any = None,
) -> Context:
    settings = common.settings_from_env(
        env, instance=args.instance, region=args.region, out_dir=Path(args.out_dir)
    )
    secrets_held = common.secret_values(env)
    stamp = clock.now().strftime("%Y%m%dT%H%M%SZ")
    target = args.cell or args.drill
    path = Path(args.out_dir) / f"{stamp}-{target}.jsonl" if live else None
    recorder = common.Recorder(path, clock=clock, secrets=secrets_held, echo=echo)
    runner = common.Runner(dry_run=not live, recorder=recorder, clock=clock, execute=execute)
    if http is None and live and settings.base_url:
        http = common.HttpClient(settings.base_url, clock=clock)
    work_dir = Path(args.out_dir) / f"{stamp}-{target}-objects" if live else None
    return Context(
        settings=settings,
        recorder=recorder,
        runner=runner,
        clock=clock,
        http=http,
        input_fn=input_fn,
        dry_run=not live,
        allow_laptop=bool(getattr(args, "allow_laptop_commands", False)),
        secret=args.secret,
        state_prefix=args.state_prefix,
        bucket_role=args.bucket_role,
        work_dir=work_dir,
    )


def run_drill(drill: Drill, ctx: Context) -> list[dict[str, Any]]:
    """The four cells of one drill, as four straight-line calls (no loop)."""
    boot = run_cell(drill, "B", ctx)
    request = run_cell(drill, "R", ctx)
    cron = run_cell(drill, "C", ctx)
    shutdown = run_cell(drill, "S", ctx)
    return [boot, request, cron, shutdown]


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    clock: Any = None,
    execute: Any = None,
    input_fn: Any = input,
    echo: Callable[[str], None] | None = print,
    http: Any = None,
    telegram_post: Callable[[str, float], int] | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    env = dict(common.environment() if env is None else env)
    clock = clock or common.SystemClock()
    out = echo or (lambda _line: None)
    if args.command == "list":
        for drill in DRILLS:
            out(f"{drill.drill_id}: {drill.failure} ({', '.join(drill.dependencies)})")
            for item in drill.prerequisites:
                out(f"    prerequisite: {item}")
        out(f"{len(cell_ids())} cells: {' '.join(cell_ids())}")
        return 0
    if args.command == "telegram-conflict":
        refusal = common.live_refusal(
            live=args.live, confirm=args.confirm, target="telegram-conflict", env=env
        )
        refusal = refusal or common.window_refusal(
            live=args.live, outside_window=args.outside_window
        )
        token = (env.get(ENV_TELEGRAM_TOKEN) or "").strip()
        if refusal or not args.live:
            out(
                refusal
                or f"DRY_RUN: would long-poll getUpdates for {args.seconds:g} s with "
                f"the token from {ENV_TELEGRAM_TOKEN} (never printed)"
            )
            return 2 if refusal else 0
        if not token:
            out(f"{ENV_TELEGRAM_TOKEN} is not set")
            return 2
        stamp = clock.now().strftime("%Y%m%dT%H%M%SZ")
        recorder = common.Recorder(
            Path(args.out_dir) / f"{stamp}-telegram-conflict.jsonl",
            clock=clock,
            secrets=(token,),
            echo=echo,
        )
        telegram_conflict(
            token,
            seconds=args.seconds,
            post=telegram_post or _telegram_post,
            clock=clock,
            recorder=recorder,
        )
        return 0
    target = args.cell or args.drill
    if args.cell:
        try:
            drill, phase = parse_cell(args.cell)
        except ValueError as error:
            out(str(error))
            return 2
    else:
        if args.drill not in DRILLS_BY_ID:
            out(f"unknown drill {args.drill!r}")
            return 2
        drill, phase = DRILLS_BY_ID[args.drill], ""
    if drill.drill_id == "F11" and args.secret and not args.secret.startswith(common.SECRET_PREFIX):
        out(f"--secret must name a {common.SECRET_PREFIX}* secret")
        return 2
    live = args.command == "run" and args.live
    if args.command == "run":
        refusal = common.live_refusal(live=args.live, confirm=args.confirm, target=target, env=env)
        refusal = refusal or common.window_refusal(
            live=args.live, outside_window=args.outside_window
        )
        if refusal:
            out(refusal)
            return 2
        if live and drill.prerequisites and not args.prerequisites_confirmed:
            out(
                "this drill has prerequisites; check them against ADR 0070 and pass "
                "--prerequisites-confirmed"
            )
            return 2
        if live and drill.drill_id == "F11" and not args.secret:
            out("F11 needs --secret: one run per csci599-a3 secret")
            return 2
    ctx = make_context(
        args,
        env,
        live=live,
        clock=clock,
        execute=execute,
        input_fn=None if getattr(args, "no_input", False) else input_fn,
        echo=echo,
        http=http,
    )
    if live and ctx.http is None:
        out(f"no public URL: set {common.ENV_BASE_URL} (from the instance description)")
        return 2
    if args.command == "plan" or not live:
        if phase:
            lines = plan_lines(drill, phase, ctx)
        else:
            lines = (
                plan_lines(drill, "B", ctx)
                + plan_lines(drill, "R", ctx)
                + plan_lines(drill, "C", ctx)
                + plan_lines(drill, "S", ctx)
            )
        for line in lines:
            out(line)
        out("DRY_RUN: nothing was run. A live run needs --live --confirm " + target)
        return 0
    results = [run_cell(drill, phase, ctx)] if phase else run_drill(drill, ctx)
    verdicts = [result["verdict"] for result in results]
    out(f"{target}: {common.combine(verdicts)}")
    return 0 if common.combine(verdicts) == PASS else 1


if __name__ == "__main__":
    raise SystemExit(main())
