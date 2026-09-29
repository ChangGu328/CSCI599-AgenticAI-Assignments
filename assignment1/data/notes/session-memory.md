# Native graph session memory

Original educational note for this assignment; not an official course handout.

A graph checkpointer saves the state associated with a thread. Reusing the same thread identifier makes prior messages available to later turns. A different identifier selects a different history. An in-memory checkpointer lasts only as long as its process; it does not provide durable storage.

In this assignment, the HTTP session identifier maps to a graph thread identifier. This mapping supports conversation continuity, but a caller-selected identifier is not proof of identity. Useful tests interleave two sessions, check recall in each, and verify that one session never receives the other's marker.

Reference: [Native graph session memory](https://docs.langchain.com/oss/python/langgraph/add-memory).
