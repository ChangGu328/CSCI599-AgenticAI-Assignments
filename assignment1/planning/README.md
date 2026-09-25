# Planning and Traceability

This directory keeps the assignment's implementation plan, decision history, and
development records inside the eventual submission boundary. All text must be
English; translate non-English prompts explicitly before recording them here.

## Files and ownership

| Path | Purpose | Update method |
| --- | --- | --- |
| `MILESTONES.md` | Milestone intent and acceptance gates | Reviewed documentation edit |
| `REQUIREMENTS.md` | Rubric and submission traceability | Reviewed documentation edit |
| `TEST_PLAN.md` | Planned verification cases | Reviewed documentation edit |
| `REPOSITORY_SAFETY.md` | Agent-assisted quality and repository safety workflow | Reviewed documentation edit |
| `milestones.json` | Stable milestone definitions and dependencies; no status fields | Reviewed plan changes only |
| `STATUS.md` | Generated progress summary | `workflow.py status` |
| `decisions/` | Numbered architectural decision records | New or explicitly superseding record |
| `prompts/` | Material prompts or labeled English translations | Explicit sanitized capture |
| `events/` | Unique append-only JSON event files | Workflow utility |
| `evidence/` | Immutable English verification reports and snapshots | Workflow check and reviewed reports |

Generated status is not a substitute for evidence. A test log proves the result of
that test at that revision; it does not prove later changes are also correct.

## Routine commands

Run from the Assignment 1 directory:

```sh
python3 scripts/workflow.py check
python3 scripts/workflow.py status
python3 scripts/workflow.py record --kind decision --summary "Describe a verified decision in English"
python3 scripts/workflow.py run --label foundation-tests -- python3 -m unittest discover -s tests -v
```

Update a milestone using an existing assignment-relative evidence path:

```sh
python3 scripts/workflow.py milestone --id M0 --status complete --summary "Describe what passed" --evidence planning/evidence/foundation-verification.json
```

Use that path only after the report exists and reflects actual verification;
otherwise supply a real immutable report produced or reviewed during that
milestone, normally under `planning/evidence/`. Valid states are
`pending`, `in_progress`, `complete`, and `blocked`.
Do not mark complete until the acceptance gate has been met.

## What is and is not automatic

The workflow utility records safe metadata for commands routed through `run`: start
and finish events, a supplied English label, executable name, elapsed time, and exit
status. It deliberately omits raw command arguments, environment variables, stdout,
and stderr. Those streams remain visible to the person running the command but are
not automatically retained by the utility. Write and review a separate English
report when detailed output is needed, then link that report through `--evidence`.
Command records also include a Git revision and assignment-local dirty flag when
available, and SHA-256 hashes of current Python sources. Configuration and dependency
files are not part of that source hash map; include their hashes in milestone or
release reports when relevant.

The `check` command generates its own structured report in `planning/evidence/`.
Other `record` events preserve explicit summaries and optional evidence hashes.
Milestone states are derived from stable definitions in `milestones.json` plus
append-only milestone events. The `milestone` command adds an event; it does not
edit JSON status fields. The `status` command refreshes only the generated Markdown
view. It does not watch the desktop, capture every file edit, retrieve all AI
conversations, or observe commands run elsewhere.

At the end of a meaningful work unit, the developer must explicitly record changes,
decisions, external actions, and useful prompt excerpts that the recorder could not
observe. Keep the log proportional: record facts needed to reconstruct important
changes and failures rather than every keystroke.

## Evidence rules

- Record what actually happened, with a clear distinction between plan, attempt,
  failure, correction, and verified outcome.
- Use assignment-relative evidence paths and identify the relevant requirements,
  milestone, and Git revision when available.
- Do not rewrite a failed run as success. Correct an inaccurate event by adding a
  new explanatory event and retaining the original record.
- Referenced evidence includes a SHA-256 digest and must remain unchanged. Put a
  new result in a new report rather than modifying a referenced file. Mutable
  plans, ADR drafts, and generated status are not suitable immutable evidence;
  create a reviewed snapshot if they need to be attached to an event. Source
  documents may continue evolving independently of their recorded snapshots.
- Never give the recorder secret command arguments, credentials, personal chat
  histories, or raw authentication responses. The current utility rejects a limited
  set of known secret patterns; it does not comprehensively redact arbitrary logs.
  Review each report before committing.
- Keep source prompts in English, or clearly label an English translation. A
  paraphrase must not be represented as an exact quotation.
- Preserve externally adapted code attribution in code comments and the process
  log; a generic links list is insufficient for substantial source adaptation.
- Record observable model behavior, not hidden chain-of-thought.
- Keep small essential evidence in version control. Large or sensitive raw data
  belongs outside the submission; use a sanitized summary with enough detail to
  verify the relevant claim.

## Release linkage

The final evidence chain is:

```text
Requirement -> implementation -> verification run -> Git commit
            -> image digest -> Cloud Run revision -> submission ZIP checksum
```

GitHub workflow logs may expire. Preserve essential release evidence inside the
assignment or an appropriate private release artifact, and verify that the final
ZIP contains the evidence needed by the grader.

The final `PROCESS_LOG.md` is a concise human account built from these records. The
owner must write the required narrative and reflection in their own voice.

## Safe CI exports

```sh
python3 scripts/workflow.py export-evidence --destination .artifacts/ci-evidence
```

The destination must be new and inside `.artifacts/`. The exporter checks foundation
state, the Git index when available, ledger hashes, and every candidate JSON record
before writing any output. It copies only top-level event and evidence JSON files;
other documents remain in Git. It does not sanitize unsafe input into safe output:
it rejects the export instead. CI then scans the export with Gitleaks before upload.
See [the safety workflow](REPOSITORY_SAFETY.md) for the complete verification loop.
