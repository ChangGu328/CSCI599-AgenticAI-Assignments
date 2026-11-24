"""Keys come from the environment or a dotenv-style file at run time, and no value is ever shown."""

import tempfile
from pathlib import Path

from ..config import ConfigError
from ..keys import KEY_VARIABLES, REDACTED, Redactor, Secret, load_keys, read_env_file
from .fakes import SENTINEL_ANTHROPIC, SENTINEL_GEMINI, OfflineTestCase


class EnvFileTest(OfflineTestCase):
    def setUp(self) -> None:
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def write(self, text: str | bytes) -> Path:
        path = self.directory / "bakeoff-test.env"
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return path

    def test_the_two_routes_read_an_api_key_each_and_nothing_else(self) -> None:
        self.assertEqual(KEY_VARIABLES, ("ANTHROPIC_API_KEY", "GEMINI_API_KEY"))

    def test_quotes_export_and_comments_are_read_like_dotenv(self) -> None:
        path = self.write(
            "# ANTHROPIC_API_KEY=commented-out\n"
            f"export ANTHROPIC_API_KEY='{SENTINEL_ANTHROPIC}'\n"
            f"GEMINI_API_KEY = {SENTINEL_GEMINI}  # trailing comment\n"
            "NOT_A_PAIR\n"
        )
        self.assertEqual(
            read_env_file(path, KEY_VARIABLES),
            {"ANTHROPIC_API_KEY": SENTINEL_ANTHROPIC, "GEMINI_API_KEY": SENTINEL_GEMINI},
        )

    def test_only_the_wanted_names_are_read(self) -> None:
        path = self.write(f"ANTHROPIC_API_KEY={SENTINEL_ANTHROPIC}\nOTHER_SETTING=kept-out\nNVIDIA_API_KEY=kept-out\n")
        self.assertEqual(read_env_file(path, ["ANTHROPIC_API_KEY"]), {"ANTHROPIC_API_KEY": SENTINEL_ANTHROPIC})
        self.assertEqual(sorted(load_keys(KEY_VARIABLES, {"NVIDIA_API_KEY": "kept-out"}, path)), ["ANTHROPIC_API_KEY"])

    def test_the_env_file_wins_and_the_environment_fills_the_rest(self) -> None:
        path = self.write(f'ANTHROPIC_API_KEY="{SENTINEL_ANTHROPIC}"\n')
        environ = {"ANTHROPIC_API_KEY": "environment-value", "GEMINI_API_KEY": SENTINEL_GEMINI}
        found = load_keys(KEY_VARIABLES, environ, path)
        self.assertEqual(found["ANTHROPIC_API_KEY"].secret.reveal(), SENTINEL_ANTHROPIC)
        self.assertEqual(found["ANTHROPIC_API_KEY"].source, "env file")
        self.assertEqual(found["GEMINI_API_KEY"].secret.reveal(), SENTINEL_GEMINI)
        self.assertEqual(found["GEMINI_API_KEY"].source, "environment")

    def test_a_missing_or_empty_key_is_absent(self) -> None:
        path = self.write("GEMINI_API_KEY=\n")
        self.assertEqual(load_keys(KEY_VARIABLES, {"ANTHROPIC_API_KEY": ""}, path), {})
        self.assertEqual(load_keys(KEY_VARIABLES, {}, None), {})

    def test_an_unreadable_env_file_is_reported_without_its_content(self) -> None:
        path = self.write(f"ANTHROPIC_API_KEY={SENTINEL_ANTHROPIC}\n".encode() + b"\xff\xfe\n")
        with self.assertRaises(ConfigError) as caught:
            load_keys(["ANTHROPIC_API_KEY"], {}, path)
        self.assertIn("not UTF-8", str(caught.exception))
        self.assertNotIn(SENTINEL_ANTHROPIC, str(caught.exception))
        with self.assertRaisesRegex(ConfigError, "cannot read the env file"):
            load_keys(["ANTHROPIC_API_KEY"], {}, self.directory / "missing.env")

    def test_a_variable_outside_the_model_keys_cannot_be_read(self) -> None:
        for name in ("UNRELATED_SETTING", "NVIDIA_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                load_keys([name], {}, None)


class SecretTest(OfflineTestCase):
    def test_a_secret_never_shows_in_repr_str_or_format(self) -> None:
        secret = Secret(SENTINEL_ANTHROPIC)
        for shown in (repr(secret), str(secret), f"{secret}", f"{secret!r}", repr([secret])):
            self.assertNotIn(SENTINEL_ANTHROPIC, shown)
        self.assertEqual(secret.reveal(), SENTINEL_ANTHROPIC)

    def test_the_redactor_replaces_every_known_value(self) -> None:
        redact = Redactor([Secret(SENTINEL_ANTHROPIC), Secret(SENTINEL_GEMINI), Secret("")])
        text = f"auth {SENTINEL_ANTHROPIC} and {SENTINEL_GEMINI} and {SENTINEL_ANTHROPIC}"
        self.assertEqual(redact(text), f"auth {REDACTED} and {REDACTED} and {REDACTED}")
        self.assertEqual(redact("nothing secret here"), "nothing secret here")
