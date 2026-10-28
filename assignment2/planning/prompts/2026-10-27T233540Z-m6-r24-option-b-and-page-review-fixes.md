# Owner Decision R24 Option B, and the Coordinator's Page-Review Work Package

- Captured at (UTC): 2026-10-27T23:35:40.851467+00:00
- Sources:
  - the project owner's answer to question 1 at 2026-10-27T23:33:27Z, recorded by the
    coordinator in the side-session note
    `m6-m7-budget-r24-firestore-approval-record-20261027T233327Z.md` (sha256
    `64fb3a8842e972c1a53199a997e8e60b219acbcaa11165584425e03c05dd1395`, checked when
    read). The a2-m6 session commits that file unchanged; this record cites it and does
    not copy it. Questions 2 to 4 of the same record (paid-run budget, live Firestore
    check, M7 keyed runs) belong to other sessions and are not acted on here;
  - the coordinating session's message relaying the decision and assigning the work
    below, after its independent review of `a2/m6-ui-fixes` at `f1816c4`.
- Capture mode: the owner chose options written in Chinese; the cited record is the
  coordinator's reviewed English rendering. The work package below paraphrases the
  coordinator's English message.
- Relevant milestone: M6 (page). Findings R24 (now in scope) and the review of
  `f1816c4` (IDs F1 to F21 and C22 to C25, the coordinator's numbering of
  `review.json` in file order); requirements UI-02, UI-03, UI-04, UI-06, UI-07 as
  applicable; checks T-UI-02, T-UI-03, T-UI-04, T-UI-06, T-UI-07.
- Authority: owner decision for question 1; coordinator instructions within the
  owner's split decision (`2026-10-27T214533Z-m6-split-page-fixes-session.md`).
- Working branch: `a2/m6-ui-fixes`, head `d7790c2` when captured.

## Owner decision, question 1 (from the cited record)

Selected "B: the definition plus page progress lines": T-UI-06's "several token
frames" and "well before done" are defined in terms of generation, and while agents
work the answer area shows live progress lines built from the trace frames the page
already receives (for example "Searching the PEP corpus...", "Searching the web...",
"Writing the final answer..."); the first answer token replaces them. A page-only
change by this session, at no cost and low risk; it does not move the first answer
token earlier. Not selected: A (definition only), C (B plus streaming an agent draft,
a backend change), D (a shorter path to the first token).

## Coordinator's work package (paraphrase)

- New allowed inputs, read-only: the review output `review.json` and the probes in
  `review/probes/` beside it (the coordinator's review of `f1816c4`, folder
  `m6ui-f1816c4/review/` in its session scratchpad), and the approval record above.
- Discipline as before: for each item a test that fails on the code before the fix, the
  probe rerun, small commits naming the ID, no history rewrite. Design in ADR 0049.
- A. R24 progress lines: while agents work, the answer bubble shows plain-language
  progress lines from the trace frames already received (supervisor routing, an agent
  starting, a corpus search with its result count, a web search with its query text,
  escaped, and "Writing the final answer..."). The first token frame replaces them;
  error, Stop, and Reset clear them correctly. No backend change and no new frame kind;
  linear; checked in the browser over the labeled doubles.
- B. Confirmed minors: F1/C22 (a `**` after an opening bracket or quote still closes a
  bold); F7 (pipe tables, blockquotes, thematic breaks, level 5 and 6 headings render
  as raw Markdown; implement linearly with tests and ReDoS probes); F10 (Reset leaves
  the previous Citations text); F12 (late-failure meta shows "0 citations | answer:
  n/a"); F13 ("Agents invoked: none (the turn did not run)" above a routed LLM call);
  F15 (the health panel hides a degraded index's reason); F9/C23, disputed but to be
  fixed ("answered directly" next to "final answer step did not start").
- C. Nits: regressions F3 (U+FEFF, vertical tab, U+2028, U+2029 before a closer),
  F4/F21 (a bare URL of exactly 2,048 units followed by punctuation is no longer
  linked), F6 (tab-indented fence); pre-existing F8 (blank line before a fence), F17
  (code blocks built with `textContent +=`); records and docs F2, F5/F16/F20/C24, F11/C25,
  F14, F18, F19, corrected in ADR 0049 or a superseding record without editing hashed
  evidence.
- D. P1 status wording: once the coordinator relays a2-m6's final `state_load` and
  `state_save` statuses and the memory Notes line, the "Memory save" trace row and the
  routing line word every status plainly.
- Then rerun the full checks and the browser recheck over the doubles, write a short
  completion addendum, and report the head. The coordinator verifies the delta from
  `f1816c4` before telling a2-m6 to merge.

## Effect

- R24 option B becomes part of this session's page work; the rest of the owner's
  answers are other sessions' work.
- This session adds commits on top of `d7790c2` only, as listed above.
