"""T-DOC-04: compare the tables in `docs/sections/llm-routing.md` with the code.

Each table in the document sits between `<!-- name:begin -->` and
`<!-- name:end -->` markers. The check parses the cells and compares them with the
rows rendered from the rule table, tiers, thresholds, and prices, so the document
can never describe a routing rule the code does not apply.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Final

from src.config import ASSIGNMENT_ROOT, Provider
from src.llm.pricing import price_table_rows
from src.llm.router import DEFAULT_MODELS
from src.llm.rules import rule_table_rows, threshold_rows, tier_table_rows

ROUTING_DOC: Final[Path] = ASSIGNMENT_ROOT / "docs" / "sections" / "llm-routing.md"
TABLES: Final = ("routing-tiers", "routing-rules", "routing-thresholds", "routing-prices")


def expected_tables(
    models: Mapping[Provider, str] = DEFAULT_MODELS,
) -> dict[str, list[tuple[str, ...]]]:
    return {
        "routing-tiers": tier_table_rows(models),
        "routing-rules": rule_table_rows(),
        "routing-thresholds": threshold_rows(),
        "routing-prices": price_table_rows(),
    }


def marked_table(text: str, name: str) -> list[tuple[str, ...]]:
    """Parse the body rows of the Markdown table between a pair of markers."""
    begin, end = f"<!-- {name}:begin -->", f"<!-- {name}:end -->"
    if text.count(begin) != 1 or text.count(end) != 1:
        raise ValueError(f"Expected exactly one {name} block in the routing document.")
    block = text.split(begin, 1)[1].split(end, 1)[0]
    lines = [line.strip() for line in block.splitlines() if line.strip().startswith("|")]
    if len(lines) < 2:
        raise ValueError(f"The {name} block has no table.")
    rows = []
    for line in lines[2:]:  # skip the header and the separator
        rows.append(tuple(cell.strip() for cell in line.strip("|").split("|")))
    return rows


def routing_doc_drift(text: str | None = None) -> list[str]:
    """Return human-readable differences; an empty list means the document matches."""
    content = ROUTING_DOC.read_text(encoding="utf-8") if text is None else text
    problems = []
    for name, expected in expected_tables().items():
        try:
            documented = marked_table(content, name)
        except ValueError as error:
            problems.append(str(error))
            continue
        for index in range(max(len(documented), len(expected))):
            have = documented[index] if index < len(documented) else None
            want = expected[index] if index < len(expected) else None
            if have != want:
                problems.append(f"{name} row {index + 1}: document {have!r}, code {want!r}")
    return problems


def render_table(header: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    """Render rows as a Markdown table (used to refresh the document by hand)."""
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return "\n".join(lines)
