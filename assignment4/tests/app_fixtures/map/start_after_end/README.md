# Map fixture: start after end

A faulty map: the cited range starts after it ends.

## Capability-to-Code Map

| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
| --- | --- | --- | --- | --- |
| Guardrail 1 | Payment amount cap | src/map_fixture_start_after.py (L8-L3) | enforce_amount_cap() | The range is reversed. |
