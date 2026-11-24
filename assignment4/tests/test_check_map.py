"""Tests for scripts/check_map.py, which maps the tests to the checks of the test plan. Standard library only.

Rule 3 of planning/TEST_PLAN.md asks that every automated check be implemented by tests that carry its ID, so
that a script can map a test report to rows; ADR 0040 fixes the docstring convention and the script. No check
row covers the script itself, so this module names no check. Every fixture is written to a temporary directory,
except in RealTreeTests, which reads the test directories and documents of the assignment and writes only to a
temporary file.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Any, cast

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT / "scripts"))

import check_map  # noqa: E402

# The M1 checks whose method has an offline part in code (ADR 0040, item 5). T-GATE-30 is an owner check.
M1_OFFLINE_CHECKS = (
    "T-LLM-01",
    "T-DEP-01",
    "T-DEP-02",
    "T-GATE-05",
    "T-GATE-10",
    "T-GATE-11",
    "T-GATE-31",
    "T-GATE-90",
)

PLAN = """\
# Test plan

| ID | Check | Method | Pass condition | Milestone | Requirements | Plan reference |
| --- | --- | --- | --- | --- | --- | --- |
| T-AAA-01 | First check. | unit test | It passes. | M1 | REQ-01 | - |
| T-AAA-02 | Second check. | unit test | It passes. | M1 | REQ-01 | T-AAA-07 |
| GV-01 | A check from the grader's seat. | review | It passes. | M12 | REQ-01 | - |

Prose names T-AAA-09, which is no row.

| ID | Requirement |
| --- | --- |
| T-AAA-08 | A table that is not a check table. |

| ID | Check | Method |
| --- | --- | --- |
| T-BBB-01 | A second check table. | script |
"""

ONE_TEST = '''
import unittest


class OneTest(unittest.TestCase):
    def test_a(self) -> None:
        """Checks: T-AAA-01"""
'''


class MapCase(unittest.TestCase):
    """A temporary assignment: a test plan and one test root, with helpers to write test files and map them."""

    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.base = Path(workspace.name).resolve()
        self.plan = self.base / "TEST_PLAN.md"
        self.plan.write_text(PLAN, encoding="ascii")
        self.root = self.base / "tests"
        self.root.mkdir()

    def write(self, name: str, source: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source).lstrip("\n"), encoding="ascii")

    def line_of(self, name: str, text: str) -> int:
        """The number of the first line of the file that holds text."""
        lines = (self.root / name).read_text(encoding="ascii").splitlines()
        return next(number for number, line in enumerate(lines, start=1) if text in line)

    def run_map(self) -> tuple[dict[str, Any], list[str]]:
        """The tests mapped in the root, and the problems with each path relative to the root."""
        document, problems = check_map.build_map([self.root], self.plan)
        roots = cast(dict[str, Any], document["roots"])
        prefix = check_map.label(self.root) + "/"
        return roots[check_map.label(self.root)]["mapped"], [problem.removeprefix(prefix) for problem in problems]

    def checks(self) -> tuple[dict[str, list[str]], list[str]]:
        """The checks of each mapped test, and the problems."""
        mapped, problems = self.run_map()
        return {test_id: entry["checks"] for test_id, entry in mapped.items()}, problems

    def count_tests(self) -> int:
        """The number of tests read in the root."""
        document, _ = check_map.build_map([self.root], self.plan)
        return int(cast(dict[str, Any], document["roots"])[check_map.label(self.root)]["test_count"])

    def stray(self, name: str, *lines: int) -> list[str]:
        return [f"{name}:{line}: {check_map.STRAY}" for line in lines]


class ChecksLineTests(MapCase):
    def test_a_method_line_maps_its_test(self) -> None:
        self.write("test_one.py", ONE_TEST)
        self.assertEqual(self.run_map(), ({"test_one.OneTest.test_a": {"checks": ["T-AAA-01"], "targets": []}}, []))

    def test_a_class_line_covers_every_test_of_the_class_and_a_module_line_every_test_of_the_module(self) -> None:
        self.write(
            "test_levels.py",
            '''
            """Prose first.

            Checks: T-AAA-01
            """
            import unittest


            class TaggedTest(unittest.TestCase):
                """Checks: T-AAA-02"""

                def test_a(self) -> None:
                    pass

                def test_b(self) -> None:
                    pass


            class PlainTest(unittest.TestCase):
                def test_c(self) -> None:
                    pass
            ''',
        )
        mapped, problems = self.run_map()
        self.assertEqual(problems, [])
        self.assertEqual(mapped["test_levels.TaggedTest.test_a"]["checks"], ["T-AAA-01", "T-AAA-02"])
        self.assertEqual(mapped["test_levels.TaggedTest.test_b"]["checks"], ["T-AAA-01", "T-AAA-02"])
        self.assertEqual(mapped["test_levels.PlainTest.test_c"]["checks"], ["T-AAA-01"])

    def test_a_test_implements_the_union_of_the_three_levels(self) -> None:
        self.write(
            "test_union.py",
            '''
            """Checks: T-AAA-01"""
            import unittest


            class UnionTest(unittest.TestCase):
                """A class.

                Checks: T-AAA-02
                """

                def test_all_three(self) -> None:
                    """A method.

                    Checks: GV-01, T-AAA-01
                    """

                def test_two(self) -> None:
                    pass
            ''',
        )
        mapped, problems = self.run_map()
        self.assertEqual(problems, [])
        self.assertEqual(mapped["test_union.UnionTest.test_all_three"]["checks"], ["GV-01", "T-AAA-01", "T-AAA-02"])
        self.assertEqual(mapped["test_union.UnionTest.test_two"]["checks"], ["T-AAA-01", "T-AAA-02"])

    def test_ids_are_separated_by_commas_and_a_repeated_id_counts_once(self) -> None:
        self.write(
            "test_list.py",
            '''
            import unittest


            class ListTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-02, T-AAA-01,T-AAA-02"""
            ''',
        )
        mapped, problems = self.run_map()
        self.assertEqual(problems, [])
        self.assertEqual(mapped["test_list.ListTest.test_a"]["checks"], ["T-AAA-01", "T-AAA-02"])

    def test_an_untagged_test_is_counted_and_not_mapped_and_prose_that_names_a_check_is_no_line(self) -> None:
        self.write(
            "test_prose.py",
            '''
            """These tests support T-AAA-01, said in prose."""
            import unittest


            class ProseTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks that the value holds; the check T-AAA-02 is named in passing.

                    It targets the gate T-AAA-01 too.
                    Checks t-test results by hand.
                    Targets gv-1 lines as well.
                    """

                def test_b(self) -> None:
                    pass
            ''',
        )
        self.assertEqual(self.run_map(), ({}, []))
        self.assertEqual(self.count_tests(), 2)


class CheckIdTests(MapCase):
    def test_the_known_ids_are_the_first_cells_of_the_check_tables(self) -> None:
        problems: list[str] = []
        self.assertEqual(check_map.plan_checks(self.plan, problems), {"T-AAA-01", "T-AAA-02", "GV-01", "T-BBB-01"})
        self.assertEqual(problems, [])

    def test_an_id_that_is_no_row_of_a_check_table_is_a_problem(self) -> None:
        self.write(
            "test_unknown.py",
            '''
            import unittest


            class UnknownTest(unittest.TestCase):
                def test_known(self) -> None:
                    """Checks: T-BBB-01"""

                def test_unknown(self) -> None:
                    """Checks: T-AAA-07, T-AAA-08, T-AAA-09"""
            ''',
        )
        mapped, problems = self.run_map()
        line = self.line_of("test_unknown.py", "T-AAA-07")
        self.assertEqual(
            problems,
            [
                f"test_unknown.py:{line}: {item} is not a check of the test plan"
                for item in ("T-AAA-07", "T-AAA-08", "T-AAA-09")
            ],
        )
        self.assertEqual(mapped["test_unknown.UnknownTest.test_known"]["checks"], ["T-BBB-01"])

    def test_an_unknown_id_in_a_class_line_that_several_tests_share_is_one_problem(self) -> None:
        self.write(
            "test_shared.py",
            '''
            import unittest


            class ManyTest(unittest.TestCase):
                """Checks: T-AAA-09"""

                def test_a(self) -> None:
                    pass

                def test_b(self) -> None:
                    pass


            class MoreTest(ManyTest):
                def test_c(self) -> None:
                    pass
            ''',
        )
        mapped, problems = self.run_map()
        self.assertEqual(problems, ["test_shared.py:5: T-AAA-09 is not a check of the test plan"])
        self.assertEqual(len(mapped), 5)

    def test_a_missing_test_plan_is_a_problem(self) -> None:
        self.plan.unlink()
        self.write("test_one.py", ONE_TEST)
        _, problems = self.run_map()
        self.assertEqual(len(problems), 2)
        self.assertIn("cannot read the test plan", problems[0])
        self.assertTrue(problems[1].endswith("T-AAA-01 is not a check of the test plan"))


class MalformedLineTests(MapCase):
    def assert_one_problem(self, line: str, expected: str) -> None:
        self.write(
            "test_bad.py",
            f'''
            import unittest


            class BadTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01

                    {line}
                    """
            ''',
        )
        _, problems = self.run_map()
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith("test_bad.py:8: "), problems[0])
        self.assertIn(expected, problems[0])

    def test_a_malformed_checks_line_is_a_problem(self) -> None:
        for line in (
            "Checks: T-AAA-02; GV-01",
            "Checks: T-AAA-02 GV-01",
            "Checks: T-AAA-02,",
            "Checks: T-AAA-02.",
            "Checks:",
            "Checks: T-AAA-2",
            "Checks: t-aaa-02",
        ):
            with self.subTest(line):
                self.assert_one_problem(line, "malformed Checks line")

    def test_a_misspelt_tag_is_a_problem(self) -> None:
        for line in ("checks: T-AAA-02", "Check: T-AAA-02", "Checks : T-AAA-02", "targets: pkg.module:Name"):
            with self.subTest(line):
                self.assert_one_problem(line, "malformed tag line")

    def test_a_line_that_starts_like_a_tag_before_an_id_or_a_target_is_a_problem(self) -> None:
        for line in (
            "- Checks: T-AAA-02",
            "* Targets: pkg.module:Name",
            "+ checks: GV-01",
            "Checks T-AAA-02",
            "Checks; T-AAA-02",
            "Checks, GV-01",
            "Check - T-AAA-02",
            "Targets pkg.module:Name",
            "TARGET; pkg:Name",
        ):
            with self.subTest(line):
                self.assert_one_problem(line, "malformed tag line")

    def test_a_malformed_targets_line_is_a_problem(self) -> None:
        for line in (
            "Targets: pkg.module",
            "Targets: pkg.module:Class.method.inner",
            "Targets: pkg.module:Name pkg.other:Name",
            "Targets: pkg.module:Name; pkg.other:Name",
            "Targets: :Name",
            "Targets: pkg module:Name",
            "Targets:",
        ):
            with self.subTest(line):
                self.assert_one_problem(line, "malformed Targets line")

    def test_the_well_formed_ids_of_a_malformed_line_still_count(self) -> None:
        self.write(
            "test_partly.py",
            '''
            import unittest


            class PartlyTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01, T-AAA-2"""
            ''',
        )
        mapped, problems = self.run_map()
        self.assertEqual(mapped["test_partly.PartlyTest.test_a"]["checks"], ["T-AAA-01"])
        self.assertEqual(len(problems), 1)


class TargetsTests(MapCase):
    def test_targets_at_the_class_and_method_level_are_mapped(self) -> None:
        self.write(
            "test_targets.py",
            '''
            import unittest


            class TargetTest(unittest.TestCase):
                """Checks: T-AAA-01
                Targets: app.gate:decide
                """

                def test_a(self) -> None:
                    """Targets: app.gate:Gate.commit, relay:deliver"""
            ''',
        )
        mapped, problems = self.run_map()
        self.assertEqual(problems, [])
        self.assertEqual(
            mapped["test_targets.TargetTest.test_a"],
            {"checks": ["T-AAA-01"], "targets": ["app.gate:Gate.commit", "app.gate:decide", "relay:deliver"]},
        )

    def test_a_targets_line_in_a_test_that_names_no_check_is_a_problem(self) -> None:
        self.write(
            "test_no_check.py",
            '''
            import unittest


            class NoCheckTest(unittest.TestCase):
                """Targets: app.gate:decide"""

                def test_with_check(self) -> None:
                    """Checks: T-AAA-01"""

                def test_without_check(self) -> None:
                    pass
            ''',
        )
        mapped, problems = self.run_map()
        line = self.line_of("test_no_check.py", "def test_without_check")
        test_id = "test_no_check.NoCheckTest.test_without_check"
        self.assertEqual(problems, [f"test_no_check.py:{line}: {test_id} declares targets but names no check"])
        self.assertEqual(mapped[test_id], {"checks": [], "targets": ["app.gate:decide"]})
        self.assertEqual(mapped["test_no_check.NoCheckTest.test_with_check"]["checks"], ["T-AAA-01"])

    def test_the_problem_of_an_inherited_method_without_a_check_names_the_file_of_the_method(self) -> None:
        self.write(
            "bases.py",
            '''
            import unittest


            class TargetingCase(unittest.TestCase):
                def test_targets(self) -> None:
                    """Targets: app.gate:decide"""
            ''',
        )
        self.write(
            "test_heir.py",
            """
            import bases


            class HeirTest(bases.TargetingCase):
                pass
            """,
        )
        mapped, problems = self.run_map()
        self.assertEqual(problems, ["bases.py:5: test_heir.HeirTest.test_targets declares targets but names no check"])
        self.assertEqual(mapped, {"test_heir.HeirTest.test_targets": {"checks": [], "targets": ["app.gate:decide"]}})

    def test_a_targets_line_in_a_module_docstring_is_a_problem(self) -> None:
        self.write(
            "test_module_targets.py",
            '''
            """Checks: T-AAA-01
            Targets: app.gate:decide
            """
            import unittest


            class ModuleTargetTest(unittest.TestCase):
                def test_a(self) -> None:
                    pass
            ''',
        )
        mapped, problems = self.run_map()
        line = self.line_of("test_module_targets.py", "Targets:")
        self.assertEqual(problems, [f"test_module_targets.py:{line}: {check_map.MODULE_TARGETS}"])
        self.assertEqual(mapped["test_module_targets.ModuleTargetTest.test_a"], {"checks": ["T-AAA-01"], "targets": []})


class DiscoveryTests(MapCase):
    def test_the_files_are_read_without_being_imported(self) -> None:
        self.write(
            "test_never_imported.py",
            '''
            import a_module_that_does_not_exist
            import unittest

            raise SystemExit("this module was imported")


            class NeverTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""
            ''',
        )
        mapped, problems = self.run_map()
        self.assertEqual((list(mapped), problems), (["test_never_imported.NeverTest.test_a"], []))
        self.assertNotIn("test_never_imported", sys.modules)

    def test_only_test_case_classes_of_test_files_and_their_test_methods_count(self) -> None:
        self.write(
            "test_kinds.py",
            '''
            import unittest
            from unittest import IsolatedAsyncioTestCase, TestCase


            class NotATest:
                """Checks: T-AAA-01"""

                def test_a(self) -> None:
                    """Checks: T-AAA-01"""


            class BareTest(TestCase):
                def test_bare(self) -> None:
                    """Checks: T-AAA-01"""


            class AsyncTest(IsolatedAsyncioTestCase):
                async def test_async(self) -> None:
                    """Checks: T-AAA-01"""


            class HelperTest(unittest.TestCase):
                def helper(self) -> None:
                    """Checks: T-AAA-01"""

                def test_with_nested_function(self) -> None:
                    def inner() -> None:
                        """Checks: T-AAA-01"""


            def a_function() -> None:
                """Checks: T-AAA-01"""
            ''',
        )
        self.write(
            "helpers.py",
            '''
            import unittest


            class NotInATestFile(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""
            ''',
        )
        self.write(
            "test-dashed.py",
            '''
            import unittest


            class DashedTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""
            ''',
        )
        mapped, problems = self.run_map()
        self.assertEqual(sorted(mapped), ["test_kinds.AsyncTest.test_async", "test_kinds.BareTest.test_bare"])
        expected = self.stray("helpers.py", 6) + self.stray("test-dashed.py", 6)
        self.assertEqual(problems, expected + self.stray("test_kinds.py", 6, 9, 24, 28, 32))
        self.assertEqual(self.count_tests(), 3)

    def test_a_tag_line_of_a_helper_module_counts_only_in_a_class_that_a_test_inherits(self) -> None:
        self.write(
            "fakes.py",
            '''
            """Checks: T-AAA-02"""
            import unittest


            class OfflineCase(unittest.TestCase):
                """Checks: T-AAA-02"""

                def helper(self) -> None:
                    """Checks: T-AAA-01"""


            class Helper:
                """Checks: T-AAA-09, garbage"""

                def method(self) -> None:
                    """Targets: x"""
            ''',
        )
        self.write(
            "test_sub.py",
            '''
            from .fakes import OfflineCase


            class SubTest(OfflineCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""
            ''',
        )
        mapped, problems = self.run_map()
        self.assertEqual(mapped, {"test_sub.SubTest.test_a": {"checks": ["T-AAA-01", "T-AAA-02"], "targets": []}})
        self.assertEqual(
            problems,
            [
                *self.stray("fakes.py", 1, 9),
                "fakes.py:13: T-AAA-09 is not a check of the test plan",
                f"fakes.py:13: malformed Checks line: 'garbage' is not {check_map.CHECK_FORM}; separate with commas",
                *self.stray("fakes.py", 13),
                f"fakes.py:16: malformed Targets line: 'x' is not {check_map.TARGET_FORM}; separate with commas",
                *self.stray("fakes.py", 16),
            ],
        )

    def test_inherited_test_methods_are_counted_and_mapped_in_the_subclass_with_its_class_line(self) -> None:
        self.write(
            "test_inherit.py",
            '''
            import unittest


            class BaseTests(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""

                def test_b(self) -> None:
                    """Checks: T-AAA-01"""


            class CopyTests(BaseTests):
                """Checks: T-AAA-02"""

                def test_b(self) -> None:
                    pass
            ''',
        )
        self.assertEqual(
            self.checks(),
            (
                {
                    "test_inherit.BaseTests.test_a": ["T-AAA-01"],
                    "test_inherit.BaseTests.test_b": ["T-AAA-01"],
                    "test_inherit.CopyTests.test_a": ["T-AAA-01", "T-AAA-02"],
                    "test_inherit.CopyTests.test_b": ["T-AAA-02"],
                },
                [],
            ),
        )
        self.assertEqual(self.count_tests(), 4)

    def test_a_test_id_is_the_dotted_module_path_relative_to_the_root(self) -> None:
        self.write("package/__init__.py", "")
        self.write(
            "package/test_deep.py",
            '''
            import unittest


            class DeepTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""
            ''',
        )
        mapped, problems = self.run_map()
        self.assertEqual((list(mapped), problems), (["package.test_deep.DeepTest.test_a"], []))

    def test_a_test_file_below_a_directory_that_is_no_package_is_not_discovered(self) -> None:
        self.write("loose/test_loose.py", ONE_TEST)
        mapped, problems = self.run_map()
        self.assertEqual((mapped, problems), ({}, self.stray("loose/test_loose.py", 6)))
        self.assertEqual(self.count_tests(), 0)

    def test_a_file_that_cannot_be_parsed_and_a_missing_root_are_problems(self) -> None:
        self.write("test_broken.py", "import unittest\n\n\nclass Broken(unittest.TestCase:\n    pass\n")
        missing = self.base / "missing"
        _, problems = check_map.build_map([self.root, missing], self.plan)
        self.assertEqual(
            problems,
            [
                f"{check_map.label(self.root / 'test_broken.py')}:4: cannot parse the file: SyntaxError",
                f"{check_map.label(missing)}: no such test directory",
            ],
        )


class BaseClassTests(MapCase):
    """How a base class is found: through the imports and assignments of its module, as unittest would load it."""

    def write_two_bases(self) -> None:
        for name, check in (("base_a.py", "T-AAA-01"), ("base_b.py", "T-AAA-02")):
            self.write(
                name,
                f'''
                import unittest


                class Base(unittest.TestCase):
                    """Checks: {check}"""
                ''',
            )

    def test_a_base_is_found_through_the_imports_of_its_module_not_by_its_name(self) -> None:
        self.write_two_bases()
        self.write(
            "pkg/__init__.py",
            '''
            import unittest


            class InitTest(unittest.TestCase):
                def test_i(self) -> None:
                    """Checks: GV-01"""
            ''',
        )
        self.write(
            "pkg/base_c.py",
            '''
            import unittest


            class Base(unittest.TestCase):
                """Checks: GV-01"""
            ''',
        )
        self.write(
            "test_sub.py",
            """
            import base_b
            import base_b as other_module
            import pkg.base_c
            from base_a import Base
            from pkg import InitTest
            from .base_b import Base as Other


            class FromTest(Base):
                def test_a(self) -> None:
                    pass


            class AsTest(Other):
                def test_a(self) -> None:
                    pass


            class ModuleTest(base_b.Base):
                def test_a(self) -> None:
                    pass


            class PackageTest(pkg.base_c.Base):
                def test_a(self) -> None:
                    pass


            class ModuleAliasTest(other_module.Base):
                def test_a(self) -> None:
                    pass
            """,
        )
        self.write(
            "pkg/test_up.py",
            """
            from ..base_a import Base as Up


            class UpTest(Up):
                def test_a(self) -> None:
                    pass
            """,
        )
        self.write("star_source.py", "_Base = None\n")
        self.write(
            "test_star.py",
            """
            import unittest

            _Base = unittest.TestCase
            from base_b import *
            from star_source import *


            class StarTest(Base):
                def test_a(self) -> None:
                    pass


            class PrivateTest(_Base):
                def test_a(self) -> None:
                    pass
            """,
        )
        self.assertEqual(
            self.checks(),
            (
                {
                    "pkg.InitTest.test_i": ["GV-01"],
                    "pkg.test_up.UpTest.test_a": ["T-AAA-01"],
                    "test_sub.FromTest.test_a": ["T-AAA-01"],
                    "test_sub.AsTest.test_a": ["T-AAA-02"],
                    "test_sub.ModuleTest.test_a": ["T-AAA-02"],
                    "test_sub.PackageTest.test_a": ["GV-01"],
                    "test_sub.ModuleAliasTest.test_a": ["T-AAA-02"],
                    "test_star.StarTest.test_a": ["T-AAA-02"],
                },
                [],
            ),
        )
        self.assertEqual(self.count_tests(), 9)

    def test_an_absolute_import_may_carry_the_path_of_the_root_from_a_top_level_directory_above_it(self) -> None:
        self.write_two_bases()
        self.write(
            "test_sub.py",
            """
            from tests import base_a
            from tests.base_b import Base


            class SubTest(Base):
                def test_a(self) -> None:
                    pass


            class PackageModuleTest(base_a.Base):
                def test_a(self) -> None:
                    pass
            """,
        )
        expected = {"test_sub.SubTest.test_a": ["T-AAA-02"], "test_sub.PackageModuleTest.test_a": ["T-AAA-01"]}
        self.assertEqual(self.checks(), (expected, []))

    def test_a_base_name_that_nothing_binds_means_the_one_class_of_that_name_and_two_are_a_problem(self) -> None:
        self.write_two_bases()
        self.write(
            "fakes.py",
            '''
            import unittest


            class OnlyCase(unittest.TestCase):
                """Checks: GV-01"""
            ''',
        )
        self.write(
            "test_free.py",
            """
            from somewhere import *


            class OnlyTest(OnlyCase):
                def test_a(self) -> None:
                    pass


            class AmbiguousTest(Base):
                def test_a(self) -> None:
                    pass


            class StarModuleTest(unittest.TestCase):
                def test_a(self) -> None:
                    pass
            """,
        )
        mapped, problems = self.checks()
        self.assertEqual(mapped, {"test_free.OnlyTest.test_a": ["GV-01"]})
        self.assertEqual(self.count_tests(), 2)
        message = "the base Base of class AmbiguousTest is ambiguous: 2 classes of the root have that name"
        unused = self.stray("base_a.py", 5) + self.stray("base_b.py", 5)
        self.assertEqual(problems, [*unused, f"test_free.py:9: {message}; import it from its module"])

    def test_a_mixin_of_the_root_gives_its_test_methods_and_its_class_line(self) -> None:
        self.write(
            "test_mixin.py",
            '''
            import unittest


            class Mixin:
                """Checks: T-AAA-02"""

                def test_from_mixin(self) -> None:
                    pass


            class RealTest(Mixin, unittest.TestCase):
                pass
            ''',
        )
        self.assertEqual(self.checks(), ({"test_mixin.RealTest.test_from_mixin": ["T-AAA-02"]}, []))
        self.assertEqual(self.count_tests(), 1)

    def test_aliases_and_classes_in_if_try_and_with_blocks_are_followed(self) -> None:
        self.write(
            "test_alias.py",
            '''
            import contextlib
            import sys
            import unittest as ut
            from unittest import TestCase as TC

            Base: type = ut.TestCase
            Missing = Base.not_a_class


            class AliasTest(TC):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""


            class AssignedTest(Base):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""


            if sys.version_info >= (3, 0):

                class IfTest(ut.TestCase):
                    def test_a(self) -> None:
                        """Checks: T-AAA-01"""

            else:

                class ElseTest(ut.TestCase):
                    def test_a(self) -> None:
                        """Checks: T-AAA-01"""

            try:
                pass
            except ImportError:

                class ExceptTest(ut.TestCase):
                    def test_a(self) -> None:
                        """Checks: T-AAA-01"""

            else:

                class TryTest(ut.TestCase):
                    def test_a(self) -> None:
                        """Checks: T-AAA-01"""

            finally:

                class FinallyTest(ut.TestCase):
                    def test_a(self) -> None:
                        """Checks: T-AAA-01"""

            with contextlib.suppress(ImportError):

                class WithTest(ut.TestCase):
                    def test_a(self) -> None:
                        """Checks: T-AAA-01"""


            class UnknownTest(Missing):
                def test_a(self) -> None:
                    pass
            ''',
        )
        mapped, problems = self.run_map()
        names = ("Alias", "Assigned", "Else", "Except", "Finally", "If", "Try", "With")
        self.assertEqual((sorted(mapped), problems), ([f"test_alias.{name}Test.test_a" for name in names], []))
        self.assertEqual(self.count_tests(), 8)

    def test_the_last_definition_of_a_class_counts_and_a_method_assigned_to_a_test_name_is_a_test(self) -> None:
        self.write(
            "test_names.py",
            '''
            import unittest


            class SameTest(unittest.TestCase):
                def test_old(self) -> None:
                    """Checks: T-AAA-01"""


            class SameTest(unittest.TestCase):  # noqa: F811
                def test_new(self) -> None:
                    """Checks: T-AAA-02"""

                test_alias = test_new
                test_flag = True

                def test_shadowed(self) -> None:
                    """Checks: T-AAA-02"""

                test_shadowed = None


            class AssignedAwayTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""


            class DefinedAwayTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""


            AssignedAwayTest, Other = None, None


            def DefinedAwayTest() -> None:  # noqa: N802
                pass
            ''',
        )
        mapped, problems = self.checks()
        self.assertEqual(
            mapped, {"test_names.SameTest.test_new": ["T-AAA-02"], "test_names.SameTest.test_alias": ["T-AAA-02"]}
        )
        self.assertEqual(problems, self.stray("test_names.py", 6, 17, 24, 29))
        self.assertEqual(self.count_tests(), 2)

    def test_a_test_class_that_a_second_test_module_imports_runs_there_again(self) -> None:
        self.write(
            "test_base.py",
            '''
            import unittest


            class SharedTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""

                def test_b(self) -> None:
                    """Targets: app.gate:decide"""
            ''',
        )
        self.write("test_user.py", "from test_base import SharedTest\n\nAlias = SharedTest\n")
        mapped, problems = self.checks()
        self.assertEqual(mapped, {"test_base.SharedTest.test_a": ["T-AAA-01"], "test_base.SharedTest.test_b": []})
        self.assertEqual(problems, ["test_base.py:8: test_base.SharedTest.test_b declares targets but names no check"])
        self.assertEqual(self.count_tests(), 6)

    def test_the_module_line_is_that_of_the_module_of_the_test_class_not_of_an_inherited_method(self) -> None:
        self.write(
            "test_base.py",
            '''
            """Checks: T-AAA-01"""
            import unittest


            class BaseTest(unittest.TestCase):
                def test_a(self) -> None:
                    pass
            ''',
        )
        self.write(
            "test_heir.py",
            '''
            """Checks: T-AAA-02"""
            import test_base


            class HeirTest(test_base.BaseTest):
                pass
            ''',
        )
        expected = {"test_base.BaseTest.test_a": ["T-AAA-01"], "test_heir.HeirTest.test_a": ["T-AAA-02"]}
        self.assertEqual(self.checks(), (expected, []))
        self.assertEqual(self.count_tests(), 2)

    def test_run_test_is_the_test_of_a_test_class_without_test_methods(self) -> None:
        self.write(
            "test_run.py",
            '''
            import unittest


            class RunTest(unittest.TestCase):
                def runTest(self) -> None:
                    """Checks: T-AAA-01"""


            class BothTest(unittest.TestCase):
                def runTest(self) -> None:
                    """Checks: T-AAA-02"""

                def test_a(self) -> None:
                    pass
            ''',
        )
        self.assertEqual(self.checks(), ({"test_run.RunTest.runTest": ["T-AAA-01"]}, self.stray("test_run.py", 11)))
        self.assertEqual(self.count_tests(), 2)

    def test_a_test_runs_the_method_of_the_first_class_in_the_method_resolution_order(self) -> None:
        self.write(
            "test_diamond.py",
            '''
            import unittest


            class TopTest(unittest.TestCase):
                def test_x(self) -> None:
                    """Checks: T-AAA-01"""


            class LeftTest(TopTest):
                pass


            class RightTest(TopTest):
                def test_x(self) -> None:
                    """Checks: T-AAA-02"""


            class BottomTest(LeftTest, RightTest):
                pass
            ''',
        )
        mapped, problems = self.checks()
        self.assertEqual((mapped["test_diamond.BottomTest.test_x"], problems), (["T-AAA-02"], []))

    def test_a_class_that_inherits_from_itself_or_whose_bases_cannot_be_ordered_is_a_problem(self) -> None:
        self.write(
            "test_bad_bases.py",
            """
            import unittest


            class LoopTest(Later):
                def test_a(self) -> None:
                    pass


            class Later(LoopTest, unittest.TestCase):
                pass


            class OrderTest(unittest.TestCase, Later):
                def test_b(self) -> None:
                    pass


            class TopTest(unittest.TestCase):
                pass


            class MidTest(TopTest):
                pass


            class TangledTest(TopTest, MidTest):
                def test_c(self) -> None:
                    pass
            """,
        )
        self.assertEqual(self.count_tests(), 0)
        mapped, problems = self.run_map()
        self.assertEqual(mapped, {})
        self.assertEqual(
            problems,
            [
                "test_bad_bases.py:4: class LoopTest inherits from itself",
                "test_bad_bases.py:26: Python cannot order the bases of class TangledTest",
            ],
        )


class CommandLineTests(MapCase):
    def setUp(self) -> None:
        super().setUp()
        self.write("test_one.py", ONE_TEST)

    def main(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_map.main(["--root", str(self.root), "--test-plan", str(self.plan), *arguments])
        return code, out.getvalue(), err.getvalue()

    def test_the_map_is_sorted_json_and_the_same_tree_gives_the_same_bytes(self) -> None:
        self.write(
            "test_two.py",
            '''
            import unittest


            class ZuluTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""


            class AlphaTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-01"""
            ''',
        )
        first, second = self.base / "first.json", self.base / "second.json"
        self.assertEqual(self.main("--out", str(first))[0], 0)
        self.assertEqual(self.main("--out", str(second))[0], 0)
        text = first.read_text(encoding="ascii")
        self.assertEqual(text, second.read_text(encoding="ascii"))
        document = json.loads(text)
        self.assertEqual(text, json.dumps(document, indent=2, sort_keys=True) + "\n")
        self.assertEqual(document["schema"], check_map.SCHEMA)
        root = check_map.label(self.root)
        tests = ["test_one.OneTest.test_a", "test_two.AlphaTest.test_a", "test_two.ZuluTest.test_a"]
        self.assertEqual(document["by_check"], {"T-AAA-01": [f"{root}::{test_id}" for test_id in tests]})
        self.assertEqual(document["roots"][root]["test_count"], 3)
        self.assertEqual(document["roots"][root]["report_prefix"], "")
        self.assertEqual(document["problems"], [])

    def test_without_out_the_map_goes_to_standard_output(self) -> None:
        code, printed, err = self.main()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(printed)["schema"], check_map.SCHEMA)
        self.assertEqual(err, "check map: 0 problems\n")

    def test_a_problem_exits_1_is_named_on_standard_error_and_the_map_is_still_written(self) -> None:
        self.write(
            "test_two.py",
            '''
            import unittest


            class TwoTest(unittest.TestCase):
                def test_a(self) -> None:
                    """Checks: T-AAA-09"""
            ''',
        )
        out = self.base / "map.json"
        code, _, err = self.main("--out", str(out))
        self.assertEqual(code, 1)
        self.assertIn("problem: ", err)
        self.assertIn("T-AAA-09 is not a check of the test plan", err)
        self.assertTrue(err.endswith("check map: 1 problems\n"))
        self.assertEqual(len(json.loads(out.read_text(encoding="ascii"))["problems"]), 1)

    def test_an_existing_out_file_is_refused_and_kept_and_the_problems_are_still_named(self) -> None:
        self.write("test_two.py", ONE_TEST.replace("T-AAA-01", "T-AAA-09"))
        out = self.base / "map.json"
        out.write_text("kept\n", encoding="ascii")
        code, _, err = self.main("--out", str(out))
        self.assertEqual(code, 2)
        self.assertIn("cannot write the map", err)
        self.assertIn("T-AAA-09 is not a check of the test plan", err)
        self.assertTrue(err.endswith("check map: 1 problems\n"))
        self.assertEqual(out.read_text(encoding="ascii"), "kept\n")


class ReportPrefixTests(MapCase):
    def prefix(self, top: Path | None) -> tuple[object, list[str]]:
        document, problems = check_map.build_map([self.root], self.plan, {self.root: top})
        return cast(dict[str, Any], document["roots"])[check_map.label(self.root)]["report_prefix"], problems

    def test_the_report_prefix_is_the_dotted_path_of_the_root_below_its_top_level_directory(self) -> None:
        self.assertEqual(self.prefix(self.base), ("tests.", []))
        self.assertEqual(self.prefix(self.root), ("", []))
        self.assertEqual(self.prefix(self.base.parent), (f"{self.base.name}.tests.", []))

    def test_an_unrecorded_or_unrelated_top_level_directory_is_a_problem(self) -> None:
        label = check_map.label(self.root)
        self.assertEqual(
            self.prefix(None),
            (None, [f"{label}: no discovery command is recorded for this test root in DISCOVERY_TOPS"]),
        )
        other = self.base / "other"
        expected = f"{label}: the test root lies outside its top-level directory {check_map.label(other)}"
        self.assertEqual(self.prefix(other), (None, [expected]))

    def test_a_default_root_given_on_the_command_line_keeps_its_recorded_prefix(self) -> None:
        out = self.base / "map.json"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = check_map.main(
                ["--root", str(ASSIGNMENT_ROOT / "spikes" / "a3_bakeoff" / "tests"), "--out", str(out)]
            )
        self.assertEqual(code, 0, err.getvalue())
        roots = json.loads(out.read_text(encoding="ascii"))["roots"]
        self.assertEqual(roots["spikes/a3_bakeoff/tests"]["report_prefix"], "spikes.a3_bakeoff.tests.")


class RealTreeTests(unittest.TestCase):
    def test_the_assignment_tests_map_without_a_problem_and_cover_each_m1_check_with_offline_code(self) -> None:
        with tempfile.TemporaryDirectory() as workspace:
            out = Path(workspace) / "map.json"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = check_map.main(["--out", str(out)])
            document = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual((code, document["problems"]), (0, []), err.getvalue())
        self.assertEqual(sorted(document["roots"]), sorted(check_map.label(path) for path in check_map.default_roots()))
        self.assertIn("tests", document["roots"])
        for root, entry in document["roots"].items():
            with self.subTest(root=root):
                self.assertGreater(entry["test_count"], 0)
                self.assertIsInstance(entry["report_prefix"], str)
        for check in M1_OFFLINE_CHECKS:
            with self.subTest(check=check):
                self.assertGreater(len(document["by_check"].get(check, [])), 0, "no test names this check")

    def test_the_recorded_top_level_directories_are_those_of_the_documented_discovery_commands(self) -> None:
        documents = [ASSIGNMENT_ROOT / "AGENTS.md", *sorted((ASSIGNMENT_ROOT / "spikes").glob("*/README.md"))]
        commands: dict[str, set[str]] = {}
        for document in documents:
            text = document.read_text(encoding="utf-8")
            for match in re.finditer(r"unittest discover -s (\S+)(?: -t (\S+))?", text):
                commands.setdefault(match[1], set()).add(match[2] or match[1])
        self.assertEqual(commands, {root: {top} for root, top in check_map.DISCOVERY_TOPS.items()})

    def test_the_test_count_of_tests_is_the_count_of_unittest_discovery(self) -> None:
        tests = ASSIGNMENT_ROOT / "tests"
        saved = list(sys.path)
        try:
            loader = unittest.TestLoader()
            suite = loader.discover(str(tests), pattern="test_*.py", top_level_dir=str(tests))
        finally:
            sys.path[:] = saved
        self.assertEqual(loader.errors, [])
        skipped = [test.id() for test in _flatten(suite) if test.id().startswith("unittest.loader.ModuleSkipped.")]
        if skipped:
            # A module that raises SkipTest at import (the application tests on an interpreter without the
            # locked packages) counts as one skipped test here, so the counts can be compared only where
            # every module imports; the locked environment runs this comparison in full.
            self.skipTest(f"{len(skipped)} test module(s) skipped at import on this interpreter")
        document, _ = check_map.build_map([tests], ASSIGNMENT_ROOT / "planning" / "TEST_PLAN.md")
        self.assertEqual(cast(dict[str, Any], document["roots"])["tests"]["test_count"], suite.countTestCases())


def _flatten(suite: unittest.TestSuite) -> list[unittest.TestCase]:
    tests: list[unittest.TestCase] = []
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            tests.extend(_flatten(item))
        else:
            tests.append(item)
    return tests


if __name__ == "__main__":
    unittest.main()
