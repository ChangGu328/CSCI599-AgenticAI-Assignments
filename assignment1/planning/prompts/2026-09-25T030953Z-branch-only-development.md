# Branch-Only Development Request

- Captured at (UTC): 2026-09-25T03:09:53.810196+00:00
- Source: project owner, current conversation user request.
- Capture mode: faithful English translation of Chinese input.
- Original message timestamp and identifier: unavailable; not inferred.
- Relevant milestone: M0 maintenance; applies to every later stage and requirement.
- Decision authority: explicit user instruction.

## Translated request

Before entering the next stage, add a new requirement to AGENTS.md: whenever
entering a stage or developing a new requirement, create a new branch and perform
the development on that branch. Changes to main must occur only through merging.
Never push to main.

## Agent interpretation and scope

Each new milestone or distinct requirement begins on a fresh named branch before
project file edits. The policy applies immediately to this documentation change.
Use a reviewed GitHub pull request and merge operation to update remote main;
never use Git push with main as a destination, including after a local merge.
Preserve the existing private repository, English records, and standalone A1 rules.
No application milestone or deployment is started by this policy change.

## Branch context

- Working branch: docs/a1-branch-only-workflow
- Starting remote main commit: 573d429bdf1e2361657ed491e1289c1adcfcaa14

This prompt snapshot is immutable after event registration. Corrections require
new linked records.
