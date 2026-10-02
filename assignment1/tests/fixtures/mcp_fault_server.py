"""Test-only JSON-RPC peer for real stdio MCP failure injection.

This fixture has no production import path, external I/O, provider credentials,
network client, or model routing. Only its explicitly supplied PID marker is saved.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

MODES = {
    "startup_eof",
    "call_eof",
    "server_error",
    "malformed_json",
    "malformed_envelope",
    "nested_json",
    "timeout",
}
DIAGNOSTIC = "SYNTHETIC_PRIVATE_MCP_DIAGNOSTIC"


def emit(identifier: object, result: object) -> None:
    print(json.dumps({"jsonrpc": "2.0", "id": identifier, "result": result}), flush=True)


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in MODES:
        raise SystemExit(2)
    mode = sys.argv[1]
    Path(sys.argv[2]).write_text(str(os.getpid()), encoding="ascii")
    if mode == "startup_eof":
        return
    calls = 0
    for line in sys.stdin:
        request = json.loads(line)
        method = request.get("method")
        identifier = request.get("id")
        if identifier is None:
            continue
        if method == "initialize":
            emit(
                identifier,
                {
                    "protocolVersion": request["params"]["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "assignment1-fault-fixture", "version": "1.0"},
                },
            )
        elif method == "tools/list":
            emit(
                identifier,
                {
                    "tools": [
                        {
                            "name": "geocoding",
                            "description": "Synthetic public location for fault tests only.",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "name": {"type": "string"},
                                    "count": {"type": "integer"},
                                    "language": {"type": "string"},
                                    "format": {"type": "string"},
                                },
                                "required": ["name"],
                                "additionalProperties": False,
                            },
                        }
                    ]
                },
            )
        elif method == "tools/call":
            calls += 1
            if calls == 1:
                if mode == "call_eof":
                    return
                if mode == "timeout":
                    # Remain alive and process later requests, but never answer this one.
                    continue
                if mode == "malformed_envelope":
                    emit(identifier, {"content": [{"type": "text", "text": {"x": DIAGNOSTIC}}]})
                    continue
                text = {
                    "server_error": DIAGNOSTIC,
                    "malformed_json": "not JSON " + DIAGNOSTIC,
                    # Beneath the 65,536-byte limit, but past the JSON parser's nesting
                    # limit (about 10,000 levels on CPython 3.13); 1,500 levels still parse.
                    "nested_json": '{"results":' + "[" * 20000 + "0" + "]" * 20000 + "}",
                }.get(mode)
                if text is not None:
                    emit(
                        identifier,
                        {
                            "content": [{"type": "text", "text": text}],
                            "isError": mode == "server_error",
                        },
                    )
                    continue
            emit(
                identifier,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {
                                    "results": [
                                        {
                                            "name": "Public City",
                                            "latitude": 12.5,
                                            "longitude": 22.5,
                                            "country_code": "US",
                                        }
                                    ]
                                }
                            ),
                        }
                    ],
                    "isError": False,
                },
            )
        else:
            print(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": identifier,
                        "error": {"code": -32601, "message": "Method not found"},
                    }
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
