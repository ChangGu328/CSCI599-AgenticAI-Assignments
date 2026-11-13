"""Keep the plan documents consistent after the amendments of ADR 0034.

What this test enforces:

- planning/milestones.json, the "Exit checks" lines of planning/MILESTONES.md and
  the Milestone cells of planning/TEST_PLAN.md name the same checks for the same
  milestones.
- The clauses moved by ADR 0034 item D9 keep their text and appear under the
  milestone that now owes them.
- Every check row amended by ADR 0034 cites that record and carries the accepted
  wording.
- The Modelfile of the local model variant is tracked, and README.md states both
  model names.
- The keep-alive setting of the laptop (ADR 0034 item D6, option B) has a tracked
  launch-agent template and setup instructions, and README.md points at both.

It proves that the documents say what was decided. It proves nothing about whether
a check has run or passed.
"""

from __future__ import annotations

import json
import plistlib
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLANNING = ROOT / "planning"
MODELFILE = ROOT / "laptop" / "gemma4-a3-e2b-mlx.Modelfile"
KEEP_ALIVE_TEMPLATE = ROOT / "laptop" / "local.a3.ollama-keepalive.plist.template"
KEEP_ALIVE_GUIDE = ROOT / "laptop" / "ollama-keep-alive.md"
KEEP_ALIVE_EVIDENCE = "planning/evidence/m2-adr0034-keep-alive-field-20261113.json"
BASE_TAG = "gemma4:e2b-mlx"
VARIANT_TAG = "gemma4-a3:e2b-mlx"

CHECK_ID = re.compile(r"(?<![\w-])(?:T-[A-Z]+-[0-9]{2}|GT-[0-9]{2})(?![\w-])")
MILESTONE_ID = re.compile(r"(?<![\w-])M[0-9]+(?![\w-])")
UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")
AMENDED_ROWS = (
    "T-SEC-19",
    "T-SEC-05",
    "T-PRO-14",
    "T-ROUTE-20",
    "T-ROUTE-15",
    "T-PRO-12",
    "T-SKILL-04",
    "T-SEC-18",
    "T-REL-07",
    "T-ROUTE-09",
    "T-ROUTE-06",
    "T-DOC-05",
    "T-ROUTE-05",
    "T-ROUTE-10",
    "T-ROUTE-11",
)


def flat(text: str) -> str:
    """Collapse line breaks and runs of spaces, so a wrapped sentence can be found."""
    return " ".join(text.split())


def check_rows() -> dict[str, list[str]]:
    """Map each check ID of TEST_PLAN.md to the cells of its row."""
    rows: dict[str, list[str]] = {}
    for line in (PLANNING / "TEST_PLAN.md").read_text(encoding="ascii").splitlines():
        if not line.startswith("| "):
            continue
        cells = [cell.strip() for cell in UNESCAPED_PIPE.split(line.strip().strip("|"))]
        if len(cells) == 6 and CHECK_ID.fullmatch(cells[0]):
            rows[cells[0]] = cells
    return rows


def milestone_checks() -> dict[str, list[str]]:
    """Map each milestone ID to the check IDs of its acceptance list, in order."""
    definitions = json.loads((PLANNING / "milestones.json").read_text(encoding="ascii"))
    return {
        item["id"]: [entry for entry in item["acceptance"] if CHECK_ID.fullmatch(entry)]
        for item in definitions
    }


def milestone_sections() -> dict[str, str]:
    """Map each milestone ID to its section of MILESTONES.md."""
    text = (PLANNING / "MILESTONES.md").read_text(encoding="ascii")
    sections: dict[str, str] = {}
    for part in re.split(r"(?m)^## ", text)[1:]:
        sections[part.split(" ", 1)[0]] = part
    return sections


def exit_line(section: str) -> str:
    lines = [line for line in section.splitlines() if line.startswith("- Exit checks (")]
    if len(lines) != 1:
        raise AssertionError(f"expected exactly 1 exit-check line, found {len(lines)}")
    return lines[0]


class MilestoneConsistencyTest(unittest.TestCase):
    def test_milestones_md_lists_the_checks_of_milestones_json(self) -> None:
        sections = milestone_sections()
        for milestone, expected in milestone_checks().items():
            with self.subTest(milestone=milestone):
                line = exit_line(sections[milestone])
                head, _, tail = line.partition("):")
                count = re.match(r"- Exit checks \(([0-9]+)", head)
                assert count is not None
                listed = [name for name in CHECK_ID.findall(tail) if name.startswith("T-")]
                self.assertEqual(listed, [name for name in expected if name.startswith("T-")])
                self.assertEqual(int(count.group(1)), len(listed))

    def test_milestone_cells_match_milestones_json(self) -> None:
        owed: dict[str, set[str]] = {}
        for milestone, names in milestone_checks().items():
            for name in names:
                owed.setdefault(name, set()).add(milestone)
        for name, cells in check_rows().items():
            with self.subTest(check=name):
                self.assertEqual(set(MILESTONE_ID.findall(cells[5])), owed.get(name, set()))


class MovedClausesTest(unittest.TestCase):
    """ADR 0034 item D9: three clauses move; text and thresholds stay."""

    def test_the_skill_usage_clause_is_owed_at_m6(self) -> None:
        row = check_rows()["T-SKILL-04"]
        self.assertEqual(set(MILESTONE_ID.findall(row[5])), {"M3", "M6", "M10"})
        self.assertIn("M6: used by at least 1 proactive feature or grader task", row[3])
        self.assertIn("T-SKILL-04", milestone_checks()["M6"])
        self.assertIn("used by at least 1 proactive feature or grader task", self.section("M6"))

    def test_the_send_path_clause_is_owed_at_m4(self) -> None:
        row = check_rows()["T-SEC-18"]
        self.assertEqual(set(MILESTONE_ID.findall(row[5])), {"M3", "M4", "M7"})
        self.assertIn("M4: the only send path is the gated tool", row[3])
        self.assertIn("T-SEC-18", milestone_checks()["M4"])
        self.assertIn("the only send path is the gated tool", self.section("M4"))

    def test_the_static_configuration_check_is_owed_at_m7(self) -> None:
        row = check_rows()["T-SEC-18"]
        self.assertIn("M7: 0 auto-reply send paths enabled", row[3])
        self.assertIn("T-SEC-18", milestone_checks()["M7"])
        self.assertIn("0 auto-reply send paths enabled", self.section("M7"))

    def test_m3_keeps_both_checks_with_their_remaining_clauses(self) -> None:
        names = milestone_checks()["M3"]
        self.assertIn("T-SKILL-04", names)
        self.assertIn("T-SEC-18", names)
        self.assertIn(
            "M3: 1 draft created and still unsent in the mailbox after 10 minutes",
            check_rows()["T-SEC-18"][3],
        )
        self.assertIn("ADR 0034", exit_line(milestone_sections()["M3"]))

    @staticmethod
    def section(milestone: str) -> str:
        return flat(milestone_sections()[milestone])


class AmendedRowsTest(unittest.TestCase):
    def test_every_amended_row_cites_adr_0034(self) -> None:
        rows = check_rows()
        for name in AMENDED_ROWS:
            with self.subTest(check=name):
                self.assertIn("ADR 0034", rows[name][3])

    def test_t1_the_five_seconds_apply_to_the_refusal(self) -> None:
        rows = check_rows()
        for name in ("T-SEC-19", "T-SEC-05"):
            with self.subTest(check=name):
                criterion = rows[name][3]
                self.assertIn("entry of `pre_tool_call` to the blocked tool result", criterion)
                self.assertIn("under 5 s", criterion)
                self.assertIn("the whole blocked turn is timed", criterion)
                self.assertIn("under the 120 s web UI limit", criterion)
                self.assertIn("miss as first written", criterion)

    def test_t2_the_tick_clause_names_the_interval_and_the_gap(self) -> None:
        criterion = check_rows()["T-PRO-14"][3]
        self.assertIn("configured tick interval is at most 60 s", criterion)
        self.assertIn("each measured gap between ticks is at most 65 s", criterion)
        self.assertIn("mean and the maximum gap are recorded", criterion)
        self.assertIn("miss as first written", criterion)

    def test_t3_the_tag_clause_accepts_the_tracked_variant(self) -> None:
        rows = check_rows()
        self.assertIn(
            "a gemma4 tag or a variant created from one by the tracked Modelfile",
            rows["T-ROUTE-20"][3],
        )
        self.assertIn("ADR 0020", rows["T-ROUTE-15"][3])
        self.assertIn("not a model switch", rows["T-ROUTE-15"][3])

    def test_d8_the_run_now_mark_is_logged_by_the_operator_path(self) -> None:
        criterion = check_rows()["T-PRO-12"][3]
        self.assertIn("logged by the operator path", criterion)
        self.assertIn("job name", criterion)
        self.assertIn("`trigger: run_now`", criterion)

    def test_d3_the_private_turn_above_the_working_window_is_a_named_case(self) -> None:
        rows = check_rows()
        method, criterion = rows["T-ROUTE-06"][2], rows["T-ROUTE-06"][3]
        self.assertIn("above the router working window", method)
        self.assertIn("ADR 0034 item D3", criterion)
        self.assertIn("`privacy_sensitive_exceeds_local_window`", criterion)
        self.assertIn("`A3_LOCAL_CONTEXT_TOKENS`", criterion)
        self.assertIn("at or below it", criterion)
        # The clauses the row had before stay in it.
        self.assertIn("the cloud upstream receives the private text 0 times", criterion)
        self.assertIn("`privacy_sensitive_local_unavailable`", criterion)
        self.assertIn("0 undocumented cases", criterion)
        doc = rows["T-DOC-05"][3]
        self.assertIn("ADR 0034 item D3", doc)
        self.assertIn("`private_turn_exceeds_local_window`", doc)
        self.assertIn("every claim maps to 1 passing test and 1 log example", doc)
        self.assertIn("0 absolute claims", doc)

    def test_d3_the_history_marker_rows_carry_the_size_condition(self) -> None:
        """T-ROUTE-05 and ROUTE-45 named two privacy reasons with no size condition."""
        criterion = check_rows()["T-ROUTE-05"][3]
        requirements = (PLANNING / "REQUIREMENTS.md").read_text(encoding="ascii")
        (requirement,) = [
            line for line in requirements.splitlines() if line.startswith("| ROUTE-45 |")
        ]
        for name, text in (("T-ROUTE-05", criterion), ("ROUTE-45", requirement)):
            with self.subTest(row=name):
                self.assertIn("ADR 0034 item D3", text)
                self.assertIn("estimated prompt inside the router working window", text)
                self.assertIn("`privacy_sensitive_exceeds_local_window`", text)
                self.assertIn("above that window", text)
                # The clauses the row had before stay in it.
                self.assertIn("`privacy_sensitive` (local up)", text)
                self.assertIn("`privacy_sensitive_local_unavailable` (local down)", text)
                self.assertIn("`privacyInHistory` true", text)
                self.assertIn("never change the route", text)
        self.assertIn("All calls of one turn reuse the first decision", criterion)
        # A turn whose remembered route was lost is decided again; the row says so.
        self.assertIn("while the route of the turn is remembered", criterion)

    def test_d3_the_lost_route_is_part_of_the_named_case(self) -> None:
        criterion = check_rows()["T-ROUTE-06"][3]
        self.assertIn("on the call that decides the turn", criterion)
        self.assertIn("route of the turn is no longer remembered", criterion)
        self.assertIn("0 undocumented cases", criterion)

    def test_d5_small_helper_calls_have_a_limit_and_large_ones_keep_the_deadline(self) -> None:
        criterion = check_rows()["T-ROUTE-10"][3]
        for phrase in (
            "ADR 0034 item D5",
            "a disclosed re-decision after a miss, not a pass",
            "estimated prompt below 2000 tokens (`A3_HELPER_SMALL_PROMPT_TOKENS`)",
            "9 s (`A3_HELPER_SMALL_LIMIT_SECONDS`) until its reply starts",
            "with local up and with local down",
            "gets the synthetic message",
            "0 cloud calls started by the limit",
            "at or above 2000 estimated tokens keeps the total deadline",
            "`planning/evidence/m1-m3-laptop-live-checks-20261113.json`",
            "title calls 7.03 s and 5.88 s at about 270 estimated tokens",
            "compression calls 34.39 s and 10.33 s at 5292 and 6817 estimated tokens",
            # The clauses the row had before stay in it.
            "4 of 4",
            "auxiliary calls log `auxiliary_task`",
            "never block when local is down",
            "return within 10 s",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, criterion)
        self.assertTrue(
            (ROOT / "planning/evidence/m1-m3-laptop-live-checks-20261113.json").is_file()
        )

    def test_d10_the_deadline_runs_until_the_reply_starts(self) -> None:
        self.assertIn("until the reply starts", check_rows()["T-REL-07"][3])

    def test_d10_the_probe_defaults_are_the_accepted_ones(self) -> None:
        criterion = check_rows()["T-ROUTE-09"][3]
        self.assertIn("ADR 0034 item D10", criterion)
        self.assertIn("Probe interval 20 s (configurable)", criterion)
        self.assertIn("probe timeout 5 s", criterion)
        self.assertIn("3 s after the first", criterion)
        self.assertIn("first written with a 30 s interval", criterion)
        self.assertNotIn("Probe interval 30 s", criterion)

    def test_d7_the_scheduler_rules_are_written_in_the_plan(self) -> None:
        plan = flat((PLANNING / "IMPLEMENTATION_PLAN.md").read_text(encoding="ascii"))
        for phrase in (
            "Scheduler rules (ADR 0034 item D7",
            "script-gated",
            "state-based",
            "a skipped slot delays the work by one poll and loses nothing",
            "first seconds of a minute",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, plan)
        self.assertIn("first seconds of a minute", flat(milestone_sections()["M7"]))

    def test_d6_the_router_sends_no_keep_alive_and_the_laptop_sets_it(self) -> None:
        criterion = check_rows()["T-ROUTE-11"][3]
        for phrase in (
            "ADR 0034 item D6, option B",
            "the router sends none; the laptop sets it",
            "0 uses of a keep-alive request field in the router source",
            "HTTP 200 and left the expiry at the server value",
            f"`{KEEP_ALIVE_EVIDENCE}`",
            "`laptop/ollama-keep-alive.md`",
            'first written as "and a long keep-alive (amended by ADR 0023)"',
            "a disclosed re-decision, not a pass",
            # The clauses the row had before stay in it.
            "0 hardcoded sample tags",
            "`socks5h://127.0.0.1:1055`",
            "`ALL_PROXY` and `HTTP_PROXY` are not read",
            "cloud clients use no proxy",
            "local requests set reasoning effort `low` (ADR 0021 item 3)",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, criterion)
        self.assertTrue((ROOT / KEEP_ALIVE_EVIDENCE).is_file())

    def test_d6_the_reboot_check_is_part_of_the_deployed_laptop_check(self) -> None:
        criterion = check_rows()["T-ROUTE-20"][3]
        _, _, deployed = criterion.partition("M8 (deployed):")
        for phrase in (
            "the same four facts after a deployed tool turn and after a laptop reboot",
            "ADR 0034 item D6",
            "`launchctl getenv OLLAMA_KEEP_ALIVE` prints `60m`",
            "`ollama ps` right after one local request shows UNTIL above 50 minutes",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, deployed)


class LaptopKeepAliveTest(unittest.TestCase):
    """ADR 0034 item D6, option B: the laptop setting is tracked as a template and a guide."""

    def test_the_template_is_a_launch_agent_that_sets_60_minutes_at_login(self) -> None:
        raw = KEEP_ALIVE_TEMPLATE.read_bytes()
        self.assertTrue(raw.isascii())
        agent = plistlib.loads(raw)
        self.assertEqual(
            agent,
            {
                "Label": "local.a3.ollama-keepalive",
                "ProgramArguments": ["/bin/launchctl", "setenv", "OLLAMA_KEEP_ALIVE", "60m"],
                "RunAtLoad": True,
            },
        )
        self.assertNotIn("/Users/", raw.decode("ascii"))

    def test_the_guide_gives_the_install_the_check_and_the_limits(self) -> None:
        raw = KEEP_ALIVE_GUIDE.read_bytes()
        self.assertTrue(raw.isascii())
        guide = flat(raw.decode("ascii"))
        for phrase in (
            "laptop/local.a3.ollama-keepalive.plist.template",
            "$HOME/Library/LaunchAgents/local.a3.ollama-keepalive.plist",
            "/bin/launchctl setenv OLLAMA_KEEP_ALIVE 60m",
            "launchctl getenv OLLAMA_KEEP_ALIVE",
            "ollama ps",
            "Reboot check",
            "only when Ollama starts after the launch agent has run",
            "not verified across a restart of the laptop",
            "The router sends no keep-alive field",
            KEEP_ALIVE_EVIDENCE,
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, guide)
        self.assertNotIn("/Users/", guide)

    def test_the_readme_points_at_the_template_and_the_guide(self) -> None:
        readme = flat((ROOT / "README.md").read_text(encoding="ascii"))
        for phrase in (
            "`laptop/local.a3.ollama-keepalive.plist.template`",
            "`laptop/ollama-keep-alive.md`",
            "`OLLAMA_KEEP_ALIVE`",
            "ADR 0034 item D6",
            "answered HTTP 200 and ignored it",
            f"`{KEEP_ALIVE_EVIDENCE}`",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, readme)


class LocalModelVariantTest(unittest.TestCase):
    """ADR 0034 item T3: the variant's Modelfile is tracked and both names are stated."""

    def directives(self) -> list[list[str]]:
        text = MODELFILE.read_text(encoding="ascii")
        return [
            line.split() for line in text.splitlines() if line.strip() and not line.startswith("#")
        ]

    def test_the_modelfile_derives_the_variant_from_the_base_tag(self) -> None:
        self.assertEqual(self.directives(), [["FROM", BASE_TAG], ["PARAMETER", "num_ctx", "65536"]])

    def test_the_readme_states_both_names_and_the_modelfile(self) -> None:
        readme = flat((ROOT / "README.md").read_text(encoding="ascii"))
        self.assertIn(f"`{BASE_TAG}`", readme)
        self.assertIn(f"`{VARIANT_TAG}`", readme)
        self.assertIn("`laptop/gemma4-a3-e2b-mlx.Modelfile`", readme)
        self.assertIn(f"| `A3_LOCAL_MODEL` | `{VARIANT_TAG}` |", readme)


if __name__ == "__main__":
    unittest.main()
