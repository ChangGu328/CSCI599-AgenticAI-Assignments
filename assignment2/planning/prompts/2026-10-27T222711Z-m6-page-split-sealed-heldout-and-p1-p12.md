# Owner Decisions: Page-Fix Split, M7 in Parallel, GCP Preparation, Sealed Held-Out Suites; Coordinator Answer on ADR 0040 P1 to P12

- Captured at (UTC): 2026-10-27T22:27:11.304094+00:00
- Source: (a) project owner, answers in Chinese to four coordinator questions at
  2026-10-27T21:37:53Z (time as reported by the coordinator); (b) the coordinating
  session's own answers and instructions in the same relay. Both reached this M6
  session as coordinator messages. This session did not see the owner's messages.
- Capture mode: the coordinator's English translation of the selected options for
  (a); the coordinator's English text for (b), paraphrased below. The Chinese text
  is not copied into the repository.
- Relevant milestones: M6 (with effects on M7 and M8). Checks T-LIVE-03 (held-out
  order), T-STATE-01, T-UI-01 to T-UI-07.
- Authority: (a) explicit owner decisions; (b) coordinator decisions under the
  owner's standing delegation (the M6 start brief: changes outside M6's planned
  modules need an ADR and the coordinator's OK).

## (a) Owner decisions (coordinator's translation of the selected options)

1. Parallel sessions: "Split out the M5 page fixes: another session fixes R13-R16,
   R25, R26, R28 and R29, changing only static/ and the page tests; when done, the
   fixes are merged into the M6 branch and tested together with M6." Also "Prepare
   M7's container early", in its own session, with its gate after M6 merges. M9
   preparation was not chosen.
2. "Do it now": the D8 Cloud Run SSE pre-check and GCP preparation. The coordinator
   enables the Firestore, Secret Manager, and Artifact Registry APIs, creates the
   Firestore database (us-west2), and runs a throwaway SSE service that it deletes
   afterwards. This reconfirms D6 and D11.
3. "Pre-author and seal": two fresh agents that have seen only the README and the
   handout write the M6 (local) and M8 (live) held-out suites. The coordinator records
   only their hashes and hands a suite over after M6 freezes. This needs an ADR that
   changes the order in TEST_PLAN Section 11. Sealing is what prevents tuning against
   the suite.
4. The coordinator runs a read-only rubric gap audit of main now.

## (b) Coordinator instructions and answers (paraphrase)

- Page items R13, R14, R15, R16, R25, R26, R28, R29 belong to session a2-m6-ui
  (branch `a2/m6-ui-fixes`, from d528e58). This session must not edit `static/` or
  `tests/app/test_page_render.py`. Work already started on those items is handed off
  (a patch, the test file, and a README in the side-session notes folder under
  `handoff-m6-page-wip/`, checked with `git apply --check` against d528e58), and this
  session's tree is restored for those files. R27 (the `/index.html` route) stays
  with this session. When the coordinator reports a2-m6-ui verified, this session
  merges `a2/m6-ui-fixes` with a merge commit (an explicit exception to the
  clean-room rule for that branch only) and runs the combined tests.
- ADR numbers: this session uses 0040 to 0047; a2-m6-ui uses 0048 and 0049; a2-m7
  uses 0050 to 0059. ADR 0040 is not edited again; superseding notes go in the next
  ADR of this range.
- ADR 0040 Section 3, P1 to P12: agreed, on conditions:
  - each change has a regression test that fails on d528e58, the reviewer probe is
    rerun where one exists, and the regression power is recorded;
  - P1's degrade path and write guard are covered in the fault matrix (state store x
    startup, request, shutdown);
  - P4's tail hold-back is bounded by the longest configured secret, always flushed
    at the end of a turn, and measured: report how much it delays the first token
    frame, since it interacts with R24;
  - P11 is a prompt change: it lands before the freeze, and the freeze record notes
    that it changes live behavior.
- R21 and R22 are not deferred to M10 (under the 21:22:46Z owner decision): R21
  anchors the allowlist path in `assignment2/.gitleaks.toml` with its own reviewed
  record and reruns of the Assignment 2 history and full-history scans; R22 gets a
  superseding correction record for ADR 0038's open-item wording.
- Held-out order: build the evaluator, freeze the hashes (the evaluator included),
  then run. The coordinator keeps the suites sealed in a `sealed-heldout-*`
  subfolder of the side-session notes folder; this session must not read it or
  anything not handed to it. After the freeze record is committed, the coordinator
  hands over the M6 suite and its SHA-256, which are committed with the hash proof.
  An ADR in this session's range amends TEST_PLAN Section 11's order, citing
  decision (3). The evaluator follows the coordinator's schema: top level
  `{suite_id, intended_run, author_inputs, cases}`; each case `{id, category,
  new_session, turns, criteria: [{id, turn, kind: observable|content, check}],
  rationale}`; "content" criteria need a pre-registered, frozen way to judge them
  (for example an LLM judge with a fixed prompt and model, or a recorded manual
  judgement), included in the freeze.
- Firestore: once the database exists, this session may propose a bounded live
  T-STATE-01 check in M6 (what runs, local ADC credentials, document paths, cost,
  cleanup); the coordinator leans towards M6; it needs the owner's approval at the
  time. Until then, the emulator.

## Effect on this session

- The page work this session had committed at `15c6f94` (about 22:03Z, before the
  split decision reached it) is withdrawn by a forward commit that restores
  `static/` and `tests/app/test_page_render.py` and removes
  `tests/app/test_page_m6_fixes.py`, after the hand-off is saved. History is not
  rewritten; the ledger events stay.
- P1 to P12 proceed under the conditions above. P13 to P15 (added to ADR 0040 after
  the question was sent) still need the coordinator's agreement.
