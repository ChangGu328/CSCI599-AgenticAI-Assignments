"""Offline verifier safety checks; doubles never count as live MCP evidence."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import time
import types
import unittest
from contextlib import asynccontextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
import psutil

from scripts import verify_m3


class M3VerifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="a1-m3-verifier-test-")
        self.root = Path(self.temporary.name)
        (self.root / "planning/evidence").mkdir(parents=True)
        self.output = "planning/evidence/m3-open-meteo-test-20260930.json"
        self.private = "private-only-test-value"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def invoke(self, *flags: str) -> tuple[int, str]:
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(stream):
            status = verify_m3.main(list(flags), root=self.root, environment={})
        return status, stream.getvalue()

    def write_fixtures(self) -> None:
        (self.root / "data/notes").mkdir(parents=True)
        (self.root / "data/notes/public.md").write_text("# Public note\nPublic fixture content.\n")

    def test_no_implicit_mode_or_paid_action(self) -> None:
        cases = (
            (),
            ("--output", self.output),
            ("--online",),
            ("--http", "--offline", "--output", self.output),
            ("--online", "--http", "--output", self.output),
        )
        for flags in cases:
            with self.subTest(flags=flags), patch.object(verify_m3, "run_probe") as run:
                with self.assertRaises(SystemExit):
                    self.invoke(*flags)
                run.assert_not_called()
        self.assertFalse((self.root / self.output).exists())

    def test_report_reserved_privately_before_each_explicit_mode(self) -> None:
        for mode in ("offline", "online", "http"):
            output = f"planning/evidence/m3-open-meteo-test-{mode}-20260930.json"

            def probe(
                _root: Path, _env: object, selected: str, expected=mode, target_name=output
            ) -> dict[str, object]:
                self.assertEqual(selected, expected)
                target = self.root / target_name
                self.assertTrue(target.is_file())
                self.assertEqual(target.stat().st_mode & 0o777, 0o600)
                return {"status": "passed", "mode": "offline_test_double"}

            with patch.object(verify_m3, "run_probe", side_effect=probe):
                code, _ = self.invoke("--" + mode, "--output", output)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads((self.root / output).read_text())["status"], "passed")

    def test_existing_evidence_is_not_replaced_or_used_for_a_paid_call(self) -> None:
        original = "Old immutable report.\n"
        (self.root / self.output).write_text(original)
        with patch.object(verify_m3, "run_probe") as run:
            code, _ = self.invoke("--http", "--output", self.output)
        self.assertEqual(code, 2)
        run.assert_not_called()
        self.assertEqual((self.root / self.output).read_text(), original)

    def test_unsafe_output_paths_and_directory_links_rejected(self) -> None:
        for path in (
            "/tmp/m3-report.json",
            "planning/evidence/../m3-report.json",
            "planning/evidence/m2-report.json",
            "planning/evidence/m3-open-meteo-test/child.json",
            "planning/evidence/m3-legacy-name.json",
            "planning/evidence/m3-open-meteo-missing-date.json",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                verify_m3.validate_output(self.root, path)
        (self.root / self.output).symlink_to(self.root / "missing")
        with self.assertRaises(ValueError):
            verify_m3.reserve_output(self.root, self.output)
        (self.root / self.output).unlink()
        (self.root / "planning/evidence").rmdir()
        (self.root / "elsewhere").mkdir()
        (self.root / "planning/evidence").symlink_to(self.root / "elsewhere")
        with self.assertRaises(ValueError):
            verify_m3.validate_output(self.root, self.output)

    def test_exception_details_are_not_in_failed_evidence_or_stdout(self) -> None:
        with patch.object(verify_m3, "run_probe", side_effect=RuntimeError(self.private)):
            status, stdout = self.invoke("--online", "--output", self.output)
        report = (self.root / self.output).read_text()
        self.assertEqual(status, 1)
        self.assertNotIn(self.private, report + stdout)
        self.assertEqual(json.loads(report)["error_code"], "probe_failed")

    def test_environment_mode_isolation_and_budgets(self) -> None:
        source = {
            "OPENAI_API_KEY": self.private,
            "TAVILY_API_KEY": self.private,
            "OPENAI_MODEL": "gpt-5.6-sol",
            "HTTP_PROXY": "https://private.invalid",
            "LANGSMITH_API_KEY": self.private,
            "A1_MAX_MODEL_CALLS": "99",
        }
        for mode in ("offline", "online", "http"):
            child = verify_m3.child_environment(source, str(self.root), mode, 8080)
            self.assertEqual(child["A1_MAX_MODEL_CALLS"], "4")
            self.assertEqual(child["A1_MAX_TOOL_CALLS"], "3")
            self.assertEqual(child["A1_REQUEST_TIMEOUT_SECONDS"], "90")
            self.assertEqual(child["HOST"], "127.0.0.1")
            self.assertNotIn("HTTP_PROXY", child)
            self.assertNotIn("LANGSMITH_API_KEY", child)
            self.assertEqual("OPENAI_API_KEY" in child, mode == "http")
            self.assertEqual("TAVILY_API_KEY" in child, mode != "offline")
            self.assertEqual(child["A1_MCP_MODE"], "local" if mode == "offline" else "all")

    def test_identity_captures_exact_open_meteo_package_version(self) -> None:
        package = self.root / "node_modules/open-meteo-mcp-server/package.json"
        package.parent.mkdir(parents=True)
        package.write_text(json.dumps({"version": "2.5.0"}))
        baseline = {
            "source_sha256": {},
            "dependency_sha256": {},
            "versions": {},
        }
        with (
            patch.object(verify_m3, "m2_identities", return_value=baseline),
            patch.object(verify_m3.shutil, "which", return_value=None),
        ):
            identity = verify_m3.identities(self.root)
        versions = identity["versions"]
        self.assertIsInstance(versions, dict)
        self.assertEqual(versions["open-meteo-mcp-server"], "2.5.0")

    def test_weather_evidence_keeps_structure_but_rejects_untrusted_shapes(self) -> None:
        attribution = {"name": "Open-Meteo", "url": "https://open-meteo.com/"}
        geocode = {
            "results": [
                {
                    "name": "Los Angeles",
                    "latitude": 34.0522,
                    "longitude": -118.2437,
                    "country_code": "US",
                    "country": "United States",
                    "admin1": "California",
                    "timezone": "America/Los_Angeles",
                }
            ],
            "attribution": attribution,
        }
        evidence = verify_m3.geocode_evidence(json.dumps(geocode), maximum_results=3)
        self.assertIsNotNone(evidence)
        assert evidence is not None
        self.assertEqual(evidence[2]["result_count"], 1)
        forged = {**geocode, "endpoint": "https://private.invalid"}
        self.assertIsNone(verify_m3.geocode_evidence(json.dumps(forged), maximum_results=3))
        geocode["results"][0]["latitude"] = float("nan")
        self.assertIsNone(verify_m3.geocode_evidence(json.dumps(geocode), maximum_results=3))

        current = {
            "time": "2026-09-30T12:00",
            "interval": 900,
            "temperature_2m": 24.5,
            "relative_humidity_2m": 50,
            "apparent_temperature": 24.0,
            "precipitation": 0.0,
            "weather_code": 0,
            "wind_speed_10m": 4.0,
        }
        current_units = {key: "unit" for key in current if key not in {"time", "interval"}}
        daily = {
            "time": ["2026-09-30", "2026-10-01"],
            "weather_code": [0, 1],
            "temperature_2m_max": [27.0, 26.0],
            "temperature_2m_min": [17.0, 16.0],
            "precipitation_probability_max": [0, 10],
            "sunrise": ["2026-09-30T06:45", "2026-10-01T06:46"],
            "sunset": ["2026-09-30T18:38", "2026-10-01T18:37"],
        }
        forecast = {
            "latitude": 34.05,
            "longitude": -118.25,
            "timezone": "America/Los_Angeles",
            "current": current,
            "current_units": current_units,
            "daily": daily,
            "daily_units": {key: "unit" for key in daily if key != "time"},
            "attribution": attribution,
        }
        summary = verify_m3.forecast_evidence(
            json.dumps(forecast),
            requested_latitude=34.0522,
            requested_longitude=-118.2437,
            maximum_days=3,
        )
        self.assertIsNotNone(summary)
        assert summary is not None
        self.assertEqual(summary["day_count"], 2)
        forecast["current"]["temperature_2m"] = float("nan")
        self.assertIsNone(
            verify_m3.forecast_evidence(
                json.dumps(forecast),
                requested_latitude=34.0522,
                requested_longitude=-118.2437,
                maximum_days=3,
            )
        )
        forecast["current"]["temperature_2m"] = 24.5
        forecast["daily"]["weather_code"] = [0]
        self.assertIsNone(
            verify_m3.forecast_evidence(
                json.dumps(forecast),
                requested_latitude=34.0522,
                requested_longitude=-118.2437,
                maximum_days=3,
            )
        )

    def test_three_chat_budget_precedes_network(self) -> None:
        state = verify_m3.ProbeState(time.monotonic() + 30, model_requests_started=3)
        with httpx.Client(
            transport=httpx.MockTransport(lambda _: self.fail("Network forbidden"))
        ) as client:
            with self.assertRaises(ValueError):
                verify_m3.bounded_chat(client, state, "Public query")
        self.assertEqual(state.model_requests_started, 3)

    def test_chat_reads_bounded_response_and_correlates_identity(self) -> None:
        instance, request_id = str(uuid4()), str(uuid4())
        state = verify_m3.ProbeState(time.monotonic() + 30, instance_id=instance)
        response = httpx.Response(
            200,
            json={"response": "Public answer"},
            headers={"X-Instance-ID": instance, "X-Request-ID": request_id},
        )
        with httpx.Client(
            base_url="http://127.0.0.1", transport=httpx.MockTransport(lambda _: response)
        ) as client:
            self.assertEqual(verify_m3.bounded_chat(client, state, "Public query"), (True, 200))
            with self.assertRaises(ValueError):
                verify_m3.bounded_chat(client, state, "Duplicate ID")
        self.assertEqual(state.model_requests_started, 2)
        self.assertEqual(state.model_request_ids, [request_id])
        oversized = httpx.Response(200, content=b"x" * 65537)
        with httpx.Client(
            base_url="http://127.0.0.1", transport=httpx.MockTransport(lambda _: oversized)
        ) as client:
            with self.assertRaises(ValueError):
                verify_m3.bounded_chat(client, state, "Oversized")

    def test_runtime_evidence_discards_private_fields_and_other_instances(self) -> None:
        logs = self.root / ".artifacts/runtime-logs"
        logs.mkdir(parents=True)
        instance, request_id = str(uuid4()), str(uuid4())
        state = verify_m3.ProbeState(
            time.monotonic() + 30, instance_id=instance, model_request_ids=[request_id]
        )
        record = {
            "event": "request_finished",
            "instance_id": instance,
            "request_id": request_id,
            "tool_names": ["weather_geocode_location", "weather_get_forecast"],
            "tool_calls": 2,
            "model_calls": 3,
            "input_tokens": 9,
            "output_tokens": 4,
            "raw_query": self.private,
            "status_code": 200,
        }
        unrelated = dict(record, instance_id=str(uuid4()), tool_names=["untrusted"])
        (logs / "events.jsonl").write_text(json.dumps(unrelated) + "\n" + json.dumps(record))
        usage = verify_m3.runtime_tools(self.root, state)
        self.assertEqual(len(usage), 1)
        self.assertEqual(
            usage[0]["tool_names"],
            ["weather_geocode_location", "weather_get_forecast"],
        )
        self.assertEqual(usage[0]["input_tokens"], 9)
        self.assertNotIn(self.private, json.dumps(usage))
        (logs / "events.jsonl").write_text(json.dumps(record) + "\n" + json.dumps(record))
        with self.assertRaises(ValueError):
            verify_m3.runtime_tools(self.root, state)

    def test_untrusted_runtime_tool_names_rejected(self) -> None:
        logs = self.root / ".artifacts/runtime-logs"
        logs.mkdir(parents=True)
        instance, request_id = str(uuid4()), str(uuid4())
        state = verify_m3.ProbeState(
            time.monotonic() + 30, instance_id=instance, model_request_ids=[request_id]
        )
        (logs / "events.jsonl").write_text(
            json.dumps(
                {
                    "event": "request_finished",
                    "instance_id": instance,
                    "request_id": request_id,
                    "tool_names": [self.private],
                }
            )
        )
        with self.assertRaises(ValueError):
            verify_m3.runtime_tools(self.root, state)

    def test_worker_exception_is_sanitized_without_retry(self) -> None:
        with patch.object(verify_m3, "run_http", side_effect=RuntimeError(self.private)) as run:
            report = verify_m3.run_worker(self.root, {}, "http")
        run.assert_called_once()
        self.assertEqual(report["status"], "failed")
        self.assertNotIn(self.private, json.dumps(report))

    def test_supervisor_times_out_and_cleans_separate_process_session(self) -> None:
        scripts = self.root / "scripts"
        scripts.mkdir()
        (scripts / "__init__.py").write_text("")
        (scripts / "verify_m3.py").write_text(
            "import subprocess, sys, time\n"
            "def run_worker(root, environment, mode):\n"
            "    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
            "start_new_session=True)\n"
            "    (root / 'child.pid').write_text(str(child.pid))\n"
            "    time.sleep(60)\n"
        )
        started = time.monotonic()
        with patch.dict(verify_m3.TIMEOUTS, {"offline": 0.7}):
            report = verify_m3.run_probe(self.root, {}, "offline")
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["error_code"], "timeout")
        self.assertTrue(report["supervisor_cleanup_verified"])
        child = int((self.root / "child.pid").read_text())
        if psutil.pid_exists(child):
            self.assertEqual(psutil.Process(child).status(), psutil.STATUS_ZOMBIE)

    def test_supervisor_cleans_a_tracked_child_after_its_parent_exits(self) -> None:
        scripts = self.root / "scripts"
        scripts.mkdir()
        (scripts / "__init__.py").write_text("")
        (scripts / "verify_m3.py").write_text(
            "import subprocess, sys, time\n"
            "def run_worker(root, environment, mode):\n"
            "    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
            "start_new_session=True, stdout=subprocess.DEVNULL)\n"
            "    (root / 'child.pid').write_text(str(child.pid))\n"
            "    time.sleep(0.3)\n"
            "    return {'schema_version': 1, 'milestone': 'M3', "
            "'mode': mode, 'status': 'passed'}\n"
        )
        report = verify_m3.run_probe(self.root, {}, "offline")
        self.assertEqual(report["status"], "passed")
        self.assertTrue(report["supervisor_cleanup_verified"])
        child = int((self.root / "child.pid").read_text())
        if psutil.pid_exists(child):
            self.assertEqual(psutil.Process(child).status(), psutil.STATUS_ZOMBIE)

    def test_supervisor_rejects_forged_mode_or_exit_status(self) -> None:
        scripts = self.root / "scripts"
        scripts.mkdir()
        (scripts / "__init__.py").write_text("")
        (scripts / "verify_m3.py").write_text(
            "def run_worker(root, environment, mode):\n"
            "    return {'schema_version': 1, 'milestone': 'M3', "
            "'mode': 'http', 'status': 'passed'}\n"
        )
        report = verify_m3.run_probe(self.root, {}, "offline")
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["error_code"], "invalid_response")


class ProtocolDispatchTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def inventory(*, online: bool) -> list[dict[str, object]]:
        inventory: list[dict[str, object]] = [
            {
                "server": "filesystem",
                "transport": "stdio",
                "discovered_count": 14,
                "tools": [{"name": "filesystem_read_text_file"}],
            },
            {
                "server": "open_meteo",
                "transport": "stdio",
                "discovered_count": 17,
                "tools": [
                    {"name": "weather_geocode_location"},
                    {"name": "weather_get_forecast"},
                ],
            },
        ]
        if online:
            inventory.append(
                {
                    "server": "tavily",
                    "transport": "streamable_http",
                    "discovered_count": 1,
                    "tools": [{"name": "tavily_search"}],
                }
            )
        return inventory

    async def test_offline_mode_does_not_load_credentials_or_call_search(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a1-m3-protocol-double-") as temp:
            root = Path(temp)
            (root / "data/notes").mkdir(parents=True)
            (root / "data/notes/public.md").write_text("# Public note\n")
            calls: list[tuple[str, dict[str, object]]] = []

            class GatewayDouble:
                tools = [SimpleNamespace(name=name) for name in sorted(verify_m3.EXPECTED_TOOLS)]

                def inventory(self):
                    return ProtocolDispatchTests.inventory(online=False)

                async def invoke(self, name, arguments):
                    calls.append((name, arguments))
                    if name == "filesystem_write_file":
                        return SimpleNamespace(success=False, text="{}", error_code="unknown_tool")
                    if arguments.get("path") == "../.env" or name.startswith("weather_"):
                        return SimpleNamespace(
                            success=False, text="{}", error_code="invalid_arguments"
                        )
                    if name == "filesystem_read_text_file":
                        text = "# Public note\n"
                    else:
                        raise AssertionError("Unexpected tool call")
                    return SimpleNamespace(success=True, text=text, error_code=None)

            @asynccontextmanager
            async def open_double(_root, *, tavily_key, mode):
                self.assertIsNone(tavily_key)
                self.assertEqual(mode, "local")
                yield GatewayDouble()

            module = types.ModuleType("app.mcp_gateway")
            module.open_gateway = open_double
            settings = types.ModuleType("app.settings")
            settings.load_tavily_key = lambda *_: self.fail("Offline cannot load credentials")
            report = verify_m3.base_report(root, "offline")
            with patch.dict(sys.modules, {"app.mcp_gateway": module, "app.settings": settings}):
                await verify_m3.run_protocol(root, "offline", report)
            self.assertTrue(all(check["status"] == "passed" for check in report["checks"]))
            self.assertFalse(any(name == "tavily_search" for name, _ in calls))
            self.assertTrue(
                all(
                    name.startswith("filesystem_") or name.startswith("weather_")
                    for name, _ in calls
                )
            )
            self.assertEqual(report["direct_searches_started"], 0)
            self.assertEqual(report["direct_weather_calls_started"], 0)
            self.assertTrue(report["cleanup_verified"])

    async def test_online_mode_calls_weather_chain_once_then_one_search(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a1-m3-protocol-online-double-") as temp:
            root = Path(temp)
            (root / "data/notes").mkdir(parents=True)
            (root / "data/notes/public.md").write_text("# Public note\n")
            calls: list[tuple[str, dict[str, object]]] = []
            attribution = {"name": "Open-Meteo", "url": "https://open-meteo.com/"}
            current = {
                "time": "2026-09-30T12:00",
                "temperature_2m": 24.5,
                "relative_humidity_2m": 50,
                "apparent_temperature": 24.0,
                "precipitation": 0.0,
                "weather_code": 0,
                "wind_speed_10m": 4.0,
            }
            daily = {
                "time": ["2026-09-30", "2026-10-01"],
                "weather_code": [0, 1],
                "temperature_2m_max": [27.0, 26.0],
                "temperature_2m_min": [17.0, 16.0],
                "precipitation_probability_max": [0, 10],
                "sunrise": ["2026-09-30T06:45", "2026-10-01T06:46"],
                "sunset": ["2026-09-30T18:38", "2026-10-01T18:37"],
            }

            class GatewayDouble:
                tools = [
                    SimpleNamespace(name=name)
                    for name in sorted(verify_m3.EXPECTED_TOOLS | {"tavily_search"})
                ]

                def inventory(self):
                    return ProtocolDispatchTests.inventory(online=True)

                async def invoke(self, name, arguments):
                    calls.append((name, arguments))
                    if name == "filesystem_write_file":
                        return SimpleNamespace(success=False, text="{}", error_code="unknown_tool")
                    if arguments.get("path") == "../.env" or (
                        name.startswith("weather_")
                        and (
                            "base_url" in arguments
                            or "endpoint" in arguments
                            or arguments.get("country_code") == "us"
                            or arguments.get("latitude") == 91
                        )
                    ):
                        return SimpleNamespace(
                            success=False, text="{}", error_code="invalid_arguments"
                        )
                    if name == "filesystem_read_text_file":
                        text = "# Public note\n"
                    elif name == "weather_geocode_location":
                        text = json.dumps(
                            {
                                "results": [
                                    {
                                        "name": "Los Angeles",
                                        "latitude": 34.0522,
                                        "longitude": -118.2437,
                                        "country_code": "US",
                                        "country": "United States",
                                        "admin1": "California",
                                        "timezone": "America/Los_Angeles",
                                    }
                                ],
                                "attribution": attribution,
                            }
                        )
                    elif name == "weather_get_forecast":
                        text = json.dumps(
                            {
                                "latitude": 34.05,
                                "longitude": -118.25,
                                "timezone": "America/Los_Angeles",
                                "current": current,
                                "current_units": {key: "unit" for key in current if key != "time"},
                                "daily": daily,
                                "daily_units": {key: "unit" for key in daily if key != "time"},
                                "attribution": attribution,
                            }
                        )
                    elif name == "tavily_search":
                        text = json.dumps(
                            {
                                "results": [
                                    {
                                        "title": "LangGraph",
                                        "url": "https://docs.langchain.com/oss/python/langgraph/",
                                        "content": "Public documentation",
                                    }
                                ]
                            }
                        )
                    else:
                        raise AssertionError("Unexpected tool call")
                    return SimpleNamespace(success=True, text=text, error_code=None)

            @asynccontextmanager
            async def open_double(_root, *, tavily_key, mode):
                self.assertEqual(tavily_key, "test-key")
                self.assertEqual(mode, "all")
                yield GatewayDouble()

            module = types.ModuleType("app.mcp_gateway")
            module.open_gateway = open_double
            settings = types.ModuleType("app.settings")
            settings.load_tavily_key = lambda *_: "test-key"
            report = verify_m3.base_report(root, "online")
            with patch.dict(sys.modules, {"app.mcp_gateway": module, "app.settings": settings}):
                await verify_m3.run_protocol(root, "online", report)
            self.assertTrue(all(check["status"] == "passed" for check in report["checks"]))
            live_names = [
                name
                for name, arguments in calls
                if name == "tavily_search"
                or (name == "weather_geocode_location" and arguments.get("country_code") == "US")
                or (name == "weather_get_forecast" and arguments.get("forecast_days") == 3)
            ]
            self.assertEqual(
                live_names,
                ["weather_geocode_location", "weather_get_forecast", "tavily_search"],
            )
            self.assertEqual(report["direct_weather_calls_started"], 2)
            self.assertEqual(report["direct_searches_started"], 1)
            serialized = json.dumps(report)
            self.assertNotIn("24.5", serialized)
            self.assertNotIn("Public documentation", serialized)
            self.assertTrue(report["cleanup_verified"])


if __name__ == "__main__":
    unittest.main()
