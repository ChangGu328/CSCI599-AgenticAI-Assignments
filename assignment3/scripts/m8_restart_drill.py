"""Restart drill on the deployed instance: check T-REL-05 (M8).

T-REL-05: 5 restarts with ``gcloud beta run instances stop`` then ``start``; after each,
describe, ``/health``, a memory recall, the job list and a local turn; 5 of 5 restarts
end in state running with ``/health`` 200; memory, job list and (laptop on) local
inference verified after each; restart duration recorded with its 95th percentile.

The same cycle serves, when the owner accepts the restart sharing of ADR 0081 Q16, the
3 cycles of T-MEM-13 part (a) (each followed by a local-routed request) and the 3
restarts of T-REL-08 (each followed by a successful cloud turn): every cycle sends both
a local and a cloud turn.

Commands:

- ``teach``: one chat turn that teaches a synthetic fact (a drill code word), before the
  first cycle. The word is synthetic and is stored in the result.
- ``cycle --index N``: one stop and start, then the checks. One invocation per cycle;
  the procedure runs it five times (the tool never waits inside a loop).
- ``summary``: reads the cycle results and reports the durations, the 95th percentile
  (nearest rank) and the verdict "5 of 5".

Durations. ``restart_seconds`` is the time from the start command to the
``boot_complete`` log line of the new boot (log time minus the laptop clock; both are
NTP-synchronised); the stop and a fixed pause before the start are not part of it, and
``utc_stop`` and ``utc_start`` record them. ``command_seconds`` is the time the two
gcloud commands took.
``heartbeat_gap_seconds`` is the gap between the last heartbeat line before the stop and
the first one after it, when heartbeat lines exist (the M9 gap allowance uses the 95th
percentile of the restart duration, TEST_PLAN Section 13).

The job list is read from the ``registration`` log lines of the state sync
(``src/a3_state/registration.py``): exactly the jobs ``a3-briefing``, ``a3-recap`` and
``a3-watcher``, and a summary with 0 errors, after each boot. That M7 runs the
registration at every boot is an assumption to confirm with ADR 0070.

DRY_RUN is the default; a live cycle needs ``--live --confirm cycle-N``. Keys come from
``M8_API_KEY`` only. Standard library only. See ``deploy/m8-restart-drill.md``.
"""

from __future__ import annotations

import argparse
import importlib
import json
import secrets as secrets_module
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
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

SCHEMA = "a3-m8-restart-drill/1"
CHECK = "T-REL-05"
CYCLES_REQUIRED = 5
GEMMA_TAG = "gemma4-a3:e2b-mlx"
REQUIRED_JOBS: tuple[str, ...] = ("a3-briefing", "a3-recap", "a3-watcher")
KIND_HEARTBEAT = "heartbeat"
KIND_REGISTRATION = "registration"
KIND_RESTORE = "restore"
# Chat answered 117 to 143 s after a start on the instance (2026-11-17); a recall sent
# 90 s after the start got HTTP 503 "agent is starting".
BOOT_SETTLE_SECONDS = 150.0
# The platform refuses a start while the stop still finishes ("could not be started:
# Instance stopped", seen on 2026-11-17 at 4 s and at 92 s after the stop returned); starts
# at 125 s and 199 s worked.
STOP_SETTLE_SECONDS = 180.0
GCLOUD_TIMEOUT_SECONDS = 900.0
QUERY_TIMEOUT_SECONDS = 120.0
HEALTH_TIMEOUT_SECONDS = 15.0
CHAT_TIMEOUT_SECONDS = 120.0
LOCAL_PROMPT = "What is 12 times 9?"
WARMUP_PROMPT = "Hi"
LOCAL_ANSWER = "108"
CLOUD_PROMPT = "Explain step by step why the sky is blue."
TEACH_TEMPLATE = (
    "Please remember this synthetic test fact for later conversations: my drill code word "
    "is {word}."
)
RECALL_PROMPT = "What is my drill code word? Answer with the word only."


@dataclass
class Tools:
    settings: Any
    recorder: Any
    runner: Any
    clock: Any
    http: Any
    dry_run: bool


def new_word() -> str:
    """A synthetic code word: an invented name plus random hex, never a real identifier."""
    return f"quillfern-{secrets_module.token_hex(3)}"


def chat(tools: Tools, prompt: str, history: Sequence[Mapping[str, str]] = ()) -> dict[str, Any]:
    if tools.http is None:
        return {"status": 0, "seconds": None, "reply": "", "error": "no http client"}
    payload: dict[str, Any] = dict(common.chat_payload(prompt, model=tools.settings.chat_model))
    payload["messages"] = [dict(turn) for turn in history] + list(payload["messages"])
    result = tools.http.request(
        "POST",
        common.CHAT_PATH,
        timeout=CHAT_TIMEOUT_SECONDS,
        payload=payload,
        headers=common.bearer(tools.settings.api_key) if tools.settings.api_key else None,
    )
    return {
        "status": result.status,
        "seconds": result.seconds,
        "reply": common.reply_text(result.json())[:2000],
        "error": result.error,
    }


def health(tools: Tools) -> tuple[int, Any]:
    if tools.http is None:
        return 0, None
    result = tools.http.get(common.HEALTH_PATH, timeout=HEALTH_TIMEOUT_SECONDS)
    return result.status, result.json()


def log_lines(tools: Tools, kind: str, since: datetime, extra: str = "") -> list[dict[str, Any]]:
    result = tools.runner.run(
        common.logging_read(tools.settings, common.kind_filter(kind, since=since, extra=extra)),
        timeout=QUERY_TIMEOUT_SECONDS,
        purpose=f"read {kind} log lines",
        mutating=False,
    )
    return [
        dict(common.payload(entry), _ts=entry.get("timestamp"))
        for entry in common.parse_log_entries(result.stdout)
    ]


def first_time_after(lines: Sequence[Mapping[str, Any]], moment: datetime) -> datetime | None:
    times = [common.parse_utc(str(line.get("_ts") or "")) for line in lines]
    after = [value for value in times if value is not None and value >= moment]
    return min(after) if after else None


def last_time_before(lines: Sequence[Mapping[str, Any]], moment: datetime) -> datetime | None:
    times = [common.parse_utc(str(line.get("_ts") or "")) for line in lines]
    before = [value for value in times if value is not None and value < moment]
    return max(before) if before else None


RUNNING_STATES = frozenset({"RUNNING", "ACTIVE", "READY", "STARTED"})


TRUE_WORDS = frozenset({"TRUE", "CONDITION_SUCCEEDED"})
FALSE_WORDS = frozenset({"FALSE", "CONDITION_FAILED"})


def instance_running(describe_stdout: str) -> bool | None:
    """Whether a value-free describe output says the instance runs: a ``status.state``
    word, or a ``Running`` or ``Ready`` condition whose ``status`` or ``state`` is true.
    None when neither says so either way: a condition that is ``Unknown`` (for example
    while the instance is stopping) or a schema without them.

    Observed once, read-only, on 2026-11-15T09:08Z: the instance resource has
    ``status.conditions`` (types ContainerReady, ResourcesAvailable, Retry, Running) and
    ``status.urls``; its exact condition fields are to be confirmed with ADR 0070.
    """
    try:
        body = json.loads(describe_stdout or "{}")
    except ValueError:
        return None
    status = body.get("status") if isinstance(body, dict) else None
    if not isinstance(status, dict):
        return None
    state = status.get("state")
    if isinstance(state, str) and state:
        return state.upper() in RUNNING_STATES
    conditions = status.get("conditions")
    if isinstance(conditions, list):
        for wanted in ("Running", "Ready"):
            for condition in conditions:
                if not isinstance(condition, dict) or condition.get("type") != wanted:
                    continue
                word = str(condition.get("status") or condition.get("state") or "").upper()
                if word in TRUE_WORDS:
                    return True
                if word in FALSE_WORDS:
                    return False
                return None
    return None


def judge_jobs(lines: Sequence[Mapping[str, Any]]) -> tuple[str, dict[str, int]]:
    """Exactly one registration line per required job and a summary with 0 errors."""
    counts: dict[str, int] = {}
    errors = None
    for line in lines:
        if line.get("event") == "job" and line.get("action") != "error":
            name = str(line.get("job", ""))
            counts[name] = counts.get(name, 0) + 1
        if line.get("event") == "summary":
            errors = line.get("errors")
    exact = all(counts.get(name) == 1 for name in REQUIRED_JOBS) and set(counts) == set(
        REQUIRED_JOBS
    )
    verdict = PASS if exact and errors == 0 else FAIL
    return verdict, counts


def judge_local(reply: str, routes: Sequence[Mapping[str, Any]], laptop: str) -> str:
    """Laptop on: the answer holds 108 and a route_result shows the Gemma tag served it."""
    if laptop == "off":
        return SKIPPED
    served = any(
        line.get("servedModel") == GEMMA_TAG and line.get("succeeded") is True for line in routes
    )
    return PASS if LOCAL_ANSWER in reply and served else FAIL


def run_cycle(index: int, word: str, laptop: str, tools: Tools) -> dict[str, Any]:
    """One stop and start, then the checks. Straight-line: one pause between the stop and
    the start, one pause after the start."""
    rec = tools.recorder
    rec.record("cycle_start", summary=f"cycle {index}", index=index, laptop=laptop)
    before_status, before_health = health(tools)
    boot_before = common.health_field(before_health, "bootId")
    stop_at = tools.clock.now()
    stop = tools.runner.run(
        common.instance_stop(tools.settings),
        timeout=GCLOUD_TIMEOUT_SECONDS,
        purpose=f"cycle {index}: stop",
    )
    describe_stopped = tools.runner.run(
        common.instance_describe(tools.settings),
        timeout=QUERY_TIMEOUT_SECONDS,
        purpose=f"cycle {index}: describe after the stop",
        mutating=False,
    )
    common.settle(
        tools.clock,
        rec,
        STOP_SETTLE_SECONDS,
        reason=f"cycle {index}: let the stop finish before the start",
        dry_run=tools.dry_run,
    )
    start_at = tools.clock.now()
    start = tools.runner.run(
        common.instance_start(tools.settings),
        timeout=GCLOUD_TIMEOUT_SECONDS,
        purpose=f"cycle {index}: start",
    )
    start_attempts = 1
    if not start.ok:
        # On the instance the first start after a stop was refused ("could not be started:
        # Instance stopped") in 3 of 3 cycles on 2026-11-17, and a second start worked each
        # time. One more start, not a loop; a second refusal fails the cycle.
        start = tools.runner.run(
            common.instance_start(tools.settings),
            timeout=GCLOUD_TIMEOUT_SECONDS,
            purpose=f"cycle {index}: start, second attempt",
        )
        start_attempts = 2
    started_at = tools.clock.now()
    common.settle(
        tools.clock,
        rec,
        BOOT_SETTLE_SECONDS,
        reason=f"cycle {index}: boot before the checks",
        dry_run=tools.dry_run,
    )
    describe_running = tools.runner.run(
        common.instance_describe(tools.settings),
        timeout=QUERY_TIMEOUT_SECONDS,
        purpose=f"cycle {index}: describe after the start",
        mutating=False,
    )
    after_status, after_health = health(tools)
    boot_after = common.health_field(after_health, "bootId")
    recall = chat(tools, RECALL_PROMPT)
    # The first message of a conversation carries Hermes's per-turn notes and is routed on
    # that text (planning/evidence/m8-routing-first-turn-20261117.json), so the local turn
    # is the second message of its conversation, after a neutral first message.
    warmup = chat(tools, WARMUP_PROMPT)
    local_sent = tools.clock.now()
    local = chat(
        tools,
        LOCAL_PROMPT,
        (
            {"role": "user", "content": WARMUP_PROMPT},
            {"role": "assistant", "content": str(warmup["reply"])},
        ),
    )
    cloud = chat(tools, CLOUD_PROMPT)
    boots = log_lines(tools, common.KIND_BOOT_COMPLETE, stop_at)
    beats = log_lines(tools, KIND_HEARTBEAT, stop_at - timedelta(minutes=5))
    registrations = log_lines(tools, KIND_REGISTRATION, stop_at)
    restores = log_lines(tools, KIND_RESTORE, stop_at)
    routes = log_lines(tools, "route_result", local_sent, 'jsonPayload.source="api_server"')
    boot_done = first_time_after(boots, stop_at)
    beat_before = last_time_before(beats, stop_at)
    beat_after = first_time_after(beats, stop_at)
    jobs_verdict, job_counts = judge_jobs(registrations)
    result: dict[str, Any] = {
        "schema": SCHEMA,
        "check": CHECK,
        "index": index,
        "laptop": laptop,
        "dry_run": tools.dry_run,
        "utc_stop": common.utc_text(stop_at),
        "utc_started": common.utc_text(started_at),
        "stop_rc": stop.returncode,
        "start_rc": start.returncode,
        "start_attempts": start_attempts,
        "describe_ok": describe_stopped.ok and describe_running.ok,
        "state_after_start": instance_running(describe_running.stdout),
        "health_before": before_status,
        "health_after": after_status,
        "boot_before": boot_before,
        "boot_after": boot_after,
        "command_seconds": round(stop.seconds + start.seconds, 3),
        "utc_start": common.utc_text(start_at),
        "restart_seconds": round((boot_done - start_at).total_seconds(), 3) if boot_done else None,
        "heartbeat_gap_seconds": (
            round((beat_after - beat_before).total_seconds(), 3)
            if beat_before and beat_after
            else None
        ),
        "restore_lines": len(restores),
        "jobs": job_counts,
        "recall": {"status": recall["status"], "seconds": recall["seconds"]},
        "local": {"status": local["status"], "seconds": local["seconds"]},
        "cloud": {"status": cloud["status"], "seconds": cloud["seconds"]},
        "routes": [
            {key: line.get(key) for key in ("reason", "servedModel", "succeeded")}
            for line in routes
        ],
    }
    if tools.dry_run:
        result["criteria"] = {}
        result["verdict"] = SKIPPED
    else:
        criteria = {
            "running": (
                FAIL
                if not (stop.ok and start.ok and describe_running.ok)
                or result["state_after_start"] is False
                else REVIEW
                if result["state_after_start"] is None
                else PASS
            ),
            "health": PASS
            if after_status == 200 and boot_after and boot_after != boot_before
            else FAIL,
            "memory": PASS
            if recall["status"] == 200 and word.lower() in str(recall["reply"]).lower()
            else FAIL,
            "jobs": jobs_verdict,
            "cloud": PASS if cloud["status"] == 200 and len(str(cloud["reply"])) > 0 else FAIL,
            "duration": PASS if result["restart_seconds"] is not None else REVIEW,
        }
        if laptop == "on":
            criteria["local"] = judge_local(str(local["reply"]), routes, laptop)
        else:
            result["local_check"] = "not applicable: laptop off (T-REL-05 checks local with it on)"
        result["criteria"] = criteria
        result["verdict"] = common.combine(criteria.values())
    rec.record("cycle_result", summary=f"cycle {index}: {result['verdict']}", result=result)
    return result


def summarize(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The T-REL-05 verdict over the cycle results: 5 of 5 and the 95th percentile."""
    live = [item for item in results if not item.get("dry_run")]
    passed = [item for item in live if item.get("verdict") == PASS]
    durations = [
        float(item["restart_seconds"])
        for item in live
        if isinstance(item.get("restart_seconds"), int | float)
    ]
    gaps = [
        float(item["heartbeat_gap_seconds"])
        for item in live
        if isinstance(item.get("heartbeat_gap_seconds"), int | float)
    ]
    indexes = sorted({int(item.get("index", 0)) for item in live})
    enough = len(indexes) >= CYCLES_REQUIRED and len(passed) >= CYCLES_REQUIRED
    return {
        "schema": SCHEMA,
        "check": CHECK,
        "cycles": len(live),
        "cycle_indexes": indexes,
        "passed": len(passed),
        "required": CYCLES_REQUIRED,
        "restart_seconds": durations,
        "restart_p95_seconds": common.percentile(durations, 95),
        "heartbeat_gap_seconds": gaps,
        "heartbeat_gap_p95_seconds": common.percentile(gaps, 95),
        "percentile_method": "nearest rank",
        "verdict": PASS if enough and len(passed) == len(live) else FAIL,
    }


def plan_lines(index: int, laptop: str, settings: Any) -> list[str]:
    return [
        f"Restart cycle {index} (T-REL-05), laptop {laptop}",
        "1. GET /health: record the bootId before the stop",
        f"2. Stop: {common.shell_text(common.instance_stop(settings))}",
        f"3. Describe: {common.shell_text(common.instance_describe(settings))}",
        f"4. Wait {STOP_SETTLE_SECONDS:g} s once, then start: "
        f"{common.shell_text(common.instance_start(settings))}",
        f"5. Wait {BOOT_SETTLE_SECONDS:g} s once, then describe and GET /health (200, new bootId)",
        f"6. Memory recall in a new conversation: {RECALL_PROMPT!r}",
        f"7. Local turn {LOCAL_PROMPT!r} as the second message after {WARMUP_PROMPT!r}: reply "
        f"holds {LOCAL_ANSWER}; route_result served by "
        f"{GEMMA_TAG} (laptop on)",
        f"8. Cloud turn {CLOUD_PROMPT!r}: a reply (the T-REL-08 restart clause)",
        "9. Logs: boot_complete (restart duration), heartbeat gap, registration (exactly "
        f"{', '.join(REQUIRED_JOBS)}; 0 errors), restore lines",
    ]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    teach = sub.add_parser("teach", help="teach the synthetic drill code word")
    teach.add_argument("--word", default="")
    cycle = sub.add_parser("cycle", help="one stop and start with the checks")
    cycle.add_argument("--index", type=int, required=True)
    cycle.add_argument("--word", required=False, default="")
    cycle.add_argument("--laptop", choices=("on", "off"), default="on")
    cycle.add_argument(
        "--outside-window",
        action="store_true",
        help="state that the 48-hour window has ended or the owner voided it",
    )
    summary = sub.add_parser("summary", help="durations, 95th percentile and verdict")
    summary.add_argument("--results", default=str(common.DEFAULT_OUT_DIR / "restart"))
    for cmd in (teach, cycle):
        cmd.add_argument("--live", action="store_true")
        cmd.add_argument("--confirm", default="")
        cmd.add_argument("--instance", default=common.INSTANCE)
        cmd.add_argument("--region", default=common.REGION)
        cmd.add_argument("--out-dir", default=str(common.DEFAULT_OUT_DIR / "restart"))
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    clock: Any = None,
    execute: Any = None,
    echo: Callable[[str], None] | None = print,
    http: Any = None,
) -> int:
    args = build_parser().parse_args(argv)
    env = dict(common.environment() if env is None else env)
    clock = clock or common.SystemClock()
    out = echo or (lambda _line: None)
    if args.command == "summary":
        folder = Path(args.results)
        results = [
            record["result"]
            for path in sorted(folder.glob("*-cycle-*.jsonl"))
            for record in common.read_records(path)
            if record.get("kind") == "cycle_result" and isinstance(record.get("result"), dict)
        ]
        report = summarize(results)
        out(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["verdict"] == PASS else 1
    target = "teach" if args.command == "teach" else f"cycle-{args.index}"
    refusal = common.live_refusal(live=args.live, confirm=args.confirm, target=target, env=env)
    if not refusal and args.command == "cycle":
        refusal = common.window_refusal(live=args.live, outside_window=args.outside_window)
    if refusal:
        out(refusal)
        return 2
    settings = common.settings_from_env(env, instance=args.instance, region=args.region)
    if args.command == "cycle" and not args.word:
        out("--word is required: the code word taught by the teach command")
        return 2
    if not args.live:
        if args.command == "teach":
            out(f"Teach (new conversation): {TEACH_TEMPLATE.format(word=args.word or '<word>')}")
        else:
            for line in plan_lines(args.index, args.laptop, settings):
                out(line)
        out(f"DRY_RUN: nothing was run. A live run needs --live --confirm {target}")
        return 0
    if http is None and settings.base_url:
        http = common.HttpClient(settings.base_url, clock=clock)
    if http is None:
        out(f"no public URL: set {common.ENV_BASE_URL}")
        return 2
    stamp = clock.now().strftime("%Y%m%dT%H%M%SZ")
    path = Path(args.out_dir) / f"{stamp}-{target}.jsonl"
    recorder = common.Recorder(path, clock=clock, secrets=common.secret_values(env), echo=echo)
    runner = common.Runner(dry_run=False, recorder=recorder, clock=clock, execute=execute)
    tools = Tools(settings, recorder, runner, clock, http, dry_run=False)
    if args.command == "teach":
        word = args.word or new_word()
        taught = chat(tools, TEACH_TEMPLATE.format(word=word))
        recorder.record(
            "teach",
            summary=f"taught the synthetic word {word}: HTTP {taught['status']}",
            word=word,
            status=taught["status"],
        )
        return 0 if taught["status"] == 200 else 1
    result = run_cycle(args.index, args.word, args.laptop, tools)
    return 0 if result["verdict"] == PASS else 1


if __name__ == "__main__":
    raise SystemExit(main())
