# Owner Decision: Fix the Spend Guard and Run Only the Greeting Query Live

- Captured at (UTC): 2026-10-27T03:23:15.572810+00:00
- Source: project owner, through a structured question in the coordinating Claude
  Code session, relayed to this M4 session on 2026-10-27. This session did not see
  the original exchange.
- Capture mode: the coordinator's English translation of the selected option, as
  relayed. The Chinese original is not copied into the repository. The question
  summary and the steps paraphrase the coordinator's message.
- Relevant milestone: M4. Check T-ORCH-07 (live part).
- Authority: explicit owner decision (pre-approves one greeting run with a USD 0.01
  cap).
- Working branch: `a2/m4-supervisor-agents`, head `f8f883e`.

## Decision (coordinator's translation)

Selected option: "Run only the greeting (recommended)".

Question as put to the owner (paraphrase): the run costs about USD 0.002 with a
USD 0.01 cap; production code is unchanged since the `fc91ec9` run (only the live
check tool and documents change), so all live evidence still matches the final
production code; the evidence then spans two runs, and a Git diff must prove that
only the test tool changed between them.

## Steps (paraphrase)

1. Fix the spend guard so each turn is pre-checked against its own estimate, with
   an offline test for the exact case (spent 0.405, costliest turn so far 0.099,
   greeting estimate 0.005, cap 0.50: the greeting runs). Keep the mid-turn stop.
2. Run all offline checks on a clean tree.
3. Run the greeting query once with `--max-usd 0.01`, using a single-query mode
   (added with a test if missing).
4. Write a combined M4 live verdict citing the `fc91ec9` report, the greeting
   report, a `git diff --stat` of `src` between the two runs showing only
   `src/graph/live_check.py` changed, and the suite checks recomputed over the
   union of the two runs. Every existing evidence file stays unchanged.
5. If everything passes: write the completion report and the M4 complete event,
   rerun all local checks on the final head (including the Firestore emulator
   check), and stop for push and PR approval. If the greeting fails, stop and
   report.

The AGENTS.md loop-guard sentence still waits for the owner's direct confirmation
in this session and does not block these steps.
