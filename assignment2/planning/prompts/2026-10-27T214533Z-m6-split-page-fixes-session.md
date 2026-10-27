# Owner Decision: Split the M5 Page Fixes into a Parallel M6 Session

- Captured at (UTC): 2026-10-27T21:45:33.868760+00:00
- Source: project owner, answering the coordinating Claude Code session at
  2026-10-27T21:37:53Z (time as reported by the coordinator), relayed to this session
  in the coordinator's task brief. This session did not see the original exchange.
- Capture mode: the coordinator's English translation of the selected option. The
  Chinese original is not copied into the repository. The "Coordinator's
  instructions" and "Effect" sections paraphrase the coordinator's brief.
- Relevant milestone: M6 (the page part of ADR 0040 Section 1). Findings R13, R14,
  R15, R16, R25, R26, R28, and R29 of the final M5 review; requirements UI-02, UI-03,
  UI-04, UI-06, UI-08, UI-09 (as listed by ADR 0040); checks T-UI-02, T-UI-03,
  T-UI-04, T-UI-07.
- Authority: explicit owner decision.
- Working branch: `a2/m6-ui-fixes`, cut from origin/main
  `d528e580a025375361fb88a87ec05608037ddb22` with no upstream.

## Decision (coordinator's translation of the selected option)

"Split out the M5 page fixes. Another session fixes R13-R16, R25, R26, R28 and R29,
changing only `static/` and the page tests. When done, the fixes are merged into the
M6 branch and tested together with M6."

Context only: in the same answer the owner also chose to prepare M7's container early
in a separate session, to do the D8 Cloud Run SSE pre-check and GCP preparation now,
to pre-author and seal the held-out suites, and to have the coordinator run a
read-only rubric gap audit. The sessions that own those items record them; this
record does not.

## Earlier decisions this one builds on (cited, not edited here)

- The owner's M6 decision of 2026-10-27T21:22:46Z, as recorded on the a2-m6 branch
  `a2/m6-state-acceptance` (ADR 0040 cites it as
  `planning/prompts/2026-10-27T212524Z-start-m6.md`). Coordinator's translation: "I
  approve changing M6's scope. You may resolve the M5 leftover issues just now while
  completing M6. After the M5 leftover issues are fixed, run the tests together with
  M6."
- ADR 0040 on the same branch
  (`planning/decisions/0040-m6-plan-change-and-carried-dispositions.md`), Section 1
  (M6 takes the page findings) and Section 4 (R13, R14, R15, R16, R25, R26, R28,
  R29: "Fixed in M6 (Section 1), with regression tests and the reviewers' render
  probes"). The `/index.html` route (R27) stays with the a2-m6 session.

## Coordinator's instructions for this session (paraphrase)

- Files owned here: `static/app.js`, `static/index.html`, `static/styles.css`;
  `tests/app/test_page_render.py` and new page tests; the labeled UI doubles harness
  (`tests/app/serve_ui_doubles.py` and its doubles) if a check needs new trigger
  cases; the page-behavior paragraphs of `docs/sections/api-and-frontend.md`.
- Not edited here (the a2-m6 session owns them): `planning/STATUS.md`,
  `planning/milestones.json`, `planning/MILESTONES.md`, `planning/TEST_PLAN.md`,
  `planning/REQUIREMENTS.md`, `README.md`, and ADR 0040. ADR numbers 0048 and 0049
  are available to this session.
- Clean-room inputs: the handout, the `assignment2/` tree at `d528e58`, official
  documentation or installed source of the pinned versions, the carried-findings
  list, ADR 0040, and the reviewers' render probes with their review output.
- R26: compute hops and routed calls from the trace's `agent_route` and `llm_route`
  events and say "routed to" when no `node_start` followed; a change outside
  `static/` must be proposed to the coordinator first.
- Regression discipline: for every item, a test that fails on the `d528e58` code, a
  rerun of the matching reviewer probe, linear rendering (ReDoS and fuzz probes rerun,
  worst case at 100k characters in the earlier range of about 19 ms), and the
  regression power recorded.
- Verification: the full pytest suite, unittest, ruff, ruff format, mypy,
  `workflow.py check`, and a built-in-browser recheck over the labeled doubles of
  every changed behavior, recorded as evidence.
- No paid calls (the page part of the live run happens later in a2-m6's combined
  live run). No push, PR, or merge. Small commits, each naming its R ID and each
  through the pre-commit routine.

## Effect

- This session fixes the eight page findings on `a2/m6-ui-fixes`, changing only the
  files above. The a2-m6 session merges this branch and runs the combined M6 checks.
- The merge, the combined tests, and the page part of the live run are outside this
  session.
