# Coordinator Hands Over the Seal of the Held-Out Suite

- Captured at (UTC): 2026-11-15T08:47:56Z
- Message time: the message arrived shortly before that clock reading.
- Source: message from the coordinating agent session that started this side
  session; it relays the facts of the session that wrote and sealed the
  held-out suite. Not typed by the owner.
- Capture mode: reviewed English summary of an agent message.
- Relevant milestone and checks: M8; T-SUB-09 (TEST_PLAN Section 14).
- Working branch: `a3/m8-deployed-acceptance`.

## Relayed request

Record the hash of the sealed held-out suite on this branch now, before the
run, without opening the suite: a new evidence file and a verification event.
The relayed facts are the author (the sealed held-out suite session), the
sealing time, the file and its read-only folder with a `SHA256SUMS` file, the
SHA-256, the task counts by laptop state, the README the author read, and an
independence caveat to disclose: when the author opened the README, a prompt
hook loaded the assignment's `AGENTS.md` into its context without the author
opening it. Whether the owner accepts that caveat is open; the coordinator asks
the owner in its own session and will forward the answer, so it does not go
into this session's owner-question list.

Rules until the single M8 run: do not open the suite file or its folder; do not
read or search the author session's transcript; at run time, check the hash
with `shasum -a 256 -c SHA256SUMS` inside that folder, then copy the suite into
the run evidence.

## Agent interpretation

- The SHA-256 is recorded as relayed. This session does not recompute it,
  because that would mean reading the file; the run-time check above verifies
  it before the first run.
- One relayed fact can be checked without the suite: the README blob of
  `assignment3/README.md` at `550e949`; this session checked it with Git.
- The evidence file names the author by its role, not by a session identifier.
