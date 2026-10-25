"""T-DOC-04: the routing document's tables match the router's rule table."""

from __future__ import annotations

from src.llm.docs_check import ROUTING_DOC, TABLES, marked_table, routing_doc_drift
from src.llm.rules import RULES, rule_table_rows


def test_routing_document_matches_the_code() -> None:
    assert routing_doc_drift() == []


def test_every_rule_is_documented() -> None:
    rows = marked_table(ROUTING_DOC.read_text(encoding="utf-8"), "routing-rules")
    documented = {row[0].strip("`") for row in rows}
    assert {rule.rule_id for rule in RULES} | {"fallback.next_healthy"} == documented


def test_drift_is_detected_when_a_rule_changes_in_the_document() -> None:
    text = ROUTING_DOC.read_text(encoding="utf-8")
    prefix = "| `summary.long_context` | Summary | Always (whole-document summaries) |"
    changed = text.replace(
        f"{prefix} long_context | Anthropic |", f"{prefix} fast | Google Gemini |"
    )
    assert changed != text
    problems = routing_doc_drift(changed)
    row = [r[0] for r in rule_table_rows()].index("`summary.long_context`") + 1
    assert len(problems) == 1 and f"routing-rules row {row}" in problems[0]


def test_drift_is_detected_when_a_threshold_or_price_changes() -> None:
    text = ROUTING_DOC.read_text(encoding="utf-8")
    assert routing_doc_drift(
        text.replace("| `LONG_CONTEXT_TOKENS` | 12,000 |", "| `LONG_CONTEXT_TOKENS` | 8,000 |")
    )
    assert routing_doc_drift(
        text.replace("| `gemini-3.8-flash` | $0.75 |", "| `gemini-3.8-flash` | $0.10 |")
    )


def test_missing_or_duplicated_markers_are_reported() -> None:
    text = ROUTING_DOC.read_text(encoding="utf-8")
    for name in TABLES:
        assert routing_doc_drift(text.replace(f"<!-- {name}:begin -->", ""))
    duplicated = text + "\n<!-- routing-rules:begin -->\n<!-- routing-rules:end -->\n"
    assert routing_doc_drift(duplicated)


def test_document_is_english_ascii() -> None:
    assert ROUTING_DOC.read_text(encoding="utf-8").isascii()
