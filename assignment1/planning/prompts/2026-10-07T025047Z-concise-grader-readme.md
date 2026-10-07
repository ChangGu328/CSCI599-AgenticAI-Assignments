# Rewrite the README as a Concise Grader-Facing Document

- Capture time (UTC): 2026-10-07T02:50:47Z, before any README change.
- Source: owner chat instruction in an interactive Claude Code session. It included
  English passages that the owner pasted from the course handout.
- Acting agent: Claude Code with Claude Opus 5.5 (`claude-opus-5-5`).
- Capture mode:
  - the Chinese instruction is a faithful English translation;
  - the pasted handout passages are paraphrased here rather than copied, because the
    handout is external read-only material.
- Branch: `a1/m7-final-submission`, created from `origin/main` at `029b926`.
- Milestone: M7. Requirements: DOC-01, DOC-02, EXTRA-02, LIVE-01, QUALITY-01.

## Owner instruction (English translation)

First modify the README into a concise version for graders, with these parts:
- overview;
- setup and running;
- container;
- deployment;
- live URL;
- the three MCP servers and the reason for choosing the third;
- the three diagrams;
- a verification summary;
- cost;
- limitations;
- references.

It does not need the detailed history of each stage. At minimum it must satisfy the
pasted requirements.

## Pasted requirements (paraphrase of handout section 4.6 and the rubric lines)

The README must contain three diagrams, in ASCII, Mermaid, or images, adapted to the
actual implementation rather than copied from framework documentation.

1. **System architecture.** It shows:
   - the HTTP endpoint;
   - the agent state graph;
   - the MCP client wrapper;
   - each MCP server, named individually;
   - the LLM backend;
   - the checkpointer or memory layer;
   - request and response arrows between all components.
2. **Tool invocation flow.** It shows the path from user query to agent entry, LLM
   reasoning, tool selection, an MCP `tools/call` request, the MCP server response,
   LLM synthesis, and the final response. It needs a loop-back arrow to the reasoning
   step when another tool call is needed.
3. **Deployment topology.** It shows:
   - the local development environment, with Docker and either a local model or the
     same cloud model used in deployment;
   - the path from Docker image to Artifact Registry to Cloud Run service to live URL;
   - the annotated environment-variable flow, from the local `.env` for development
     to the shell variables passed to Cloud Run with `--set-env-vars`.

The README must also cover setup, run, deploy, and cost disclosure, and the three
diagrams must be present, accurate, and match the implementation.

## Effect

- The README is rewritten around the listed sections.
- Milestone-by-milestone history is removed from it. That history stays in
  `PROCESS_LOG.md`, the decision records, the milestone guides, and
  `planning/evidence/`, and the previous README remains in Git history.
- Each diagram is checked against the code before it is kept.
- No runtime or deployment change is authorized by this instruction.
