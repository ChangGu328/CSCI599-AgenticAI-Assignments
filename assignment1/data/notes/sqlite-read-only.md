# Read-only SQLite resource access

Original educational note for this assignment; not an official course handout.

A SQLite URI can request mode=ro to open an existing database without write access. The immutable=1 option tells SQLite that the underlying file will not change while it is being used; that assumption must be true. A query-only connection provides another restriction on write statements.

The assignment catalog is generated from bundled public records before the MCP server starts. Runtime lookup uses a fixed database location and predefined retrieval queries. Rebuilding the catalog belongs to the local preparation step, not to a model-accessible tool.

Reference: [Read-only SQLite resource access](https://www.sqlite.org/uri.html).
