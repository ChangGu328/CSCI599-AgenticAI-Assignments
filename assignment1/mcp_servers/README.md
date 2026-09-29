# Read-only public resource catalog MCP server

`course_resources.py` is original assignment code. It uses FastMCP 4.0.9 and the
pinned MCP 2.2.0 dependency to expose two typed tools over genuine MCP stdio:

| Tool | Arguments | Structured result |
| --- | --- | --- |
| `search_resources` | `query`: 1-200 printable characters; `limit`: integer 1-10, default 5 | `resources`: bounded list of public records; `count`: number returned |
| `get_resource` | `resource_id`: 1-64 lowercase letters, digits, or hyphens, starting with a letter or digit | `resource`: one record, or `null` when no record matches |

Each resource has `id`, `title`, `topic`, `summary`, `note_path`, and `source_url`.
`note_path` is a basename relative to `data/notes`, never an absolute local path.
Search is a case-insensitive literal substring over the identifier, title, topic,
and summary. A compound natural-language sentence is not a full-text ranking query;
the model should choose a short topic or search phrase. Search values remain SQL
parameters, including quotes, percent signs, and underscores.

The server supplies a distinct database capability alongside filesystem reading
and live web search. A database lookup identifies a relevant note and its source;
a subsequent Filesystem MCP call can read the note. This is an actual lookup over
bundled records, not a precomputed response to one evaluation question.

## Local preparation and launch

Run these commands from the standalone assignment directory:

```sh
uv run --frozen python -m scripts.build_catalog
uv run --frozen python -m mcp_servers.course_resources
```

The second command waits for an MCP client on standard input. It is not an HTTP
endpoint. Normal application startup performs the preparation step before
launching the child server. No API key, network access, Docker daemon, or GCP
project is required for this server.

The builder validates `data/resources.json` and all referenced ASCII notes. It
creates `.artifacts/catalog/resources.sqlite` from the ordered records and source
checksum, with no timestamps or random values in the database. Two builds with the
same source and SQLite runtime produce identical bytes. Cross-version SQLite byte
identity is not promised. The generated binary is ignored and is not a submission
source file.

An existing database must match the expected schema, source checksum, and complete
record contents. The builder never overwrites an existing file. If reviewed source
edits make the cache stale, stop the service, move that generated cache aside, and
run the builder again. This explicit recovery also avoids modifying a database
while an immutable connection uses it.

## Access restrictions and checks

Runtime opens only the fixed generated database, with `mode=ro&immutable=1`,
`PRAGMA query_only=ON`, and trusted schema disabled. Each operation checks that the
bounded database bytes still match startup validation. Tool callers cannot supply
SQL, a database path, a file path, a process command, or write operations. Sources
and generated paths reject symbolic links; regular files must have one link.
These application checks do not claim to sandbox a hostile operating-system user
who already controls the assignment directory.

The public data schema limits a catalog to 100 records, each note to 16 KiB, and
the database to 1 MiB. Tool limits restrict returned records to at most 10. Invalid
requests and unavailable or modified catalogs produce controlled errors without
private paths. FastMCP advertises read-only hints as additional metadata; the SQL
and path restrictions provide the actual enforcement.

Run the focused offline checks with:

```sh
uv run --frozen pytest -q tests/test_catalog.py
uv run --frozen mypy mcp_servers scripts/build_catalog.py
```

Tests cover actual protocol discovery and calls both in process and through a
separate stdio process, input schemas, SQL injection strings, file integrity,
read-only enforcement, stale caches, and path restrictions. They make no model or
web-search requests.

References checked during implementation:
[FastMCP tools](https://gofastmcp.com/servers/tools),
[MCP tools specification](https://modelcontextprotocol.io/specification/2025-11-25/server/tools),
[SQLite URI options](https://www.sqlite.org/uri.html), and
[Python SQLite parameters](https://docs.python.org/3.13/library/sqlite3.html).
