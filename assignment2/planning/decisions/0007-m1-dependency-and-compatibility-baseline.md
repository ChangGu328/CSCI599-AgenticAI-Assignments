# ADR 0007: M1 Dependency and Compatibility Baseline

- Captured at (UTC): 2026-10-25T10:41:40.173932+00:00
- Status: agent decisions within the authorized M1 scope. The owner may amend
  them. Items marked "pending live verification" are not yet verified.
- Relevant milestone: M1; requirements ROUTE-01, ROUTE-08, MCP-06, SUB-03, SUB-04,
  SEC-01.
- Item 6 is superseded by [ADR 0008](0008-firestore-checkpointer-correction.md):
  its license claim was wrong, and the checkpointer choice is reopened.
- Live verification update: the items marked "pending live verification" passed
  (model IDs, json_schema structured output on all three providers). See
  `../evidence/m1-completion-20261025.json`.
- Source: [start M1](../prompts/2026-10-25T102453Z-start-m1.md).
- Evidence: `../evidence/m1-offline-probes-20261025.json` and
  `../evidence/m1-dependency-audit-20261025.json`.

## Decisions

1. **Packaging.**
   - uv 0.12.18 (the Assignment 1 version) and Python 3.13.15.
   - `pyproject.toml` pins every direct dependency with `==`, and `uv.lock`
     records the full resolution.
   - `requirements.txt` is exported from the lock with every transitive pin and
     SHA-256 hashes (156 packages). It includes RAGAS, so it pins every framework
     in handout Section 3.1, and it is the file the container installs (handout
     Section 4.2).
   - `tests/app/test_requirements_pins.py` checks that the three files agree.
2. **Version constraints found by resolution and import probes:**
   - `openai==3.3.0`: `ragas` 0.4.3 needs `instructor`, whose latest release
     needs `jiter<0.15`. `openai` 3.4 and later need `jiter>=0.16`, so 3.3.0 is
     the newest compatible release.
   - `anthropic==1.17.0`: `langchain-anthropic` 1.7.6 requires `anthropic<2.0`.
   - `mcp==1.30.0`: `langchain-mcp-adapters` 0.3.2 requires `mcp<2.0`.
   - `langchain-community==0.4.1`: `ragas` 0.4.3 imports
     `langchain_community.chat_models.vertexai`, which 0.4.2 removed. With 0.4.2,
     RAGAS failed to import.
3. **Anthropic request shape.**
   - Never send `temperature`, `top_p`, or `top_k`. Since API version 2026-10-21
     any of them is rejected, and Claude Sonnet 5.5 rejects non-default values on
     earlier versions. An offline probe confirms that the payload of
     `ChatAnthropic` carries none of them.
   - Structured output uses `method="json_schema"`, because forced tool choice
     returns a 400 on Claude Sonnet 5.5 (pending live verification).
4. **Model IDs.** The candidates come from the handout (`gpt-6-sol`,
   `gemini-3.8-flash`) and from Anthropic's current catalog for "Claude Sonnet,
   current release" (`claude-sonnet-5-5`). All three are pending live verification.
5. **Chroma.** Embedded `PersistentClient` only, anonymized telemetry off, cosine
   space, and no default embedding function, since the project supplies its own
   embeddings. The offline probe confirmed persistence across a separate process.
6. **Durable state (D3).**
   - Implement a LangGraph checkpoint saver on Google's official
     `google-cloud-firestore` client (Apache-2.0).
   - Verify it with LangChain's official `langgraph-checkpoint-conformance` suite
     (MIT). The suite ran against `InMemorySaver` on these pins: 58 base tests, all
     passing.
   - The community `langgraph-checkpoint-firestore` package was rejected. Its
     package metadata declares no license, and it has a single maintainer, which
     makes it an integrity and supply-chain risk for a graded submission.
   - A live Firestore write/read/transaction probe is pending (emulator or
     project).
7. **Advisories.** pip-audit reports 9 entries: 6 advisories in chromadb,
   diskcache, and ragas. None has a fixed version, and none is reachable in this
   design (Chroma's HTTP server is never run; RAGAS and diskcache run only offline
   evaluation). They are listed in `security/dependency-advisories.json`.
   `scripts/dependency_audit.py` fails on any:
   - unreviewed advisory;
   - newly fixable advisory;
   - reachable entry;
   - stale entry.

   `tests/app/test_dependency_guards.py` keeps the code paths unreachable.
8. **Test layout.** Standard-library foundation tests stay in `tests/` and run
   with `python3 -m unittest`. Application tests live in `tests/app/` and run
   with pytest in the locked environment.

## Alternatives considered

- **A separate evaluation requirements file without RAGAS in the image.** This
  would shrink the deployed attack surface. It was rejected because the handout
  asks for every framework pinned in `requirements.txt` and shows the image
  installing that file. The RAGAS advisory is unreachable in the service.
- **Pinecone instead of Chroma.** It would avoid the chromadb advisories, but it
  adds an external service, a key, and a startup failure mode. D4 stays with
  embedded Chroma.
- **Cloud SQL with the official Postgres checkpointer.** It is more mature, but it
  contradicts the owner's Firestore choice (D3) and adds a standing cost.

## Consequences and risks

- `openai` is held at 3.3.0 until RAGAS or instructor relaxes the `jiter` bound.
  If the GPT model needs a newer SDK feature, the live probe will show it.
- The audit allowlist must be re-reviewed whenever a pin changes, and before
  release.
- M1 cannot complete until:
  - the owner provides `assignment2/.env` with the four keys, for the live
    probes;
  - a Firestore target is available, either the local emulator (a gcloud
    component install) or a database in the owner's project (a cloud action).
