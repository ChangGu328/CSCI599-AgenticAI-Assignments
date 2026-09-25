# Process Log

Status: factual foundation notes only. This file is not submission-ready. The owner
must replace the pending narrative and reflection with their own English account
after the corresponding work occurs. Do not describe a planned API integration,
test, deployment, or learning outcome as completed.

## 1. AI Tools Used

- OpenAI Codex: used for assignment planning and the initial repository scaffold.
  Exact development model version has not been independently recorded in this log.
  Add a version only if it is available from the actual session record.
- Other AI tools: none recorded yet. Add every additional tool actually used.

The OpenAI runtime model proposed for the future agent is not yet an implemented
service dependency and must not be confused with development assistance.

## 2. Development Narrative

**Pending owner authorship: 200-300 words for this section.** Write a chronological
account in your own voice after completing the project. Describe material prompts,
what worked, failures or obstacles, corrections, and actual design decisions. Do
not submit these instructions as the final narrative.

Factual starting point on 2026-09-24:

- The owner had read the assignment and had no application implementation.
- The owner reported creating an empty local project directory and an empty private
  GitHub repository for all four semester assignments.
- The owner requested a self-contained Assignment 1 directory, English-only
  deliverables, an assignment-local `AGENTS.md`, and automatic workflow evidence.
- The current work establishes that foundation. Runtime implementation is pending.

Material prompt record:
[English translation of the bootstrap request](planning/prompts/2026-09-24-bootstrap.md).
This is a labeled translation of the user's Chinese request, not a verbatim quote.

Use [planning/events/](planning/events/), milestone evidence, and decision records
to establish the final chronology. External copied or adapted code and its source
URLs must also be disclosed here if introduced later. No such source adaptation is
claimed by these planning notes.

## 3. Verification Narrative

The foundation verification commands use Python 3.13:

```sh
python3 scripts/workflow.py check
python3 -m unittest discover -s tests -v
```

The presence of these commands is not proof of a passing run. Consult recorded
command outcomes and [planning/STATUS.md](planning/STATUS.md) for actual execution
evidence. Foundation verification does not test an LLM, genuine MCP traffic,
conversation memory, Docker runtime, or a live Cloud Run service.

The command wrapper records safe start/finish metadata and exit status. It does not
persist raw arguments, environment variables, stdout, or stderr. Detailed results
need a separate reviewed evidence report; a command's presence is not proof of its
contents or successful outcome.

After implementation, summarize the actual real-server checks, tool-selection
evaluations, memory isolation tests, injected faults, security checks, fresh-directory
reproduction, and cloud verification. Reference failures and fixes where relevant.
Retain enough evidence to distinguish a genuine protocol call from a test double.

Recorded foundation result: 18 standard-library tests passed locally and in an
assignment-only temporary copy. Ruff 0.16.9 checks, local documentation links,
ignore rules, and the pending runtime/deployment guards passed. The independent
review found malformed-record and nested-payload validation gaps; these were fixed
and covered by regression tests before the final verification. See
[the immutable foundation report](planning/evidence/foundation-verification.json).
These are factual verification notes, not the owner's final personal narrative.

## 4. What I Learned

**Pending owner authorship: 2-3 sentences.** Explain what the AI tools could not do
that you had to work out yourself. Use specific personal experiences from this
project. Do not invent a learning experience or use this placeholder as the final
reflection.
