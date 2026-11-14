# Owner Request: Close the M4 Leftovers and Move M4 Toward Its Completion Mark

- Captured at (UTC): 2026-11-13T21:35:59Z, before work on it started.
- Source: the owner, typed in the M4 session.
- Capture mode: paraphrase in English of a one-line request written in Chinese.
- Relevant milestone: M4. Requirement area: security, acceptance.
- Authority: explicit owner instruction for the work; it names no push, no
  pull request and no live call.
- Working branch: `a3/m4-security`.

## Request (paraphrase)

Resolve the leftover items and move M4 forward to the acceptance that lets
it be marked complete.

## Agent interpretation

- "Leftover items" are the ones listed in the merge report of 2026-11-13:
  the work that the merged main owes to M4 (security review of
  `POST /admin/source` and of the run-now endpoint, the T-SEC-18 clause
  "the only send path is the gated tool", the 20 attempts of T-SEC-19, the
  two timestamps per blocked call of T-SEC-05), the clauses that ADR 0035
  carries to M4, the stale wording in shared planning documents, and the
  open owner decisions on ADRs 0040 to 0045.
- The request is taken as approval to build and test these offline on the
  M4 branch and to prepare the per-check acceptance record.
- It is not taken as approval to push, open a pull request, call Google or
  Telegram live, or to record the completion mark while a clause is open.
  Those are asked separately.
- Seven clauses carried to M4 need a live run with the test Google token.
  They pass only with stored live evidence or with a new owner decision.
