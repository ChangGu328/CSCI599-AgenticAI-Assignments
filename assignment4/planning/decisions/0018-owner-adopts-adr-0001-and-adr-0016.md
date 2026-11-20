# ADR 0018: The Owner Adopts ADR 0001 and ADR 0016

- Captured at (UTC): 2026-11-20T00:01:15Z
- Status: accepted. Owner decision: the owner answered "Adopt both" to the
  question "Adopt ADR 0001 and ADR 0016 as proposed?". What each adoption covers
  in practice is the agent's reading, listed in the Decision section.
- Accepts: ADR 0001, 0016
- Milestone: M0; ADR 0001 applies to every later milestone, ADR 0016 is
  enforced by the release build in M12.
- Source: [adoption](../prompts/2026-11-20T000115Z-adopt-adr-0001-and-adr-0016.md).

## Context

ADR 0015 accepted records 0002 to 0014 and left two proposals open: ADR 0001
(the workflow of Assignments 1 to 3 carried over as a process, with the
changes for Assignment 4 and the origin of each priority) and ADR 0016 (what
the submission archive contains). The test plan and the submission checklist
were already written to both. The agent asked whether to adopt them as
proposed, and the owner chose "Adopt both".

## Decision

Owner decision: ADR 0001 and ADR 0016 are adopted as proposed.

Agent reading of what the adoption covers:

| Record | Adopted | What follows |
| --- | --- | --- |
| 0001 | The eight kept workflow items (planning package, requirement IDs with checks, decision and prompt records, the append-only ledger, a branch per milestone with the owner asked before every push, pull request and merge, checks before every commit and merge, an independent acceptance pass, a final audit with a reproducible archive); the table of changes for Assignment 4; the table of the origin of each priority | The four priorities marked "to be reconfirmed" (full marks over the deadline, risk at every decision, degrade and report, never narrow a capability) are read as reconfirmed for Assignment 4 by this general adoption, not restated in the owner's words. The three priorities the agent proposed (the literal reading, depth over breadth with the claim rule, grading from the grader's seat) are adopted. |
| 0016 | The source is submitted as an archive built from one commit by a release script, never as a repository link. The archive holds the application and its tests, the evaluation harness, the task sets, the attack suite and their result and trace files, the deployment configuration, README.md with the map, the report as Markdown and PDF, the slides as PDF with their source, PROCESS_LOG.md, the lock file and a manifest. It leaves out AGENTS.md, planning/ and scripts/workflow.py with its tests. | No deliverable refers to a path under planning/ or to AGENTS.md. Every result, trace and log a deliverable cites lives in the application tree, for example under evals/; the ledger may pin digests of those files. The release script fails on a cited path missing from the archive and on an excluded path inside it. The similarity comparison with the earlier submissions runs on the archive. The video is uploaded as its own file; the slides, the report and the process log too when the upload page allows it. |

Not covered by this decision: the due date (ADR 0011); the owner's review of
the paper storyboard; the Academic Integrity template; whether milestones.json
gains exit lines for the screens that ADR 0017 added; the push of the branches
and their pull requests; any cloud resource or paid call.

Effect on M0: two of its open items are settled. The due date, the storyboard
review and the template remain, then the acceptance report of M0.

## Alternatives

- Item-by-item answers or changes to either record: offered by the button
  "Discuss first"; the owner adopted both.
- For the archive, shipping the planning directory, with or without the
  instruction file: weighed in ADR 0016 and not chosen.

## Consequences

- Grading risk: (a) The two process documents that share section order and
  passages with Assignment 3 (fact E-13) are not in the submission, which
  lowers the risk that a similarity check flags the archive as a continuation.
  The graders do not see the planning records, which the rubric does not
  reward. The new risk is a figure in the report whose trace is not in the
  archive; the release check of ADR 0016, item 5, and its rows in the test plan
  guard against it. (b) The four reconfirmed priorities rest on a general
  adoption; if the owner did not mean to reconfirm one of them, the plan
  changes with a new record.
- Technical risk: low. The release script needs an exclusion list and a check
  of cited paths, both already planned (M3 release-builder skeleton, M12
  release). Evidence a deliverable cites must be written into the application
  tree from M3 on, not only under planning/evidence.
