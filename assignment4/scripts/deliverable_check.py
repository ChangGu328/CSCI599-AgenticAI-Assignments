#!/usr/bin/env python3
"""The check that the README map, the short report, the slide skeleton and the storyboard are current (T-GATE-72).

From the end of M6 these four exist and stay current at every merge (milestones.json, M6 exit line 6; ADR 0081).
Standard library only; the script reads files and never imports or runs them, apart from scripts/verify_map.py.

- Map: scripts/verify_map.py reports 0 problems for README.md, and the map has one "Advanced Feature N" row per
  feature whose milestone is complete in planning/STATUS.md (generated from the ledger) and no other row of that
  category. A feature row names its feature by the milestone title of planning/milestones.json (M4 to M8).
- Report: docs/evaluation-report.md holds a results table whose rows give a result, a sample size ("n = N") and a
  date (YYYY-MM-DD).
- Slides: docs/slides/outline.md holds 10 or more slides ("## Slide N: <title>") whose titles start with one of the
  handout's five topics, and every topic has at least one.
- Storyboard: docs/storyboard.md holds, for each feature of the claim list, a table row with a time span
  ("m:ss to m:ss") that names the feature.

The report is JSON on standard output (or --report FILE, a new file): every criterion with its details and passed.

Usage: python3 scripts/deliverable_check.py [--report FILE]
Exit status: 0 when every criterion passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import verify_map

ASSIGNMENT = Path(__file__).resolve().parent.parent
FEATURE_MILESTONES = ("M4", "M5", "M6", "M7", "M8")
TOPICS = (
    "Architecture and design decisions",
    "Agent capabilities and limitations",
    "Safety considerations and guardrails",
    "Evaluation results and metrics",
    "Future improvements",
)
_SLIDE = re.compile(r"^## Slide (\d+): (.+)$", re.MULTILINE)
_SPAN = re.compile(r"\b\d{1,2}:\d{2} to \d{1,2}:\d{2}\b")
_SAMPLE = re.compile(r"\bn = \d+\b")
_DATE = re.compile(r"\b20\d\d-\d\d-\d\d\b")


def milestone_titles(root: Path) -> dict[str, str]:
    data = json.loads((root / "planning" / "milestones.json").read_text(encoding="utf-8"))
    items = data["milestones"] if isinstance(data, dict) else data
    return {item["id"]: item["title"] for item in items if item["id"] in FEATURE_MILESTONES}


def completed(root: Path) -> set[str]:
    """The feature milestones that planning/STATUS.md shows as complete."""
    done = set()
    for line in (root / "planning" / "STATUS.md").read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and cells[0] in FEATURE_MILESTONES and cells[2] == "complete":
            done.add(cells[0])
    return done


def map_rows(readme: Path) -> list[list[str]]:
    text = readme.read_text(encoding="utf-8")
    start = text.find("## Capability-to-Code Map")
    rows = []
    for line in text[start:].splitlines()[1:]:
        if line.startswith("## "):
            break
        if line.startswith("|") and not set(line) <= set("|-: "):
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    return rows[1:]


def check(root: Path = ASSIGNMENT) -> dict[str, Any]:
    criteria = []
    readme = root / "README.md"
    problems = verify_map.verify(readme)
    criteria.append(
        {"name": "the map verifier reports 0 problems", "passed": not problems, "problems": [str(p) for p in problems]}
    )
    titles = milestone_titles(root)
    done = completed(root)
    feature_rows = [row for row in map_rows(readme) if row and row[0].startswith("Advanced Feature")]
    named = {}
    for row in feature_rows:
        hits = [mid for mid, title in titles.items() if title.lower() in row[1].lower()]
        named[row[0]] = hits
    claimed = sorted(mid for hits in named.values() for mid in hits)
    criteria.append(
        {
            "name": "one feature row per feature whose milestone is complete, and no other",
            "passed": claimed == sorted(done) and all(len(hits) == 1 for hits in named.values()),
            "complete_feature_milestones": sorted(done),
            "feature_rows": named,
        }
    )
    report = root / "docs" / "evaluation-report.md"
    text = report.read_text(encoding="utf-8") if report.is_file() else ""
    result_rows = [
        line for line in text.splitlines() if line.startswith("|") and _SAMPLE.search(line) and _DATE.search(line)
    ]
    criteria.append(
        {
            "name": "the report source gives results with sample size and date",
            "passed": bool(result_rows),
            "result_rows": len(result_rows),
        }
    )
    slides_file = root / "docs" / "slides" / "outline.md"
    slides = _SLIDE.findall(slides_file.read_text(encoding="utf-8")) if slides_file.is_file() else []
    topic_slides = [(number, title) for number, title in slides if any(title.startswith(topic) for topic in TOPICS)]
    covered = sorted({topic for _, title in topic_slides for topic in TOPICS if title.startswith(topic)})
    criteria.append(
        {
            "name": "a slide skeleton of 10 or more slides titled with the five topics",
            "passed": len(topic_slides) >= 10 and len(covered) == len(TOPICS),
            "topic_slides": len(topic_slides),
            "topics_covered": covered,
        }
    )
    story = root / "docs" / "storyboard.md"
    lines = story.read_text(encoding="utf-8").splitlines() if story.is_file() else []
    timed = {
        mid: any(line.startswith("|") and _SPAN.search(line) and title.lower() in line.lower() for line in lines)
        for mid, title in titles.items()
    }
    criteria.append(
        {
            "name": "a storyboard with a timed segment per claimed feature",
            "passed": all(timed.values()),
            "timed": timed,
        }
    )
    return {
        "schema": "a4-exit-check/1",
        "check_id": "T-GATE-72",
        "criteria": criteria,
        "passed": all(c["passed"] for c in criteria),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 scripts/deliverable_check.py", description=__doc__.splitlines()[0])
    parser.add_argument("--report", type=Path, help="write the JSON report to this new file")
    arguments = parser.parse_args(argv)
    found = check()
    body = json.dumps(found, indent=1, sort_keys=True, ensure_ascii=True) + "\n"
    if arguments.report is not None:
        with arguments.report.open("x", encoding="ascii") as handle:
            handle.write(body)
    else:
        sys.stdout.write(body)
    return 0 if found["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
