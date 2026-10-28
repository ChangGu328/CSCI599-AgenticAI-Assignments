"""ADR 0016: RAGAS usage analytics stay disabled wherever RAGAS runs.

ragas 0.4.3 posts usage events unless `RAGAS_DO_NOT_TRACK` is "true" when its
cached `do_not_track()` is first called. Both RAGAS entry points must set it
(without overriding an explicit user choice) before any RAGAS import.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# Modules that import RAGAS. The M9a CLI (src/eval/ragas_eval.py) imports RAGAS only
# through src/eval/judges.py, and sets the opt-out itself as well.
ENTRY_POINTS = ["scripts/compatibility.py", "src/eval/judges.py"]
IMPORTERS = [*ENTRY_POINTS, "src/eval/ragas_eval.py"]

PROBE = """
import importlib.util, os, sys
root, path = sys.argv[1], sys.argv[2]
sys.path.insert(0, root)
spec = importlib.util.spec_from_file_location("entry_point_under_test", path)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
import ragas._analytics as analytics
print(os.environ.get("RAGAS_DO_NOT_TRACK"), analytics.do_not_track())
"""


def is_opt_out(node: ast.stmt) -> bool:
    if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)):
        return False
    call = node.value
    return ast.unparse(call.func) == "os.environ.setdefault" and [
        ast.unparse(arg) for arg in call.args
    ] == ["'RAGAS_DO_NOT_TRACK'", "'true'"]


@pytest.mark.parametrize("path", ENTRY_POINTS)
def test_opt_out_is_set_before_every_ragas_import(path: str) -> None:
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    opt_out = [node.lineno for node in tree.body if is_opt_out(node)]
    assert opt_out, f"{path} lost the RAGAS analytics opt-out"
    ragas_imports = [
        node.lineno
        for node in ast.walk(tree)
        if (isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "ragas")
        or (
            isinstance(node, ast.Import)
            and any(alias.name.split(".")[0] == "ragas" for alias in node.names)
        )
    ]
    assert ragas_imports and min(opt_out) < min(ragas_imports)
    assert not any(
        isinstance(node, ast.Import | ast.ImportFrom)
        and node in tree.body
        and node.lineno in ragas_imports
        for node in tree.body
    ), "RAGAS must not be imported at module level before the opt-out runs"


@pytest.mark.parametrize("path", IMPORTERS)
@pytest.mark.parametrize(("preset", "expected"), [(None, "true True"), ("false", "false False")])
def test_import_disables_analytics_without_overriding_a_user_choice(
    path: str, preset: str | None, expected: str
) -> None:
    env = {key: value for key, value in os.environ.items() if key != "RAGAS_DO_NOT_TRACK"}
    if preset is not None:
        env["RAGAS_DO_NOT_TRACK"] = preset
    result = subprocess.run(
        [sys.executable, "-c", PROBE, str(ROOT), str(ROOT / path)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().splitlines()[-1] == expected
