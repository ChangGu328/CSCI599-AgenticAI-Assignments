# ADR 0013: Evidence-Based M4 Behavior Evaluation

- Status: accepted implementation choice within the owner-authorized M4 scope.
- Owner instruction: [start M4](../prompts/2026-09-30T022504Z-start-m4.md).
- Branch: `a1/m4-agent-behavior`.
- Starting revision: `415ea6b046353ef4c37d085202f0a5a7e7b9ea16`.
- Requirements: AGENT-01/02/03, QUALITY-01, OWNER-02/03/05/06/07/08/09.

## Context

The assignment rubric section 7.2 requires semantic tool selection, direct answers
when tools are unnecessary, and dependent multi-step calls. M3 established real
Filesystem, Open-Meteo, and Tavily connectivity and directed HTTP smoke tests. Its
prompts named tools and its metadata proved execution, not broad semantic accuracy
or that later arguments came from earlier tool results. M4 must supply separate
behavior evidence while retaining the production semantic model loop.

## Decision

Add an assignment-local evaluation module and an explicitly invoked verifier.
Use four natural development questions covering no-tool reasoning, a bundled-file
question, current official documentation research, and a public-city weather task.
Questions describe the information needed without naming tool implementations or
prescribing tool-call order. Expected paths and assertions belong only to the
evaluation suite, never to application routing or the production system prompt.

Run the production FastAPI app and its actual lifespan in a supervised process.
The verifier uses in-process ASGI requests with the same POST /chat request and
response contract. A transparent model and gateway observer forwards calls to the
real OpenAI provider and all three real MCP servers. It records model rounds,
arguments, and results only transiently for grading. It does not return canned
results, select tools, alter model messages, or expand production telemetry.
This tests the production application path but does not claim a loopback socket,
main.py launcher, container, or deployed endpoint test. Those boundaries have
separate M3, M5, M5C, and M6 acceptance.

Grade substantive observable behavior: zero tool calls plus the correct no-tool
answer; a genuine permitted file read plus a quotation matching the returned
note; a genuine search plus a bounded exact quotation and corresponding returned
official-source citation; and
weather coordinates matching a preceding geocode result from an earlier model
round, followed by an answer grounded in the returned date, labeled temperatures,
units, and attribution. Verify the graders with adversarial negative controls.
Finite criteria support these tasks; they are not a proof of arbitrary language
quality or a guarantee of full marks.

After development evaluation passes, freeze hashes of production application
sources, the entry point, dependency/runtime-pin inputs, evaluator and imported
helpers, bundled notes, model identity, and the accepted development report.
Verify that the report actually passed all online cases against those exact
inputs. Then have a separate agent author four new acceptance
questions without exposing them to runtime implementation. Execute them once as
held-out cases against that freeze. Validate the freeze before any provider call.
If a held-out failure guides implementation or grader tuning, preserve it as
regression evidence, create a new freeze, and require genuinely new acceptance
questions. Future cloud release validation still needs new unfamiliar variants.

## Usage, privacy, and evidence limits

Each explicitly invoked online suite permits four chats, up to four model calls
and three tool attempts per chat, 512 output tokens per model call, a 90-second
request deadline, and a 480-second supervisor deadline. Across a suite, allow at
most one actual Filesystem read, one geocode, one forecast, and one Tavily search.
Reject excess work with a recorded failure; never substitute another tool or
automatically retry a paid call. The initially planned two suites permit at most 32 model calls,
16,384 configured output tokens, two Tavily searches, and four weather calls.
Actual input tokens and costs depend on results; retain measured usage, and leave
unknown usage unknown. These caps are not an invoice or account spending limit.
If a demonstrated defect or missing diagnostic requires a new development run,
record its reason and preserve the prior attempt first. Each new run has the same
caps; its additional actual usage must be included in the cumulative disclosure.
The initial development failure is not acceptance evidence and remains immutable.

Reserve a new date-stamped evidence path before starting work. Validate paths,
suite data, freeze hashes, and settings before opening provider clients. Keep
secrets, raw replies, tool arguments/results, and hidden reasoning out of committed
reports. Retain only reviewed case identities, suite/runtime hashes, bounded
criteria, actual call counts and usage, statuses, safe error categories, and
verified process cleanup. Failed attempts remain immutable.

Offline mode validates suites and contracts without credentials or network calls.
Ordinary tests and CI exercise graders and verifier failures without paid services.
Preserve the real offline M3 MCP checks already in CI and reproduce the updated
assignment from a fresh assignment-only copy before delivery.

## Alternatives and consequences

- Extending production logs with raw tool content would expose unnecessary data;
  transient evaluation observers provide dependency and grounding evidence.
- Tool-name-only or nonempty-answer checks are insufficient for M4 acceptance.
- An extra model judge adds cost and its own judgment uncertainty. Use explicit
  task criteria, negative controls, and independent code/evidence review first.
- Reusing directed M3 prompts would not test natural semantic choices.
- No runtime prompt or routing change is assumed necessary. Fix demonstrated
  defects only, preserving the evidence and held-out boundary.

M4 does not complete M5 fault/security acceptance, M5C container verification,
M6 GCP setup/deployment, or M7 final submission and owner-authored reflection.
