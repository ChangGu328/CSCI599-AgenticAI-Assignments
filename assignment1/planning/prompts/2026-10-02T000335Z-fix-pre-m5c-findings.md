# Fix the Pre-M5C Audit Findings P1-P8

- Capture time (UTC): 2026-10-02T00:03:35Z.
- Source: owner chat instruction in an interactive Claude Code session.
- Acting agent: Claude Code with Claude Opus 5.5 (`claude-opus-5-5`).
- Capture mode: faithful English translation of Chinese; "P1"-"P8", "Tavily",
  "/health", and "503" are the owner's own terms.
- Branch: `fix/a1-pre-m5c-findings`, created from the local audit branch
  `audit/a1-pre-m5c` at `e7a3607` (documented dependency: it holds the audit report
  that defines the findings), which is based on `origin/main` `f376695`.
- Findings: [pre-M5C audit report](../evidence/pre-m5c-audit-20261001.json).
- Requirements: DEPLOY-01, LIVE-01, MEM-01, MEM-03, ERR-01, ERR-02, ERR-03,
  DOC-02, DOC-03, OWNER-07.

## Owner instruction (English translation)

Fix P1, P2, P3, P4, P5, P6, P7, and P8. For P3, a Tavily remote startup failure
should be reported in /health without returning 503, so the service stays
available. For P4, add idle-timeout cleanup. Update the corresponding
documentation for these design decisions. The audit branch does not need to be
pushed to the remote.

## Effect

- The owner authorizes runtime, test, and documentation changes for findings
  P1-P8, with two owner-chosen designs:
  - P3: a Tavily startup failure does not stop the service; `/health` reports it
    without HTTP 503.
  - P4: sessions are cleaned up after an idle timeout.
- Other implementation details are agent choices, recorded in a new ADR and an
  immutable decision snapshot.
- Because runtime files change, the ADR 0013 cycle (live development run, freeze,
  independent held-out authoring, one held-out run) applies before the work is
  considered verified.
- No push, pull request, container, GCP, or `.env` change is authorized. The audit
  branch stays local.
