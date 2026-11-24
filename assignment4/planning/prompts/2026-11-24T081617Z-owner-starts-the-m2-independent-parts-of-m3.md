# The Owner Starts the Parts of M3 That Do Not Depend on M2

- Captured at (UTC): 2026-11-24T08:16:17Z
- Source: project owner, in the conversation of the session that completed
  M1; typed messages in Chinese. That session relayed the owner's question,
  its own answer and the owner's reply to this session, which the owner's
  reply asked it to open.
- Capture mode: faithful English translation from Chinese, from the relayed
  text. The agent's answer between the two messages is summarized.
- Capture note: the owner's question arrived at about 2026-11-24T08:10Z; the
  reply arrived shortly before 2026-11-24T08:13:49Z, the relaying session's
  clock reading. Neither exact arrival time was captured.
- Milestone: M3 (walking skeleton, harness and thin-slice gate); M2 runs in
  parallel (ADR 0031, ADR 0028).
- Authority: explicit user instruction.
- Working branch: `a4/m3-walking-skeleton`, new from `origin/main` at
  `2d0df98` (the merge of pull request 73).

## Translated request

The owner's question, translated from Chinese:

"M2 is not complete yet; can M3 start, or does it have to wait for M2 to
finish?"

The M1 session's answer, summarized: `milestones.json` and ADR 0028 make M3
depend on M1 and M2, and the ledger blocks only the completion of M3. Starting
M3 early changes the plan of record, since plan Section 11.3 runs only M1 and
M2 in parallel, so it needs a recorded owner decision. It recommended
starting now only the parts of M3 that do not depend on M2, with M3's
completion and its thin-slice gate waiting for the merge of M2, and a
coordination record like ADR 0031: a decision-number range of 0051 to 0060
agreed with M2, file ownership, and one lock-file change per branch, merged
first. It stated the grading risk as low and the technical risk as medium:
M2's schema may change, shared files may conflict, and two streams of work
may exhaust the weekly usage limit before its reset at 2026-11-30 18:00Z.

The owner's reply, translated from Chinese:

"Open a new session and start M3 first; start now, in parallel, the parts of
M3 that do not depend on M2."

## Agent interpretation

Explicit in the owner's reply:

- M3 starts now, in a new session, in parallel with M2.
- Only the parts of M3 that do not depend on M2 start now.

Agent reading, not the owner's words:

- The plan of record changes for M3 only in its start: M3 still depends on M1
  and M2 (`milestones.json` is not changed), and M3 is completed only after
  M2 merges. The parts that wait for M2 are those that need the ledger
  schema, the generated world, the development set or the oracles: the
  end-to-end path from upload to an approved payment on the real schema, the
  refusal of a payments insert on the real schema, the harness and the
  rules-only baseline on the development set, the thin-slice gate (A-5, A-6,
  A-7, A-9), the round-1 attacks on surfaces that need these, and the
  completion of M3.
- The M2-independent parts start now: the graph skeleton with a named stub
  node per feature, the state schema and the trace event schema, the
  provider-neutral model factory with its meters and the append-only trace,
  the desk and gate service skeletons with health endpoints, the build
  identifier and failure injection, the service identities of ADR 0014, the
  closed-type allowlist, the tool policy and trace redaction, the interface
  shell with the trace panel, the deploy scripts, the release-builder
  skeleton and the map verifier. Where one of them needs the ledger schema,
  it uses a labelled stub or test double until M2 merges.
- The coordination with the M2 session (decision numbers, file ownership,
  the lock file) is agreed between the two sessions and recorded as a
  decision record in the agreed range, like ADR 0031. An agreement between
  sessions is not an owner approval.
- Under ADR 0031, item 4, M2 still merges main second; M3 merges after M2.

Not granted by the reply: a cloud resource, a paid model call, a push, a pull
request or a merge; each needs the owner's own approval under the cost rule
and the branch rules of `AGENTS.md`.
