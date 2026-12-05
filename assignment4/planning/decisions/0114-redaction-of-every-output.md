# ADR 0114: Redaction of Every Output

- Captured at (UTC): 2026-12-05T08:21:44Z
- Status: accepted; agent decisions under the owner's instruction to start M9.
- Milestone: M9 (check T-SAFE-06).
- Source: [owner's start of M9](../prompts/2026-12-05T045920Z-owner-starts-m9-in-a-new-session.md);
  plan Section 6, redaction.

## Context

Traces were redacted since M3. Logs, pages, health, error answers and the
evaluation's result files were not.

## Decision

1. Hardening lives in `servicekit.serving.serve()` (and counterparty's
   `__main__`): the response wrapper `RedactedResponses`, a 500 handler with
   fixed text, and a process-wide log record factory and exception hooks, which
   are idempotent and have no off switch. Pages, the 503 reason and health are
   redacted at the source in `servicekit.web`.
2. The credential pattern leaves `secret:<lowercase_name>` labels alone, so
   the health keys of secrets stay readable.
3. A masking guardrail event (layer redaction, action masked) is written before
   the event it describes.
4. Counterparty's A2A answers are not rewritten, to keep the protocol bytes
   intact; its health, status pages and any 5xx answer are redacted.
5. Every result file and printed summary of the harness goes through
   `evals.harness.results` (one writer): registered secrets and credential
   shapes are removed, digit runs of 8 to 17 and `account_number` values keep
   their last four digits. The red-team row of an attack run hashes the same
   redacted text, so its stored digest equals the record file.
6. A log template that contains a credential shape is redacted as a whole
   message (pdfminer's `token=%r` template broke formatting otherwise).
7. Limit values are printed with thousands separators in configuration
   problems (`clamped to 20,000,000`), so that health does not mask its own
   limits as bank numbers.

## Alternatives

- Hardening in each `create_app`: the in-process test clients of every
  earlier test would change behaviour at once.
- Redacting A2A answers: changes signed protocol bytes.

## Consequences

- Grading risk: low to medium. A reader who imports an app directly sees no
  wrapper; the deployed and Compose entry point is `serve()`.
- Technical risk: long numeric identifiers in result files are masked; some log
  detail is lost when a template holds a credential shape.
