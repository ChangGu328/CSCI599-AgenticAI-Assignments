# Coordinator Instruction: Reproduce and Fix the Runner Review Findings Before the Paid Run

- Captured at (UTC): 2026-10-28T02:53:39.701133+00:00
- Source: the coordinating Claude Code session, as a cross-session message to this
  M9a session, relaying unverified findings from its read-only review of
  `a2/m9-evaluation` at 41c6ae6 (the verifiers were interrupted by a usage-limit
  stop).
- Capture mode: paraphrase of the coordinator's English message, with short quotes.
  No owner words are quoted; the owner's rule that the cap stays a hard cap is
  quoted as the coordinator relayed it.
- Relevant milestone: M9 (part M9a). Checks T-EVAL-01, T-EVAL-05.

## Instruction (paraphrase)

The findings are unverified: reproduce each with this session's own probe before
changing anything. The finder's probes (p1 to p8 and their outputs) may be read,
read-only, in the coordinator's review scratchpad.

1. Cap overshoot (finder: major): judge passes are projected from the largest
   metered pass of any type, so the last summary questions start on fact-sized
   projections and cannot stop once started; `passed` never checks that spending
   stayed within the cap. Suggested: per-type projections (or scaling by context
   count) for passes and turns, `spent <= cap` in `passed`, and a recorded stop
   whenever a settle crosses the cap.
2. Self-judging fixed per configuration (finder: major): the routed answer writer
   is hard-coded to OpenAI; a routed finalize fallback to Anthropic would make the
   primary judge grade its own provider. Suggested: take the writer per sample
   from the successful finalize attempt, store `self_judged` per judge per sample,
   report counts, and exclude self-judged samples from the primary means or rescore
   them with the other judge; correct the docs sentence that the answer is
   "written on OpenAI".
3. Outage text scored as an answer (finder: minor): when every model call fails,
   the canned fallback answer is scored as an answered sample with no contexts and
   the run passes. Suggested: count a fallback with no agent result as failed, or at
   least list fallback and partial IDs per configuration.
4. Further findings are cut off in the output (for example, a refusal flag that
   matches a cited partial answer); the full verified list follows when the review
   finishes.

"Fix whatever you reproduce, with regression tests and an ADR in your range, before
the paid run. The run still waits for the M6 merge." Relayed owner rule: "any change
to the cost logic has to keep the cap a hard cap."

## Effect on the work

- Probe every finding offline with labeled doubles in this session's scratchpad,
  and record which ones reproduce.
- Fix the reproduced ones in `src/eval/` with regression tests, record them in ADR
  0065, and update `docs/evaluation.md`. No paid call and no Claude Code run.
