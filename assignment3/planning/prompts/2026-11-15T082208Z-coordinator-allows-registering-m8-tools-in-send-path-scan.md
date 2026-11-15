# Coordinator Allows Registering the M8 Tools in the Send-Path Scan

- Captured at (UTC): 2026-11-15T08:22:08Z
- Message time: the reply arrived shortly before that clock reading, after
  the question this session sent at about 2026-11-15T08:20Z.
- Source: message from the coordinating agent session that started this side
  session. It is not typed by the owner, and the owner did not state this
  rule. It answers a question of this session.
- Capture mode: reviewed English summary of an agent message; the conditions
  are kept as written in substance.
- Relevant milestone: M8 (preparation).
- Authority: the coordinator relaxes its own conflict guard of the brief ("new
  files only"); it is not an owner decision and grants nothing beyond this edit.
- Working branch: `a3/m8-deployed-acceptance`.

## Context

The repository scan `tests/security/test_only_send_path.py` treats every
Python file under `scripts/` that is not listed in its `DEVELOPER_TOOLS` table
as service code. With the six new `scripts/m8_*.py` tools present, 37 of its
subtests failed, so the T-DOC-03 suite could not pass. This session asked
whether it may add the M8 tools to the table.

## Relayed answer

Yes, an append-only edit of `tests/security/test_only_send_path.py` is allowed
under these conditions:

1. Only entries are added, each with its reason: `DEVELOPER_TOOLS` for the six
   tools; `TOOL_EXEMPTIONS` ("starts programs" for `m8_common`, which runs
   gcloud; empty entries for the other five); `TOOL_IMPORTS` (`m8_common`); and
   `TOOL_HOSTS` (`api.telegram.org` for the owner-run second `getUpdates`
   consumer of fault drill F08). No existing entry and no rule changes.
2. The edit is a commit of its own, so that it is easy to merge or revert.
3. A conflict is expected: M7 extends the same file on `a3/m7-deploy` (ADR
   0071 point 4 there) with entries for `a3_supervisor` and `a3_web` and a new
   rule that lists one file. When `origin/main` is merged after M7 lands, both
   sets of entries are kept, M7's rule is not duplicated, and the full scan is
   run again.
4. The deployed send path stays untouched: `scripts/` is not in the image build
   context. The F08 tool reads the bot token from the owner's environment at
   run time and never prints, logs or stores it.
5. The relaxed rule is recorded in the change record: the coordinator allowed
   it, the owner did not state it, and it carries a grading risk: a reader may
   see a security scan widened; it is widened only for listed developer tools
   that are not deployed.

## Agent interpretation

- The edit adds table entries only; the scan's rules are unchanged, and
  every M8 tool is still held to the tool rules (no mail library, no Gmail
  address, standard library and listed imports only, listed hosts only).
- The F08 helper (`telegram-conflict` of `scripts/m8_fault_drills.py`) already
  reads the token from `M8_TELEGRAM_TOKEN` only, redacts it from every record
  and never prints it; that stays so.
- The registration patch is applied once all six tools exist, then the full
  suite runs, and the edit is committed alone.
