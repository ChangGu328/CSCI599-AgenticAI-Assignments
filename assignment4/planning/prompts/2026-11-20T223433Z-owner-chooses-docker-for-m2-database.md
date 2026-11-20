# The Owner Chooses Docker for the Database Tests of M2

- Captured at (UTC): 2026-11-20T22:34:33Z
- Source: project owner, current conversation; a button reply in the desktop
  application.
- Capture mode: verbatim. The reply is the English label of a button. The agent
  wrote both the question and the label; the owner chose it.
- Capture note: the reply answers the question that the agent put in the
  next-step box; it arrived shortly before this clock reading, and its exact
  arrival time was not captured.
- Milestone: M2 (check T-SAFE-01). Requirements: SAFE-02, SAFE-12.
- Authority: explicit user instruction, in answer to the agent's question.
- Working branch: `a4/m2-world-and-oracles`, in its own Git worktree.

## Translated request

The agent's question, shown in the next-step box: "For M2's database tests,
start Docker Desktop and pull the pinned pgvector image?" The buttons were
"Yes, use Docker" and "Use Homebrew". The owner's reply:

"Yes, use Docker"

The agent's message of the same turn, written in Chinese, explained the choice
(translated): Docker Desktop is installed but not running; the work needs the
official pgvector image at a fixed version, about 150 MB; the alternative was
to install PostgreSQL 17 and pgvector through Homebrew; both run on this
machine and cost nothing in the cloud; a service container in the CI workflow
is a separate root change that needs the owner's approval at that time.

## Agent interpretation

Explicit in the owner's reply:

- Start Docker Desktop and pull the pinned pgvector image for the database
  tests of M2.

Agent reading, not the owner's words:

- The image is `pgvector/pgvector:pg17` at the index digest
  `sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd`,
  the reference that the M1 session also uses. M2 runs its own container,
  `csci599-a4-m2-pg`, bound to 127.0.0.1 on port 55432, and never touches the
  M1 container (`csci599-a4-m1-pg`, port 55431).
- The container is a local throwaway database for tests; it holds only data
  that the tests create, with trust authentication on the local interface
  only, and no credential.
- The CI service container stays a root change that the M1 session drafts in
  one pull request with its locked-environment change; that root change needs
  the owner's approval.

Not granted by the reply: a push, a pull request or a merge; the root change; a
cloud resource, a paid call, an account, or any publication.
