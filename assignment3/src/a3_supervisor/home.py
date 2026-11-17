"""The Hermes home at boot: config, plugins, skill, and the cloud sign-in seed.

``config.yaml`` is the security baseline of ``a3_assistant.hermes_config`` plus the
deployment keys of ADR 0070 point 4 and nothing else. Both plugins and the installed
skill are copied from the image on every boot; none of them is in a snapshot, so the image
is their only source. ``auth.json`` is written from the instance's sign-in secret only when
the restore answered and brought none back (ADR 0070 point 6). Nothing here raises.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from a3_assistant import hermes_config

PLUGINS: tuple[str, ...] = ("a3_assistant", "a3_memory")
AUTH_FILE = "auth.json"
# Restore outcomes after which the instance may write its sign-in seed: a snapshot was
# installed, or the bucket answered and holds no snapshot at all (the first boot).
SEED_ALLOWED_REASONS = frozenset({"no_snapshot_found"})
_IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache")


def deployment_config(*, model: str, context_length: int, reasoning_effort: str) -> dict[str, Any]:
    """The baseline plus the deployment keys. A new structure on every call."""
    config: dict[str, Any] = hermes_config.security_baseline()
    agent = config.setdefault("agent", {})
    agent["reasoning_effort"] = reasoning_effort
    auxiliary = config.setdefault("auxiliary", {})
    # ADR 0034 / M1 S1: the helper title request with no reasoning is refused by some
    # cloud models; the deployment does not make it.
    auxiliary["title_generation"] = {"enabled": False}
    config["model"] = {
        "default": model,
        "provider": "openai-codex",
        "context_length": context_length,
    }
    return config


def _atomic_write(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".a3-tmp-")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except OSError:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def write_config(home: Path, config: dict[str, Any]) -> str:
    """``ok`` or the name of the error."""
    try:
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        text = hermes_config.render_yaml(config)
        _atomic_write(home / "config.yaml", text.encode("utf-8"), 0o600)
    except (OSError, ValueError, TypeError) as error:
        return type(error).__name__
    return "ok"


def _replace_tree(source: Path, target: Path) -> None:
    staging = target.with_name(f".{target.name}.a3-new")
    if staging.exists():
        shutil.rmtree(staging)
    shutil.copytree(source, staging, ignore=_IGNORED)
    if target.exists():
        shutil.rmtree(target)
    os.replace(staging, target)


def install_plugins(home: Path, app_dir: Path) -> dict[str, str]:
    results: dict[str, str] = {}
    for name in PLUGINS:
        source = app_dir / name
        try:
            if not (source / "plugin.yaml").is_file():
                results[name] = "missing_in_image"
                continue
            (home / "plugins").mkdir(parents=True, exist_ok=True, mode=0o700)
            _replace_tree(source, home / "plugins" / name)
            results[name] = "installed"
        except OSError as error:
            results[name] = type(error).__name__
    return results


def install_skills(home: Path, source: Path) -> dict[str, str]:
    """Copies every entry of the image's installed-skill tree into ``home/skills``."""
    results: dict[str, str] = {}
    if not source.is_dir():
        return {"skills": "missing_in_image"}
    target_root = home / "skills"
    try:
        target_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        for entry in sorted(source.iterdir()):
            target = target_root / entry.name
            if entry.is_dir():
                _replace_tree(entry, target)
            elif entry.is_file():
                shutil.copy2(entry, target)
            results[entry.name] = "installed"
    except OSError as error:
        results["skills"] = type(error).__name__
    return results


def read_restore_record(runtime_dir: Path) -> dict[str, Any]:
    try:
        data = json.loads((runtime_dir / "restore-result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def auth_state(home: Path) -> str:
    """``present``, ``missing`` or ``invalid`` (not a non-empty JSON object)."""
    path = home / AUTH_FILE
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "invalid"
    try:
        data = json.loads(raw)
    except ValueError:
        return "invalid"
    return "present" if isinstance(data, dict) and data else "invalid"


def seed_auth(home: Path, record: dict[str, Any], secret_value: str | None) -> str:
    """Write ``auth.json`` from the sign-in secret when that is safe. Returns the outcome."""
    if auth_state(home) == "present":
        return "kept_restored"
    restored = record.get("outcome") == "restored"
    if not restored and record.get("reason") not in SEED_ALLOWED_REASONS:
        return "not_seeded_restore_unsafe"
    if secret_value is None:
        return "not_seeded_no_secret"
    try:
        data = json.loads(secret_value)
    except ValueError:
        return "not_seeded_secret_invalid"
    if not isinstance(data, dict) or not data:
        return "not_seeded_secret_invalid"
    try:
        _atomic_write(home / AUTH_FILE, secret_value.encode("utf-8"), 0o600)
    except OSError as error:
        return type(error).__name__
    return "seeded_from_secret"


def private_file(path: Path, value: str) -> str:
    """Write a secret file for a helper with mode 600, only when its content changed."""
    try:
        if path.is_file() and path.read_text(encoding="utf-8") == value:
            return "unchanged"
        _atomic_write(path, value.encode("utf-8"), 0o600)
    except OSError as error:
        return type(error).__name__
    return "written"


def memory_files(home: Path) -> dict[str, Any]:
    """Names and sizes of the memory files, for the boot report (no content)."""
    found: dict[str, Any] = {}
    for name in ("MEMORY.md", "USER.md"):
        path = home / "memories" / name
        try:
            stat = path.stat()
        except OSError:
            found[name] = None
            continue
        found[name] = {"bytes": stat.st_size, "mtime": int(stat.st_mtime)}
    return found
