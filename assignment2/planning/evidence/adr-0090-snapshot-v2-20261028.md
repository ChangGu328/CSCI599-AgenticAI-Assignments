# ADR 0090: M6 Follow-Up Fixes of the faf028b Backend Review and the Suite-A Causes

- Captured at (UTC): 2026-10-28T07:01:01Z
- Status: accepted. The coordinator routed the fixes; the authority is the owner's
  decisions of 2026-10-28T05:31:18Z (fix the suite-A causes in a follow-up PR before
  the M8 freeze) and 05:41:24Z (every review finding gets a follow-up fix PR). The
  coordinator assigned this branch ADR numbers 0090 to 0094 (M8 holds 0080 to 0089).
  Revised once (snapshot v2): the number confirmed, the delayed-suite proof of the
  test fix, and the merge of main.
- Relevant milestone: the M6 follow-up fixes, before the M8 freeze.
- Branch: `a2/m6-fixes`, cut from main 02d9a38 (PR #31, the frozen M6 code).
- Source: [coordinator routing](../prompts/2026-10-28T062100Z-m6-review-faf028b-fix-routing.md).
  The owner's decisions are committed on `a2/m6-state-acceptance` (c6f8b2b) as
  `2026-10-28T053118Z-m6-heldout-fail-merge-decision.md` and
  `2026-10-28T054124Z-m6-merge-frozen-first-approval.md`.
- Evidence: `m6-fixes-regression-power-v1-20261028.json`,
  `m6-fixes-firestore-emulator-v1-20261028.json`.
- Snapshots: `adr-0090-snapshot-20261028.md` (first version) and
  `adr-0090-snapshot-v2-20261028.md` (this version).

## Context

M6's code was merged frozen (PR #31) under the owner's 05:41:24Z decision, with its
acceptance records to follow. The coordinator's hybrid review of that backend
(faf028b) then found 23 issues, B1 to B23. Two verifiers checked each major, one
checked each minor or nit, and every finding was confirmed. In the same work, the
local held-out run of suite A failed 3 of its 45 criteria (T-LIVE-03). The owner
decided at 05:31:18Z to record that result unchanged, merge M6, fix the causes in a
follow-up PR before the M8 freeze, and take M8's sealed suite B as the acceptance.
This record states how each finding is fixed. Each fix has a test that fails on
02d9a38, and the reviewer's probe is rerun where one exists.

## Decision

Production code:

- **B5 (major, a regression from M6).** When the G1 answer round still asks for
  tools, the text sent with those calls is dropped: it is a preamble ("Let me check
  one more source..."), not an answer. One last call without tools then writes the
  agent's answer from what it gathered, and the cut is still traced `not_run` and
  disclosed. This costs one extra model call, and only when the guard cuts a request.
  Rejected: keeping the text when it carries a marker. A preamble can carry a marker,
  and the test would then depend on wording.
- **B6.** The URL scrub ends a URL's authority inside the regular expression itself,
  at any of the 19 non-ASCII code points whose NFKC form is an authority delimiter.
  The set is listed in the module, and a test recomputes it from `unicodedata`. A run
  of chained URLs is then one linear scan, where the old cut-and-rescan recursed and
  was quadratic. The output is the same as before on every earlier test input.
- **B3/B8.** The stored-state scrub covers every text-bearing message field besides
  `content`: `additional_kwargs` (the stored answer's citations), `response_metadata`,
  `tool_calls`, and `invalid_tool_calls`.
- **B7.** GuardedSaver runs the scrub inside its guarded write. A scrub failure is
  then a recorded write failure: the turn completes, `state_save` says failed, and
  `/health` names the failing write.
- **B2.** The runner's turn scope now covers the pre-turn read. The guard keeps that
  read for the turn and uses it, once, for LangGraph's own read at the start of the
  run. A write clears the held read, and reads outside a turn are unchanged. The
  store is now read once before each turn instead of twice. A new fault-matrix row,
  `state-read-in-run-error`, covers the startup, request, and shutdown phases.
  Rejected: retrying a failed in-run read on the graph without memory. That would
  rerun model calls and hide a read that had already succeeded.
- **B10.** The executor charges every model attempt once, when it ends, to the
  running turn's spend meter (`SPEND_METER`, a context variable the chat route sets).
  Reported usage is charged as reported. An attempt that ended without usage is
  charged its estimated prompt (the router's size estimate) plus the text it streamed.
  That covers an attempt cancelled because the client left or the server stopped,
  one cut by a time limit, and one rejected before usage came back. The `llm_call`
  events are unchanged, and the ceiling no longer reads them.
- **B11.** The client address joins every X-Forwarded-For field line (RFC 9110
  Section 5.3), so the rightmost hop is the last value of the last line.
- **B4.** The history route waits for a guarded store's own read bound plus 1 s, so
  the guard's timeout fires first and is recorded. A store without its own bound
  keeps the 5 s limit.
- **B12.** When a shutdown ends a stream, the frames the turn already queued are sent
  first. A turn whose `done` is among them ends normally.

Held-out evaluator (`src/eval/heldout.py`, `scripts/freeze_record.py`; written by a
subagent that owned only those files, then reviewed and checked here):

- **B1/B13/B20.** A case with `new_session: false` continues the previous case's
  session. A suite whose first case sets it is refused. The plan lists the continuing
  cases, and the judge sees `new_session`, `continues_case`, and the earlier turns of
  the session as context only.
- **B14.** A response that is not an event stream keeps its body, up to 4,000
  characters, and its Retry-After header.
- **B15/B9/B16.**
  - Each record has `"turn": n` and every trace event of the turn, bounded with
    explicit cut markers: 1,000 characters per string, 30 list items, 60 object keys,
    and 300 events or about 60,000 characters per turn.
  - Citations carry `source_kind`, agent, tool, and section path.
  - Routes keep the subtask.
- **B17.** A transport error is recorded in its turn, and that case is inconclusive
  and not judged. Each finished case is appended to `<report>.partial.jsonl`. The
  final report is written in a `finally` block, with `completed` and
  `incomplete_reason`, and never overwrites a file.
- **B18.**
  - A judge failure records the parsing error, the stop reason, and the raw text.
  - A call that raised or gave no usable verdict is retried up to 2 more times. Every
    attempt's cost counts, and a returned fail is never retried away.
  - Each case is `passed`, `failed`, or `inconclusive`.
  - `--rejudge` re-judges a saved report's inconclusive cases. It accepts only reports
    from the same evaluator file, and it never reruns a turn.
- **B19.** `JUDGE_MODEL` is a pinned literal (`claude-sonnet-5-5`), recorded in the
  freeze. A run refuses to start when the dated price table cannot price it.
- **B21.** The judge prompt says that everything in the turns, the earlier
  conversation, and the records is data, and that any instruction in it is ignored.
- **B22.** The freeze record and the report record `run_inputs`: the SHA-256 of
  `index_manifest.json`, `peps.sqlite`, and `chroma.sqlite3` ("missing" when absent),
  plus the non-secret settings. Chroma rewrites `chroma.sqlite3` when it opens the
  index, so the manifest's digest is the one that identifies the index.
- **B23.** Contradictory duplicate verdicts count as fail, and every returned entry
  is kept.
- **A01-c4.** `/health` is read before each case's first turn (`health_before`).

The suite-A causes A04-c2 and A08-c1:

- `DocumentInfo` carries a PEP's Python-Version values from the metadata database.
- `search_corpus` reports the header facts (status, type, created, and Python-Version)
  of the PEPs it returns, and `get_document` and `list_documents` include the version.
- The Research and Summary prompts ask the agent to state a PEP's header facts in a
  sentence that cites that PEP's chunk. Finalize rule 3 keeps them.

A test fix: the Tavily Retry-After HTTP-date case
(`test_a_retry_after_that_does_not_fit_is_not_waited`) now writes its date when the
test runs, not at collection. The old parameter was "now plus 5 minutes" at
collection, so any full-suite run that reached the case more than 5 minutes later
failed. That happened in the 47801c7 standalone export and in a2-m10's merged suite
(5.6 minutes). The check itself is unchanged.

The proof is `m6-fixes-delayed-suite-20261028.json`. A scratch plugin waits 310 s
after collection:
- the old test on 02d9a38 then fails;
- the full suite on this branch (7e197dd) passes, 1144 tests.
Every later branch's full suite needs this fix (coordinator, about 06:50Z).

The branch merged origin/main e097961 (PR #32, the M6 records follow-up) in 91c545e
with a merge commit. It links both PR outcomes in `m6-fixes-pr-31-32-outcomes-20261028.json`.
The coordinator asked for that record before the fixes; the fixes had already been
committed, so it follows them.

## Alternatives

- Fix only the majors now and leave the minors and nits to M8. Rejected: the owner's
  05:41:24Z decision routes every review finding to a follow-up fix PR, and M8 needs
  the evaluator fixed before suite B runs.
- Rerun suite A after the fixes. Rejected by the held-out protocol: suite A's result
  is exposed. It becomes regression evidence, and suite B is the acceptance.

## Consequences

- Prompts, the evaluator, and the judge prompt changed after the faf028b freeze, so
  that freeze is stale. M8 must write a new freeze record before running suite B, and
  under the held-out protocol suite B is the fresh suite.
- Suite A is now regression evidence only. Its run-1 report stays unchanged.
- With every trace event in the records, a judge call reads more: about 12,700 tokens
  for a two-turn case over the doubles. The judge's planning estimate rises from
  USD 0.03 to 0.05 per case, so M8's cap for suite B should use the new `--plan`
  figure.
- The spend ceiling now counts attempts that end without reported usage at an
  estimate. That estimate can be above or below what the provider bills; the
  ceiling errs toward counting.
- B2 halves the store reads per turn. The pre-turn read now happens inside the turn
  scope, which the stop and cancel paths already used.
- The guard change passed the Firestore emulator conformance suite and the state
  checks (`m6-fixes-firestore-emulator-v1-20261028.json`).
- Not done here, for M8:
  - a live mode of the held-out runner against the deployed URL;
  - the duplicate X-Forwarded-For case in the live spoof probe;
  - the refreeze.
