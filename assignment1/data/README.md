# Bundled trip-planning notes

The Markdown files in `notes/` are fictional demonstration data written with AI
assistance for this assignment
([ADR 0026](../planning/decisions/0026-la-travel-demonstration-notes.md)). Together they
form one four-day Los Angeles trip plan, so a single question can combine the
Filesystem, Open-Meteo, and Tavily integrations. They are not a real person's plan,
booking, or budget, and they contain no addresses, contact details, or personal data.
The places they name are public cities and well-known public venues.

| Note | Content | Typical companion tool |
| --- | --- | --- |
| `notes/la-trip-itinerary.md` | Day 1 to Day 4 in Santa Monica, Los Angeles, Pasadena, and Long Beach, each with an outdoor plan and an indoor backup | Open-Meteo, to geocode a day's city and get its forecast |
| `notes/la-trip-packing-guide.md` | Packing rules keyed to the daily forecast fields the weather tool returns | Open-Meteo forecast for the day in question |
| `notes/la-trip-budget.md` | Planned spending per day and a budget limit with a reserve | None; the model does the arithmetic |
| `notes/la-trip-open-questions.md` | Opening hours, tickets, transit lines, and events that need current information | Tavily search |

The trip has no fixed dates. Day 1 is the first day of the trip, which keeps every
day within the weather tool's seven-day forecast range whenever the plan is used.

The application creates a temporary read-only snapshot containing only these
reviewed note basenames. Its Filesystem MCP wrapper cannot read another directory,
list files, write content, or accept an absolute path. Startup rejects the whole
directory if any file is not a regular ASCII Markdown note with a lowercase name,
if a note exceeds 32 KiB, or if the notes together exceed 128 KiB. Evaluation
fixtures and runtime logs belong elsewhere; do not put credentials, personal
conversations, or sensitive location information here.

Live weather data is not bundled. The separate Open-Meteo MCP integration obtains
keyless public weather data at request time through the pinned community package;
see [the M3 integration guide](../planning/M3_MCP_INTEGRATIONS.md) for attribution,
network requirements, exposed tools, and bounds.
