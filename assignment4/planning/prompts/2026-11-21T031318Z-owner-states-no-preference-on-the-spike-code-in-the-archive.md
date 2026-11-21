# The Owner States No Preference on the Spike Code in the Submission Archive

- Captured at (UTC): 2026-11-21T03:13:18Z
- Source: project owner, current conversation; the answer to a question
  dialog.
- Capture mode: verbatim. The dialog returned the answer "[No preference]"
  instead of one of the three options that the agent wrote.
- Capture note: the answer arrived shortly before the merge of pull request 70
  at 03:11:44Z; its exact arrival time was not captured.
- Milestone: M1; check T-SRC-01 (M12).
- Authority: the owner's answer to the agent's question; no option chosen.
- Working branch: `a4/m1-risk-spikes`, in the M1 worktree.

## Translated request

The agent's question: "ADR 0016, which you adopted, says the submission ZIP
holds every file under assignment4/ in the release commit except AGENTS.md,
planning/ and scripts/workflow.py with its tests. It does not mention the M1
spike code under assignment4/spikes/, so as written the throwaway spike
experiments would ship in the ZIP next to the application. How should spikes/
be handled?" The options were "Exclude it from the ZIP (Recommended)", "Delete
it before the freeze" and "Ship it in the ZIP". The owner's answer:

"[No preference]"

## Agent interpretation

Explicit in the owner's answer:

- The owner chose none of the options and stated no preference.

Agent reading, not the owner's words:

- The owner leaves the choice to the agent. Under the owner's rule to give a
  recommendation with every decision and not to block on it (ADR 0001,
  priority 2 of `AGENTS.md`), the agent takes the recommended option: a new
  decision record adds `spikes/` to the paths that item 3 of ADR 0016 leaves
  out of the archive, and check T-SRC-01 names it. The owner may change that
  decision.

Not granted by the answer: any other change to ADR 0016.
