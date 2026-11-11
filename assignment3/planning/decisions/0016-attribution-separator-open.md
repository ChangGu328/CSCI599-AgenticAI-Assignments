# ADR 0016: Separator in the Attribution Formats (Open)

- Captured at (UTC): 2026-11-11T10:34:15.115541+00:00
- Status: proposed; open. Not decided by the owner. The options below are the
  integrating agent's and grant no permission to act.
- Relevant milestone: M0 owner gate; must be settled before the first adapted
  file is written in M7 and before `PROCESS_LOG.md` is written in M10.
- Source: no owner instruction yet. Raised by the M0 review of the planning
  package (design note N4 in `../REQUIREMENTS.md`).
- Decision ID: D16.

## Context

The description prescribes two literal formats. The code attribution comment is
"Adapted from", a source URL, a separator, and a one-line rationale. The Process
Log attribution line is a path, a separator, and a description. In the handout
both separators are an em dash (U+2014).

The repository rule is that all text is strictly ASCII, checked in Python. The
M0 planning package therefore wrote both formats with space-hyphen-space, and
checks T-INT-01 and T-INT-02 enforced that. This deviates silently from a
literally specified format, against the local rule to read each clause literally
and assume the grader does too.

## Decision (proposed; the owner chooses)

- Option (a): exempt the attribution comment lines and `PROCESS_LOG.md` from the
  ASCII rule and write the exact em dash. The ASCII check then lists the exempt
  files explicitly, and every other file stays ASCII. In Python sources the
  comment is plain text; `chr()` is not needed because a comment is never
  executed.
- Option (b): keep the ASCII hyphen everywhere and state the substitution once in
  `PROCESS_LOG.md` and in the README.
- Until the owner decides, nothing uses either format: no adapted file and no
  Process Log exists yet. T-INT-01 and T-INT-02 enforce whichever separator the
  decision fixes, in 100 percent of lines.
- Recommendation: option (a), because a grader who compares against the literal
  format finds an exact match, and the exemption is narrow and checkable.

## Alternatives

- Leave the hyphen without a statement: rejected; it is the silent deviation the
  review found.
- Lift the ASCII rule for the whole repository: rejected; the rule exists because
  earlier non-ASCII characters slipped past a grep-based check.

## Consequences

- Grading risk: with option (b) a grader matching the literal format may flag
  the attribution lines (Code quality, documentation, and demo; academic
  integrity section). With option (a) the risk is a tool that mishandles UTF-8 in
  the exempt files; the check reads them as UTF-8 and allows only U+2014 beyond
  ASCII.
- Technical risk: option (a) needs the ASCII checks (`scripts/workflow.py`, CI,
  the ZIP check) to carry an explicit exempt list, and the root repository rule
  must allow the exception; that is a root change with its own branch and pull
  request. Option (b) needs no code change.
- `AGENTS.md` (Academic integrity) shows the hyphen form and points here until
  the decision is made.
