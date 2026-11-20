# ADR 0025: The Ledger and the Check Are Hardened After the Pull Request 68 Review

- Captured at (UTC): 2026-11-20T08:13:38Z
- Status: accepted. Agent decision under the owner's instruction to fix the
  confirmed findings before the merge; the owner may change it.
- Milestone: M0 (corrections before the merge); applies to every later
  milestone.
- Source: [owner's reply](../prompts/2026-11-20T062031Z-owner-chooses-fix-pr68-findings-then-merge.md); review record
  `planning/evidence/m0-pr68-review-and-ci-20261120.json`; ADR 0010; ADR 0021.

## Context

The pre-merge review of pull request 68 found defects in `scripts/workflow.py`.
The worst: evidence was pinned by its digest without its content being checked,
so a pinned file that breaks a content rule made the check fail for good, since
fixing the file breaks the digest, deleting it reports it missing, and an event
must never be edited, renamed or deleted. The coordinator met it on 2026-11-20,
when ADR 0023 was pinned without its Technical risk line. The review also found
that the files an acceptance report cites skipped the refusal rules, that the
latest state of a milestone followed the order of file names, that event writes
were not atomic, that the check did not apply the location rules to the
evidence of events, that ten integrity guards had no test that failed without
them, and several minor defects, all listed in the review record.

## Decision

1. Content rules at pinning time: `record`, `milestone` and `check --record`
   refuse a file that would fail the rules ascii, secrets or json, or, for a
   decision or prompt record, the records rule apart from its link from the
   decision index.
2. The files an acceptance report cites meet every rule that `record` applies,
   at completion and in the check. Files that a pinned report cites stay pinned
   through it, also after a reopen.
3. The latest state of a milestone follows the chain of `previous`. An event
   stamped no later than a predecessor is a finding, and a clock that reads no
   later than the ledger tips is refused.
4. Events, the status page and check reports are written atomically. An
   interrupted write never leaves part of an event under an event name; the
   check names what it can leave and how to recover, and removing a file that
   holds no event is not a deletion of an event.
5. The check applies the location rules to the evidence of every event;
   absolute paths and paths with `..` are refused without being read.
6. Withdrawal of a pinned file: `workflow.py record --kind withdrawal
   --withdraws <event id> --path <path> --summary <reason>`. The earlier event
   stays; the check stops only the digest comparison of that one pin; the
   corrected file is pinned again by a new event and must pass the content
   rules. Withdrawal serves a file that breaks a content rule or holds data that
   must not stay, never a change of what a record says, and never a pin held by
   a milestone completion. First use: ADR 0023, by the events
   `20261120T081121586601Z-withdrawal-3b817ceed3` and
   `20261120T081134957660Z-decision-b0c33088ac`.
7. `check --base <revision>` also compares the ledger with the commit where
   HEAD and that revision meet, so that a deletion of the newest committed event
   shows; the push gate runs it against `origin/main`. The meeting point rather
   than the revision itself, because events that parallel pull requests merged
   into main after the branch forked are not deletions.
8. Smaller rules: strict JSON (no NaN, Infinity or repeated keys); forbidden
   file names in any letter case, `.envrc` included; a nested repository is a
   finding; the template-entry exemption of ADR 0021 holds only for the root
   `PROCESS_LOG.md`; `.gitattributes` stops line-ending conversion below
   `planning/`; the credential pattern for URLs accepts an empty user name,
   exempts only the placeholders `%s` and `%(`, allows schemes of at most 32
   characters and runs only on text that holds `://`; `record`, `run` and
   `check --record` refuse a directory without `planning/milestones.json`;
   identifiers match only whole values; every option that the instructions name
   for `workflow.py` is tested to exist; decision and prompt records are pinned
   only by events of their own kind.
9. Not adopted now, with reasons in the dispositions record: an allowlist for
   the secret rule, a narrower independence pattern, and a rule that every
   evidence file is referenced by an event.

## Alternatives

- Keep every pin absolute: one malformed record would block every later check
  and run of the workflow, and a pinned credential could never be removed.
- Delete the uncommitted event that pinned the malformed file: forbidden by the
  instructions and invisible to the check, so the ledger would no longer show
  what happened.
- Supersede a malformed record and exempt superseded records from the format
  rules: weakens the records rule for every superseded record.

## Consequences

- Grading risk: none directly; `workflow.py`, its tests and `planning/` are not
  in the submission archive (ADR 0016). Indirectly favorable: one malformed
  record can no longer block the checks for the rest of the project.
- Technical risk: withdrawal is a new way to release a pin. It is bounded: one
  pin per event, a recorded reason, never a pin of a milestone completion, the
  withdrawn file still judged by the content rules, and every refusal tested.
  The tests grew from 145 to 228, and removing any one of the guarded checks now
  fails a test.
