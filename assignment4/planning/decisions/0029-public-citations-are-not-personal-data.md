# ADR 0029: Public Citations Are Not Personal Data Under the Repository Rule

- Captured at (UTC): 2026-11-20T08:22:04Z
- Status: accepted. Owner decision; the wording of the rule is the agent's under
  that decision.
- Milestone: M0 (corrections before the merge); applies to every later
  milestone.
- Source: [owner's reply](../prompts/2026-11-20T082141Z-owner-allows-public-citations.md); third-party names review
  `planning/evidence/m0-third-party-names-review-20261120.md`; ADR 0010.

## Context

`AGENTS.md` forbids account names, email addresses, university identifiers,
phone numbers and other real personal data in any file. The pre-merge review of
pull request 68 found citations in the records that name individual accounts or
authors: the third-party names review counts 48 hits of 29 names in 7 files,
47 of them in recorded evidence or decision files, which cannot change. The
design-gate record also states that personal names of authors are left out, yet
two remain. Read literally, the rule would also forbid the attribution lines
that the handout requires for adapted code (ADR 0010), whose URLs often name an
individual account.

## Decision

The owner decided that public citations are allowed. A citation is not personal
data under the rule: the public URL of a cited third-party work, and the name of
its author or publisher where the citation or an attribution needs it, may
appear in records, comments, the README and the slides. Cite by title, publisher
and URL. Never record a person's contact details, a profile page or anything
about a person beyond the citation. The recorded citations stay as they are.

## Alternatives

- Keep the literal reading and record an exception for the 48 hits: the
  exception would also have to cover every future attribution line that the
  handout requires.
- Remove the names: impossible for recorded files without a withdrawal each, and
  it would weaken the citations that the design gate rests on.

## Consequences

- Grading risk: favorable. The handout's attribution of adapted code and the
  citations behind the design gate no longer conflict with a repository rule.
- Technical risk: a broader reading could let personal data in under the name of
  a citation; the rule limits it to the citation of a published work and names
  what stays forbidden.
