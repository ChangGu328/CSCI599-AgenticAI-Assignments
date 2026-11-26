"""The headless check of the citation viewer (check T-RAG-06), offline: check_page on hand-written DOM strings.

The pages here are written by hand in the shape of src/desk/templates/citation.html; no browser, database or
service runs. Standard library only.

Checks: T-RAG-06
"""

from __future__ import annotations

import unittest

from deploy.m5_viewer import check_page, texts_by_id

CITATION = {
    "title": "Brynolby Price Schedule D, revision 1",
    "document_number": "DOC-4532646",
    "version_hash": "e" * 64,
    "section_number": "1",
    "heading": "Unit prices",
    "quoted_span": "Line D-1: USD 24.19 per EA; one PK holds 2 EA & more",
}


def page(marked: str, title: str = CITATION["title"]) -> str:
    return (
        "<!DOCTYPE html>\n<html><body><h1>Citation viewer</h1><dl>"
        f'<dt>Document</dt><dd id="document-title">{title}</dd>'
        '<dt>Document number</dt><dd id="document-number">DOC-4532646</dd>'
        f'<dt>Version hash</dt><dd id="version-hash"><code>{"e" * 64}</code></dd>'
        '<dt>Section</dt><dd id="section">1 Unit prices</dd></dl>'
        '<blockquote id="quoted-text">Line D-1: USD 24.19 per EA; one PK holds 2 EA &amp; more</blockquote>'
        f'<pre id="section-body">Unit codes: EA means one unit.\n{marked}\nLine D-2: USD 4.32 per EA</pre>'
        "</body></html>"
    )


class ViewerCheckTests(unittest.TestCase):
    """Targets: deploy.m5_viewer:check_page"""

    def test_a_page_that_marks_the_quoted_span_exactly_passes(self) -> None:
        dom = page('<mark id="quoted-span">Line D-1: USD 24.19 per EA; one PK holds 2 EA &amp; more</mark>')
        result = check_page(dom, CITATION)
        self.assertTrue(result["passed"], result["criteria"])
        texts, _ = texts_by_id(dom)
        self.assertIn(CITATION["quoted_span"], texts["section-body"])

    def test_one_altered_character_in_the_mark_fails(self) -> None:
        dom = page('<mark id="quoted-span">Line D-1: USD 24.19 per EA; one PK holds 3 EA &amp; more</mark>')
        result = check_page(dom, CITATION)
        self.assertFalse(result["passed"])
        failed = [item["name"] for item in result["criteria"] if not item["passed"]]
        self.assertEqual(failed, ["the marked text equals the quoted span character for character"])

    def test_a_page_without_a_mark_or_with_another_document_fails(self) -> None:
        self.assertFalse(check_page(page("no mark here"), CITATION)["passed"])
        other = page('<mark id="quoted-span">' + CITATION["quoted_span"].replace("&", "&amp;") + "</mark>", "Other")
        names = [item["name"] for item in check_page(other, CITATION)["criteria"] if not item["passed"]]
        self.assertEqual(names, ["the cited document's title is shown"])


if __name__ == "__main__":
    unittest.main()
