# Corrections to Earlier M1 Records, Fifth Note

- Recorded at (UTC): 2026-11-24T05:05:51Z
- Written after independent checks of the A-3 Gemini rerun and of the second
  claude-haiku-5-5 run, before the A-3 results and ADR 0039 were pinned.

The records named below are immutable. This file states what each of them
rendered inaccurately, and where the correction lives. Nothing here changes a
measurement or a verdict.

1. Three records say that the gate did not change between the two A-3
   preregistrations: the note event
   `20261124T035931802030Z-note-f59f09fbef` ("same gate and threshold"), the
   message of commit 51fafca ("The gate and threshold are unchanged.") and
   the message of commit b60a0eb ("The gate, the cases, the tool and response
   schemas, the prices, the worst cases and the cost rule are unchanged.").
   They are true of the numbers only: 50 cases, 2 attempts, 48 passes needed,
   the sustained-rate threshold of 10 requests per minute, the probe
   settings, the cases, the tool and response schemas, the prices and the
   worst cases are identical, and so are the digests of the configuration,
   the case file and the schemas. The rule texts are not identical:
   - `gate.verdict_rule` was rewritten. The first text says that the
     sustained-rate verdict is pass or fail "only when the measurement ran its
     whole window"; the second says "only when the measurement ended
     normally, at the end of its window or when its request budget was used
     up". Local and access errors were added to the reasons that make a case
     verdict incomplete.
   - `gate.stop_rule`, `access_error_rule`, `local_error_rule` and
     `identity_lookup_rule` were added; `rate_limits.rule` now counts a Gemini
     503 as a rate-limit answer; `sustained_rate.scope` was rewritten to state
     the probe's ceiling.
   - Of the cost rule, the charge of a transport error at its bound is
     unchanged. A failure raised before any answer arrived that is not an
     error of the HTTP stack, such as a closed client, was charged at its
     bound under d318b11 and is now a local error, never charged.

   The accurate wording is: the same gate numbers, threshold, cases, schemas,
   prices and worst cases, with the rule texts above corrected or added. ADR
   0039 lists the differences between the two preregistrations.
2. The message of commit d9156bc says that the run m1-a3-gemini-3-1-rerun
   ran "at b60a0eb". Its ledger event names revision 51fafca, the commit that
   pinned the second preregistration. The harness was the one of b60a0eb in
   both cases, since 51fafca adds only planning files. The accurate wording
   is: harness b60a0eb, run at 51fafca.
3. The first preregistration (`planning/evidence/m1-a3-preregistration-20261121.json`,
   `gate.verdict_rule`), the `VERDICT_RULE` docstring constant of
   `spikes/a3_bakeoff/results.py` and the harness README at commit d318b11,
   and the `summary.verdict_rule` text embedded in the three Claude result
   files of 2026-11-21 all say that the sustained-rate verdict needs a
   measurement that ran its whole window. The code of d318b11 ends the probe
   when its 40-request budget is used up and judges the rate then; every probe
   of the bake-off ended that way, within seconds. ADR 0039, item 5, states
   how the 2026-11-21 Claude rate verdicts are reported; commit b60a0eb
   corrected the docstring and the README.
4. The summary of the ledger event `20261123T214723407600Z-prompt-e956d3238a`
   ("among the three passing Claude candidates of A-3") and the agent
   interpretation of the prompt record
   `planning/prompts/2026-11-23T214642Z-owner-picks-claude-haiku-5-5-as-the-primary-model.md`
   ("chosen among the three passing Claude candidates") call the three Claude
   candidates of 2026-11-21 passing. That holds as the pinned code judged
   them; under the first preregistration's literal text their verdicts are
   incomplete (item 3). ADR 0039, item 5, reports both readings and adopts
   neither; claude-haiku-5-5 passes under the second preregistration. The
   owner's own answer, the option label "Haiku 5.5 (Recommended)", is
   unaffected.
