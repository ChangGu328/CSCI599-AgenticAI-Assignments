# Development event ledger

`scripts/workflow.py` writes one English JSON file per event, with a UTC timestamp,
unique identifier, available Git revision, and evidence hashes. Historical events must
not be edited to conceal failures. Corrections are new events.

Command runs save a label, executable name, exit code, and timing. They deliberately
do not save command arguments, environment values, or raw output. Use reviewed
English evidence files for useful details. Secret detection is a heuristic, not a
guarantee. This ledger does not automatically capture unrelated commands or chats.
