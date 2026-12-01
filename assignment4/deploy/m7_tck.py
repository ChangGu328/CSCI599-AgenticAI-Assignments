"""The run of the A2A project's test kit (a2a-tck) against the counterparty container (check T-A2A-05).

    python -m deploy.m7_tck --kit DIR --out DIR [--vendor V002]

The kit is a checkout at the pinned commit KIT_COMMIT in a directory of its own with its own environment
(`uv sync --locked` in it), outside the repository; it is run, never imported, and no file of it is copied here.
It has no option for a credential, and every request to a vendor agent needs one, so a forwarding proxy on the
loopback address adds the vendor's bearer token and keeps the Host header, with the body passed through unchanged;
the Agent Card that counterparty serves therefore names the proxy's address. The stack runs with the labelled
model double, so no paid call is made.

The result (schema a4-m7-tck-result/1) names the kit's commit, the protocol version read from the served Agent
Card, and the pass, fail, skip and error counts with the outcome of each test. It is supporting evidence only: the
kit's tests cover operations and transports that the vendor agents do not declare (streaming, push notifications,
gRPC, HTTP+JSON), and the result is never described as full conformance. The check passes when the run completed
and the result holds these fields, whatever the counts.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import http.client
import json
import os
import subprocess
import sys
import threading
import xml.etree.ElementTree as ElementTree
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from deploy import local_secrets, stackenv

ASSIGNMENT = Path(__file__).resolve().parent.parent
SCHEMA = "a4-m7-tck-result/1"
KIT_COMMIT = "5e6f37c2d38eb3d7684686243c34d365c83df49b"
LABEL = "supporting evidence only, not full conformance"
FAILURES_NOTE = (
    "a failure of tests/compatibility/core_operations/test_artifacts asks for a reply made of text, file or file-URL"
    " parts, or for a Message instead of a Task, on the kit's own trigger message; that is the behaviour of the kit's"
    " sample server. The vendor agents answer an evidence_request/1 data part with a Task and its artifact and refuse"
    " any other message, so these tests do not apply to them. Every skipped test is listed with its outcome."
)
HOP_HEADERS = frozenset({"connection", "keep-alive", "transfer-encoding", "content-length", "authorization"})


def vendor_token(vendor: str) -> str:
    path = ASSIGNMENT / "deploy" / "compose" / "local-secrets" / local_secrets.VENDOR_TOKENS
    for line in path.read_text(encoding="ascii").splitlines():
        name, _, value = line.partition("=")
        if name == f"A4_VENDOR_TOKEN_{vendor}":
            return value.strip()
    raise SystemExit(f"no local token of {vendor}")


def proxy(target_port: int, token: str) -> ThreadingHTTPServer:
    class Forward(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def forward(self) -> None:
            length = int(self.headers.get("content-length") or 0)
            body = self.rfile.read(length) if length else b""
            headers = {name: value for name, value in self.headers.items() if name.lower() not in HOP_HEADERS}
            headers["Authorization"] = f"Bearer {token}"
            connection = http.client.HTTPConnection("127.0.0.1", target_port, timeout=120)
            try:
                connection.request(self.command, self.path, body=body, headers=headers)
                answer = connection.getresponse()
                content = answer.read()
            except OSError:
                self.send_error(502)
                return
            finally:
                connection.close()
            self.send_response(answer.status)
            for name, value in answer.getheaders():
                if name.lower() not in HOP_HEADERS:
                    self.send_header(name, value)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = forward  # noqa: N815

        def log_message(self, *arguments: Any) -> None:
            return

    return ThreadingHTTPServer(("127.0.0.1", 0), Forward)


def outcomes(junit: Path) -> list[dict[str, str]]:
    """The outcome of each test in a pytest JUnit file that this runner asked for."""
    found: list[dict[str, str]] = []
    for case in ElementTree.parse(junit).getroot().iter("testcase"):
        marks = {child.tag for child in case}
        outcome = next((tag for tag in ("failure", "error", "skipped") if tag in marks), "passed")
        found.append({"test": f"{case.get('classname')}::{case.get('name')}", "outcome": outcome})
    return sorted(found, key=lambda item: item["test"])


def result_of(
    kit: dict[str, Any], card: dict[str, Any], tests: Sequence[dict[str, str]], run: dict[str, Any]
) -> dict[str, Any]:
    versions = sorted({str(i.get("protocolVersion")) for i in card.get("supportedInterfaces") or []})
    counts = {
        name: sum(1 for test in tests if test["outcome"] == name) for name in ("passed", "failure", "error", "skipped")
    }
    criteria = [
        {
            "name": "the kit is the pinned commit with a clean tree",
            "pass": kit == {"commit": KIT_COMMIT, "clean": True},
        },
        {"name": "the served Agent Card names protocol version 1.0", "pass": versions == ["1.0"], "versions": versions},
        {
            "name": "pass and fail counts per test are stored",
            "pass": len(tests) > 0 and sum(counts.values()) == len(tests),
        },
        {"name": "the kit's run completed", "pass": run["exit"] in (0, 1), "exit": run["exit"]},
    ]
    return {
        "schema": SCHEMA,
        "check": "T-A2A-05",
        "label": LABEL,
        "failures_note": FAILURES_NOTE,
        "kit": {"project": "a2aproject/a2a-tck", **kit},
        "protocol_version": versions,
        "agent_card": card,
        "counts": counts,
        "tests": list(tests),
        "run": run,
        "criteria": criteria,
        "pass": all(item["pass"] for item in criteria),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--vendor", default="V002")
    arguments = parser.parse_args(argv)
    kit, out = arguments.kit.resolve(), arguments.out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    def git(*words: str) -> str:
        return subprocess.run(
            ["git", "-C", str(kit), *words], capture_output=True, text=True, check=True
        ).stdout.strip()

    identity = {
        "commit": git("rev-parse", "HEAD"),
        "clean": not git("status", "--porcelain", "--untracked-files=no"),
    }
    server = proxy(stackenv.port(os.environ, "A4_COUNTERPARTY_HOST_PORT"), vendor_token(arguments.vendor))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/vendors/{arguments.vendor}"
    junit = kit / "reports" / "junitreport.xml"  # where the kit writes it
    junit.unlink(missing_ok=True)
    started = datetime.datetime.now(datetime.UTC)
    try:
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
        connection.request("GET", f"/vendors/{arguments.vendor}/.well-known/agent-card.json")
        card = json.loads(connection.getresponse().read())
        done = subprocess.run(
            [str(kit / ".venv" / "bin" / "python"), "run_tck.py", "--sut-host", base, "--transport", "jsonrpc"],
            cwd=kit,
            env={
                "PATH": os.environ.get("PATH", ""),
                "HOME": str(out),
            },
            capture_output=True,
            text=True,
            check=False,
            timeout=1800,
        )
    finally:
        server.shutdown()
    (out / "T-A2A-05.junit.xml").write_bytes(junit.read_bytes())
    (out / "tck.log").write_text((done.stdout + done.stderr)[-200_000:], encoding="utf-8")
    import httpx

    health = httpx.get(f"{stackenv.counterparty_url(os.environ)}/health", timeout=30).json()
    run = {
        "build_id": health.get("build_id"),
        "commit": health.get("commit"),
        "started_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seconds": round((datetime.datetime.now(datetime.UTC) - started).total_seconds(), 1),
        "exit": done.returncode,
        "transport": "jsonrpc",
        "vendor": arguments.vendor,
        "stack": stackenv.project(os.environ),
        "junit_sha256": hashlib.sha256(junit.read_bytes()).hexdigest(),
        "credential": "added by a forwarding proxy on the loopback address (the kit has no credential option)",
        "models": "the labelled model double",
    }
    result = result_of(identity, card, outcomes(junit), run)
    (out / "T-A2A-05.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"counts": result["counts"], "pass": result["pass"]}))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
