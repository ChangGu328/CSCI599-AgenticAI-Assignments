"""The start supervisor: boot sequence, watch loop, planned restarts and shutdown.

Boot (ADR 0070 point 2): web UI, secrets, restore, seed, Hermes home, version line,
sync daemon, tailscaled (with ``tailscale up`` in the background), router, broker, job
registration, operator endpoint, isolation report, then the gateway at the start of a
minute. A failed step is logged and the boot goes on. The watch loop polls the helpers
every ``health_poll_seconds``, reads the secrets again every ``secret_refresh_seconds``
and the restart switch every ``control_poll_seconds``; each dependency that changes state
gets exactly one ``dependency_state`` line. Shutdown stops the gateway first and
``tailscaled`` last; the sync daemon's final snapshot is bounded by its own timeout.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import platform
import secrets
import signal
import socket
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from a3_assistant import isolation
from a3_supervisor import health, home, resources
from a3_supervisor.children import Child, ChildSpec, child_env, command, run_once, stop_process
from a3_supervisor.config import OWNER_SETTING_KEYS, SECRET_NAMES, Settings
from a3_supervisor.gcp import Gcp, SecretValue
from a3_supervisor.logs import Log
from a3_supervisor.restart import Switch, parse_switch, planned_slot
from a3_supervisor.tailnet import (
    Observation,
    RecoveryPolicy,
    laptop_host,
    local_api_status,
    socks_probe,
    summarize,
)
from a3_web.server import WebConfig, WebServer, usable_api_key

STATE_SOCKET = "a3-state.sock"
RUN_NOW_PREFIX = "A3_RUN_NOW_JOBS="
# Secrets that a helper reads only at its start: a new version restarts these helpers.
RESTART_ON_CHANGE: dict[str, tuple[str, ...]] = {
    "api_server_key": ("gateway", "operator"),
    "telegram_bot_token": ("gateway",),
    "tavily_api_key": ("gateway",),
    "operator_key": ("operator",),
    "owner_settings": ("gateway", "broker", "router"),
}
ORDER_STOP = ("gateway", "operator", "broker", "router", "sync", "tailscaled")


def _proc_status() -> dict[str, str]:
    facts: dict[str, str] = {}
    try:
        with open("/proc/self/status", encoding="ascii", errors="replace") as stream:
            for line in stream:
                key, _, value = line.partition(":")
                if key in (
                    "CapInh",
                    "CapPrm",
                    "CapEff",
                    "CapBnd",
                    "CapAmb",
                    "NoNewPrivs",
                    "Seccomp",
                ):
                    facts[key] = value.strip()
    except OSError:
        facts["proc"] = "not_readable"
    return facts


def _image_versions(hermes_bin: Path) -> dict[str, str | None]:
    """The Hermes commit recorded at build time and the SHA-256 of its lockfile (T-DOC-08)."""
    facts: dict[str, str | None] = {"hermesCommit": None, "hermesLockSha256": None}
    try:
        root = hermes_bin.resolve().parents[2]
    except (OSError, IndexError):
        return facts
    try:
        facts["hermesCommit"] = (root / ".a3-hermes-commit").read_text("ascii").strip()[:40]
    except OSError:
        pass
    try:
        facts["hermesLockSha256"] = hashlib.sha256((root / "uv.lock").read_bytes()).hexdigest()
    except OSError:
        pass
    return facts


def _json_get(
    port: int, path: str, timeout: float, headers: Mapping[str, str] | None = None
) -> Any:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", path, headers=dict(headers or {}))
        response = connection.getresponse()
        body = response.read(1024 * 1024)
        if response.status != 200:
            return None
        return json.loads(body)
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        connection.close()


def _state_status(runtime_dir: Path, timeout: float) -> dict[str, Any] | None:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(str(runtime_dir / STATE_SOCKET))
        sock.sendall(b'{"op":"status"}\n')
        data = b""
        while not data.endswith(b"\n") and len(data) < 65536:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        reply = json.loads(data.decode("utf-8") or "null")
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    finally:
        sock.close()
    return reply if isinstance(reply, dict) and reply.get("ok") is True else None


class Supervisor:
    def __init__(
        self,
        settings: Settings,
        log: Log,
        *,
        gcp: Gcp | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self.s = settings
        self.log = log
        self.environ = dict(os.environ if environ is None else environ)
        self.gcp = gcp or Gcp(
            metadata_endpoint=settings.metadata_endpoint,
            secret_endpoint=settings.secret_manager_endpoint,
            gcs_endpoint=settings.gcs_endpoint,
            project=settings.gcp_project,
            timeout=settings.http_timeout_seconds,
        )
        self.stop_event = threading.Event()
        self.planned = threading.Event()
        self.lock = threading.Lock()
        self.started_mono = time.monotonic()
        self.boot_wall = time.time()
        self.broker_key = secrets.token_hex(24)
        self.values: dict[str, str | None] = {}
        self.obs: dict[str, Any] = {
            "boot": {"phase": "starting", "steps": {}},
            "secrets": {},
            "children": {},
            "tailscale": {"up": "pending", "attempts": 0},
            "router_events": {},
        }
        self.children: dict[str, Child] = {}
        self.dep_states: dict[str, str] = {}
        self.switch = Switch("missing")
        self.enabled_since: float | None = None
        self.recovery = RecoveryPolicy(settings.tailscale_up_attempts_per_hour)
        self.run_now_jobs = ""
        self.hermes_version = ""
        self.config: dict[str, Any] = {}
        self._last_router_counters: dict[str, int] = {}
        self._failing_until = 0.0
        self.web: WebServer | None = None
        self.received_signal: str | None = None
        self.transition_lock = threading.Lock()
        self._heartbeat_object_ok = True

    # ------------------------------------------------------------------ helpers

    def _step(self, name: str, outcome: Any) -> None:
        with self.lock:
            self.obs["boot"]["steps"][name] = outcome

    def _api_key(self) -> str | None:
        return self.values.get("api_server_key")

    def _base_env(self) -> dict[str, str]:
        env = {
            key: value
            for key, value in self.environ.items()
            if not key.startswith("A3_CHILD_COMMANDS")
        }
        env.update(
            {
                "HERMES_HOME": str(self.s.hermes_home),
                "A3_STATE_RUNTIME_DIR": str(self.s.state_runtime_dir),
                "PYTHONPATH": os.pathsep.join([str(self.s.app_dir / "src"), str(self.s.app_dir)]),
            }
        )
        if self.s.bucket:
            env["A3_STATE_BUCKET"] = self.s.bucket
        env["A3_STATE_EXTRA_FILES"] = (
            f"tailscaled.state={self.s.tailscale_dir / 'tailscaled.state'}"
        )
        # ADR 0073 point 4: the deadline store of the custom skill lives under plugin-data,
        # which is in the snapshot set, so deadlines survive a restart.
        env.setdefault(
            "DEADLINE_RADAR_FILE",
            str(self.s.hermes_home / "plugin-data" / "deadline-radar" / "deadlines.json"),
        )
        for key, value in self._owner_settings().items():
            env[key] = value
        return env

    def _owner_settings(self) -> dict[str, str]:
        raw = self.values.get("owner_settings")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        if not isinstance(data, dict):
            return {}
        return {
            key: str(value)
            for key, value in data.items()
            if key in OWNER_SETTING_KEYS and isinstance(value, (str, int)) and str(value).strip()
        }

    def _python(self) -> str:
        return self.s.python

    def _cmd(self, name: str, default: list[str]) -> list[str]:
        return command(self.s.child_commands, name, default)

    # ------------------------------------------------------------------ secrets

    def load_secrets(self) -> dict[str, str]:
        """Read every secret once. Returns the roles whose value changed."""
        changed: dict[str, str] = {}
        states: dict[str, str] = {}
        for role, name in SECRET_NAMES.items():
            result: SecretValue = self.gcp.secret(name, with_time=role == "google_token")
            states[role] = result.status
            value = result.value if result.status == "ok" else None
            if value is not None:
                self.log.masker.add(value)
            if self.values.get(role) != value:
                if role in self.values:
                    changed[role] = result.status
                self.values[role] = value
            if role == "google_token":
                with self.lock:
                    self.obs["google_token_created"] = result.create_time or None
        with self.lock:
            self.obs["secrets"] = states
            self.obs["api_key_usable"] = usable_api_key(self.values.get("api_server_key"))
        self._write_google_files()
        return changed

    def _write_google_files(self) -> None:
        for role, file_name in (
            ("google_oauth_client", "client.json"),
            ("google_token", "token.json"),
        ):
            value = self.values.get(role)
            if value is not None:
                home.private_file(self.s.runtime_dir / "google" / file_name, value)

    # ------------------------------------------------------------------ boot

    def _state_cmd(self, *args: str) -> ChildSpec:
        argv = self._cmd(f"state_{args[0]}", [self._python(), "-m", "a3_state", *args])
        return ChildSpec(f"a3_state_{args[0]}", argv, child_env(self._base_env(), {}))

    def boot(self) -> None:
        s = self.s
        self.log.emit(
            "startup",
            buildId=s.build_id,
            imageDigest=s.image_digest or None,
            python=platform.python_version(),
            port=s.web_port,
            configProblems=list(s.problems),
        )
        for path in (s.runtime_dir, s.state_runtime_dir, s.tailscale_dir, s.hermes_home.parent):
            try:
                path.mkdir(parents=True, exist_ok=True, mode=0o700)
            except OSError as error:
                self.log.emit("dir_failed", "ERROR", path=str(path), error=type(error).__name__)
        self.load_secrets()
        with self.lock:
            secret_states = dict(self.obs["secrets"])
        self.log.emit("secrets_loaded", states=secret_states)
        self._step("secrets", secret_states)
        if self.stop_event.is_set():
            return

        status, lines = run_once(
            self._state_cmd("restore"), self.log, timeout=180.0, keep_lines=True
        )
        record = home.read_restore_record(s.state_runtime_dir)
        skipped: list[str] = []
        for line in lines:
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict) and isinstance(data.get("skipped_snapshots"), list):
                skipped = [str(item).split(":", 1)[0] for item in data["skipped_snapshots"]]
        with self.lock:
            self.obs["restore"] = record
            self.obs["restore_skipped"] = skipped
        self._step("restore", {"exit": status, "outcome": record.get("outcome")})
        status, _ = run_once(
            self._state_cmd("seed", "--profile-dir", str(s.app_dir / "profile")),
            self.log,
            timeout=60.0,
        )
        self._step("seed", {"exit": status})
        if self.stop_event.is_set():
            return

        self.config = home.deployment_config(
            model=s.hermes_model,
            context_length=s.hermes_context_length,
            reasoning_effort=s.hermes_reasoning_effort,
        )
        written = home.write_config(s.hermes_home, self.config)
        plugins = home.install_plugins(s.hermes_home, s.app_dir)
        skills = home.install_skills(s.hermes_home, s.skill_source_dir)
        seed = home.seed_auth(s.hermes_home, record, self.values.get("chatgpt_auth"))
        with self.lock:
            self.obs["auth_seed"] = seed
            self.obs["auth_state"] = home.auth_state(s.hermes_home)
        self.log.emit(
            "hermes_home_ready", config=written, plugins=plugins, skills=skills, authSeed=seed
        )
        self.log.emit(
            "plugins_enabled",
            plugins=list(self.config.get("plugins", {}).get("enabled", [])),
            homes=[str(s.hermes_home)],
            homeCount=1,
        )
        self._step("hermes_home", {"config": written, "authSeed": seed})

        version_cmd = self._cmd("hermes_version", [s.hermes_bin, "--version"])
        _, lines = run_once(
            ChildSpec("hermes_version", version_cmd, child_env(self._base_env(), {})),
            self.log,
            timeout=60.0,
            keep_lines=True,
        )
        self.hermes_version = (lines[0].strip() if lines else "unknown")[:120]
        self.log.emit(
            "version",
            hermes=self.hermes_version,
            python=platform.python_version(),
            image=_image_versions(Path(s.hermes_bin)),
        )

        self._start_child("sync", self._sync_spec())
        self._start_child("tailscaled", self._tailscaled_spec())
        threading.Thread(target=self._tailscale_up, name="tailscale-up", daemon=True).start()
        self._start_child("router", self._router_spec())
        self._start_child("broker", self._broker_spec())
        if self.stop_event.is_set():
            return

        register = self._state_cmd("register", "--print-run-now-env")
        register.argv = self._cmd(
            "state_register", [self._python(), "-m", "a3_state", "register", "--print-run-now-env"]
        )
        status, lines = run_once(register, self.log, timeout=120.0, keep_lines=True)
        found = [line for line in lines if line.startswith(RUN_NOW_PREFIX)]
        self.run_now_jobs = found[-1][len(RUN_NOW_PREFIX) :].strip() if found else ""
        jobs = len([part for part in self.run_now_jobs.split(",") if part.strip()])
        self._step("register", {"exit": status, "runNowJobs": jobs})
        self._start_child("operator", self._operator_spec())

        self._isolation_report()
        if s.align_gateway_start:
            delay = (61.0 - (time.time() % 60.0)) % 60.0
            if delay > 55.0:
                delay = 0.0
            self.log.emit("gateway_start_aligned", waitSeconds=round(delay, 3))
            if self.stop_event.wait(delay):
                return
        self._start_child("gateway", self._gateway_spec())
        self.log.emit(
            "gateway_started_at",
            secondOfMinute=round(time.time() % 60.0, 3),
        )
        with self.lock:
            self.obs["boot"]["phase"] = "complete"
            self.obs["boot"]["seconds"] = round(time.monotonic() - self.started_mono, 3)
        self.log.emit("boot_complete", seconds=round(time.monotonic() - self.started_mono, 3))

    def _isolation_report(self) -> None:
        jobs: list[Any] = []
        try:
            store = json.loads((self.s.hermes_home / "cron" / "jobs.json").read_text("utf-8"))
            raw_jobs = store.get("jobs", store) if isinstance(store, dict) else store
            jobs = raw_jobs if isinstance(raw_jobs, list) else []
        except (OSError, ValueError):
            jobs = []
        self._log_jobs(jobs)
        self._log_state_paths()
        report = isolation.isolation_report(self.config, self._gateway_env(), jobs)
        self.log.emit(
            "isolation_report",
            "INFO" if report.get("ok") else "ERROR",
            uid=os.getuid(),
            gid=os.getgid(),
            nonRoot=os.getuid() != 0,
            process=_proc_status(),
            hermesVersion=self.hermes_version,
            jobsChecked=len(jobs),
            **report,
        )

    def _log_jobs(self, jobs: list[Any]) -> None:
        """The registered cron jobs without their prompts (T-MEM-08 on an instance with no
        shell): name, schedule, zone, delivery target kind and the number of toolsets."""
        summary = []
        for job in jobs:
            if not isinstance(job, dict):
                continue
            deliver = str(job.get("deliver") or "")
            summary.append(
                {
                    "name": str(job.get("name", ""))[:40],
                    "schedule": str(job.get("schedule_display") or job.get("schedule", ""))[:60],
                    "timezone": str(job.get("timezone") or job.get("tz") or "")[:40] or None,
                    "deliver": "owner_chat"
                    if deliver.startswith("telegram:")
                    else ("home_channel" if deliver == "telegram" else deliver[:20] or None),
                    "enabled": job.get("enabled"),
                    "toolsets": len(job.get("enabled_toolsets") or []),
                }
            )
        self.log.emit("jobs_registered", count=len(summary), jobs=summary)

    def _log_state_paths(self) -> None:
        """Owner and mode of the state paths (T-MEM-09); names only, never content."""
        paths = {
            "hermes_home": self.s.hermes_home,
            "memories": self.s.hermes_home / "memories",
            "auth_json": self.s.hermes_home / "auth.json",
            "state_runtime": self.s.state_runtime_dir,
            "supervisor_runtime": self.s.runtime_dir,
            "tailscale_state": self.s.tailscale_dir,
        }
        facts: dict[str, Any] = {}
        for name, path in paths.items():
            try:
                stat = path.stat()
            except OSError:
                facts[name] = None
                continue
            facts[name] = {"uid": stat.st_uid, "mode": oct(stat.st_mode & 0o777)}
        self.log.emit("state_paths", processUid=os.getuid(), paths=facts)

    def _start_child(self, name: str, spec: ChildSpec) -> None:
        child = Child(
            spec,
            self.log,
            limit=self.s.restart_limit,
            window=self.s.restart_window_seconds,
            first_backoff=self.s.restart_first_backoff_seconds,
            stop=self.stop_event,
        )
        self.children[name] = child
        child.start()

    def _sync_spec(self) -> ChildSpec:
        argv = self._cmd("sync", [self._python(), "-m", "a3_state", "sync"])
        env = child_env(
            self._base_env(),
            {"A3_STATE_SHUTDOWN_TIMEOUT_SECONDS": str(self.s.state_shutdown_seconds)},
        )
        return ChildSpec("sync", argv, env, stop_seconds=self.s.state_shutdown_seconds + 3.0)

    def _tailscaled_spec(self) -> ChildSpec:
        d = self.s.tailscale_dir
        argv = self._cmd(
            "tailscaled",
            [
                self.s.tailscaled_bin,
                "--tun=userspace-networking",
                f"--socks5-server={self.s.tailscale_socks}",
                f"--statedir={d}",
                f"--state={d / 'tailscaled.state'}",
                f"--socket={d / 'tailscaled.sock'}",
            ],
        )
        extra: dict[str, str] = {}
        if self.s.tailscale_force_derp:
            # ADR 0073: the direct UDP path from the instance dropped large packets, so a
            # model request never reached the laptop; DERP relays over TLS on TCP.
            extra["TS_DEBUG_ALWAYS_USE_DERP"] = "true"
        return ChildSpec("tailscaled", argv, child_env(self._base_env(), extra), stop_seconds=3.0)

    def _router_spec(self) -> ChildSpec:
        argv = self._cmd("router", [self._python(), "-m", "a3_router"])
        env = child_env(
            self._base_env(),
            {
                "A3_ROUTER_PORT": str(self.s.router_port),
                "A3_LOCAL_SOCKS5": f"socks5h://{self.s.tailscale_socks}",
                "A3_BUILD_ID": self.s.build_id,
            },
        )
        return ChildSpec("router", argv, env, stop_seconds=self.s.shutdown_helper_seconds)

    def _broker_spec(self) -> ChildSpec:
        argv = self._cmd("broker", [self._python(), "-m", "a3_broker"])
        env = child_env(
            self._base_env(),
            {
                "A3_BROKER_KEY": self.broker_key,
                "A3_BROKER_PORT": str(self.s.broker_port),
                "A3_GOOGLE_CLIENT_FILE": str(self.s.runtime_dir / "google" / "client.json"),
                "A3_GOOGLE_TOKEN_FILE": str(self.s.runtime_dir / "google" / "token.json"),
            },
        )
        return ChildSpec("broker", argv, env, stop_seconds=self.s.shutdown_helper_seconds)

    def _operator_spec(self) -> ChildSpec:
        argv = self._cmd("operator", [self._python(), "-m", "a3_operator"])
        env = child_env(
            self._base_env(),
            {
                "A3_OPERATOR_PORT": str(self.s.operator_port),
                "A3_RUN_NOW_JOBS": self.run_now_jobs,
                "A3_HERMES_API_BASE_URL": f"http://127.0.0.1:{self.s.hermes_api_port}",
                "A3_OPERATOR_KEY": self.values.get("operator_key") or "",
                "API_SERVER_KEY": self.values.get("api_server_key") or "",
            },
        )
        return ChildSpec("operator", argv, env, stop_seconds=self.s.shutdown_helper_seconds)

    def _gateway_env(self) -> dict[str, str]:
        extra: dict[str, str] = {
            "HERMES_CODEX_BASE_URL": f"http://127.0.0.1:{self.s.router_port}/v1",
            "A3_BROKER_URL": f"http://127.0.0.1:{self.s.broker_port}",
            "A3_BROKER_KEY": self.broker_key,
        }
        key = self.values.get("api_server_key")
        if usable_api_key(key):
            assert key is not None
            extra.update(
                {
                    "API_SERVER_ENABLED": "true",
                    "API_SERVER_HOST": "127.0.0.1",
                    "API_SERVER_PORT": str(self.s.hermes_api_port),
                    "API_SERVER_KEY": key,
                }
            )
        token = self.values.get("telegram_bot_token")
        if token:
            extra["TELEGRAM_BOT_TOKEN"] = token
        tavily = self.values.get("tavily_api_key")
        if tavily:
            extra["TAVILY_API_KEY"] = tavily
        # Only ``src``: the plugin is loaded from the Hermes home, and the app directory on
        # the path would let ``a3_assistant`` resolve to the image copy instead.
        extra["PYTHONPATH"] = str(self.s.app_dir / "src")
        return child_env(self._base_env(), extra)

    def _gateway_spec(self) -> ChildSpec:
        argv = self._cmd("gateway", [self.s.hermes_bin, "gateway", "run"])
        return ChildSpec(
            "gateway", argv, self._gateway_env(), stop_seconds=self.s.shutdown_gateway_seconds
        )

    def _tailscale_up(self) -> None:
        """``tailscale up`` with a growing wait, at most the hourly limit of attempts."""
        attempt = 0
        wait = 5.0
        socket_path = self.s.tailscale_dir / "tailscaled.sock"
        if self.stop_event.wait(1.0):
            return
        for attempt in range(1, self.s.tailscale_up_attempts_per_hour + 1):
            key = self.values.get("tailscale_authkey")
            if not key:
                with self.lock:
                    self.obs["tailscale"].update({"up": "no_key", "attempts": attempt - 1})
                self.log.emit("tailscale_up", "WARNING", ok=False, reason="no_auth_key")
                return
            argv = self._cmd(
                "tailscale",
                [
                    self.s.tailscale_bin,
                    f"--socket={socket_path}",
                    "up",
                    f"--hostname={self.s.tailscale_hostname}",
                    "--accept-dns=false",
                    "--authkey=file:" + str(self.s.runtime_dir / "ts-up.key"),
                ],
            )
            key_file = self.s.runtime_dir / "ts-up.key"
            home.private_file(key_file, key)
            status, _ = run_once(
                ChildSpec("tailscale_up", argv, child_env(self._base_env(), {})),
                self.log,
                timeout=90.0,
            )
            try:
                key_file.unlink()
            except OSError:
                pass
            ok = status == 0
            with self.lock:
                self.obs["tailscale"].update(
                    {"up": "ok" if ok else "auth_failed", "attempts": attempt}
                )
            self.log.emit("tailscale_up", "INFO" if ok else "WARNING", ok=ok, attempt=attempt)
            if ok:
                return
            if self.stop_event.wait(wait):
                return
            wait = min(wait * 4.0, 1200.0)

    # ------------------------------------------------------------------ watch

    def poll(self) -> None:
        s = self.s
        timeout = min(s.http_timeout_seconds, 3.0)
        router = _json_get(s.router_port, "/health", timeout)
        hermes = _json_get(s.hermes_api_port, "/health", timeout)
        key = self.values.get("api_server_key")
        detail = None
        if hermes is not None and usable_api_key(key):
            detail = _json_get(
                s.hermes_api_port,
                "/health/detailed",
                timeout,
                {"Authorization": f"Bearer {key}"},
            )
        broker = _json_get(s.broker_port, "/health", timeout)
        sync = _state_status(s.state_runtime_dir, timeout)
        ts_status = local_api_status(str(s.tailscale_dir / "tailscaled.sock"), timeout)
        laptop = laptop_host(self._base_env().get("A3_LOCAL_BASE_URL", ""))
        ts_summary = summarize(ts_status, laptop)
        events = self._router_events(router)
        children = {name: child.describe() for name, child in self.children.items()}
        with self.lock:
            self.obs.update(
                {
                    "router": router,
                    "hermes": hermes,
                    "hermes_detail": detail,
                    "broker_ok": isinstance(broker, dict) and broker.get("ok") is True,
                    "sync_status": sync,
                    "children": children,
                    "router_events": events,
                    "auth_state": home.auth_state(s.hermes_home),
                }
            )
            self.obs["tailscale"].update(ts_summary)
            boot_done = self.obs["boot"]["phase"] == "complete"
            snapshot = dict(self.obs)
        if boot_done:
            self._log_transitions(health.dependencies(snapshot))
            self._recover_local(router, ts_summary, laptop)

    def _router_events(self, router: Any) -> dict[str, Any]:
        if not isinstance(router, dict):
            return {}
        counters = router.get("counters") if isinstance(router.get("counters"), dict) else {}
        assert isinstance(counters, dict)
        current = {
            name: int(counters.get(name, 0) or 0)
            for name in ("failovers_total", "held_total", "cloud_auth_rejected_total")
        }
        previous = self._last_router_counters or current
        self._last_router_counters = current
        failed = (current["failovers_total"] - previous["failovers_total"]) + (
            current["held_total"] - previous["held_total"]
        )
        now = time.monotonic()
        if failed > 0:
            self._failing_until = now + 300.0
        rejected = current["cloud_auth_rejected_total"] - previous["cloud_auth_rejected_total"]
        return {
            "failing": failed if now < self._failing_until else 0,
            "cloud_auth_rejected": rejected > 0,
        }

    def _log_transitions(self, entries: Mapping[str, Mapping[str, Any]]) -> None:
        with self.transition_lock:
            self._log_transitions_locked(entries)

    def _log_transitions_locked(self, entries: Mapping[str, Mapping[str, Any]]) -> None:
        for name, entry in entries.items():
            status = str(entry.get("status"))
            previous = self.dep_states.get(name)
            if previous == status:
                continue
            self.dep_states[name] = status
            if status in health.NOT_FAILURES and previous in (None, *health.NOT_FAILURES):
                continue
            self.log.emit(
                "dependency_state",
                "INFO" if status == health.OK else "WARNING",
                dependency=name,
                status=status,
                previous=previous,
                detail={k: v for k, v in entry.items() if k != "status"},
            )

    def _recover_local(self, router: Any, ts: Mapping[str, Any], laptop: str) -> None:
        available = None
        if isinstance(router, dict):
            local = router.get("local")
            if isinstance(local, dict) and isinstance(local.get("available"), bool):
                available = local["available"]
        seen = Observation(available, ts.get("backend"), ts.get("laptopOnline"))
        if seen.backend in ("NeedsLogin", "NeedsMachineAuth") and not self.values.get(
            "tailscale_authkey"
        ):
            # Without an auth key a login cannot succeed; /health already says no_auth_key.
            return
        target_port = 11434
        model = self._base_env().get("A3_LOCAL_MODEL", "gemma4-a3:e2b-mlx")

        def confirm() -> str:
            if not laptop:
                return "unreachable"
            return socks_probe(self.s.tailscale_socks, laptop, target_port, model)

        decision = self.recovery.decide(seen, confirm)
        if decision.action == "none":
            return
        self.log.emit(
            "tailscale_recovery", "WARNING", action=decision.action, reason=decision.reason
        )
        if decision.action == "restart_tailscaled" and "tailscaled" in self.children:
            self.children["tailscaled"].restart_now(decision.reason)
        elif decision.action == "tailscale_up":
            threading.Thread(target=self._tailscale_up, name="tailscale-up", daemon=True).start()

    def refresh_secrets(self) -> None:
        changed = self.load_secrets()
        if not changed:
            return
        self.log.emit("secrets_changed", roles=sorted(changed))
        if "chatgpt_auth" in changed:
            record = home.read_restore_record(self.s.state_runtime_dir)
            seed = home.seed_auth(self.s.hermes_home, record, self.values.get("chatgpt_auth"))
            self.log.emit("auth_seed", outcome=seed)
        restart: set[str] = set()
        for role in changed:
            restart.update(RESTART_ON_CHANGE.get(role, ()))
        for name in sorted(restart):
            child = self.children.get(name)
            if child is None:
                continue
            spec = {
                "gateway": self._gateway_spec,
                "operator": self._operator_spec,
                "broker": self._broker_spec,
                "router": self._router_spec,
            }[name]()
            child.spec.env = spec.env
            child.restart_now("secret_changed")
        if "tailscale_authkey" in changed:
            with self.lock:
                up = self.obs["tailscale"].get("up")
            if up != "ok":
                threading.Thread(target=self._tailscale_up, daemon=True).start()

    def poll_control(self) -> None:
        outcome, body = self.gcp.read_object(self.s.bucket, self.s.control_object)
        switch = parse_switch(outcome, body)
        now = time.time()
        if switch.state != self.switch.state:
            self.log.emit(
                "restart_switch",
                state=switch.state,
                previous=self.switch.state,
                switch=switch.describe(),
            )
            if switch.enabled:
                self.enabled_since = now
            elif not switch.enabled:
                self.enabled_since = None
        self.switch = switch
        slot = planned_slot(
            switch,
            boot_wall=self.boot_wall,
            enabled_since=self.enabled_since if self.enabled_since is not None else now,
            min_uptime_seconds=self.s.restart_min_uptime_seconds,
        )
        with self.lock:
            self.obs["restart_switch"] = {
                **switch.describe(),
                "nextRestartUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(slot))
                if slot
                else None,
            }
        if slot is not None and now >= slot and not self.stop_event.is_set():
            self.log.emit(
                "planned_restart",
                slotUtc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(slot)),
                uptimeSeconds=round(now - self.boot_wall, 1),
                switch=switch.describe(),
            )
            self.planned.set()
            self.stop_event.set()

    def heartbeat(self) -> None:
        """One heartbeat (ADR 0074, TEST_PLAN Section 13): a ``heartbeat`` log line and one
        create-only object under the evidence prefix, each with the uptime, the boot id and
        the status of every dependency. A failed object write is logged on its first failure
        after a success and never stops the loop."""
        payload = self.health_payload()
        moment = time.time()
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(moment))
        record: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(moment)),
            "bootId": self.log.boot_id,
            "buildId": self.s.build_id,
            "imageDigest": self.s.image_digest or None,
            "uptimeSeconds": payload["uptimeSeconds"],
            "status": payload["status"],
            "chatAvailable": (payload.get("chat") or {}).get("available"),
            "dependencies": {
                name: entry.get("status") for name, entry in payload["dependencies"].items()
            },
            "processes": {
                name: (info or {}).get("state") for name, info in payload["processes"].items()
            },
            "restartSwitch": (payload.get("restartSwitch") or {}).get("state"),
            "googleTokenCreated": (payload["dependencies"].get("google") or {}).get("tokenCreated"),
            "memoryCurrentBytes": (payload.get("resources") or {}).get("memoryCurrentBytes"),
            "cpuUsageSeconds": (payload.get("resources") or {}).get("cpuUsageSeconds"),
        }
        self.log.emit("heartbeat", heartbeat=record)
        name = f"{self.s.heartbeat_prefix}/{stamp[:8]}/{stamp}-{self.log.boot_id}.json"
        outcome = self.gcp.create_object(
            self.s.bucket, name, json.dumps(record, sort_keys=True).encode("ascii")
        )
        if outcome != "ok" and self._heartbeat_object_ok:
            self.log.emit("heartbeat_object_failed", "WARNING", outcome=outcome)
        self._heartbeat_object_ok = outcome == "ok"

    def log_resources(self) -> None:
        """One ``resources`` line: memory and CPU of the container, numbers only (T-DEP-01)."""
        self.log.emit(
            "resources",
            uptimeSeconds=round(time.monotonic() - self.started_mono, 1),
            facts=resources.snapshot(),
        )

    def watch(self) -> None:
        s = self.s
        due = {
            "health": 0.0,
            "secrets": time.monotonic() + s.secret_refresh_seconds,
            "control": 0.0,
            "resources": 0.0,
            "heartbeat": 0.0,
        }
        periods = {
            "health": s.health_poll_seconds,
            "secrets": s.secret_refresh_seconds,
            "control": s.control_poll_seconds,
            "resources": s.resources_log_seconds,
            "heartbeat": s.heartbeat_seconds,
        }
        actions = {
            "health": self.poll,
            "secrets": self.refresh_secrets,
            "control": self.poll_control,
            "resources": self.log_resources,
            "heartbeat": self.heartbeat,
        }
        while not self.stop_event.is_set():
            now = time.monotonic()
            for name in ("health", "secrets", "control", "resources", "heartbeat"):
                if now >= due[name]:
                    try:
                        actions[name]()
                    except Exception as error:  # noqa: BLE001 - the watch loop must survive
                        self.log.emit("watch_error", "ERROR", task=name, error=type(error).__name__)
                    due[name] = time.monotonic() + periods[name]
            self.stop_event.wait(max(min(due.values()) - time.monotonic(), 0.05))

    # ------------------------------------------------------------------ health

    def health_payload(self) -> dict[str, Any]:
        with self.lock:
            snapshot = json.loads(json.dumps(self.obs, default=str))
        entries = health.dependencies(snapshot)
        if (snapshot.get("boot") or {}).get("phase") == "complete":
            # A state seen here first is logged now, not at the next poll.
            self._log_transitions(entries)
        bad = health.failing(entries)
        return {
            "status": "ok" if not bad else "degraded",
            "component": "a3",
            "bootId": self.log.boot_id,
            "buildId": self.s.build_id,
            "imageDigest": self.s.image_digest or None,
            "hermesVersion": self.hermes_version or None,
            "python": platform.python_version(),
            "uptimeSeconds": round(time.monotonic() - self.started_mono, 1),
            "boot": snapshot.get("boot"),
            "chat": health.chat(snapshot),
            "dependencies": entries,
            "failing": bad,
            "processes": snapshot.get("children", {}),
            "scheduler": {
                "gateway": (snapshot.get("children", {}).get("gateway") or {}).get("state"),
                "runNowJobs": len([p for p in self.run_now_jobs.split(",") if p.strip()]),
            },
            "secrets": snapshot.get("secrets", {}),
            "restartSwitch": snapshot.get("restart_switch", Switch("missing").describe()),
            "resources": resources.snapshot(),
        }

    # ------------------------------------------------------------------ run

    def _on_signal(self, signum: int, _frame: object) -> None:
        # No log line here: the handler may run while the main thread holds the log lock.
        self.received_signal = signal.Signals(signum).name
        self.stop_event.set()

    def shutdown(self) -> int:
        reason = "planned_restart" if self.planned.is_set() else "stop_signal"
        started = time.monotonic()
        self.log.emit("shutdown_begin", reason=reason, signal=self.received_signal)
        for name in ORDER_STOP:
            child = self.children.get(name)
            if child is not None:
                child.stop()
        if self.web is not None:
            self.web.stop()
        self.log.emit(
            "shutdown_complete",
            reason=reason,
            seconds=round(time.monotonic() - started, 3),
            exitStatus=0,
        )
        return 0

    def run(self) -> int:
        signal.signal(signal.SIGTERM, self._on_signal)
        signal.signal(signal.SIGINT, self._on_signal)
        try:
            self.web = WebServer(
                WebConfig(
                    host=self.s.web_host,
                    port=self.s.web_port,
                    hermes_port=self.s.hermes_api_port,
                    operator_port=self.s.operator_port,
                    proxy_timeout=self.s.proxy_timeout_seconds,
                    api_key=self._api_key,
                    health=self.health_payload,
                    log=self.log.emit,
                )
            )
            self.web.start()
            self.log.emit(
                "web_ui_listening",
                address=f"{self.s.web_host}:{self.s.web_port}",
                hermesApi=f"127.0.0.1:{self.s.hermes_api_port}",
            )
        except OSError as error:
            self.log.emit("web_ui_failed", "CRITICAL", error=type(error).__name__)
        try:
            self.boot()
        except Exception as error:  # noqa: BLE001 - a failed boot step must not end the process
            self.log.emit("boot_error", "ERROR", error=type(error).__name__)
            with self.lock:
                self.obs["boot"]["phase"] = "complete"
        self.watch()
        return self.shutdown()


__all__ = ["Supervisor", "stop_process"]
