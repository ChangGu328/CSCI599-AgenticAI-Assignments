"""Writes the fixed schema files and the record of the node list and schema digests (check T-GATE-12).

Run `python3 scripts/fixed_schemas.py` from the assignment directory, in the locked environment,
after a recorded decision to change the state schema, the trace event schema or the node list; the
test tests/test_app_graph.py compares the committed files with what this script generates, so an
unrecorded change fails. It lives outside src/ so that the services contain no file write.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from desk.graph import FIXED_FILE, NODE_NAMES  # noqa: E402
from desk.state import STEP_KINDS, case_state_json_schema  # noqa: E402
from servicekit.trace_schema import trace_event_json_schema  # noqa: E402

STATE_SCHEMA = SRC / "desk" / "schemas" / "case_state.schema.json"
TRACE_SCHEMA = SRC / "servicekit" / "schemas" / "trace_event.schema.json"


def generated() -> dict[Path, str]:
    """Each fixed file's path and the text it must hold."""
    files = {STATE_SCHEMA: case_state_json_schema(), TRACE_SCHEMA: trace_event_json_schema()}
    record: dict[str, Any] = {
        "schema": "a4-fixed-graph/1",
        "milestone": "M3",
        "nodes": list(NODE_NAMES),
        "step_kinds": list(STEP_KINDS),
        "schemas": [
            {"path": path.relative_to(SRC).as_posix(), "sha256": hashlib.sha256(text.encode()).hexdigest()}
            for path, text in files.items()
        ],
    }
    files[FIXED_FILE] = json.dumps(record, indent=2, ensure_ascii=True) + "\n"
    return files


def main() -> None:
    for path, text in generated().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"wrote {path.relative_to(SRC).as_posix()}")


if __name__ == "__main__":
    main()
