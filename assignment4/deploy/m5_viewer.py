"""The citation viewer through a headless browser on Docker Compose (check T-RAG-06).

    python3 -m deploy.m5_viewer --conninfo EVAL_RO_CONNINFO --out DIR [--desk URL] [--browser PATH] [--citation ID]

It picks one citation of a stored final decision (cases.citations with in_final_decision of a case whose decision
the controller stored in approvals.decisions, read as eval_ro; the first by case and document number unless
--citation names one). A citation row names no plan version, so the case must have requests of one plan version
only: after a replan the rows of the withdrawn proposal could not be told from those of the final decision. It then
signs in to desk as the fixture clerk (A4_HARNESS_CLERK and A4_HARNESS_CLERK_PASSWORD; evals/harness/web.py), opens
/cases/<case>/citations/<citation> in headless Chrome with that session (deploy/headless.py), and keeps the DOM as
the browser built it and a PNG screenshot. The check (check_page) reads the DOM, the browser's own facts about the
marked element and the four fields (RENDERED) and the stored rows: the page answered HTTP 200; the cited document's
title and number, its version hash and the section (number and heading) are shown; the section text is the stored
body; exactly one element has the id quoted-span, it is a mark element inside #section-body, the browser shows it (a
box, not hidden, not covered) on a background that differs from what lies around it, with text that differs from
that background, and its text equals the citation's quoted span character for character. The four fields must be
shown in the same way. The stored citation must be verified, the case decided, and the DOM dump and the screenshot
of this run kept (with their SHA-256).

The report (schema a4-m5-viewer/1) holds each criterion with what was expected, what was observed and the problems,
and a top-level passed; the command exits 1 when one fails, and writes the report then too. It holds no secret; the
session cookie is given to Chrome only, whose profile lies in a temporary folder that is removed. Without a stored
final decision there is nothing to open, and that is a failed criterion.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import html.parser
import json
import os
import re
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SCHEMA = "a4-m5-viewer/1"
DESK_URL = "http://127.0.0.1:8580"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
# approvals.decisions is written by gate with the controller's decision; a request for more evidence decides nothing.
_DECISIONS = "SELECT count(*) FROM approvals.decisions x WHERE x.case_id = c.case_id AND x.outcome <> 'more_evidence'"
_PLAN_VERSIONS = "SELECT count(DISTINCT r.plan_version) FROM cases.approval_requests r WHERE r.case_id = c.case_id"
_PICK = (
    "SELECT c.citation_id::text AS citation_id, c.case_id::text AS case_id, c.quoted_span, c.version_hash,"
    " c.verified, c.in_final_decision, d.title, d.document_number, s.section_number, s.heading, s.body,"
    f" ({_DECISIONS}) AS decisions, ({_PLAN_VERSIONS}) AS plan_versions"
    " FROM cases.citations c"
    " JOIN kb.documents d ON d.document_id = c.document_id JOIN kb.sections s ON s.section_id = c.section_id"
    " WHERE c.in_final_decision AND {extra} ORDER BY c.case_id, d.document_number, s.ordinal, c.citation_id LIMIT 1"
)
DOM_FILE, SCREENSHOT_FILE = "t-rag-06-viewer.html", "t-rag-06-viewer.png"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
FIELDS = ("document-title", "document-number", "version-hash", "section")
# What the browser itself says of the four fields and, last, of the element with the id quoted-span, each once
# scrolled into view. shown is Chrome's checkVisibility with opacity and visibility, opacity the product over the
# elements around it, hit whether the middle of its first box with an area (of the part inside the window: a long
# line of the section text runs past it) is its own while every element takes pointer events, so an overlay that
# lets clicks through counts as one. background is the element's own, around the first background that is not
# transparent of the elements around it, else the white of the page.
RENDERED = """(function () {
  const alpha = function (colour) {
    const found = /^rgba\\(.*,\\s*([0-9.]+)\\)$/.exec(colour);
    return found === null ? 1 : Number(found[1]);
  };
  const behind = function (element) {
    for (let at = element; at !== null; at = at.parentElement) {
      const colour = getComputedStyle(at).backgroundColor;
      if (alpha(colour) > 0) { return colour; }
    }
    return 'rgb(255, 255, 255)';
  };
  const facts = function (id) {
    const all = document.querySelectorAll('[id="' + id + '"]');
    const element = all[0];
    if (!element) { return {elements: 0}; }
    element.scrollIntoView({block: 'center'});
    const rects = Array.from(element.getClientRects());
    const none = {left: 0, top: 0, width: 0, height: 0};
    const box = rects.find(function (r) { return r.width > 0 && r.height > 0; }) || none;
    const left = Math.max(box.left, 0);
    const right = Math.min(box.left + box.width, document.documentElement.clientWidth);
    const at = document.elementFromPoint((left + right) / 2, box.top + box.height / 2);
    const style = getComputedStyle(element);
    let opacity = 1;
    for (let up = element; up !== null; up = up.parentElement) { opacity *= Number(getComputedStyle(up).opacity); }
    const body = element.closest('[id="section-body"]');
    return {
      elements: all.length,
      tag: element.tagName.toLowerCase(),
      inside_section_body: body !== null,
      text: element.textContent,
      shown: element.checkVisibility({opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true}),
      display: style.display,
      visibility: style.visibility,
      opacity: opacity,
      width: box.width,
      height: box.height,
      hit: at !== null && (at === element || element.contains(at)),
      color: style.webkitTextFillColor || style.color,
      background: style.backgroundColor,
      around: behind(element.parentElement)
    };
  };
  const sheet = new CSSStyleSheet();  // not a style element, which a content security policy could block
  sheet.replaceSync('* { pointer-events: auto !important; }');
  document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
  try {
    const fields = {};
    for (const id of ['document-title', 'document-number', 'version-hash', 'section']) { fields[id] = facts(id); }
    const mark = facts('quoted-span');
    mark.fields = fields;
    return mark;
  } finally {
    document.adoptedStyleSheets = document.adoptedStyleSheets.filter(function (s) { return s !== sheet; });
  }
})()"""
_COLOUR = re.compile(r"rgba?\((\d+), (\d+), (\d+)(?:, ([0-9.]+))?\)")
# The least difference, in some channel of 0 to 255, between a highlight and what lies around it, and between a text
# and its background; the least opacity, and the least height in CSS pixels of a box that a reader can see.
HIGHLIGHT_DIFFERENCE = 24
TEXT_DIFFERENCE = 64
MIN_OPACITY = 0.5
MIN_HEIGHT = 6


class _Page(html.parser.HTMLParser):
    """The text content of every element that has an id, as a browser's textContent gives it (entities decoded), its
    tag and the ids of the elements around it."""

    VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.texts: dict[str, list[str]] = {}
        self.stack: list[tuple[str, str | None]] = []
        self.counts: dict[str, int] = {}
        self.tags: dict[str, str] = {}
        self.around: dict[str, tuple[str, ...]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.VOID:
            return
        found = dict(attrs).get("id")
        if found:
            self.texts.setdefault(found, [])
            self.counts[found] = self.counts.get(found, 0) + 1
            self.tags.setdefault(found, tag)
            self.around.setdefault(found, tuple(name for _, name in self.stack if name))
        self.stack.append((tag, found))

    def handle_endtag(self, tag: str) -> None:
        if tag in (name for name, _ in self.stack):
            while self.stack.pop()[0] != tag:
                pass

    def handle_data(self, data: str) -> None:
        for _, name in self.stack:
            if name:
                self.texts[name].append(data)


def parsed(dom: str) -> _Page:
    page = _Page()
    page.feed(dom)
    page.close()
    return page


def texts_by_id(dom: str) -> tuple[dict[str, str], dict[str, int]]:
    page = parsed(dom)
    return {name: "".join(parts) for name, parts in page.texts.items()}, dict(page.counts)


def criterion(name: str, expected: Any, observed: Any, problems: Sequence[str]) -> dict[str, Any]:
    return {
        "name": name,
        "expected": expected,
        "observed": observed,
        "passed": not problems,
        "problems": list(problems),
    }


def equal(name: str, expected: Any, observed: Any) -> dict[str, Any]:
    return criterion(name, expected, observed, [] if observed == expected else ["not equal"])


def painted(colour: Any, under: tuple[float, ...]) -> tuple[float, ...] | None:
    """A computed colour as it is seen over another one; None for a colour that is not written as rgb or rgba."""
    found = _COLOUR.fullmatch(colour) if isinstance(colour, str) else None
    if found is None:
        return None
    alpha = float(found[4]) if found[4] is not None else 1.0
    return tuple(float(found[index + 1]) * alpha + under[index] * (1 - alpha) for index in range(3))


def difference(one: Sequence[float], other: Sequence[float]) -> float:
    return max(abs(a - b) for a, b in zip(one, other, strict=True))


def visibility_problems(rendered: Mapping[str, Any], name: str = "quoted-span", marked: bool = True) -> list[str]:
    """Why the browser does not show the element, or shows the marked one without a highlight of its own."""
    if rendered.get("elements") != 1:
        return [f"the browser finds {rendered.get('elements')} elements with the id {name}"]
    problems = []
    if rendered.get("shown") is not True or rendered.get("display") == "none":
        problems.append("the element is hidden")
    if rendered.get("visibility") != "visible":
        problems.append(f"its visibility is {rendered.get('visibility')}")
    for side, least in (("width", 1), ("height", MIN_HEIGHT), ("opacity", MIN_OPACITY)):
        value = rendered.get(side)
        if not isinstance(value, int | float) or isinstance(value, bool) or value < least:
            problems.append(f"its {side} is {value}")
    if rendered.get("hit") is not True:
        problems.append("the middle of its box shows something else")
    around = painted(rendered.get("around"), (255.0, 255.0, 255.0))
    background = None if around is None else painted(rendered.get("background"), around)
    text = None if background is None else painted(rendered.get("color"), background)
    if around is None or background is None or text is None:
        return [*problems, "its colours cannot be read"]
    if marked and difference(background, around) < HIGHLIGHT_DIFFERENCE:
        problems.append("its background is that of the text around it, so nothing is highlighted")
    if difference(text, background) < TEXT_DIFFERENCE:
        problems.append("its text has the colour of its background")
    return problems


def field_problems(rendered: Mapping[str, Any]) -> list[str]:
    """Why the browser does not show one of the four fields of the citation."""
    fields = rendered.get("fields")
    if not isinstance(fields, Mapping):
        return ["the browser gave no facts about the fields"]
    return [
        f"{name}: {problem}"
        for name in FIELDS
        for problem in visibility_problems(
            fields[name] if isinstance(fields.get(name), Mapping) else {}, name, marked=False
        )
    ]


def check_page(
    dom: str, citation: Mapping[str, Any], status: int | None, rendered: Mapping[str, Any]
) -> dict[str, Any]:
    """The criteria of T-RAG-06 on a page's DOM, its HTTP status and the browser's facts about the marked element,
    for the citation it should show."""
    page = parsed(dom)
    texts = {name: "".join(parts) for name, parts in page.texts.items()}
    span = str(citation["quoted_span"])

    def shown(name: str) -> str | None:
        return texts[name].strip() if page.counts.get(name) == 1 else None

    decisions = int(citation.get("decisions") or 0)
    inside = "section-body" in page.around.get("quoted-span", ())
    criteria = [
        equal("the page answered HTTP 200", 200, status),
        equal("the stored citation is verified", True, citation.get("verified")),
        criterion(
            "the case has a stored decision of the controller",
            ">= 1",
            decisions,
            [] if decisions >= 1 and citation.get("in_final_decision") is True else ["no stored final decision"],
        ),
        equal("the case's requests are of one plan version, the decided one", 1, citation.get("plan_versions")),
        equal("the cited document's title is shown", citation["title"], shown("document-title")),
        equal("the cited document's number is shown", citation["document_number"], shown("document-number")),
        equal("the citation's version hash is shown", citation["version_hash"], shown("version-hash")),
        equal("the cited section is shown", f"{citation['section_number']} {citation['heading']}", shown("section")),
        criterion(
            "the browser shows the document, the number, the version hash and the section",
            "four shown boxes that nothing covers, with readable text",
            rendered.get("fields"),
            field_problems(rendered),
        ),
        equal("the section text is the stored body", citation["body"], texts.get("section-body")),
        equal("exactly one element is marked as the quoted span", 1, page.counts.get("quoted-span", 0)),
        equal(
            "the marked element is a mark element inside the section text",
            {"tag": "mark", "inside_section_body": True, "rendered_tag": "mark", "rendered_inside": True},
            {
                "tag": page.tags.get("quoted-span"),
                "inside_section_body": inside,
                "rendered_tag": rendered.get("tag"),
                "rendered_inside": rendered.get("inside_section_body"),
            },
        ),
        criterion(
            "the browser shows the marked element with a background of its own",
            "a shown box that nothing covers, with a background other than what lies around it and readable text",
            {name: value for name, value in rendered.items() if name not in ("text", "fields")},
            visibility_problems(rendered),
        ),
        criterion(
            "the marked text equals the quoted span character for character",
            span,
            texts.get("quoted-span"),
            [
                f"{where} differs"
                for where, text in (("the DOM", texts.get("quoted-span")), ("the browser", rendered.get("text")))
                if not span or text != span
            ],
        ),
    ]
    return {"criteria": criteria, "passed": all(item["passed"] for item in criteria)}


def pick(conninfo: str, citation_id: str | None) -> dict[str, Any] | None:
    """The citation to open: the first of a final decision that is stored, or the named one (whose case may be
    undecided, which is then a failed criterion)."""
    import psycopg
    from psycopg.rows import dict_row

    extra = "c.citation_id = %s::uuid" if citation_id else f"({_DECISIONS}) > 0 AND ({_PLAN_VERSIONS}) = 1"
    with psycopg.connect(conninfo, autocommit=True, row_factory=dict_row, connect_timeout=10) as connection:
        row = connection.execute(_PICK.format(extra=extra), [citation_id] if citation_id else []).fetchone()
    return dict(row) if row is not None else None


def report_of(desk: str, started: str, citation: Mapping[str, Any] | None, **rest: Any) -> dict[str, Any]:
    """The report's common part; without a citation it is a failed one."""
    report: dict[str, Any] = {"schema": SCHEMA, "check": "T-RAG-06", "date_utc": started, "desk": desk}
    if citation is None:
        note = "no citation of a stored final decision exists yet; a live run must store one first"
        failed = criterion("a citation of a stored final decision exists", ">= 1", 0, [note])
        return {**report, "criteria": [failed], "passed": False, "note": note}
    names = ("citation_id", "case_id", "document_number", "section_number", "verified", "decisions", "plan_versions")
    return {
        **report,
        "path": f"/cases/{citation['case_id']}/citations/{citation['citation_id']}",
        "citation": {name: citation[name] for name in names},
        "artifacts": [DOM_FILE, SCREENSHOT_FILE],
        "method": "headless Chrome (--headless=new) over the DevTools protocol, signed in as the fixture clerk",
        **rest,
    }


def kept_criterion(out: Path, dom: str) -> dict[str, Any]:
    """That the DOM dump and the screenshot of this run are kept."""
    observed: dict[str, Any] = {}
    problems = []
    for name in (DOM_FILE, SCREENSHOT_FILE):
        data = (out / name).read_bytes() if (out / name).is_file() else b""
        observed[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        if name == DOM_FILE and (not dom or data != dom.encode("utf-8")):
            problems.append(f"{name} is not the DOM that was read")
        if name == SCREENSHOT_FILE and (not data.startswith(PNG_SIGNATURE) or len(data) <= len(PNG_SIGNATURE)):
            problems.append(f"{name} is no PNG image")
    return criterion("the DOM dump and the screenshot of this run are kept", "both files", observed, problems)


def run(desk: str, conninfo: str, out: Path, browser: str, citation_id: str | None) -> dict[str, Any]:
    started = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    for name in (DOM_FILE, SCREENSHOT_FILE):
        (out / name).unlink(missing_ok=True)  # a file of an earlier run is never this run's evidence
    citation = pick(conninfo, citation_id)
    if citation is None:
        return report_of(desk, started, None)
    from deploy.headless import Session
    from evals.harness.web import signed_in

    clerk = signed_in(desk, os.environ["A4_HARNESS_CLERK"], os.environ["A4_HARNESS_CLERK_PASSWORD"])
    path = f"/cases/{citation['case_id']}/citations/{citation['citation_id']}"
    with (
        tempfile.TemporaryDirectory(prefix="m5-viewer-", ignore_cleanup_errors=True) as profile,
        Session(browser, Path(profile)) as session,
    ):
        session.set_cookie(desk, "desk_session", str(clerk.cookies.get("desk_session")))
        status = session.open(desk.rstrip("/") + path, settle_seconds=0.5)
        dom = session.dom()
        rendered = session.evaluate(RENDERED)
        session.screenshot(out / SCREENSHOT_FILE)
    clerk.close()
    (out / DOM_FILE).write_bytes(dom.encode("utf-8"))
    facts = rendered if isinstance(rendered, Mapping) else {}
    criteria = [*check_page(dom, citation, status, facts)["criteria"], kept_criterion(out, dom)]
    passed = all(item["passed"] for item in criteria)
    return report_of(desk, started, citation, http_status=status, criteria=criteria, passed=passed)


def failed_report(desk: str, error: Exception) -> dict[str, Any]:
    """The report of a check that could not be carried out; the error is named by its type only, never its text."""
    note = f"the check ended with {type(error).__name__}"
    failed = criterion("the viewer page was opened and read", "the page", None, [note])
    return {"schema": SCHEMA, "check": "T-RAG-06", "desk": desk, "criteria": [failed], "passed": False, "note": note}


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
    try:
        report = run(arguments.desk, arguments.conninfo, arguments.out, arguments.browser, arguments.citation)
    except Exception as error:  # the report is written in every case
        report = failed_report(arguments.desk, error)
    (arguments.out / "t-rag-06-viewer.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="ascii"
    )
    print(json.dumps({"passed": report.get("passed"), "note": report.get("note")}, indent=2))
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
