"""Offline tests of deploy.sh and deploy/create_secrets.sh (M8 preparation, ADR 0081).

Every test puts a LABELED TEST DOUBLE named `gcloud` first on PATH: a small Python
script that records each call (arguments, and stdin for `--data-file=-`) and answers
from scripted rules. No test reaches Google Cloud, and the dry-run tests assert that
gcloud is never called at all. Credential values are sentinels, never real keys.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ASSIGNMENT = Path(__file__).resolve().parents[2]
PROJECT = "csci599-test-123456"
REGISTRY = f"us-west2-docker.pkg.dev/{PROJECT}/csci599-a2/csci599-a2"
DIGEST = "sha256:" + "ab" * 32
KEY_NAMES = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "TAVILY_API_KEY")
SENTINEL = "sentinel-value-must-never-appear-0123456789"

FAKE_GCLOUD = '''#!{python}
"""LABELED TEST DOUBLE for gcloud: records calls, answers from scripted rules."""
import json, os, sys
args = sys.argv[1:]
stdin = sys.stdin.read() if "--data-file=-" in args else None
with open(os.environ["FAKE_GCLOUD_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({{"args": args, "stdin": stdin}}) + "\\n")
rules = json.load(open(os.environ["FAKE_GCLOUD_RULES"], encoding="utf-8"))
joined = " ".join(args)
for rule in rules:
    if all(part in joined for part in rule["contains"]):
        sys.stdout.write(rule.get("stdout", ""))
        sys.exit(rule.get("code", 0))
sys.exit(int(os.environ.get("FAKE_GCLOUD_DEFAULT_CODE", "1")))
'''

BUILD_INPUTS = (
    "Dockerfile",
    ".dockerignore",
    ".gcloudignore",
    "requirements.txt",
    "main.py",
    "chroma_index/chroma.sqlite3",
    "data/generated/peps.sqlite",
    "data/generated/index_manifest.json",
)
CLEAN_UPLOAD = (
    "\n".join(
        [
            *[p for p in BUILD_INPUTS if p != ".gcloudignore"],
            ".env.example",
        ]
    )
    + "\n"
)


@pytest.fixture
def fake_gcloud(tmp_path: Path) -> dict[str, Any]:
    """A PATH with the gcloud double first, plus its log and rules files."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "gcloud"
    script.write_text(FAKE_GCLOUD.format(python=sys.executable), encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    # LABELED TEST DOUBLE for curl: deploy.sh reads /health after a deploy; no network here.
    curl = bin_dir / "curl"
    curl.write_text("#!/bin/sh\nexit 7\n", encoding="utf-8")
    curl.chmod(curl.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "gcloud.log"
    rules = tmp_path / "rules.json"
    rules.write_text("[]", encoding="utf-8")
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(tmp_path),
        "FAKE_GCLOUD_LOG": str(log),
        "FAKE_GCLOUD_RULES": str(rules),
        "RETRY_DELAY": "0",
        "RETRY_ATTEMPTS": "2",
        **{name: SENTINEL for name in KEY_NAMES},
    }
    return {"env": env, "log": log, "rules": rules, "tmp": tmp_path}


def calls(fake: dict[str, Any]) -> list[dict[str, Any]]:
    log: Path = fake["log"]
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def set_rules(fake: dict[str, Any], rules: list[dict[str, Any]]) -> None:
    fake["rules"].write_text(json.dumps(rules), encoding="utf-8")


def tree(tmp: Path, *, with_inputs: bool = True) -> Path:
    """A copy of the deploy files in an assignment-shaped directory (not a Git checkout)."""
    root = tmp / "a2"
    (root / "deploy").mkdir(parents=True)
    shutil.copy2(ASSIGNMENT / "deploy.sh", root / "deploy.sh")
    for name in ("service.env", "cloudbuild.yaml", "create_secrets.sh", "compact_sqlite.py"):
        shutil.copy2(ASSIGNMENT / "deploy" / name, root / "deploy" / name)
    if with_inputs:
        for name in BUILD_INPUTS:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if name.endswith((".sqlite", ".sqlite3")):
                sqlite_file(path)
            else:
                path.write_text("placeholder\n", encoding="utf-8")
    return root


def sqlite_file(path: Path, *, free_pages: bool = False) -> None:
    """A small SQLite database; with free_pages, deleted rows leave free pages behind."""
    with contextlib.closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
        connection.execute("CREATE TABLE plain (body TEXT)")
        connection.executemany(
            "INSERT INTO notes (body) VALUES (?)", [("x" * 3000,) for _ in range(200)]
        )
        connection.executemany("INSERT INTO plain VALUES (?)", [("row",), ("kept",)])
        connection.commit()
        if free_pages:
            connection.execute("DELETE FROM notes WHERE id % 2 = 0")
            connection.commit()


def freelist(path: Path) -> int:
    with contextlib.closing(sqlite3.connect(path)) as connection:
        return int(connection.execute("PRAGMA freelist_count").fetchone()[0])


def run(
    script: Path, args: list[str], env: dict[str, str], stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script), *args],
        capture_output=True,
        text=True,
        env=env,
        input=stdin,
        timeout=120,
        check=False,
    )


def option(argv: list[str], name: str) -> str:
    return argv[argv.index(name) + 1]


# ------------------------------------------------------------------ dry run


def test_dry_run_prints_every_command_and_calls_nothing(fake_gcloud: dict[str, Any]) -> None:
    result = run(ASSIGNMENT / "deploy.sh", ["--dry-run", "--project", PROJECT], fake_gcloud["env"])
    assert result.returncode == 0, result.stderr
    assert calls(fake_gcloud) == [], "a dry run must not call gcloud"
    out = result.stdout + result.stderr
    assert "DRY RUN" in out
    for expected in (
        "+ gcloud services enable run.googleapis.com cloudbuild.googleapis.com",
        "firestore.googleapis.com secretmanager.googleapis.com",
        "+ gcloud artifacts repositories create csci599-a2 --repository-format=docker",
        "+ gcloud iam service-accounts create csci599-a2-runtime",
        "+ gcloud iam service-accounts create csci599-a2-build",
        "--role roles/datastore.user --condition None",
        "--role roles/secretmanager.secretAccessor --condition None",
        "--role roles/artifactregistry.writer",
        "--role roles/logging.logWriter",
        "+ gcloud firestore databases create '--database=(default)' --location=us-west2 "
        "--type=firestore-native",
        "+ python3 deploy/compact_sqlite.py",
        "+ gcloud builds submit . --project " + PROJECT,
        "--ignore-file=.gcloudignore --config deploy/cloudbuild.yaml",
        f"--service-account projects/{PROJECT}/serviceAccounts/csci599-a2-build@",
        "? gcloud secrets versions describe latest --secret csci599-a2-openai-api-key",
    ):
        assert expected in out, expected
    deploy = next(line for line in out.splitlines() if line.startswith("+ gcloud run deploy"))
    for flag in (
        "csci599-a2 ",
        f"--image {REGISTRY}@sha256:",
        f"--service-account csci599-a2-runtime@{PROJECT}.iam.gserviceaccount.com",
        "--allow-unauthenticated",
        "--ingress all",
        "--port 8080",
        "--memory 2Gi",
        "--cpu 1",
        "--concurrency 10",
        "--timeout 300",
        "--min-instances 1",
        "--max-instances 3",
        "--no-cpu-throttling",
        "--cpu-boost",
        "--execution-environment gen2",
        "--startup-probe httpGet.path=/health,httpGet.port=8080,initialDelaySeconds=0,"
        "periodSeconds=5,timeoutSeconds=5,failureThreshold=24 ",
        "STATE_BACKEND=firestore",
        "--labels app=csci599-a2,source_commit=",
    ):
        assert flag in deploy, flag
    for name in KEY_NAMES:
        secret = "csci599-a2-" + name.lower().replace("_", "-")
        assert f"{name}={secret}:VERSION" in deploy
    assert SENTINEL not in out


def test_dry_run_reads_overrides_from_the_environment(fake_gcloud: dict[str, Any]) -> None:
    env = {**fake_gcloud["env"], "MEMORY": "1Gi", "MIN_INSTANCES": "0", "CPU_THROTTLING": "true"}
    result = run(ASSIGNMENT / "deploy.sh", ["--dry-run", "--project", PROJECT], env)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    deploy = next(line for line in lines if line.startswith("+ gcloud run deploy"))
    assert "--memory 1Gi" in deploy and "--min-instances 0" in deploy
    assert "--cpu-throttling" in deploy and "--no-cpu-throttling" not in deploy


@pytest.mark.parametrize(
    ("variable", "value", "message"),
    [
        ("CLOUD_RUN_SERVICE", "csci599-a1", "Assignment 1"),
        ("AR_REPOSITORY", "csci599", "Assignment 1"),
        ("RUNTIME_SA_NAME", "csci599-a1-runtime", "Assignment 1"),
        ("STATE_BACKEND", "memory", "STATE_BACKEND must be firestore"),
        ("STARTUP_PROBE_FAILURE_THRESHOLD", "200", "at most 600 s"),
        ("CPU_BOOST", "maybe", "CPU_BOOST must be true or false"),
    ],
)
def test_guards_refuse_before_any_command(
    fake_gcloud: dict[str, Any], variable: str, value: str, message: str
) -> None:
    env = {**fake_gcloud["env"], variable: value}
    result = run(ASSIGNMENT / "deploy.sh", ["--dry-run", "--project", PROJECT], env)
    assert result.returncode == 2
    assert message in result.stderr
    assert "gcloud run deploy" not in result.stdout
    assert calls(fake_gcloud) == []


@pytest.mark.parametrize(
    "args",
    [
        ["--image", "sha256:short"],
        ["--project", "Not_A_Project"],
        ["--check", "--dry-run"],
        ["--local-only"],
        ["--frobnicate"],
    ],
)
def test_bad_arguments_are_refused(fake_gcloud: dict[str, Any], args: list[str]) -> None:
    result = run(ASSIGNMENT / "deploy.sh", ["--project", PROJECT, *args], fake_gcloud["env"])
    assert result.returncode == 2
    assert calls(fake_gcloud) == []


def code_lines(path: Path) -> str:
    """The script without its comment lines (comments may name what it never does)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#"))


def test_scripts_never_read_secret_values_and_use_printf() -> None:
    deploy = code_lines(ASSIGNMENT / "deploy.sh")
    secrets = code_lines(ASSIGNMENT / "deploy/create_secrets.sh")
    for text in (deploy, secrets):
        assert "versions access" not in text
        assert "set -x" not in text
    assert "printf '%s' \"$value\" | gcloud secrets versions add" in secrets
    assert 'echo "$value"' not in secrets and "echo $value" not in secrets
    assert "secrets versions add" not in deploy, "deploy.sh never writes a secret"
    first = (ASSIGNMENT / "deploy/create_secrets.sh").read_text(encoding="utf-8").splitlines()
    assert first[1] == "set +x # never trace: a traced line could show a value"


# ------------------------------------------------------------- check mode


def test_local_check_passes_on_a_complete_tree(fake_gcloud: dict[str, Any]) -> None:
    root = tree(fake_gcloud["tmp"])
    set_rules(
        fake_gcloud, [{"contains": ["meta", "list-files-for-upload"], "stdout": CLEAN_UPLOAD}]
    )
    result = run(
        root / "deploy.sh", ["--check", "--local-only", "--project", PROJECT], fake_gcloud["env"]
    )
    assert result.returncode == 0, result.stdout
    assert "PASS upload includes the build inputs and the generated index" in result.stdout
    assert "PASS upload excludes .env, .venv, .git, and key files" in result.stdout
    assert "INFO not a Git checkout" in result.stdout
    assert [c["args"][:2] for c in calls(fake_gcloud)] == [["meta", "list-files-for-upload"]]


def test_local_check_fails_when_the_upload_would_carry_env_or_drop_the_index(
    fake_gcloud: dict[str, Any],
) -> None:
    root = tree(fake_gcloud["tmp"])
    leaky = CLEAN_UPLOAD.replace("chroma_index/chroma.sqlite3\n", "") + ".env\n.venv/bin/python\n"
    set_rules(fake_gcloud, [{"contains": ["meta", "list-files-for-upload"], "stdout": leaky}])
    result = run(
        root / "deploy.sh", ["--check", "--local-only", "--project", PROJECT], fake_gcloud["env"]
    )
    assert result.returncode == 1
    assert "FAIL upload includes the build inputs" in result.stdout
    assert "chroma_index/chroma.sqlite3 would not be uploaded" in result.stdout
    assert (
        "FAIL upload excludes local credentials and environments: .env .venv/bin/python"
        in result.stdout
    )


def test_local_check_names_missing_container_files_and_index(fake_gcloud: dict[str, Any]) -> None:
    root = tree(fake_gcloud["tmp"], with_inputs=False)
    set_rules(fake_gcloud, [{"contains": ["meta"], "stdout": ""}])
    result = run(
        root / "deploy.sh", ["--check", "--local-only", "--project", PROJECT], fake_gcloud["env"]
    )
    assert result.returncode == 1
    assert "FAIL file Dockerfile is missing" in result.stdout
    assert "FAIL generated chroma_index/chroma.sqlite3 is missing" in result.stdout
    assert "src.rag.ingest build" in result.stdout


RUNTIME = f"serviceAccount:csci599-a2-runtime@{PROJECT}.iam.gserviceaccount.com"
BUILD = f"serviceAccount:csci599-a2-build@{PROJECT}.iam.gserviceaccount.com"
# LABELED TEST DOUBLE output of `get-iam-policy --flatten --format=value(role,members)`.
IAM_POLICY_LINES = "".join(
    f"{role}\t{member}\n"
    for role, member in (
        ("roles/owner", "user:someone@example.com"),
        ("roles/datastore.user", RUNTIME),
        ("roles/logging.logWriter", BUILD),
        ("roles/artifactregistry.writer", BUILD),
        ("roles/storage.objectViewer", BUILD),
        ("roles/secretmanager.secretAccessor", RUNTIME),
    )
)


def cloud_rules(*, secret_state: str = "ENABLED") -> list[dict[str, Any]]:
    apis = "\n".join(
        f"{name}.googleapis.com"
        for name in (
            "run",
            "cloudbuild",
            "artifactregistry",
            "firestore",
            "secretmanager",
            "iam",
            "cloudresourcemanager",
            "storage",
        )
    )
    return [
        {"contains": ["meta", "list-files-for-upload"], "stdout": CLEAN_UPLOAD},
        {"contains": ["projects", "describe"], "stdout": PROJECT + "\n"},
        {"contains": ["services", "list", "--enabled"], "stdout": apis + "\n"},
        {"contains": ["get-iam-policy"], "stdout": IAM_POLICY_LINES},
        {
            "contains": ["firestore", "databases", "describe"],
            "stdout": "FIRESTORE_NATIVE\tus-west2\n",
        },
        {"contains": ["secrets", "versions", "describe"], "stdout": secret_state + "\n"},
        {"contains": ["run", "services", "describe"], "stdout": ""},
        {"contains": ["describe"], "stdout": "ok\n"},
    ]


def test_cloud_check_reads_only_and_passes(fake_gcloud: dict[str, Any]) -> None:
    root = tree(fake_gcloud["tmp"])
    set_rules(fake_gcloud, cloud_rules())
    result = run(root / "deploy.sh", ["--check", "--project", PROJECT], fake_gcloud["env"])
    assert result.returncode == 0, result.stdout
    assert "INFO service csci599-a2 is not deployed yet" in result.stdout
    verbs = {tuple(c["args"][:3]) for c in calls(fake_gcloud)}
    mutating = {"create", "add-iam-policy-binding", "update", "enable", "deploy", "submit", "add"}
    assert not [v for v in verbs if mutating & set(v)], verbs
    assert all("--quiet" in c["args"] for c in calls(fake_gcloud) if c["args"][0] != "meta")
    assert SENTINEL not in result.stdout + result.stderr


def test_cloud_check_names_a_missing_secret_and_the_owner_script(
    fake_gcloud: dict[str, Any],
) -> None:
    root = tree(fake_gcloud["tmp"])
    set_rules(fake_gcloud, cloud_rules(secret_state=""))
    result = run(root / "deploy.sh", ["--check", "--project", PROJECT], fake_gcloud["env"])
    assert result.returncode == 1
    assert "FAIL secret csci599-a2-openai-api-key has no enabled version" in result.stdout
    assert "the project owner runs deploy/create_secrets.sh" in result.stdout


# --------------------------------------------------------------- real path


def deploy_rules() -> list[dict[str, Any]]:
    return [
        {"contains": ["meta", "list-files-for-upload"], "stdout": CLEAN_UPLOAD},
        {"contains": ["config", "get-value", "account"], "stdout": "owner@example.com\n"},
        {"contains": ["firestore", "databases", "describe"], "stdout": "FIRESTORE_NATIVE\n"},
        {"contains": ["artifacts", "docker", "images", "describe"], "stdout": DIGEST + "\n"},
        {"contains": ["secrets", "versions", "describe"], "stdout": "3\tENABLED\n"},
        {"contains": ["status.url"], "stdout": "https://csci599-a2-test.a.run.app\n"},
        {"contains": ["latestReadyRevisionName"], "stdout": "csci599-a2-00001-abc\n"},
        {"contains": ["containers[0].image"], "stdout": f"{REGISTRY}@{DIGEST}\n"},
        {"contains": ["source_commit"], "stdout": "0123456789ab\n"},
        {"contains": ["describe"], "stdout": "ok\n"},
        {"contains": [], "stdout": ""},
    ]


def test_deploy_runs_setup_build_and_deploys_by_digest_with_pinned_secrets(
    fake_gcloud: dict[str, Any],
) -> None:
    root = tree(fake_gcloud["tmp"])
    set_rules(fake_gcloud, deploy_rules())
    record = fake_gcloud["tmp"] / "deploy-record.json"
    result = run(
        root / "deploy.sh",
        ["--yes", "--project", PROJECT, "--record", str(record)],
        fake_gcloud["env"],
    )
    assert result.returncode == 0, result.stdout + result.stderr
    argv = [c["args"] for c in calls(fake_gcloud)]
    submit = next(a for a in argv if a[:2] == ["builds", "submit"])
    assert option(submit, "--config") == "deploy/cloudbuild.yaml"
    assert option(submit, "--region") == "us-west2"
    deploy = next(a for a in argv if a[:2] == ["run", "deploy"])
    assert option(deploy, "--image") == f"{REGISTRY}@{DIGEST}"
    assert option(deploy, "--set-secrets") == ",".join(
        f"{n}=csci599-a2-{n.lower().replace('_', '-')}:3" for n in KEY_NAMES
    )
    assert "STATE_BACKEND=firestore" in option(deploy, "--set-env-vars").split(",")
    assert "--allow-unauthenticated" in deploy and "--quiet" not in deploy
    assert not [a for a in argv if "access" in a], "no secret value is ever read"
    assert all(SENTINEL not in " ".join(a) for a in argv)
    assert SENTINEL not in result.stdout + result.stderr
    saved = json.loads(record.read_text(encoding="ascii"))
    assert saved["mode"] == "deploy" and saved["exit_code"] == 0
    assert saved["deploy"]["image"] == f"{REGISTRY}@{DIGEST}"
    assert saved["deploy"]["revision"] == "csci599-a2-00001-abc"
    assert saved["source_commit"] == "unknown"
    assert any(s["step"].startswith("+ gcloud run deploy") for s in saved["steps"])


def test_deploy_without_a_terminal_needs_yes(fake_gcloud: dict[str, Any]) -> None:
    root = tree(fake_gcloud["tmp"])
    set_rules(fake_gcloud, deploy_rules())
    result = run(root / "deploy.sh", ["--project", PROJECT], fake_gcloud["env"], stdin="")
    assert result.returncode == 2
    assert "pass --yes" in result.stderr
    assert not [
        c for c in calls(fake_gcloud) if c["args"][:2] in (["run", "deploy"], ["builds", "submit"])
    ]


def test_redeploy_reuses_the_serving_digest_without_building(fake_gcloud: dict[str, Any]) -> None:
    root = tree(fake_gcloud["tmp"])
    set_rules(fake_gcloud, deploy_rules())
    result = run(
        root / "deploy.sh", ["--redeploy", "--yes", "--project", PROJECT], fake_gcloud["env"]
    )
    assert result.returncode == 0, result.stdout + result.stderr
    argv = [c["args"] for c in calls(fake_gcloud)]
    assert not [a for a in argv if a[:2] == ["builds", "submit"]]
    deploy = next(a for a in argv if a[:2] == ["run", "deploy"])
    assert option(deploy, "--image") == f"{REGISTRY}@{DIGEST}"
    assert "source_commit=0123456789ab" in option(deploy, "--labels")


def test_missing_secret_stops_setup_before_any_build(fake_gcloud: dict[str, Any]) -> None:
    root = tree(fake_gcloud["tmp"])
    rules = [r for r in deploy_rules() if r["contains"] != ["describe"]]
    rules.insert(0, {"contains": ["secrets", "describe"], "code": 1})
    rules.insert(-1, {"contains": ["describe"], "stdout": "ok\n"})
    set_rules(fake_gcloud, rules)
    result = run(root / "deploy.sh", ["--yes", "--project", PROJECT], fake_gcloud["env"])
    assert result.returncode == 2
    assert "deploy/create_secrets.sh first" in result.stderr
    assert not [c for c in calls(fake_gcloud) if c["args"][:2] == ["builds", "submit"]]


# -------------------------------------------------------- create_secrets.sh


def test_create_secrets_dry_run_shows_printf_and_reads_nothing(fake_gcloud: dict[str, Any]) -> None:
    result = run(
        ASSIGNMENT / "deploy/create_secrets.sh",
        ["--dry-run", "--project", PROJECT],
        fake_gcloud["env"],
    )
    assert result.returncode == 0, result.stderr
    assert calls(fake_gcloud) == []
    assert (
        "printf '%s' \"$OPENAI_API_KEY\" | gcloud secrets versions add csci599-a2-openai-api-key"
        in result.stdout
    )
    assert "--replication-policy=user-managed --locations=us-west2" in result.stdout
    assert SENTINEL not in result.stdout + result.stderr


def test_create_secrets_stores_trimmed_values_without_newline_or_echo(
    fake_gcloud: dict[str, Any],
) -> None:
    # Sentinels are built here, not written as literal NAME=value pairs, so the secret
    # scanner has nothing to review in this file.
    value = {
        name: f"sentinel-{index:04d}-{name[:3].lower()}" for index, name in enumerate(KEY_NAMES)
    }
    openai, anthropic, google, tavily = (value[name] for name in KEY_NAMES)
    env_file = fake_gcloud["tmp"] / "keys.env"
    env_file.write_text(
        f"{KEY_NAMES[0]}=  {openai}  \r\n"
        f'{KEY_NAMES[1]}="{anthropic}"\n'
        f"export {KEY_NAMES[2]}='{google}'\n"
        f"{KEY_NAMES[3]}=sentinel-superseded\n"
        f"{KEY_NAMES[3]}={tavily}\n",
        encoding="utf-8",
    )
    set_rules(
        fake_gcloud,
        [
            {"contains": ["versions", "describe"], "stdout": "1\n"},
            {"contains": ["secrets", "describe"], "code": 1},
            {"contains": [], "stdout": ""},
        ],
    )
    result = run(
        ASSIGNMENT / "deploy/create_secrets.sh",
        ["--project", PROJECT, "--from-env-file", str(env_file)],
        fake_gcloud["env"],
    )
    assert result.returncode == 0, result.stderr
    stored = {
        c["args"][3]: c["stdin"]
        for c in calls(fake_gcloud)
        if c["args"][:3] == ["secrets", "versions", "add"]
    }
    assert stored == {
        "csci599-a2-" + name.lower().replace("_", "-"): value[name] for name in KEY_NAMES
    }
    creates = [c["args"] for c in calls(fake_gcloud) if c["args"][:2] == ["secrets", "create"]]
    assert len(creates) == 4 and all("--labels=app=csci599-a2" in a for a in creates)
    output = result.stdout + result.stderr
    assert "sentinel-" not in output
    assert all("sentinel-" not in " ".join(c["args"]) for c in calls(fake_gcloud))


@pytest.mark.parametrize("value", ["<your-key>", "sk-...", "two words"])
def test_create_secrets_refuses_placeholders_and_spaces(
    fake_gcloud: dict[str, Any], value: str
) -> None:
    env_file = fake_gcloud["tmp"] / "keys.env"
    env_file.write_text(f'TAVILY_API_KEY="{value}"\n', encoding="utf-8")
    set_rules(fake_gcloud, [{"contains": [], "stdout": ""}])
    result = run(
        ASSIGNMENT / "deploy/create_secrets.sh",
        ["--project", PROJECT, "--from-env-file", str(env_file), "--only", "TAVILY_API_KEY"],
        fake_gcloud["env"],
    )
    assert result.returncode == 2
    assert not [c for c in calls(fake_gcloud) if c["args"][:3] == ["secrets", "versions", "add"]]
    assert value not in result.stdout + result.stderr


def test_setup_only_continues_past_the_local_preflight_and_never_builds(
    fake_gcloud: dict[str, Any],
) -> None:
    """ADR 0083: before M7 merges there is no Dockerfile or index, which gates only a build."""
    root = tree(fake_gcloud["tmp"], with_inputs=False)
    set_rules(fake_gcloud, deploy_rules())
    result = run(
        root / "deploy.sh", ["--setup-only", "--yes", "--project", PROJECT], fake_gcloud["env"]
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "FAIL file Dockerfile is missing" in result.stdout
    assert "Setup finished" in result.stdout
    argv = [c["args"] for c in calls(fake_gcloud)]
    assert not [a for a in argv if a[:2] in (["builds", "submit"], ["run", "deploy"])]
    assert ["services", "enable"] == next(a for a in argv if a[0] == "services")[:2]
    bindings = [a for a in argv if "add-iam-policy-binding" in a]
    assert len(bindings) == 4 + 4 + 2, "project 2, repository 1, bucket 1, actAs 2, secrets 4"


# ---------------------------------------------------------- SQLite compaction (M7 J1)


def test_compaction_removes_free_pages_and_keeps_every_row(tmp_path: Path) -> None:
    root = tree(tmp_path)
    index = root / "chroma_index/chroma.sqlite3"
    sqlite_file(index.with_suffix(".tmp"), free_pages=True)
    index.unlink()
    index.with_suffix(".tmp").rename(index)
    with contextlib.closing(sqlite3.connect(index)) as connection:
        before = connection.execute("SELECT rowid, * FROM plain ORDER BY rowid").fetchall()
        ids = connection.execute("SELECT id FROM notes ORDER BY id").fetchall()
    assert freelist(index) > 0
    script = [sys.executable, str(root / "deploy/compact_sqlite.py")]
    checked = subprocess.run([*script, "--check"], capture_output=True, text=True, check=False)
    assert checked.returncode == 1
    done = subprocess.run(script, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    rows = [json.loads(line) for line in done.stdout.splitlines()]
    assert rows[0]["action"] == "compacted" and rows[0]["after_pages"] < rows[0]["before_pages"]
    assert rows[1]["action"] == "already compact"
    assert freelist(index) == 0
    with contextlib.closing(sqlite3.connect(index)) as connection:
        assert connection.execute("SELECT rowid, * FROM plain ORDER BY rowid").fetchall() == before
        assert connection.execute("SELECT id FROM notes ORDER BY id").fetchall() == ids
    again = subprocess.run([*script, "--check"], capture_output=True, text=True, check=False)
    assert again.returncode == 0


def test_compaction_refuses_a_database_in_use(tmp_path: Path) -> None:
    root = tree(tmp_path)
    index = root / "chroma_index/chroma.sqlite3"
    index.unlink()
    sqlite_file(index, free_pages=True)
    Path(str(index) + "-wal").write_bytes(b"")
    done = subprocess.run(
        [sys.executable, str(root / "deploy/compact_sqlite.py")], capture_output=True, text=True
    )
    assert done.returncode == 1
    assert json.loads(done.stdout.splitlines()[0])["action"] == "refused"
    assert freelist(index) > 0, "the file is left as it was"


def test_local_check_fails_on_free_pages(fake_gcloud: dict[str, Any]) -> None:
    root = tree(fake_gcloud["tmp"])
    index = root / "data/generated/peps.sqlite"
    index.unlink()
    sqlite_file(index, free_pages=True)
    set_rules(
        fake_gcloud, [{"contains": ["meta", "list-files-for-upload"], "stdout": CLEAN_UPLOAD}]
    )
    result = run(
        root / "deploy.sh", ["--check", "--local-only", "--project", PROJECT], fake_gcloud["env"]
    )
    assert result.returncode == 1
    assert "FAIL a generated SQLite file has free pages" in result.stdout


def test_a_build_compacts_before_the_upload_and_passes_the_ignore_file(
    fake_gcloud: dict[str, Any],
) -> None:
    root = tree(fake_gcloud["tmp"])
    index = root / "chroma_index/chroma.sqlite3"
    index.unlink()
    sqlite_file(index, free_pages=True)
    set_rules(fake_gcloud, deploy_rules())
    result = run(
        root / "deploy.sh", ["--yes", "--skip-setup", "--project", PROJECT], fake_gcloud["env"]
    )
    assert result.returncode == 0, result.stdout + result.stderr
    out = result.stdout
    assert out.index('"action": "compacted"') < out.index("+ gcloud builds submit")
    assert freelist(index) == 0
    submit = next(c["args"] for c in calls(fake_gcloud) if c["args"][:2] == ["builds", "submit"])
    assert "--ignore-file=.gcloudignore" in submit


# ------------------------------------------------------------ the --record log


def test_setup_only_record_logs_each_step_without_the_deployer_address(
    fake_gcloud: dict[str, Any],
) -> None:
    root = tree(fake_gcloud["tmp"])
    rules = deploy_rules()
    # The staging bucket and both service accounts are missing, so they are created.
    rules[:0] = [
        {"contains": ["storage", "buckets", "describe"], "code": 1},
        {"contains": ["iam", "service-accounts", "describe"], "code": 1},
    ]
    set_rules(fake_gcloud, rules)
    record = fake_gcloud["tmp"] / "batch-a.json"
    result = run(
        root / "deploy.sh",
        ["--setup-only", "--yes", "--project", PROJECT, "--record", str(record)],
        fake_gcloud["env"],
    )
    assert result.returncode == 0, result.stdout + result.stderr
    text = record.read_text(encoding="ascii")
    saved = json.loads(text)
    assert saved["mode"] == "setup-only" and saved["exit_code"] == 0
    resources = {s["step"]: s["result"] for s in saved["steps"] if s["kind"] == "resource"}
    assert resources["Artifact Registry repository csci599-a2"] == "exists"
    assert resources[f"staging bucket gs://{PROJECT}-csci599-a2-build"] == "created"
    assert (
        resources[f"runtime service account csci599-a2-runtime@{PROJECT}.iam.gserviceaccount.com"]
        == "created"
    )
    assert resources["Firestore database (default) (native mode)"] == "exists"
    commands = [s for s in saved["steps"] if s["kind"] == "command"]
    assert len([c for c in commands if "add-iam-policy-binding" in c["step"]]) == 10
    assert all(c["result"] == "ok" for c in commands)
    assert "owner@example.com" not in text and "user:<deployer account>" in text
    assert SENTINEL not in text and saved["deploy"] == {}


def test_record_is_written_when_a_step_fails(fake_gcloud: dict[str, Any]) -> None:
    root = tree(fake_gcloud["tmp"])
    rules = [r for r in deploy_rules() if r["contains"] != ["describe"]]
    rules.insert(0, {"contains": ["secrets", "describe"], "code": 1})
    rules.insert(-1, {"contains": ["describe"], "stdout": "ok\n"})
    set_rules(fake_gcloud, rules)
    record = fake_gcloud["tmp"] / "failed.json"
    result = run(
        root / "deploy.sh",
        ["--setup-only", "--yes", "--project", PROJECT, "--record", str(record)],
        fake_gcloud["env"],
    )
    assert result.returncode == 2
    saved = json.loads(record.read_text(encoding="ascii"))
    assert saved["exit_code"] == 2
    assert saved["steps"][-1] == {
        "kind": "check",
        "result": "failed",
        "step": "secret csci599-a2-openai-api-key is missing",
    }


def test_record_is_refused_with_dry_run_or_check(fake_gcloud: dict[str, Any]) -> None:
    for mode in ("--dry-run", "--check"):
        result = run(
            ASSIGNMENT / "deploy.sh",
            [mode, "--project", PROJECT, "--record", str(fake_gcloud["tmp"] / "x.json")],
            fake_gcloud["env"],
        )
        assert result.returncode == 2 and "--record goes with a run" in result.stderr


def test_cloud_check_fails_when_a_binding_names_another_member(
    fake_gcloud: dict[str, Any],
) -> None:
    root = tree(fake_gcloud["tmp"])
    rules = cloud_rules()
    policy = IAM_POLICY_LINES.replace(
        f"roles/datastore.user\t{RUNTIME}", "roles/datastore.user\tuser:x"
    )
    rules = [r if r["contains"] != ["get-iam-policy"] else {**r, "stdout": policy} for r in rules]
    set_rules(fake_gcloud, rules)
    result = run(root / "deploy.sh", ["--check", "--project", PROJECT], fake_gcloud["env"])
    assert result.returncode == 1
    assert "FAIL runtime account lacks roles/datastore.user" in result.stdout
    assert "PASS build account can read the staged source" in result.stdout
    assert not [c for c in calls(fake_gcloud) if any(a.startswith("--filter") for a in c["args"])]
