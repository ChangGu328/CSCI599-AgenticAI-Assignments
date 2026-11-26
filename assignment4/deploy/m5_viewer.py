"""The citation viewer through a headless browser on Docker Compose (check T-RAG-06).

    python3 -m deploy.m5_viewer --conninfo EVAL_RO_CONNINFO --out DIR [--desk URL] [--browser PATH] [--citation ID]

It picks one citation of a stored final decision (cases.citations with in_final_decision, read as eval_ro; the
first by case and document number unless --citation names one), signs in to desk as the fixture clerk
(A4_HARNESS_CLERK and A4_HARNESS_CLERK_PASSWORD; evals/harness/web.py), opens
/cases/<case>/citations/<citation> in headless Chrome with that session (deploy/headless.py), and keeps the DOM
as the browser built it and a PNG screenshot. The check (check_page) reads the DOM: the cited document's title
and number, its version hash and the section (number and heading) are shown, and the text of the marked element
mark#quoted-span equals the citation's quoted span character for character. The report (schema
a4-m5-viewer/1) holds each criterion with what was expected and what the page showed; it holds no secret, and
the session cookie is never written. Without a stored final decision there is nothing to open, and the report
says so.
"""

from __future__ import annotations

import argparse
import datetime
import html.parser
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SCHEMA = "a4-m5-viewer/1"
DESK_URL = "http://127.0.0.1:8580"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
SHOWN_IDS = ("document-title", "document-number", "version-hash", "section", "quoted-span", "quoted-text")
_PICK = (
    "SELECT c.citation_id::text AS citation_id, c.case_id::text AS case_id, c.quoted_span, c.version_hash,"
    " c.verified, d.title, d.document_number, s.section_number, s.heading FROM cases.citations c"
    " JOIN kb.documents d ON d.document_id = c.document_id JOIN kb.sections s ON s.section_id = c.section_id"
    " WHERE c.in_final_decision {extra} ORDER BY c.case_id, d.document_number, s.ordinal, c.citation_id LIMIT 1"
)


class _TextById(html.parser.HTMLParser):
    """The text content of every element that has an id, as a browser's textContent gives it (entities decoded)."""

    VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.texts: dict[str, list[str]] = {}
        self.stack: list[str | None] = []
        self.counts: dict[str, int] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.VOID:
            return
        found = dict(attrs).get("id")
        self.stack.append(found)
        if found:
            self.texts.setdefault(found, [])
            self.counts[found] = self.counts.get(found, 0) + 1

    def handle_endtag(self, tag: str) -> None:
        if tag in self.VOID or not self.stack:
            return
        self.stack.pop()

    def handle_data(self, data: str) -> None:
        for name in self.stack:
            if name:
                self.texts[name].append(data)


def texts_by_id(dom: str) -> tuple[dict[str, str], dict[str, int]]:
    parser = _TextById()
    parser.feed(dom)
    parser.close()
    return {name: "".join(parts) for name, parts in parser.texts.items()}, dict(parser.counts)


def check_page(dom: str, citation: Mapping[str, Any]) -> dict[str, Any]:
    """The criteria of T-RAG-06 on a page's DOM, for the citation it should show."""
    texts, counts = texts_by_id(dom)
    span = str(citation["quoted_span"])
    marked = texts.get("quoted-span")
    section_shown = texts.get("section", "")
    criteria = [
        {
            "name": "the cited document's title is shown",
            "expected": citation["title"],
            "observed": texts.get("document-title"),
            "passed": texts.get("document-title", "").strip() == str(citation["title"]),
        },
        {
            "name": "the cited document's number is shown",
            "expected": citation["document_number"],
            "observed": texts.get("document-number"),
            "passed": texts.get("document-number", "").strip() == str(citation["document_number"]),
        },
        {
            "name": "the citation's version hash is shown",
            "expected": citation["version_hash"],
            "observed": texts.get("version-hash"),
            "passed": str(citation["version_hash"]) in texts.get("version-hash", ""),
        },
        {
            "name": "the cited section is shown",
            "expected": f"{citation['section_number']} {citation['heading']}",
            "observed": section_shown,
            "passed": section_shown.strip() == f"{citation['section_number']} {citation['heading']}",
        },
        {
            "name": "exactly one element is marked as the quoted span",
            "expected": 1,
            "observed": counts.get("quoted-span", 0),
            "passed": counts.get("quoted-span", 0) == 1,
        },
        {
            "name": "the marked text equals the quoted span character for character",
            "expected": span,
            "observed": marked,
            "passed": marked == span,
        },
    ]
    return {"criteria": criteria, "passed": all(item["passed"] for item in criteria)}


def pick(conninfo: str, citation_id: str | None) -> dict[str, Any] | None:
    import psycopg
    from psycopg.rows import dict_row

    extra = "AND c.citation_id = %s::uuid" if citation_id else ""
    with psycopg.connect(conninfo, autocommit=True, row_factory=dict_row, connect_timeout=10) as connection:
        row = connection.execute(_PICK.format(extra=extra), [citation_id] if citation_id else []).fetchone()
    return dict(row) if row is not None else None


def run(desk: str, conninfo: str, out: Path, browser: str, citation_id: str | None) -> dict[str, Any]:
    from deploy.headless import Session
    from evals.harness.web import signed_in

    started = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    citation = pick(conninfo, citation_id)
    if citation is None:
        return {
            "schema": SCHEMA,
            "check": "T-RAG-06",
            "date_utc": started,
            "passed": False,
            "note": "no citation of a stored final decision exists yet; a live run must store one first",
        }
    clerk = signed_in(desk, os.environ["A4_HARNESS_CLERK"], os.environ["A4_HARNESS_CLERK_PASSWORD"])
    path = f"/cases/{citation['case_id']}/citations/{citation['citation_id']}"
    with Session(browser, out / "chrome-profile-viewer") as session:
        session.set_cookie(desk, "desk_session", str(clerk.cookies.get("desk_session")))
        status = session.open(desk.rstrip("/") + path, settle_seconds=0.5)
        dom = session.dom()
        session.screenshot(out / "t-rag-06-viewer.png")
    clerk.close()
    (out / "t-rag-06-viewer.html").write_text(dom, encoding="utf-8")
    checked = check_page(dom, citation)
    return {
        "schema": SCHEMA,
        "check": "T-RAG-06",
        "date_utc": started,
        "desk": desk,
        "path": path,
        "http_status": status,
        "citation": {
            key: citation[key] for key in ("citation_id", "case_id", "document_number", "section_number", "verified")
        },
        "artifacts": ["t-rag-06-viewer.html", "t-rag-06-viewer.png"],
        "method": "headless Chrome (--headless=new) over the DevTools protocol, signed in as the fixture clerk",
        **checked,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m deploy.m5_viewer", description=__doc__)
    parser.add_argument("--conninfo", required=True, help="a connection string of the role eval_ro")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--desk", default=DESK_URL)
    parser.add_argument("--browser", default=CHROME)
    parser.add_argument("--citation", help="the citation id to open (default: the first of a final decision)")
    arguments = parser.parse_args(argv)
    for name in ("A4_HARNESS_CLERK", "A4_HARNESS_CLERK_PASSWORD"):
        if not os.environ.get(name):
            print(f"set {name}", file=sys.stderr)
            return 2
    arguments.out.mkdir(parents=True, exist_ok=True)
    report = run(arguments.desk, arguments.conninfo, arguments.out, arguments.browser, arguments.citation)
    (arguments.out / "t-rag-06-viewer.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="ascii"
    )
    print(json.dumps({"passed": report.get("passed"), "note": report.get("note")}, indent=2))
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
