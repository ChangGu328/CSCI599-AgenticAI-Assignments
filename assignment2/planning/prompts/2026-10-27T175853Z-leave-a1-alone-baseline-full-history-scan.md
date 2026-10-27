# Owner Decision: Leave Assignment 1 Alone; Baseline the Full-History Gitleaks Check

- Captured at (UTC): 2026-10-27T17:58:53.360009+00:00
- Source: project owner, through structured questions in the coordinating Claude
  Code session at 2026-10-27T17:57:28Z (time as reported by the coordinator),
  relayed to this M5 session. This session did not see the original exchange.
- Capture mode: the coordinator's English translations of the question, the selected
  option and its option text, and the options not chosen. The Chinese originals are
  not copied into the repository. The "effect" lines paraphrase the coordinator's
  relay.
- Relevant milestone: M5 (exact-head checks), with an open item for M10's final
  audit. Requirement SEC-01; checks T-SEC-01, T-AUDIT-01.
- Authority: explicit owner decision. It declines any root or `assignment1/`
  change now and directs an `assignment2/`-only handling of the full-history check.
- Working branch: `a2/m5-sse-frontend`, head `47feb59` when captured.

## Question 1 (coordinator's translation)

"The M5 final live run passed (8/8, USD 0.32). One issue remains: scanning the full
history with the A1 configuration still reports the 246 false positives (test-file
sha256 values). The next time A1's CI runs, it will scan the full history with that
configuration too. How should this be handled?"

Selected option: "Leave A1 alone for now".

Option text: "The local full-history check uses a reviewed baseline of the 246
findings instead. A1's CI will report 'leaks found' the next time it runs, which
happens only on an A1 or root change. If A1 is looked at during a regrade, that
looks like a leaked key."

Options not chosen:

- "Change the A1 config (recommended)": the same 11 exact pairs added to
  `assignment1/.gitleaks.toml` on a root branch, merged as a recorded exception,
  because A1 CI already fails its dependency audit.
- "Root .gitleaksignore": 246 commit-bound fingerprints.

## Question 2 (moot)

Asked who should carry out and merge a root change; the owner answered "You (the
coordinator) do it and merge (recommended)". Because the owner chose no root change,
this answer authorizes nothing now. Recorded as answered and moot.

## Effect (paraphrase of the coordinator's relay)

- No root or `assignment1/` change. Everything stays in `assignment2/`.
- The ADR 0005 full-history check keeps the Assignment 1 configuration and adds
  `--baseline-path` with a committed baseline of exactly the 246 reviewed findings,
  generated with `--redact` (suggested path
  `assignment2/security/gitleaks-a1-config-baseline-20261027.json`). Baseline entries
  are matched per commit, file, line, and rule, so they stay valid only if merges keep
  the commits: PRs are merged with merge commits.
- Prove that the full history with the A1 configuration and the baseline is clean,
  that a planted new digest finding in an event is still reported, and that the
  baseline file itself triggers no rule.
- Update the written check in `assignment2/AGENTS.md` and where ADR 0005's check is
  defined (a superseding ADR), recording the risk as the owner was told it: the
  Assignment 1 workflow (`gitleaks git . --config assignment1/.gitleaks.toml
  --log-opts=--all`) will report these 246 the next time it runs, which happens only
  on an Assignment 1 or root change. The fix is deferred to the next Assignment 1
  change cycle (the same exact pairs in the A1 configuration) and is an open item for
  M10's final audit. The PR comment draft states it.
