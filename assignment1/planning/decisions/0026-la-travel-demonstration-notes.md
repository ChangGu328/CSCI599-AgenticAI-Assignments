# ADR 0026: Los Angeles Travel Demonstration Notes

- Status: accepted by the owner. The owner chose the agent's proposed design, and the
  agent made the implementation choices below. Acceptance requires the renewed checks
  listed under Consequences.
- Owner prompts: [recommendation request](../prompts/2026-10-07T003234Z-filesystem-notes-recommendation.md)
  and [adoption and redeployment](../prompts/2026-10-07T003234Z-adopt-la-travel-notes.md).
- Decision snapshot: [travel notes decision](../evidence/la-travel-notes-decision-20261007.json).
- Branch: `feat/a1-la-travel-notes` from `origin/main` `6a846ab`.
- Requirements: MCP-01, MCP-02, AGENT-01, AGENT-03, DOC-01, DOC-02, LIVE-01, EXTRA-02.
- Revises the note content chosen in [ADR 0011](0011-three-mcp-runtime-integrations.md).
  It keeps every Filesystem boundary from ADR 0011 and
  [ADR 0014](0014-m5-native-safety-acceptance.md).

## Context

The Filesystem MCP served three short notes about this project's own implementation:
session memory, MCP tool contracts, and HTTP validation. A grader is unlikely to ask
about them, and their content had no link to the weather or search integrations. The
file tool could therefore show only a quotation, never a reason to combine tools.

The owner asked for notes with practical meaning to improve the demonstration and
adopted the agent's proposal of a fictional trip plan set in the Los Angeles area.

## Decision

1. **Notes.** `data/notes/` holds four original, fictional notes that form one plan:
   - `la-trip-itinerary.md`: Day 1 to Day 4 in Santa Monica, Los Angeles, Pasadena,
     and Long Beach, each day with an outdoor plan and an indoor backup;
   - `la-trip-packing-guide.md`: packing rules keyed only to forecast fields the
     weather tool returns (daily maximum and minimum temperature, maximum
     precipitation probability, weather code, sunrise, and sunset);
   - `la-trip-budget.md`: planned spending per day, a 1000-dollar limit, and a
     50-dollar reserve, for arithmetic after a read;
   - `la-trip-open-questions.md`: hours, tickets, transit lines, and events that need
     current web information.
2. **Content rules.**
   - Days are relative (Day 1 is the first day), so the plan always falls within the
     seven-day forecast range.
   - Only public cities and well-known venues appear; there are no addresses, contact
     details, or personal data.
   - Pasadena is named as Pasadena, California, because the geocoder's first candidate
     for "Pasadena" is in Texas. This demonstrates choosing a candidate by region.
   - The notes are ASCII English and state that they are fictional demonstration data.
     They phrase rules as reference data, not as instructions to the assistant.
3. **Tool description.** The Filesystem tool now describes the notes as a fictional
   four-day Los Angeles trip plan and names their four parts. The model sees only the
   file names in the schema `enum`, so the description tells it what each file holds.
4. **System instruction.** The tool-enabled instruction:
   - adds the trip-planner role and names the trip-plan notes;
   - asks the model to read the relevant note first when a question depends on the
     plan;
   - for trip weather, asks it to geocode the city the note gives rather than a venue
     and to choose the candidate whose region and country match.

   The no-tool instruction for `A1_MCP_MODE=off` is unchanged. Nothing adds keyword
   routing, an answer template, or a call budget.
5. **Evaluation inputs.** Every case that quoted a removed note now quotes a sentence
   from a current note:
   - the development suite's file case;
   - the regression suite's file case;
   - the `verify_m5` file case.

   The regression suite's other three cases still replay the exposed ADR 0018 held-out
   suite verbatim. Its file case cannot be replayed, because its source note no longer
   exists, and its test records that exception. The live verifier's unfamiliar note
   question becomes a trip-weather chain: a note read, a geocode, and a forecast.

## Alternatives

- **Keep the implementation notes.** This is lowest risk, but it does not meet the
  owner's goal.
- **Original course study notes** (ReAct, MCP, RAG) with a reading list to search.
  These would keep the "course assistant" role but could not chain with the weather
  integration. The cost is the same.
- **Fixed trip dates.** These read more naturally, but the forecast covers only seven
  days, so a dated plan would fail during grading weeks later.
- **A prompt-injection note in production data**, to demonstrate T-SEC-04. Rejected:
  injection is covered by isolated tests, and production data should not mislead graders.

## Consequences

- `data/notes`, `app/agent.py`, and `app/mcp_gateway.py` are in the ADR 0013 freeze.
  Acceptance therefore requires:
  - a new development run and a new runtime freeze;
  - an independently authored held-out suite, executed once;
  - renewed native M5 acceptance;
  - an M5C container rebuild and acceptance;
  - a redeployment with `deploy.sh` and a fresh live acceptance on the public URL.
- Historical reports that name the old notes stay unchanged. Their note names now
  describe a superseded data set.
- The evaluator's file grader still checks a single exact quotation. Combining tools
  across servers is demonstrated by the live chain question and is described in the
  README; the four-category evaluator does not grade it.
- Graders can try the trip questions listed in the README. Answers about current hours,
  prices, or weather depend on live providers.
