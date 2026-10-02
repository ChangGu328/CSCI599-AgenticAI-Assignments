# Fix F1 and F2, Open a PR, and Clean Up Merged Branches

- Capture time (UTC): 2026-10-02T08:02:46Z.
- Source: owner chat instruction in an interactive Claude Code session.
- Acting agent: Claude Code with Claude Opus 5.5 (`claude-opus-5-5`).
- Capture mode: faithful English translation of Chinese; "F1", "F2", "push", and "PR"
  are the owner's own terms.
- Branch: `fix/a1-final-audit-docs`, created from the local audit branch
  `audit/a1-final-pre-m5c` at `ea0ea1a`. This is a documented dependency: that branch
  holds the audit report defining F1 and F2. It is based on `origin/main` `66b172a`.
- Findings: [final pre-M5C audit](../evidence/final-pre-m5c-audit-20261002.json).
- Requirements: QUALITY-01, DOC-02, OWNER-07, OWNER-08.

## Owner instruction (English translation)

Fix F1 and F2. After the fix is complete, push directly and open a PR. When that is
done, clean up the old branches, remote and local, that have already been merged.

## Effect

- Authorizes the F1 docstring correction in `app/agent.py` and the F2 status note in
  ADR 0018. The agent had told the owner that any `app/` edit requires the ADR 0013
  cycle (live development run, freeze, independent held-out authoring, one held-out
  run). The owner chose to proceed.
- Authorizes pushing this branch with an explicit refspec and opening one pull
  request to `main`. A merge was not requested, so the agent does not merge.
- Authorizes deleting local and remote branches whose tips are already contained in
  `origin/main`. The following are kept:
  - `main`;
  - the open PR branch;
  - any branch with commits not in `main`, including `audit/a1-final-pre-m5c` until
    its commit is merged.
- The deleted branch names and tip commits are recorded so each one can be restored.
- No container, GCP, or `.env` work is included.
