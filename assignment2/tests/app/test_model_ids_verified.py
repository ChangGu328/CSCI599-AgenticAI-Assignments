"""T-ROUTE-06: configured model IDs must match the latest live verification record.

Changing a default model ID therefore requires a fresh online probe
(scripts/compatibility.py --online) whose evidence confirms the new ID.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.config import DEFAULT_ANTHROPIC_MODEL, DEFAULT_GEMINI_MODEL, DEFAULT_OPENAI_MODEL

EVIDENCE = Path(__file__).resolve().parents[2] / "planning" / "evidence"


def latest_verified_catalog() -> dict[str, Any]:
    reports = []
    for path in EVIDENCE.glob("*online-probes*.json"):
        report = json.loads(path.read_text(encoding="utf-8"))
        for result in report.get("results", []):
            if result["name"] == "model_catalog" and result["status"] == "passed":
                reports.append((report["captured_at_utc"], result["details"]))
    assert reports, "No passed live model_catalog probe is recorded."
    return max(reports, key=lambda item: str(item[0]))[1]


def test_default_model_ids_match_the_latest_live_verification() -> None:
    catalog = latest_verified_catalog()
    assert catalog["openai"]["id"] == DEFAULT_OPENAI_MODEL
    assert catalog["anthropic"]["id"] == DEFAULT_ANTHROPIC_MODEL
    assert catalog["google"]["name"] == f"models/{DEFAULT_GEMINI_MODEL}"
