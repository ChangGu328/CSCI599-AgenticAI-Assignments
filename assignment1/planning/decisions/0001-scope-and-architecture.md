# ADR 0001: Assignment Scope and Proposed Architecture

- Date: 2026-09-24
- Status: accepted for scope; technology versions and integrations remain provisional
- Related milestones: M0-M7
- Related requirements: MCP-01 through MCP-03, AGENT-01 through AGENT-03,
  MEM-01 through MEM-04, EXTRA-01, OWNER-01, OWNER-02

## Context

The course requires a real tool-using agent, at least two MCP servers, native
session memory, and a live Google Cloud Run deployment. The full rubric includes a
third MCP server. The owner has OpenAI API access and GCP resources, may use a
personal cloud server, and wants one private GitHub repository for four assignments.

The owner has created the project root and reported an empty private GitHub
repository. This bootstrap creates the foundation only. No runtime integration or
cloud deployment is established by this record.

## Decision

1. Use one private semester repository with independently deliverable assignment
   directories. Assignment 1 contains every runtime, testing, build, documentation,
   and submission dependency it needs. Root automation may delegate to it.
2. Build one course-resources research agent. Use FastAPI and LangGraph with an
   OpenAI cloud model, subject to a compatibility spike before selecting versions.
3. Use three real separately configured MCP servers: Filesystem for bundled notes,
   Tavily Search for current web information, and a student-authored read-only
   SQLite catalog server for structured resource lookup.
4. Let the model select tools semantically, answer without tools when appropriate,
   and loop for dependent multi-step tasks. Never simulate the production protocol.
5. Use a framework-native in-memory checkpointer with `session_id` mapped to
   `thread_id`. Create it once per application process. Cross-instance durability
   is outside the assignment requirement.
6. Deploy to Cloud Run using a slim multi-stage image and a non-root runtime. Install
   local MCP executables during the build. Prefer an accessible virtual environment
   such as `/opt/venv` over dependencies under `/root`.
7. Record a source revision, dependency locks, image digest, Cloud Run revision,
   verification references, and final archive checksum for release traceability.
8. Do not add a frontend, multi-agent runtime, persistent cloud database, or personal
   server unless a later verified requirement justifies the extra scope.

## Compatibility questions for M1

The earlier planning discussion reported that the legacy LangChain MCP adapter
repository had been archived and that MCP SDK versions had changed. Those claims
were researched during planning but have not been reverified in this scaffold.
Treat them as reasons to perform compatibility checks, not as current dependency
facts or permission to install an arbitrary latest release.

Check official sources, run bounded experiments, then record and lock a compatible
combination. Select the actual OpenAI model after account availability, tool-calling
behavior, cost, and adapter compatibility are verified. Tavily credentials and
availability also need confirmation. Any replacement server must retain genuine
MCP coverage and receive a new or superseding decision record.

## Alternatives considered

- OpenAI Agents SDK or Google ADK: allowed by the course, but LangGraph aligns with
  the recommended teaching path and makes state and control flow explicit.
- Two MCP servers: covers the minimum but not the additional-server rubric weight.
- Another third-party third server: feasible, but a small read-only catalog provides
  clear functionality, deterministic fixtures, and a useful multi-step dependency.
- A separate personal server: unnecessary for the proposed local subprocess and
  remote-search arrangement, and it cannot replace the required Cloud Run service.
- Durable external memory: unnecessary for the grading scope and adds operational
  and privacy complexity.

## Consequences

The design can demonstrate all rubric categories with a compact service. A local
Node runtime is needed for Filesystem MCP; the custom catalog server adds a small
Python subprocess and bundled SQLite data. Tavily adds an external credential.
Both subprocess lifecycle and remote transport errors need deliberate testing.

The model, adapter, SDK, transports, and deployment settings remain provisional
until verified. Planned diagrams must be revised to match the actual implementation.
An instance limit does not justify claiming durable or globally consistent memory.

## Sources and evidence

- Course handout sections 2-7, read as requirement evidence.
- [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview)
- [Native memory](https://docs.langchain.com/oss/python/langgraph/add-memory)
- [Legacy adapter repository](https://github.com/langchain-ai/langchain-mcp-adapters)
- [LangChain MCP integration](https://docs.langchain.com/oss/python/langchain/mcp)
- [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/)
- [Filesystem server](https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem)
- [Tavily MCP](https://docs.tavily.com/documentation/mcp)
- [Bootstrap request translation](../prompts/2026-09-24-bootstrap.md)

These source links support subsequent verification; this record does not claim the
remote pages were freshly checked during the scaffold work.
