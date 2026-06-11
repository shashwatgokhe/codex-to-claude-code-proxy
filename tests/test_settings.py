import unittest

from codex_to_cc_proxy.settings import build_settings


class SettingsTests(unittest.TestCase):
    def test_builds_claude_code_settings(self):
        settings = build_settings("http://127.0.0.1:4141", "local-codex-proxy", "gpt-5.4")

        self.assertEqual(settings["env"]["ANTHROPIC_BASE_URL"], "http://127.0.0.1:4141")
        self.assertEqual(settings["env"]["ANTHROPIC_AUTH_TOKEN"], "local-codex-proxy")
        self.assertEqual(settings["env"]["ANTHROPIC_MODEL"], "gpt-5.4")
        self.assertEqual(settings["env"]["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")


if __name__ == "__main__":
    unittest.main()
