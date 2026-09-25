"""Offline safety regressions; simulated providers never constitute live evidence."""

from __future__ import annotations

import asyncio
import io
import json
import os
import socket
import tempfile
import unittest
from contextlib import asynccontextmanager, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from scripts import preflight


class PreflightSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="a1-preflight-test-")
        self.root = Path(self.temporary.name)
        (self.root / "planning/evidence").mkdir(parents=True)
        self.name = "planning/evidence/m1-preflight-test.json"
        self.secret = "not-a-real-credential-" + "x" * 40

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def invoke(self, *flags: str, environment: dict[str, str] | None = None) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            code = preflight.main(
                [*flags, "--output", self.name], root=self.root, environment=environment or {}
            )
        return code, output.getvalue()

    def report(self) -> dict[str, object]:
        return json.loads((self.root / self.name).read_text())

    def test_dotenv_interpolation_is_disabled(self) -> None:
        (self.root / ".env").write_text(
            "EXPAND_ME=private-value\nOPENAI_API_KEY=${EXPAND_ME}\n"
            "TAVILY_API_KEY=$(do-not-run)\nGCP_PROJECT_ID=course-project\n"
        )
        settings = preflight.load_settings(self.root, {})
        self.assertEqual(settings.openai_key, "${EXPAND_ME}")
        self.assertEqual(settings.tavily_key, "$(do-not-run)")
        self.assertTrue(settings.project_valid)

    def test_only_named_environment_variables_override_dotenv(self) -> None:
        (self.root / ".env").write_text("OPENAI_API_KEY=from-file\nOPENAI_MODEL=gpt-5\n")
        settings = preflight.load_settings(
            self.root,
            {
                "OPENAI_API_KEY": self.secret,
                "OPENAI_MODEL": preflight.DEFAULT_MODEL,
                "OPENAI_BASE_URL": "https://untrusted.invalid",
                "LANGSMITH_TRACING": "true",
            },
        )
        self.assertEqual(settings.openai_key, self.secret)
        self.assertEqual(settings.model, preflight.DEFAULT_MODEL)
        self.assertNotIn(self.secret, repr(settings))

    def test_default_inventory_never_opens_network_or_live_worker(self) -> None:
        with (
            patch.object(socket, "socket", side_effect=AssertionError("Network is forbidden")),
            patch.object(
                preflight, "run_probe", side_effect=AssertionError("Live probe forbidden")
            ),
        ):
            code, output = self.invoke(environment={"OPENAI_API_KEY": self.secret})
        self.assertEqual(code, 0)
        report = self.report()
        self.assertEqual(report["checks"], [])
        self.assertNotIn(self.secret, output + json.dumps(report))
        self.assertTrue(report["inventory"]["openai_api_key_present"])
        self.assertEqual(report["inventory"]["openai_access"], "unverified")

    def test_inventory_does_not_print_project_or_model_values(self) -> None:
        settings = preflight.load_settings(
            self.root, {"GCP_PROJECT_ID": "course-private-project", "OPENAI_MODEL": "gpt-5"}
        )
        encoded = json.dumps(preflight.inventory(settings))
        self.assertNotIn("course-private-project", encoded)
        self.assertNotIn('"gpt-5"', encoded)
        self.assertTrue(settings.project_present)
        self.assertTrue(settings.project_valid)

    def test_requested_openai_without_key_is_unverified_and_nonzero(self) -> None:
        with patch.object(preflight.subprocess, "Popen", side_effect=AssertionError("No worker")):
            # Version collection does not start a Node subprocess in this controlled test.
            with patch.object(preflight, "versions", return_value={}):
                code, _ = self.invoke("--openai")
        self.assertEqual(code, 2)
        self.assertEqual(self.report()["checks"][0]["status"], "unverified")
        self.assertEqual(self.report()["status"], "incomplete")

    def test_existing_output_is_rejected_before_online_action(self) -> None:
        original = "existing immutable evidence\n"
        (self.root / self.name).write_text(original)
        with patch.object(preflight, "run_probe") as run:
            code, _ = self.invoke("--tavily")
        self.assertEqual(code, 2)
        run.assert_not_called()
        self.assertEqual((self.root / self.name).read_text(), original)

    def test_invalid_paths_are_rejected(self) -> None:
        for name in (
            "planning/evidence/../m1-preflight-test.json",
            "/tmp/m1-preflight-test.json",
            "planning/evidence/another.json",
            "planning/evidence/m1-preflight-test.txt",
            "planning/evidence/m1-preflight-child/nested.json",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                preflight.validate_output(self.root, name)

    def test_symlinked_and_dangling_output_paths_are_rejected(self) -> None:
        target = self.root / self.name
        target.symlink_to(self.root / "missing")
        with self.assertRaises(ValueError):
            preflight.validate_output(self.root, self.name)
        target.unlink()
        (self.root / "planning/evidence").rmdir()
        (self.root / "other").mkdir()
        (self.root / "planning/evidence").symlink_to(self.root / "other", target_is_directory=True)
        with self.assertRaises(ValueError):
            preflight.validate_output(self.root, self.name)

    def test_symlinked_dotenv_is_never_read(self) -> None:
        (self.root / "private").write_text("OPENAI_API_KEY=" + self.secret)
        (self.root / ".env").symlink_to(self.root / "private")
        with self.assertRaises(ValueError):
            preflight.load_settings(self.root, {})

    def test_invalid_model_and_header_values_are_rejected(self) -> None:
        for values in (
            {"OPENAI_MODEL": "https://untrusted.invalid"},
            {"OPENAI_API_KEY": "value\nInjected: header"},
            {"OPENAI_API_KEY": "x" * 4097},
        ):
            with self.subTest(names=list(values)), self.assertRaises(ValueError):
                preflight.load_settings(self.root, values)

    def test_provider_exception_is_not_saved_or_printed(self) -> None:
        with patch.object(preflight, "run_probe", side_effect=RuntimeError(self.secret)):
            code, output = self.invoke("--tavily")
        self.assertEqual(code, 2)
        self.assertNotIn(self.secret, output + json.dumps(self.report()))
        self.assertEqual(self.report()["checks"][0]["error_code"], "probe_failed")

    def test_output_is_reserved_before_the_worker_runs(self) -> None:
        def inspect_reservation(*_args: object) -> dict[str, str]:
            self.assertTrue((self.root / self.name).is_file())
            self.assertEqual((self.root / self.name).stat().st_mode & 0o777, 0o600)
            return {"probe": "tavily", "status": "failed", "error_code": "timeout"}

        with patch.object(preflight, "run_probe", side_effect=inspect_reservation):
            code, _ = self.invoke("--tavily")
        self.assertEqual(code, 2)

    def test_worker_discards_raw_error_and_external_environment(self) -> None:
        completed = MagicMock()
        completed.returncode = 1
        completed.communicate.return_value = (
            json.dumps({"probe": "tavily", "status": "failed", "error_code": "timeout"}).encode(),
            None,
        )
        with (
            patch.dict(os.environ, {"LANGSMITH_API_KEY": self.secret, "HTTPS_PROXY": self.secret}),
            patch.object(preflight.subprocess, "Popen", return_value=completed) as popen,
            patch.object(preflight, "require_cleanup_support"),
        ):
            result = preflight.run_probe(
                self.root, "tavily", preflight.Settings(tavily_key=self.secret)
            )
        self.assertEqual(result["error_code"], "timeout")
        args, kwargs = popen.call_args
        self.assertNotIn(self.secret, repr(args) + repr(kwargs))
        self.assertEqual(kwargs["env"]["LANGSMITH_TRACING"], "false")
        self.assertEqual(kwargs["env"]["LANGCHAIN_TRACING_V2"], "false")
        self.assertNotIn("HTTPS_PROXY", kwargs["env"])
        self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
        self.assertEqual(kwargs["stderr"], preflight.subprocess.DEVNULL)
        self.assertIn(self.secret.encode(), completed.communicate.call_args.args[0])

    def test_worker_report_rejects_freeform_payloads(self) -> None:
        for report in (
            {"probe": "tavily", "status": "failed", "error_code": self.secret},
            {"probe": "tavily", "status": "failed", "error_code": "timeout", "raw": "private"},
            {"probe": "tavily", "status": "passed", "raw_response": "private"},
        ):
            with self.subTest(fields=list(report)), self.assertRaises(ValueError):
                preflight.validate_worker_report(report, "tavily", preflight.Settings())

    def test_internal_worker_exception_never_prints_raw_message(self) -> None:
        output = io.StringIO()
        request = json.dumps({"probe": "tavily", "key": ""})
        with (
            patch.object(preflight.sys, "stdin", io.StringIO(request)),
            patch.object(
                preflight, "probe_tavily", new=AsyncMock(side_effect=RuntimeError(self.secret))
            ),
            redirect_stdout(output),
        ):
            code = preflight.worker_entry()
        self.assertEqual(code, 1)
        self.assertNotIn(self.secret, output.getvalue())
        self.assertEqual(json.loads(output.getvalue())["error_code"], "probe_failed")

    def test_simulated_model_exercises_native_graph_and_budget_without_api_calls(self) -> None:
        from langchain_core.messages import AIMessage, ToolMessage

        fixture = SimpleNamespace(
            tool=SimpleNamespace(
                name="read_text_file", ainvoke=AsyncMock(return_value="public-test-marker")
            ),
            path="/tmp/public-probe.txt",
            marker="public-test-marker",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        )
        model_options: dict[str, object] = {}
        bind_options: dict[str, object] = {}
        messages_seen: list[list[object]] = []

        class SimulatedModel:
            def __init__(self, **kwargs: object) -> None:
                model_options.update(kwargs)

            def bind_tools(self, *_args: object, **kwargs: object) -> SimulatedModel:
                bind_options.update(kwargs)
                return self

            async def ainvoke(self, messages: list[object]) -> AIMessage:
                messages_seen.append(messages)
                count = len(messages_seen)
                if count == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "read_text_file",
                                "args": {"path": fixture.path},
                                "id": "test-call",
                            }
                        ],
                    )
                if count == 3:
                    text = next(item.content for item in messages if isinstance(item, ToolMessage))
                    return AIMessage(content=text)
                return AIMessage(
                    content="No earlier marker is available." if count == 4 else "Read."
                )

        @asynccontextmanager
        async def simulated_fixture(_root: Path):
            yield fixture

        for model_id, expected_effort in (
            (preflight.DEFAULT_MODEL, "none"),
            ("gpt-5.6-sol", "none"),
            ("gpt-5", None),
        ):
            with self.subTest(model=model_id):
                model_options.clear()
                bind_options.clear()
                messages_seen.clear()
                fixture.tool.ainvoke.reset_mock()
                with (
                    patch.object(preflight, "filesystem_probe_context", simulated_fixture),
                    patch("langchain_openai.ChatOpenAI", SimulatedModel),
                    patch.object(socket, "socket", wraps=socket.socket),
                ):
                    result = asyncio.run(preflight.probe_openai(self.root, self.secret, model_id))
                self.assertEqual(result["status"], "passed")
                self.assertEqual(len(messages_seen), 4)
                self.assertEqual(fixture.tool.ainvoke.await_count, 1)
                self.assertTrue(result["same_session_recall"])
                self.assertTrue(result["cross_session_isolation"])
                self.assertFalse(any(isinstance(item, ToolMessage) for item in messages_seen[3]))
                self.assertEqual(model_options["base_url"], preflight.OPENAI_ENDPOINT)
                self.assertEqual(model_options["max_retries"], 0)
                self.assertLessEqual(model_options["max_completion_tokens"], 1024)
                self.assertLessEqual(model_options["timeout"], 60)
                self.assertFalse(model_options["store"])
                self.assertNotIn(self.secret, json.dumps(result))
                self.assertNotIn(fixture.marker, json.dumps(result))

                self.assertEqual(model_options["model"], model_id)
                self.assertEqual(model_options["reasoning_effort"], expected_effort)
                self.assertIs(bind_options["strict"], False)
                self.assertEqual(bind_options["tool_choice"], "read_text_file")
                self.assertIs(bind_options["parallel_tool_calls"], False)

    def fake_tavily(self, body: object, key: str = "", text: str = ""):
        """Transport test double only; this helper makes no real MCP requests."""
        schema = {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer"},
                "search_depth": {"type": "string"},
            },
            "required": ["query"],
        }
        result = SimpleNamespace(
            structured_content=body,
            content=[SimpleNamespace(type="text", text=text)],
            is_error=False,
        )
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.list_tools = AsyncMock(
            return_value=[SimpleNamespace(name="tavily-search", input_schema=schema)]
        )
        client.call_tool = AsyncMock(return_value=result)
        with (
            patch("fastmcp.Client", return_value=client),
            patch("fastmcp.client.transports.StreamableHttpTransport") as transport,
        ):
            report = asyncio.run(preflight.probe_tavily(key))
        return report, transport.call_args, client

    def test_simulated_tavily_headers_are_exclusive_and_reports_hide_content(self) -> None:
        body = {
            "results": [
                {
                    "url": "https://example.org/reference",
                    "title": "Reference documentation",
                    "content": "Public reference text. " + self.secret,
                }
            ]
        }
        for key in ("", self.secret):
            with self.subTest(key_present=bool(key)):
                report, call, client = self.fake_tavily(body, key)
                self.assertEqual(report["status"], "passed")
                self.assertEqual(client.call_tool.await_count, 1)
                self.assertEqual(call.args, (preflight.TAVILY_ENDPOINT,))
                expected = (
                    {"Authorization": "Bearer " + key}
                    if key
                    else {"X-Tavily-Access-Mode": "keyless"}
                )
                self.assertEqual(call.kwargs["headers"], expected)
                self.assertNotIn(self.secret, json.dumps(report))
                self.assertNotIn("Reference documentation", json.dumps(report))
                preflight.validate_worker_report(
                    report, "tavily", preflight.Settings(tavily_key=key)
                )

    def test_simulated_tavily_rejects_empty_private_and_rate_limit_results(self) -> None:
        invalid_sources = [
            {},
            {"url": "http://127.0.0.1/data", "title": "Private", "content": "Private resource"},
            {"url": "https://example.org", "title": "", "content": "Public resource"},
            {"url": "https://example.org", "title": "Public", "content": ""},
            {
                "url": "https://" + "user:pass" + "@example.org",
                "title": "Public",
                "content": "Public resource",
            },
        ]
        for source in invalid_sources:
            with self.subTest(fields=list(source)), self.assertRaises(ValueError):
                self.fake_tavily({"results": [source]})
        with self.assertRaises(ValueError):
            self.fake_tavily({"message": "Rate limit reached"})
        with self.assertRaises(ValueError):
            self.fake_tavily({"results": []})

    def test_simulated_tavily_rejects_oversized_text_before_json_parsing(self) -> None:
        with self.assertRaises(ValueError):
            self.fake_tavily(None, text="x" * (preflight.MAX_REMOTE_CONTENT_BYTES + 1))

    def test_simulated_openai_failure_keeps_partial_counts_but_not_exception(self) -> None:
        fixture = SimpleNamespace(
            tool=SimpleNamespace(name="read_text_file"), path="/tmp/public.txt"
        )
        secret = self.secret

        class FailingModel:
            def __init__(self, **_kwargs: object) -> None:
                pass

            def bind_tools(self, *_args: object, **_kwargs: object):
                return self

            async def ainvoke(self, _messages: object):
                raise RuntimeError(secret)

        @asynccontextmanager
        async def simulated_fixture(_root: Path):
            yield fixture

        with (
            patch.object(preflight, "filesystem_probe_context", simulated_fixture),
            patch("langchain_openai.ChatOpenAI", FailingModel),
        ):
            report = asyncio.run(
                preflight.probe_openai(self.root, self.secret, preflight.DEFAULT_MODEL)
            )
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["model_invocations_attempted"], 1)
        self.assertEqual(report["model_invocations_completed"], 0)
        self.assertFalse(report["usage_available"])
        self.assertNotIn(self.secret, json.dumps(report))
        preflight.validate_worker_report(report, "openai", preflight.Settings())
