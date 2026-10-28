"""The M2 citation patterns are linear on hostile input (M4 input, ADR 0040 P9).

Each pattern runs in a child process with a hard time limit, so a pattern that
backtracks badly fails the test instead of hanging it. The same text took 3 s to
more than 10 s at d528e58.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from src.config import ASSIGNMENT_ROOT
from src.rag.citations import CitationStreamFilter, check_citations

CHILD = r"""
import sys, time
sys.path.insert(0, sys.argv[1])
from src.rag import citations as c
name, size = sys.argv[2], int(sys.argv[3])
if name == "partial":
    text = "[S1" + ", " * size + "x"
    started = time.perf_counter(); c._PARTIAL.fullmatch(text)
elif name == "group":
    text = "[S1" + " ,  S 2" * size + "x"
    started = time.perf_counter(); c._GROUP.search(text)
else:
    text = " " * size + "[S1" + ", 2" * 300
    started = time.perf_counter(); c._SPACE_GROUP.search(text)
print(time.perf_counter() - started)
"""


@pytest.mark.parametrize(
    ("name", "size"), [("partial", 24), ("partial", 2000), ("group", 2000), ("space", 3000)]
)
def test_hostile_marker_text_is_matched_in_linear_time(name: str, size: int) -> None:
    done = subprocess.run(
        [sys.executable, "-c", CHILD, str(ASSIGNMENT_ROOT), name, str(size)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-500:]
    assert float(done.stdout.strip()) < 0.5


def test_marker_rules_are_unchanged() -> None:
    from test_rag_citations import sources as make_sources

    sources = make_sources(3)
    checked = check_citations("Use snake_case [S1, S3] and not [S9].  [S 2 ; 3]", sources)
    # The reference outputs of the d528e58 patterns (checked on that code).
    assert checked.answer == "Use snake_case [S1][S3] and not.  [S2][S3]"
    assert checked.invalid_markers == ["S9"]
    stream = CitationStreamFilter(3)
    out = "".join(stream.feed(piece) for piece in ["See [S", "1, S", "2] and [S9", "] end"])
    out += stream.flush()
    assert out == "See [S1][S2] and  end"
