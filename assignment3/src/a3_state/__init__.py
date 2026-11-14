"""State sync for the assistant: snapshots of the Hermes home in a bucket.

The package copies the durable part of ``HERMES_HOME`` to a Cloud Storage
bucket (content-addressed blobs plus a manifest that is written last), restores
the newest complete snapshot at boot, and prunes old snapshots. One process (the
sync daemon) is the only bucket writer. Standard library only.

Every entry point degrades and reports: a missing bucket, an unreadable file or
a bad setting is written to the structured log and returned in a report object,
and never stops the caller.
"""

from __future__ import annotations

COMPONENT = "a3-state"
