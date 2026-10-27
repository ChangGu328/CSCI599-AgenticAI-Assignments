# Owner Decision: Fix the Audit Findings First, Then Rerun All Eight Live Turns

- Captured at (UTC): 2026-10-27T17:01:52.057639+00:00
- Source: project owner, through a structured question in the coordinating Claude
  Code session at 2026-10-27T16:58:35Z (time as reported by the coordinator),
  relayed to this M5 session together with the coordinator's audit of `92fb7f5`.
  This session did not see the original exchange.
- Capture mode: the coordinator's English translation of the question, the selected
  option, its option text, and the options not chosen. The Chinese originals are not
  copied into the repository. The "effect" lines paraphrase the coordinator's relay.
- Relevant milestone: M5. Checks T-UI-02, T-UI-03, T-UI-04, T-UI-07 (live browser
  run); the audit findings touch UI-03, UI-05, UI-09, REL-01, REL-02, SEC-01.
- Authority: explicit owner decision. It withdraws spending until the fixes land and
  directs the pre-approved full rerun (ADR 0035 decision 2) on the final head.
- Working branch: `a2/m5-sse-frontend`, head `08b9078` when captured.

## Question (coordinator's translation)

"M5's first live run stopped at turn 4. At 10:51Z the Mac's lid-close sleep cut the
browser connection; the app itself did not fail. The first 3 turns all met their
criteria, and USD 0.15-0.17 is spent. My audit has preliminarily found several
issues that will likely require production code changes (most still being
verified). How should it finish?"

## Selected option (coordinator's translation)

"Wait for the fixes, then rerun every turn (recommended)".

Option text: "No more spend now. After the audit and the fixes are complete, run the
full 8 turns you already pre-approved on the final head (cap USD 0.60). Preliminary
findings include: Markdown links and italics in answers are not rendered
(confirmed); after a disconnect the model is still called in the background; and
the RAG index cannot open when the working directory is read-only. Resuming now
would very likely waste the money."

Options not chosen: resume turns 4-8 now on the current code (about USD 0.17); a
full 8-turn run now (about USD 0.30).

## Effect (paraphrase of the coordinator's relay)

- No spend until the audit fixes land and the full offline set passes, including
  `workflow.py check` on a fresh export.
- Then the pre-approved full 8-turn run on the final head: cap USD 0.60, the same
  stop rules, the Summary-Agent Tavily turn included. Run 1 stays as recorded
  evidence for its turns 1 to 3.
- Before the run: the lid state from `ioreg -r -k AppleClamshellState -d 1` must be
  "No", and `caffeinate -dimsu` runs for the whole run. If the lid is closed, do not
  start; report it.
- The coordinator's audit (six dimensions, two verifiers per finding, no keys or
  paid calls) lists findings A to I to fix before the run, cheap minor fixes, and
  disputed items to decide and record. Any change outside M5's files needs an ADR.
- Report the final head for the coordinator's verification. No push, PR, comment, or
  merge.
