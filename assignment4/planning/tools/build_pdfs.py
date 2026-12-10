"""Builds the two PDF deliverables offline from their Markdown sources.

- docs/evaluation-report.md -> docs/evaluation-report.pdf: US Letter portrait, 11 pt body, code blocks that
  wrap, bordered tables in a small font, headings kept with the text that follows them.
- docs/slides/outline.md -> docs/slides/slides.pdf: a 16:9 deck (13.333 in x 7.5 in), one "## Slide N: Title"
  section per page. The outline's notes before "## Slide 1" stay out of the deck. A slide that fits one page
  gets the largest font size from 22 pt down that fits (16 pt at least where the content allows); the table
  slides flow over as many pages as they need, with the table header repeated and no row cut.

Pandoc turns the Markdown into HTML and headless Google Chrome prints the HTML to PDF. The script uses the
Python standard library only, reads no secret and no network resource, and writes nothing but the two PDFs
(the intermediate HTML lives in a temporary directory unless --keep-html names one). It lives under planning/,
which the submission archive leaves out, so it ships nowhere.

Run from the assignment directory:

    python3 planning/tools/build_pdfs.py

Options: --only report|slides, --pandoc PATH, --chrome PATH, --keep-html DIR. It prints the page count and the
SHA-256 of each PDF. Chrome stamps the time of printing into the PDF; the script replaces that stamp with
SOURCE_DATE_EPOCH, or else the modification time of the Markdown source (same length, so no offset in the file
moves), which makes a rebuild of unchanged sources byte for byte the same with the same Chrome and fonts.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = Path(__file__).resolve().parent

DEFAULT_PANDOC = "/opt/homebrew/bin/pandoc"
DEFAULT_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

# GitHub-flavoured Markdown, read literally: no math, emoji, task boxes, alerts or metadata block, so every
# character of the source reaches the page as written.
LITERAL_GFM = "gfm-tex_math_dollars-tex_math_gfm-emoji-task_lists-alerts-yaml_metadata_block"

TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>$pagetitle$</title>
$for(header-includes)$
$header-includes$
$endfor$
</head>
<body>
$body$
$for(include-after)$
$include-after$
$endfor$
</body>
</html>
"""

# Runs in the page before Chrome prints it. It splits "Slide N:" off each slide title into a smaller line,
# marks the slides that flow over several pages, fits the font size of every other slide to one page, and fits
# each drawing (the architecture diagram and the topology drawing) to a page of its own.
SLIDE_SCRIPT = """<script>
(function () {
  var PX_PER_IN = 96;
  var PAGE_HEIGHT = (7.5 - 0.4 - 0.5) * PX_PER_IN - 6;
  // Lowers the font size of box from start by step until measure() fits one page or the floor is reached.
  function fit(box, measure, start, floor, step) {
    var size = start;
    box.style.fontSize = size + "pt";
    while (measure() > PAGE_HEIGHT && size > floor) {
      size -= step;
      box.style.fontSize = size + "pt";
    }
    return size;
  }
  var sections = document.querySelectorAll("section.level2");
  sections.forEach(function (section) {
    var heading = section.querySelector("h2");
    if (heading) {
      var match = heading.textContent.match(/^(Slide [0-9]+:)\\s*(.*)$/);
      if (match) {
        heading.textContent = "";
        var number = document.createElement("span");
        number.className = "slide-number";
        number.textContent = match[1];
        heading.appendChild(number);
        heading.appendChild(document.createTextNode(match[2]));
      }
    }
    var title = heading ? heading.textContent : "";
    if (/Prior art$/.test(title)) { section.classList.add("prior-art"); }
    if (/Relation to Assignment 3$/.test(title)) { section.classList.add("relation"); }
    if (/ten layers in code$/.test(title)) { section.classList.add("layers"); }
    if (section.querySelector(".topology")) { section.classList.add("topology-slide"); }
    if (section.querySelector(":scope > table")) { section.classList.add("flow"); return; }
    // A drawing has a page of its own: the slide's text is fitted to its first page without it.
    var drawings = section.querySelectorAll(".topology, .arch-page");
    drawings.forEach(function (drawing) { drawing.style.display = "none"; });
    var size = fit(section, function () { return section.getBoundingClientRect().height; }, 22, 16, 0.5);
    // When the slide does not fit one page at 16 pt, its list of reasons gets a page of its own.
    var reasons = Array.prototype.filter.call(section.querySelectorAll(":scope > ul > li"), function (item) {
      return /^Why each choice/.test(item.textContent.trim());
    })[0];
    if (section.getBoundingClientRect().height > PAGE_HEIGHT && reasons) {
      reasons.style.display = "none";
      size = fit(section, function () { return section.getBoundingClientRect().height; }, 22, 12, 0.5);
      reasons.style.display = "";
      reasons.style.breakBefore = "page";
      var own = fit(reasons, function () { return reasons.getBoundingClientRect().height; }, 22, 12, 0.5);
      reasons.setAttribute("data-font-pt", String(own));
    } else if (section.getBoundingClientRect().height > PAGE_HEIGHT) {
      size = fit(section, function () { return section.getBoundingClientRect().height; }, size, 12, 0.5);
    }
    section.setAttribute("data-font-pt", String(size));
    drawings.forEach(function (drawing) { drawing.style.display = ""; });
  });
  document.querySelectorAll(".arch-page").forEach(function (page) {
    var body = page.querySelector(".arch");
    var size = 12;
    body.style.fontSize = size + "pt";
    while (page.getBoundingClientRect().height > PAGE_HEIGHT && size > 6) {
      size -= 0.25;
      body.style.fontSize = size + "pt";
    }
    page.setAttribute("data-font-pt", String(size));
  });
  document.querySelectorAll(".topology").forEach(function (drawing) {
    var size = 13;
    drawing.style.fontSize = size + "pt";
    while (drawing.getBoundingClientRect().height > PAGE_HEIGHT && size > 7) {
      size -= 0.25;
      drawing.style.fontSize = size + "pt";
    }
    drawing.setAttribute("data-font-pt", String(size));
  });
})();
</script>
"""


# Runs in the report before Chrome prints it: a table cell of 12 characters or fewer (a date, a sample size, a
# code) does not wrap, so the automatic table layout never splits it over two lines.
REPORT_SCRIPT = """<script>
(function () {
  document.querySelectorAll("td, th").forEach(function (cell) {
    if (cell.textContent.trim().length <= 12) { cell.classList.add("short"); }
  });
})();
</script>
"""


@dataclass(frozen=True)
class Target:
    name: str
    source: Path
    output: Path
    css: Path
    title: str
    raw_html: bool
    script: str


TARGETS = (
    Target(
        name="report",
        source=ROOT / "docs" / "evaluation-report.md",
        output=ROOT / "docs" / "evaluation-report.pdf",
        css=TOOLS / "report.css",
        title="Countersign: Evaluation Report",
        raw_html=False,
        script=REPORT_SCRIPT,
    ),
    Target(
        name="slides",
        source=ROOT / "docs" / "slides" / "outline.md",
        output=ROOT / "docs" / "slides" / "slides.pdf",
        css=TOOLS / "slides.css",
        title="Countersign: Technical Presentation",
        raw_html=True,
        script=SLIDE_SCRIPT,
    ),
)


def deck_markdown(text: str) -> str:
    """The outline from its first "## Slide" heading on: the title and the source notes before it stay out."""
    match = re.search(r"^## Slide 1:", text, flags=re.MULTILINE)
    if match is None:
        raise SystemExit("the outline has no '## Slide 1:' heading")
    return text[match.start() :]


def find_tool(given: str | None, default: str, command: str, flag: str) -> str:
    for candidate in (given, default, shutil.which(command)):
        if candidate and Path(candidate).is_file():
            return candidate
    raise SystemExit(f"{command} not found: pass its path with {flag}")


def render_html(target: Target, pandoc: str, work: Path) -> Path:
    text = target.source.read_text(encoding="utf-8")
    if target.name == "slides":
        text = deck_markdown(text)
    template = work / "template.html"
    template.write_text(TEMPLATE, encoding="utf-8")
    style = work / f"{target.name}-style.html"
    style.write_text("<style>\n" + target.css.read_text(encoding="utf-8") + "\n</style>\n", encoding="utf-8")
    after = work / f"{target.name}-after.html"
    after.write_text(target.script, encoding="utf-8")
    reader = LITERAL_GFM + ("" if target.raw_html else "-raw_html")
    html = work / f"{target.name}.html"
    command = [
        pandoc,
        f"--from={reader}",
        "--to=html5",
        "--standalone",
        "--section-divs",
        "--syntax-highlighting=none",
        "--wrap=preserve",
        f"--template={template}",
        f"--include-in-header={style}",
        f"--include-after-body={after}",
        f"--metadata=pagetitle:{target.title}",
        f"--output={html}",
    ]
    subprocess.run(command, input=text, text=True, check=True)
    return html


def print_pdf(chrome: str, html: Path, output: Path, work: Path) -> None:
    profile = work / f"chrome-profile-{output.stem}"
    profile.mkdir()
    printed = work / f"{output.stem}.pdf"
    command = [
        chrome,
        "--headless",
        "--disable-gpu",
        "--no-pdf-header-footer",
        f"--print-to-pdf={printed}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-sync",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-default-apps",
        "--no-pings",
        "--allow-file-access-from-files",
        html.as_uri(),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300, check=False)
    if result.returncode != 0 or not printed.is_file() or printed.stat().st_size == 0:
        sys.stderr.write(result.stderr[-2000:])
        raise SystemExit(f"Chrome did not print {output.name} (exit status {result.returncode})")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(printed.read_bytes())


def pin_dates(pdf: Path, source: Path) -> None:
    """Replaces Chrome's print-time stamps with SOURCE_DATE_EPOCH when it is set, otherwise with the source's
    modification time (UTC), keeping every length so that no offset in the file moves."""
    epoch = os.environ.get("SOURCE_DATE_EPOCH", "")
    seconds = int(epoch) if epoch.isdigit() else int(source.stat().st_mtime)
    stamp = time.strftime("%Y%m%d%H%M%S", time.gmtime(seconds)).encode("ascii")
    pattern = rb"(/(?:CreationDate|ModDate)\s*\(D:)(\d{14})([^)]*)\)"

    def replace(match: re.Match[bytes]) -> bytes:
        zone = b"+00'00'" if len(match.group(3)) == len(b"+00'00'") else match.group(3)
        return match.group(1) + stamp + zone + b")"

    pdf.write_bytes(re.sub(pattern, replace, pdf.read_bytes()))


def page_count(pdf: Path) -> int:
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", pdf.read_bytes()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Builds the two PDF deliverables offline from their Markdown.")
    parser.add_argument("--only", choices=[target.name for target in TARGETS])
    parser.add_argument("--pandoc")
    parser.add_argument("--chrome")
    parser.add_argument("--keep-html", type=Path, help="a directory that keeps the intermediate HTML")
    args = parser.parse_args(argv)
    pandoc = find_tool(args.pandoc, DEFAULT_PANDOC, "pandoc", "--pandoc")
    chrome = find_tool(args.chrome, DEFAULT_CHROME, "google-chrome", "--chrome")
    with tempfile.TemporaryDirectory(prefix="a4-pdfs-") as temporary:
        work = Path(temporary)
        for target in TARGETS:
            if args.only and target.name != args.only:
                continue
            html = render_html(target, pandoc, work)
            if args.keep_html is not None:
                args.keep_html.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(html, args.keep_html / html.name)
            print_pdf(chrome, html, target.output, work)
            pin_dates(target.output, target.source)
            digest = hashlib.sha256(target.output.read_bytes()).hexdigest()
            relative = target.output.relative_to(ROOT)
            print(f"{relative}: {page_count(target.output)} pages, sha256 {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
