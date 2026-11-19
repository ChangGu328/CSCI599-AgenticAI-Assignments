# ADR 0100: Deviations Recorded for the Submission (Not Fixable on the Frozen Build)

- Captured at (UTC): 2026-11-18T00:52:23Z (clock).
- Status: proposed by the agent under the owner's general pre-approval of all
  operations and adoption of the agent's recommendations
  (`planning/prompts/2026-11-15T085814Z-owner-window-first-and-no-rerun.md`;
  `planning/prompts/2026-11-17T201920Z-owner-window-reached-finish-and-prepare-submission.md`).
  Each item is a disclosed exception, not a pass. The owner may withdraw any
  item before the upload.
- Relevant milestones: M8, M9, M10 (final rubric audit, T-SUB-07).
- Decision ID: ADR-0100.

## Context

The deployed agent must stay unchanged until regrades close, and any change of
the image or the instance configuration after the window start would void the
completed 48-hour window (`../AGENTS.md`). The checks after the window found
requirement rows that cannot pass on the frozen build. The final rubric audit
(`planning/evidence/m10-rubric-audit-20261117.json`) asks for passing evidence
or a recorded exception for every row. This record names the exceptions; the
README "Known defects and limits" and `SECURITY_AUDIT.md` disclose each one.

## Decision: the recorded exceptions

Each item names its rows, the evidence and the grading risk.

1. Second cloud model not built (ROUTE-54, T-ROUTE-07, row 15 of T-ROUTE-16,
   fault cells F03, F04, F06; REL-01 recommendation). ADR 0081 Q17
   recommended building the NVIDIA NIM fallback before the freeze; that was not
   done. Evidence: README known defect 1. Risk: if the ChatGPT sign-in fails
   while the laptop is off, no model answers.
2. Rate-limit switch not reachable on the instance (ROUTE-01, ROUTE-27,
   ROUTE-28, T-ROUTE-08 deployed part, GT-24). It was shown on the laptop
   router (`planning/evidence/m2-router-live-test-20261111.json`). Evidence:
   README known defect 2. Risk: a grader cannot flip it on the deployed agent.
3. First-message routing (ROUTE-34 common mistake 2, T-ROUTE-10, GT-07,
   GT-15, held-out R-01, R-03, R-10). Hermes adds per-turn notes to the first
   user message, so a simple first message goes to the cloud; the video sends
   one neutral message first. Evidence:
   `planning/evidence/m8-routing-first-turn-20261117.json`; README known
   defect 15. Risk: a grader's first simple question is answered by the cloud.
4. Long-input cut (GT-25 quality, T-DOC-04 long-context quality, held-out
   R-08). Hermes keeps about the first 64,000 characters of a message.
   Evidence: same file; README known defect 16. Risk: a long document with the
   question at the end gets a clarifying question.
5. Tailscale recovery on an Ollama quit (T-REL-01 F01 cells, video steps 6 to
   9). Quitting Ollama with the laptop on the tailnet restarts the instance's
   Tailscale daemon, which does not reconnect until the next boot; the video
   order takes the laptop off the tailnet first. Evidence:
   `planning/evidence/m8-drills-20261118.json` (findings); README known
   defect 17. Risk: a grader who quits Ollama and starts it again sees the
   local path stay down.
6. Held-out suite below 100 percent (T-SUB-09): laptop on 8 pass, 7 fail, 5
   blocked of 20; laptop off 26 pass, 7 fail, 44 blocked of 77. No fix and no
   fresh suite are possible before grading. Evidence:
   `planning/evidence/m8-held-out-run-on-20261117.json`,
   `planning/evidence/m8-held-out-run-off-20261117.json`.
7. Grader tasks not all passing (M8 exit statement): failures GT-06, GT-07,
   GT-09 (off), GT-15 (off), GT-18 (off), GT-21 partial; GT-03, GT-04, GT-05,
   GT-11, GT-13, GT-23 not run (ADR 0082 point 4). Evidence:
   `planning/evidence/m8-grader-tasks-20261117.json`.
8. Fault matrix partial (T-REL-01): owner scope of ADR 0082; F01-R, F02-R and
   F02-C ran, F01-C, F01-B, F01-S, F10-B and F08-R did not, for the reasons in
   `planning/evidence/m8-drills-20261118.json`.
9. Restart drill 1 of 5 (T-REL-05, T-MEM-13 part a): the platform refuses the
   first start after a stop (6 of 6) and the tool was fixed during the drill;
   one cycle passed every criterion, one all but the timing of its recall.
   Evidence: `planning/evidence/m8-drills-20261118.json`.
10. Pre-freeze routing measurement not run (T-ROUTE-22); the controlled run
    after the freeze shows the simple type below the quality floor; no rule
    change is possible. Evidence: `PERFORMANCE_REPORT.md` sections 7 and 12.
11. Laptop-off soak of 6 hours not run (T-REL-10); the laptop was off from
    2026-11-17T22:39Z to 23:57Z with the grader, performance and held-out runs
    answered by the cloud. Evidence: the M8 evidence files above.
12. The Cloud Run URL is not in the deployment evidence (SUB-08, T-SUB-05): it
    holds the project number, which the repository rules keep out; it is given
    in the Brightspace Comments with the API key. Evidence:
    `deployment-evidence/README.md`.
13. No CPU counter (T-DEP-01, T-DEP-12 CPU clause): ADR 0076 point 1.
14. Residual bucket grant of the M1 spike service account (security): no key
    exists; removing the grant during grading is an IAM change outside the
    allowed operations. Evidence: `deployment-evidence/iam-and-health-20261117.json`;
    `SECURITY_AUDIT.md` section 11.
15. Weather service unavailable twice on 2026-11-17 (GT-09 laptop off, the
    08:00 briefing): the agent reported it or answered from a web search; no
    change is possible. Evidence: `planning/evidence/m8-grader-tasks-20261117.json`.
16. Owner-only items still open when this record was written: the video and
    its timed dry run (T-VID-01), the Process Log prose, the second-account
    Telegram check (T-SEC-15), the regrade close date (T-SEC-21). They are the
    owner's and are not exceptions.

## Alternatives

- Fix and redeploy: rejected; it voids the completed window and a new 48-hour
  window does not fit before the due date or the grace day.
- Leave the rows unrecorded: rejected; the rubric audit must show a recorded
  exception, and graders are better served by a plain disclosure.

## Consequences

- Grading risk: each item can cost points on its row; the disclosure keeps the
  rest of the evidence credible.
- Technical risk: none added; the deployment is unchanged.
- Cost: none.
