"""Regression tests for the chat-page findings of the final M5 review (R13, R14, R15,
R16, R25, R26, R28, R29), run in Node against the whole `static/app.js`.

The real page script runs unchanged in a `vm` context with a small DOM shim, a
virtual clock (timers and `performance.now()` advance only when a test says so),
and a scripted `fetch()`. A test drives the page only through its own wiring (form
submit, Stop, health refresh) and reads what the page shows. Every server answer is
a labeled test double written in the test; nothing touches the network.

`A2_APP_JS` (tests only) points the module at another copy of the page script, so the
same tests can be run against an earlier revision to show that they fail there.
When `node` is not installed the tests are skipped: the page needs no Node.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from src.config import ASSIGNMENT_ROOT

APP_JS = Path(os.environ.get("A2_APP_JS") or ASSIGNMENT_ROOT / "static" / "app.js")
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

HARNESS = r"""
"use strict";
const fs = require("fs");
const vm = require("vm");
const input = JSON.parse(fs.readFileSync(0, "utf8"));

// Virtual clock: timers run only inside advance().
let now = 0;
let nextId = 0;
const timers = new Map();
const setTimeoutV = (fn, ms, ...args) => {
  nextId += 1;
  timers.set(nextId, { at: now + Math.max(0, Number(ms) || 0), fn: () => fn(...args), every: 0 });
  return nextId;
};
const setIntervalV = (fn, ms) => {
  nextId += 1;
  const every = Math.max(1, Number(ms) || 1);
  timers.set(nextId, { at: now + every, fn, every });
  return nextId;
};
const clearV = (id) => { timers.delete(id); };
const flush = async () => {
  for (let i = 0; i < 40; i += 1) await new Promise((r) => setImmediate(r));
};

// DOM shim: only what the page uses.
const byId = new Map();
class TextNode {
  constructor(t) { this.tag = "#text"; this.text = String(t); this.parent = null; }
  get textContent() { return this.text; }
  set textContent(v) { this.text = String(v); }
}
class Elem {
  constructor(tag) {
    this.tag = tag; this.children = []; this.parent = null; this.attrs = {}; this.dataset = {};
    this.className = ""; this.hidden = false; this.disabled = false; this.value = "";
    this.title = "";
    this.listeners = {}; this.scrollTop = 0; this.scrollHeight = 0; this.clientHeight = 0;
    this.open = false; this._id = "";
    const self = this;
    this.classList = {
      list: () => self.className.split(" ").filter(Boolean),
      add(...names) {
        const s = new Set(this.list());
        names.forEach((n) => s.add(n));
        self.className = [...s].join(" ");
      },
      remove(...names) {
        self.className = this.list().filter((n) => !names.includes(n)).join(" ");
      },
      contains(name) { return this.list().includes(name); },
      toggle(name, force) {
        const on = force === undefined ? !this.contains(name) : Boolean(force);
        if (on) this.add(name); else this.remove(name);
        return on;
      },
    };
  }
  get id() { return this._id; }
  set id(v) { this._id = String(v); byId.set(this._id, this); }
  appendChild(c) {
    if (c.parent) c.parent.children = c.parent.children.filter((x) => x !== c);
    c.parent = this; this.children.push(c); return c;
  }
  replaceChildren(...nodes) {
    for (const c of this.children) c.parent = null;
    this.children = []; nodes.forEach((n) => this.appendChild(n));
  }
  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter((x) => x !== this);
    this.parent = null;
  }
  get textContent() { return this.children.map((c) => c.textContent).join(""); }
  set textContent(v) {
    this.replaceChildren();
    const s = String(v);
    if (s) this.appendChild(new TextNode(s));
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  dispatch(type) {
    for (const fn of this.listeners[type] || []) fn({ type, target: this, preventDefault() {} });
  }
  set href(v) { this.attrs.href = String(v); }
  get href() { return this.attrs.href; }
  set start(v) { this.attrs.start = String(v); }
  set target(v) {}
  set rel(v) {}
  set type(v) {}
  get offsetWidth() { return 1; }
  focus() {}
  scrollIntoView() {}
}
const IDS = ["chat-form", "query", "send", "stop", "reset", "counter", "form-error", "activity",
  "transcript", "empty-state", "notice", "session-id", "health-badge", "health-panel",
  "health-list", "health-raw", "health-refresh", "trace-list", "trace-turn", "trace-empty",
  "trace-filter", "citation-list", "citations-turn", "citations-empty"];
for (const id of IDS) { const n = new Elem("div"); n.id = id; }
const $ = (id) => byId.get(id);
$("trace-filter").value = "all";
$("notice").hidden = true;
$("stop").hidden = true;
$("transcript").appendChild($("empty-state"));
const document = {
  getElementById: (id) => byId.get(id) || null,
  createElement: (t) => new Elem(t),
  createTextNode: (t) => new TextNode(t),
  querySelectorAll: () => [],
};

// Scripted fetch: GET health answers input.health; each POST takes the next planned
// response. A planned stream sends its frames, then closes, fails, or hangs until Stop.
let health = input.health;
const planned = [];
const posts = [];
const abortError = () => {
  const e = new Error("The operation was aborted.");
  e.name = "AbortError";
  return e;
};
function response(plan, signal) {
  const status = plan.status || 200;
  const encoder = new TextEncoder();
  const chunks = (plan.frames || []).map(([event, data]) =>
    encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
  let i = 0;
  const reader = {
    read() {
      if (signal && signal.aborted) return Promise.reject(abortError());
      if (i < chunks.length) {
        i += 1;
        return Promise.resolve({ value: chunks[i - 1], done: false });
      }
      const end = plan.end || "close";
      if (end === "close") return Promise.resolve({ value: undefined, done: true });
      if (end === "error") return Promise.reject(new TypeError("network error"));
      return new Promise((_, reject) => {
        signal.addEventListener("abort", () => reject(abortError()), { once: true });
      });
    },
  };
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => (plan.body === undefined ? {} : plan.body),
    body: { getReader: () => reader },
  };
}
async function fetchV(url, opts = {}) {
  if (String(url) === "health") return { ok: true, status: 200, json: async () => health };
  const plan = planned.shift() || { status: 500, body: { message: "no planned response" } };
  posts.push({ t: now, status: plan.status || 200 });
  const signal = opts.signal;
  if (signal && signal.aborted) throw abortError();
  if (plan.delay) {
    await new Promise((resolve, reject) => {
      setTimeoutV(resolve, plan.delay);
      if (signal) signal.addEventListener("abort", () => reject(abortError()), { once: true });
    });
  }
  return response(plan, signal);
}

const ctx = {
  document, fetch: fetchV, performance: { now: () => now }, TextDecoder, TextEncoder,
  AbortController, URL, console,
  setTimeout: setTimeoutV, clearTimeout: clearV, setInterval: setIntervalV, clearInterval: clearV,
  crypto: { randomUUID: () => "00000000-0000-4000-8000-000000000000" },
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(input.app, "utf8"), ctx, { filename: "app.js" });

// Every change of the page notice, with the virtual time it was seen.
const notices = [];
let lastNotice = "";
function watch() {
  const n = $("notice");
  const key = JSON.stringify([n.hidden, n.dataset.kind || "", n.textContent]);
  if (key !== lastNotice) {
    lastNotice = key;
    notices.push({ t: now, hidden: n.hidden, kind: n.dataset.kind || "", text: n.textContent });
  }
}
async function advance(ms) {
  const end = now + ms;
  for (;;) {
    await flush();
    watch();
    let pick = null;
    for (const entry of timers) {
      if (entry[1].at <= end && (pick === null || entry[1].at < pick[1].at)) pick = entry;
    }
    if (!pick) break;
    const [id, t] = pick;
    now = Math.max(now, t.at);
    if (t.every) t.at += t.every; else timers.delete(id);
    t.fn();
  }
  now = end;
  await flush();
  watch();
}

function show(n) {
  if (n.tag === "#text") return n.text.replace(/</g, "&lt;");
  const cls = n.className ? ` class="${n.className}"` : "";
  const attrs = Object.entries(n.attrs).map(([k, v]) => ` ${k}="${v}"`).join("");
  return `<${n.tag}${cls}${attrs}>${n.children.map(show).join("")}</${n.tag}>`;
}
function find(node, cls) {
  if (node.classList && node.classList.contains(cls)) return node;
  for (const c of node.children || []) { const hit = find(c, cls); if (hit) return hit; }
  return null;
}
function lines(box) {
  const out = [];
  for (const c of box.children) {
    if (c.tag === "ol") for (const li of c.children) out.push(`hop: ${li.textContent}`);
    else if (c.tag !== "button" && !c.classList.contains("table-wrap")) out.push(c.textContent);
  }
  return out;
}
function snapshot() {
  const turns = $("transcript").children.filter((c) => c.classList.contains("turn"));
  return {
    turns: turns.map((root) => ({
      status: find(root, "turn-status").textContent,
      answer: show(find(root, "answer")),
      answerText: find(root, "answer").textContent,
      errors: find(root, "turn-errors").textContent,
      routing: lines(find(root, "routing")),
      routingHtml: show(find(root, "routing")),
    })),
    citations: {
      heading: $("citations-turn").textContent,
      empty: $("citations-empty").textContent,
      emptyHidden: $("citations-empty").hidden,
      items: $("citation-list").children.length,
    },
    health: {
      badge: $("health-badge").textContent,
      names: $("health-list").children.map((li) => li.children[1].textContent),
      rows: $("health-list").children.map((li) => li.textContent),
    },
  };
}

(async () => {
  const out = { snapshots: {}, notices, posts };
  await flush();
  for (const step of input.steps) {
    if (step.do === "send") {
      for (const plan of step.responses || []) planned.push(plan);
      $("query").value = step.query;
      $("chat-form").dispatch("submit");
      await flush();
      watch();
    } else if (step.do === "advance") {
      await advance(step.ms);
    } else if (step.do === "stop") {
      $("stop").dispatch("click");
      await flush();
      watch();
    } else if (step.do === "snapshot") {
      out.snapshots[step.name] = snapshot();
    }
  }
  process.stdout.write(JSON.stringify(out));
})().catch((error) => {
  process.stderr.write(String(error && error.stack));
  process.exit(1);
});
"""

HEALTH_OK: dict[str, Any] = {"status": "ok", "components": {"graph": {"status": "ok"}}}


def page(steps: list[dict[str, Any]], health: dict[str, Any] | None = None) -> Any:
    assert APP_JS.is_file(), f"page script not found: {APP_JS}"
    assert NODE is not None
    payload = json.dumps({"app": str(APP_JS), "steps": steps, "health": health or HEALTH_OK})
    result = subprocess.run(
        [NODE, "-e", HARNESS], input=payload, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


# Test doubles for the server's SSE frames (shapes as in src/api/chat.py).
def trace(event_type: str, **fields: Any) -> list[Any]:
    return ["trace", {"kind": "trace", "type": event_type, **fields}]


def token(text: str) -> list[Any]:
    return ["token", {"text": text}]


def done(status: str = "completed", **summary: Any) -> list[Any]:
    answer_status = "complete" if status == "completed" else None
    return ["done", {"status": status, "answer_status": answer_status, "summary": summary}]


def stream(*frames: list[Any], end: str = "close") -> dict[str, Any]:
    return {"status": 200, "frames": list(frames), "end": end}


def send(query: str, *responses: dict[str, Any]) -> dict[str, Any]:
    return {"do": "send", "query": query, "responses": list(responses)}


def advance(ms: int) -> dict[str, Any]:
    return {"do": "advance", "ms": ms}


def snap(name: str) -> dict[str, Any]:
    return {"do": "snapshot", "name": name}


STOP: dict[str, Any] = {"do": "stop"}


def render(texts: dict[str, str]) -> dict[str, dict[str, str]]:
    """Each text streamed as one answered turn; returns each turn's rendered answer."""
    steps: list[dict[str, Any]] = []
    for name, text in texts.items():
        steps += [send(name, stream(token(text), done())), advance(100)]
    steps.append(snap("end"))
    turns = page(steps)["snapshots"]["end"]["turns"]
    assert len(turns) == len(texts)
    return {
        name: {"html": t["answer"], "text": t["answerText"]}
        for name, t in zip(texts, turns, strict=True)
    }


# ------------------------------------------------------------------ R13 bold closer


def test_r13_bare_args_and_kwargs_stay_text() -> None:
    cases = {
        "def": "def f(*args, **kwargs): pass and *args and **kwargs together",
        "call": "Write f(**kw, *a) or f(*a, **kw)",
        "item": "- *args and **kwargs: f(*args, **kwargs)",
    }
    out = render(cases)
    for name, text in cases.items():
        assert "<strong>" not in out[name]["html"], name
        assert out[name]["text"] == text.removeprefix("- "), name


def test_r13_a_real_bold_after_bare_kwargs_still_renders() -> None:
    out = render(
        {
            "pep": "Use **kwargs and *args; see **PEP 3102** [S1].",
            "glob": "Match *.py and **/*.txt files with **globbing**.",
            "unpack": "PEP 448 lets you write {**d1, **d2} in **one call** [S1].",
        }
    )
    assert out["pep"]["html"].count("<strong>") == 1
    assert "<strong>PEP 3102</strong>" in out["pep"]["html"]
    assert out["pep"]["text"].startswith("Use **kwargs and *args; see PEP 3102 ")
    assert out["glob"]["html"].count("<strong>") == 1
    assert "<strong>globbing</strong>" in out["glob"]["html"]
    assert "**/*.txt" in out["glob"]["text"]
    assert out["unpack"]["html"].count("<strong>") == 1
    assert "<strong>one call</strong>" in out["unpack"]["html"]
    assert "{**d1, **d2}" in out["unpack"]["text"]


def test_r13_control_ordinary_bold_is_unchanged() -> None:
    out = render(
        {
            "two": "**Keyword-only arguments** follow *args, as in **PEP 3102** [S2].",
            "inner_star": "Control: **a * b is bold** here.",
            "code": "Use **`**kwargs`** here.",
        }
    )
    assert "<strong>Keyword-only arguments</strong>" in out["two"]["html"]
    assert "<strong>PEP 3102</strong>" in out["two"]["html"]
    assert "<strong>a * b is bold</strong>" in out["inner_star"]["html"]
    assert "<strong><code>**kwargs</code></strong>" in out["code"]["html"]


# ------------------------------------------------------------------ R14 link URLs


def test_r14_link_urls_may_hold_apostrophes_quotes_and_angle_brackets() -> None:
    cases = {
        "moore": (
            "See [Moore's law](https://en.wikipedia.org/wiki/Moore's_law) for context.",
            "https://en.wikipedia.org/wiki/Moore's_law",
            "See Moore's law for context.",
        ),
        "conway": (
            "[Conway's Game of Life](https://en.wikipedia.org/wiki/Conway's_Game_of_Life)",
            "https://en.wikipedia.org/wiki/Conway's_Game_of_Life",
            "Conway's Game of Life",
        ),
        "quote": (
            '[q](https://example.com/search?q="x")',
            "https://example.com/search?q=%22x%22",
            "q",
        ),
        "angle": ("[tag](https://example.com/a<b>c)", "https://example.com/a%3Cb%3Ec", "tag"),
    }
    out = render({name: case[0] for name, case in cases.items()})
    for name, (_, href, text) in cases.items():
        html = out[name]["html"]
        assert html.count("<a ") == 1, name
        assert f'<a class="inline-link" href="{href}">' in html, name
        assert out[name]["text"] == text, name


def test_r14_link_hrefs_still_pass_the_url_filter() -> None:
    out = render(
        {
            "attr": '[x](https://a.example/"onmouseover="alert(1)) end',
            "script": "[x](https://a.example/<script>) end",
            "scheme": "[x](javascript:alert('1')) end",
        }
    )
    assert 'href="https://a.example/%22onmouseover=%22alert(1)"' in out["attr"]["html"]
    assert out["attr"]["text"] == "x end"
    assert 'href="https://a.example/%3Cscript%3E"' in out["script"]["html"]
    assert "<a " not in out["scheme"]["html"]
    assert out["scheme"]["text"] == "[x](javascript:alert('1')) end"


def test_r14_control_bare_urls_still_stop_at_quotes_and_parentheses_balance() -> None:
    wiki = "https://en.wikipedia.org/wiki/Python_(programming_language)"
    out = render(
        {
            "bare": "Bare: https://en.wikipedia.org/wiki/Moore's_law here.",
            "quoted": 'See "https://a.example/x" now.',
            "paren": f"See [Python]({wiki}) now.",
        }
    )
    assert 'href="https://en.wikipedia.org/wiki/Moore"' in out["bare"]["html"]
    assert 'href="https://a.example/x"' in out["quoted"]["html"]
    assert f'href="{wiki}"' in out["paren"]["html"] and out["paren"]["text"] == "See Python now."


def test_r13_r14_hostile_lines_still_render_in_linear_time() -> None:
    """The new bold closer and link URL class must keep a re-render fast (ADR 0039)."""
    lines = {
        "apostrophes": "[a](https://a'" * 3_000,
        "quotes": '[a](https://a"' * 3_000,
        "angles": "[a](https://a<" * 3_000,
        "long_quote_url": ("[" + "a" * 499 + "](https://" + "'" * 2049 + " ") * 15,
        "spaced_closers": "**a " * 10_000,
        "star_space": "** a **" * 6_000,
    }
    started = time.monotonic()
    render({f"{name}{n}": text for name, text in lines.items() for n in range(3)})
    assert time.monotonic() - started < 4.0


# ------------------------------------------------------------------ R15 fences in lists


def test_r15_a_fence_at_the_outer_items_indent_belongs_to_the_outer_item() -> None:
    out = render(
        {
            "ordered": "1. Outer\n   - inner a\n   - inner b\n   ```\n   code\n   ```\n2. Next",
            "bullets": "- Outer\n  - inner a\n  - inner b\n  ```\n  code\n  ```\n- Next",
            "blank": "1. Outer\n   - inner a\n   - inner b\n\n   ```\n   code\n   ```\n2. Next",
        }
    )
    fence = '<pre class="code-block"><code>code\n</code></pre>'
    inner = "<li>inner a</li><li>inner b</li></ul>"
    assert f"<ol><li>Outer<ul>{inner}{fence}</li><li>Next</li></ol>" in out["ordered"]["html"]
    assert f"<ul><li>Outer<ul>{inner}{fence}</li><li>Next</li></ul>" in out["bullets"]["html"]
    assert f"<ol><li>Outer<ul>{inner}{fence}</li><li>Next</li></ol>" in out["blank"]["html"]


def test_r15_control_a_deeper_fence_still_belongs_to_the_sub_item() -> None:
    out = render(
        {
            "deeper": (
                "1. Outer\n   - inner a\n   - inner b\n     ```\n     code\n     ```\n2. Next"
            ),
            "single": "1. Install:\n   ```sh\n   pip install x\n   ```\n2. Run it",
        }
    )
    fence = '<pre class="code-block"><code>code\n</code></pre>'
    assert f"<li>inner b{fence}</li></ul></li><li>Next</li></ol>" in out["deeper"]["html"]
    single = out["single"]["html"]
    assert '<li>Install:<pre class="code-block"><code>pip install x\n</code></pre></li>' in single
    assert single.count("<ol>") == 1 and single.count("<li>") == 2


# ------------------------------------------------------------------ R16 wake notice


def test_r16_no_cold_start_notice_while_retrying_after_stop() -> None:
    busy = {"status": 409, "body": {"message": "This conversation is still answering."}}
    out = page(
        [
            send("first", stream(token("Partial answer"), end="hang")),
            advance(1_000),
            STOP,
            advance(10),
            send("second", *[busy] * 12, stream(token("Second answer."), done())),
            advance(8_000),
            snap("end"),
        ]
    )
    statuses = [p["status"] for p in out["posts"]]
    assert statuses == [200] + [409] * 12 + [200]
    assert out["posts"][-1]["t"] - out["posts"][1]["t"] >= 4_000  # past WAKE_NOTICE_MS
    assert [n for n in out["notices"] if n["kind"] == "wake"] == []
    turns = out["snapshots"]["end"]["turns"]
    assert turns[0]["status"].startswith("Stopped after")
    assert turns[1]["status"].startswith("Answered in")


def test_r16_control_a_slow_first_answer_still_shows_the_wake_notice() -> None:
    slow = {**stream(token("Hello."), done()), "delay": 5_000}
    out = page([send("first", slow), advance(6_000), snap("end")])
    wake = [n for n in out["notices"] if n["kind"] == "wake" and not n["hidden"]]
    assert len(wake) == 1 and wake[0]["t"] == 4_000
    assert "cold start" in wake[0]["text"]
    assert out["notices"][-1]["hidden"] is True
    assert out["snapshots"]["end"]["turns"][0]["status"].startswith("Answered in")


# ------------------------------------------------------------------ R25 citations panel

WAITING = "Sources cited in this answer appear here when it finishes."


def ended(*responses: dict[str, Any], stop: bool = False) -> Any:
    steps = [send("What does PEP 8 say?", *responses), advance(500), snap("during")]
    if stop:
        steps += [STOP, advance(100)]
    else:
        steps.append(advance(100))
    steps.append(snap("after"))
    return page(steps)["snapshots"]


def test_r25_a_stopped_turn_says_its_sources_were_not_sent() -> None:
    out = ended(stream(token("Lines stay under 79 characters [S1]."), end="hang"), stop=True)
    assert out["during"]["citations"]["empty"] == WAITING
    after = out["after"]
    assert after["turns"][0]["status"].startswith("Stopped after")
    assert after["citations"]["emptyHidden"] is False
    assert after["citations"]["empty"] == "This answer was stopped before its sources were sent."


@pytest.mark.parametrize("end", ["close", "error"])
def test_r25_a_dropped_connection_says_the_sources_were_not_sent(end: str) -> None:
    out = ended(stream(token("Lines stay under 79 characters [S1]."), end=end))
    after = out["after"]
    assert after["turns"][0]["status"].startswith("Finished with an error")
    assert after["citations"]["empty"] == "The connection closed before the sources were sent."


def test_r25_a_failed_request_says_no_sources_were_sent() -> None:
    out = ended({"status": 503, "body": {"message": "The service is starting."}})
    after = out["after"]
    assert "The service is starting." in after["turns"][0]["errors"]
    assert after["citations"]["empty"] == "The request failed before any sources were sent."


def test_r25_control_a_finished_turn_keeps_its_messages() -> None:
    none = ended(stream(token("No sources needed."), done()))
    assert none["after"]["citations"]["empty"] == "This answer cites no sources."
    citation = {
        "marker": "W1",
        "source_kind": "web",
        "url": "https://peps.python.org/pep-0008/",
        "title": "PEP 8",
        "agent": "research",
        "tool": "tavily_search",
    }
    cited = ended(stream(token("See [W1]."), ["citation", citation], done()))
    assert cited["after"]["citations"]["items"] == 1
    assert cited["after"]["citations"]["emptyHidden"] is True


# ------------------------------------------------------------------ R26 routing after a crash

ROUTE_REASON = "a question about PEP content"


def supervisor_step(hop: int, next_agent: str) -> list[list[Any]]:
    return [
        trace("node_start", node="supervisor"),
        trace(
            "llm_route",
            call_site="supervisor",
            attempt=1,
            provider="google",
            model="gemini-test",
            dimension="cost",
            rule_id="supervisor.fast",
            reason="test double",
        ),
        trace(
            "llm_call",
            call_site="supervisor",
            provider="google",
            model="gemini-test",
            outcome="success",
            attempts=[{"provider": "google", "outcome": "success", "seconds": 0.5}],
        ),
        trace("agent_route", hop=hop, next_agent=next_agent, routing_reason=ROUTE_REASON),
        trace("node_end", node="supervisor", next_agent=next_agent),
    ]


def research_step() -> list[list[Any]]:
    return [
        trace("node_start", node="research", agent="research"),
        trace(
            "llm_route",
            call_site="research_synthesis",
            attempt=1,
            provider="openai",
            model="gpt-test",
            dimension="reasoning",
            rule_id="research.reasoning",
            reason="test double",
        ),
        trace("node_end", node="research", agent="research", status="ok"),
    ]


def crash(hops: int, routed: int) -> list[list[Any]]:
    summary = {"hops": hops, "agents": [], "llm_calls_routed": routed, "citations": 0}
    return [
        [
            "error",
            {"code": "turn_failed", "message": "The turn failed unexpectedly (RuntimeError)."},
        ],
        trace("turn_end", status="error", turn_ms=608.1, answer_status="", **summary),
        done("error", **summary),
    ]


def routing_after(*frames: list[Any]) -> list[str]:
    out = page([send("What does PEP 8 say?", stream(*frames)), advance(200), snap("end")])
    lines: list[str] = out["snapshots"]["end"]["turns"][0]["routing"]
    return lines


def test_r26_a_crash_before_the_agent_started_counts_from_the_trace() -> None:
    lines = routing_after(*supervisor_step(1, "research"), *crash(hops=0, routed=0))
    meta = lines[-1]
    assert "| 1 hop |" in meta and "| 1 routed LLM call |" in meta, meta
    assert "0 hops" not in meta and "0 routed" not in meta
    assert "Agents invoked: none" in lines
    assert "Routed to but not started: Research Agent" in lines
    hops = [line for line in lines if line.startswith("hop: ")]
    assert hops == [f"hop: Hop 1: Research Agent - {ROUTE_REASON}not started"]


def test_r26_a_crash_after_one_agent_ran_names_only_that_agent_as_invoked() -> None:
    frames = [*supervisor_step(1, "research"), *research_step(), *supervisor_step(2, "data")]
    lines = routing_after(*frames, *crash(hops=1, routed=2))
    meta = lines[-1]
    assert "| 2 hops |" in meta and "| 3 routed LLM calls |" in meta, meta
    assert "Agents invoked: Research Agent" in lines
    assert "Routed to but not started: Data Agent" in lines


def test_r26_control_a_completed_turn_keeps_the_server_summary() -> None:
    summary = {"hops": 1, "agents": ["research"], "llm_calls_routed": 4, "citations": 0}
    frames = [
        *supervisor_step(1, "research"),
        *research_step(),
        *supervisor_step(1, "finish"),
        trace("turn_end", status="completed", turn_ms=900.0, answer_status="complete", **summary),
        done("completed", **summary),
    ]
    lines = routing_after(*frames)
    assert "| 1 hop |" in lines[-1] and "| 4 routed LLM calls |" in lines[-1], lines[-1]
    assert "Agents invoked: Research Agent" in lines
    assert not any("not started" in line for line in lines)


# ------------------------------------------------------------------ R28 health names


def health_panel(components: dict[str, Any], status: str = "degraded") -> Any:
    health = {"status": status, "components": components}
    return page([advance(10), snap("end")], health=health)["snapshots"]["end"]["health"]


def test_r28_the_health_panel_names_every_component_in_plain_words() -> None:
    panel = health_panel(
        {
            "configuration": {"status": "ok"},
            "frontend": {"status": "ok", "files": ["index.html", "app.js", "styles.css"]},
            "graph": {"status": "ok"},
            "dependencies": {"status": "degraded", "detail": "Dependency status failed."},
            "conversation_memory": {"status": "ok"},
        }
    )
    assert panel["names"] == [
        "Configuration",
        "Chat page files",
        "Agent graph",
        "Dependency status check",
        "Conversation memory",
    ]
    assert panel["badge"] == "Degraded: Dependency status check"


def test_r28_degraded_page_files_name_the_missing_files() -> None:
    panel = health_panel({"frontend": {"status": "degraded", "missing": ["styles.css"]}})
    assert panel["rows"] == ["degradedChat page files - missing: styles.css"]
    assert panel["badge"] == "Degraded: Chat page files"


# ------------------------------------------------------------------ R29 memory wording


def memory(event_type: str, status: str, messages: int) -> list[Any]:
    return trace(
        event_type,
        status=status,
        messages=messages,
        checkpoint_id="abc123" if status == "ok" else None,
        checkpointer="AsyncFirestoreSaver",
        durable=True,
    )


def test_r29_the_routing_memory_line_says_what_memory_now_holds() -> None:
    first = stream(
        memory("state_load", "empty", 0), token("One."), memory("state_save", "ok", 2), done()
    )
    second = stream(
        memory("state_load", "ok", 2), token("Two."), memory("state_save", "ok", 4), done()
    )
    out = page([send("one", first), advance(100), send("two", second), advance(100), snap("end")])
    turns = out["snapshots"]["end"]["turns"]
    line = [x for x in turns[1]["routing"] if x.startswith("Conversation memory: ")]
    assert line == [
        "Conversation memory: loaded 2 earlier messages; now holds 4 messages; durable store"
    ]
    line = [x for x in turns[0]["routing"] if x.startswith("Conversation memory: ")]
    assert line == [
        "Conversation memory: load: new conversation; now holds 2 messages; durable store"
    ]
