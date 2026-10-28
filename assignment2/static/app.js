// Chat page for the Assignment 2 multi-agent assistant. Vanilla JavaScript, no
// framework, no build step. POST /api/chat answers with a text/event-stream body;
// because the request is a POST, the stream is read with fetch() and a
// ReadableStream reader instead of EventSource. Frames: token, trace, citation,
// error, done. Every model, web, or corpus text is rendered with textContent or
// text nodes, never as HTML, and only http(s) URLs become links.
"use strict";

(() => {
  const MAX_QUERY_CHARS = 8000;
  const WAKE_NOTICE_MS = 4000;
  const QUIET_HINT_MS = 20000;
  const STOP_RETRY_MS = 6000;
  const SHUTDOWN_RETRY_MAX_MS = 30000; // the longest Retry-After the page waits out once (K8)
  const SESSION_CHECK_MS = 250; // how long a new tab waits for another tab to claim its session
  const CHAT_URL = "api/chat";
  const HEALTH_URL = "health";
  const CHUNK_URL = "api/chunks/";
  // A tab keeps its session across a reload (G60, ADR 0049 section 7; contract: ADR 0044).
  const SESSION_KEY = "a2.session_id";
  const SESSION_TURNS_KEY = "a2.session_turns"; // turns this tab finished in the session
  const historyUrl = (id) => `api/sessions/${encodeURIComponent(id)}/messages`;

  const AGENTS = {
    research: "Research Agent",
    summary: "Summary Agent",
    data: "Data Agent",
    supervisor: "Supervisor",
    finalize: "Final answer step",
    finish: "finish (write the final answer)",
  };
  const COMPANIES = { google: "Google", openai: "OpenAI", anthropic: "Anthropic" };
  const PROVIDERS = { google: "Google Gemini", openai: "OpenAI", anthropic: "Anthropic Claude" };
  const CALL_SITES = {
    supervisor: "supervisor routing",
    research_synthesis: "Research Agent",
    summary: "Summary Agent",
    data_sql: "Data Agent SQL",
    finalize: "final answer",
    rag_chain: "RAG chain",
  };
  const FILTERS = {
    all: null,
    routing: new Set(["agent_route", "llm_route", "llm_call", "node_start", "node_end", "turn_start", "turn_end"]),
    tools: new Set(["rag_retrieval", "mcp_tool_call", "mcp_discovery", "tool_call", "citation_check"]),
    problems: new Set(["agent_error", "notice", "client_error", "token_reset"]),
    memory: new Set(["state_load", "state_save"]),
  };

  const $ = (id) => document.getElementById(id);
  const els = {
    form: $("chat-form"),
    query: $("query"),
    send: $("send"),
    stop: $("stop"),
    reset: $("reset"),
    counter: $("counter"),
    formError: $("form-error"),
    activity: $("activity"),
    transcript: $("transcript"),
    emptyState: $("empty-state"),
    notice: $("notice"),
    sessionId: $("session-id"),
    healthBadge: $("health-badge"),
    healthPanel: $("health-panel"),
    healthList: $("health-list"),
    healthRaw: $("health-raw"),
    healthRefresh: $("health-refresh"),
    traceList: $("trace-list"),
    traceTurn: $("trace-turn"),
    traceEmpty: $("trace-empty"),
    traceFilter: $("trace-filter"),
    citationList: $("citation-list"),
    citationsTurn: $("citations-turn"),
    citationsEmpty: $("citations-empty"),
  };

  // The Citations panel's text with no turn selected, as the page was served (F10).
  const NO_TURN_CITATIONS = els.citationsEmpty.textContent;

  const state = {
    sessionId: "",
    turns: [],
    selected: null,
    streaming: null, // { turn, controller }
    generation: 0, // bumps on Reset so late callbacks of an old conversation are ignored
    stoppedAt: -Infinity, // when this page last stopped an answer (performance.now())
  };

  // ------------------------------------------------------------------ helpers

  function newSessionId() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  // Only absolute http(s) URLs become links; an empty or relative value never
  // resolves to this page (coordinator audit of 92fb7f5, finding 20).
  function safeUrl(value) {
    const text = String(value || "").trim();
    if (!/^https?:\/\//i.test(text)) return null;
    try {
      const url = new URL(text);
      return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
    } catch (_) {
      return null;
    }
  }

  function link(href, text, className) {
    const url = safeUrl(href);
    if (!url) return el("span", className, text);
    const a = el("a", className, text);
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  }

  function agentName(value) {
    return AGENTS[value] || String(value || "unknown");
  }

  function providerName(value) {
    return PROVIDERS[value] || String(value || "unknown provider");
  }

  function seconds(ms) {
    const value = Number(ms);
    return Number.isFinite(value) ? `${(value / 1000).toFixed(1)} s` : "";
  }

  function plural(count, one, many) {
    return `${count} ${count === 1 ? one : many || `${one}s`}`;
  }

  function shorten(text, limit) {
    const value = String(text || "");
    return value.length > limit ? `${value.slice(0, limit - 3)}...` : value;
  }

  // A machine name in plain words ("user_text" reads "user text"): every run of
  // characters other than letters and digits becomes one space (G70, item H).
  function plainWords(value, limit) {
    if (typeof value !== "string" && typeof value !== "number") return "";
    return shorten(String(value).replace(/[^A-Za-z0-9]+/g, " ").trim(), limit);
  }

  function showNotice(text, kind) {
    els.notice.textContent = text;
    els.notice.dataset.kind = kind || "info";
    els.notice.hidden = !text;
  }

  // ------------------------------------------------------------------ SSE reading

  function parseBlock(block) {
    let event = "message";
    const data = [];
    for (const line of block.split("\n")) {
      if (!line || line.startsWith(":")) continue; // comments are keep-alives
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      let value = colon === -1 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "event") event = value;
      else if (field === "data") data.push(value);
    }
    if (!data.length) return null;
    try {
      return { event, data: JSON.parse(data.join("\n")) };
    } catch (_) {
      return { event: "client_error", data: { message: "A frame from the server could not be read." } };
    }
  }

  async function readEventStream(response, onFrame, onBytes) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    const drain = () => {
      let end = buffer.indexOf("\n\n");
      while (end !== -1) {
        const frame = parseBlock(buffer.slice(0, end));
        buffer = buffer.slice(end + 2);
        if (frame) onFrame(frame);
        end = buffer.indexOf("\n\n");
      }
    };
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      onBytes();
      buffer += decoder.decode(value, { stream: true });
      // Normalize CRLF and CR line ends; a CR at the very end waits for the next
      // chunk, which may start with its LF (finding 33).
      const heldCr = buffer.endsWith("\r");
      if (heldCr) buffer = buffer.slice(0, -1);
      buffer = buffer.replace(/\r\n?/g, "\n");
      drain();
      if (heldCr) buffer += "\r";
    }
    buffer = (buffer + decoder.decode()).replace(/\r\n?/g, "\n");
    drain();
    if (buffer.trim()) {
      const frame = parseBlock(buffer);
      if (frame) onFrame(frame);
    }
  }

  // ------------------------------------------------------------------ answer rendering

  // Inline Markdown: bold and bold-italic (content rendered recursively, so code,
  // markers, and italics inside stay elements), code, links, citation markers,
  // italics, and bare URLs. Every piece becomes a text node or an element; nothing
  // is parsed as HTML. Each alternative is bounded and none overlaps another, so
  // matching stays linear on any input (ADR 0039). URLs may hold one level of
  // balanced parentheses (Wikipedia links). A closing ** or *** never follows
  // whitespace, as in CommonMark, so a bare **kwargs cannot close a bold (R13). A
  // Markdown link's URL ends only at whitespace or an unbalanced parenthesis, so it
  // may hold quotes, apostrophes, and brackets (R14), but never a citation marker; a
  // bare URL stops before all of them.
  //
  // Citation markers become chips only for the letters below, each with the kind of
  // source it cites. A marker with any other letter stays plain text, never guessed
  // (G70, item H; ADR 0049): a new letter goes here, and its kind into SOURCE_KINDS.
  const MARKER_KINDS = { S: "Corpus chunk", W: "Web page" };
  const MARKER_LETTERS = Object.keys(MARKER_KINDS);
  const URL_CHARS = "[^\\s<>()\\[\\]\"']";
  const URL_BODY = `(?:${URL_CHARS}|\\(${URL_CHARS}{0,200}\\)){1,2048}`;
  const LINK_URL_CHARS = `(?:[^\\s()\\[]|\\[(?![${MARKER_LETTERS.join("")}]\\d{1,4}\\]))`;
  const LINK_URL_BODY = `(?:${LINK_URL_CHARS}|\\(${LINK_URL_CHARS}{0,200}\\)){1,2048}`;
  // A closer follows no CommonMark whitespace (JS \s also holds U+FEFF, U+2028, U+2029
  // and \v, which CommonMark does not count), and no opening bracket or quote when a
  // word comes next, so g(**kwargs) and {**b} never close a bold (F1, F3; ADR 0049).
  const CM_SPACE = "[ \\t\\n\\f\\r\\u00a0\\u1680\\u2000-\\u200a\\u202f\\u205f\\u3000]";
  const closer = (stars) => `(?<!${CM_SPACE})(?!(?<=[(\\[{"'])\\*{${stars}}\\w)\\*{${stars}}`;
  const INLINE = new RegExp(
    [
      `\\*\\*\\*(?![\\s*])([^*\\n]{1,1000}?)${closer(3)}`, // 1 bold italic
      `\\*\\*(?![\\s*])((?:\`[^\`\\n]{1,500}\`|[^*\`\\n]|\\*(?!\\*)){1,2000}?)${closer(2)}`, // 2 bold
      "`([^`\\n]{1,1000})`", // 3 code
      `\\[([^\\[\\]\\n]{1,500})\\]\\((https?:\\/\\/${LINK_URL_BODY})\\)`, // 4, 5 link text, URL
      `\\[((?:${MARKER_LETTERS.join("|")})\\d{1,4})\\]`, // 6 citation marker
      "(?<![*\\w])\\*(?![\\s*])([^*\\n]{1,1000}?)(?<!\\s)\\*(?![*\\w])", // 7 italic with *
      "(?<![_\\w])_(?![\\s_])([^_\\n]{1,1000}?)(?<!\\s)_(?![_\\w])", // 8 italic with _
      `(https?:\\/\\/${URL_BODY})`, // 9 bare URL
    ].join("|"),
    "g",
  );
  // Where a URL would end without the bound: one unbounded pass over the same units,
  // started where the bounded match stopped. It stops at the first unit that cannot
  // continue, so it reads each character once (F4, F5, C24; ADR 0049).
  const URL_TAIL = new RegExp(`(?:${URL_CHARS}|\\(${URL_CHARS}{0,200}\\))*`, "y");
  const LINK_URL_TAIL = new RegExp(`(?:${LINK_URL_CHARS}|\\(${LINK_URL_CHARS}{0,200}\\))*`, "y");
  // A Markdown link's URL of more than 2,048 units: only then did the bound make the
  // link fail; any other failed link keeps the bare-URL handling (and its markup).
  const LINK_URL_OVER = new RegExp(`https?:\\/\\/(?:${LINK_URL_CHARS}|\\(${LINK_URL_CHARS}{0,200}\\)){2049}`, "y");
  const URL_TRAILING_CHARS = ".,;:!?";

  function trailingPunctuation(url) {
    // A backward scan, linear in the URL's length (ADR 0039).
    let end = url.length;
    while (end > 0 && URL_TRAILING_CHARS.includes(url[end - 1])) end -= 1;
    return url.length - end;
  }

  function renderInline(parent, text, turn, noLinks) {
    const pattern = new RegExp(INLINE.source, "g");
    let last = 0;
    let match;
    while ((match = pattern.exec(text)) !== null) {
      if (match.index > last) parent.appendChild(document.createTextNode(text.slice(last, match.index)));
      let consumed = match[0].length;
      if (match[1] !== undefined) {
        const strong = el("strong");
        const em = el("em");
        renderInline(em, match[1], turn, noLinks);
        strong.appendChild(em);
        parent.appendChild(strong);
      } else if (match[2] !== undefined) {
        const strong = el("strong");
        renderInline(strong, match[2], turn, noLinks);
        parent.appendChild(strong);
      } else if (match[3] !== undefined) {
        parent.appendChild(el("code", null, match[3]));
      } else if (match[4] !== undefined) {
        if (noLinks) {
          renderInline(parent, match[4], turn, true);
        } else {
          // Link text never holds another link (finding D32).
          const anchor = link(match[5], "", "inline-link");
          renderInline(anchor, match[4], turn, true);
          parent.appendChild(anchor);
        }
      } else if (match[6] !== undefined) {
        parent.appendChild(markerChip(match[6], turn));
      } else if (match[7] !== undefined || match[8] !== undefined) {
        const em = el("em");
        renderInline(em, match[7] !== undefined ? match[7] : match[8], turn, noLinks);
        parent.appendChild(em);
      } else {
        // A bare URL keeps sentence punctuation outside the link (finding 21). A URL
        // that the 2,048-unit bound cut short, judged by where it would naturally end
        // (inside a failed Markdown link, by the link's wider class), stays text with
        // its rest, so no link points at a shortened address (R14, F4, F5, C24).
        const start = match.index + match[0].length;
        const inLink = match.index >= 2 && text.slice(match.index - 2, match.index) === "](";
        LINK_URL_OVER.lastIndex = match.index;
        const tail = inLink && LINK_URL_OVER.test(text) ? LINK_URL_TAIL : URL_TAIL;
        tail.lastIndex = start;
        const whole = match[9] + tail.exec(text)[0];
        const wholeEnd = whole.length - trailingPunctuation(whole);
        if (wholeEnd > match[9].length) {
          parent.appendChild(document.createTextNode(whole.slice(0, wholeEnd)));
          consumed = wholeEnd;
        } else {
          const cut = trailingPunctuation(match[9]);
          const url = match[9].slice(0, match[9].length - cut);
          parent.appendChild(noLinks ? document.createTextNode(url) : link(url, url, "inline-link"));
          consumed -= cut;
        }
      }
      last = match.index + consumed;
      pattern.lastIndex = last;
    }
    if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
  }

  function markerClass(marker) {
    return Object.hasOwn(MARKER_KINDS, marker[0]) ? `marker-${marker[0].toLowerCase()}` : "marker-other";
  }

  // The page's names for the source kinds it knows. Any other kind reads by its own
  // name in plain words, never guessed (G70, item H): a new kind goes here.
  const SOURCE_KINDS = { chunk: "Corpus chunk", web: "Web page" };

  function citationKind(citation) {
    if (Object.hasOwn(SOURCE_KINDS, citation.source_kind)) return SOURCE_KINDS[citation.source_kind];
    const words = plainWords(citation.source_kind, 40);
    if (words) return `Source (${words})`;
    return safeUrl(citation.url) ? "Web page" : "Source";
  }

  function markerChip(marker, turn) {
    // In a finished turn whose source for this marker never arrived (a stopped or
    // failed answer), the chip is inert and says so (R25). A chip names the kind of the
    // source it was sent with, and its letter's kind until then.
    const cited = (turn.citations || []).find((c) => c.marker === marker);
    const unsent = turn.streaming === false && !cited;
    const chip = el("button", `marker ${markerClass(marker)}${unsent ? " marker-unsent" : ""}`, marker);
    chip.type = "button";
    if (unsent) {
      chip.disabled = true;
      chip.title = turn.done ? "No source was sent for this marker." : "No source was sent for this marker: the answer did not finish.";
      return chip;
    }
    chip.title = `${cited ? citationKind(cited) : MARKER_KINDS[marker[0]]}: show it in Citations`;
    chip.addEventListener("click", () => {
      selectTurn(turn);
      const target = document.getElementById(`cite-${turn.id}-${marker}`);
      if (target) {
        target.scrollIntoView({ block: "nearest", behavior: "smooth" });
        target.classList.remove("flash");
        void target.offsetWidth;
        target.classList.add("flash");
      }
    });
    return chip;
  }

  const BULLET = /^(\s*)(?:[-*\u2022]|(\d{1,9})[.)])\s+(.*)$/;

  function indentOf(spaces) {
    return spaces.replace(/\t/g, "    ").length;
  }

  // Block patterns added for F7 (ADR 0049); each is anchored and bounded, so a line is
  // read a fixed number of times. A table row is split in one pass.
  const HEADING = /^(#{1,6})\s+(.*)$/;
  const RULE = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/;
  const SETEXT = /^ {0,3}(?:=+|-+)[ \t]*$/;
  const QUOTE = /^ {0,3}> ?/;
  const DELIMITER_CELL = /^:?-+:?$/;

  // Cells of a pipe-table row: an unescaped "|" separates cells, and "\|" is a pipe in
  // a cell; one outer pipe on either side is optional, as in GFM.
  function tableCells(line) {
    let text = line.trim();
    if (text.startsWith("|")) text = text.slice(1);
    if (text.endsWith("|") && !text.endsWith("\\|")) text = text.slice(0, -1);
    const cells = [];
    let cell = [];
    for (let k = 0; k < text.length; k += 1) {
      if (text[k] === "\\" && text[k + 1] === "|") {
        cell.push("|");
        k += 1;
      } else if (text[k] === "|") {
        cells.push(cell.join("").trim());
        cell = [];
      } else {
        cell.push(text[k]);
      }
    }
    cells.push(cell.join("").trim());
    return cells;
  }

  function cellAlignment(delimiter) {
    if (delimiter.startsWith(":") && delimiter.endsWith(":")) return "align-center";
    if (delimiter.endsWith(":")) return "align-right";
    return delimiter.startsWith(":") ? "align-left" : null;
  }

  // A table has at most MAX_TABLE_COLUMNS columns; a wider header stays text. A short
  // row is not padded cell by cell: one empty cell spans its missing columns, and cells
  // past the header's count are dropped (as in GFM). A row's elements so never exceed its
  // own cells plus one, so rendering stays linear in the answer; padding every row to
  // the header's width made a wide header over many short rows quadratic (review of
  // 416dca7, finding 1).
  const MAX_TABLE_COLUMNS = 64;

  // A line that starts another block ends a table body, as in GFM, even when it holds a
  // pipe (review of 416dca7, finding 8).
  function startsBlock(line) {
    const text = line.trimEnd();
    return HEADING.test(text) || QUOTE.test(text) || RULE.test(text) || BULLET.test(text) || text.trimStart().startsWith("```") || /^Notes:\s*$/.test(text);
  }

  // A GFM pipe table starting at lines[start], or null: a header row with a pipe, then
  // a delimiter row with as many cells, then the body rows (non-blank lines with a pipe).
  // The header and delimiter cells of a table starting at lines[start], or null.
  function tableHead(lines, start) {
    const header = lines[start];
    const delimiter = lines[start + 1];
    if (!header.includes("|") || delimiter === undefined || !delimiter.includes("-")) return null;
    const heads = tableCells(header);
    if (heads.length > MAX_TABLE_COLUMNS) return null;
    const aligns = tableCells(delimiter);
    if (heads.length !== aligns.length || !aligns.every((c) => DELIMITER_CELL.test(c))) return null;
    return { heads, aligns };
  }

  function readTable(lines, start, turn) {
    const head = tableHead(lines, start);
    if (!head) return null;
    const { heads, aligns } = head;
    const classes = aligns.map(cellAlignment);
    const row = (cells, tag) => {
      const tr = el("tr");
      const shown = Math.min(cells.length, classes.length);
      for (let index = 0; index < shown; index += 1) {
        const cell = el(tag, classes[index]);
        renderInline(cell, cells[index], turn);
        tr.appendChild(cell);
      }
      if (shown < classes.length) {
        const rest = el(tag);
        if (classes.length - shown > 1) rest.setAttribute("colspan", String(classes.length - shown));
        tr.appendChild(rest);
      }
      return tr;
    };
    const table = el("table", "answer-table");
    table.appendChild(el("thead")).appendChild(row(heads, "th"));
    const body = el("tbody");
    let end = start + 2;
    while (end < lines.length && lines[end].trim() && lines[end].includes("|") && !startsBlock(lines[end])) {
      body.appendChild(row(tableCells(lines[end]), "td"));
      end += 1;
    }
    table.appendChild(body);
    const wrap = el("div", "table-wrap");
    wrap.appendChild(table);
    return { node: wrap, end };
  }

  // Block Markdown: paragraphs, headings (ATX levels 1 to 6 and setext), fenced code,
  // blockquotes, thematic breaks, pipe tables, a Notes section, and bullet or numbered
  // lists that nest by indentation and keep their numbering across blank lines and
  // sub-items (finding 19).
  function renderAnswer(container, text, turn) {
    container.replaceChildren();
    const lines = String(text).split("\n");
    let lists = []; // open lists, outermost first: { indent, ordered, node, item }
    let paragraph = null;
    let code = null;
    let notes = null;
    let quote = null; // the open blockquote and its current paragraph
    let quoteParagraph = null;
    let blank = false;
    const target = () => notes || container;
    const closeLists = () => {
      lists = [];
    };
    const flush = () => {
      closeLists();
      paragraph = null;
    };
    // The list item an indented quote, rule, or table belongs to: under an open list, a
    // block indented right of an item's marker joins the last such item, and the lists
    // inside it end; otherwise null, and the block ends the lists (review of 416dca7,
    // finding 8).
    // A block joins an item only when it reaches the item's content column (marker,
    // then its spaces), as in CommonMark; a less indented one ends the list (U9 of the
    // review of d1ebf4a).
    const itemFor = (rawLine) => {
      const columns = indentOf(rawLine.slice(0, rawLine.length - rawLine.trimStart().length));
      if (!columns || !lists.length) return null;
      while (lists.length > 1 && lists[lists.length - 1].content > columns) lists.pop();
      const top = lists[lists.length - 1];
      return top.item && top.content <= columns ? top.item : null;
    };
    const place = (node, rawLine) => {
      const owner = itemFor(rawLine);
      if (owner) {
        owner.appendChild(node);
        paragraph = null;
      } else {
        flush();
        target().appendChild(node);
      }
    };
    let fenceIndent = 0;
    // A code block's lines are collected and its text set once, when the fence closes
    // or the answer ends: appending to textContent per line is quadratic (F17).
    let codeLines = [];
    const closeCode = () => {
      code.textContent = codeLines.join("");
      code = null;
      codeLines = [];
    };
    for (let index = 0; index < lines.length; index += 1) {
      const raw = lines[index];
      const line = raw.trimEnd(); // linear time (finding 16)
      if (code) {
        if (line.trimStart().startsWith("```")) closeCode();
        else {
          // Strip the fence's own indentation, so code in a list item keeps its shape.
          const lead = raw.length - raw.trimStart().length;
          codeLines.push(`${raw.slice(Math.min(lead, fenceIndent))}\n`);
        }
        continue;
      }
      if (line.trimStart().startsWith("```")) {
        const pre = el("pre", "code-block");
        code = el("code");
        pre.appendChild(code);
        fenceIndent = line.length - line.trimStart().length;
        // An indented fence under an open list belongs to its last item and keeps the
        // list open (finding D7); any other fence ends the lists. Sub-lists whose
        // markers are not left of the fence end first, so a fence at an outer item's
        // indentation joins that item, not its last sub-item (R15). Indents compare in
        // columns, a tab counting as four, as list indents do (F6).
        const fenceColumns = indentOf(line.slice(0, fenceIndent));
        while (fenceIndent > 0 && lists.length > 1 && lists[lists.length - 1].indent >= fenceColumns) lists.pop();
        if (lists.length && fenceIndent > 0 && lists[lists.length - 1].item) {
          lists[lists.length - 1].item.appendChild(pre);
          blank = false; // the item goes on after a blank line before its fence (F8)
        } else {
          flush();
          target().appendChild(pre);
        }
        paragraph = null;
        quote = null;
        continue;
      }
      if (!line.trim()) {
        blank = true;
        paragraph = null;
        quote = null; // a blank line ends a blockquote
        continue;
      }
      const quoted = QUOTE.exec(line);
      if (quoted) {
        // A run of ">" lines is one blockquote whose lines render inline; a blank ">"
        // line starts a new paragraph in it (F7).
        blank = false;
        if (!quote) {
          quote = el("blockquote", "answer-quote");
          place(quote, raw);
          quoteParagraph = null;
        }
        const content = line.slice(quoted[0].length);
        if (!content.trim()) {
          quoteParagraph = null;
        } else {
          if (quoteParagraph) quoteParagraph.appendChild(document.createElement("br"));
          else quoteParagraph = quote.appendChild(el("p"));
          renderInline(quoteParagraph, content, turn);
        }
        continue;
      }
      quote = null;
      const bullet = BULLET.exec(line);
      // In a loose list, an indented rule or table after a blank line stays in its item,
      // as quotes and fences do (U8 of the review of d1ebf4a).
      const itemBlock = blank && !bullet && lists.length > 0 && (RULE.test(line) || (line.includes("|") && tableHead(lines, index) !== null)) && itemFor(raw) !== null;
      if (blank && !bullet && !itemBlock) closeLists();
      blank = false;
      if (/^Notes:\s*$/.test(line)) {
        flush();
        notes = el("div", "answer-notes");
        notes.appendChild(el("p", "notes-title", "Notes"));
        container.appendChild(notes);
        continue;
      }
      if (paragraph && SETEXT.test(line)) {
        // "===" or "---" right under a paragraph makes it a heading (setext, F7).
        paragraph.className = "answer-heading";
        paragraph = null;
        continue;
      }
      if (RULE.test(line)) {
        place(el("hr", "answer-rule"), raw);
        continue;
      }
      const heading = HEADING.exec(line);
      if (heading) {
        flush();
        const h = el("p", "answer-heading");
        renderInline(h, heading[2], turn);
        target().appendChild(h);
        continue;
      }
      const table = !bullet && line.includes("|") ? readTable(lines, index, turn) : null;
      if (table) {
        place(table.node, raw);
        index = table.end - 1;
        continue;
      }
      if (bullet) {
        const indent = indentOf(bullet[1]);
        const ordered = bullet[2] !== undefined;
        while (lists.length && lists[lists.length - 1].indent > indent) lists.pop();
        let top = lists[lists.length - 1];
        if (top && top.indent === indent && top.ordered !== ordered) {
          lists.pop();
          top = lists[lists.length - 1];
        }
        if (!top || top.indent < indent) {
          const node = el(ordered ? "ol" : "ul");
          if (ordered && Number(bullet[2]) !== 1) node.start = Number(bullet[2]);
          (top ? top.item : target()).appendChild(node);
          top = { indent, ordered, node, item: null };
          lists.push(top);
        }
        const item = el("li");
        renderInline(item, bullet[3], turn);
        top.node.appendChild(item);
        top.item = item;
        top.content = indentOf(line.slice(0, line.length - bullet[3].length));
        paragraph = null;
        continue;
      }
      if (lists.length && /^\s+/.test(line)) {
        // An indented line continues the open list item.
        const item = lists[lists.length - 1].item;
        item.appendChild(document.createElement("br"));
        renderInline(item, line.trim(), turn);
        continue;
      }
      closeLists();
      if (!paragraph) {
        paragraph = el("p");
        target().appendChild(paragraph);
      } else {
        paragraph.appendChild(document.createElement("br"));
      }
      renderInline(paragraph, line, turn);
    }
    if (code) closeCode(); // a fence still open while the answer streams
  }

  // Re-render at most every RENDER_MS while tokens arrive. A timer, not
  // requestAnimationFrame, so a tab in the background still shows the answer.
  const RENDER_MS = 40;

  function scheduleAnswer(turn) {
    if (turn.renderPending) return;
    turn.renderPending = true;
    window.setTimeout(() => {
      turn.renderPending = false;
      // Until the first answer token, a working turn shows its progress lines; the
      // answer replaces them, and an ended turn without an answer clears them (R24).
      if (turn.streaming && !turn.answer && turn.progress.length) renderProgress(turn.view.answer, turn.progress);
      else renderAnswer(turn.view.answer, turn.answer, turn);
      if (turn.streaming) turn.view.answer.appendChild(el("span", "cursor", ""));
    }, RENDER_MS);
  }

  function renderProgress(container, lines) {
    container.replaceChildren();
    const list = el("ul", "progress-lines");
    list.setAttribute("aria-label", "Progress while the agents work");
    for (const text of lines) list.appendChild(el("li", "progress-line", text));
    container.appendChild(list);
  }

  // ------------------------------------------------------------------ trace labels

  function describe(event, turn) {
    const t = event.type;
    const agent = agentName(event.agent || event.node);
    switch (t) {
      case "turn_start":
        return { label: "Turn", text: `Turn started: the question (${event.query_chars} characters) goes to the supervisor.` };
      case "state_load":
      case "state_save":
        return { label: event.type === "state_load" ? "Memory load" : "Memory save", text: memoryText(event) };
      case "node_start":
        if (event.node === "supervisor") return { label: "Step", text: "Supervisor is deciding which agent to use next." };
        if (event.node === "finalize") return { label: "Step", text: "Final answer step started: writing the answer from the agents' results." };
        return { label: "Step", text: `${agent} started${event.subtask ? `: "${shorten(event.subtask, 160)}"` : "."}` };
      case "node_end":
        if (event.node === "supervisor") return { label: "Step", text: `Supervisor finished: next is ${agentName(event.next_agent)}.` };
        if (event.node === "finalize") return { label: "Step", text: `Final answer step finished (${event.status}, ${plural(event.citations || 0, "citation")}).` };
        return {
          label: "Step",
          text: `${agent} finished (${event.status})${(event.tools_used || []).length ? `, tools used: ${event.tools_used.join(", ")}` : ", no tools used"}${event.agent_ms ? `, ${seconds(event.agent_ms)}` : ""}.`,
        };
      case "agent_route":
        return {
          label: "Agent route",
          text: `${event.next_agent === "finish" ? "Supervisor chose to finish and write the final answer" : `Hop ${event.hop}: supervisor routed to ${agentName(event.next_agent)}`}. Why: ${event.routing_reason || "no reason given"}${event.source && event.source !== "llm" ? ` (decided by: ${event.source})` : ""}`,
        };
      case "llm_route":
        return {
          label: "LLM route",
          text: `${CALL_SITES[event.call_site] || event.call_site}${event.attempt > 1 ? ` (attempt ${event.attempt})` : ""} -> ${providerName(event.provider)} ${event.model} [${event.dimension}; rule ${event.rule_id}]. ${event.reason || ""}`,
        };
      case "llm_call": {
        const attempts = event.attempts || [];
        const last = attempts[attempts.length - 1] || {};
        const usage = last.usage || {};
        const tokens = usage.input_tokens || usage.output_tokens ? `, ${usage.input_tokens || 0} in / ${usage.output_tokens || 0} out tokens` : "";
        const time = attempts.reduce((sum, a) => sum + (Number(a.seconds) || 0), 0);
        return {
          label: "LLM call",
          text: `${CALL_SITES[event.call_site] || event.call_site}: ${event.outcome === "success" ? "answered by" : "failed on"} ${providerName(event.provider)} ${event.model || ""} (${time.toFixed(1)} s${tokens}${attempts.length > 1 ? `, ${attempts.length} attempts` : ""}).`,
        };
      }
      case "rag_retrieval": {
        const chunks = event.chunks || [];
        const ids = chunks.slice(0, 3).map((c) => `${c.marker} ${c.chunk_id}`).join(", ");
        return {
          label: "RAG retrieval",
          text: `${agent} searched the PEP corpus for "${shorten(event.query, 120)}": ${plural(chunks.length, "chunk")} (${event.retrieval_mode || "vector"})${ids ? `, top: ${ids}` : ""}${event.status && event.status !== "ok" ? `, status ${event.status}` : ""}.`,
        };
      }
      case "mcp_discovery":
        return {
          label: "MCP discovery",
          text: `Tavily MCP tool discovery ${event.status === "ok" ? `succeeded: ${(event.tools || []).join(", ")}` : `failed (${event.error_kind || "error"})`}.`,
        };
      case "mcp_tool_call": {
        // A search names its query and a page read (tavily_extract) its pages; any other
        // call, or one with other arguments, names its arguments (G70, item H).
        const known = mcpKnown(event, "trace");
        const args = known ? "" : mcpArgsText(event);
        const what = known ? ` ${known}` : args ? ` with ${args}` : "";
        const count = mcpResultCount(event);
        const outcome = event.status === "ok"
          ? `ok${mcpKnown(event, "traceOutcome") ?? (count === null ? "" : `, ${plural(count, "result")}`)}`
          : `failed: ${mcpFailure(event)}`;
        return {
          label: "MCP tool call",
          text: `${agent} called ${mcpToolName(event)} on Tavily MCP${what}: ${outcome}${event.latency_ms ? `, ${seconds(event.latency_ms)}` : ""}.`,
        };
      }
      case "tool_call":
        return {
          label: "Tool call",
          text: `${agent} ran ${event.tool}: ${event.status}${event.detail ? ` (${shorten(event.detail, 160)})` : ""}.`,
        };
      case "agent_error":
        return { label: "Error captured", text: `${agent}${event.tool ? ` / ${event.tool}` : ""}: ${event.detail || event.error_kind}. The turn continues.` };
      case "citation_check": {
        const invalid = event.invalid_markers || [];
        return {
          label: "Citation check",
          text: `${event.stage === "final" ? "Final answer" : agent} citations: ${plural((event.markers || []).length, "valid marker")}${invalid.length ? `, removed invalid ${invalid.join(", ")}` : ""}${event.repaired ? ", sources line added" : ""}.`,
        };
      }
      case "notice":
        return { label: "Notice", text: event.text || "" };
      case "turn_end":
        // After a graph failure the server's hop and agent counts cover only the steps
        // saved before it, while providers lists every call that answered (R26, F14).
        // A turn the graph completed but the chat layer then failed (every provider
        // down) says so once its done frame arrives (G27).
        return {
          label: "Turn",
          text: `Turn ${event.status !== "error" && turn && turn.doneInfo && turn.doneInfo.status === "error" ? "ended with an error" : event.status}: ${seconds(event.turn_ms)}, ${plural(event.hops || 0, "hop")}, agents: ${(event.agents || []).map(agentName).join(", ") || "none"}; providers: ${(event.providers || []).map(providerName).join(", ") || "none"}.${event.status === "error" ? " The hop and agent counts cover only the steps saved before the failure; providers lists every call that answered." : ""}`,
        };
      case "token_reset":
        return { label: "Answer restarted", text: `The streamed answer was discarded and restarted (${event.reason || "fallback"}).` };
      case "client_error":
        return { label: "Error", text: event.message || "Error" };
      default:
        return { label: t || "event", text: "" };
    }
  }

  function memoryKind(event) {
    if (!event.checkpointer) return "no checkpointer";
    if (event.checkpointer === "AsyncFirestoreSaver") return "durable store (Firestore)";
    return event.durable ? "durable store" : "in-process memory, not durable";
  }

  // A plain cause for an error kind, then the class name; an unknown kind is still
  // named after a plain word (D, ADR 0049).
  const ERROR_KINDS = {
    TimeoutError: "timed out",
    ConnectionError: "connection failed",
    PermissionError: "permission denied",
    DefaultCredentialsError: "no Google credentials",
    ServiceUnavailable: "service unavailable",
  };

  function errorCause(kind) {
    if (!kind) return "";
    return ` (${ERROR_KINDS[kind] || "an error"}: ${kind})`;
  }

  // One plain sentence per memory status, for the "Memory load" and "Memory save" trace
  // rows. Statuses follow the P1 degrade path (D): a read-back is reported as what memory
  // holds, a save that did not happen says why, and the stored conversation is said to
  // be unchanged when nothing was written (ADR 0039 D11/D12, ADR 0049 section 4).
  function memoryText(event) {
    const kind = memoryKind(event);
    const cause = errorCause(event.error_kind);
    if (event.status === "none") return "No conversation memory is configured; this turn is not saved.";
    if (event.type === "state_load") {
      if (event.status === "unavailable") {
        return `Conversation memory could not be read${cause}, so this answer does not use earlier turns of the conversation.`;
      }
      if (event.status === "empty" || (event.status === "ok" && !event.messages)) return `New conversation: no earlier messages (${kind}).`;
      if (event.status === "ok") return `Conversation memory loaded: ${plural(event.messages, "earlier message")} (${kind}).`;
      return `Conversation memory before the turn reported "${event.status}"${cause} (${kind}).`;
    }
    switch (event.status) {
      case "ok":
        return `Conversation memory after the turn holds ${plural(event.messages || 0, "message")}${event.checkpoint_id ? ` (checkpoint ...${event.checkpoint_id})` : ""} (${kind}).`;
      case "unchanged":
        return `Nothing new was saved; conversation memory is as it was before the turn (${kind}).`;
      case "empty":
        return `No conversation is held in memory after this turn (${kind}).`;
      case "not_used":
        return `This turn was not saved, because conversation memory could not be read before it; the stored conversation is as it was (${kind}).`;
      case "failed":
        return `Saving this turn to conversation memory failed${cause}; the store keeps the conversation as it was before the turn (${kind}).`;
      case "skipped":
        return `The turn was stopped, so nothing was saved; conversation memory is as it was before the turn (${kind}).`;
      case "not_checked":
        // Only a confirmed write reads as saved (review of 416dca7, finding 7).
        return event.write === "ok"
          ? `This turn was saved (the write was confirmed), but reading memory back afterwards did not finish${cause}, so the number of messages held was not checked (${kind}).`
          : `No write of this turn was confirmed, and reading memory back afterwards did not finish${cause}, so it is not known whether it was saved (${kind}).`;
      case "unavailable":
        return `Conversation memory could not be read after the turn${cause} (${kind}).`;
      default:
        return `Conversation memory after the turn reported "${event.status}"${cause} (${kind}).`;
    }
  }

  // The routing box's words for the same events: what memory held before the turn and
  // what it holds after it, not what this turn "saved" (R29, D).
  function memoryBeforeTurn(event) {
    if (event.status === "ok" && event.messages) return `loaded ${plural(event.messages, "earlier message")}`;
    if (event.status === "ok" || event.status === "empty") return "new conversation";
    if (event.status === "unavailable") return `could not be read before the turn${errorCause(event.error_kind)}, so earlier turns were not used`;
    if (event.status === "none") return "none configured";
    return `before the turn: ${event.status}`;
  }

  function memoryAfterTurn(event) {
    const cause = errorCause(event.error_kind);
    switch (event.status) {
      case "ok":
        return `memory now holds ${plural(event.messages || 0, "message")}`;
      case "unchanged":
        return "nothing new held after this turn";
      case "empty":
        return "nothing held after this turn";
      case "none":
        return "this turn is not saved";
      case "not_used":
        return "this turn was not saved (memory could not be read before it)";
      case "failed":
        return `saving this turn failed${cause}; memory is as it was`;
      case "skipped":
        return "the turn was stopped, so nothing was saved";
      case "not_checked":
        return event.write === "ok"
          ? `saved; the check afterwards did not finish${cause}`
          : `not known whether saved (the write was not confirmed and the check afterwards did not finish${cause})`;
      case "unavailable":
        return `memory could not be read after the turn${cause}`;
      default:
        return `after the turn: ${event.status}${cause}`;
    }
  }

  const TOOL_STEPS = {
    run_sql: "ran a read-only SQL query on the PEP metadata",
    get_document: "read a PEP document",
    list_documents: "listed PEP documents",
  };

  // What a known Tavily MCP tool did, from its arguments and result count: `trace` and
  // `progress` name the call, `attempt` a failed one, and `traceOutcome` and
  // `progressOutcome` its result; each gives null when the arguments are not the
  // expected ones. Any other tool, or a known one with other arguments, reads by its
  // name and its arguments (G70, item H).
  const MCP_TOOLS = {
    tavily_search: {
      trace: (args) => (typeof args.query === "string" && args.query ? `for "${shorten(args.query, 120)}"` : null),
      progress: (args) => (typeof args.query === "string" && args.query ? `searched the web for "${shorten(args.query, 100)}"` : null),
    },
    // A page read: result_count is the pages read; a page that could not be read is
    // not counted and is not an error (a2-m6 contract, sha256 396e4db6).
    tavily_extract: {
      trace: (args) => {
        const urls = urlList(args.urls);
        const focus = typeof args.query === "string" && args.query ? ` for "${shorten(args.query, 80)}"` : "";
        return urls.length ? `to read ${plural(urls.length, "web page")} (${shorten(urls.join(", "), 160)})${focus}` : null;
      },
      progress: (args) => (urlList(args.urls).length ? `read ${plural(urlList(args.urls).length, "web page")}` : null),
      attempt: (args) => (urlList(args.urls).length ? `tried to read ${plural(urlList(args.urls).length, "web page")}` : null),
      traceOutcome: (args, count) => pagesRead(urlList(args.urls).length, count, false),
      progressOutcome: (args, count) => pagesRead(urlList(args.urls).length, count, true),
    },
  };

  function pagesRead(asked, count, progress) {
    if (!asked || count === null) return null;
    if (count === 0) {
      if (asked === 1) return progress ? "could not read the page" : ", but the page could not be read";
      return progress ? `could not read any of the ${asked} web pages` : `, but none of the ${asked} pages could be read`;
    }
    if (count < asked) return progress ? `read ${count} of ${asked} web pages` : `, ${count} of ${asked} pages read`;
    return progress ? `read ${plural(count, "web page")}` : `, ${plural(count, "page")} read`;
  }

  // Why an MCP call failed, in words, then its error kind (a2-m6 contract, sha256
  // 396e4db6); an unknown kind reads in plain words.
  const MCP_ERRORS = {
    auth: "the Tavily key was rejected",
    rate_limit: "Tavily's rate limit was reached",
    server_error: "a Tavily server error",
    http_error: "an HTTP error",
    timeout: "timed out",
    connection: "the connection failed",
    protocol_error: "an MCP protocol error",
    tool_error: "the tool reported an error",
    configuration: "Tavily is not configured",
    missing_tool: "the server does not offer this tool",
    unknown: "an unknown error",
    tool_timeout: "the agent's time limit for the tool ran out",
  };

  function mcpFailure(event) {
    const kind = typeof event.error_kind === "string" ? event.error_kind : "";
    const cause = Object.hasOwn(MCP_ERRORS, kind) ? MCP_ERRORS[kind] : plainWords(kind, 40);
    const status = { unavailable: "Tavily is unavailable for now", timeout: "timed out" }[event.status] || "";
    const words = [status, cause !== status ? cause : ""].filter(Boolean).join(": ") || "an error";
    return kind ? `${words} (${kind})` : words;
  }

  function urlList(value) {
    if (typeof value === "string") return value ? [value] : [];
    return Array.isArray(value) ? value.filter((url) => typeof url === "string" && url) : [];
  }

  function mcpArgs(event) {
    const args = event.arguments;
    return args && typeof args === "object" && !Array.isArray(args) ? args : {};
  }

  function mcpToolName(event) {
    return typeof event.tool === "string" && event.tool.trim() ? shorten(event.tool.trim(), 60) : "an unnamed tool";
  }

  function mcpKnown(event, where) {
    const tool = Object.hasOwn(MCP_TOOLS, event.tool) ? MCP_TOOLS[event.tool] : null;
    return tool && tool[where] ? tool[where](mcpArgs(event), mcpResultCount(event)) : null;
  }

  function mcpResultCount(event) {
    return typeof event.result_count === "number" && Number.isFinite(event.result_count) ? event.result_count : null;
  }

  // A tool's arguments in plain text: the first four, names in plain words, values
  // shortened and nested values flattened. An argument whose name suggests a
  // credential is left out; the server sends only the tool's own arguments anyway.
  const CREDENTIAL_NAME = /key|token|secret|passw|auth|cookie|credential/i;

  function mcpArgsText(event) {
    const entries = Object.entries(mcpArgs(event)).filter(([name]) => !CREDENTIAL_NAME.test(name));
    const parts = entries.slice(0, 4).map(([name, value]) => `${plainWords(name, 40) || "argument"} ${argValue(value)}`);
    if (entries.length > 4) parts.push(plural(entries.length - 4, "more argument"));
    return shorten(parts.join(", "), 240);
  }

  function argValue(value) {
    if (typeof value === "string") return `"${shorten(value, 80)}"`;
    if (typeof value === "number" || typeof value === "boolean") return String(value);
    if (value === null || value === undefined) return "none";
    if (Array.isArray(value)) {
      const shown = value.slice(0, 5).map((item) => (typeof item === "string" ? `"${shorten(item, 80)}"` : shorten(JSON.stringify(item), 40)));
      return shorten(`${shown.join(", ")}${value.length > 5 ? `, and ${value.length - 5} more` : ""}`, 160);
    }
    return shorten(JSON.stringify(value), 80);
  }

  // One plain-language progress line for a trace event, or null (R24, owner option B;
  // ADR 0049). The text goes into a text node, so a query that looks like markup stays
  // text; model and web texts are shortened.
  function progressLine(event) {
    const agent = agentName(event.agent || event.node);
    switch (event.type) {
      case "agent_route":
        if (event.next_agent === "finish") return "The supervisor chose to write the final answer.";
        return `The supervisor chose the ${agentName(event.next_agent)}${event.routing_reason ? `: ${shorten(event.routing_reason, 140)}` : "."}`;
      case "node_start":
        if (event.node === "supervisor") return "The supervisor is choosing the next step...";
        if (event.node === "finalize") return "Writing the final answer...";
        return `${agent} started${event.subtask ? `: ${shorten(event.subtask, 140)}` : "."}`;
      case "rag_retrieval": {
        const found = plural((event.chunks || []).length, "chunk");
        return `${agent} searched the PEP corpus${event.query ? ` for "${shorten(event.query, 100)}"` : ""}: ${found} found.`;
      }
      case "mcp_tool_call": {
        const known = mcpKnown(event, "progress");
        const args = known ? "" : mcpArgsText(event);
        const what = known || `called ${mcpToolName(event)}${args ? ` with ${shorten(args, 160)}` : ""}`;
        if (event.status !== "ok") return `${agent} ${mcpKnown(event, "attempt") || what}, but it failed: ${mcpFailure(event)}.`;
        const outcome = mcpKnown(event, "progressOutcome");
        if (outcome) return `${agent} ${outcome}.`;
        const count = mcpResultCount(event);
        return `${agent} ${what}${count === null ? "" : `: ${plural(count, "result")}`}.`;
      }
      case "tool_call":
        return `${agent} ${TOOL_STEPS[event.tool] || `ran ${event.tool}`}${event.status && event.status !== "ok" ? ` (${event.status})` : ""}.`;
      case "agent_error":
        return `${agent} hit an error; the turn continues.`;
      default:
        return null;
    }
  }

  function activityText(event) {
    switch (event.type) {
      case "state_load":
        return "Loading the conversation memory...";
      case "node_start":
        if (event.node === "supervisor") return "Supervisor is choosing an agent...";
        if (event.node === "finalize") return "Writing the final answer...";
        return `${agentName(event.agent || event.node)} is working...`;
      case "llm_route":
        return `Waiting for ${providerName(event.provider)} (${CALL_SITES[event.call_site] || event.call_site})...`;
      case "rag_retrieval":
        return "Read corpus chunks; continuing...";
      case "mcp_tool_call":
        return Object.hasOwn(MCP_TOOLS, event.tool) ? "Read web results; continuing..." : "A Tavily MCP call finished; continuing...";
      default:
        return null;
    }
  }

  // ------------------------------------------------------------------ trace panel

  function traceRow(turn, event) {
    const info = describe(event, turn);
    const row = el("li", "trace-row");
    row.dataset.type = event.type;
    const head = el("div", "trace-head");
    head.appendChild(el("span", `badge badge-${event.type}`, info.label));
    if (event.elapsed_ms !== undefined) head.appendChild(el("span", "trace-time", `+${seconds(event.elapsed_ms)}`));
    if (event.seq !== undefined) head.appendChild(el("span", "trace-seq", `#${event.seq}`));
    row.appendChild(head);
    row.appendChild(el("p", "trace-text", info.text));
    const details = el("details", "raw");
    details.appendChild(el("summary", null, "Details (raw JSON)"));
    const pre = el("pre");
    details.addEventListener("toggle", () => {
      if (details.open && !pre.textContent) pre.textContent = JSON.stringify(event, null, 2);
    });
    details.appendChild(pre);
    row.appendChild(details);
    const filter = FILTERS[els.traceFilter.value];
    row.hidden = Boolean(filter && !filter.has(event.type));
    return row;
  }

  function renderTrace(turn) {
    els.traceList.replaceChildren();
    if (!turn) {
      els.traceTurn.textContent = "No turn yet";
      els.traceEmpty.hidden = false;
      return;
    }
    els.traceTurn.textContent = `Turn ${turn.index}: "${shorten(turn.query, 60)}"`;
    for (const event of turn.events) els.traceList.appendChild(traceRow(turn, event));
    els.traceEmpty.hidden = turn.events.length > 0;
  }

  function addTraceEvent(turn, event) {
    turn.events.push(event);
    if (state.selected === turn) {
      els.traceEmpty.hidden = true;
      const atBottom = els.traceList.scrollHeight - els.traceList.scrollTop - els.traceList.clientHeight < 40;
      els.traceList.appendChild(traceRow(turn, event));
      if (atBottom) els.traceList.scrollTop = els.traceList.scrollHeight;
    }
  }

  function applyFilter() {
    const filter = FILTERS[els.traceFilter.value];
    for (const row of els.traceList.children) row.hidden = Boolean(filter && !filter.has(row.dataset.type));
  }

  // ------------------------------------------------------------------ citations panel

  function citationItem(turn, citation) {
    // An unknown kind or marker letter gets a neutral class, and a missing marker no
    // label, so no source value becomes a class name or breaks the list (G70, item H).
    const known = Object.hasOwn(SOURCE_KINDS, citation.source_kind);
    const item = el("li", `citation citation-${known ? citation.source_kind : "other"}`);
    const marker = typeof citation.marker === "string" ? citation.marker.trim() : "";
    const head = el("div", "citation-head");
    if (marker) {
      item.id = `cite-${turn.id}-${marker}`;
      head.appendChild(el("span", `marker ${markerClass(marker)}`, shorten(marker, 12)));
    }
    head.appendChild(el("span", "citation-kind", citationKind(citation)));
    item.appendChild(head);
    if (citation.source_kind === "chunk") {
      const id = el("p", "citation-id");
      id.appendChild(el("span", "field", "Chunk ID "));
      id.appendChild(el("code", null, citation.chunk_id));
      item.appendChild(id);
      const doc = el("p", "citation-doc");
      doc.appendChild(el("span", "field", "Document "));
      doc.appendChild(link(citation.url, `PEP ${citation.pep_number}: ${citation.title}`, "source-link"));
      item.appendChild(doc);
      if (citation.section_path) {
        const section = el("p", "citation-section");
        section.appendChild(el("span", "field", "Section "));
        section.appendChild(document.createTextNode(citation.section_path));
        item.appendChild(section);
      }
      const actions = el("div", "citation-actions");
      actions.appendChild(link(citation.url, "Open the PEP", "source-link"));
      const show = el("button", "link-button", "Show chunk text");
      show.type = "button";
      const text = el("pre", "chunk-text");
      text.hidden = true;
      show.addEventListener("click", () => toggleChunk(citation.chunk_id, show, text));
      actions.appendChild(show);
      item.appendChild(actions);
      item.appendChild(text);
    } else if (citation.source_kind === "web" || safeUrl(citation.url)) {
      const doc = el("p", "citation-doc");
      const url = safeUrl(citation.url);
      doc.appendChild(link(url, citation.title || url || "Untitled web page", "source-link"));
      item.appendChild(doc);
      item.appendChild(el("p", "citation-url", url ? new URL(url).host : "(URL unavailable)"));
    } else {
      // A source without a page, such as text the user pasted (G70): its title and a
      // short excerpt, as text.
      item.appendChild(el("p", "citation-doc", citation.title || "Untitled source"));
      const excerpt = citation.excerpt || citation.text || "";
      if (excerpt) item.appendChild(el("p", "citation-url", shorten(excerpt, 200)));
    }
    const found = foundBy(citation);
    if (found) item.appendChild(el("p", "citation-meta", found));
    return item;
  }

  // Who found a source and with which tool, leaving out what was not sent; a page the
  // agent read with tavily_extract was read, not found (G70).
  function foundBy(citation) {
    const agent = citation.agent ? agentName(citation.agent) : "";
    const tool = typeof citation.tool === "string" ? shorten(citation.tool.trim(), 60) : "";
    const verb = tool === "tavily_extract" ? "Read" : "Found";
    if (agent && tool) return `${verb} by ${agent} with ${tool}`;
    if (agent) return `${verb} by ${agent}`;
    return tool ? `${verb} with ${tool}` : "";
  }

  // A summary of text pasted into the question has no citation: each of its points
  // ends with this plain text (a2-m6 contract, sha256 396e4db6), and the Citations
  // panel says where those points come from.
  const USER_TEXT_ATTRIBUTION = "(your text)";
  const USER_TEXT_NOTE = `Points marked "${USER_TEXT_ATTRIBUTION}" summarize the text in your question; they have no source marker.`;

  function userTextNote(turn) {
    return turn.done && !turn.streaming && String(turn.answer || "").includes(USER_TEXT_ATTRIBUTION) ? USER_TEXT_NOTE : "";
  }

  async function toggleChunk(chunkId, button, target) {
    if (!target.hidden) {
      target.hidden = true;
      button.textContent = "Show chunk text";
      return;
    }
    target.hidden = false;
    button.textContent = "Hide chunk text";
    if (target.dataset.loaded) return;
    target.textContent = "Loading the chunk...";
    try {
      const response = await fetch(CHUNK_URL + encodeURIComponent(chunkId), { cache: "no-store" });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        target.textContent = body.message || `The chunk could not be loaded (HTTP ${response.status}).`;
        return;
      }
      target.textContent = body.text || "(empty chunk)";
      target.dataset.loaded = "1";
    } catch (error) {
      target.textContent = `The chunk could not be loaded: ${error.message}.`;
    }
  }

  function renderCitations(turn) {
    els.citationList.replaceChildren();
    if (!turn) {
      els.citationsTurn.textContent = "";
      els.citationsEmpty.hidden = false;
      els.citationsEmpty.textContent = NO_TURN_CITATIONS;
      return;
    }
    els.citationsTurn.textContent = `Turn ${turn.index}: ${plural(turn.citations.length, "source")}`;
    for (const citation of turn.citations) els.citationList.appendChild(citationItem(turn, citation));
    // Below the list, or after "cites no sources", where the "(your text)" points come from.
    const note = userTextNote(turn);
    els.citationsEmpty.hidden = turn.citations.length > 0 && !note;
    els.citationsEmpty.textContent = turn.citations.length ? note : [noCitationsText(turn), note].filter(Boolean).join(" ");
  }

  // Sources arrive only at the end of a turn, so a stopped or failed turn never gets
  // them; the panel says so instead of promising them (R25).
  function noCitationsText(turn) {
    if (turn.stoppedByServer) return "A server restart stopped this answer before its sources were sent.";
    if (turn.done) {
      return turn.doneInfo && turn.doneInfo.status === "error"
        ? "The turn ended with an error, so no sources were sent."
        : "This answer cites no sources.";
    }
    if (turn.streaming) return "Sources cited in this answer appear here when it finishes.";
    if (turn.outcome === "stopped") return "This answer was stopped before its sources were sent.";
    return "This answer did not finish, so its sources were not sent.";
  }

  function selectTurn(turn) {
    if (state.selected === turn) return;
    state.selected = turn;
    for (const t of state.turns) t.view.root.classList.toggle("selected", t === turn);
    renderTrace(turn);
    renderCitations(turn);
  }

  // ------------------------------------------------------------------ routing summary

  // What the trace shows of the supervisor's routing: each agent_route with whether
  // its agent started (a node_start for it followed), the hop count, and the number
  // of routed LLM calls. These match the server's summary on a normal turn and stay
  // consistent with the hops and calls listed here after a graph failure (R26).
  function routeFacts(turn) {
    const routes = [];
    let hops = 0;
    let routedCalls = 0;
    for (const e of turn.events) {
      if (e.type === "agent_route") {
        routes.push({ route: e, started: false });
        hops = Math.max(hops, Number(e.hop) || 0);
      } else if (e.type === "llm_route") {
        routedCalls += 1;
      } else if (e.type === "node_start" && routes.length) {
        const last = routes[routes.length - 1];
        const node = last.route.next_agent === "finish" ? "finalize" : last.route.next_agent;
        if (node === e.node) last.started = true;
      }
    }
    return { routes, hops, routedCalls };
  }

  function endedBefore(turn) {
    return turn.outcome === "stopped" ? "stopped before" : "the turn ended before";
  }

  function renderRouting(turn) {
    const box = turn.view.routing;
    box.replaceChildren();
    box.appendChild(el("p", "routing-title", "Routing for this turn"));
    if (turn.restored) {
      box.appendChild(el("p", "routing-agents", "Restored from conversation memory: the routing and the trace were shown while this turn ran and are not stored with the conversation."));
      return;
    }
    const facts = routeFacts(turn);
    const routes = facts.routes.map((r) => r.route);
    const workers = facts.routes.filter((r) => r.route.next_agent !== "finish");
    // While the turn runs, a routed agent is about to start; afterwards one that never
    // started is "routed to", not invoked.
    const notStarted = (r) => !r.started && !turn.streaming;
    const agents = workers.filter((r) => !notStarted(r)).map((r) => agentName(r.route.next_agent));
    const skipped = workers.filter(notStarted).map((r) => agentName(r.route.next_agent));
    const summary = el("p", "routing-agents");
    summary.appendChild(el("span", "field", "Agents invoked: "));
    let invoked = "deciding...";
    if (agents.length) invoked = agents.join(" -> ");
    else if (skipped.length) invoked = "none";
    else if (routes.length) {
      // Only finish was chosen: "answered directly" once the final answer step started
      // (or while it may still start), otherwise say where the turn stopped (F9/C23).
      const finishRan = facts.routes.some((r) => !notStarted(r));
      invoked = finishRan ? "none (answered directly)" : `none (${endedBefore(turn)} the final answer step)`;
    } else if (!turn.streaming) {
      // No route at all: "did not run" only if the supervisor never started (F13).
      const supervisorWorked = turn.events.some((e) => e.type === "node_start" || e.type === "llm_route");
      invoked = supervisorWorked ? `none (${endedBefore(turn)} the supervisor chose an agent)` : "none (the turn did not run)";
    }
    summary.appendChild(document.createTextNode(invoked));
    if (skipped.length) {
      summary.appendChild(document.createTextNode("; "));
      summary.appendChild(el("span", "field", "routed to but did not start: "));
      summary.appendChild(document.createTextNode(skipped.join(", ")));
    }
    box.appendChild(summary);

    if (routes.length) {
      const list = el("ol", "routing-hops");
      for (const fact of facts.routes) {
        const r = fact.route;
        const item = el("li");
        const finish = r.next_agent === "finish";
        let label = finish ? "Finish: write the final answer" : `Hop ${r.hop}: ${agentName(r.next_agent)}`;
        if (notStarted(fact)) {
          label = finish
            ? "Finish chosen (the final answer step did not start)"
            : `Hop ${r.hop}: routed to ${agentName(r.next_agent)} (did not start)`;
        }
        item.appendChild(el("strong", null, label));
        item.appendChild(document.createTextNode(` - ${r.routing_reason || "no reason given"}`));
        if (r.source && r.source !== "llm") item.appendChild(el("span", "tag", r.source));
        list.appendChild(item);
      }
      box.appendChild(list);
    }

    const llm = turn.events.filter((e) => e.type === "llm_route");
    if (llm.length) {
      const calls = turn.events.filter((e) => e.type === "llm_call");
      const table = el("table", "routing-table");
      const head = el("tr");
      // Three narrow columns that wrap, and each call's full route reason in its own
      // full-width row with the other candidates, so nothing is cut or clipped at a
      // laptop or phone width (G19, G26).
      for (const name of ["LLM call", "Provider and model", "Rule"]) head.appendChild(el("th", null, name));
      table.appendChild(el("thead")).appendChild(head);
      const body = el("tbody");
      llm.forEach((r, index) => {
        const row = el("tr", "call-row");
        row.appendChild(el("td", null, `${CALL_SITES[r.call_site] || r.call_site}${r.attempt > 1 ? ` (attempt ${r.attempt})` : ""}`));
        const provider = el("td");
        provider.appendChild(el("span", `provider provider-${r.provider}`, providerName(r.provider)));
        provider.appendChild(document.createTextNode(` ${r.model}`));
        row.appendChild(provider);
        row.appendChild(el("td", null, `${r.rule_id} (${r.dimension})`));
        row.dataset.index = String(index);
        body.appendChild(row);
        const whyRow = el("tr", "why-row");
        const why = el("td", "why");
        why.colSpan = 3;
        why.appendChild(el("span", "field", "Why: "));
        why.appendChild(document.createTextNode(r.reason || "no reason given"));
        const others = (r.candidates || []).filter((c) => c.provider !== r.provider || c.status !== "selected");
        if (others.length) {
          const line = el("span", "other-candidates");
          line.appendChild(el("span", "field", "Other providers: "));
          line.appendChild(document.createTextNode(others.map((c) => `${providerName(c.provider)}: ${c.status}${c.note ? ` (${c.note})` : ""}`).join("; ")));
          why.appendChild(line);
        }
        whyRow.appendChild(why);
        body.appendChild(whyRow);
      });
      table.appendChild(body);
      const wrap = el("div", "table-wrap");
      wrap.appendChild(table);
      box.appendChild(wrap);
      const answered = new Set();
      for (const call of calls) for (const a of call.attempts || []) if (a.outcome === "success") answered.add(a.provider);
      if (answered.size) {
        const line = el("p", "routing-providers");
        line.appendChild(el("span", "field", "Providers that answered: "));
        line.appendChild(document.createTextNode([...answered].map((p) => `${providerName(p)} (${COMPANIES[p] || p})`).join(", ")));
        box.appendChild(line);
      }
    }
    const load = turn.events.find((e) => e.type === "state_load");
    const save = turn.events.find((e) => e.type === "state_save");
    if (load || save) {
      const line = el("p", "routing-memory");
      line.appendChild(el("span", "field", "Conversation memory: "));
      const parts = [];
      if (load) parts.push(memoryBeforeTurn(load));
      if (save) parts.push(memoryAfterTurn(save));
      parts.push(memoryKind(load || save));
      line.appendChild(document.createTextNode(parts.join("; ")));
      box.appendChild(line);
    }
    if (turn.summary) {
      const s = turn.summary;
      // Never below the server's own count either: a trace frame that could not be
      // sent (a frame_failed error) leaves the trace one short (R26).
      const hops = Math.max(Number(s.hops) || 0, facts.hops);
      const routedCalls = Math.max(Number(s.llm_calls_routed) || 0, facts.routedCalls);
      // A failure after the final answer step (a checkpoint write) leaves the summary
      // without its citations and answer status; the frames received still have them
      // (F12).
      const citations = Math.max(Number(s.citations) || 0, turn.citations.length);
      const finalEnd = turn.events.filter((e) => e.type === "node_end" && e.node === "finalize").pop();
      const answerStatus = s.answer_status || (finalEnd && finalEnd.status) || "n/a";
      box.appendChild(
        el(
          "p",
          "routing-meta",
          `${seconds(s.turn_ms)} | ${plural(hops, "hop")} | ${plural(routedCalls, "routed LLM call")} | ${plural(citations, "citation")} | answer: ${answerStatus}${s.agent_errors ? ` | ${plural(s.agent_errors, "captured error")}` : ""}`,
        ),
      );
    }
    const show = el("button", "link-button", "Show this turn in the trace and citations panels");
    show.type = "button";
    show.addEventListener("click", () => selectTurn(turn));
    box.appendChild(show);
  }

  // ------------------------------------------------------------------ turns

  function createTurn(query) {
    els.emptyState.hidden = true;
    const turn = {
      id: `t${state.turns.length + 1}-${Math.random().toString(36).slice(2, 8)}`,
      index: state.turns.length + 1,
      query,
      answer: "",
      events: [],
      citations: [],
      done: false,
      streaming: true,
      stoppedByServer: false, // a server shutdown stopped it (K8)
      started: performance.now(),
      firstByteAt: null,
      firstTokenAt: null,
      lastFrameAt: performance.now(),
      summary: null,
      renderPending: false,
      progress: [], // progress lines until the first answer token (R24)
      view: {},
    };
    const root = el("article", "turn");
    const user = el("div", "bubble user");
    user.appendChild(el("p", "who", "You"));
    user.appendChild(el("p", "user-text", query));
    root.appendChild(user);
    const bot = el("div", "bubble assistant");
    bot.appendChild(el("p", "who", "Assistant"));
    const status = el("p", "turn-status", "Sending...");
    bot.appendChild(status);
    const answer = el("div", "answer");
    bot.appendChild(answer);
    const errors = el("div", "turn-errors");
    bot.appendChild(errors);
    const routing = el("div", "routing");
    bot.appendChild(routing);
    root.appendChild(bot);
    els.transcript.appendChild(root);
    turn.view = { root, status, answer, errors, routing };
    state.turns.push(turn);
    selectTurn(turn);
    renderRouting(turn);
    root.scrollIntoView({ block: "end", behavior: "smooth" });
    return turn;
  }

  function turnError(turn, message, label = "Error: ") {
    const box = el("div", "error-box");
    box.setAttribute("role", "alert");
    box.appendChild(el("strong", null, label));
    box.appendChild(document.createTextNode(message));
    turn.view.errors.appendChild(box);
    addTraceEvent(turn, { type: "client_error", message, elapsed_ms: performance.now() - turn.started });
  }

  function handleFrame(turn, frame) {
    const data = frame.data || {};
    turn.lastFrameAt = performance.now();
    switch (frame.event) {
      case "trace": {
        addTraceEvent(turn, data);
        const activity = activityText(data);
        if (activity) setActivity(turn, activity);
        const progress = progressLine(data);
        if (progress) {
          turn.progress.push(progress);
          if (!turn.answer) scheduleAnswer(turn);
        }
        if (data.type === "turn_end") turn.summary = data;
        if (["agent_route", "llm_route", "llm_call", "state_load", "state_save", "turn_end"].includes(data.type)) renderRouting(turn);
        break;
      }
      case "token":
        if (data.reset) {
          turn.answer = "";
          // The earlier progress lines describe the discarded answer; one line says the
          // answer is being written again (review of 416dca7, finding 7).
          turn.progress = [`The answer is being written again${data.reason ? ` (${data.reason})` : ""}...`];
          addTraceEvent(turn, { type: "token_reset", reason: data.reason, provider: data.provider });
        } else {
          if (!turn.answer) setActivity(turn, "Streaming the answer...");
          if (turn.firstTokenAt === null && data.text) turn.firstTokenAt = performance.now();
          turn.answer += data.text || "";
        }
        scheduleAnswer(turn);
        break;
      case "citation":
        turn.citations.push(data);
        if (state.selected === turn) renderCitations(turn);
        break;
      case "error":
        if (data.code === "server_shutting_down") turn.stoppedByServer = true;
        turnError(turn, data.message || "The server reported an error.", turn.stoppedByServer ? "Stopped: " : "Error: ");
        break;
      case "done":
        turn.done = true;
        turn.doneInfo = data;
        if (data.summary && Object.keys(data.summary).length) turn.summary = { ...turn.summary, ...data.summary };
        renderRouting(turn);
        // The turn_end row was drawn before this frame said the turn failed (G27).
        if (data.status === "error" && state.selected === turn && turn.events.some((e) => e.type === "turn_end" && e.status !== "error")) renderTrace(turn);
        break;
      default:
        if (frame.event === "client_error") turnError(turn, data.message);
    }
  }

  function setActivity(turn, text) {
    turn.activity = text;
    updateStatus(turn);
  }

  function updateStatus(turn) {
    const elapsed = ((performance.now() - turn.started) / 1000).toFixed(0);
    if (turn.streaming) {
      const quiet = performance.now() - turn.lastFrameAt > QUIET_HINT_MS;
      const hint = quiet ? " Still working; one model call can take up to a minute." : "";
      turn.view.status.textContent = `${turn.activity || "Waiting for the server..."} (${elapsed} s)${hint}`;
      els.activity.textContent = turn.activity || "Waiting...";
    }
  }

  function finishStatus(turn, outcome) {
    turn.streaming = false;
    turn.outcome = outcome;
    if (outcome === "answered") store(SESSION_TURNS_KEY, String((Number(stored(SESSION_TURNS_KEY)) || 0) + 1));
    const elapsed = ((performance.now() - turn.started) / 1000).toFixed(1);
    const info = turn.doneInfo || {};
    let text;
    if (outcome === "stopped") text = turn.stoppedByServer ? `Stopped by a server restart after ${elapsed} s.` : `Stopped after ${elapsed} s.`;
    else if (outcome === "failed" || info.status === "error") text = `Finished with an error after ${elapsed} s.`;
    else if (info.answer_status === "partial") text = `Answered in ${elapsed} s, with notes about partial failures (see Notes below).`;
    else if (info.answer_status === "fallback") text = `Answered in ${elapsed} s from the agents' results (the final-answer model was unavailable).`;
    else text = `Answered in ${elapsed} s.`;
    if (turn.firstTokenAt !== null && outcome !== "failed") {
      text += ` First words after ${((turn.firstTokenAt - turn.started) / 1000).toFixed(1)} s.`;
    }
    turn.view.status.textContent = text;
    turn.view.status.dataset.outcome = outcome;
    renderRouting(turn);
    scheduleAnswer(turn);
    if (state.selected === turn) renderCitations(turn);
  }

  // ------------------------------------------------------------------ sending

  // Characters are counted as code points, as the server counts them (finding D18).
  function charCount(text) {
    return Array.from(text).length;
  }

  function validate(text) {
    const trimmed = text.trim();
    if (!trimmed) return "Please enter a question first.";
    const count = charCount(trimmed);
    if (count > MAX_QUERY_CHARS) {
      return `Your message has ${count.toLocaleString("en-US")} characters; the limit is ${MAX_QUERY_CHARS.toLocaleString("en-US")}. Please shorten it.`;
    }
    return "";
  }

  function setStreaming(active) {
    els.send.disabled = active;
    els.send.textContent = active ? "Streaming..." : "Send";
    els.stop.hidden = !active;
    els.form.classList.toggle("busy", active);
    if (!active) els.activity.textContent = "";
  }

  async function readError(response) {
    return (await readRefusal(response)).message;
  }

  // A refused request's error code and message (the body is read once).
  async function readRefusal(response) {
    const fallback = `The server answered HTTP ${response.status}.`;
    try {
      const body = await response.json();
      return {
        error: typeof body.error === "string" ? body.error : "",
        message: body.message || (typeof body.detail === "string" ? body.detail : fallback),
      };
    } catch (_) {
      return { error: "", message: fallback };
    }
  }

  // While the server shuts down it refuses new turns with 503 server_shutting_down and
  // Retry-After (K8, ADR 0046 on a2-m6): the page waits that long, up to
  // SHUTDOWN_RETRY_MAX_MS, and tries once more; a missing value means 5 s.
  function retryAfterMs(response) {
    const header = response.headers && typeof response.headers.get === "function" ? response.headers.get("Retry-After") : null;
    const seconds = header === null || header === "" ? 5 : Number(header);
    if (!Number.isFinite(seconds) || seconds < 0) return 5000;
    const ms = Math.max(1000, Math.round(seconds * 1000));
    return ms <= SHUTDOWN_RETRY_MAX_MS ? ms : null;
  }

  // A wait that Stop or Reset ends at once.
  function pause(ms, signal) {
    return new Promise((resolve, reject) => {
      const aborted = () => {
        const error = new Error("Aborted");
        error.name = "AbortError";
        reject(error);
      };
      if (signal.aborted) return aborted();
      const timer = window.setTimeout(resolve, ms);
      signal.addEventListener("abort", () => {
        window.clearTimeout(timer);
        aborted();
      }, { once: true });
    });
  }

  function restoreQuestion(turn) {
    if (!els.query.value.trim()) {
      els.query.value = turn.query;
      updateCounter();
    }
  }

  async function send(query) {
    if (state.streaming) return; // one stream at a time; the button is disabled too
    if (!sessionReady) {
      waitingQuery = query;
      return;
    }
    const problem = validate(query);
    if (problem) {
      els.formError.textContent = problem;
      els.query.focus();
      return;
    }
    els.formError.textContent = "";
    if (els.notice.dataset.kind === "restore") showNotice("");
    const generation = state.generation;
    const turn = createTurn(query.trim());
    const controller = new AbortController();
    state.streaming = { turn, controller };
    setStreaming(true);
    els.query.value = "";
    updateCounter();
    const ticker = window.setInterval(() => updateStatus(turn), 1000);
    const wake = window.setTimeout(() => {
      if (turn.firstByteAt === null && state.generation === generation) {
        showNotice(
          "Waiting for the server. If the service was idle, Cloud Run may be starting a new instance (a cold start); the first answer can take up to a minute.",
          "wake",
        );
      }
    }, WAKE_NOTICE_MS);
    let outcome = "answered";
    try {
      const post = () =>
        fetch(CHAT_URL, {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
          body: JSON.stringify({ query: turn.query, session_id: state.sessionId }),
          signal: controller.signal,
          cache: "no-store",
        });
      // Any response, a busy 409 included, shows the server is awake, so the
      // cold-start notice never appears after it (R16).
      const firstByte = () => {
        if (turn.firstByteAt === null) {
          turn.firstByteAt = performance.now();
          if (els.notice.dataset.kind === "wake") showNotice("");
        }
      };
      let response = await post();
      firstByte();
      // Right after this page's own Stop, the stopped turn may still be unwinding on
      // the server (up to 5 s); retry a busy answer briefly instead of showing an
      // error (finding D3).
      const deadline = performance.now() + STOP_RETRY_MS;
      while (response.status === 409 && performance.now() - state.stoppedAt < STOP_RETRY_MS && performance.now() < deadline) {
        setActivity(turn, "The previous answer is still stopping; retrying...");
        await new Promise((resolve) => window.setTimeout(resolve, 400));
        response = await post();
      }
      // A server that is shutting down refuses the turn before it starts; the page says
      // so and tries once more after Retry-After, when another instance takes it (K8).
      // The refusal is a response, so the cold-start notice stays away (R16).
      let refusal = null;
      if (response.status === 503) {
        refusal = await readRefusal(response);
        const wait = refusal.error === "server_shutting_down" ? retryAfterMs(response) : null;
        if (wait !== null) {
          setActivity(turn, `${refusal.message} Trying again in ${Math.round(wait / 1000)} s...`);
          addTraceEvent(turn, {
            type: "notice",
            text: `${refusal.message} The page tries once more after ${Math.round(wait / 1000)} s.`,
            elapsed_ms: performance.now() - turn.started,
          });
          await pause(wait, controller.signal);
          response = await post();
          refusal = null;
        }
      }
      if (!response.ok) {
        outcome = "failed";
        turnError(turn, refusal ? refusal.message : await readError(response));
        // The server refused before any turn ran (busy, invalid, a rate or spend limit
        // (G84), or a shutdown (K8)): the question goes back in the box so it can be sent
        // again.
        restoreQuestion(turn);
        return;
      }
      if (!response.body || typeof response.body.getReader !== "function") {
        outcome = "failed";
        turnError(turn, "This browser cannot read a streamed response.");
        return;
      }
      setActivity(turn, "Connected; the supervisor is starting...");
      await readEventStream(response, (frame) => handleFrame(turn, frame), firstByte);
      if (turn.stoppedByServer) {
        // A server shutdown stopped the turn (K8): it counts as stopped, and the question
        // goes back in the box for a resend.
        outcome = "stopped";
        addTraceEvent(turn, { type: "notice", text: "Stopped by a server restart before the answer finished." });
        restoreQuestion(turn);
      } else if (!turn.done) {
        outcome = "failed";
        turnError(turn, "The connection closed before the answer finished. Please try again.");
      } else if (turn.doneInfo && turn.doneInfo.status === "error") {
        outcome = "failed";
      }
    } catch (error) {
      if (error && error.name === "AbortError") {
        outcome = "stopped";
        if (state.generation === generation) addTraceEvent(turn, { type: "notice", text: "Stopped by the user before the answer finished." });
      } else {
        outcome = "failed";
        turnError(turn, `Network error: the server could not be reached or the connection dropped (${error && error.message ? error.message : "unknown error"}). Check the connection and try again.`);
      }
    } finally {
      window.clearInterval(ticker);
      window.clearTimeout(wake);
      if (els.notice.dataset.kind === "wake") showNotice("");
      if (state.generation === generation) {
        finishStatus(turn, outcome);
        state.streaming = null;
        setStreaming(false);
        refreshHealth();
        els.query.focus();
      }
    }
  }

  function stop() {
    if (state.streaming) {
      state.stoppedAt = performance.now();
      state.streaming.controller.abort();
    }
  }

  // sessionStorage can be missing or throw (private mode, blocked storage); the page then
  // works as before, with a session per page load.
  function stored(key) {
    try {
      return window.sessionStorage.getItem(key);
    } catch (_) {
      return null;
    }
  }

  function store(key, value) {
    try {
      window.sessionStorage.setItem(key, value);
    } catch (_) {
      // nothing to keep across a reload
    }
  }

  function useSession(id) {
    state.sessionId = id;
    els.sessionId.textContent = id.slice(0, 8);
    els.sessionId.title = id;
  }

  function startNewSession() {
    const id = newSessionId();
    store(SESSION_KEY, id);
    store(SESSION_TURNS_KEY, "0");
    useSession(id);
  }

  // A restored turn: the question and the answer as the user saw them, with their
  // citations; read-only, and marked as restored (G60).
  function restoreTurn(query, answer, citations) {
    const turn = createTurn(query);
    turn.restored = true;
    turn.streaming = false;
    turn.done = true;
    turn.doneInfo = { status: "completed" };
    turn.outcome = "restored";
    turn.answer = answer || "";
    turn.citations = Array.isArray(citations) ? citations : [];
    turn.view.status.textContent = answer ? "Restored from conversation memory." : "Restored from conversation memory; no saved answer.";
    turn.view.status.dataset.outcome = "restored";
    turn.view.root.classList.add("restored");
    addTraceEvent(turn, { type: "notice", text: "This turn was restored from conversation memory after a reload; its trace is not stored." });
    renderAnswer(turn.view.answer, turn.answer, turn);
    renderRouting(turn);
    if (state.selected === turn) renderCitations(turn);
    return turn;
  }

  const BUSY_RESTORE = "The answer that was still running when this page reloaded stops without being saved, so it is not shown here; ask again if you need it.";
  const HISTORY_CUT_CHARS = 20000; // the history route's per-text bound, " [...]" included

  async function restoreSession(id, generation = state.generation) {
    let response;
    let body = {};
    try {
      response = await fetch(historyUrl(id), { cache: "no-store" });
      body = await response.json().catch(() => ({}));
    } catch (error) {
      // A question sent meanwhile goes on without the notice (review of 416dca7, 7).
      if (state.generation === generation && !state.turns.length && !state.streaming) showNotice("The earlier turns of this conversation could not be loaded (the server could not be reached). You can keep asking.", "restore");
      return;
    }
    // The answer that ran before this page loaded may still be stopping on the server
    // (busy); a question sent now retries a busy reply briefly, as after Stop (review of
    // 416dca7, finding 2).
    if (state.generation === generation && body.busy) state.stoppedAt = performance.now();
    // Reset, or a question sent meanwhile, wins over a late restore.
    if (state.generation !== generation || state.turns.length || state.streaming) return;
    if (response.status === 422) {
      startNewSession();
      showNotice("The saved session of this tab could not be used, so a new conversation started.", "restore");
      return;
    }
    if (!response.ok) {
      showNotice(body.message || `The earlier turns of this conversation could not be loaded (HTTP ${response.status}). You can keep asking.`, "restore");
      return;
    }
    const messages = Array.isArray(body.messages) ? body.messages : [];
    if (body.status === "empty" || !messages.length) {
      // The reload stopped this conversation's first answer (busy, nothing saved yet):
      // say so instead of showing nothing (U5 of the review of d1ebf4a).
      if (body.busy) showNotice(BUSY_RESTORE, "restore");
      else if (Number(stored(SESSION_TURNS_KEY)) > 0) showNotice("The earlier conversation of this tab is no longer stored (it may have expired), so this is a new conversation.", "restore");
      store(SESSION_TURNS_KEY, "0");
      return;
    }
    let restored = 0;
    let pending = null;
    for (const message of messages) {
      if (message.role === "user") {
        if (pending) restoreTurn(pending, "", []);
        pending = String(message.text || "");
        restored += 1;
      } else if (message.role === "assistant") {
        restoreTurn(pending === null ? "(question not stored)" : pending, String(message.text || ""), message.citations);
        if (pending === null) restored += 1;
        pending = null;
      }
    }
    if (pending !== null) restoreTurn(pending, "", []);
    store(SESSION_TURNS_KEY, String(restored));
    const memory = body.memory || {};
    const where = memory.backend === "firestore" ? "Firestore" : memory.backend === "memory" ? "in-process memory" : "conversation memory";
    const notes = [`Continued this tab's conversation: ${plural(restored, "earlier turn")} restored from ${where}.`];
    // A reload stops the answer that was running, and a stopped turn saves nothing
    // (review of 416dca7, finding 3).
    if (body.busy) notes.push(BUSY_RESTORE);
    // The store keeps the latest messages, and each text is cut at a length bound
    // (marked " [...]"): say which one cut something (finding 4).
    if (body.truncated) {
      // A cut text is exactly HISTORY_CUT_CHARS long with its " [...]" end; an answer
      // that merely ends that way is not one (U7 of the review of d1ebf4a).
      const lengthCut = messages.some((m) => {
        const text = String(m.text || "");
        return text.endsWith(" [...]") && Array.from(text).length >= HISTORY_CUT_CHARS;
      });
      const countCut = Number(body.stored_messages) > messages.length;
      if (countCut || !lengthCut) notes.push("Only the most recent messages are kept, so earlier ones are not shown.");
      if (lengthCut) notes.push('Very long messages are shortened; their ends are marked "[...]".');
    }
    showNotice(notes.join(" "), "restore");
  }

  function reset() {
    // The fresh ID is stored before anything else, so a reload after Reset restores the
    // new, empty session, never the old one (T-UI-07, G60).
    startNewSession();
    state.generation += 1;
    waitingQuery = null; // a question waiting on the tab check is cleared with the page
    if (state.streaming) state.streaming.controller.abort();
    state.streaming = null;
    setStreaming(false);
    state.turns = [];
    state.selected = null;
    for (const node of [...els.transcript.children]) if (node !== els.emptyState) node.remove();
    els.emptyState.hidden = false;
    renderTrace(null);
    renderCitations(null);
    showNotice("New conversation started. Earlier messages are not used.", "info");
    window.setTimeout(() => {
      if (els.notice.dataset.kind === "info") showNotice("");
    }, 4000);
    els.formError.textContent = "";
    els.query.value = "";
    updateCounter();
    els.query.focus();
  }

  function updateCounter() {
    const length = charCount(els.query.value.trim());
    els.counter.textContent = `${length.toLocaleString("en-US")} / ${MAX_QUERY_CHARS.toLocaleString("en-US")}`;
    els.counter.classList.toggle("over", length > MAX_QUERY_CHARS);
    if (els.formError.textContent && !validate(els.query.value)) els.formError.textContent = "";
  }

  // ------------------------------------------------------------------ health

  const HEALTH_NAMES = {
    configuration: "Configuration",
    frontend: "Chat page files",
    graph: "Agent graph",
    dependencies: "Dependency checks",
    providers: "LLM providers",
    vector_index: "Corpus vector index",
    metadata_db: "PEP metadata database",
    tavily_mcp: "Tavily MCP (live web search)",
    conversation_memory: "Conversation memory",
    usage_limits: "Usage limits",
  };

  // Every component gets a plain-language name; a key this page does not know yet is
  // spelled out as words, never shown raw (R28).
  function healthName(name) {
    if (HEALTH_NAMES[name]) return HEALTH_NAMES[name];
    const words = String(name).replace(/_/g, " ").trim();
    return words ? words[0].toUpperCase() + words.slice(1) : "Unnamed component";
  }

  // A degraded component says why: a failed warm-up check, and for the vector index
  // a missing query-embedding key or the last failed search (F15).
  function componentDetail(name, part) {
    const warmup = typeof part.warmup_check === "string" && part.warmup_check.startsWith("failed");
    return [baseDetail(name, part), warmup ? `warm-up check ${part.warmup_check}` : ""].filter(Boolean).join("; ");
  }

  function baseDetail(name, part) {
    if (name === "frontend") {
      if (part.missing && part.missing.length) return `missing: ${part.missing.join(", ")}`;
      return part.files ? `served: ${part.files.join(", ")}` : "";
    }
    if (name === "providers" && part.detail) {
      return Object.entries(part.detail)
        .map(([p, v]) => `${providerName(p)}: ${v.configured ? "configured" : "no key"}, circuit ${v.circuit}`)
        .join("; ");
    }
    if (name === "tavily_mcp") return part.detail || part.state || "";
    if (name === "vector_index") {
      const facts = [`index ${part.present ? "present" : "missing"}`, `opened: ${part.opened}`];
      if (part.query_embeddings_configured === false) facts.push("no query-embedding key");
      if (part.last_query_error) facts.push(`last search failed (${part.last_query_error})`);
      return `${facts.join(", ")}${part.detail ? ` (${part.detail})` : ""}`;
    }
    if (name === "usage_limits") return usageFacts(part);
    if (name === "conversation_memory") {
      // Backend and durability first, then the store's state and any note (D).
      const backend = { firestore: "Firestore", memory: "In-process memory" }[part.backend] || part.backend || "";
      const durable = part.durable === true ? "durable" : part.durable === false ? "not durable" : "";
      const facts = [];
      if (backend) facts.push(durable ? `${backend} (${durable})` : backend);
      const store = part.store || {};
      if (store.status === "degraded") facts.push(`store degraded${(store.failing || []).length ? `: ${store.failing.join(", ")} failing` : ""}`);
      else if (store.status === "not_used_yet") facts.push("store not used yet");
      else if (store.status) facts.push(`store ${store.status}`);
      if (part.backend === "memory" && part.sessions !== undefined) facts.push(`${plural(part.sessions, "conversation")} held${part.session_limit ? ` of ${part.session_limit}` : ""}`);
      // A note that starts with the backend's name, alone or with its durability as
      // M6's own details do ("In-process memory (not durable): ..."), does not repeat
      // it (finding 7).
      const note = String(part.note || part.detail || "");
      const labels = [durable ? `${backend} (${durable}):` : "", `${backend}:`].filter((l) => backend && l);
      const repeated = labels.find((l) => note.toLowerCase().startsWith(l.toLowerCase()));
      if (note) facts.push(repeated ? note.slice(repeated.length).trim() : note);
      return facts.join("; ");
    }
    return part.detail || "";
  }

  // The usage limits (G84, contract amended 2026-10-28): its status is ok or degraded
  // like every component, and its state says in words how close today's spend is to
  // the daily ceiling; then the spend, the per-client turn rate (0 disables either),
  // the reset time, the scope, and the turns refused per limit.
  const USAGE_STATES = {
    ok: "within the limits",
    near_limit: "near the daily spending limit",
    limit_reached: "daily spending limit reached: new questions are refused until it resets",
  };
  const REFUSALS = { rate_limited: "over the hourly turn limit", spend_limit_reached: "over the daily spending limit" };

  function usageFacts(part) {
    const facts = [];
    const state = Object.hasOwn(USAGE_STATES, part.state) ? USAGE_STATES[part.state] : plainWords(part.state, 40);
    if (state) facts.push(state);
    const number = (value) => (value !== null && value !== "" && Number.isFinite(Number(value)) ? Number(value) : null);
    // A limit that is off reads as no limit: M6 reports it as null, the settings as 0.
    const limit = (value) => (value === null ? 0 : number(value));
    const spent = number(part.spent_today_usd);
    const ceiling = limit(part.daily_spend_limit_usd);
    if (spent !== null) {
      facts.push(ceiling ? `USD ${spent.toFixed(2)} of USD ${ceiling.toFixed(2)} spent today` : `USD ${spent.toFixed(2)} spent today`);
    }
    if (ceiling === 0) facts.push("no daily spending limit");
    const rate = limit(part.turns_per_hour_per_client);
    if (rate) facts.push(`${plural(rate, "turn")} per hour per address`);
    else if (rate === 0) facts.push("no hourly turn limit");
    if (part.resets_at_utc) facts.push(`resets ${part.resets_at_utc}`);
    if (part.scope) facts.push(part.scope);
    if (part.refused && typeof part.refused === "object") {
      const refused = Object.entries(part.refused)
        .filter(([, count]) => number(count))
        .map(([code, count]) => `${number(count)} ${Object.hasOwn(REFUSALS, code) ? REFUSALS[code] : plainWords(code, 40)}`);
      facts.push(refused.length ? `turns refused: ${refused.join(", ")}` : "no turns refused");
    }
    if (part.detail) facts.push(part.detail);
    return facts.join("; ");
  }

  async function refreshHealth() {
    const slow = window.setTimeout(() => {
      els.healthBadge.textContent = "Waking the server...";
      els.healthBadge.dataset.state = "checking";
    }, 3000);
    try {
      const response = await fetch(HEALTH_URL, { cache: "no-store" });
      const body = await response.json();
      const components = body.components || {};
      const degraded = Object.entries(components).filter(([, part]) => part && part.status === "degraded");
      els.healthBadge.dataset.state = body.status === "ok" ? "ok" : "degraded";
      els.healthBadge.textContent =
        body.status === "ok"
          ? "Service OK"
          : `Degraded: ${degraded.map(([name]) => healthName(name)).join(", ") || "see details"}`;
      els.healthList.replaceChildren();
      for (const [name, part] of Object.entries(components)) {
        const item = el("li", `health-item health-${part.status}`);
        item.appendChild(el("span", "health-status", String(part.status || "").replace(/_/g, " ")));
        item.appendChild(el("strong", null, healthName(name)));
        const detail = componentDetail(name, part);
        if (detail) item.appendChild(el("span", "health-detail", ` - ${detail}`));
        els.healthList.appendChild(item);
      }
      els.healthRaw.textContent = JSON.stringify(body, null, 2);
    } catch (error) {
      els.healthBadge.dataset.state = "down";
      els.healthBadge.textContent = "Server unreachable";
      els.healthRaw.textContent = String(error && error.message);
    } finally {
      window.clearTimeout(slow);
    }
  }

  // ------------------------------------------------------------------ wiring

  els.form.addEventListener("submit", (event) => {
    event.preventDefault();
    send(els.query.value);
  });
  els.query.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!els.send.disabled) send(els.query.value);
    }
  });
  els.query.addEventListener("input", updateCounter);
  els.stop.addEventListener("click", stop);
  els.reset.addEventListener("click", reset);
  els.traceFilter.addEventListener("change", applyFilter);
  els.healthRefresh.addEventListener("click", refreshHealth);
  els.healthBadge.addEventListener("click", () => {
    const open = els.healthPanel.hidden;
    els.healthPanel.hidden = !open;
    els.healthBadge.setAttribute("aria-expanded", String(open));
  });
  for (const button of document.querySelectorAll(".example")) {
    button.addEventListener("click", () => {
      els.query.value = button.textContent;
      updateCounter();
      els.query.focus();
    });
  }

  // Two open tabs never share a session: a duplicated tab copies sessionStorage, so on
  // load the page asks the other tabs (BroadcastChannel) whether its saved session is
  // open there, and starts a new one if a tab answers (review of 416dca7, finding 5).
  const TAB_ID = newSessionId();
  let checking = null; // the saved session this tab is still asking about
  let giveUp = null; // ends this tab's own check as "open elsewhere" (U2)
  let tabs = null;
  try {
    tabs = typeof BroadcastChannel === "function" ? new BroadcastChannel("a2.sessions") : null;
  } catch (_) {
    tabs = null;
  }
  if (tabs) {
    tabs.addEventListener("message", (event) => {
      const message = event.data || {};
      if (message.type !== "who" || message.tab === TAB_ID || message.session !== state.sessionId) return;
      // Two tabs asking about one session at once (a browser restoring its tabs): the
      // lower tab ID keeps it. Whichever tab hears the other's question settles it, so
      // exactly one tab starts a new session (U2 of the review of d1ebf4a).
      if (checking === message.session && String(message.tab) < TAB_ID) {
        if (giveUp) giveUp();
        return;
      }
      tabs.postMessage({ type: "mine", session: message.session, tab: TAB_ID });
    });
  }

  function sessionOpenElsewhere(id) {
    return new Promise((resolve) => {
      if (!tabs) return resolve(false);
      const answer = (event) => {
        const message = event.data || {};
        if (message.type === "mine" && message.session === id && message.tab !== TAB_ID) done(true);
      };
      const done = (found) => {
        window.clearTimeout(timer);
        tabs.removeEventListener("message", answer);
        checking = null;
        giveUp = null;
        resolve(found);
      };
      checking = id;
      giveUp = () => done(true);
      const timer = window.setTimeout(() => done(false), SESSION_CHECK_MS);
      tabs.addEventListener("message", answer);
      tabs.postMessage({ type: "who", session: id, tab: TAB_ID });
    });
  }

  // Until the saved session is settled, a question waits and goes out right after, so
  // it never lands in another tab's conversation (U3).
  let sessionReady = false;
  let waitingQuery = null;

  function sessionSettled() {
    sessionReady = true;
    const query = waitingQuery;
    waitingQuery = null;
    if (query !== null) send(query);
  }

  async function startSession() {
    const savedSession = stored(SESSION_KEY);
    if (!savedSession) {
      startNewSession();
      sessionSettled();
      return;
    }
    // A reload stops the answer that was running; one asked right away retries a busy
    // reply briefly, as after Stop (finding 2).
    state.stoppedAt = performance.now();
    useSession(savedSession);
    const generation = state.generation;
    const elsewhere = await sessionOpenElsewhere(savedSession);
    // Reset during the check wins: it already started a new session, so nothing of the
    // saved one is restored into it (U1 of the review of d1ebf4a).
    if (state.generation !== generation) {
      sessionSettled();
      return;
    }
    if (elsewhere) {
      startNewSession();
      // Its own kind, so a question that waited for the check does not clear it (U3).
      showNotice("This tab is a copy of another open tab, so it starts its own conversation; the other tab keeps the earlier one.", "copy");
    } else {
      restoreSession(savedSession, generation);
    }
    sessionSettled();
  }

  startSession();
  updateCounter();
  refreshHealth();
})();
