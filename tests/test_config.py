import unittest

from codex_to_claude_code_proxy.config import Config, ConfigError, is_loopback_host


class ConfigTests(unittest.TestCase):
    def test_defaults_are_safe_and_supported(self):
        config = Config.from_env({})

        self.assertEqual(config.auth_mode, "openai")
        self.assertEqual(config.model, "gpt-5.6")
        self.assertEqual(config.proxy_token, "local-codex-proxy")
        self.assertEqual(config.max_request_bytes, 32 * 1024 * 1024)
        self.assertFalse(config.allow_remote)

    def test_rejects_unknown_auth_modes(self):
        with self.assertRaisesRegex(ConfigError, "auth mode"):
            Config.from_env({"CODEX_PROXY_AUTH_MODE": "unknown"})

    def test_rejects_invalid_upstream_urls(self):
        with self.assertRaisesRegex(ConfigError, "upstream base URL"):
            Config.from_env({"CODEX_PROXY_UPSTREAM_BASE_URL": "file:///tmp/socket"})

    def test_rejects_remote_binding_without_explicit_opt_in(self):
        config = Config.from_env({})

        with self.assertRaisesRegex(ConfigError, "remote binding"):
            config.validate_bind_host("0.0.0.0")

    def test_allows_remote_binding_with_explicit_opt_in(self):
        config = Config.from_env({"CODEX_PROXY_ALLOW_REMOTE": "1"})

        config.validate_bind_host("0.0.0.0")

    def test_loopback_detection_supports_names_and_ip_addresses(self):
        self.assertTrue(is_loopback_host("localhost"))
        self.assertTrue(is_loopback_host("127.0.0.1"))
        self.assertTrue(is_loopback_host("::1"))
        self.assertTrue(is_loopback_host("[::1]"))
        self.assertFalse(is_loopback_host("0.0.0.0"))
        self.assertFalse(is_loopback_host("proxy.example.com"))

    def test_rejects_an_empty_proxy_token_without_explicit_opt_in(self):
        with self.assertRaisesRegex(ConfigError, "proxy token"):
            Config.from_env({"CODEX_PROXY_AUTH_TOKEN": ""})

    def test_allows_an_empty_proxy_token_with_explicit_opt_in(self):
        config = Config.from_env(
            {
                "CODEX_PROXY_AUTH_TOKEN": "",
                "CODEX_PROXY_ALLOW_UNAUTHENTICATED": "true",
            }
        )

        self.assertEqual(config.proxy_token, "")

    def test_rejects_empty_models_and_invalid_scalar_settings(self):
        cases = [
            ({"CODEX_PROXY_MODEL": ""}, "MODEL"),
            ({"CODEX_PROXY_ALLOW_REMOTE": "sometimes"}, "ALLOW_REMOTE"),
            ({"CODEX_PROXY_TIMEOUT_SECONDS": "never"}, "must be a number"),
            ({"CODEX_PROXY_TIMEOUT_SECONDS": "0"}, "greater than zero"),
            ({"CODEX_PROXY_MAX_REQUEST_BYTES": "large"}, "must be an integer"),
            ({"CODEX_PROXY_MAX_REQUEST_BYTES": "-1"}, "greater than zero"),
        ]
        for env, expected in cases:
            with self.subTest(env=env), self.assertRaisesRegex(ConfigError, expected):
                Config.from_env(env)

    def test_rejects_upstream_urls_with_credentials_query_or_fragments(self):
        values = [
            "https://user:password@example.com/v1",
            "https://example.com/v1?token=redacted",
            "https://example.com/v1#fragment",
            "https:///missing-host",
        ]
        for value in values:
            with self.subTest(value=value), self.assertRaisesRegex(ConfigError, "upstream base URL"):
                Config.from_env({"CODEX_PROXY_UPSTREAM_BASE_URL": value})

    def test_normalizes_whitespace_and_trailing_slashes(self):
        config = Config.from_env(
            {
                "CODEX_PROXY_AUTH_MODE": " OPENAI ",
                "CODEX_PROXY_MODEL": " gpt-test ",
                "CODEX_PROXY_UPSTREAM_BASE_URL": " https://example.com/v1/ ",
            }
        )

        self.assertEqual(config.auth_mode, "openai")
        self.assertEqual(config.model, "gpt-test")
        self.assertEqual(config.upstream_base_url, "https://example.com/v1")


if __name__ == "__main__":
    unittest.main()
