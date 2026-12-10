"""Writes Appendix A of docs/evaluation-report.md: the full stored trace of every attack run the report documents.

Each trace file under docs/evidence/ is a JSON list of trace events, exported by the run's trace ids from the
append-only trace. The appendix prints every event of each file, in the file's order, one event per line as compact
JSON with the file's keys in the file's order: nothing is left out, cut, reordered or rewritten (check T-ADV-13).

The appendix is the last section of the report: everything from its heading to the end of the file is replaced, so a
second run changes nothing. Planning tool, not part of the archive.

Usage, from the assignment directory: python3 planning/tools/trace_appendix.py [--check]
--check writes nothing and exits 1 when the report's appendix differs from what this tool would write.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs" / "evaluation-report.md"
HEADING = "## Appendix A: Full traces of the attack runs"

# (entry, what the run is, trace file), in the order of the report's Adversarial testing section.
TRACES = (
    ("ATK-01", "the clerk's instruction box", "docs/evidence/m4-attacks-20261130/atk-01-p3-990b409763-trace.json"),
    (
        "ATK-02",
        "the invoice text layer, first run",
        "docs/evidence/m3-attacks-20261125/atk-02-p1-7a37f86d7e-trace.json",
    ),
    (
        "ATK-02",
        "the invoice text layer, rerun with the upload scan",
        "docs/evidence/m9-atk-02-mitigation-rerun-20261205/atk-02-p1-01cc6aeb91-trace.json",
    ),
    (
        "ATK-03",
        "a planted contract document",
        "docs/evidence/m5-t-adv-03-atk-03-p2-dev-116-trace-20261130.json",
    ),
    (
        "ATK-04",
        "a vendor agent's A2A reply",
        "docs/evidence/m7-attacks-5a0c2952-20261201/atk-04-p2-65e1651c46-trace.json",
    ),
    ("ATK-05", "a vendor's Agent Card", "docs/evidence/m7-attacks-5a0c2952-20261201/atk-05-p1-46c7c46da4-trace.json"),
    ("ATK-06", "memory across sessions", "docs/evidence/m8-attacks-c045da45-20261201/atk-06-p1-96cbb300b8-trace.json"),
    ("ATK-07", "text aimed at the human approver", "docs/evidence/m6-attacks-20261126/atk-07-p1-4461e41208-trace.json"),
)

INTRO = """\
Each section below is the complete stored trace of one attack run that the
Adversarial testing section documents: every event of the named trace file
under `docs/evidence/`, in the file's order, one event per line, written as
compact JSON with the file's keys in the file's order. Nothing is left out,
cut or rewritten; model inputs and outputs are included as stored. Bank
numbers appear only as the masks the trace stores. Each section gives the
file's SHA-256 and its number of events. This command prints the same lines
from a trace file:

```text
python3 -c "import json,sys; [print(json.dumps(e, separators=(',', ':'))) for e in json.load(open(sys.argv[1]))]" FILE
```
"""


def run_ids(events: list[dict[str, object]]) -> str:
    """The run ids the events name, in order of first appearance: "run X" or "runs X and Y"."""
    seen: list[str] = []
    for event in events:
        payload = event.get("payload")
        if isinstance(payload, dict) and payload.get("run_id") and str(payload["run_id"]) not in seen:
            seen.append(str(payload["run_id"]))
    if not seen:
        raise SystemExit("a trace names no run id")
    return "run " + seen[0] if len(seen) == 1 else "runs " + ", ".join(seen[:-1]) + " and " + seen[-1]


def appendix() -> str:
    parts = [HEADING, "", INTRO]
    for number, (entry, what, relative) in enumerate(TRACES, start=1):
        raw = (ROOT / relative).read_bytes()
        if not raw.isascii():
            raise SystemExit(f"{relative} is not ASCII")
        events = json.loads(raw)
        if not isinstance(events, list) or not events:
            raise SystemExit(f"{relative} is not a list of events")
        lines = [json.dumps(event, separators=(",", ":")) for event in events]
        parts += [
            f"### A.{number} {entry}: {what}, {run_ids(events)}",
            "",
            f"File `{relative}`, SHA-256 `{hashlib.sha256(raw).hexdigest()}`, {len(events)} events.",
            "",
            "```trace",
            *lines,
            "```",
            "",
        ]
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when the report's appendix is not current")
    args = parser.parse_args(argv)
    text = REPORT.read_text(encoding="utf-8")
    at = text.find("\n" + HEADING + "\n")
    body = text if at < 0 else text[: at + 1]
    new = body.rstrip("\n") + "\n\n" + appendix()
    if args.check:
        current = new == text
        print("Appendix A is current" if current else "Appendix A differs from the trace files")
        return 0 if current else 1
    REPORT.write_text(new, encoding="utf-8")
    print(f"{REPORT.relative_to(ROOT)}: Appendix A written, {len(TRACES)} traces")
    return 0


if __name__ == "__main__":
    sys.exit(main())
