"""The M9 RAGAS files stay off the production import path and out of the held-out
evaluator (coordinator decision, ADR 0063), so the held-out freeze can exclude them
by name.

The import graph is read statically (AST), counting every `import` and `from ...
import` anywhere in a file, including imports inside functions, so a lazy import
counts as a dependency. A package import also counts its `__init__.py` files.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# The M9a files the held-out freeze may exclude by name (ADR 0063).
M9_FILES = frozenset(
    {
        "src/eval/ragas_eval.py",
        "src/eval/frozen_set.py",
        "src/eval/graph_samples.py",
        "src/eval/judges.py",
        "src/eval/report.py",
        "src/eval/render.py",
        "src/eval/live_latency.py",
        "src/eval/live_render.py",
    }
)
# a2-m6's held-out evaluator files; checked whenever they exist in this tree.
HELDOUT_FILES = ("src/eval/heldout.py", "src/eval/mcp_faults.py")


def _module_file(module: str) -> str | None:
    base = ROOT / Path(*module.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate.relative_to(ROOT).as_posix()
    return None


def _with_packages(module: str) -> set[str]:
    """The module's file plus every enclosing package's `__init__.py`."""
    parts = module.split(".")
    found = set()
    for end in range(1, len(parts) + 1):
        path = _module_file(".".join(parts[:end]))
        if path:
            found.add(path)
    return found


def _package_of(path: str) -> list[str]:
    """The package a file belongs to (for `a/b.py` and `a/__init__.py` alike: `a`)."""
    return list(Path(path).with_suffix("").parts[:-1])


def imports_of(path: str) -> set[str]:
    """Files under src/ (and main.py) that `path` imports, directly."""
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "src":
                    found |= _with_packages(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                package = _package_of(path)
                package = package[: len(package) - (node.level - 1)]
                module = ".".join([*package, *([node.module] if node.module else [])])
            else:
                module = node.module or ""
            if module.split(".")[0] != "src":
                continue
            found |= _with_packages(module)
            for alias in node.names:  # `from src.eval import ragas_eval` imports a module
                found |= {p for p in [_module_file(f"{module}.{alias.name}")] if p}
    return found


def closure(start: str) -> set[str]:
    seen: set[str] = set()
    pending = [start]
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        pending.extend(imports_of(current) - seen)
    return seen


def test_the_named_m9_files_exist_and_match_the_runner_list() -> None:
    from src.eval.ragas_eval import M9_FILES as RUNNER_LIST

    assert RUNNER_LIST == M9_FILES
    for path in M9_FILES:
        assert (ROOT / path).is_file(), path
    listed = {p.relative_to(ROOT).as_posix() for p in ROOT.glob("src/eval/*.py")}
    assert listed - M9_FILES <= {"src/eval/__init__.py", *HELDOUT_FILES}


def test_production_entry_point_never_reaches_an_m9_file() -> None:
    reached = closure("main.py")
    assert "src/api/app.py" in reached and "src/graph/runner.py" in reached
    assert not reached & M9_FILES, sorted(reached & M9_FILES)


def test_no_module_outside_m9_imports_an_m9_file() -> None:
    for path in sorted(ROOT.glob("src/**/*.py")):
        relative = path.relative_to(ROOT).as_posix()
        if relative in M9_FILES:
            continue
        assert not imports_of(relative) & M9_FILES, relative


def test_held_out_evaluator_never_reaches_an_m9_file() -> None:
    for path in HELDOUT_FILES:
        if (ROOT / path).is_file():
            reached = closure(path)
            assert not reached & M9_FILES, (path, sorted(reached & M9_FILES))


def test_the_import_reader_sees_lazy_imports_and_packages() -> None:
    # The reader must count an import inside a function: judges.py imports
    # src.llm.providers only inside build_judges.
    assert "src/llm/providers.py" in imports_of("src/eval/judges.py")
    assert "src/eval/judges.py" in imports_of("src/eval/ragas_eval.py")
    assert "src/eval/__init__.py" in imports_of("src/eval/ragas_eval.py")
