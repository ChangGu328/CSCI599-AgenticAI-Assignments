"""The chat page's turn flow, run in Node against a DOM shim (ADR 0048).

The whole of `static/app.js` runs in a `vm` context with a minimal DOM, a virtual
clock (timers and `performance.now()`), and a scripted `fetch` for `api/chat` and
`health`. A test drives it only through the page's own wiring (form submit, the Stop
and Reset buttons) and reads what the page shows. Chat responses are labeled test
doubles: lists of SSE frames written here, not server or provider output. When
`node` is not installed the tests are skipped, as in `test_page_render.py`.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from typing import Any

import pytest

from src.config import ASSIGNMENT_ROOT

APP_JS = ASSIGNMENT_ROOT / "static" / "app.js"
EXAMPLES = [
    html.unescape(label)
    for label in re.findall(
        r'<button type="button" class="example">([^<]*)</button>',
        (ASSIGNMENT_ROOT / "static" / "index.html").read_text(encoding="utf-8"),
    )
]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

DRIVER = r"""
const fs = require("fs");
const vm = require("vm");
const input = JSON.parse(fs.readFileSync(0, "utf8"));

// ---------------------------------------------------------------- virtual clock
let now = 0;
let nextId = 0;
let timers = [];
const clock = {
  setTimeout(fn, ms) {
    const id = ++nextId;
    timers.push({ id, at: now + Math.max(0, Number(ms) || 0), fn, every: 0 });
    return id;
  },
  setInterval(fn, ms) {
    const id = ++nextId;
    const every = Math.max(1, Number(ms) || 1);
    timers.push({ id, at: now + every, fn, every });
    return id;
  },
  clear(id) { timers = timers.filter((t) => t.id !== id); },
};
const settle = async () => {
  for (let i = 0; i < 25; i++) await new Promise((r) => setImmediate(r));
};
async function advance(ms) {
  const end = now + ms;
  await settle();
  for (;;) {
    timers.sort((a, b) => a.at - b.at || a.id - b.id);
    const next = timers[0];
    if (!next || next.at > end) break;
    now = next.at;
    if (next.every) next.at += next.every;
    else timers.shift();
    next.fn();
    await settle();
  }
  now = end;
  await settle();
}

// ---------------------------------------------------------------- DOM shim
class Text_ {
  constructor(t) { this.data = String(t); this.parentNode = null; }
  get textContent() { return this.data; }
  set textContent(v) { this.data = String(v); }
}
class Element_ {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.childNodes = []; this.parentNode = null;
    this.className = ""; this.dataset = {}; this.attrs = {}; this.listeners = {};
    this.hidden = false; this.disabled = false; this.value = ""; this.id = ""; this.title = "";
    this.scrollTop = 0; this.scrollHeight = 0; this.clientHeight = 0; this.offsetWidth = 0;
    const self = this;
    this.classList = {
      _set() { return new Set(self.className.split(/\s+/).filter(Boolean)); },
      add(c) { const s = this._set(); s.add(c); self.className = [...s].join(" "); },
      remove(c) { const s = this._set(); s.delete(c); self.className = [...s].join(" "); },
      contains(c) { return this._set().has(c); },
      toggle(c, force) {
        const s = this._set(); const on = force === undefined ? !s.has(c) : Boolean(force);
        if (on) s.add(c); else s.delete(c); self.className = [...s].join(" "); return on;
      },
    };
  }
  get children() { return this.childNodes.filter((n) => n instanceof Element_); }
  appendChild(child) {
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this; this.childNodes.push(child); return child;
  }
  removeChild(child) {
    this.childNodes = this.childNodes.filter((n) => n !== child); child.parentNode = null;
  }
  replaceChildren(...nodes) {
    for (const c of this.childNodes) c.parentNode = null;
    this.childNodes = []; for (const n of nodes) this.appendChild(n);
  }
  remove() {
    if (this.parentNode) this.parentNode.removeChild(this);
  }
  get textContent() { return this.childNodes.map((n) => n.textContent).join(""); }
  set textContent(v) {
    this.replaceChildren();
    if (String(v) !== "") this.appendChild(new Text_(v));
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  dispatch(type, extra) {
    const event = {
      type, target: this, defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; },
      ...extra,
    };
    for (const fn of this.listeners[type] || []) fn(event);
  }
  scrollIntoView() {}
  focus() {}
}
const IDS = {
  "health-badge": "button", "session-id": "code", reset: "button", "health-panel": "section",
  "health-refresh": "button", "health-list": "ul", "health-raw": "pre", notice: "div",
  transcript: "div", "empty-state": "div", "chat-form": "form", query: "textarea",
  counter: "span", "form-error": "span", activity: "span", stop: "button", send: "button",
  "trace-turn": "span", "trace-filter": "select", "trace-list": "ol", "trace-empty": "p",
  "citations-turn": "span", "citation-list": "ol", "citations-empty": "p",
};
const byId = {};
for (const [id, tag] of Object.entries(IDS)) {
  const e = new Element_(tag); e.id = id; byId[id] = e;
}
byId.transcript.appendChild(byId["empty-state"]);
byId["trace-filter"].value = "all";
byId.notice.hidden = true; byId.stop.hidden = true; byId["health-panel"].hidden = true;
byId["citations-empty"].textContent = "Sources cited in the selected answer appear here.";
function walk(node, visit) {
  if (!(node instanceof Element_)) return;
  visit(node);
  for (const c of node.childNodes) walk(c, visit);
}
function findById(id) {
  if (byId[id]) return byId[id];
  let found = null;
  for (const root of Object.values(byId)) {
    walk(root, (n) => { if (!found && n.id === id) found = n; });
  }
  return found;
}
function byClass(root, cls) {
  const out = [];
  walk(root, (n) => { if (n.className.split(/\s+/).includes(cls)) out.push(n); });
  return out;
}
// The example buttons of static/index.html, by their labels.
const exampleButtons = (input.examples || []).map((text) => {
  const button = new Element_("button"); button.className = "example"; button.textContent = text;
  return button;
});
const document = {
  getElementById: findById,
  createElement: (t) => new Element_(t),
  createTextNode: (t) => new Text_(t),
  querySelectorAll: (selector) => (selector === ".example" ? exampleButtons : []),
};

// ---------------------------------------------------------------- fetch double
let health = { status: "ok", components: {} };
const chatQueue = [];
const requests = [];
function abortError() {
  return new DOMException("The operation was aborted.", "AbortError");
}
function sseBody(frames, after, signal) {
  const encoder = new TextEncoder();
  const chunks = frames.map(
    ([event, data]) => encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`),
  );
  let pending = null;
  const onAbort = () => { if (pending) { pending(abortError()); pending = null; } };
  if (signal) signal.addEventListener("abort", onAbort);
  return {
    getReader: () => ({
      read() {
        if (signal && signal.aborted) return Promise.reject(abortError());
        if (chunks.length) return Promise.resolve({ value: chunks.shift(), done: false });
        if (after === "hold") return new Promise((_, reject) => { pending = reject; });
        if (after === "drop") return Promise.reject(new TypeError("network error"));
        return Promise.resolve({ value: undefined, done: true });
      },
    }),
  };
}
function response(spec, signal) {
  const status = spec.status || 200;
  return {
    status,
    ok: status >= 200 && status < 300,
    body: sseBody(spec.frames || [], spec.after || "close", signal),
    json: async () => spec.json || {},
    headers: { get: (name) => (spec.headers || {})[name.toLowerCase()] ?? null },
  };
}
const historyRequests = [];
const fetchLog = []; // every URL the page fetched
function fetchDouble(url, options) {
  fetchLog.push(url);
  const signal = options && options.signal;
  if (url === "health") return Promise.resolve({ status: 200, ok: true, json: async () => health });
  if (url.startsWith("api/sessions/")) {
    historyRequests.push(url);
    const spec = input.history || { status: 200, json: { status: "empty", messages: [] } };
    const reply = { status: spec.status, ok: spec.status === 200, json: async () => spec.json };
    return new Promise((resolve, reject) => {
      const deliver = () => (spec.reject ? reject(new TypeError("network error")) : resolve(reply));
      if (spec.delayMs) clock.setTimeout(deliver, spec.delayMs);
      else deliver();
    });
  }
  if (url !== "api/chat") {
    return Promise.resolve({ status: 404, ok: false, json: async () => ({}) });
  }
  requests.push({ at: now, body: JSON.parse(options.body) });
  let spec = chatQueue[0];
  if (!spec) return Promise.reject(new TypeError("no scripted response"));
  if (!(spec.repeatUntil !== undefined && now < spec.repeatUntil)) chatQueue.shift();
  return new Promise((resolve, reject) => {
    const deliver = () => {
      if (signal && signal.aborted) reject(abortError());
      else resolve(response(spec, signal));
    };
    if (spec.delayMs) clock.setTimeout(deliver, spec.delayMs);
    else deliver();
  });
}

// ---------------------------------------------------------------- page
const storage = new Map(Object.entries(input.storage || {}));
const window = {
  sessionStorage: {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => { storage.set(k, String(v)); },
    removeItem: (k) => { storage.delete(k); },
  },
  location: { href: "http://127.0.0.1:8765/" },
  crypto: globalThis.crypto,
  setTimeout: clock.setTimeout, clearTimeout: clock.clear,
  setInterval: clock.setInterval, clearInterval: clock.clear,
};
// Other open tabs on the page's BroadcastChannel: input.otherTabs lists the sessions
// another live tab holds, and it answers "mine" for them (only when input.channel).
const channelPosts = [];
const channels = [];
class BroadcastChannelDouble {
  constructor(name) { this.name = name; this.listeners = []; channels.push(this); }
  addEventListener(type, fn) { if (type === "message") this.listeners.push(fn); }
  removeEventListener(type, fn) { this.listeners = this.listeners.filter((f) => f !== fn); }
  deliver(data) { for (const fn of [...this.listeners]) fn({ data }); }
  postMessage(data) {
    channelPosts.push(data);
    if (data.type === "who" && (input.otherTabs || []).includes(data.session)) {
      const mine = { type: "mine", session: data.session, tab: "other-tab" };
      clock.setTimeout(() => this.deliver(mine), 10);
    }
  }
}
const context = vm.createContext({
  window, document, fetch: fetchDouble, performance: { now: () => now },
  URL, TextDecoder, TextEncoder, AbortController, console,
  ...(input.channel ? { BroadcastChannel: BroadcastChannelDouble } : {}),
});
vm.runInContext(fs.readFileSync(input.app, "utf8"), context, { filename: "app.js" });

function texts(nodes) { return nodes.map((n) => n.textContent); }
function snapshot() {
  const turns = byId.transcript.children.filter((n) => n.className.split(/\s+/).includes("turn"));
  return {
    at: now,
    notice: {
      hidden: byId.notice.hidden,
      kind: byId.notice.dataset.kind || "",
      text: byId.notice.textContent,
    },
    citationsTurn: byId["citations-turn"].textContent,
    citationsEmpty: {
      hidden: byId["citations-empty"].hidden,
      text: byId["citations-empty"].textContent,
    },
    citations: byId["citation-list"].children.length,
    citationItems: byId["citation-list"].children.map((li) => li.textContent),
    citationDetails: byId["citation-list"].children.map((li) => ({
      className: li.className, id: li.id, markers: byClass(li, "marker").map((m) => m.className),
    })),
    trace: texts(byClass(byId["trace-list"], "trace-text")),
    healthBadge: byId["health-badge"].textContent,
    query: byId.query.value,
    storage: Object.fromEntries(storage),
    session: byId["session-id"].title,
    sendDisabled: byId.send.disabled,
    health: byId["health-list"].children.map((li) => ({
      status: texts(byClass(li, "health-status")).join(""),
      name: li.children.filter((c) => c.tagName === "STRONG").map((c) => c.textContent).join(""),
      detail: texts(byClass(li, "health-detail")).join(""),
    })),
    turns: turns.map((t) => ({
      status: texts(byClass(t, "turn-status")).join(""),
      answer: texts(byClass(t, "answer")).join(""),
      progress: texts(byClass(t, "progress-line")),
      errors: texts(byClass(t, "error-box")),
      chips: byClass(t, "marker").map((c) => ({
        text: c.textContent, className: c.className, disabled: c.disabled, title: c.title,
      })),
      agents: texts(byClass(t, "routing-agents")).join(""),
      hops: byClass(t, "routing-hops").flatMap((ol) => texts(ol.children)),
      memory: texts(byClass(t, "routing-memory")).join(""),
      why: texts(byClass(t, "why")),
      meta: texts(byClass(t, "routing-meta")).join(""),
    })),
  };
}

(async () => {
  const out = { snapshots: {} };
  await advance(0);
  for (const step of input.steps) {
    if (step.do === "health") health = step.body;
    else if (step.do === "respond") chatQueue.push(step);
    else if (step.do === "send") {
      byId.query.value = step.query;
      byId["chat-form"].dispatch("submit");
      await settle();
    } else if (step.do === "submit") { byId["chat-form"].dispatch("submit"); await settle(); }
    else if (step.do === "click_example") {
      exampleButtons[step.index].dispatch("click"); await settle();
    }
    else if (step.do === "who") {
      const who = { type: "who", session: step.session, tab: step.tab || "new-tab" };
      for (const c of channels) c.deliver(who);
      await settle();
    } else if (step.do === "stop") { byId.stop.dispatch("click"); await settle(); }
    else if (step.do === "reset") { byId.reset.dispatch("click"); await settle(); }
    else if (step.do === "refresh") { byId["health-refresh"].dispatch("click"); await settle(); }
    else if (step.do === "advance") await advance(step.ms);
    else if (step.do === "watch") {
      // Advance in steps and keep every snapshot (the notice can come and go).
      const list = [];
      for (let t = 0; t < step.ms; t += step.every) {
        await advance(step.every);
        list.push(snapshot());
      }
      out.snapshots[step.name] = list;
    } else if (step.do === "snapshot") out.snapshots[step.name] = snapshot();
    else throw new Error(`unknown step ${step.do}`);
  }
  out.requests = requests;
  out.historyRequests = historyRequests;
  out.fetchLog = fetchLog;
  out.channelPosts = channelPosts;
  out.location = window.location.href;
  process.stdout.write(JSON.stringify(out));
})().catch((error) => { console.error(error && error.stack || error); process.exit(1); });
"""


def run(
    steps: list[dict[str, Any]],
    storage: dict[str, str] | None = None,
    history: dict[str, Any] | None = None,
    channel: bool = False,
    other_tabs: list[str] | None = None,
) -> Any:
    assert NODE is not None
    payload = json.dumps(
        {
            "app": str(APP_JS),
            "steps": steps,
            "storage": storage or {},
            "history": history,
            "examples": EXAMPLES,
            "channel": channel,
            "otherTabs": other_tabs or [],
        }
    )
    result = subprocess.run(
        [NODE, "-e", DRIVER], input=payload, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


# ------------------------------------------------------------------ labeled frames


def trace(event_type: str, **fields: Any) -> list[Any]:
    return ["trace", {"type": event_type, **fields}]


def route(call_site: str, provider: str = "google", attempt: int = 1) -> list[Any]:
    return trace(
        "llm_route",
        call_site=call_site,
        provider=provider,
        model=f"{provider}-test-model",
        dimension="cost",
        rule_id=f"{call_site}.rule",
        reason="labeled test double",
        attempt=attempt,
    )


def call(call_site: str, provider: str = "google") -> list[Any]:
    return trace(
        "llm_call",
        call_site=call_site,
        provider=provider,
        model=f"{provider}-test-model",
        outcome="success",
        attempts=[{"provider": provider, "outcome": "success", "seconds": 0.4}],
    )


def done(status: str = "completed", **summary: Any) -> list[Any]:
    return ["done", {"status": status, "answer_status": "complete", "summary": summary}]


def turn_end(status: str = "completed", **summary: Any) -> list[Any]:
    return trace("turn_end", status=status, turn_ms=600.0, **summary)


def memory(event_type: str, status: str, messages: int = 0, **extra: Any) -> list[Any]:
    return trace(
        event_type,
        status=status,
        messages=messages,
        checkpointer="InMemorySaver",
        durable=False,
        **extra,
    )


def answered(text: str, *extra: list[Any], citations: int = 0) -> list[list[Any]]:
    return [
        trace("turn_start", query_chars=10),
        ["token", {"text": text}],
        *extra,
        turn_end(hops=0, llm_calls_routed=0, citations=citations),
        done(hops=0, llm_calls_routed=0, citations=citations),
    ]


# ------------------------------------------------------------------ R16


def test_no_cold_start_notice_while_the_page_retries_after_its_own_stop() -> None:
    """R16: after Stop, the next question may get 409 while the stopped turn unwinds
    (up to 5 s). The page retries; a 409 shows the server is awake, so the cold-start
    notice must not appear, even past its 4 s timer."""
    first = [trace("turn_start", query_chars=5), ["token", {"text": "PEP 8 says"}]]
    steps = [
        {"do": "respond", "frames": first, "after": "hold"},
        {"do": "send", "query": "first question"},
        {"do": "advance", "ms": 1000},
        {"do": "stop"},
        {"do": "advance", "ms": 20},
        # Busy until 4.8 s after the Stop (the server's cancel bound is 5 s).
        {"do": "respond", "status": 409, "json": {"message": "busy"}, "repeatUntil": 5800},
        {"do": "respond", "frames": answered("Second answer.")},
        {"do": "send", "query": "second question"},
        {"do": "watch", "name": "retry", "ms": 6000, "every": 100},
    ]
    out = run(steps)
    watched = out["snapshots"]["retry"]
    assert not [s["at"] for s in watched if not s["notice"]["hidden"]]
    statuses = [s["turns"][1]["status"] for s in watched]
    assert any("still stopping; retrying" in status for status in statuses)
    assert watched[-1]["turns"][1]["status"].startswith("Answered in")
    assert watched[-1]["turns"][0]["status"].startswith("Stopped after")
    assert len(out["requests"]) > 10  # it really retried past the 4 s notice timer
    assert max(r["at"] for r in out["requests"]) >= 5800


def test_a_slow_first_byte_still_shows_the_cold_start_notice() -> None:
    """Control for R16: with no Stop and no response for 5 s, the notice appears after
    4 s and goes once the server answers."""
    steps = [
        {"do": "respond", "frames": answered("Late answer."), "delayMs": 5000},
        {"do": "send", "query": "a question"},
        {"do": "watch", "name": "slow", "ms": 6000, "every": 250},
    ]
    watched = run(steps)["snapshots"]["slow"]
    shown = [s["at"] for s in watched if not s["notice"]["hidden"]]
    assert shown and min(shown) >= 4000 and max(shown) < 5000
    assert all(s["notice"]["kind"] == "wake" for s in watched if not s["notice"]["hidden"])
    assert "cold start" in next(s for s in watched if not s["notice"]["hidden"])["notice"]["text"]


# ------------------------------------------------------------------ R24 (owner option B)


def test_progress_lines_show_while_agents_work_and_give_way_to_the_answer() -> None:
    """R24: until the first answer token the answer bubble lists what the agents are
    doing, from the trace frames the page already gets; the first token replaces the
    lines; web query text stays text."""
    working = [
        trace("turn_start", query_chars=5),
        trace("node_start", node="supervisor"),
        route("supervisor"),
        trace("agent_route", hop=1, next_agent="research", routing_reason="corpus question"),
        trace("node_start", node="research", agent="research", subtask="find the line limit"),
        trace(
            "rag_retrieval",
            agent="research",
            query="line length",
            chunks=[{"marker": "S1", "chunk_id": "a"}, {"marker": "S2", "chunk_id": "b"}],
        ),
        trace(
            "mcp_tool_call",
            agent="research",
            tool="tavily_search",
            arguments={"query": "<b>PEP 8</b> news"},
            status="ok",
            result_count=5,
        ),
        trace("node_start", node="data", agent="data"),
        trace("tool_call", agent="data", tool="run_sql", status="ok"),
        trace("node_start", node="supervisor"),
        trace("agent_route", hop=2, next_agent="finish", routing_reason="enough"),
        trace("node_start", node="finalize"),
    ]
    steps = [
        {"do": "respond", "frames": working, "after": "hold"},
        {"do": "send", "query": "progress please"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "working"},
        {"do": "stop"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "stopped"},
        {
            "do": "respond",
            "frames": [*working, ["token", {"text": "PEP 8 caps lines."}]],
            "after": "hold",
        },
        {"do": "send", "query": "answer please"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "answering"},
        {"do": "stop"},
        {"do": "advance", "ms": 50},
        {
            "do": "respond",
            "frames": [
                *working[:6],
                ["error", {"message": "The turn failed unexpectedly (RuntimeError)."}],
                turn_end(status="error"),
                done(status="error"),
            ],
        },
        {"do": "send", "query": "fail please"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "failed"},
    ]
    shots = run(steps)["snapshots"]
    assert shots["working"]["turns"][0]["progress"] == [
        "The supervisor is choosing the next step...",
        "The supervisor chose the Research Agent: corpus question",
        "Research Agent started: find the line limit",
        'Research Agent searched the PEP corpus for "line length": 2 chunks found.',
        'Research Agent searched the web for "<b>PEP 8</b> news": 5 results.',
        "Data Agent started.",
        "Data Agent ran a read-only SQL query on the PEP metadata.",
        "The supervisor is choosing the next step...",
        "The supervisor chose to write the final answer.",
        "Writing the final answer...",
    ]
    stopped = shots["stopped"]["turns"][0]
    assert stopped["progress"] == [] and stopped["answer"] == ""
    answering = shots["answering"]["turns"][1]
    assert answering["progress"] == []
    assert answering["answer"] == "PEP 8 caps lines."
    failed = shots["failed"]["turns"][2]
    assert failed["progress"] == [] and failed["answer"] == ""


# ------------------------------------------------------------------ R25


def test_the_citations_panel_says_why_a_turn_has_no_sources() -> None:
    """R25: sources arrive only at the end of a turn. A stopped or failed turn must not
    promise them; chips in such an answer are inert and say why."""
    partial = [trace("turn_start", query_chars=5), ["token", {"text": "PEP 8 says [S1] so"}]]
    citation = {
        "marker": "S1",
        "source_kind": "chunk",
        "chunk_id": "pep-0008-0001",
        "pep_number": 8,
        "title": "Style Guide for Python Code",
        "url": "https://peps.python.org/pep-0008/",
        "section_path": "Introduction",
        "agent": "research",
        "tool": "search_corpus",
    }
    cited = [
        trace("turn_start", query_chars=5),
        ["token", {"text": "PEP 8 sets the style [S1]."}],
        ["citation", citation],
        turn_end(citations=1),
        done(citations=1),
    ]
    crashed = [
        trace("turn_start", query_chars=5),
        ["error", {"message": "The turn failed unexpectedly (RuntimeError)."}],
        turn_end(status="error"),
        done(status="error"),
    ]
    steps = [
        {"do": "respond", "frames": partial, "after": "hold"},
        {"do": "send", "query": "stop me"},
        {"do": "advance", "ms": 500},
        {"do": "snapshot", "name": "streaming"},
        {"do": "stop"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "stopped"},
        {"do": "respond", "frames": partial, "after": "drop"},
        {"do": "send", "query": "drop me"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "dropped"},
        {"do": "respond", "frames": partial},
        {"do": "send", "query": "close without done"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "closed"},
        {"do": "respond", "frames": answered("No sources here.")},
        {"do": "send", "query": "no sources"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "none"},
        {"do": "respond", "frames": cited},
        {"do": "send", "query": "with a source"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "cited"},
        {"do": "respond", "frames": crashed},
        {"do": "send", "query": "crash"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "crashed"},
    ]
    shots = run(steps)["snapshots"]
    empty = {name: shot["citationsEmpty"] for name, shot in shots.items()}
    assert empty["streaming"]["text"] == (
        "Sources cited in this answer appear here when it finishes."
    )
    assert empty["stopped"]["text"] == "This answer was stopped before its sources were sent."
    assert empty["dropped"]["text"] == "This answer did not finish, so its sources were not sent."
    assert empty["closed"]["text"] == "This answer did not finish, so its sources were not sent."
    assert empty["none"]["text"] == "This answer cites no sources."
    assert empty["crashed"]["text"] == "The turn ended with an error, so no sources were sent."
    for name in ("streaming", "stopped", "dropped", "closed", "none", "crashed"):
        assert not empty[name]["hidden"], name
    assert empty["cited"]["hidden"] and shots["cited"]["citations"] == 1

    live_chip = shots["streaming"]["turns"][0]["chips"][0]
    assert live_chip["className"] == "marker marker-s" and not live_chip["disabled"]
    stopped_chip = shots["stopped"]["turns"][0]["chips"][0]
    assert "marker-unsent" in stopped_chip["className"] and stopped_chip["disabled"]
    assert stopped_chip["title"] == "No source was sent for this marker: the answer did not finish."
    assert "marker-unsent" in shots["dropped"]["turns"][1]["chips"][0]["className"]
    cited_chip = shots["cited"]["turns"][4]["chips"][0]
    assert cited_chip["className"] == "marker marker-s" and not cited_chip["disabled"]


def test_reset_restores_the_citations_panel_text() -> None:
    """F10: after Reset there is no turn, so the Citations panel shows the page's own
    text again, not the last turn's promise or reason."""
    partial = [trace("turn_start", query_chars=5), ["token", {"text": "PEP 8 says [S1]"}]]
    steps = [
        {"do": "respond", "frames": partial, "after": "hold"},
        {"do": "send", "query": "reset me"},
        {"do": "advance", "ms": 500},
        {"do": "snapshot", "name": "streaming"},
        {"do": "reset"},
        {"do": "advance", "ms": 5000},
        {"do": "snapshot", "name": "after_reset"},
        {"do": "respond", "frames": partial, "after": "hold"},
        {"do": "send", "query": "stop then reset"},
        {"do": "advance", "ms": 500},
        {"do": "stop"},
        {"do": "advance", "ms": 100},
        {"do": "reset"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "after_stop_reset"},
    ]
    shots = run(steps)["snapshots"]
    placeholder = "Sources cited in the selected answer appear here."
    assert shots["streaming"]["citationsEmpty"]["text"] != placeholder
    for name in ("after_reset", "after_stop_reset"):
        assert shots[name]["turns"] == [], name
        assert shots[name]["citationsTurn"] == "", name
        assert shots[name]["citationsEmpty"] == {"hidden": False, "text": placeholder}, name


# ------------------------------------------------------------------ R26


def test_the_routing_box_after_a_graph_crash_counts_what_the_trace_shows() -> None:
    """R26: when the graph raises inside the supervisor step, the routed call and the
    hop reach the page but the server's summary counts neither. The box must not
    contradict itself, and an agent that never started is "routed to", not invoked."""
    crash = [
        trace("turn_start", query_chars=5),
        memory("state_load", "empty"),
        trace("node_start", node="supervisor"),
        route("supervisor"),
        call("supervisor"),
        trace(
            "agent_route",
            hop=1,
            next_agent="research",
            routing_reason="a question about PEP content",
            source="llm",
        ),
        trace("node_end", node="supervisor", next_agent="research"),
        ["error", {"message": "The turn failed unexpectedly (RuntimeError)."}],
        memory("state_save", "empty"),
        turn_end(status="error", hops=0, agents=[], llm_calls_routed=0, providers=["google"]),
        done(status="error", hops=0, llm_calls_routed=0, providers=["google"], turn_ms=600.0),
    ]
    normal = [
        trace("turn_start", query_chars=5),
        trace("node_start", node="supervisor"),
        route("supervisor"),
        call("supervisor"),
        trace("agent_route", hop=1, next_agent="research", routing_reason="corpus", source="llm"),
        trace("node_start", node="research", agent="research", subtask="find it"),
        route("research_synthesis", "openai"),
        call("research_synthesis", "openai"),
        trace("node_end", node="research", agent="research", status="ok"),
        trace("node_start", node="supervisor"),
        route("supervisor"),
        call("supervisor"),
        trace("agent_route", hop=1, next_agent="finish", routing_reason="done", source="llm"),
        trace("node_start", node="finalize"),
        route("finalize", "anthropic"),
        call("finalize", "anthropic"),
        ["token", {"text": "An answer."}],
        turn_end(hops=1, agents=["research"], llm_calls_routed=4, citations=0),
        done(hops=1, llm_calls_routed=4, citations=0, turn_ms=600.0),
    ]
    finish_crash = [
        *normal[:13],
        ["error", {"message": "The turn failed unexpectedly (RuntimeError)."}],
        turn_end(status="error", hops=1, agents=["research"], llm_calls_routed=3),
        done(status="error", hops=1, llm_calls_routed=3, turn_ms=600.0),
    ]
    steps = [
        {"do": "respond", "frames": crash},
        {"do": "send", "query": "simulate crash"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "crash"},
        {"do": "respond", "frames": normal},
        {"do": "send", "query": "a normal turn"},
        {"do": "advance", "ms": 100},
        {"do": "respond", "frames": finish_crash},
        {"do": "send", "query": "crash after finish"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "after"},
    ]
    shots = run(steps)["snapshots"]
    box = shots["crash"]["turns"][0]
    assert box["agents"] == "Agents invoked: none; routed to but did not start: Research Agent"
    assert box["hops"] == [
        "Hop 1: routed to Research Agent (did not start) - a question about PEP content"
    ]
    assert box["meta"].startswith("0.6 s | 1 hop | 1 routed LLM call | 0 citations")
    turn_row = shots["crash"]["trace"][-1]
    assert turn_row.startswith("Turn error: 0.6 s, 0 hops")
    assert turn_row.endswith(
        "The hop and agent counts cover only the steps saved before the failure; "
        "providers lists every call that answered."
    )

    normal_box = shots["after"]["turns"][1]
    assert normal_box["agents"] == "Agents invoked: Research Agent"
    assert normal_box["hops"] == [
        "Hop 1: Research Agent - corpus",
        "Finish: write the final answer - done",
    ]
    assert normal_box["meta"].startswith("0.6 s | 1 hop | 4 routed LLM calls |")

    late = shots["after"]["turns"][2]
    assert late["agents"] == "Agents invoked: Research Agent"
    assert late["hops"][-1] == "Finish chosen (the final answer step did not start) - done"
    assert late["meta"].startswith("0.6 s | 1 hop | 3 routed LLM calls |")


def test_routing_counts_never_fall_below_the_servers_summary() -> None:
    """R26: the counts are the larger of the server's summary and the trace. When the
    server could not encode a trace frame it sends a `frame_failed` error instead
    (src/api/chat.py), so a completed turn's trace can be one `llm_route` short."""
    lost = [
        "error",
        {"code": "frame_failed", "message": "A trace frame could not be sent (ValueError)."},
    ]
    frames = [
        trace("turn_start", query_chars=5),
        trace("node_start", node="supervisor"),
        route("supervisor"),
        trace("agent_route", hop=1, next_agent="research", routing_reason="corpus", source="llm"),
        trace("node_start", node="research", agent="research", subtask="find it"),
        route("research_synthesis", "openai"),
        trace("node_start", node="supervisor"),
        route("supervisor"),
        trace("agent_route", hop=1, next_agent="finish", routing_reason="done", source="llm"),
        trace("node_start", node="finalize"),
        lost,  # the finalize step's llm_route frame
        ["token", {"text": "An answer."}],
        turn_end(hops=1, agents=["research"], llm_calls_routed=4, citations=0),
        done(hops=1, llm_calls_routed=4, citations=0, turn_ms=600.0),
    ]
    steps = [
        {"do": "respond", "frames": frames},
        {"do": "send", "query": "a turn with a lost frame"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "lost"},
    ]
    box = run(steps)["snapshots"]["lost"]["turns"][0]
    assert box["meta"].startswith("0.6 s | 1 hop | 4 routed LLM calls |")
    assert box["errors"] == ["Error: A trace frame could not be sent (ValueError)."]
    assert box["agents"] == "Agents invoked: Research Agent"


def test_the_agents_line_says_where_a_turn_without_an_agent_stopped() -> None:
    """F13: "did not run" only when the supervisor never started; F9/C23: "answered
    directly" only when the final answer step started."""
    supervisor_busy = [
        trace("turn_start", query_chars=5),
        trace("node_start", node="supervisor"),
        route("supervisor"),
    ]
    finish_then_crash = [
        *supervisor_busy,
        call("supervisor"),
        trace("agent_route", hop=0, next_agent="finish", routing_reason="a greeting", source="llm"),
        trace("node_end", node="supervisor", next_agent="finish"),
        ["error", {"message": "The turn failed unexpectedly (RuntimeError)."}],
        turn_end(status="error"),
        done(status="error"),
    ]
    greeting = [
        *supervisor_busy,
        trace("agent_route", hop=0, next_agent="finish", routing_reason="a greeting", source="llm"),
        trace("node_start", node="finalize"),
        ["token", {"text": "Hello!"}],
        turn_end(),
        done(),
    ]
    crash_early = [
        *supervisor_busy,
        ["error", {"message": "The turn failed unexpectedly (RuntimeError)."}],
        turn_end(status="error"),
        done(status="error"),
    ]
    steps = [
        {"do": "respond", "frames": supervisor_busy, "after": "hold"},
        {"do": "send", "query": "stop during routing"},
        {"do": "advance", "ms": 300},
        {"do": "stop"},
        {"do": "advance", "ms": 50},
        {"do": "respond", "frames": crash_early},
        {"do": "send", "query": "crash during routing"},
        {"do": "advance", "ms": 50},
        {"do": "respond", "status": 503, "json": {"message": "The service is starting."}},
        {"do": "send", "query": "refused"},
        {"do": "advance", "ms": 50},
        {"do": "respond", "frames": finish_then_crash},
        {"do": "send", "query": "hi"},
        {"do": "advance", "ms": 50},
        {"do": "respond", "frames": greeting},
        {"do": "send", "query": "hello"},
        {"do": "advance", "ms": 50},
        {"do": "snapshot", "name": "end"},
    ]
    turns = run(steps)["snapshots"]["end"]["turns"]
    agents = [t["agents"] for t in turns]
    assert agents == [
        "Agents invoked: none (stopped before the supervisor chose an agent)",
        "Agents invoked: none (the turn ended before the supervisor chose an agent)",
        "Agents invoked: none (the turn did not run)",
        "Agents invoked: none (the turn ended before the final answer step)",
        "Agents invoked: none (answered directly)",
    ]
    assert turns[3]["hops"] == ["Finish chosen (the final answer step did not start) - a greeting"]
    assert turns[4]["hops"] == ["Finish: write the final answer - a greeting"]


def test_a_failure_after_the_answer_keeps_its_citations_in_the_meta_line() -> None:
    """F12: a checkpoint write that fails after the final answer step leaves the
    server's summary without citations or an answer status; the meta line takes them
    from the citation frames and the final answer step's node_end instead."""
    citation = {
        "marker": "S1",
        "source_kind": "chunk",
        "chunk_id": "pep-0008-0001",
        "pep_number": 8,
        "title": "Style Guide",
        "url": "https://peps.python.org/pep-0008/",
        "agent": "research",
        "tool": "search_corpus",
    }
    frames = [
        trace("turn_start", query_chars=5),
        trace("node_start", node="supervisor"),
        route("supervisor"),
        trace("agent_route", hop=0, next_agent="finish", routing_reason="direct", source="llm"),
        trace("node_start", node="finalize"),
        route("finalize", "anthropic"),
        ["token", {"text": "PEP 8 sets the style [S1]."}],
        ["citation", citation],
        ["citation", {**citation, "marker": "S2", "chunk_id": "pep-0008-0002"}],
        trace("node_end", node="finalize", status="answered", citations=2),
        ["error", {"message": "The turn failed unexpectedly (OSError)."}],
        turn_end(status="error", hops=0, llm_calls_routed=1, citations=0, answer_status=""),
        done(status="error", hops=0, llm_calls_routed=1, citations=0, turn_ms=600.0),
    ]
    steps = [
        {"do": "respond", "frames": frames},
        {"do": "send", "query": "a late failure"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "late"},
    ]
    shot = run(steps)["snapshots"]["late"]
    assert shot["turns"][0]["meta"] == (
        "0.6 s | 0 hops | 2 routed LLM calls | 2 citations | answer: answered"
    )
    assert shot["citations"] == 2


def test_the_routing_table_shows_every_full_reason_and_the_other_candidates() -> None:
    """G19, G26: no route reason is cut (the cost comparison sits past 260 characters),
    and each call lists the providers the router did not choose, in a full-width row."""
    reason = (
        "Supervisor routing: the supervisor emits a short structured routing choice, so "
        "rule supervisor.fast selects the fast tier, whose primary is Google Gemini "
        "gemini-3.8-flash: speed and low cost matter most for a structured routing "
        "choice. Price per 1M tokens: $0.30 in / $2.50 out, versus OpenAI $2/$10 and "
        "Anthropic $2/$10, which stay as fallbacks in that order."
    )
    assert len(reason) > 300
    frames = [
        trace("turn_start", query_chars=5),
        trace("node_start", node="supervisor"),
        trace(
            "llm_route",
            call_site="supervisor",
            provider="google",
            model="gemini-3.8-flash",
            dimension="cost",
            rule_id="supervisor.fast",
            reason=reason,
            attempt=1,
            candidates=[
                {"provider": "google", "status": "selected", "note": "tier primary"},
                {"provider": "openai", "status": "standby", "note": "eligible fallback"},
                {"provider": "anthropic", "status": "skipped", "note": "circuit open"},
            ],
        ),
        turn_end(),
        done(),
    ]
    steps = [
        {"do": "respond", "frames": frames},
        {"do": "send", "query": "why"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "why"},
    ]
    why = run(steps)["snapshots"]["why"]["turns"][0]["why"]
    assert why == [
        f"Why: {reason}Other providers: OpenAI: standby (eligible fallback); "
        "Anthropic Claude: skipped (circuit open)"
    ]


def test_a_turn_without_a_model_answer_is_not_labeled_completed() -> None:
    """G27: when every provider is down the graph completes with a fallback answer and
    the chat layer then sends an error and done(error); the trace row must not say the
    turn completed."""
    frames = [
        trace("turn_start", query_chars=5),
        trace("node_start", node="supervisor"),
        ["token", {"text": "No language model is available right now."}],
        turn_end(status="completed", answer_status="fallback", providers=[]),
        ["error", {"code": "providers_unavailable", "message": "No provider answered."}],
        done(status="error"),
    ]
    steps = [
        {"do": "respond", "frames": frames},
        {"do": "send", "query": "all down"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "down"},
    ]
    shot = run(steps)["snapshots"]["down"]
    rows = [row for row in shot["trace"] if row.startswith("Turn ")]
    assert rows[-1].startswith("Turn ended with an error: 0.6 s, 0 hops")
    assert not any(row.startswith("Turn completed") for row in rows)
    assert shot["turns"][0]["status"].startswith("Finished with an error")


# ------------------------------------------------------------------ R28


def test_every_health_component_has_a_plain_language_name() -> None:
    """R28: the health panel names `frontend`, the `dependencies` fallback, and any key
    the page does not know in words, never as the raw key."""
    body = {
        "status": "degraded",
        "components": {
            "configuration": {"status": "ok"},
            "frontend": {"status": "ok", "files": ["index.html", "app.js", "styles.css"]},
            "graph": {"status": "ok"},
            "dependencies": {
                "status": "degraded",
                "detail": "Dependency status could not be read (RuntimeError).",
            },
            "conversation_memory": {"status": "ok"},
            "future_part": {"status": "ok"},
        },
    }
    missing = {
        "status": "degraded",
        "components": {"frontend": {"status": "degraded", "missing": ["app.js"]}},
    }
    steps = [
        {"do": "health", "body": body},
        {"do": "refresh"},
        {"do": "advance", "ms": 10},
        {"do": "snapshot", "name": "health"},
        {"do": "health", "body": missing},
        {"do": "refresh"},
        {"do": "advance", "ms": 10},
        {"do": "snapshot", "name": "missing"},
    ]
    shots = run(steps)["snapshots"]
    names = [row["name"] for row in shots["health"]["health"]]
    assert names == [
        "Configuration",
        "Chat page files",
        "Agent graph",
        "Dependency checks",
        "Conversation memory",
        "Future part",
    ]
    rows = {row["name"]: row for row in shots["health"]["health"]}
    assert rows["Chat page files"]["detail"] == " - served: index.html, app.js, styles.css"
    assert shots["health"]["healthBadge"] == "Degraded: Dependency checks"
    assert shots["missing"]["health"][0]["detail"] == " - missing: app.js"
    assert shots["missing"]["healthBadge"] == "Degraded: Chat page files"


def test_a_degraded_component_says_why() -> None:
    """F15: a degraded vector index names a missing query-embedding key and the last
    failed search; any component with a failed warm-up check shows it."""
    body = {
        "status": "degraded",
        "components": {
            "vector_index": {
                "status": "degraded",
                "present": True,
                "opened": "ok",
                "query_embeddings_configured": False,
                "last_query_error": "ValueError",
                "detail": "",
                "warmup_check": "probe query ok",
            },
            "metadata_db": {"status": "degraded", "warmup_check": "failed (OperationalError)"},
            "tavily_mcp": {"status": "ok", "state": "available", "warmup_check": "tools listed"},
        },
    }
    steps = [
        {"do": "health", "body": body},
        {"do": "refresh"},
        {"do": "advance", "ms": 10},
        {"do": "snapshot", "name": "health"},
    ]
    rows = run(steps)["snapshots"]["health"]["health"]
    assert [row["detail"] for row in rows] == [
        " - index present, opened: ok, no query-embedding key, last search failed (ValueError)",
        " - warm-up check failed (OperationalError)",
        " - available",
    ]


# ------------------------------------------------------------------ R29

FIRST, SECOND = "a4afbd13e70e", "c3ba03e2672d"


def test_the_routing_memory_line_says_what_memory_holds() -> None:
    """R29: the after-turn read-back is what memory holds, as the "Memory save" trace
    row says, not what this turn saved."""

    def turn(load: list[Any], save: list[Any]) -> list[list[Any]]:
        return [
            trace("turn_start", query_chars=5),
            load,
            ["token", {"text": "Answer."}],
            save,
            turn_end(),
            done(),
        ]

    saves = [
        (memory("state_load", "empty"), memory("state_save", "ok", 2, checkpoint_id=FIRST)),
        (memory("state_load", "ok", 2), memory("state_save", "ok", 4, checkpoint_id=SECOND)),
        (memory("state_load", "ok", 4), memory("state_save", "unchanged", 4)),
        (
            memory("state_load", "ok", 4),
            memory("state_save", "unavailable", error_kind="TimeoutError"),
        ),
    ]
    steps: list[dict[str, Any]] = []
    for index, (load, save) in enumerate(saves):
        steps += [
            {"do": "respond", "frames": turn(load, save)},
            {"do": "send", "query": f"question {index + 1}"},
            {"do": "advance", "ms": 100},
            {"do": "snapshot", "name": f"turn{index + 1}"},
        ]
    shots = run(steps)["snapshots"]
    shot = shots["turn4"]
    lines = [t["memory"] for t in shot["turns"]]
    kind = "in-process memory, not durable"
    assert lines == [
        f"Conversation memory: new conversation; memory now holds 2 messages; {kind}",
        f"Conversation memory: loaded 2 earlier messages; memory now holds 4 messages; {kind}",
        f"Conversation memory: loaded 4 earlier messages; nothing new held after this turn; {kind}",
        "Conversation memory: loaded 4 earlier messages; memory could not be read after the "
        f"turn (timed out: TimeoutError); {kind}",
    ]
    for line in lines:
        assert "saved" not in line
    # The trace panel shows the selected (latest) turn; its row says the same number.
    assert (
        "Conversation memory after the turn holds 4 messages (checkpoint ...c3ba03e2672d) "
        f"({kind})." in shots["turn2"]["trace"]
    )


# ------------------------------------------------------------------ D: P1 memory statuses

FIRESTORE = {"checkpointer": "AsyncFirestoreSaver", "durable": True}
FS = "durable store (Firestore)"

MEMORY_CASES = [
    # (state_load fields, state_save fields, load row, save row, routing line)
    (
        {"status": "ok", "messages": 2},
        {"status": "ok", "write": "ok", "messages": 4, "checkpoint_id": "c3ba03e2672d"},
        f"Conversation memory loaded: 2 earlier messages ({FS}).",
        f"Conversation memory after the turn holds 4 messages (checkpoint ...c3ba03e2672d) ({FS}).",
        f"loaded 2 earlier messages; memory now holds 4 messages; {FS}",
    ),
    (
        {"status": "empty", "messages": 0},
        {"status": "unchanged", "messages": 2},
        f"New conversation: no earlier messages ({FS}).",
        f"Nothing new was saved; conversation memory is as it was before the turn ({FS}).",
        f"new conversation; nothing new held after this turn; {FS}",
    ),
    (
        {"status": "empty", "messages": 0},
        {"status": "empty", "messages": 0},
        f"New conversation: no earlier messages ({FS}).",
        f"No conversation is held in memory after this turn ({FS}).",
        f"new conversation; nothing held after this turn; {FS}",
    ),
    (
        {"status": "unavailable", "error_kind": "DefaultCredentialsError"},
        {"status": "not_used"},
        "Conversation memory could not be read (no Google credentials: "
        "DefaultCredentialsError), so this answer does not use earlier turns of the conversation.",
        "This turn was not saved, because conversation memory could not be read before it; "
        f"the stored conversation is as it was ({FS}).",
        "could not be read before the turn (no Google credentials: DefaultCredentialsError), so "
        "earlier turns were not used; this turn was not saved (memory could not be read before "
        f"it); {FS}",
    ),
    (
        {"status": "ok", "messages": 4},
        {"status": "failed", "error_kind": "PermissionError"},
        f"Conversation memory loaded: 4 earlier messages ({FS}).",
        "Saving this turn to conversation memory failed (permission denied: PermissionError); "
        f"the store keeps the conversation as it was before the turn ({FS}).",
        "loaded 4 earlier messages; saving this turn failed (permission denied: "
        f"PermissionError); memory is as it was; {FS}",
    ),
    (
        {"status": "ok", "messages": 4},
        {"status": "skipped"},
        f"Conversation memory loaded: 4 earlier messages ({FS}).",
        "The turn was stopped, so nothing was saved; conversation memory is as it was before "
        f"the turn ({FS}).",
        f"loaded 4 earlier messages; the turn was stopped, so nothing was saved; {FS}",
    ),
    (
        {"status": "ok", "messages": 4},
        {"status": "not_checked", "write": "ok", "error_kind": "TimeoutError"},
        f"Conversation memory loaded: 4 earlier messages ({FS}).",
        "This turn was saved (the write was confirmed), but reading memory back afterwards did "
        "not finish (timed out: TimeoutError), so the number of messages held was not checked "
        f"({FS}).",
        f"loaded 4 earlier messages; saved; the check afterwards did not finish (timed out: "
        f"TimeoutError); {FS}",
    ),
    (
        # Finding 7 of the review of 416dca7: an unconfirmed write is not called saved.
        {"status": "ok", "messages": 4},
        {"status": "not_checked", "write": None, "error_kind": "TimeoutError"},
        f"Conversation memory loaded: 4 earlier messages ({FS}).",
        "No write of this turn was confirmed, and reading memory back afterwards did not "
        "finish (timed out: TimeoutError), so it is not known whether it was saved "
        f"({FS}).",
        "loaded 4 earlier messages; not known whether saved (the write was not confirmed and "
        f"the check afterwards did not finish (timed out: TimeoutError)); {FS}",
    ),
    (
        {"status": "ok", "messages": 4},
        {"status": "failed", "error_kind": "QuotaExceededWeirdError"},
        f"Conversation memory loaded: 4 earlier messages ({FS}).",
        "Saving this turn to conversation memory failed (an error: QuotaExceededWeirdError); "
        f"the store keeps the conversation as it was before the turn ({FS}).",
        "loaded 4 earlier messages; saving this turn failed (an error: QuotaExceededWeirdError); "
        f"memory is as it was; {FS}",
    ),
]


@pytest.mark.parametrize("load, save, load_row, save_row, line", MEMORY_CASES)
def test_every_memory_status_is_worded_plainly(
    load: dict[str, Any], save: dict[str, Any], load_row: str, save_row: str, line: str
) -> None:
    """D: every state_load and state_save status of the P1 degrade path has a plain
    sentence in the trace and a phrase in the routing line; an error kind follows a
    plain cause, also an unknown one."""
    frames = [
        trace("turn_start", query_chars=5),
        trace("state_load", **FIRESTORE, **load),
        ["token", {"text": "Answer."}],
        trace("state_save", **FIRESTORE, **save),
        turn_end(),
        done(),
    ]
    steps = [
        {"do": "respond", "frames": frames},
        {"do": "send", "query": "memory"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "turn"},
    ]
    shot = run(steps)["snapshots"]["turn"]
    assert load_row in shot["trace"]
    assert save_row in shot["trace"]
    assert shot["turns"][0]["memory"] == f"Conversation memory: {line}"


def test_the_health_panel_names_the_memory_backend_and_its_state() -> None:
    """D: the conversation-memory row says Firestore (durable) or in-process memory (not
    durable), the store's state with any failing operations, and the note."""
    variants = {
        "firestore_ok": {
            "status": "ok",
            "backend": "firestore",
            "durable": True,
            "store": {"status": "ok", "failing": []},
            "database": "(default)",
        },
        "firestore_degraded": {
            "status": "degraded",
            "backend": "firestore",
            "durable": True,
            "store": {"status": "degraded", "failing": ["read", "write"]},
            "note": "Conversation memory could not be read or saved recently.",
        },
        "memory_cloud_run": {
            "status": "degraded",
            "backend": "memory",
            "durable": False,
            "store": {"status": "not_used_yet", "failing": []},
            "sessions": 3,
            "session_limit": 500,
            "note": "In-process memory on Cloud Run is lost when the instance is replaced.",
        },
    }
    rows = {}
    for name, part in variants.items():
        body = {"status": part["status"], "components": {"conversation_memory": part}}
        steps = [
            {"do": "health", "body": body},
            {"do": "refresh"},
            {"do": "advance", "ms": 10},
            {"do": "snapshot", "name": "h"},
        ]
        rows[name] = run(steps)["snapshots"]["h"]["health"][0]
    assert rows["firestore_ok"]["detail"] == " - Firestore (durable); store ok"
    assert rows["firestore_degraded"]["detail"] == (
        " - Firestore (durable); store degraded: read, write failing; Conversation memory "
        "could not be read or saved recently."
    )
    assert rows["memory_cloud_run"]["detail"] == (
        " - In-process memory (not durable); store not used yet; 3 conversations held of 500; "
        "In-process memory on Cloud Run is lost when the instance is replaced."
    )
    assert all(row["name"] == "Conversation memory" for row in rows.values())


# ------------------------------------------------------------------ F: usage limits (G84)

RATE_LIMITED = {
    "error": "rate_limited",
    "message": "This address has started 60 conversation turns in the last hour, the limit of "
    "this public demo. Please try again in about 12 minutes.",
    "retry_after_seconds": 720,
}
SPEND_LIMIT = {
    "error": "spend_limit_reached",
    "message": "This demo has reached its daily model spending limit (USD 5.00). It resets at "
    "00:00 UTC, in about 3 hours.",
    "retry_after_seconds": 10800,
}


@pytest.mark.parametrize("body", [RATE_LIMITED, SPEND_LIMIT], ids=["rate", "spend"])
def test_a_limit_refusal_shows_its_message_and_keeps_the_question(body: dict[str, Any]) -> None:
    """F (G84): a 429 shows the server's message (no raw JSON), puts the question back in
    the box, re-enables Send, and shows no cold-start notice."""
    steps = [
        {"do": "respond", "status": 429, "json": body},
        {"do": "send", "query": "What does PEP 8 say?"},
        {"do": "watch", "name": "w", "ms": 5000, "every": 250},
    ]
    watched = run(steps)["snapshots"]["w"]
    end = watched[-1]
    assert end["turns"][0]["errors"] == [f"Error: {body['message']}"]
    assert end["query"] == "What does PEP 8 say?"
    assert end["sendDisabled"] is False
    assert end["turns"][0]["status"].startswith("Finished with an error")
    assert "{" not in end["turns"][0]["errors"][0]
    assert not [s["at"] for s in watched if not s["notice"]["hidden"]]


LIMITS = {
    "turns_per_hour_per_client": 60,
    "daily_spend_limit_usd": 5.0,
    "resets_at_utc": "2026-10-29T00:00:00Z",
    "scope": "this instance",
}
USAGE_CASES = [
    pytest.param(
        "degraded",
        {
            **LIMITS,
            "status": "degraded",
            "state": "limit_reached",
            "spent_today_usd": 5.0123,
            "refused": {"rate_limited": 3, "spend_limit_reached": 2},
            "detail": "The daily ceiling is reached.",
        },
        {},
        "degraded",
        "daily spending limit reached: new questions are refused until it resets; USD 5.01 of "
        "USD 5.00 spent today; 60 turns per hour per address; resets 2026-10-29T00:00:00Z; "
        "this instance; turns refused: 3 over the hourly turn limit, 2 over the daily "
        "spending limit; The daily ceiling is reached.",
        "Degraded: Usage limits",
        id="limit_reached",
    ),
    pytest.param(
        "ok",
        {
            **LIMITS,
            "status": "ok",
            "state": "near_limit",
            "spent_today_usd": 4.1,
            "refused": {"rate_limited": 0, "spend_limit_reached": 0},
        },
        {},
        "ok",
        "near the daily spending limit; USD 4.10 of USD 5.00 spent today; 60 turns per hour "
        "per address; resets 2026-10-29T00:00:00Z; this instance; no turns refused",
        "Service OK",
        id="near_limit",
    ),
    pytest.param(
        "degraded",
        {
            **LIMITS,
            "status": "ok",
            "state": "ok",
            "turns_per_hour_per_client": 0,
            "daily_spend_limit_usd": 0,
            "spent_today_usd": 0.42,
            "refused": {"quota_exceeded": 1},
        },
        {"tavily_mcp": {"status": "degraded", "detail": "unavailable"}},
        "ok",
        "within the limits; USD 0.42 spent today; no daily spending limit; no hourly turn "
        "limit; resets 2026-10-29T00:00:00Z; this instance; turns refused: 1 quota exceeded",
        "Degraded: Tavily MCP (live web search)",
        id="limits_off_other_degraded",
    ),
    pytest.param(
        "ok",
        {
            "status": "ok",
            "state": "ok",
            "turns_per_hour_per_client": None,
            "daily_spend_limit_usd": None,
            "spent_today_usd": 0.0,
            "resets_at_utc": "2026-10-29T00:00:00+00:00",
            "scope": "this instance",
            "refused": {},
        },
        {},
        "ok",
        "within the limits; USD 0.00 spent today; no daily spending limit; no hourly turn "
        "limit; resets 2026-10-29T00:00:00+00:00; this instance; no turns refused",
        "Service OK",
        id="m6_limits_off_as_null",
    ),
]


@pytest.mark.parametrize(("overall", "part", "others", "status", "detail", "badge"), USAGE_CASES)
def test_the_health_panel_names_the_usage_limits(
    overall: str,
    part: dict[str, Any],
    others: dict[str, Any],
    status: str,
    detail: str,
    badge: str,
) -> None:
    """F (G84), contract amended 2026-10-28 (sha256 19c8a736): usage_limits gets a plain
    name; its status is ok or degraded like every component and drives the badge only
    when degraded; its state reads in plain words, then the spend, the rate (0 disables
    either), the reset, the scope, and the turns refused per limit."""
    steps = [
        {
            "do": "health",
            "body": {"status": overall, "components": {**others, "usage_limits": part}},
        },
        {"do": "refresh"},
        {"do": "advance", "ms": 10},
        {"do": "snapshot", "name": "h"},
    ]
    shot = run(steps)["snapshots"]["h"]
    row = next(r for r in shot["health"] if r["name"] == "Usage limits")
    assert row["status"] == status
    assert row["detail"] == f" - {detail}"
    assert shot["healthBadge"] == badge


# ------------------------------------------------------------------ E: reload continues (G60)

KEY, TURNS = "a2.session_id", "a2.session_turns"
OLD = "sess-0123456789abcdef"
CITE_S1 = {
    "marker": "S1",
    "source_kind": "chunk",
    "chunk_id": "pep-0008#s03-c01",
    "pep_number": 8,
    "title": "Style Guide for Python Code",
    "url": "https://peps.python.org/pep-0008/",
    "section_path": "Maximum Line Length",
    "agent": "research",
    "tool": "search_corpus",
}


def history(messages: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    body = {
        "session_id": OLD,
        "status": "ok" if messages else "empty",
        "memory": {"backend": "firestore", "durable": True},
        "busy": False,
        "stored_messages": len(messages),
        "truncated": False,
        "messages": messages,
    }
    body.update(fields)
    return {"status": 200, "json": body}


SAVED = [
    {"role": "user", "turn_id": "t1", "text": "What does PEP 8 say about line length?"},
    {
        "role": "assistant",
        "turn_id": "t1",
        "text": "PEP 8 limits lines to **79** characters [S1].",
        "citations": [CITE_S1],
    },
    {"role": "user", "turn_id": "t2", "text": "And for docstrings?"},
    {
        "role": "assistant",
        "turn_id": "t2",
        "text": "Docstrings: 72 characters [S1].",
        "citations": [CITE_S1],
    },
]


@pytest.mark.parametrize("channel", [False, True], ids=["no_channel", "channel"])
def test_a_reload_restores_the_saved_turns_and_continues_the_session(channel: bool) -> None:
    """E (G60): with a stored session the page restores the saved turns read-only, with
    working citation markers, and the next question continues the same session (with
    and without the tab check over BroadcastChannel, U1 of the review of d1ebf4a)."""
    steps = [
        {"do": "advance", "ms": 300},
        {"do": "snapshot", "name": "restored"},
        {"do": "respond", "frames": [["token", {"text": "Answer."}], turn_end(), done()]},
        {"do": "send", "query": "One more question"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "continued"},
    ]
    out = run(steps, storage={KEY: OLD, TURNS: "2"}, history=history(SAVED), channel=channel)
    shot = out["snapshots"]["restored"]
    assert out["historyRequests"] == [f"api/sessions/{OLD}/messages"]
    assert [t["status"] for t in shot["turns"]] == ["Restored from conversation memory."] * 2
    assert shot["turns"][0]["answer"] == "PEP 8 limits lines to 79 characters S1."
    assert shot["turns"][0]["chips"][0]["className"] == "marker marker-s"
    assert not shot["turns"][0]["chips"][0]["disabled"]
    assert shot["citations"] == 1 and shot["citationsTurn"] == "Turn 2: 1 source"
    assert shot["turns"][1]["agents"] == (
        "Restored from conversation memory: the routing and the trace were shown while this "
        "turn ran and are not stored with the conversation."
    )
    assert shot["notice"]["text"] == (
        "Continued this tab's conversation: 2 earlier turns restored from Firestore."
    )
    assert shot["session"] == OLD
    assert out["requests"][0]["body"]["session_id"] == OLD
    continued = out["snapshots"]["continued"]
    assert len(continued["turns"]) == 3 and continued["notice"]["hidden"]
    assert continued["storage"][TURNS] == "3"


@pytest.mark.parametrize("channel", [False, True], ids=["no_channel", "channel"])
@pytest.mark.parametrize(
    "case, storage, response, notice, keeps_id",
    [
        (
            "expired",
            {KEY: OLD, TURNS: "3"},
            history([]),
            "The earlier conversation of this tab is no longer stored (it may have expired), "
            "so this is a new conversation.",
            True,
        ),
        ("never_used", {KEY: OLD, TURNS: "0"}, history([]), None, True),
        (
            "invalid",
            {KEY: OLD, TURNS: "1"},
            {"status": 422, "json": {"error": "invalid_request", "message": "bad id"}},
            "The saved session of this tab could not be used, so a new conversation started.",
            False,
        ),
        (
            "memory_unavailable",
            {KEY: OLD, TURNS: "1"},
            {
                "status": 503,
                "json": {
                    "error": "memory_unavailable",
                    "message": "Conversation memory could not be read (TimeoutError), so "
                    "earlier turns cannot be shown. You can keep asking; each answer says "
                    "whether it used earlier turns.",
                },
            },
            "Conversation memory could not be read (TimeoutError), so earlier turns cannot "
            "be shown. You can keep asking; each answer says whether it used earlier turns.",
            True,
        ),
        (
            "busy_truncated",
            {KEY: OLD, TURNS: "5"},
            history(SAVED[:2], busy=True, truncated=True),
            "Continued this tab's conversation: 1 earlier turn restored from Firestore. The "
            "answer that was still running when this page reloaded stops without being "
            "saved, so it is not shown here; ask again if you need it. Only the most recent "
            "messages are kept, so earlier ones are not shown.",
            True,
        ),
        (
            "length_truncated",
            {KEY: OLD, TURNS: "1"},
            history(
                [SAVED[0], {**SAVED[1], "text": "x" * (20_000 - 6) + " [...]"}], truncated=True
            ),
            "Continued this tab's conversation: 1 earlier turn restored from Firestore. Very "
            'long messages are shortened; their ends are marked "[...]".',
            True,
        ),
        (
            # U5 of the review of d1ebf4a: the reload stopped the conversation's first
            # answer, so the history is empty but busy.
            "busy_empty",
            {KEY: OLD, TURNS: "0"},
            history([], busy=True),
            "The answer that was still running when this page reloaded stops without being "
            "saved, so it is not shown here; ask again if you need it.",
            True,
        ),
        (
            # U7 of the review of d1ebf4a: an answer that merely ends with " [...]" is
            # not a cut text; only the count cut is named.
            "count_truncated_answer_ends_with_ellipsis",
            {KEY: OLD, TURNS: "1"},
            history(
                [SAVED[0], {**SAVED[1], "text": "It lists a, b [...]"}],
                truncated=True,
                stored_messages=6,
            ),
            "Continued this tab's conversation: 1 earlier turn restored from Firestore. Only "
            "the most recent messages are kept, so earlier ones are not shown.",
            True,
        ),
    ],
)
def test_the_restore_handles_each_history_answer(
    channel: bool,
    case: str,
    storage: dict[str, str],
    response: dict[str, Any],
    notice: str | None,
    keeps_id: bool,
) -> None:
    """E (G60): an expired or unknown session starts fresh with a plain notice, an
    invalid ID is replaced, a memory outage keeps the ID and says so once, and a busy
    or truncated history says so."""
    steps = [{"do": "advance", "ms": 300}, {"do": "snapshot", "name": "s"}]
    shot = run(steps, storage=storage, history=response, channel=channel)["snapshots"]["s"]
    if notice is None:
        assert shot["notice"]["hidden"], case
    else:
        assert shot["notice"]["text"] == notice, case
    assert (shot["storage"][KEY] == OLD) is keeps_id, case
    assert shot["session"] == shot["storage"][KEY], case


@pytest.mark.parametrize("channel", [False, True], ids=["no_channel", "channel"])
def test_reset_stores_a_fresh_session_before_a_reload(channel: bool) -> None:
    """E (G60, T-UI-07): Reset writes a new session ID first, so a reload after Reset
    restores the new, empty session and never the old one. With the tab check (U1 of
    the review of d1ebf4a), a Reset at 50 ms, inside the 250 ms check, wins: nothing of
    the old session is restored into the new one, and the next reload does not say the
    conversation expired."""
    first = run(
        [
            {"do": "advance", "ms": 50},
            {"do": "reset"},
            {"do": "advance", "ms": 350},
            {"do": "snapshot", "name": "s"},
        ],
        storage={KEY: OLD, TURNS: "2"},
        history=history(SAVED),
        channel=channel,
    )["snapshots"]["s"]
    new_id = first["storage"][KEY]
    assert new_id != OLD and first["storage"][TURNS] == "0" and first["turns"] == []
    assert first["notice"]["text"].startswith("New conversation started.")
    second = run(
        [{"do": "advance", "ms": 300}, {"do": "snapshot", "name": "s"}],
        storage=first["storage"],
        history=history([]),
        channel=channel,
    )
    assert second["historyRequests"] == [f"api/sessions/{new_id}/messages"]
    assert second["snapshots"]["s"]["turns"] == []
    assert second["snapshots"]["s"]["notice"]["hidden"]


@pytest.mark.parametrize("channel", [False, True], ids=["no_channel", "channel"])
def test_a_new_tab_starts_a_new_stored_session(channel: bool) -> None:
    """E (G60): without a stored ID the page mints one, keeps it, and asks for no
    history."""
    out = run([{"do": "advance", "ms": 300}, {"do": "snapshot", "name": "s"}], channel=channel)
    shot = out["snapshots"]["s"]
    assert out["historyRequests"] == []
    assert len(shot["storage"][KEY]) >= 32 and shot["session"] == shot["storage"][KEY]


# ------------------------------------------------------------------ H: Summary URLs (G70)


def test_a_page_read_and_a_pasted_text_source_read_plainly() -> None:
    """H (G70): a tavily_extract call names the pages it read (trace row and progress
    line), and a source without a page shows its title and excerpt instead of a web page
    with no URL; a kind the page does not know reads by its own name and is not guessed
    (coordinator, 2026-10-28T01:08Z). a2-m6 sends no citation for pasted text (contract
    sha256 396e4db6), so 'user_text' here is only a kind the page does not know."""
    url = "https://peps.python.org/pep-0008/"
    working = [
        trace("turn_start", query_chars=5),
        trace(
            "mcp_tool_call",
            agent="summary",
            node="summary",
            tool="tavily_extract",
            arguments={"urls": [url]},
            status="ok",
            result_count=1,
        ),
    ]
    pasted = {
        "marker": "S1",
        "source_kind": "user_text",
        "title": "Text you pasted in this question",
        "excerpt": "Readability counts.",
        "agent": "summary",
        "tool": "user_text",
    }
    steps = [
        {"do": "respond", "frames": working, "after": "hold"},
        {"do": "send", "query": f"Summarize this page: {url}"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "working"},
        {"do": "stop"},
        {"do": "advance", "ms": 50},
        {
            "do": "respond",
            "frames": [
                ["token", {"text": "The text says readability counts [S1]."}],
                ["citation", pasted],
                turn_end(citations=1),
                done(citations=1),
            ],
        },
        {"do": "send", "query": "Summarize the following text: Readability counts."},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "pasted"},
    ]
    shots = run(steps)["snapshots"]
    working_shot = shots["working"]
    assert working_shot["turns"][0]["progress"] == ["Summary Agent read 1 web page."]
    assert (
        f"Summary Agent called tavily_extract on Tavily MCP to read 1 web page ({url}): ok, "
        "1 page read." in working_shot["trace"]
    )
    item = shots["pasted"]["citationItems"][0]
    assert item.startswith("S1Source (user text)")
    assert "Text you pasted in this question" in item and "Readability counts." in item
    assert "URL unavailable" not in item and "Web page" not in item
    chip = shots["pasted"]["turns"][1]["chips"][0]
    assert chip["title"] == "Source (user text): show it in Citations"


def test_unknown_source_kinds_and_marker_letters_render_as_plain_text() -> None:
    """H (G70), generic for values a2-m6 does not send: a source kind or marker letter the
    page does not know reads as plain text, never guessed; no source value becomes a
    class name; a missing marker, kind, agent, or tool never breaks the list or shows
    'undefined'; and a marker letter the page does not know stays text in the answer."""
    sources = [
        {
            "marker": "U1",
            "source_kind": "user_text",
            "title": "Text you pasted",
            "excerpt": "Readability counts.",
            "agent": "summary",
        },
        {
            "marker": "W1",
            "source_kind": "pasted_url",
            "url": "https://example.org/notes",
            "title": "Example notes",
            "agent": "summary",
            "tool": "tavily_extract",
        },
        {"marker": "", "title": "A source without a marker or a kind"},
        {
            "marker": '<img src=x onerror="alert(1)">',
            "source_kind": "<b>odd kind</b>",
            "title": "Odd",
            "tool": "some_tool",
        },
    ]
    steps = [
        {
            "do": "respond",
            "frames": [
                ["token", {"text": "Your text says readability counts [U1], see also [W1]."}],
                *[["citation", source] for source in sources],
                turn_end(citations=4),
                done(citations=4),
            ],
        },
        {"do": "send", "query": "Summarize: Readability counts. Also https://example.org/notes"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "s"},
    ]
    shot = run(steps)["snapshots"]["s"]
    turn = shot["turns"][0]
    assert turn["status"].startswith("Answered")
    assert turn["answer"] == "Your text says readability counts [U1], see also W1."
    assert [(c["text"], c["className"], c["title"]) for c in turn["chips"]] == [
        ("W1", "marker marker-w", "Source (pasted url): show it in Citations")
    ]
    assert shot["citations"] == 4
    items = shot["citationItems"]
    assert (
        items[0] == "U1Source (user text)Text you pastedReadability counts.Found by Summary Agent"
    )
    assert items[1] == (
        "W1Source (pasted url)Example notesexample.orgRead by Summary Agent with tavily_extract"
    )
    assert items[2] == "SourceA source without a marker or a kind"
    assert items[3] == "<img src=...Source (b odd kind b)OddFound with some_tool"
    assert not any("undefined" in item or "Text you provided" in item for item in items)
    details = shot["citationDetails"]
    assert [d["className"] for d in details] == [
        "citation citation-other",
        "citation citation-other",
        "citation citation-other",
        "citation citation-other",
    ]
    assert [d["markers"] for d in details] == [
        ["marker marker-other"],
        ["marker marker-w"],
        [],
        ["marker marker-other"],
    ]
    assert details[2].get("id") in ("", None)


def test_an_unknown_mcp_tool_reads_by_name_arguments_and_result_count() -> None:
    """H (G70), generic for values a2-m6 does not send: an MCP tool the page does not know,
    or a known one with other arguments, reads by its name, its arguments in plain words
    (credential-like names left out, long values shortened), and its result count, in
    the trace row and the progress line; a failed call says so."""
    long_value = "x" * 300
    frames = [
        trace("turn_start", query_chars=5),
        trace(
            "mcp_tool_call",
            agent="summary",
            node="summary",
            tool="tavily_crawl",
            arguments={
                "url": "https://docs.python.org/3/",
                "max_depth": 2,
                "api_key": "SENTINEL-VALUE-1",
                "include_images": False,
                "select_paths": ["/3/library/*", "/3/tutorial/*"],
            },
            status="ok",
            result_count=5,
        ),
        trace(
            "mcp_tool_call",
            agent="research",
            node="research",
            tool="tavily_extract",
            arguments={"url": "https://peps.python.org/pep-0020/", "note": long_value},
            status="error",
            error_kind="timeout",
        ),
        trace(
            "mcp_tool_call",
            agent="research",
            node="research",
            tool="tavily_map",
            arguments={"auth_token": "SENTINEL-VALUE-2", "a": 1, "b": 2, "c": 3, "d": 4, "e": 5},
            status="ok",
            result_count=0,
        ),
        trace("mcp_tool_call", agent="research", node="research", status="ok"),
    ]
    steps = [
        {"do": "respond", "frames": frames, "after": "hold"},
        {"do": "send", "query": "Crawl the Python docs"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "s"},
    ]
    shot = run(steps)["snapshots"]["s"]
    crawl_args = (
        'url "https://docs.python.org/3/", max depth 2, include images false, '
        'select paths "/3/library/*", "/3/tutorial/*"'
    )
    shortened = "x" * 77 + "..."
    assert shot["turns"][0]["progress"] == [
        f"Summary Agent called tavily_crawl with {crawl_args}: 5 results.",
        "Research Agent called tavily_extract with url "
        f'"https://peps.python.org/pep-0020/", note "{shortened}", but it failed: timed out '
        "(timeout).",
        "Research Agent called tavily_map with a 1, b 2, c 3, d 4, 1 more argument: 0 results.",
        "Research Agent called an unnamed tool.",
    ]
    assert (
        f"Summary Agent called tavily_crawl on Tavily MCP with {crawl_args}: ok, 5 results."
        in (shot["trace"])
    )
    assert (
        "Research Agent called tavily_extract on Tavily MCP with url "
        f'"https://peps.python.org/pep-0020/", note "{shortened}": failed: timed out (timeout).'
    ) in shot["trace"]
    assert "Research Agent called an unnamed tool on Tavily MCP: ok." in shot["trace"]
    shown = " ".join(shot["trace"] + shot["turns"][0]["progress"])
    assert "SENTINEL" not in shown and "undefined" not in shown


# ------------------------------------------------------------------ H: a2-m6's G70 shapes

VENV = "https://docs.python.org/3/tutorial/venv.html"
PEP20 = "https://peps.python.org/pep-0020/"


def extract(urls: list[str], status: str = "ok", count: int | None = None, **extra: Any) -> Any:
    return trace(
        "mcp_tool_call",
        agent="summary",
        node="summary",
        tool="tavily_extract",
        arguments={"urls": urls, **extra.pop("args", {})},
        status=status,
        result_count=count,
        **extra,
    )


def test_page_reads_name_pages_read_unreadable_pages_and_failures() -> None:
    """H (G70), a2-m6's shapes (contract sha256 396e4db6): a tavily_extract call's
    result_count is the pages read, so the trace row and progress line say how many of
    the pages asked for were read, and an unreadable page (status ok, 0 pages) reads
    'could not read the page'; a failed call names its error kind in words, for page
    reads and web searches alike."""
    frames = [
        trace("turn_start", query_chars=5),
        extract([VENV], count=1, latency_ms=812.4),
        extract([VENV, PEP20], count=1),
        extract([VENV], count=0),
        extract([VENV, PEP20], count=0),
        extract([VENV], count=1, args={"query": "virtual environments"}),
        extract([VENV], status="error", error_kind="tool_timeout"),
        trace(
            "mcp_tool_call",
            agent="research",
            node="research",
            tool="tavily_search",
            arguments={"query": "Python news"},
            status="unavailable",
            error_kind="connection",
        ),
        trace(
            "mcp_tool_call",
            agent="research",
            node="research",
            tool="tavily_search",
            arguments={"query": "Python news"},
            status="timeout",
            error_kind="timeout",
        ),
    ]
    steps = [
        {"do": "respond", "frames": frames, "after": "hold"},
        {"do": "send", "query": f"Summarize this page: {VENV}"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "s"},
    ]
    shot = run(steps)["snapshots"]["s"]
    assert shot["turns"][0]["progress"] == [
        "Summary Agent read 1 web page.",
        "Summary Agent read 1 of 2 web pages.",
        "Summary Agent could not read the page.",
        "Summary Agent could not read any of the 2 web pages.",
        "Summary Agent read 1 web page.",
        "Summary Agent tried to read 1 web page, but it failed: the agent's time limit for the "
        "tool ran out (tool_timeout).",
        'Research Agent searched the web for "Python news", but it failed: Tavily is '
        "unavailable for now: the connection failed (connection).",
        'Research Agent searched the web for "Python news", but it failed: timed out (timeout).',
    ]
    calls = [t for t in shot["trace"] if "on Tavily MCP" in t]
    on = "on Tavily MCP to read"
    assert calls == [
        f"Summary Agent called tavily_extract {on} 1 web page ({VENV}): ok, 1 page read, 0.8 s.",
        f"Summary Agent called tavily_extract {on} 2 web pages ({VENV}, {PEP20}): ok, 1 of 2 "
        "pages read.",
        f"Summary Agent called tavily_extract {on} 1 web page ({VENV}): ok, but the page could "
        "not be read.",
        f"Summary Agent called tavily_extract {on} 2 web pages ({VENV}, {PEP20}): ok, but none "
        "of the 2 pages could be read.",
        f'Summary Agent called tavily_extract {on} 1 web page ({VENV}) for "virtual '
        'environments": ok, 1 page read.',
        f"Summary Agent called tavily_extract {on} 1 web page ({VENV}): failed: the agent's "
        "time limit for the tool ran out (tool_timeout).",
        'Research Agent called tavily_search on Tavily MCP for "Python news": failed: Tavily '
        "is unavailable for now: the connection failed (connection).",
        'Research Agent called tavily_search on Tavily MCP for "Python news": failed: timed '
        "out (timeout).",
    ]


def test_an_extracted_page_is_a_web_citation_read_by_the_summary_agent() -> None:
    """H (G70), a2-m6's shapes: the page a tavily_extract call read is a [W#] citation
    with source_kind 'web' and tool 'tavily_extract'; its title is often the URL. The
    chip names a web page and the Citations panel says the agent read it."""
    page = {
        "marker": "W1",
        "source_kind": "web",
        "title": VENV,
        "url": VENV,
        "agent": "summary",
        "tool": "tavily_extract",
    }
    frames = [
        trace("turn_start", query_chars=5),
        extract([VENV], count=1),
        ["token", {"text": "The page explains how to create a virtual environment [W1]."}],
        ["citation", page],
        turn_end(citations=1, answer_status="answered"),
        done(citations=1, answer_status="answered"),
    ]
    steps = [
        {"do": "respond", "frames": frames},
        {"do": "send", "query": f"Summarize this page: {VENV}"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "s"},
    ]
    shot = run(steps)["snapshots"]["s"]
    turn = shot["turns"][0]
    assert turn["status"].startswith("Answered in")
    assert [(c["text"], c["className"], c["title"]) for c in turn["chips"]] == [
        ("W1", "marker marker-w", "Web page: show it in Citations")
    ]
    assert shot["citationItems"] == [
        f"W1Web page{VENV}docs.python.orgRead by Summary Agent with tavily_extract"
    ]
    assert shot["citationDetails"][0]["className"] == "citation citation-web"
    assert shot["citationsEmpty"]["hidden"]


def test_a_pasted_text_summary_has_no_marker_and_the_panel_says_where_its_points_come_from() -> (
    None
):
    """H (G70, G78), a2-m6's shapes: a summary of pasted text has no citation and no
    marker; each point ends with the plain text '(your text)'. The answer shows it as
    written, no chip appears, and once the turn ends the Citations panel says where the
    marked points come from, also beside the sources of an answer that cites some, and
    after a reload restores the turn. While the answer streams, the panel says nothing
    about it yet."""
    pasted = "- Readability counts (your text)\n- Errors should never pass silently (your text)"
    page = {
        "marker": "W1",
        "source_kind": "web",
        "title": PEP20,
        "url": PEP20,
        "agent": "summary",
        "tool": "tavily_extract",
    }
    note = (
        'Points marked "(your text)" summarize the text in your question; they have no '
        "source marker."
    )
    steps = [
        {
            "do": "respond",
            "frames": [trace("turn_start", query_chars=5), ["token", {"text": pasted}]],
            "after": "hold",
        },
        {"do": "send", "query": "Summarize: Readability counts. Errors should never pass."},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "streaming"},
        {"do": "stop"},
        {"do": "advance", "ms": 50},
        {
            "do": "respond",
            "frames": [
                trace("turn_start", query_chars=5),
                ["token", {"text": pasted}],
                turn_end(citations=0, answer_status="answered"),
                done(citations=0, answer_status="answered"),
            ],
        },
        {"do": "send", "query": "Summarize: Readability counts. Errors should never pass."},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "pasted"},
        {
            "do": "respond",
            "frames": [
                trace("turn_start", query_chars=5),
                ["token", {"text": f"{pasted}\n- The Zen of Python lists 19 aphorisms [W1]."}],
                ["citation", page],
                turn_end(citations=1, answer_status="answered"),
                done(citations=1, answer_status="answered"),
            ],
        },
        {"do": "send", "query": f"Summarize my notes and {PEP20}"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "mixed"},
    ]
    shots = run(steps)["snapshots"]
    assert shots["streaming"]["citationsEmpty"]["text"] == (
        "Sources cited in this answer appear here when it finishes."
    )
    turn = shots["pasted"]["turns"][1]
    assert turn["status"].startswith("Answered in")
    assert "Readability counts (your text)" in turn["answer"] and turn["chips"] == []
    assert shots["pasted"]["citations"] == 0
    assert shots["pasted"]["citationsEmpty"] == {
        "hidden": False,
        "text": f"This answer cites no sources. {note}",
    }
    assert shots["mixed"]["citations"] == 1
    assert shots["mixed"]["citationsEmpty"] == {"hidden": False, "text": note}

    restored = history(
        [
            {"role": "user", "turn_id": "t1", "text": "Summarize: Readability counts."},
            {"role": "assistant", "turn_id": "t1", "text": pasted, "citations": []},
        ]
    )
    out = run(
        [{"do": "advance", "ms": 50}, {"do": "snapshot", "name": "r"}],
        storage={KEY: OLD, TURNS: "1"},
        history=restored,
    )
    shot = out["snapshots"]["r"]
    assert shot["turns"][0]["status"] == "Restored from conversation memory."
    assert shot["citationsEmpty"] == {
        "hidden": False,
        "text": f"This answer cites no sources. {note}",
    }


# ------------------------------------------------------------------ K8: server shutdown

SHUTDOWN = "The server is restarting, so this answer was stopped. Please ask again in a moment."
SHUTDOWN_REFUSAL = {"error": "server_shutting_down", "message": SHUTDOWN}


@pytest.mark.parametrize("with_done", [True, False], ids=["done_error", "closed"])
def test_a_server_shutdown_mid_stream_stops_the_turn_and_keeps_the_question(
    with_done: bool,
) -> None:
    """K8 (a2-m6 ADR 0046, 67446e7): after a server SIGTERM the stream ends with an error
    frame (code server_shutting_down) and done(error). The page shows the message, counts
    the turn as stopped (no 'sources appear' text, progress lines gone, the marker
    inert, the session's turn count unchanged), and puts the question back in the box;
    a stream cut right after the error frame reads the same, with no extra error."""
    query = "What does PEP 8 say about line length?"
    frames = [
        trace("turn_start", query_chars=len(query)),
        trace("agent_route", hop=1, next_agent="research", routing_reason="a corpus question"),
        trace("node_start", node="research", agent="research"),
        trace(
            "rag_retrieval",
            agent="research",
            query="line length",
            chunks=[{"marker": "S1", "chunk_id": "pep-0008#s03-c01"}],
        ),
        ["token", {"text": "PEP 8 limits lines to 79 characters [S1]"}],
        ["error", {"turn_id": "t1", "code": "server_shutting_down", "message": SHUTDOWN}],
    ]
    if with_done:
        frames.append(["done", {"turn_id": "t1", "status": "error", "summary": {}}])
    steps = [
        {"do": "respond", "frames": frames},
        {"do": "send", "query": query},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "s"},
    ]
    shot = run(steps, storage={TURNS: "0"})["snapshots"]["s"]
    turn = shot["turns"][0]
    assert turn["status"].startswith("Stopped by a server restart after")
    assert turn["errors"] == [f"Stopped: {SHUTDOWN}"]
    assert turn["progress"] == []
    assert [(c["text"], c["disabled"]) for c in turn["chips"]] == [("S1", True)]
    assert "marker-unsent" in turn["chips"][0]["className"]
    assert shot["citationsEmpty"] == {
        "hidden": False,
        "text": "A server restart stopped this answer before its sources were sent.",
    }
    assert "Stopped by a server restart before the answer finished." in shot["trace"]
    assert not any("connection closed" in t for t in shot["trace"])
    assert shot["query"] == query and not shot["sendDisabled"]
    assert shot["storage"][TURNS] == "0"


def test_a_shutdown_refusal_is_retried_once_after_retry_after_without_the_wake_notice() -> None:
    """K8: a new turn sent while the server shuts down gets 503 server_shutting_down with
    Retry-After 5. The page shows the message in the turn's status, never the cold-start
    notice, waits 5 s, and sends once more; when that one is answered, no error remains."""
    steps = [
        {"do": "respond", "status": 503, "json": SHUTDOWN_REFUSAL, "headers": {"retry-after": "5"}},
        {"do": "respond", "frames": answered("PEP 8 limits lines to 79 characters.")},
        {"do": "send", "query": "What does PEP 8 say about line length?"},
        {"do": "watch", "name": "w", "ms": 5400, "every": 100},
    ]
    out = run(steps)
    watched = out["snapshots"]["w"]
    waiting = [s for s in watched if s["at"] < 5000]
    assert all(f"{SHUTDOWN} Trying again in 5 s..." in s["turns"][0]["status"] for s in waiting)
    assert not any(s["notice"]["kind"] == "wake" and not s["notice"]["hidden"] for s in watched)
    assert [r["at"] for r in out["requests"]] == [0, 5000]
    last = watched[-1]
    assert last["turns"][0]["status"].startswith("Answered in")
    assert last["turns"][0]["errors"] == []
    assert last["turns"][0]["answer"] == "PEP 8 limits lines to 79 characters."
    assert f"{SHUTDOWN} The page tries once more after 5 s." in last["trace"]


@pytest.mark.parametrize(
    ("second", "retry_after", "requests"),
    [
        pytest.param(
            {"status": 503, "json": SHUTDOWN_REFUSAL, "headers": {"retry-after": "5"}},
            "5",
            [0, 5000],
            id="refused_twice",
        ),
        pytest.param(None, "60", [0], id="retry_after_too_long"),
    ],
)
def test_a_shutdown_refusal_that_persists_shows_its_message_and_keeps_the_question(
    second: dict[str, Any] | None, retry_after: str, requests: list[int]
) -> None:
    """K8: when the retry is refused too, or Retry-After is longer than the page waits
    (30 s), the message shows like other refusals, the question goes back in the box,
    Send is enabled again, and the cold-start notice never shows."""
    first = {"status": 503, "json": SHUTDOWN_REFUSAL, "headers": {"retry-after": retry_after}}
    steps = [{"do": "respond", **first}]
    if second:
        steps.append({"do": "respond", **second})
    steps += [
        {"do": "send", "query": "What does PEP 8 say about line length?"},
        {"do": "watch", "name": "w", "ms": 5400, "every": 100},
    ]
    out = run(steps)
    last = out["snapshots"]["w"][-1]
    assert [r["at"] for r in out["requests"]] == requests
    assert last["turns"][0]["errors"] == [f"Error: {SHUTDOWN}"]
    assert last["turns"][0]["status"].startswith("Finished with an error")
    assert last["query"] == "What does PEP 8 say about line length?" and not last["sendDisabled"]
    assert not any(
        s["notice"]["kind"] == "wake" and not s["notice"]["hidden"] for s in out["snapshots"]["w"]
    )


def test_stop_during_the_shutdown_wait_ends_the_turn_at_once() -> None:
    """K8: Stop while the page waits out Retry-After ends the turn right away, and no
    second request is sent."""
    steps = [
        {"do": "respond", "status": 503, "json": SHUTDOWN_REFUSAL, "headers": {"retry-after": "5"}},
        {"do": "respond", "frames": answered("never sent")},
        {"do": "send", "query": "What does PEP 8 say about line length?"},
        {"do": "advance", "ms": 1000},
        {"do": "stop"},
        {"do": "advance", "ms": 10},
        {"do": "snapshot", "name": "stopped"},
        {"do": "advance", "ms": 6000},
        {"do": "snapshot", "name": "later"},
    ]
    out = run(steps)
    assert out["snapshots"]["stopped"]["turns"][0]["status"].startswith("Stopped after 1.0 s")
    assert not out["snapshots"]["stopped"]["sendDisabled"]
    assert [r["at"] for r in out["requests"]] == [0]
    assert out["snapshots"]["later"]["turns"][0]["status"].startswith("Stopped after")


def test_a_server_shutdown_before_any_answer_clears_the_progress_lines() -> None:
    """K8: a shutdown before the first answer token removes the progress lines the bubble
    showed while the agents worked, and leaves the stop message and an empty answer."""
    query = "What does PEP 8 say about line length?"
    working = [
        trace("turn_start", query_chars=len(query)),
        trace("agent_route", hop=1, next_agent="research", routing_reason="a corpus question"),
        trace("node_start", node="research", agent="research"),
    ]
    steps = [
        {"do": "respond", "frames": working, "after": "hold"},
        {"do": "send", "query": query},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "working"},
        {"do": "stop"},
        {"do": "advance", "ms": 50},
        {
            "do": "respond",
            "frames": [
                *working,
                ["error", {"turn_id": "t2", "code": "server_shutting_down", "message": SHUTDOWN}],
                ["done", {"turn_id": "t2", "status": "error", "summary": {}}],
            ],
        },
        {"do": "send", "query": query},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "s"},
    ]
    shots = run(steps)["snapshots"]
    assert shots["working"]["turns"][0]["progress"] == [
        "The supervisor chose the Research Agent: a corpus question",
        "Research Agent started.",
    ]
    turn = shots["s"]["turns"][1]
    assert turn["progress"] == [] and turn["answer"] == ""
    assert turn["status"].startswith("Stopped by a server restart after")
    assert turn["errors"] == [f"Stopped: {SHUTDOWN}"]


# ------------------------------------------------------------------ T-UI-01: the URL example

URL_EXAMPLE = "Summarize this page: https://docs.python.org/3/tutorial/venv.html"


def test_the_url_example_only_fills_the_box_and_sends_its_text() -> None:
    """G70 example, T-UI-01 (option A, coordinator-approved): clicking the Summary-URL
    example only fills the question box. The page navigates nowhere and fetches nothing
    from that URL; sending posts the text to api/chat like any question."""
    index = EXAMPLES.index(URL_EXAMPLE)
    steps = [
        {"do": "advance", "ms": 10},
        {"do": "click_example", "index": index},
        {"do": "snapshot", "name": "filled"},
        {"do": "respond", "frames": answered("The page explains virtual environments.")},
        {"do": "submit"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "sent"},
    ]
    out = run(steps)
    assert out["snapshots"]["filled"]["query"] == URL_EXAMPLE
    assert [r["body"]["query"] for r in out["requests"]] == [URL_EXAMPLE]
    assert set(out["fetchLog"]) == {"health", "api/chat"}
    assert not any("docs.python.org" in url or "//" in url for url in out["fetchLog"])
    assert out["location"] == "http://127.0.0.1:8765/"
    assert out["snapshots"]["sent"]["turns"][0]["status"].startswith("Answered in")


# ------------------------------------------------------------------ review of 416dca7: 2 to 7


@pytest.mark.parametrize("channel", [False, True], ids=["no_channel", "channel"])
def test_a_question_right_after_a_reload_retries_a_busy_reply(channel: bool) -> None:
    """Finding 2: the answer that ran before a reload may still be stopping on the server
    (the history says busy), so a question sent right after the reload retries the 409
    session_busy briefly, as after Stop, and is answered."""
    steps = [
        {"do": "advance", "ms": 50},
        {"do": "respond", "status": 409, "json": {"message": "busy"}, "repeatUntil": 2000},
        {"do": "respond", "frames": answered("PEP 8 limits lines to 79 characters.")},
        {"do": "send", "query": "What does PEP 8 say about line length?"},
        {"do": "advance", "ms": 3500},
        {"do": "snapshot", "name": "s"},
    ]
    out = run(
        steps,
        storage={KEY: OLD, TURNS: "1"},
        history=history(SAVED[:2], busy=True),
        channel=channel,
    )
    turn = out["snapshots"]["s"]["turns"][-1]
    assert turn["status"].startswith("Answered in") and turn["errors"] == []
    assert len(out["requests"]) > 2


def test_a_duplicated_tab_starts_its_own_session() -> None:
    """Finding 5: a duplicated tab copies sessionStorage. When another open tab answers
    that it holds the saved session, this tab starts a new session (stored before
    anything else), restores nothing of the other tab's conversation, and says why."""
    steps = [{"do": "advance", "ms": 400}, {"do": "snapshot", "name": "s"}]
    out = run(
        steps,
        storage={KEY: OLD, TURNS: "2"},
        history=history(SAVED[:2]),
        channel=True,
        other_tabs=[OLD],
    )
    shot = out["snapshots"]["s"]
    assert shot["storage"][KEY] != OLD and shot["session"] == shot["storage"][KEY]
    assert shot["storage"][TURNS] == "0"
    assert out["historyRequests"] == [] and shot["turns"] == []
    assert shot["notice"]["text"] == (
        "This tab is a copy of another open tab, so it starts its own conversation; the "
        "other tab keeps the earlier one."
    )


def test_the_tab_that_holds_a_session_claims_it_and_keeps_it() -> None:
    """Finding 5: with no other tab holding it, a reloaded tab keeps and restores its
    session after the short check, and it answers a later tab that asks about it."""
    steps = [
        {"do": "advance", "ms": 400},
        {"do": "snapshot", "name": "s"},
        {"do": "who", "session": OLD},
        {"do": "advance", "ms": 20},
    ]
    out = run(steps, storage={KEY: OLD, TURNS: "1"}, history=history(SAVED[:2]), channel=True)
    shot = out["snapshots"]["s"]
    assert shot["storage"][KEY] == OLD and out["historyRequests"] == [
        f"api/sessions/{OLD}/messages"
    ]
    assert len(shot["turns"]) == 1
    claims = [p for p in out["channelPosts"] if p["type"] == "mine"]
    assert [p["session"] for p in claims] == [OLD]


@pytest.mark.parametrize("channel", [False, True], ids=["no_channel", "channel"])
def test_a_failed_history_request_does_not_cover_a_turn_already_started(channel: bool) -> None:
    """Finding 7: when the history request fails after the user already asked, the page
    shows no 'could not be loaded' notice over that turn."""
    steps = [
        {"do": "advance", "ms": 20},
        {"do": "respond", "frames": answered("PEP 8 limits lines to 79 characters.")},
        {"do": "send", "query": "What does PEP 8 say about line length?"},
        {"do": "advance", "ms": 600},
        {"do": "snapshot", "name": "s"},
    ]
    out = run(
        steps,
        storage={KEY: OLD, TURNS: "1"},
        history={"status": 200, "reject": True, "delayMs": 300, "json": {}},
        channel=channel,
    )
    shot = out["snapshots"]["s"]
    assert shot["turns"][0]["status"].startswith("Answered in")
    assert shot["notice"]["hidden"] or "could not be loaded" not in shot["notice"]["text"]


def test_a_token_reset_shows_one_fresh_progress_line_not_the_old_list() -> None:
    """Finding 7: after a token reset with no answer left, the bubble says the answer is
    being written again instead of showing the progress lines of the discarded answer."""
    frames = [
        trace("turn_start", query_chars=5),
        trace("agent_route", hop=1, next_agent="research", routing_reason="a corpus question"),
        trace("node_start", node="research", agent="research"),
        ["token", {"text": "A first answer"}],
        ["token", {"reset": True, "reason": "fallback", "provider": "openai"}],
    ]
    steps = [
        {"do": "respond", "frames": frames, "after": "hold"},
        {"do": "send", "query": "What does PEP 8 say?"},
        {"do": "advance", "ms": 100},
        {"do": "snapshot", "name": "s"},
    ]
    turn = run(steps)["snapshots"]["s"]["turns"][0]
    assert turn["progress"] == ["The answer is being written again (fallback)..."]
    assert "A first answer" not in turn["answer"]


@pytest.mark.parametrize(
    ("backend", "durable", "text", "detail"),
    [
        pytest.param(
            "memory",
            False,
            "In-process memory: a conversation lasts while this process runs.",
            " - In-process memory (not durable); store ok; a conversation lasts while this "
            "process runs.",
            id="name_only",
        ),
        pytest.param(
            "memory",
            False,
            "In-process memory (not durable): a conversation lasts while this process runs; "
            "at most 500 conversations are kept, the least recently used dropped first.",
            " - In-process memory (not durable); store ok; a conversation lasts while this "
            "process runs; at most 500 conversations are kept, the least recently used "
            "dropped first.",
            id="m6_memory_detail",
        ),
        pytest.param(
            "firestore",
            True,
            "Firestore (durable): conversations survive instance replacement and expire 30 "
            "days after their last turn.",
            " - Firestore (durable); store ok; conversations survive instance replacement and "
            "expire 30 days after their last turn.",
            id="m6_firestore_detail",
        ),
    ],
)
def test_the_memory_note_does_not_repeat_the_backend_label(
    backend: str, durable: bool, text: str, detail: str
) -> None:
    """Finding 7: a note or detail that starts with the backend's name, alone or with its
    durability as M6's own details do (src/api/runtime.py), reads without repeating it."""
    part = {
        "status": "ok",
        "backend": backend,
        "durable": durable,
        "store": {"status": "ok", "failing": []},
        "detail": text,
    }
    steps = [
        {"do": "health", "body": {"status": "ok", "components": {"conversation_memory": part}}},
        {"do": "refresh"},
        {"do": "advance", "ms": 10},
        {"do": "snapshot", "name": "h"},
    ]
    row = run(steps)["snapshots"]["h"]["health"][0]
    assert row["detail"] == detail


# ------------------------------------------------------------------ review of d1ebf4a: U2, U3

COPY_NOTICE = (
    "This tab is a copy of another open tab, so it starts its own conversation; the other "
    "tab keeps the earlier one."
)


@pytest.mark.parametrize(
    ("other_tab", "keeps"),
    [
        pytest.param("zzzz-higher", True, id="other_higher"),
        pytest.param("!lower", False, id="other_lower"),
    ],
)
def test_two_tabs_checking_one_session_settle_it_with_one_keeper(
    other_tab: str, keeps: bool
) -> None:
    """U2 of the review of d1ebf4a: while this tab checks its saved session, another tab
    asks about the same one. The lower tab ID keeps it: this tab answers 'mine' when its
    ID is lower, and starts a new session itself when the other tab's is lower, so
    exactly one of the two keeps the session whichever heard the other."""
    steps = [
        {"do": "advance", "ms": 10},
        {"do": "who", "session": OLD, "tab": other_tab},
        {"do": "advance", "ms": 400},
        {"do": "snapshot", "name": "s"},
    ]
    out = run(steps, storage={KEY: OLD, TURNS: "2"}, history=history(SAVED), channel=True)
    shot = out["snapshots"]["s"]
    claims = [p for p in out["channelPosts"] if p["type"] == "mine"]
    if keeps:
        assert shot["storage"][KEY] == OLD and [p["session"] for p in claims] == [OLD]
        assert len(shot["turns"]) == 2
    else:
        assert shot["storage"][KEY] != OLD and claims == []
        assert shot["notice"]["text"] == COPY_NOTICE and shot["turns"] == []


def test_a_question_sent_during_the_tab_check_goes_to_this_tabs_own_session() -> None:
    """U3 of the review of d1ebf4a: a question sent while a duplicated tab still checks
    its copied session waits for the check and goes out in the new session, never in
    the other tab's conversation."""
    steps = [
        {"do": "respond", "frames": answered("PEP 8 limits lines to 79 characters.")},
        {"do": "send", "query": "What does PEP 8 say about line length?"},
        {"do": "advance", "ms": 400},
        {"do": "snapshot", "name": "s"},
    ]
    out = run(
        steps,
        storage={KEY: OLD, TURNS: "2"},
        history=history(SAVED),
        channel=True,
        other_tabs=[OLD],
    )
    shot = out["snapshots"]["s"]
    assert [r["body"]["session_id"] for r in out["requests"]] == [shot["storage"][KEY]]
    assert shot["storage"][KEY] != OLD
    assert shot["turns"][-1]["status"].startswith("Answered in")
    # The copy notice stays after the waiting question goes out (found in the browser).
    assert not shot["notice"]["hidden"] and shot["notice"]["text"] == COPY_NOTICE
