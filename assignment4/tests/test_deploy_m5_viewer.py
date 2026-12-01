"""The headless check of the citation viewer (check T-RAG-06), offline: check_page on hand-written DOM strings and
hand-written browser facts, and the reports of a check that opened nothing.

The pages here are written by hand in the shape of src/desk/templates/citation.html; no browser, database or
service runs. Standard library only.

Checks: T-RAG-06
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from deploy import m5_viewer
from deploy.m5_viewer import check_page, field_problems, kept_criterion, texts_by_id, visibility_problems

SPAN = "Line D-1: USD 24.19 per EA; one PK holds 2 EA & more"
CITATION: dict[str, Any] = {
    "citation_id": "5f6f2a52-3f1c-4d0a-9c64-7d7e4fd1a001",
    "case_id": "5f6f2a52-3f1c-4d0a-9c64-7d7e4fd1a002",
    "title": "Brynolby Price Schedule D, revision 1",
    "document_number": "DOC-4532646",
    "version_hash": "e" * 64,
    "section_number": "1",
    "heading": "Unit prices",
    "quoted_span": SPAN,
    "body": f"Unit codes: EA means one unit.\n{SPAN}\nLine D-2: USD 4.32 per EA",
    "verified": True,
    "in_final_decision": True,
    "decisions": 1,
    "plan_versions": 1,
}
FIELD: dict[str, Any] = {
    "elements": 1,
    "tag": "dd",
    "text": "x",
    "shown": True,
    "display": "block",
    "visibility": "visible",
    "opacity": 1,
    "width": 1112,
    "height": 18,
    "hit": True,
    "color": "rgb(29, 29, 31)",
    "background": "rgba(0, 0, 0, 0)",
    "around": "rgb(250, 250, 250)",
}
RENDERED: dict[str, Any] = {
    "elements": 1,
    "tag": "mark",
    "inside_section_body": True,
    "text": SPAN,
    "shown": True,
    "display": "inline",
    "visibility": "visible",
    "width": 320.5,
    "height": 15,
    "hit": True,
    "color": "rgb(0, 0, 0)",
    "background": "rgb(255, 255, 0)",
    "around": "rgb(250, 250, 250)",
    "opacity": 1,
    "fields": dict.fromkeys(m5_viewer.FIELDS, FIELD),
}
MARK = f'<mark id="quoted-span">{SPAN.replace("&", "&amp;")}</mark>'
MARKED = "the marked text equals the quoted span character for character"
ELEMENT = "the marked element is a mark element inside the section text"
SHOWN = "the browser shows the marked element with a background of its own"
FIELDS_SHOWN = "the browser shows the document, the number, the version hash and the section"


def page(marked: str, title: str = CITATION["title"], hash_note: str = "", before: str = "") -> str:
    return (
        "<!DOCTYPE html>\n<html><head><meta charset='utf-8'></head><body><h1>Citation viewer</h1><dl>"
        f'<dt>Document</dt><dd id="document-title">{title}</dd>'
        '<dt>Document number</dt><dd id="document-number">DOC-4532646</dd>'
        f'<dt>Version hash</dt><dd id="version-hash"><code>{"e" * 64}</code>{hash_note}</dd>'
        '<dt>Section</dt><dd id="section">1 Unit prices</dd></dl>'
        f'<blockquote id="quoted-text">{SPAN.replace("&", "&amp;")}</blockquote>{before}'
        f'<pre id="section-body">Unit codes: EA means one unit.\n{marked}\nLine D-2: USD 4.32 per EA</pre>'
        "</body></html>"
    )


def failed(
    dom: str,
    citation: dict[str, Any] | None = None,
    status: int | None = 200,
    rendered: dict[str, Any] | None = None,
) -> list[str]:
    result = check_page(dom, citation or CITATION, status, RENDERED if rendered is None else rendered)
    names = [item["name"] for item in result["criteria"] if not item["passed"]]
    for item in result["criteria"]:
        assert set(item) == {"name", "expected", "observed", "passed", "problems"}
        assert item["passed"] is (not item["problems"])
    assert result["passed"] is (not names)
    return names


class ViewerCheckTests(unittest.TestCase):
    """Targets: deploy.m5_viewer:check_page, deploy.m5_viewer:visibility_problems, deploy.m5_viewer:field_problems"""

    def test_a_page_that_marks_the_quoted_span_exactly_passes(self) -> None:
        self.assertEqual(failed(page(MARK)), [])
        texts, counts = texts_by_id(page(MARK))
        self.assertEqual(texts["section-body"], CITATION["body"])
        self.assertEqual(counts["quoted-span"], 1)

    def test_one_altered_character_in_the_mark_fails(self) -> None:
        altered = MARK.replace("2 EA", "3 EA")
        self.assertEqual(failed(page(altered)), ["the section text is the stored body", MARKED])
        self.assertEqual(failed(page(MARK), rendered={**RENDERED, "text": SPAN.replace("2 EA", "3 EA")}), [MARKED])

    def test_a_page_without_a_mark_or_with_another_document_fails(self) -> None:
        names = failed(page(SPAN.replace("&", "&amp;")), rendered={"elements": 0, "fields": RENDERED["fields"]})
        self.assertEqual(names, ["exactly one element is marked as the quoted span", ELEMENT, SHOWN, MARKED])
        self.assertEqual(failed(page(MARK, title="Other")), ["the cited document's title is shown"])
        noted = page(MARK, hash_note=" <strong>differs from the stored document</strong>")
        self.assertEqual(failed(noted), ["the citation's version hash is shown"])

    def test_an_element_that_is_no_mark_or_lies_outside_the_section_text_fails(self) -> None:
        plain = MARK.replace("<mark", "<span").replace("</mark>", "</span>")
        self.assertEqual(failed(page(plain)), [ELEMENT])
        self.assertEqual(failed(page(MARK), rendered={**RENDERED, "tag": "span"}), [ELEMENT])
        outside = page(SPAN.replace("&", "&amp;"), before=MARK)
        self.assertEqual(failed(outside), [ELEMENT])
        self.assertEqual(failed(page(MARK), rendered={**RENDERED, "inside_section_body": False}), [ELEMENT])
        twice = page(MARK, before=MARK)
        self.assertIn("exactly one element is marked as the quoted span", failed(twice))

    def test_an_element_the_browser_does_not_show_or_highlight_fails(self) -> None:
        self.assertEqual(visibility_problems(RENDERED), [])
        for change in (
            {"elements": 0},
            {"elements": 2},
            {"shown": False},
            {"display": "none"},
            {"visibility": "hidden"},
            {"width": 0},
            {"height": None},
            {"hit": False},
            {"background": "rgba(0, 0, 0, 0)"},
            {"width": 0.4},
            {"height": 2},
            {"opacity": 0.1},
            {"opacity": None},
            {"background": RENDERED["around"]},
            {"around": RENDERED["background"]},
            {"around": None},
            {"background": "rgba(255, 255, 0, 0)"},
            {"background": "rgba(255, 255, 0, 0.05)"},
            {"background": "rgb(255, 255, 255)"},
            {"background": "color(srgb 1 1 0)"},
            {"color": RENDERED["background"]},
            {"color": "rgba(0, 0, 0, 0)"},
            {"color": "rgb(255, 250, 10)"},
        ):
            with self.subTest(change=change):
                self.assertEqual(failed(page(MARK), rendered={**RENDERED, **change}), [SHOWN])
        self.assertEqual(failed(page(MARK), rendered={}), [FIELDS_SHOWN, ELEMENT, SHOWN, MARKED])

    def test_a_field_the_browser_does_not_show_fails(self) -> None:
        self.assertEqual(field_problems(RENDERED), [])
        fields: dict[str, Any] = RENDERED["fields"]
        for name in m5_viewer.FIELDS:
            for change in ({"shown": False}, {"hit": False}, {"height": 0}, {"color": "rgb(250, 250, 250)"}):
                with self.subTest(name=name, change=change):
                    changed = {**RENDERED, "fields": {**fields, name: {**FIELD, **change}}}
                    self.assertEqual(failed(page(MARK), rendered=changed), [FIELDS_SHOWN])
            missing = {other: facts for other, facts in fields.items() if other != name}
            self.assertEqual(failed(page(MARK), rendered={**RENDERED, "fields": missing}), [FIELDS_SHOWN])
        self.assertEqual(failed(page(MARK), rendered={**RENDERED, "fields": None}), [FIELDS_SHOWN])

    def test_a_case_with_requests_of_two_plan_versions_fails(self) -> None:
        for value in (0, 2, None):
            names = failed(page(MARK), {**CITATION, "plan_versions": value})
            self.assertEqual(names, ["the case's requests are of one plan version, the decided one"])

    def test_the_http_status_the_verdict_and_the_stored_decision_are_criteria(self) -> None:
        for status in (None, 302, 404, 500):
            self.assertEqual(failed(page(MARK), status=status), ["the page answered HTTP 200"])
        for value in (False, None, "true"):
            citation = {**CITATION, "verified": value}
            self.assertEqual(failed(page(MARK), citation), ["the stored citation is verified"])
        for change in ({"decisions": 0}, {"decisions": None}, {"in_final_decision": False}):
            names = failed(page(MARK), {**CITATION, **change})
            self.assertEqual(names, ["the case has a stored decision of the controller"])

    def test_a_section_text_other_than_the_stored_body_fails(self) -> None:
        cut = {**CITATION, "body": CITATION["body"] + "\nLine D-3: USD 1.00 per EA"}
        self.assertEqual(failed(page(MARK), cut), ["the section text is the stored body"])

    def test_an_empty_span_never_passes(self) -> None:
        empty = {**CITATION, "quoted_span": ""}
        names = failed(page('<mark id="quoted-span"></mark>'), empty, rendered={**RENDERED, "text": ""})
        self.assertIn(MARKED, names)

    def test_the_pick_asks_for_a_stored_decision(self) -> None:
        self.assertIn("approvals.decisions", m5_viewer._PICK)
        self.assertIn("more_evidence", m5_viewer._PICK)
        self.assertIn("AS plan_versions", m5_viewer._PICK)


class ViewerReportTests(unittest.TestCase):
    """Targets: deploy.m5_viewer:main, deploy.m5_viewer:run, deploy.m5_viewer:kept_criterion"""

    def test_the_dom_dump_and_the_screenshot_of_the_run_must_be_kept(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            self.assertFalse(kept_criterion(out, "dom")["passed"])
            (out / m5_viewer.DOM_FILE).write_bytes(b"dom")
            (out / m5_viewer.SCREENSHOT_FILE).write_bytes(m5_viewer.PNG_SIGNATURE + b"data")
            self.assertTrue(kept_criterion(out, "dom")["passed"])
            self.assertFalse(kept_criterion(out, "another dom")["passed"])
            for data in (b"", m5_viewer.PNG_SIGNATURE, b"<html>"):
                (out / m5_viewer.SCREENSHOT_FILE).write_bytes(data)
                self.assertFalse(kept_criterion(out, "dom")["passed"])

    def test_the_files_of_an_earlier_run_are_removed_first(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            for name in (m5_viewer.DOM_FILE, m5_viewer.SCREENSHOT_FILE):
                (out / name).write_bytes(m5_viewer.PNG_SIGNATURE + b"old")
            with mock.patch.object(m5_viewer, "pick", lambda conninfo, citation: None):
                report = m5_viewer.run("http://127.0.0.1:1", "host=unused", out, "unused", None)
            self.assertIs(report["passed"], False)
            self.assertEqual(list(out.iterdir()), [])

    def run_main(self, **patches: Any) -> tuple[int, dict[str, Any], str]:
        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.dict(os.environ, {"A4_HARNESS_CLERK": "clerk", "A4_HARNESS_CLERK_PASSWORD": "fixture"}),
            mock.patch.multiple(m5_viewer, **patches),
            contextlib.redirect_stdout(io.StringIO()) as printed,
        ):
            status = m5_viewer.main(["--conninfo", "host=unused", "--out", folder])
            report = json.loads((Path(folder) / "t-rag-06-viewer.json").read_text(encoding="ascii"))
        return status, report, printed.getvalue() + json.dumps(report)

    def test_no_citation_of_a_stored_decision_is_a_failed_report(self) -> None:
        status, report, _ = self.run_main(pick=lambda conninfo, citation: None)
        self.assertEqual(status, 1)
        self.assertIs(report["passed"], False)
        self.assertEqual([item["passed"] for item in report["criteria"]], [False])

    def test_an_error_is_a_failed_report_that_names_its_type_only(self) -> None:
        def broken(conninfo: str, citation: str | None) -> None:
            raise OSError("text-that-stays-out")

        status, report, text = self.run_main(pick=broken)
        self.assertEqual(status, 1)
        self.assertIs(report["passed"], False)
        self.assertIn("OSError", text)
        self.assertNotIn("text-that-stays-out", text)

    def test_the_exit_status_follows_the_report(self) -> None:
        for passed in (True, False):
            status, report, _ = self.run_main(run=lambda *given, passed=passed: {"criteria": [], "passed": passed})
            self.assertEqual((status, report["passed"]), (0 if passed else 1, passed))


if __name__ == "__main__":
    unittest.main()
