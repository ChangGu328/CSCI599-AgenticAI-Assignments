"""Interim offline check of ADR 0034 item D9: the plugin registers 0 send tools.

The clause "the only send path is the gated tool" of T-SEC-18 moved to M4. Until
then this test holds the plugin at 0 send tools, read from three places: the
plugin manifest file, the skill manifest, and the registration code.

It covers the ``a3_assistant`` plugin only. It says nothing about the Hermes
built-in channels or about the gated tool that M4 owes.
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
from a3_assistant import manifest  # noqa: E402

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
    def test_the_plugin_manifest_file_declares_no_send_capability(self) -> None:
        text = (PACKAGE / "plugin.yaml").read_text(encoding="ascii")
        keys = [line.split(":", 1)[0] for line in text.splitlines() if line.strip()]
        # The file names the plugin and describes it; it lists no tool of its own.
        self.assertEqual(keys, ["name", "version", "description"])
        self.assertIsNone(SEND_NAME.search(text))
        self.assertIn("read and draft", text)

    def test_the_skill_manifest_has_0_send_tools(self) -> None:
        tools = manifest.all_tools()
        self.assertGreater(len(tools), 0)
        send_tools = [tool.name for tool in tools if SEND_NAME.search(tool.name)]
        self.assertEqual(send_tools, [])

    def test_register_registers_0_send_tools(self) -> None:
        ctx = RecordingContext()
        a3_assistant.register(ctx)
        self.assertEqual(
            sorted(tool["name"] for tool in ctx.tools),
            sorted(tool.name for tool in manifest.all_tools()),
        )
        registered_send = [
            tool["name"]
            for tool in ctx.tools
            if SEND_NAME.search(tool["name"]) or SEND_NAME.search(tool["schema"]["name"])
        ]
        self.assertEqual(len(registered_send), 0)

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
