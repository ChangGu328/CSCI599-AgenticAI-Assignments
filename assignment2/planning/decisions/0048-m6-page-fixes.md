# ADR 0048: M6 Page Fixes for the Final M5 Review (R13-R16, R25, R26, R28, R29)

- Captured at (UTC): 2026-10-27T21:59:31.241642+00:00
- Status: agent decisions inside the owner-approved scope. The owner split these
  page fixes into this session
  ([prompt record](../prompts/2026-10-27T214533Z-m6-split-page-fixes-session.md));
  the owner's 21:22:46Z M6 decision and ADR 0040 (both on the a2-m6 branch) put the
  findings in M6. Nothing here changes a file outside `static/`, the page tests, the
  labeled UI doubles harness, or the page paragraphs of
  `docs/sections/api-and-frontend.md`.
- Relevant milestone: M6. Requirements UI-02, UI-03, UI-04, UI-06, UI-08, UI-09 (as
  ADR 0040 lists them); checks T-UI-02, T-UI-03, T-UI-04, T-UI-07.
- Branch: `a2/m6-ui-fixes`, from `d528e58`.
- Inputs: the carried findings R13, R14, R15, R16, R25, R26, R28, R29 (the final M5
  review of `fe48b81`), the reviewers' render probes, and the page at `d528e58`.

## Context

The final M5 review confirmed eight page findings. R13 and R14 are regressions from
the ADR 0039 renderer fixes; the others are wrong or contradictory wording a grader
can see after Stop, a dropped connection, a graph failure, or in the health panel.
The last two fix rounds each brought new regressions, so every fix here has a test
that fails on the `d528e58` page, a rerun of the reviewers' probe, and a linear-time
check.

## Decisions

1. **R13, bold closer.** The closing `**` of a bold and the closing `***` of a bold
   italic must not follow whitespace (`(?<!\s)`), as CommonMark's right-flanking rule
   requires. The review suggested it for the bold only; the bold italic gets the same
   rule so the two stay consistent. A bare `**kwargs` can then no longer close a bold
   that a later `**` opened. Known edge (the reviewers' `regress2_probe`, "bold with
   space before closer"): `**bold ** and ** not bold**` now stays text; CommonMark
   bolds the wider span `bold ** and ** not bold`, which the bounded pattern (no `**`
   inside a bold) cannot express, and `d528e58` bolded `bold ` with its space.
2. **R14, link URLs.** A Markdown link's URL gets its own class with the same
   balanced-parenthesis group and the same `{1,2048}` bound: any character except
   whitespace and parentheses, where a `[` may not start a citation marker
   (`(?:[^\s()\[]|\[(?![SW]\d{1,4}\]))`). It allows quotes, apostrophes, angle
   brackets, and square brackets: the review's suggested class kept brackets out, but
   the finding lists them, they worked at `1e604de`, and CommonMark allows them. A
   citation marker inside the parentheses (`[PEP 8](https://.../[S1])`) is never
   taken into the address: the first version of this fix did that (found by the
   reviewers' `regress2_probe` rerun, "marker in link url"), which hid the `[S1]`
   chip; CommonMark would also take it, but a marker's citation matters more here, so
   such a line renders as it did at `d528e58`. A bare URL keeps the narrower class, so
   `[S1]` and closing quotes still end it. The bound stays (coordinator's
   instruction); a URL that the bound cuts short is shown as text instead of as a link
   to a shortened address, which was the wrong-page symptom of the over-length case.
   `safeUrl` still filters every `href`.
3. **R15, fence after a sub-list.** Before an indented fence attaches to the last
   open item, sub-lists whose marker indent is not left of the fence are closed (the
   outermost list is never closed this way), as the review suggested. The D7 case
   (fence deeper than the sub-list marker) is unchanged.
4. **R16, wake notice during Stop retries.** The page marks the first byte when the
   first response arrives, whatever its status. A 409 shows the server is awake, so
   the cold-start notice is not shown during the Stop-then-409 retries. This is the
   review's first option; suppressing the notice only while the retry loop runs would
   leave the notice's meaning ("no reply yet") inconsistent. A slow first byte with no
   reply still shows the notice after 4 s (a control test keeps it).
5. **R25, citations after Stop or failure.** The empty-panel text depends on the
   turn's end: while streaming, sources "appear here when it finishes"; after `done`,
   "This answer cites no sources." (or, for a `done` with error status, "The turn
   ended with an error, so no sources were sent."); after Stop, "This answer was
   stopped before its sources were sent."; after any other failure, "This answer did
   not finish, so its sources were not sent." The review's optional suggestion is
   taken too: in a finished turn, a marker chip with no matching citation is disabled,
   styled as inert, and its tooltip says no source was sent.
6. **R26, routing box after a graph failure.** The page counts hops (the largest
   `agent_route.hop`) and routed LLM calls (`llm_route` events) from the turn's trace
   events. On a normal turn these equal the server's `hops` and `llm_calls_routed`,
   because every `llm_route` event has a matching state entry and SSE frames are
   never dropped (an unbounded queue). After a failure inside the supervisor step,
   they agree with the hops and calls the box lists. The meta line shows the larger of
   each trace count and the server's summary count, so it never reports fewer than
   the server either: a trace frame the server could not encode is replaced by a
   `frame_failed` error frame, which leaves a completed turn's trace one event short
   (revision after the a2-m6 hand-off comparison, whose control case exposed it; the
   first version used the trace counts alone). An agent (or the finish step)
   that the supervisor routed to but that never started (no `node_start` for it
   followed) is shown as "routed to ... (did not start)" once the turn has ended. No
   server change is needed, so none is proposed. The trace row for `turn_end` keeps
   the server's numbers, which match its raw JSON, and on an error status adds that
   they cover only the steps saved before the failure.
7. **R28, health names.** `frontend` is "Chat page files" (its detail lists the files
   served or missing), the `dependencies` fallback is "Dependency checks", and any key
   the page does not know is spelled out in words ("future_part" becomes "Future
   part"), in the list and in the degraded badge.
8. **R29, memory wording.** The routing box's memory line uses the trace row's
   meaning for the after-turn read-back: "memory now holds N messages", "nothing new
   held after this turn", "memory could not be read after the turn (<error kind>)",
   or "this turn is not saved". It no longer says "saved".

## Alternatives considered

- **R26 on the server** (`src/graph/runner.py` computes the summary from the tracer
  on the error path, as the review suggested): rejected. It is outside `static/`, the
  page already has every event, and the page must be consistent with the box it draws
  whatever the server reports.
- **R14 with the review's bracket-free class**: rejected for the reasons in decision
  2; the linear-time probes cover bracket inputs.
- **R14 with a larger bound**: not taken; the coordinator asked to keep 2,048.

## Coordination risk (for the a2-m6 merge)

ADR 0040 proposes (P1, awaiting the coordinator) that `state_save` becomes a write
report with statuses `ok`, `failed`, and `skipped`. The page's memory wording here
(the "Memory save" trace row and the routing memory line) follows the `d528e58`
contract, where `state_save` is a read-back of what memory holds. If P1 lands, both
must be reworded in the merge: an unknown status shows as "after the turn:
<status>", which is honest but not plain language, and "memory now holds N" would be
wrong if `messages` stops being the held total.

## Consequences

- Tests: `tests/app/test_page_render.py` (R13, R14, R15) and the new
  `tests/app/test_page_flow.py`, which runs the whole page in Node with a DOM shim, a
  virtual clock, and labeled chat frames, driven only through the page's own buttons
  (R16, R25, R26, R28, R29). Each new test except the R16 control fails on the
  `d528e58` page.
- The labeled UI doubles harness gains `--slow-stop-seconds` (R16 in a browser) and a
  "simulate m6 markdown" answer (R13, R14, R15 in a browser).
- Not changed (pre-existing on both `1e604de` and `fe48b81`, outside these findings):
  a Markdown link with a title (`[t](url "title")`) still renders as text plus a bare
  link, and a bare URL still stops at an apostrophe. Both are listed as follow-ups in
  the completion note.
