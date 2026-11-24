# Map fixture: symbol defined outside the range

A faulty map: the key function is defined below the cited range.

## Capability-to-Code Map

| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
| --- | --- | --- | --- | --- |
| Guardrail 2 | Vendor scope | src/map_fixture_outside.py (L1-L8) | enforce_vendor_scope() | The def is on line 11. |
