import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from codex_to_claude_code_proxy.cli import format_base_url, main
from codex_to_claude_code_proxy.config import Config


class CliTests(unittest.TestCase):
    def test_doctor_validates_configuration_without_printing_secrets(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        env = {"OPENAI_API_KEY": "redacted-never-print-key"}

        result = main(["doctor"], env=env, stdout=stdout, stderr=stderr)

        report = json.loads(stdout.getvalue())
        self.assertEqual(result, 0)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["auth_mode"], "openai")
        self.assertNotIn("redacted-never-print-key", stdout.getvalue())
        self.assertNotIn("redacted-never-print-key", stderr.getvalue())

    def test_settings_command_writes_a_project_settings_file(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / ".claude" / "settings.json"

            result = main(
                ["settings", "--output", str(target)],
                env={},
                stdout=stdout,
                stderr=stderr,
            )

            settings = json.loads(target.read_text(encoding="utf-8"))

        self.assertEqual(result, 0)
        self.assertEqual(settings["env"]["ANTHROPIC_MODEL"], "gpt-5.6")
        self.assertIn(str(target), stdout.getvalue())

    def test_settings_command_can_print_settings_and_format_ipv6(self):
        stdout = io.StringIO()

        result = main(
            ["settings", "--host", "::1", "--port", "5151", "--model", "gpt-test"],
            env={},
            stdout=stdout,
            stderr=io.StringIO(),
        )

        settings = json.loads(stdout.getvalue())
        self.assertEqual(result, 0)
        self.assertEqual(settings["env"]["ANTHROPIC_BASE_URL"], "http://[::1]:5151")
        self.assertEqual(settings["env"]["ANTHROPIC_MODEL"], "gpt-test")
        self.assertEqual(format_base_url("[::1]", 5151), "http://[::1]:5151")

    def test_doctor_returns_a_safe_configuration_error(self):
        stdout = io.StringIO()
        stderr = io.StringIO()

        result = main(["doctor"], env={}, stdout=stdout, stderr=stderr)

        self.assertEqual(result, 2)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("OPENAI_API_KEY", stderr.getvalue())

    def test_serve_handles_interrupts_and_prints_experimental_boundary(self):
        class FakeServer:
            def __init__(self):
                self.server_address = ("127.0.0.1", 4141)
                self.state = SimpleNamespace(
                    config=Config.from_env(
                        {
                            "CODEX_PROXY_AUTH_MODE": "codex",
                            "CODEX_PROXY_MODEL": "gpt-test",
                        }
                    )
                )
                self.closed = False

            def serve_forever(self):
                raise KeyboardInterrupt

            def server_close(self):
                self.closed = True

        fake = FakeServer()
        stdout = io.StringIO()
        with patch("codex_to_claude_code_proxy.cli.create_server", return_value=fake) as create:
            result = main(
                ["serve", "--auth-mode", "codex", "--model", "gpt-test"],
                env={"CODEX_PROXY_ACCESS_TOKEN": "redacted"},
                stdout=stdout,
                stderr=io.StringIO(),
            )

        self.assertEqual(result, 0)
        self.assertTrue(fake.closed)
        self.assertEqual(create.call_args.args[0:2], ("127.0.0.1", 4141))
        self.assertIn("listening on http://127.0.0.1:4141", stdout.getvalue())
        self.assertIn("experimental and unsupported", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
