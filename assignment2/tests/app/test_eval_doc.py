"""`docs/evaluation.md` must match the recorded M9a run (T-EVAL-01, T-EVAL-05).

When the document carries a rendered results block, the block must equal
`src.eval.render` applied to the report it names, so a published number cannot
drift from the evidence. Before the scored run the document must say the numbers
are pending, never show invented ones. The rendering itself is checked on a report
produced offline with labeled doubles.
"""

from __future__ import annotations

import json
from pathlib import Path

from eval_doubles import (
    FixedScorer,
    corpus_scenario,
    eval_settings,
    frozen_set,
    graph_runtime,
    question,
)
from test_eval_graph_path import ALL_GOOD, args_for

from src.eval import ragas_eval
from src.eval.render import BEGIN_MARKER, END_MARKER, render, rendered_block

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "evaluation.md"


def test_document_matches_its_report_or_says_pending() -> None:
    document = DOC.read_text(encoding="utf-8")
    assert document.isascii()
    found = rendered_block(document)
    if found is None:
        assert "Pending the one approved scored run" in document
        assert "Pending M9b" in document
        return
    report_path, block = found
    report = json.loads((ROOT / report_path).read_text(encoding="utf-8"))
    assert block == render(report, report_path)


def test_render_shows_every_metric_configuration_and_rule(tmp_path: Path) -> None:
    set_path, record = frozen_set(tmp_path, [question("R01"), question("R02", "summary")])
    report, _ = ragas_eval.online(
        args_for(set_path, record, tmp_path),
        runtime=graph_runtime(tmp_path, corpus_scenario()),
        judges=[FixedScorer("anthropic", ALL_GOOD), FixedScorer("openai", ALL_GOOD)],
        settings=eval_settings(),
    )
    report = json.loads(json.dumps(report))
    text = render(report, "planning/evidence/example.json")
    assert text.startswith(BEGIN_MARKER) and text.rstrip().endswith(END_MARKER)
    for label in ("faithfulness", "answer relevance", "context precision", "context recall"):
        assert label in text
    for configuration in ("routed", "forced-openai", "forced-anthropic", "forced-google"):
        assert f"`{configuration}`" in text
    assert "Cross-provider (headline)" in text and "OpenAI judge (self-judged 2)" in text
    assert "`research.long_context`" in text  # rules that never fired are named
    found = rendered_block("intro\n\n" + text + "\nafter\n")
    assert found == ("planning/evidence/example.json", text)


def test_live_block_matches_its_evidence() -> None:
    """The M9b block equals `src.eval.live_render` applied to the files it names."""
    from src.eval import live_render

    document = DOC.read_text(encoding="utf-8")
    found = live_render.rendered_block(document)
    assert found is not None, "docs/evaluation.md has no M9b live block"
    live_path, records_path, block = found
    live = json.loads((ROOT / live_path).read_text(encoding="utf-8"))
    records = json.loads((ROOT / records_path).read_text(encoding="utf-8"))
    assert block == live_render.render(live, live_path, records, records_path)
    assert "Pending M9b" not in document
