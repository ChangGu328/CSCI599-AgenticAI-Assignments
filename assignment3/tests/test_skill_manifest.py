"""The skill manifest lists the five skills and registers every tool exactly once."""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import a3_assistant  # noqa: E402
from a3_assistant import manifest  # noqa: E402

REQUIRED_SKILLS = {"calendar", "email", "web_search"}
ALL_SKILLS = REQUIRED_SKILLS | {"weather", "deadline_radar"}


class FakeContext:
    def __init__(self) -> None:
        self.tools: list[dict[str, Any]] = []

    def register_tool(self, **kwargs: Any) -> None:
        self.tools.append(kwargs)


class ManifestTests(unittest.TestCase):
    def test_five_skills_including_the_three_required(self) -> None:
        names = {skill.name for skill in manifest.SKILLS}
        self.assertEqual(names, ALL_SKILLS)
        self.assertTrue(REQUIRED_SKILLS <= names)
        self.assertGreaterEqual(len(names), 4)

    def test_every_skill_has_tools_and_a_summary(self) -> None:
        for skill in manifest.SKILLS:
            with self.subTest(skill=skill.name):
                self.assertTrue(skill.tools)
                self.assertGreater(len(skill.summary), 20)

    def test_tool_names_are_unique_and_schemas_are_objects(self) -> None:
        tools = manifest.all_tools()
        names = [tool.name for tool in tools]
        self.assertEqual(len(names), len(set(names)))
        for tool in tools:
            with self.subTest(tool=tool.name):
                schema = tool.schema()
                self.assertEqual(schema["name"], tool.name)
                self.assertEqual(schema["parameters"]["type"], "object")
                self.assertTrue(tool.description)
                json.dumps(schema)

    def test_no_tool_sends_email(self) -> None:
        for tool in manifest.all_tools():
            self.assertNotIn("send", tool.name)

    def test_register_registers_every_tool_in_the_plugin_toolset(self) -> None:
        ctx = FakeContext()
        a3_assistant.register(ctx)
        self.assertEqual(
            sorted(t["name"] for t in ctx.tools), sorted(t.name for t in manifest.all_tools())
        )
        self.assertEqual({t["toolset"] for t in ctx.tools}, {manifest.TOOLSET})
        for registered in ctx.tools:
            self.assertTrue(callable(registered["handler"]))

    def test_package_uses_only_relative_self_imports(self) -> None:
        # Hermes loads the plugin under its own module name, so an absolute import of
        # "a3_assistant" inside the package fails at load time (seen in a real load).
        package = Path(a3_assistant.__file__).resolve().parent
        for source in sorted(package.glob("*.py")):
            for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
                with self.subTest(file=source.name):
                    if isinstance(node, ast.ImportFrom) and node.level == 0:
                        self.assertFalse((node.module or "").startswith("a3_assistant"))
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertFalse(alias.name.startswith("a3_assistant"))

    def test_plugin_loads_under_a_different_module_name(self) -> None:
        package = Path(a3_assistant.__file__).resolve().parent
        spec = importlib.util.spec_from_file_location(
            "a3_probe_plugin_under_other_name",
            package / "__init__.py",
            submodule_search_locations=[str(package)],
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
            ctx = FakeContext()
            module.register(ctx)
            self.assertEqual(len(ctx.tools), len(manifest.all_tools()))
        finally:
            for name in [
                n for n in sys.modules if n.startswith("a3_probe_plugin_under_other_name")
            ]:
                del sys.modules[name]

    def test_describe_is_plain_data(self) -> None:
        described = manifest.describe()
        self.assertEqual(len(described), 5)
        json.dumps(described)


if __name__ == "__main__":
    unittest.main()
