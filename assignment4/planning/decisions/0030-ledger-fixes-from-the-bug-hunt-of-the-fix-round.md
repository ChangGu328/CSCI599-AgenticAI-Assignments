# ADR 0030: Ledger Fixes From the Bug Hunt of the Fix Round

- Captured at (UTC): 2026-11-20T13:18:26Z
- Status: accepted. Agent decision under the owner's instruction to fix the
  confirmed findings before the merge; the owner may change it.
- Milestone: M0 (corrections before the merge); applies to every later
  milestone.
- Source: [owner's reply](../prompts/2026-11-20T062031Z-owner-chooses-fix-pr68-findings-then-merge.md);
  verification record `planning/evidence/m0-fix-round-verification-20261120.json`;
  ADR 0025.

## Context

An independent bug hunt of the ledger tool as ADR 0025 changed it (two
reviewers, two skeptics per finding) confirmed two major and seven minor
defects, with one contested and one unverified. The skeptics who then checked
the fixes found four of them incomplete and two further gaps. The worst: a file
that a completed milestone cites could never be corrected; a completion that
pinned a decision record would break the test suite for good; on Python 3.14 a
directory that cannot be searched was skipped in silence; and in a Git work
tree an untracked directory that Git cannot open passed in silence.

## Decision

1. Replaced completions: a pin of a milestone completion, and a citation of its
   acceptance report, can be withdrawn once a later event of the same milestone
   along the chain, a reopen or a newer completion, has replaced that
   completion (`record --kind withdrawal --withdraws <event> --path <path>`, and
   `record --kind withdrawal --cited-by <report> --path <path>`). The latest
   completion and the citations of its report stay unreleasable. A citation is
   matched in normalized form and stored as the report spells it.
2. Record kinds: `record` and `milestone` refuse a decision record or a prompt
   record as the evidence of an event of any other kind.
3. Leftovers: a `.partial` file in any searched directory is named with its
   remedy and ignored by Git; removing a committed file that holds no event,
   also when Git reports the removal as a rename, is not a deleted event.
4. Clocks: a clock behind the ledger tip is refused with the tip named; the
   check warns, without failing, about an event stamped later than its clock.
5. Pin time: the refusal of a used decision number does not depend on the order
   of the names; an acceptance report is refused, by any event, while one of
   its citations breaks the citation rules of a completion.
6. Names and JSON: only the exact name `.env.example` is exempt from the
   environment-file rule; a `.gitleaksignore` file is a forbidden name; strict
   JSON refuses numbers that overflow and unpaired surrogates; the tool never
   writes an event or a check report that the check would refuse, so a branch
   name that is not UTF-8 is stored with backslash escapes and a `--base` value
   that is not UTF-8 is refused.
7. Directories: an entry that cannot be examined names its directory on every
   interpreter (os.lstat and its error number), and only a missing path is
   skipped; an untracked directory that `git ls-files` cannot open is a finding,
   its warning read in the C locale; a directory that replaced a tracked file is
   a nested repository when it holds a `.git` entry, and otherwise its files are
   read.
8. Scanner parity: the URL pattern of the ledger exempts a single printf verb
   and a Windows variable, as the scanner's allowlist does. The shapes and paths
   that the scanner's built-in allowlist drops while the ledger reports them are
   listed in `.gitleaks.toml` and `AGENTS.md` as a known limitation, with a
   parity sample for each listed path shape. The list holds the gaps known so
   far and may be incomplete; no second history scanner is built.
9. Limits kept: on Python 3.14 a directory that cannot be searched and holds a
   required path or pinned evidence is reported as a missing file rather than an
   unreadable one, while the check fails on every interpreter; and a directory
   whose `.git` entry Git would not treat as a repository is still reported as a
   nested repository, which errs on the safe side.

## Alternatives

- Keep completion pins unreleasable: a credential that a completed milestone
  cites could never be removed.
- Relax the record-kind test instead of refusing at pin time: the ledger could
  then hold a pin that the test suite rejects for good.
- Build a history scanner with the ledger's own patterns: a second scanner to
  maintain, while the staged check before every commit already catches what the
  scanner's allowlist drops.

## Consequences

- Grading risk: none directly; the tool and `planning/` are not in the
  submission archive (ADR 0016). Indirectly favorable: one malformed record can
  no longer block the checks, and the scans fail closed in more cases.
- Technical risk: releasing the pins of a replaced completion is a new path. It
  is bounded, never the latest completion, and tested. The tests grew from 228
  to 265 and pass on Python 3.12, 3.13 and 3.14.
