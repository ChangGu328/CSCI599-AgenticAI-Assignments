# ADR 0031: A Linear Marker Regex and the PR #29 Delta-Audit Fixes

- Captured at (UTC): 2026-10-27T06:39:20.370410+00:00
- Status: accepted by explicit owner decision ("Fix, offline checks only"),
  relayed by the coordinating session. The designs below are this session's,
  within that decision.
- Relevant milestone: M4. Requirements RAG-04, RAG-10, REL-03, MCP-07, ORCH-05,
  SEC-03; checks T-RAG-08, T-ORCH-05, T-MCP-04 (M4 part).
- Source: [owner decision](../prompts/2026-10-27T063920Z-m4-redos-fix-offline-only.md).
- Supersedes, in part:
  - [ADR 0029](0029-m4-audit-fixes-t-mcp-04-split-and-replacement-live-run.md)
    decision 3, for the rule on a group left open at the end and the hold rules.
  - [ADR 0030](0030-m4-bounded-tavily-429-retry.md), for how a 429 is detected,
    the wait cap (now applied at run time, with no settings validator), and the
    state check after the wait.
- Partly superseded by
  [ADR 0032](0032-m4-post-only-429-recovery-and-full-rerun.md):
  - decision 1 (the owner now chose a full live rerun);
  - decision 3 (a dangling separator or letter at the end, ASCII-only marker
    characters, open tails found before closed groups are removed, an
    incremental hold check);
  - decision 4 (only a POST answered with 429 fills in a lost status).

## Context

The coordinator's delta audit of PR #29 (head `35ad7fa`) found catastrophic
backtracking in the marker-group regular expression (B1). The time doubles with
each bare number in an unclosed group: `strip_markers("Compare [S1, 2, ..., 20
please")` takes about 0.3 s, 22 numbers take about 1.2 s, and 40 take hours. It
is reachable from the finalize stream, from `check_markers`, and from
`history_text`. That last path runs on every earlier user message, so one short
user message can hang every later turn of a conversation, with no model
involved. The work is CPU-bound on the event loop, so no deadline stops it. The
audit also found smaller defects (L1 to L3, M1, Tavily items, a worker-guard
gap) and record errors.

## Decision 1: fix it offline, with no live rerun (owner)

Fix everything on `a2/m4-supervisor-agents` and run every offline check and the
exact-head set on the new head. There is no live run and no spend. The
addendum record explains why the live evidence at `ed6bc15` stays valid.

## Decision 2: linear marker patterns (agent design)

- A group item is `(?:[SW]\s*)?\d+`. It can no longer start with whitespace, so
  each run of whitespace between items has one parse.
- The spaced-group pattern starts only at the beginning of a run of spaces or
  tabs (`(?<![ \t])[ \t]*+`). It no longer rescans the same run from each of its
  characters.
- The token pattern inside a group starts at a separator, a source letter, or a
  digit, never at whitespace.
- A committed differential test shows that the old and new patterns find the
  same spans and tokens on bounded generated inputs. Time-bound tests cover
  unclosed and broken groups of 40 to 2,000 items on all three paths, including
  `[S1, 1, 1, ...`.
- `src/rag/citations.py` (M2) has the same shape. It is not changed in this PR;
  it is an M6 input (T-REL-03, T-SEC-05).

## Decision 3: the stream and end-of-answer rules (agent design)

- **End of answer (L1).** A tail still open at the end of the answer is checked
  as a marker group only if it matches the group grammar exactly, with the
  closing bracket omitted, under an anchored match. For example, `[W2`,
  `[S1, S9`, and `[S1-S3` qualify. Any other tail stays plain text, so no word is
  dropped and no marker is invented. `check_markers` and the stream filter use
  the same rule.
- **Whitespace (L2).** The stream filter holds trailing whitespace until more text
  is released, and drops it at the end of the stream. It never streams
  whitespace before the first text. The streamed answer therefore equals the
  stored answer, also when an invalid marker at the very end is removed.
- **Long prefixes (L3).** A prefix of a marker group (`[`, `[ `, `[S`, `[S `, with
  any amount of whitespace) is held however long it is. The 48-character limit
  applies only to other text after `[` that cannot yet be ruled out.

## Decision 4: other fixes (agent design)

- **Malformed tool calls (M1).** A tool call whose arguments are not valid JSON
  (`invalid_tool_calls`) is a call that is not run. It gets a `not_run` event,
  an agent error (`tool_not_run`, "invalid arguments: not valid JSON."), and a
  Notes line. The round counts as a tool round.
- **Tavily 429 detection.** The MCP client can lose the HTTP status of a
  failed request, for example a 429 on `notifications/initialized`, which then
  surfaces only as `ClosedResourceError`. The client therefore adds an httpx
  response hook that records, for the current attempt, each response's status
  and Retry-After value, and nothing else (no URL or headers). A failed attempt
  that received a 429 is classified as a 429 and retried under ADR 0030.
  Discovery uses the same classification and is still not retried.
- **State after the wait.** If the breaker opened or an auth failure marked
  Tavily unavailable while a retry was waiting, the call returns `unavailable`
  without another request and without counting another failure.
- **Robust parsing.**
  - A Retry-After value too large for a float counts as infinite, so there is
    no retry; NaN is ignored.
  - A status that is not an integer from 100 to 599 is not an HTTP status.
  - Any error while reading a tool result makes the call a `tool_error` ("The
    Tavily result could not be read."); `call()` never raises.
- **Wait cap at run time.** The settings validator from ADR 0030 is removed,
  because it rejected configurations that were valid before. The client caps the
  wait at run time at the call timeout minus the 2 seconds a retry needs, and
  the retry still runs only if it fits.
- **Worker guard.** A worker builds its state update before it emits `node_end`.
  If assembling the result fails, the update is a `failed` result that keeps
  every error the agent already recorded, and `node_end` is emitted once.

## Decision 5: records (agent design within the owner's decision)

- A dated addendum record, with an event, carries the record corrections (a) to
  (h) from the audit. No hashed file is edited.
- `evaluation/m4/README.md` lists every v3 outcome.
- ADRs 0026, 0028, and 0029 gain "partly superseded by" back-references, with
  snapshots and an event.
- M6 inputs: the M2 `citations.py` defect; persistent Tavily 429s and transport
  drops in the fault matrix beyond the full-graph tests added here.

## Alternatives considered

- **Bound the input length instead of fixing the pattern.** A short message is
  enough to hang the history path, so a length cap does not remove the defect.
- **Atomic groups for the old pattern.** They would also be linear, but the item
  change states the grammar's intent directly, and its equivalence is tested.
- **Rerun the live suite.** The owner chose offline checks only; the addendum
  shows from the `ed6bc15` report that the changed paths did not fire.
  (Corrected by ADR 0032 and `m4-completion-correction-20261027.json`: the
  report shows that for B1, together with the equivalence test, but not for L1
  or M1. The owner then chose a full rerun.)

## Consequences

- More production code changes in M4: `src/agents/sources.py`,
  `src/agents/agent.py`, `src/mcp/tavily.py`, `src/graph/workers.py`, and
  `src/config.py` (the validator is removed).
- The push that updates PR #29 needs the owner's approval for that push.
- The M5 work unit records the PR outcome and the owner's approvals.
