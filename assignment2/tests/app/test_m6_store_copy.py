"""The read-only index copy fails cleanly (final-review R8 and R10, ADR 0040 P7).

The copy failures here are real: a child process copies a read-only sample index
under a small RLIMIT_FSIZE (the write fails with EFBIG), or with TMPDIR pointing at a
missing directory (with `tempfile.tempdir` pinned to it, so no other temp dir is
tried). No test double stands in for the file system.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_api_audit_fixes import _make_read_only, _make_writable
from test_rag_doubles import build_sample_index

from src.config import ASSIGNMENT_ROOT

CHILD = r"""
import json, os, resource, sys, tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from src.rag import store
limit = int(sys.argv[3])
# A temp dir that does not exist and no fallback: no temp dir is usable (R10).
tempfile.tempdir = os.environ["TMPDIR"]
if limit:
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
index = Path(sys.argv[2])
errors = []
for _ in range(2):
    try:
        store.open_collection(index)
        errors.append(None)
    except Exception as error:
        errors.append([type(error).__name__, str(error)])
base = Path(tempfile.gettempdir())
left = sorted(p.name for p in base.glob("a2-index-*")) if base.is_dir() else []
print(json.dumps({"errors": errors, "left": left}))
"""


def run_child(index: Path, tmpdir: Path, limit: int) -> dict[str, object]:
    env = {**os.environ, "TMPDIR": str(tmpdir)}
    done = subprocess.run(
        [sys.executable, "-c", CHILD, str(ASSIGNMENT_ROOT), str(index), str(limit)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    result: dict[str, object] = json.loads(done.stdout.strip().splitlines()[-1])
    return result


@pytest.fixture
def read_only_index(tmp_path: Path):  # type: ignore[no-untyped-def]
    index = tmp_path / "index"
    build_sample_index(index)
    _make_read_only(index)
    try:
        yield index
    finally:
        _make_writable(index)


def test_a_copy_that_fails_midway_leaves_nothing_behind_and_names_the_errno(
    read_only_index: Path, tmp_path: Path
) -> None:
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    result = run_child(read_only_index, tmpdir, limit=64 * 1024)
    errors = result["errors"]
    assert isinstance(errors, list) and len(errors) == 2
    for error in errors:
        assert error is not None and error[0] == "IndexUnavailable"
        assert "EFBIG" in error[1]  # the real cause, not a generic 'Error'
    assert errors[0] == errors[1]  # remembered, not retried
    assert result["left"] == []  # R8: the read-only partial copy was removed
    assert list(tmpdir.iterdir()) == []


def test_a_missing_temp_dir_is_reported_as_index_unavailable(
    read_only_index: Path, tmp_path: Path
) -> None:
    result = run_child(read_only_index, tmp_path / "no-such-dir", limit=0)
    errors = result["errors"]
    assert isinstance(errors, list)
    for error in errors:
        assert error is not None and error[0] == "IndexUnavailable"  # R10: not a raw OSError
        assert "ENOENT" in error[1] and "read-only" in error[1]


def test_a_successful_copy_still_opens_the_read_only_index(
    read_only_index: Path, tmp_path: Path
) -> None:
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    result = run_child(read_only_index, tmpdir, limit=0)
    assert result["errors"] == [None, None]
    # The copy is in use until exit, then removed by the atexit hook.
    assert [p for p in tmpdir.iterdir() if p.name.startswith("a2-index-")] == []
