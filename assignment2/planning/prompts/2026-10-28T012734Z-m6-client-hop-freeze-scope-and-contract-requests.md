# Coordinator: Rightmost Client Hop, Freeze Scope for src/eval, and Contract Requests

- Captured at (UTC): 2026-10-28T01:27:34Z
- Source: four messages from the coordinating Claude Code session, received by this
  M6 session between about 01:15Z and 01:27Z. One repeats the 23:44Z and 23:47Z
  relays that had not arrived; those are already captured in
  `2026-10-28T001528Z-m6-rubric-audit-pre-freeze-items.md` and acted on. Two answer
  this session's stated risks; one carries requests from session a2-m6-ui.
- Capture mode: the coordinator's English text, paraphrased below.
- Relevant milestone: M6, before the freeze (ADR 0044).
- Authority: coordinator decisions under the owner's standing delegation.

## Loop guard and the AGENTS.md sentence

The G1/G68 change does not wait for the AGENTS.md loop-guard sentence. That sentence
is a separate wording question about "no hidden call budget"; this session keeps
asking the owner directly.

## G84 client address (changes the implementation, not the page-facing contract)

- Do not key the per-client limit on the first `X-Forwarded-For` hop: the client
  controls it and could get a fresh limit on every request. Google's front end
  appends the address it saw at the right-hand end.
- With `K_SERVICE` set, default to the rightmost hop. Make the hop a documented
  setting, for example `RATE_LIMIT_CLIENT_HOP=rightmost`, with an integer allowed for
  a later load balancer. Add a test with a spoofed multi-hop header.
- In M8, a live probe sends a spoofed `X-Forwarded-For` and checks that the limit
  follows the real address, recording the header's shape only, never addresses.
- Record this in ADR 0044.

## G84 per-instance counters

Fine for now, made explicit: `/health` says `scope: "this instance"`; document that
the effective daily ceiling is max-instances times `DAILY_SPEND_LIMIT_USD`; propose
an M8 default, for example a per-instance value equal to the owner's chosen daily
total divided by max-instances. M8 confirms it with the owner. No shared Firestore
counter in M6.

## Requests from a2-m6-ui (item H, G70), through the coordinator

Write a short contract note in the side-session notes folder and send its name and
SHA-256:
1. The citation for user-provided (pasted) text: its `source_kind`, its marker
   letter (the page turns only `[S#]` and `[W#]` into chips; a new letter such as
   `[U#]` would need the citation checker, the stream filter, and `check_markers` to
   accept it, with tests; reusing a letter would mislabel the source), and its fields
   (title, a bounded and redacted excerpt, and what replaces `url` and `chunk_id`).
2. The `mcp_tool_call` event for `tavily_extract`: the sanitized argument shape, what
   `result_count` counts, and the status and error kinds for a URL that cannot be
   extracted; and whether a page the Summary Agent extracts gives a `[W#]` citation
   with `source_kind` "web" and `tool` "tavily_extract".
3. Say when the Summary-URL routing (the supervisor rule) works over doubles; a2-m6-ui
   then adds the page example, and run 2 verifies it live.

## Freeze scope and another session's imports

- The freeze includes the held-out evaluator `src/eval/heldout.py`, `mcp_faults.py`
  (run 3 uses it), and every production source, prompt, router rule, and dependency
  file. Session a2-m9 rewrites `src/eval/ragas_eval.py` and adds `render.py`,
  `report.py`, and similar files on `a2/m9-evaluation`: exclude those by name from
  the freeze and do not edit them. They are not on the production import path, and
  `heldout.py` does not import them. a2-m9 will not edit `heldout.py` or
  `mcp_faults.py`.
- a2-m9's runner imports `src.graph.live_check.run_one` and `_turn_record`: keep both
  names and signatures stable, or tell the coordinator if they change.
- The G84 health amendment (`status` ok/degraded plus `state`) is relayed to
  a2-m6-ui, as are both contracts (SHA-256 fb4344c3...).
