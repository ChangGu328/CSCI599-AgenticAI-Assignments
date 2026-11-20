# ADR 0014: Identity and Authentication on Every Edge

- Captured at (UTC): 2026-11-19T11:24:16Z
- Status: proposed; awaits the owner.
- Milestone: M0 (decision); built in M3 (sign-in and service identities), M6
  (the requester rule) and M7 (the vendor tokens).
- Source: review of the M0 package, which found that no record covered
  identity; ADR 0005, ADR 0007, ADR 0008.

## Context

Three guardrail layers and two approval exit checks depend on identity: "a
request without a controller session writes nothing" and "the requester cannot
approve" need a signed-in controller; the resume call from `gate` to `desk` and
the scheduler tick need a caller that `desk` can verify; the vendor link needs
a peer that `counterparty` can verify. Until this record no decision said how
any of them is authenticated. The graders do not reach a live endpoint, so
sign-in exists for the guardrails and the video, not for real users.

How Cloud Run issues and checks an identity token for a calling service is an
assumption here: no primary source for it was read in M0. It is verified on the
deployed skeleton in M3.

## Decision

Proposed: the platform's identity for service-to-service calls, and a minimal
session login with synthetic users for the two human roles.

| Edge | Mechanism | Where the secret lives | Planned test |
| --- | --- | --- | --- |
| Browser to `desk` (clerk sign-in) | Session login held by `desk`; synthetic users seeded from fixtures; a signed session cookie; an anti-forgery token on every form that changes state | Password hashes in a table of `desk`; the cookie signing secret in Secret Manager, or in a local `.env` under Docker Compose | A request without a session gets no case data and writes nothing; a form post without the anti-forgery token is refused |
| Browser to `gate` (controller sign-in) | The same kind of session login, held by `gate` with its own users and its own signing secret. The requester-cannot-approve rule is checked in `gate` against the signed-in user | Password hashes in a table that only the `gate` role reads; the signing secret in Secret Manager under the `gate` service account | A request without a controller session writes nothing; the requester's own approval is refused; a forged cross-site post is refused |
| `gate` to `desk` (service identity) | An identity token of the `gate` service account on the resume call; `desk` accepts the call only from that identity | No stored secret on Cloud Run; a shared secret in a local `.env` stands in under Docker Compose | A resume call without the identity, or from another identity, is refused, locally and deployed |
| Scheduler to `desk` (service identity) | An identity token of the scheduler's service account on the tick call | No stored secret on Cloud Run; the Compose stand-in as above | A tick without the identity is refused |
| Scheduler to `gate` (service identity) | An identity token of the scheduler's service account on the tick call; on a tick `gate` sends undelivered outbox rows to `desk` again | No stored secret on Cloud Run; the Compose stand-in as above | A tick without the identity is refused; an undelivered outbox row is delivered by the next tick |
| `desk` to `counterparty` (bearer token per vendor) | One bearer token per vendor on every A2A request, checked by middleware in `counterparty`; `desk` calls only vendor endpoints on its allowlist | One secret per vendor in Secret Manager, or in a local `.env`; never in the database, the traces or the Agent Card | An unknown or unauthenticated peer is refused; the token of one vendor does not open another vendor's tasks |

The synthetic users' passwords are test values in the seed fixture, not
secrets. Open: whether the auditor's read-only view needs a role of its own;
it is decided with the interface shell in M3.

## Alternatives

- An external identity provider for the two human roles: it adds an account,
  a consent screen and an owner prerequisite on the path to the video, for
  users who are synthetic.
- No sign-in, with a role switch in the interface: the two approval exit
  checks would have nothing to bind to, and the requester rule would be a
  form field.
- A static shared secret on the service edges in the cloud as well: the same
  code path locally and deployed, but one more stored secret where the
  platform can supply the identity.
- Signed Agent Cards for the vendor link: cut before starting (plan Section
  12); bearer authentication and the allowlist are kept.

## Consequences

- Grading risk: a self-written session layer is security code that a grader can
  open: password hashing, cookie flags and request-forgery protection on the
  approval form. It is kept minimal and each property has a test. The slides
  list sign-in under ingress and the requester rule under the payment
  boundary.
- Technical risk: `desk` and `gate` are two origins with two separate
  sessions, so the clerk and the controller sign in separately. The service
  edges differ between Docker Compose (a stand-in secret) and Cloud Run (the
  platform identity), so their tests run in both places. The Cloud Run
  behavior is unverified until the deployed skeleton exists.
