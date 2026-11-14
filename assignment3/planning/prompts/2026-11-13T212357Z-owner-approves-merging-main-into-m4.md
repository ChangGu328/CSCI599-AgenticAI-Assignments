# Owner Decision: Bring the M4 Branch Up to Date With Main

- Captured at (UTC): 2026-11-13T21:23:57Z, before the merge was started.
- Source: the owner, in the coordinating session; relayed to the M4 session
  by a message from that session. The M4 session did not see the owner type
  it.
- Capture mode: the owner's reply and the question quoted as the
  coordinating session relayed them; the task list is a paraphrase.
- Relevant milestone: M4. Requirement area: process (branch upkeep).
- Authority: owner decision as relayed; scope limited as stated below.
- Working branch: `a3/m4-security`.

## Question put to the owner (as relayed)

"Bring the M4 and M5 branches up to date with the new main next?"

## Owner reply (as relayed)

"Yes, update both"

## Scope stated by the coordinating session

This approves a local merge only. It does not approve a push, a pull
request or any milestone mark.

## Task relayed with it (paraphrase)

- Fetch, then merge `origin/main` (70f3f9b, PR 53 merged) into
  `a3/m4-security` with a merge commit. No rebase, no force-push, main is
  never touched.
- Resolve conflicts keeping the intent of both sides. Event and evidence
  files are immutable: keep every file of both sides. ADR index lists take
  the union of both sides.
- Run the local checks on the merged tree and fix what the merge broke.
- Note, without building them unasked, the work the merged changes owe to
  M4: a security review of `POST /admin/source` and of the run-now
  endpoint, the T-SEC-18 clause "the only send path is the gated tool",
  and the 20 attempts of T-SEC-19 on the M4 gate.
- Commit, do not push, and report back in one message.

## Agent interpretation

- The merge is done in the M4 worktree only.
- New exit checks that main added to M4 (T-SEC-18, T-SEC-19, the changed
  T-SEC-05 clause) are recorded as owed, not as met.
