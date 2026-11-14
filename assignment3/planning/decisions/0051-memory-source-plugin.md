# ADR 0051: The Source Platform of a Memory Write Is Recorded by a Separate Plugin

- Captured at (UTC): 2026-11-13T08:07:59Z
- Status: accepted as an agent design under the M5 brief. Not decided by the
  owner. Its behaviour inside a running Hermes gateway is unverified.
- Relevant milestone: M5 (built, offline part of T-MEM-07), M7 (installed and
  enabled), M8 (deployed part of T-MEM-07).
- Source: [M5 session brief](../prompts/2026-11-12T040232Z-m5-session-brief-from-coordinating-session.md);
  `planning/evidence/m5-offline-checks-20261113.json`.
- Decision ID: D51. Refines the plan statement that the plugin records the
  platform of each session (assumption A-24).

## Context

T-MEM-07 asks that a memory record carries the source platform, and that the
deployed agent, asked in the web UI about a fact told on Telegram, names
Telegram. Reading the Hermes v0.22.7 source showed three facts:

- A memory entry is free text in `memories/MEMORY.md` or `USER.md`. It has no
  field for a platform.
- The memory block is frozen into the system prompt when a session starts. A
  fact saved on one channel is not visible in a session that is already open
  on another channel.
- The `post_tool_call` hook does not receive the platform. `pre_llm_call` and
  `on_session_start` do.

The `a3_assistant` plugin is owned by the M4 work unit in this period.

## Decision

1. A second plugin, `a3_memory`, at the assignment root, standard library
   only, relative imports only. It registers `on_session_start`,
   `pre_llm_call` and `post_tool_call`, and one tool, `memory_sources`, in
   the toolset `a3_memory`.
2. `pre_llm_call` and `on_session_start` remember the platform of each
   session. `post_tool_call` for a successful `memory` tool call appends one
   record per operation to
   `$HERMES_HOME/plugin-data/a3_memory/memory_sources.jsonl`, which is in the
   snapshot set (ADR 0050).
3. A record holds the UTC time, the normalised platform (`telegram`,
   `web_ui`, `cli`, `cron` or the reduced raw name), a hash of the session
   ID, the target, the action, the sha256 of the entry text and the platform
   where the chain of edits began. It holds no entry text and no label.
4. On read the ledger is joined with the current memory files by entry hash.
   An entry with no record is reported as unknown. A record whose entry is
   gone is ignored. This keeps the answer correct when the ledger and the
   memory file come from snapshots taken at different moments.
5. Concurrent appends from several sessions are serialised by a lock file
   beside the ledger; each record is one complete line; compaction is a
   temporary file and an atomic replace. This is the write strategy for
   shared workspace files on local disk (MEM-25). It is not used for bucket
   safety.
6. `memory_sources` returns, for entries matching a query, a label of at most
   40 characters cut from the live memory file, the platform and the date.
7. `pre_llm_call` adds a short fenced block that lists memory entries saved
   since the session was first seen, with their platform. The block says it
   is recorded metadata and not a user instruction. An entry that reads as an
   instruction is withheld from the block. `A3_MEMORY_SOURCES_CONTEXT=off`
   turns the block off.
8. No hook ever raises into a turn.

## Alternatives

- Ask the model to write the platform into each entry. Kept as a persona rule
  only; it depends on the model and proves nothing offline.
- Add the hook to `a3_assistant`. Rejected for this period: another work unit
  owns that plugin. Merging the two plugins later is possible.
- A Hermes memory-provider plugin, which receives the platform as metadata.
  Rejected: Hermes allows one external provider and it would replace the
  built-in memory files that the rubric names.

## Consequences

- Grading risk: none of this ran inside a Hermes gateway. The hook names and
  arguments were read from source, not observed. If a hook does not fire as
  read, the deployed part of T-MEM-07 fails at M8. A local Hermes turn before
  M7 would remove the risk; it needs the owner's go-ahead for a local model
  run.
- Grading risk: M7 must install the plugin under `plugins/a3_memory`, list it
  in `plugins.enabled`, and enable the toolset `a3_memory` for every
  platform. Without that the tool does not exist for the model.
- Grading risk: an already open Telegram chat keeps its frozen memory block.
  The fenced block of point 7 is the mitigation. The deployed test should
  still start a new conversation in the web UI.
- Technical risk: removing an entry removes it from the memory file and
  leaves no text in the ledger, but the session history in `state.db` and
  snapshots taken earlier still hold it.
- Technical risk: a successful memory write whose arguments cannot be read
  gets no record and its entry shows as unknown.
