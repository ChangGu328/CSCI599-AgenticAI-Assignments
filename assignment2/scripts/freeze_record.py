"""Write the held-out freeze record (TEST_PLAN Section 11 step 2, ADR 0042).

    uv run --frozen python scripts/freeze_record.py --output <fresh evidence path> \
        [--env-file <the run's .env>] [--note "<text>"] ...

It hashes, at the current commit and on a clean tree only, every tracked file that
decides what a held-out run does: the application sources (`main.py`, `src/`,
`static/`), the dependency files, the prompts and router rules (inside `src/`, listed
apart), and the evaluators with the judge prompt. It records the judge (provider, the
exact model `JUDGE_MODEL` pinned in `src/eval/heldout.py`, and the prompt's SHA-256).
Any later change to one of them makes the freeze stale, so a held-out result applies
only to the frozen hashes. No network call.

The untracked generated files a run reads are recorded under `run_inputs` with the
same function the online report uses (`src.eval.heldout.run_inputs`): the SHA-256 of
`data/generated/index_manifest.json`, `data/generated/peps.sqlite`, and the
`chroma.sqlite3` of the configured index directory, each "missing" when absent, plus
the non-secret settings (model IDs, deadlines, limits; no credential setting appears,
not even by value). The settings come from `--env-file` when given (the run's env file;
only its non-secret values are recorded), otherwise from the defaults and the process
environment, with no env file read. Chroma rewrites `chroma.sqlite3` whenever it opens
the index, so that digest names the file as found at freeze time, not the index
content; the index manifest's digest identifies the built index.

`src/eval/` holds offline evaluation code. Only the files a frozen run uses are
frozen (the held-out evaluator, the live T-MCP-04 tool, and the package file, in the
evaluators group). The others, which session a2-m9 owns (the RAGAS runner and its
report files), are left out and listed by name in `excluded`: the coordinator's
decision of 2026-10-28T01:27:34Z. Before writing, the tool checks in a fresh process
that importing the app and the frozen evaluators loads none of them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

APPLICATION = ("main.py", "src", "static")
DEPENDENCIES = ("pyproject.toml", "uv.lock", "requirements.txt", ".env.example")
# Named apart so a reader sees them; they are inside src/ and hashed there as well.
PROMPTS_AND_RULES = ("src/agents/prompts.py", "src/llm/rules.py", "src/llm/signals.py")
EVALUATORS = (
    "src/eval/__init__.py",
    "src/eval/heldout.py",
    "src/eval/mcp_faults.py",
    "scripts/freeze_record.py",
    "evaluation/m6",
)
# Offline evaluation code outside every frozen run's import path (a2-m9's RAGAS work).
EVAL_DIR = "src/eval"
# Modules a frozen run imports: the app and the frozen evaluators.
FROZEN_ENTRY_MODULES = ("src.api.app", "src.eval.heldout", "src.eval.mcp_faults")


def _git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _files(entries: tuple[str, ...]) -> list[Path]:
    found: list[Path] = []
    for entry in entries:
        path = ROOT / entry
        if path.is_dir():
            found += sorted(
                p for p in path.rglob("*") if p.is_file() and "__pycache__" not in p.parts
            )
        elif path.is_file():
            found.append(path)
    return found


def _hashes(entries: tuple[str, ...]) -> dict[str, str]:
    return {
        str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in _files(entries)
    }


def _excluded(application: dict[str, str], evaluators: dict[str, str]) -> list[str]:
    """`src/eval/` files that are in neither group (listed by name in the record)."""
    return sorted(
        name for name in application if name.startswith(EVAL_DIR + "/") and name not in evaluators
    )


def _loaded_excluded(excluded: list[str]) -> list[str]:
    """Excluded modules that importing the frozen entry modules loads (fresh process)."""
    names = [n.removesuffix(".py").replace("/", ".") for n in excluded if n.endswith(".py")]
    code = (
        "import importlib, sys\n"
        f"for name in {list(FROZEN_ENTRY_MODULES)!r}:\n"
        "    importlib.import_module(name)\n"
        f"print(' '.join(n for n in {names!r} if n in sys.modules))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return done.stdout.split()


def _tree_digest(hashes: dict[str, str]) -> str:
    joined = "\n".join(f"{name} {digest}" for name, digest in sorted(hashes.items()))
    return hashlib.sha256(joined.encode()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="Fresh evidence path to write.")
    parser.add_argument("--note", action="append", default=[], help="A note to record.")
    parser.add_argument(
        "--env-file",
        help="The run's .env file; only its non-secret settings are recorded (optional).",
    )
    args = parser.parse_args(argv)
    output = Path(args.output)
    if output.exists():
        raise SystemExit("Refusing to overwrite existing evidence; choose a fresh path.")
    if _git("status", "--porcelain", "--", "."):
        raise SystemExit("The tree is not clean; commit first, then freeze.")
    from src.config import Settings
    from src.eval.heldout import JUDGE_MODEL, JUDGE_PROMPT, JUDGE_PROVIDER, run_inputs

    env_file = Path(args.env_file) if args.env_file else None
    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]
    settings_source = (
        f"--env-file {env_file.name} (non-secret values only)"
        if env_file
        else "defaults and the process environment; no env file read"
    )

    evaluators = _hashes(EVALUATORS)
    every_source = _hashes(APPLICATION)
    excluded = _excluded(every_source, evaluators)
    loaded = _loaded_excluded(excluded)
    if loaded:
        raise SystemExit(f"A frozen run imports excluded evaluation code: {loaded}.")
    groups = {
        "application": {
            name: digest
            for name, digest in every_source.items()
            if not name.startswith(EVAL_DIR + "/")
        },
        "dependencies": _hashes(DEPENDENCIES),
        "prompts_and_rules": _hashes(PROMPTS_AND_RULES),
        "evaluators": evaluators,
    }
    record = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "kind": "freeze",
        "git_commit": _git("rev-parse", "HEAD"),
        "worktree_clean": True,
        "groups": {
            name: {"files": len(h), "tree_sha256": _tree_digest(h), "sha256": h}
            for name, h in groups.items()
        },
        "judge": {
            "provider": JUDGE_PROVIDER,
            "model": JUDGE_MODEL,
            "prompt_sha256": hashlib.sha256(JUDGE_PROMPT.encode()).hexdigest(),
        },
        "run_inputs": {**run_inputs(settings), "settings_source": settings_source},
        "excluded": {
            "files": excluded,
            "reason": "Offline evaluation code owned by session a2-m9, outside the import "
            "path of the app and of the frozen evaluators (checked in a fresh process); "
            "left out by the coordinator's decision of 2026-10-28T01:27:34Z.",
        },
        "notes": args.note,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary = {name: _tree_digest(h)[:12] for name, h in groups.items()}
    print(json.dumps({"git_commit": record["git_commit"], "groups": summary}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
