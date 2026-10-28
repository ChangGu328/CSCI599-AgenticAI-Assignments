"""The chat page's Markdown renderer and SSE reader, run in Node against a minimal DOM
shim (coordinator audit of 92fb7f5, findings 4, 16, 19, 20, 21, 33).

The test takes the real functions out of `static/app.js` (from `function el(` to
the render scheduler) and runs them in `node`. The shim implements only what those
functions use. When `node` is not installed the test is skipped: the page itself
needs no Node, only these checks do. The stored M4 live answers are rendered too, to
show that no Markdown marker is left as visible text.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from typing import Any

import pytest

from src.config import ASSIGNMENT_ROOT

APP_JS = ASSIGNMENT_ROOT / "static" / "app.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

SHIM = r"""
class Node_ {
  constructor(tag) {
    this.tag = tag; this.children = []; this.attrs = {}; this.className = ""; this._text = "";
  }
  appendChild(child) { this.children.push(child); return child; }
  replaceChildren() { this.children = []; }
  addEventListener() {}
  setAttribute(k, v) { this.attrs[k] = String(v); }
  set textContent(v) {
    this.children = []; this._text = String(v); this.sets = (this.sets || 0) + 1;
  }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  set href(v) { this.attrs.href = v; } get href() { return this.attrs.href; }
  set start(v) { this.attrs.start = String(v); }
  set target(v) { this.attrs.target = v; } set rel(v) { this.attrs.rel = v; }
  set type(v) {} set title(v) {}
}
class Text_ {
  constructor(t) { this.tag = "#text"; this.text = t; }
  get textContent() { return this.text; }
}
const document = { createElement: (t) => new Node_(t), createTextNode: (t) => new Text_(t) };
const window = { location: { href: "http://app.local/" } };
function selectTurn() {}
const els = {};
function codeSets(n) {
  const own = n.tag === "code" ? [n.sets || 0] : [];
  return own.concat(...(n.children || []).map(codeSets));
}
function show(n) {
  if (n.tag === "#text") return n.text.replace(/</g, "&lt;");
  const attrs = Object.entries(n.attrs).map(([k, v]) => ` ${k}="${v}"`).join("");
  const cls = n.className ? ` class="${n.className}"` : "";
  return `<${n.tag}${cls}${attrs}>${n._text}${n.children.map(show).join("")}</${n.tag}>`;
}
"""

RUNNER = r"""
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
const out = {};
const turn = { id: "t1" };
for (const [name, text] of Object.entries(input.render)) {
  const box = new Node_("div");
  renderAnswer(box, text, turn);
  out[name] = { html: show(box), text: box.textContent, codeSets: codeSets(box) };
}
out.urls = input.urls.map((u) => safeUrl(u));
out.counts = input.counts.map((s) => charCount(s));
// Elements created and time taken per render, for the linear-size checks.
out.measured = {};
let created = 0;
const createElement = document.createElement;
document.createElement = (t) => { created += 1; return createElement(t); };
for (const [name, text] of Object.entries(input.measure || {})) {
  created = 0;
  const start = process.hrtime.bigint();
  renderAnswer(new Node_("div"), text, turn);
  const ms = Number(process.hrtime.bigint() - start) / 1e6;
  out.measured[name] = { chars: text.length, elements: created, ms };
}
document.createElement = createElement;
(async () => {
  out.streams = {};
  for (const [name, chunks] of Object.entries(input.streams)) {
    const frames = [];
    const encoder = new TextEncoder();
    let i = 0;
    const read = async () => (i < chunks.length
      ? { value: encoder.encode(chunks[i++]), done: false }
      : { done: true });
    const response = { body: { getReader: () => ({ read }) } };
    await readEventStream(response, (f) => frames.push(f), () => {});
    out.streams[name] = frames;
  }
  process.stdout.write(JSON.stringify(out));
})();
"""


def page_functions() -> str:
    source = APP_JS.read_text(encoding="utf-8")
    start = source.index("  function el(tag, className, text) {")
    end = source.index("  // Re-render at most every RENDER_MS")
    count = source.index("  function charCount(text) {")
    count_end = source.index("\n  }\n", count) + 4
    return source[start:end] + source[count:count_end]


def run(
    render: dict[str, str],
    urls: list[str] | None = None,
    streams: Any = None,
    counts: list[str] | None = None,
    measure: dict[str, str] | None = None,
) -> Any:
    script = SHIM + page_functions() + RUNNER
    payload = json.dumps(
        {
            "render": render,
            "urls": urls or [],
            "streams": streams or {},
            "counts": counts or [],
            "measure": measure or {},
        }
    )
    assert NODE is not None
    result = subprocess.run(
        [NODE, "-e", script], input=payload, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_inline_markdown_renders_as_elements_not_raw_text() -> None:
    out = run(
        {
            "italic": "It is the *walrus operator* and _containing scope_ [S1].",
            "link": "Read [the downloads page](https://www.python.org/downloads/) now.",
            "bold_marker": "**Python 3.14 is out [W1].** More text.",
            "url_punct": "See https://peps.python.org/pep-0008/, then continue.",
            "not_italic": "Use a*b*c and snake_case_names and 2 * 3 * 4.",
            "unsafe_link": "Click [here](javascript:alert(1)) please.",
        }
    )
    assert "<em>walrus operator</em>" in out["italic"]["html"]
    assert "<em>containing scope</em>" in out["italic"]["html"]
    assert "*" not in out["italic"]["text"] and "_containing" not in out["italic"]["text"]
    assert '<a class="inline-link" href="https://www.python.org/downloads/"' in out["link"]["html"]
    assert out["link"]["text"] == "Read the downloads page now."
    assert '<button class="marker marker-w">W1</button>' in out["bold_marker"]["html"]
    assert out["bold_marker"]["html"].startswith("<div><p><strong>")
    assert 'href="https://peps.python.org/pep-0008/"' in out["url_punct"]["html"]
    assert "</a>, then continue." in out["url_punct"]["html"]
    assert "<em>" not in out["not_italic"]["html"]
    assert "javascript:" not in out["unsafe_link"]["html"].split("href=")[-1][:20]
    assert 'href="javascript' not in out["unsafe_link"]["html"]


def test_lists_nest_and_keep_their_numbering() -> None:
    text = (
        "Steps:\n\n1. First step\n   - detail a\n   - detail b\n2. Second step\n\n"
        "3. Third step after a blank line\n\n- plain bullet\n  continued line\n\nAfter."
    )
    html = run({"lists": text})["lists"]["html"]
    assert html.count("<ol>") == 1  # one numbered list across the blank line
    assert re.search(r"<li>First step<ul><li>detail a</li><li>detail b</li></ul></li>", html)
    assert "<li>Third step after a blank line</li></ol>" in html
    assert "<ul><li>plain bullet<br></br>continued line</li></ul><p>After.</p>" in html
    started = run({"start": "4. Fourth\n5. Fifth"})["start"]["html"]
    assert '<ol start="4">' in started


def test_long_whitespace_lines_render_quickly() -> None:
    """The page re-renders every 40 ms while streaming; one render of a line with
    30,000 spaces took about 0.36 s with the old regex trim and must stay fast."""
    import time

    line = "x" + " " * 30_000 + "y"
    started = time.monotonic()
    run({f"r{n}": line for n in range(10)})
    assert time.monotonic() - started < 2.0


def test_only_absolute_http_urls_become_links() -> None:
    urls = [
        "",
        "   ",
        "/relative/path",
        "javascript:alert(1)",
        "https://example.org/a",
        "HTTP://X.Y",
    ]
    assert run({}, urls=urls)["urls"] == [
        None,
        None,
        None,
        None,
        "https://example.org/a",
        "http://x.y/",
    ]


def test_the_sse_reader_handles_split_and_cr_line_ends() -> None:
    streams = {
        "crlf_split": [
            'event: token\r\ndata: {"text":"a"}\r',
            "\n\r\nevent: done\r\ndata: {}\r\n\r\n",
        ],
        "cr_only": ['event: token\rdata: {"text":"b"}\r\revent: done\rdata: {}\r\r'],
        "lf_bytes": [
            c for c in 'event: token\ndata: {"text":"\\u00e9"}\n\nevent: done\ndata: {}\n\n'
        ],
        "comment": [": keep-alive\n\n", 'event: done\ndata: {"status":"completed"}\n\n'],
    }
    out = run({}, streams=streams)["streams"]
    for name in ("crlf_split", "cr_only", "lf_bytes"):
        assert [f["event"] for f in out[name]] == ["token", "done"], name
    assert out["crlf_split"][0]["data"] == {"text": "a"}
    assert out["lf_bytes"][0]["data"]["text"] == "\u00e9"
    assert out["comment"] == [{"event": "done", "data": {"status": "completed"}}]


def test_stored_live_answers_leave_no_markdown_markers_visible() -> None:
    answers: dict[str, str] = {}
    for path in sorted((ASSIGNMENT_ROOT / "planning" / "evidence").glob("m4-live-2026*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        turns = list(data.get("turns") or []) + [data.get("degraded_turn") or {}]
        for index, turn in enumerate(turns):
            answer = turn.get("answer") if isinstance(turn, dict) else None
            if isinstance(answer, str) and answer:
                answers[f"{path.name}#{index}"] = answer
    assert len(answers) >= 8
    out = run(answers)
    for name in answers:
        visible = out[name]["text"]
        assert "**" not in visible, name
        assert not re.search(r"(?<![\w*])\*[^\s*][^*\n]*\*(?![\w*])", visible), name
        assert not re.search(r"\]\(https?://", visible), name


# ------------------------------------------------------------------ delta review (ADR 0039)


def test_hostile_lines_render_in_linear_time() -> None:
    """Findings D5 and D6: bracket runs, unclosed links, and punctuation runs inside
    a URL must not make a re-render slow (it runs every 40 ms while streaming)."""
    import time

    lines = {
        "brackets": "[" * 40_000,
        "links": "[a](https://a" * 4_000,
        "url_dots": "https://x/" + "." * 30_000 + "a",
        "stars": "**a*" * 5_000,
        "ticks": "`" * 40_000,
        "underscores": "_a " * 10_000,
    }
    started = time.monotonic()
    run({f"{name}{n}": text for name, text in lines.items() for n in range(5)})
    assert time.monotonic() - started < 3.0


def test_python_style_bold_code_and_emphasis_render_cleanly() -> None:
    out = run(
        {
            "args": "Use **`*args`** and **`**kwargs`** here.",
            "triple": "It is ***both*** at once.",
            "code_stars": "Write `a ** b` for powers.",
        }
    )
    assert "<strong><code>*args</code></strong>" in out["args"]["html"]
    assert "<strong><code>**kwargs</code></strong>" in out["args"]["html"]
    assert out["args"]["text"] == "Use *args and **kwargs here."
    assert "<strong><em>both</em></strong>" in out["triple"]["html"]
    assert "<code>a ** b</code>" in out["code_stars"]["html"]


def test_urls_with_balanced_parentheses_keep_their_whole_href() -> None:
    wiki = "https://en.wikipedia.org/wiki/Python_(programming_language)"
    out = run({"link": f"See [Python]({wiki}) now.", "bare": f"See {wiki}."})
    assert f'href="{wiki}"' in out["link"]["html"] and out["link"]["text"] == "See Python now."
    assert f'href="{wiki}"' in out["bare"]["html"]
    assert out["bare"]["html"].endswith("</a>.</p></div>")


def test_a_code_fence_inside_a_list_item_keeps_the_list() -> None:
    text = "1. Install:\n   ```sh\n   pip install x\n   ```\n2. Run it\n3. Done"
    html = run({"fence": text})["fence"]["html"]
    assert html.count("<ol>") == 1 and html.count("<li>") == 3
    assert '<li>Install:<pre class="code-block"><code>pip install x\n</code></pre></li>' in html


def test_link_text_never_holds_another_link_and_lists_may_start_at_zero() -> None:
    out = run({"nested": "[https://a.example](https://b.example)", "zero": "0. zero\n1. one"})
    assert out["nested"]["html"].count("<a ") == 1
    assert 'href="https://b.example/"' in out["nested"]["html"]
    assert '<ol start="0">' in out["zero"]["html"]


def test_the_page_counts_characters_as_the_server_does() -> None:
    emoji = "\U0001f600" * 5000  # 5,000 code points, 10,000 UTF-16 units
    assert run({}, counts=[emoji, "abc"])["counts"] == [5000, 3]


# ------------------------------------------------------------------ M6 page fixes (ADR 0048)


def test_a_bold_closer_never_follows_whitespace() -> None:
    """R13: bare *args/**kwargs on a line must not open a bold that a later ** closes,
    and a real bold on the same line keeps its markup (CommonMark right-flanking)."""
    out = run(
        {
            "then_bold": "Use **kwargs and *args; see **PEP 3102** [S1].",
            "signature": "def f(*args, **kwargs): pass and *args and **kwargs together",
            "unpack": "Write f(**kw, *a) or f(*a, **kw); both unpack.",
            "twice": "Pass **kwargs to g, and g forwards **kwargs on.",
            "glob": "Match *.py and **/*.txt files with **globbing**.",
            "dicts": "Merge with {**d1, **d2} in one expression.",
            "bold_italic": "A ***real*** one and ***not ***here.",
            "still_bold": "**Keyword-only arguments** follow *args, as in **PEP 3102**.",
            "d9": "**a * b is bold**",
        }
    )
    then_bold = out["then_bold"]["html"]
    assert "<strong>PEP 3102</strong>" in then_bold
    assert out["then_bold"]["text"] == "Use **kwargs and *args; see PEP 3102 S1."
    for name in ("signature", "unpack", "twice", "dicts"):
        assert "<strong>" not in out[name]["html"], name
    assert out["signature"]["text"] == (
        "def f(*args, **kwargs): pass and *args and **kwargs together"
    )
    assert "<strong>globbing</strong>" in out["glob"]["html"]
    assert out["glob"]["text"] == "Match *.py and **/*.txt files with globbing."
    assert out["bold_italic"]["html"].count("<strong>") == 1
    assert "<strong><em>real</em></strong>" in out["bold_italic"]["html"]
    assert "<strong>Keyword-only arguments</strong>" in out["still_bold"]["html"]
    assert "<strong>PEP 3102</strong>" in out["still_bold"]["html"]
    assert "<strong>a * b is bold</strong>" in out["d9"]["html"]


def test_markdown_link_urls_may_hold_quotes_apostrophes_and_brackets() -> None:
    """R14: a Markdown link's URL ends only at whitespace or an unbalanced parenthesis,
    as before 1e604de; a bare URL still stops before quotes and brackets, and no link
    ever points at an address the length bound cut short."""
    moore = "https://en.wikipedia.org/wiki/Moore's_law"
    long_url = "https://example.com/" + "a" * 3000
    out = run(
        {
            "apostrophe": f"[Moore's law]({moore}) is not a PEP.",
            "quote": '[x](https://example.com/a"b) here',
            "angle": "[x](https://example.com/<b>) here",
            "brackets": "[search](https://example.com/?tags[]=python&tags[]=pep) [W1]",
            "wiki": "[Python](https://en.wikipedia.org/wiki/Python_(programming_language)).",
            "marker_after": "[PEP 8](https://peps.python.org/pep-0008/)[S1]",
            "bare_quote": 'Open "https://example.com/a" now.',
            "bare_marker": "See https://peps.python.org/pep-0008/[S1].",
            "too_long": f"[long]({long_url})",
            "too_long_bare": f"See {long_url} now.",
            "unsafe": "[x](javascript:alert('1'))",
        }
    )
    assert f'href="{moore}"' in out["apostrophe"]["html"]
    assert out["apostrophe"]["text"] == "Moore's law is not a PEP."
    assert 'href="https://example.com/a%22b"' in out["quote"]["html"]
    assert out["quote"]["text"] == "x here"
    assert 'href="https://example.com/%3Cb%3E"' in out["angle"]["html"]
    assert 'href="https://example.com/?tags[]=python&tags[]=pep"' in out["brackets"]["html"]
    assert out["brackets"]["text"] == "search W1"
    assert (
        'href="https://en.wikipedia.org/wiki/Python_(programming_language)"'
        in (out["wiki"]["html"])
    )
    assert out["marker_after"]["html"].count("<a ") == 1
    assert '<button class="marker marker-s">S1</button>' in out["marker_after"]["html"]
    assert 'href="https://example.com/a"' in out["bare_quote"]["html"]
    assert 'href="https://peps.python.org/pep-0008/"' in out["bare_marker"]["html"]
    assert '<button class="marker marker-s">S1</button>' in out["bare_marker"]["html"]
    for name in ("too_long", "too_long_bare"):
        assert "<a " not in out[name]["html"], name
        assert long_url in out[name]["text"], name
    assert "href" not in out["unsafe"]["html"]


def test_a_link_url_never_swallows_a_citation_marker() -> None:
    """R14: brackets may appear in a link's URL, but a citation marker inside the
    parentheses stays a marker chip, never part of an address."""
    out = run(
        {
            "inside": "[PEP 8](https://peps.python.org/pep-0008/[S1]) text",
            "web": "[the post](https://blog.python.org/[W2]) text",
            "index": "[item](https://example.com/list[0]) text",
            "letters": "[x](https://example.com/[Section]) text",
        }
    )
    for name in ("inside", "web"):
        assert "[S1]" not in out[name]["html"] and "[W2]" not in out[name]["html"], name
        assert '<button class="marker' in out[name]["html"], name
    assert 'href="https://example.com/list[0]"' in out["index"]["html"]
    assert out["index"]["text"] == "item text"
    assert 'href="https://example.com/[Section]"' in out["letters"]["html"]


def test_link_urls_and_closers_stay_linear_on_hostile_lines() -> None:
    """R13 and R14 widen two patterns (a closer lookbehind; brackets, quotes, and
    angle brackets in link URLs); hostile lines aimed at them must stay fast."""
    import time

    lines = {
        "closing_brackets": "[a](https://" + "]" * 40_000,
        "opening_brackets": "[a](https://x[" * 3_000,
        "nested_links": "[a](https://x[b](https://c)" * 1_500,
        "quotes": "[a](https://" + "'" * 40_000,
        "angles": "[a](https://" + "<" * 40_000,
        "bound": ("[a](https://" + "[" * 2_049 + " ") * 20,
        "spaced_closers": "**a **" * 7_000,
        "spaced_bold_italic": "***a ***" * 5_000,
    }
    started = time.monotonic()
    run({f"{name}{n}": text for name, text in lines.items() for n in range(5)})
    assert time.monotonic() - started < 3.0


def test_a_fence_at_an_outer_items_indent_joins_that_item() -> None:
    """R15: a fence after a sub-list, at the outer item's indentation, belongs to the
    outer item after the sub-list; a deeper fence still joins the last sub-item (D7)."""
    outer = "1. Outer\n   - inner a\n   - inner b\n   ```\n   code\n   ```\n2. Next"
    deeper = "1. Outer\n   - inner a\n      ```\n      code\n      ```\n2. Next"
    bullets = "- Outer\n  - inner\n  ```\n  code\n  ```\n- Next"
    blank = "1. Outer\n   - inner a\n\n   ```\n   code\n   ```\n2. Next"
    out = run({"outer": outer, "deeper": deeper, "bullets": bullets, "blank": blank})
    code = '<pre class="code-block"><code>code\n</code></pre>'
    assert out["outer"]["html"] == (
        f"<div><ol><li>Outer<ul><li>inner a</li><li>inner b</li></ul>{code}</li>"
        "<li>Next</li></ol></div>"
    )
    assert out["deeper"]["html"] == (
        f"<div><ol><li>Outer<ul><li>inner a{code}</li></ul></li><li>Next</li></ol></div>"
    )
    assert out["bullets"]["html"] == (
        f"<div><ul><li>Outer<ul><li>inner</li></ul>{code}</li><li>Next</li></ul></div>"
    )
    assert f"</ul>{code}</li><li>Next</li></ol>" in out["blank"]["html"]


# ------------------------------------------------------------------ f1816c4 review (ADR 0049)


# Built with chr() so this file stays ASCII (the formatter would turn \u escapes into the
# characters themselves).
FEFF, NBSP, LS, PS = chr(0xFEFF), chr(0xA0), chr(0x2028), chr(0x2029)
CJK_NOTE = "".join(map(chr, (0x6CE8, 0x610F, 0xFF1A)))  # "note:" with a fullwidth colon
CJK_HERE = "".join(map(chr, (0x8FD9, 0x91CC)))  # "here"


def test_a_bold_closer_never_follows_an_opening_bracket_or_quote() -> None:
    """F1/C22: a `**` right after an opening bracket or quote, with a word after it,
    opens nothing it could close, so call and dict idioms with bare **kwargs stay text;
    a real bold beside them still renders, and punctuation before a closer that ends a
    word (`**Note:**text`, CJK punctuation) still closes."""
    out = run(
        {
            "forward": "Forward **kwargs via g(**kwargs); see **PEP 692** [S1].",
            "calls": "def f(*args, **kwargs) calls g(**kwargs) [S1].",
            "def": "def f(**kwargs): return g(**kwargs)",
            "pep448": "PEP 448 lets you write f(**a, **b) and dict(**a, **b) [S1].",
            "dict": "Use dict(**a) or {**b} to copy a mapping.",
            "quoted": 'The "**kwargs" parameter and "**opts" here.',
            "note": "**Note:**text after it.",
            "cjk": f"**{CJK_NOTE}**{CJK_HERE}",
        }
    )
    assert out["forward"]["html"].count("<strong>") == 1
    assert "<strong>PEP 692</strong>" in out["forward"]["html"]
    assert out["forward"]["text"] == "Forward **kwargs via g(**kwargs); see PEP 692 S1."
    for name in ("calls", "def", "pep448", "dict", "quoted"):
        assert "<strong>" not in out[name]["html"], name
    assert out["def"]["text"] == "def f(**kwargs): return g(**kwargs)"
    assert "<strong>Note:</strong>text" in out["note"]["html"]
    assert f"<strong>{CJK_NOTE}</strong>" in out["cjk"]["html"]


def test_only_commonmark_whitespace_blocks_a_bold_closer() -> None:
    """F3: U+FEFF, U+2028, U+2029 and vertical tab are not CommonMark whitespace, so a
    closer after them still closes (as at d528e58); a real space still blocks it."""
    out = run(
        {
            "feff": f"**a{FEFF}** b",
            "ls": f"**a{LS}** b",
            "ps": f"**a{PS}** b",
            "vt": "**a\x0b** b",
            "triple": f"***a{FEFF}*** b",
            "space": "**a ** b",
            "nbsp": f"**a{NBSP}** b",
        }
    )
    for name in ("feff", "ls", "ps", "vt"):
        assert out[name]["html"].startswith("<div><p><strong>a"), name
    assert out["triple"]["html"].startswith("<div><p><strong><em>a")
    for name in ("space", "nbsp"):
        assert "<strong>" not in out[name]["html"], name


def test_the_url_bound_is_judged_by_where_the_url_would_end() -> None:
    """F4/F21, F5/F20, C24: a URL whose body is exactly at the 2,048-unit bound and is
    followed by sentence punctuation is still linked; a URL that goes on past the
    bound, also inside a Markdown link with an apostrophe, quote, or brackets, or with
    a parenthesized group at the cut, is shown as text, never as a link to a
    shortened address."""
    exact = "https://example.com/" + "a" * 2036  # body after https:// is 2,048 units
    near = "https://example.com/" + "a" * 2035
    moore = "https://en.wikipedia.org/wiki/Moore's_law?ref=" + "x" * 2100
    out = run(
        {
            "exact_period": f"The signed link is {exact}. Use it today.",
            "near_ellipsis": f"See {near}... then go on.",
            "exact_space": f"See {exact} now.",
            "over_apostrophe": f"See [Moore's law]({moore}) today.",
            "over_quote": '[x](https://example.com/a"' + "b" * 2100 + ")",
            "over_brackets": "[s](https://example.com/?tags[]=" + "c" * 2100 + ")",
            "over_group_link": f"See [the page]({exact}(b)c) for details.",
            "over_group_bare": f"See {exact}(b)c now.",
            "over_plain": "See https://example.com/" + "d" * 3000 + " now.",
        }
    )
    assert f'href="{exact}"' in out["exact_period"]["html"]
    assert out["exact_period"]["html"].count("<a ") == 1
    assert "</a>. Use it today." in out["exact_period"]["html"]
    assert f'href="{near}"' in out["near_ellipsis"]["html"]
    assert f'href="{exact}"' in out["exact_space"]["html"]
    for name in (
        "over_apostrophe",
        "over_quote",
        "over_brackets",
        "over_group_link",
        "over_group_bare",
        "over_plain",
    ):
        assert "<a " not in out[name]["html"], name
    assert moore in out["over_apostrophe"]["text"]
    assert out["over_group_bare"]["text"] == f"See {exact}(b)c now."


def test_fences_under_tab_indented_and_blank_separated_items() -> None:
    """F6: a tab-indented fence deeper than a sub-list marker stays in the sub-item
    (indents compare in columns, as at d528e58 and in CommonMark). F8: a blank line
    before a list item's fence does not end the list at the next indented line."""
    tabs = (
        "1. Install the tools:\n\t- on Linux\n\t\t```\n\t\tpip install example\n\t\t```\n2. Run it"
    )
    minimal = "- a\n  - b\n\t```\n\tcode\n\t```"
    outer_tab = "1. a\n\t- b\n\t```\n\tcode\n\t```\n2. c"
    blank = "1. Install:\n\n   ```bash\n   pip install x\n   ```\n   Then run it.\n2. Next"
    out = run({"tabs": tabs, "minimal": minimal, "outer_tab": outer_tab, "blank": blank})
    code = '<pre class="code-block"><code>{}\n</code></pre>'
    assert f"<li>on Linux{code.format('pip install example')}</li>" in out["tabs"]["html"]
    assert out["tabs"]["html"].count("<ol>") == 1
    assert f"<li>b{code.format('code')}</li>" in out["minimal"]["html"]
    assert f"<ul><li>b</li></ul>{code.format('code')}</li>" in out["outer_tab"]["html"]
    assert out["blank"]["html"] == (
        f"<div><ol><li>Install:{code.format('pip install x')}<br></br>Then run it.</li>"
        "<li>Next</li></ol></div>"
    )


def test_a_code_block_text_is_set_once() -> None:
    """F17: appending to a code element's text per line is quadratic in a real browser;
    the lines are collected and the text set once, also for a fence still open while
    the answer streams."""
    body = "".join(f"line {n}\n" for n in range(300))
    out = run({"closed": f"```\n{body}```\nAfter.", "open": f"```py\n{body.rstrip()}"})
    for name in ("closed", "open"):
        assert out[name]["codeSets"] == [1], name
        assert f"<code>{body}</code>" in out[name]["html"], name


def test_tables_quotes_rules_and_deep_headings_render_as_elements() -> None:
    """F7: GFM pipe tables, blockquotes, thematic breaks, and headings of levels 1 to 6
    (ATX and setext) render as elements, not raw Markdown."""
    table = "| PEP | Topic |\n| --- | :---: |\n| 8 | Style guide [S1] |\n| 20 | **Zen** |\n\nAfter."
    out = run(
        {
            "table": table,
            "escaped": "| a \\| b | c |\n|---|---|\n| 1 |\n| 2 | 3 | 4 |",
            "no_delimiter": "a | b\nno delimiter here",
            "mismatch": "| a | b |\n| --- |\n| 1 | 2 |",
            "quote": "> Beautiful is better than ugly.\n> Explicit is better than implicit.\n>\n"
            "> Simple is better.\n\nAfter.",
            "rules": "Before.\n\n---\n\n* * *\n\n_ _ _\n- - -",
            "setext": "Title\n===\nSubtitle\n---\nText",
            "deep": "##### Five\n###### Six\n####### seven",
            "equals": "===",
        }
    )
    t = out["table"]["html"]
    assert '<div class="table-wrap"><table class="answer-table"><thead><tr>' in t
    assert '<th>PEP</th><th class="align-center">Topic</th>' in t
    assert '<td>8</td><td class="align-center">Style guide <button class="marker marker-s">' in t
    assert '<td>20</td><td class="align-center"><strong>Zen</strong></td>' in t
    assert t.endswith("</tbody></table></div><p>After.</p></div>")
    e = out["escaped"]["html"]
    assert "<th>a | b</th><th>c</th>" in e
    assert "<tr><td>1</td><td></td></tr><tr><td>2</td><td>3</td></tr>" in e
    for name in ("no_delimiter", "mismatch"):
        assert "<table" not in out[name]["html"], name
    q = out["quote"]["html"]
    assert q.startswith('<div><blockquote class="answer-quote"><p>Beautiful is better')
    assert "<br></br>Explicit is better than implicit.</p><p>Simple is better.</p>" in q
    assert q.endswith("</blockquote><p>After.</p></div>")
    assert out["rules"]["html"].count('<hr class="answer-rule">') == 4
    assert "---" not in out["rules"]["text"] and "* *" not in out["rules"]["text"]
    s = out["setext"]["html"]
    assert '<p class="answer-heading">Title</p><p class="answer-heading">Subtitle</p>' in s
    d = out["deep"]["html"]
    assert '<p class="answer-heading">Five</p><p class="answer-heading">Six</p>' in d
    assert "<p>####### seven</p>" in d
    assert out["equals"]["html"] == "<div><p>===</p></div>"


def test_new_block_rules_stay_linear_on_hostile_lines() -> None:
    """F7: the table, quote, rule, and heading rules read each line a fixed number of
    times; hostile inputs must stay fast."""
    import time

    lines = {
        "pipes": "|" * 40_000,
        "rows": "| a | b |\n" * 4_000,
        "fake_tables": "| a | b |\n| - |\n" * 2_000,
        "wide": "|".join(["a"] * 10_000) + "\n" + "|".join(["-"] * 10_000),
        "quotes": "> a\n" * 8_000,
        "rules": "- - - - - - x\n" * 3_000,
        "dashes": "-" * 40_000,
        "hashes": "#" * 40_000 + " x",
        "setext": "a\n---\n" * 5_000,
        "escapes": "\\|" * 20_000,
    }
    started = time.monotonic()
    run({f"{name}{n}": text for name, text in lines.items() for n in range(2)})
    assert time.monotonic() - started < 3.0


def test_a_malformed_link_under_the_bound_keeps_the_markup_after_it() -> None:
    """ADR 0049: only a Markdown link whose URL is over the bound is shown whole as
    text; any other malformed link keeps the bare-URL handling, so emphasis after its
    URL still renders (found by the reviewers' link fuzz)."""
    out = run(
        {
            "quote_then_em": "[t](https://e.x/'*a* [t](https://e.x/))[S1]",
            "no_close": "[t](https://example.com/page'*really* good",
        }
    )
    assert "<em>a</em>" in out["quote_then_em"]["html"]
    assert "<em>really</em>" in out["no_close"]["html"]
    assert 'href="https://example.com/page"' in out["no_close"]["html"]


def table_answers(size: int) -> dict[str, str]:
    """Answers of about `size` characters that stress pipe tables: a 64-column header over
    many one-cell rows, a header far over the column bound, ragged rows far wider than
    their header, full 64-cell rows, and tables back to back."""

    def fill(head: list[str], row: str) -> str:
        lines = list(head)
        length = sum(len(line) + 1 for line in lines)
        while length + len(row) + 1 <= size:
            lines.append(row)
            length += len(row) + 1
        return "\n".join(lines)

    def header(cols: int) -> list[str]:
        return ["|" + "h|" * cols, "|" + "-|" * cols]

    return {
        "wide_header_short_rows": fill(header(64), "|x|"),
        "header_over_the_bound": fill(header(3000), "|x|"),
        "ragged_rows": fill(header(2), "|" + "y|" * 300),
        "full_rows": fill(header(64), "|" + "z|" * 64),
        "tables_back_to_back": fill([], "|a|b|\n|-|-|\n|c|d|\n"),
    }


def test_pipe_tables_render_in_linear_size_and_time() -> None:
    """Finding 1 of the review of 416dca7: padding every row to the header's width made a
    wide header over many short rows quadratic (millions of elements for a 19 KB
    answer). Over 100,000-character answers with wide, over-wide, ragged, and full
    tables, the page creates at most one element per character (a linear bound on the
    rendered size), and doubling the answer at most about doubles the render time, which
    stays far under the seconds the quadratic padding took."""
    out = run(
        {},
        measure={
            **{f"{k}@50k": v for k, v in table_answers(50_000).items()},
            **{f"{k}@100k": v for k, v in table_answers(100_000).items()},
        },
    )
    measured = out["measured"]
    for name in table_answers(100_000):
        half, full = measured[f"{name}@50k"], measured[f"{name}@100k"]
        assert full["chars"] > 99_000, name
        assert full["elements"] <= full["chars"], (name, full)
        assert full["ms"] <= 3 * half["ms"] + 50, (name, half, full)
        assert full["ms"] < 2_000, (name, full)
    # Over the column bound the header stays text; within it, a table renders.
    texts = run(
        {
            "over": "|" + "h|" * 65 + "\n|" + "-|" * 65 + "\n|x|",
            "at": "|" + "h|" * 64 + "\n|" + "-|" * 64 + "\n|x|",
        }
    )
    assert "<table" not in texts["over"]["html"] and "h|h|h" in texts["over"]["text"]
    assert '<td>x</td><td colspan="63"></td>' in texts["at"]["html"]


def test_indented_tables_quotes_and_rules_stay_inside_their_list_item() -> None:
    """Finding 8 of the review of 416dca7: an indented table, blockquote, or thematic
    break under a list item belongs to that item, so the list goes on (one <ol>, the
    numbering kept); an unindented one still ends the list."""
    out = run(
        {
            "table": "1. First\n   | a | b |\n   |---|---|\n   | 1 | 2 |\n2. Second",
            "quote": "- One\n  > quoted\n  > more\n- Two",
            "rule": "1. First\n   ---\n2. Second",
            "outdented": "1. First\n| a | b |\n|---|---|\n| 1 | 2 |\n2. Second",
        }
    )
    table = out["table"]["html"]
    assert table.count("<ol>") == 1 and table.count("<li>") == 2
    assert table.index("<table") < table.index("Second") and "<ol start" not in table
    assert '<li>First<div class="table-wrap"><table class="answer-table">' in table
    quote = out["quote"]["html"]
    assert quote.count("<ul>") == 1 and '<li>One<blockquote class="answer-quote">' in quote
    assert "<p>quoted<br></br>more</p></blockquote></li><li>Two</li>" in quote
    rule = out["rule"]["html"]
    assert rule.count("<ol>") == 1 and '<li>First<hr class="answer-rule"></hr></li>' in rule
    outdented = out["outdented"]["html"]
    assert outdented.count("<ol") == 2 and '<ol start="2">' in outdented


def test_a_table_body_ends_at_a_line_that_starts_another_block() -> None:
    """Finding 8: a heading, list item, blockquote, rule, fence, or Notes line after a
    table starts its own block even when it holds a pipe, as in GFM."""
    head = "| a | b |\n|---|---|\n| 1 | 2 |\n"
    out = run(
        {
            "heading": head + "## Next | part",
            "bullet": head + "- item | with pipe",
            "quote": head + "> quoted | pipe",
            "fence": head + "```\nx | y\n```",
            "row": head + "| 3 | 4 |",
        }
    )
    for name in ("heading", "bullet", "quote", "fence"):
        html = out[name]["html"]
        assert html.count("<tr>") == 2, name
    assert '<p class="answer-heading">Next | part</p>' in out["heading"]["html"]
    assert "<li>item | with pipe</li>" in out["bullet"]["html"]
    assert '<blockquote class="answer-quote"><p>quoted | pipe</p>' in out["quote"]["html"]
    assert out["row"]["html"].count("<tr>") == 3


def test_long_example_labels_and_routing_reasons_wrap_on_a_narrow_screen() -> None:
    """Finding 6: the URL example's label and the routing box's reasons break long tokens
    instead of overflowing at 360 px and below (checked in the browser too)."""
    css = (ASSIGNMENT_ROOT / "static" / "styles.css").read_text(encoding="utf-8")
    example = css[css.index(".example {") : css.index("}", css.index(".example {"))]
    assert "overflow-wrap: anywhere" in example and "max-width: 100%" in example
    assert ".routing p, .routing-hops li { overflow-wrap: anywhere; }" in css


def test_loose_lists_keep_indented_tables_and_rules_in_their_item() -> None:
    """U8 of the review of d1ebf4a: in a loose list (blank lines between blocks), an
    indented table or thematic break after a blank line stays in its item, as a quote
    does, so the list and its numbering go on (markdown-it does the same)."""
    out = run(
        {
            "table": "1. Step one\n\n   | k | v |\n   |---|---|\n   | 1 | 2 |\n\n2. Step two",
            "rule": "- a\n\n  ***\n\n- b",
            "quote": "1. Step one\n\n   > note\n\n2. Step two",
        }
    )
    table = out["table"]["html"]
    assert table.count("<ol") == 1 and '<li>Step one<div class="table-wrap">' in table
    rule = out["rule"]["html"]
    assert rule.count("<ul>") == 1 and '<li>a<hr class="answer-rule"></hr></li><li>b</li>' in rule
    assert out["quote"]["html"].count("<ol") == 1


def test_under_indented_quotes_and_rules_end_the_list_as_in_commonmark() -> None:
    """U9 of the review of d1ebf4a: a quote or rule indented less than the item's
    content column (marker, then its spaces) is not part of the item; it ends the list,
    as in CommonMark."""
    out = run(
        {
            "quote": "1. one\n  > q\n2. two",
            "rule": "- one\n ---\n- two",
            "wide_marker": "-   a\n  > q",
            "two_digit": "10. a\n   > q",
        }
    )
    quote = out["quote"]["html"]
    assert "<ol><li>one</li></ol><blockquote" in quote and '<ol start="2">' in quote
    rule = out["rule"]["html"]
    assert '<ul><li>one</li></ul><hr class="answer-rule"></hr><ul><li>two</li></ul>' in rule
    assert "<ul><li>a</li></ul><blockquote" in out["wide_marker"]["html"]
    assert "</ol><blockquote" in out["two_digit"]["html"]
