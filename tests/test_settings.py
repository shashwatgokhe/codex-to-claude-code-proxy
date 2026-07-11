import json
import tempfile
import unittest
from pathlib import Path

from codex_to_claude_code_proxy.settings import build_settings, write_settings


class SettingsTests(unittest.TestCase):
    def test_builds_minimal_claude_code_settings(self):
        settings = build_settings("http://127.0.0.1:4141", "local-codex-proxy", "gpt-5.6")

        self.assertEqual(settings["$schema"], "https://json.schemastore.org/claude-code-settings.json")
        self.assertEqual(settings["env"]["ANTHROPIC_BASE_URL"], "http://127.0.0.1:4141")
        self.assertEqual(settings["env"]["ANTHROPIC_AUTH_TOKEN"], "local-codex-proxy")
        self.assertEqual(settings["env"]["ANTHROPIC_MODEL"], "gpt-5.6")
        self.assertEqual(settings["env"]["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")
        self.assertNotIn("DISABLE_TELEMETRY", settings["env"])
        self.assertNotIn("DISABLE_ERROR_REPORTING", settings["env"])

    def test_writes_valid_settings_atomically(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / ".claude" / "settings.json"

            write_settings(target, "http://127.0.0.1:4141", "local-codex-proxy", "gpt-5.6")

            content = target.read_text(encoding="utf-8")

        self.assertTrue(content.endswith("\n"))
        self.assertEqual(json.loads(content)["env"]["ANTHROPIC_MODEL"], "gpt-5.6")


if __name__ == "__main__":
    unittest.main()
