"""Offline check of the plugin's send surface (T-SEC-18, M4 clause, plugin part).

Before M4 this file held the plugin at 0 send tools (ADR 0034 item D9). The M4
branch adds the gated tool ``email_send`` (ADR 0040), so the check is now: the
plugin has exactly 1 tool with a send name, it is the gated tool, and no plugin
code names a mail delivery endpoint or library. The Gmail send call lives in the
broker package only (ADR 0041). Read from three places: the plugin manifest
file, the skill manifest, and the registration code.

It covers the ``a3_assistant`` plugin only. It says nothing about the Hermes
built-in channels (the M7 clause of T-SEC-18).
"""

from __future__ import annotations

import ast
import re
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import a3_assistant  # noqa: E402
from a3_assistant import manifest, send_tools  # noqa: E402

PACKAGE = ROOT / "a3_assistant"
# A tool is a send tool when its name says so, or when its code can reach an
# endpoint or a library that delivers mail.
SEND_NAME = re.compile(r"send|deliver|reply|forward", re.I)
SEND_ENDPOINT = re.compile(r"/send\b|messages/import|messages/insert", re.I)
MAIL_MODULES = frozenset({"smtplib", "email.mime", "imaplib", "poplib"})


class RecordingContext:
    def __init__(self) -> None:
        self.tools: list[dict[str, Any]] = []

    def register_tool(self, **kwargs: Any) -> None:
        self.tools.append(kwargs)


def package_trees() -> list[tuple[str, ast.Module]]:
    return [
        (path.name, ast.parse(path.read_text(encoding="ascii")))
        for path in sorted(PACKAGE.glob("*.py"))
    ]


class NoSendToolTest(unittest.TestCase):
    def test_the_plugin_manifest_file_names_only_the_owner_approved_send(self) -> None:
        text = (PACKAGE / "plugin.yaml").read_text(encoding="ascii")
        keys = [line.split(":", 1)[0] for line in text.splitlines() if line.strip()]
        # The file names the plugin and describes it; it lists no tool of its own.
        self.assertEqual(keys, ["name", "version", "description"])
        # Every send word in the file is the owner-approved one.
        self.assertEqual(SEND_NAME.findall(text), ["send"])
        self.assertIn("owner-approved send", text)
        self.assertIn("read, draft", text)

    def test_the_skill_manifest_has_1_send_tool_and_it_is_the_gated_tool(self) -> None:
        tools = manifest.all_tools()
        self.assertGreater(len(tools), 0)
        named = [tool.name for tool in tools if SEND_NAME.search(tool.name)]
        self.assertEqual(named, [send_tools.TOOL.name])
        (gated,) = [tool for tool in tools if tool.name == send_tools.TOOL.name]
        self.assertIs(gated.handler, send_tools.email_send)

    def test_register_registers_1_send_tool_and_it_is_the_gated_tool(self) -> None:
        ctx = RecordingContext()
        a3_assistant.register(ctx)
        self.assertEqual(
            sorted(tool["name"] for tool in ctx.tools),
            sorted(tool.name for tool in manifest.all_tools()),
        )
        registered_send = [
            tool
            for tool in ctx.tools
            if SEND_NAME.search(tool["name"]) or SEND_NAME.search(tool["schema"]["name"])
        ]
        self.assertEqual([tool["name"] for tool in registered_send], [send_tools.TOOL.name])
        self.assertIs(registered_send[0]["handler"], send_tools.email_send)

    def test_the_only_registration_call_registers_the_manifest_tools(self) -> None:
        trees = package_trees()
        calls: list[tuple[str, ast.Call]] = []
        for name, tree in trees:
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "register_tool"
                ):
                    calls.append((name, node))
        # One call site, in the entry point, so no tool can be registered beside the manifest.
        self.assertEqual([name for name, _ in calls], ["__init__.py"])
        call = calls[0][1]
        loops = [
            node
            for node in ast.walk(dict(trees)["__init__.py"])
            if isinstance(node, ast.For) and any(inner is call for inner in ast.walk(node))
        ]
        self.assertEqual(len(loops), 1)
        self.assertEqual(ast.unparse(loops[0].iter), "manifest.all_tools()")
        # No other spelling of the registration call (getattr or a stored method).
        for name, tree in trees:
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    with self.subTest(file=name):
                        self.assertNotEqual(node.value, "register_tool")

    def test_no_plugin_code_names_a_mail_delivery_endpoint_or_library(self) -> None:
        for name, tree in package_trees():
            for node in ast.walk(tree):
                with self.subTest(file=name):
                    if isinstance(node, ast.Constant) and isinstance(node.value, str):
                        # Documentation may say that nothing is sent; a URL path may not.
                        if "/" in node.value and " " not in node.value.strip():
                            self.assertIsNone(SEND_ENDPOINT.search(node.value), node.value)
                    if isinstance(node, ast.JoinedStr):
                        self.assertIsNone(SEND_ENDPOINT.search(ast.unparse(node)))
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertNotIn(alias.name, MAIL_MODULES)
                    if isinstance(node, ast.ImportFrom):
                        self.assertNotIn(node.module or "", MAIL_MODULES)

    def test_the_mail_client_posts_to_the_drafts_collection_only(self) -> None:
        tree = dict(package_trees())["google_client.py"]
        gmail_posts = [
            ast.unparse(node)
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "_call"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value != "GET"
            and "GMAIL_BASE_URL" in ast.unparse(node)
        ]
        self.assertEqual(len(gmail_posts), 1)
        self.assertIn("/users/me/drafts'", gmail_posts[0].replace('"', "'"))


if __name__ == "__main__":
    unittest.main()
