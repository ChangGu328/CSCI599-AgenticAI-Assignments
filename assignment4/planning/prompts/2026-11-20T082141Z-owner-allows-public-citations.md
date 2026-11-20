# The Owner Allows Public Citations Under the Personal-Data Rule

- Captured at (UTC): 2026-11-20T08:21:41Z
- Source: project owner, current conversation; a button reply in the desktop
  application.
- Capture mode: verbatim. The reply is the English label of a button. The agent
  wrote both the question and the label; the owner chose it.
- Capture note: the reply answers the question that the agent put in the
  next-step box at the end of the previous turn. It arrived after commit
  `42bd362` and shortly before this clock reading; its exact arrival time was
  not captured.
- Milestone: M0 (corrections before the merge); applies to every later
  milestone. Requirements: none directly; the personal-data rule of
  `AGENTS.md`.
- Authority: explicit user instruction, in answer to the agent's question.
- Working branch: `a4/m0-planning` at `42bd362`, with later evidence records
  not yet committed.

## Translated request

The agent's question, shown in the next-step box: "Treat public citations (URLs
of cited works, authors' names) as allowed?" The buttons were "Citations
allowed" and "Record exception". The owner's reply:

"Citations allowed"

Earlier the agent had written, in Chinese (translated): "The records hold 48
citation hits, such as public GitHub links of cited projects and authors'
names. I recommend stating that public citations are not personal data and
writing that into AGENTS.md, with nothing removed from the records; the
alternative is to record these citations as an exception."

## Agent interpretation

Explicit in the owner's reply:

- Public citations, the URLs of cited works and the names of their authors, are
  allowed.

Agent reading, not the owner's words:

- The personal-data rule of `AGENTS.md` protects personal data, not citations of
  published works. A citation may name the public URL of a cited third-party
  work and its author or publisher where the citation or an attribution needs
  it; contact details, profile pages and anything about a person beyond the
  citation stay forbidden.
- The 48 recorded citation hits stay; nothing is removed. The design-gate
  record's statement that personal names of authors are left out was not
  followed at two lines, which stay as citations.
- This is written into `AGENTS.md` and recorded as a decision record.

Not granted by the reply: the push or the merge of pull request 68, or any
other action.
