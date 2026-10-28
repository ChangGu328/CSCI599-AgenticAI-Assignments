"""Write the held-out freeze record (TEST_PLAN Section 11 step 2, ADR 0042).

    uv run --frozen python scripts/freeze_record.py --output <fresh evidence path> \
        [--note "<text>"] ...

It hashes, at the current commit and on a clean tree only, every file that decides
what a held-out run does: the application sources (`main.py`, `src/`, `static/`), the
dependency files, the prompts and router rules (inside `src/`, listed apart), and the
evaluators with the judge prompt. Any later change to one of them makes the freeze
stale, so a held-out result applies only to the frozen hashes. No network call.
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
    "src/eval/heldout.py",
    "src/eval/mcp_faults.py",
    "scripts/freeze_record.py",
    "evaluation/m6",
)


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


def _tree_digest(hashes: dict[str, str]) -> str:
    joined = "\n".join(f"{name} {digest}" for name, digest in sorted(hashes.items()))
    return hashlib.sha256(joined.encode()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="Fresh evidence path to write.")
    parser.add_argument("--note", action="append", default=[], help="A note to record.")
    args = parser.parse_args(argv)
    output = Path(args.output)
    if output.exists():
        raise SystemExit("Refusing to overwrite existing evidence; choose a fresh path.")
    if _git("status", "--porcelain", "--", "."):
        raise SystemExit("The tree is not clean; commit first, then freeze.")
    from src.eval.heldout import JUDGE_PROMPT, JUDGE_PROVIDER

    groups = {
        "application": _hashes(APPLICATION),
        "dependencies": _hashes(DEPENDENCIES),
        "prompts_and_rules": _hashes(PROMPTS_AND_RULES),
        "evaluators": _hashes(EVALUATORS),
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
            "prompt_sha256": hashlib.sha256(JUDGE_PROMPT.encode()).hexdigest(),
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
