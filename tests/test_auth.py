import base64
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from codex_to_claude_code_proxy.auth import AuthConfigError, load_credentials
from codex_to_claude_code_proxy.config import Config


def encode_segment(value):
    raw = json.dumps(value, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def jwt(payload):
    return f"{encode_segment({'alg': 'none', 'typ': 'JWT'})}.{encode_segment(payload)}.signature"


class AuthTests(unittest.TestCase):
    def test_openai_mode_is_the_default(self):
        env = {"OPENAI_API_KEY": "redacted-openai-key"}

        credentials = load_credentials(Config.from_env(env), env)

        self.assertEqual(credentials.mode, "openai")
        self.assertEqual(credentials.base_url, "https://api.openai.com/v1")
        self.assertEqual(credentials.headers["Authorization"], "Bearer redacted-openai-key")

    def test_openai_mode_requires_an_api_key(self):
        config = Config.from_env({})

        with self.assertRaisesRegex(AuthConfigError, "OPENAI_API_KEY"):
            load_credentials(config, {})

    def test_openai_mode_adds_optional_organization_and_project_headers(self):
        env = {
            "OPENAI_API_KEY": "redacted-openai-key",
            "OPENAI_ORG_ID": "org_redacted",
            "OPENAI_PROJECT_ID": "proj_redacted",
        }

        credentials = load_credentials(Config.from_env(env), env)

        self.assertEqual(credentials.headers["OpenAI-Organization"], "org_redacted")
        self.assertEqual(credentials.headers["OpenAI-Project"], "proj_redacted")

    def test_openai_mode_accepts_the_legacy_codex_api_key_alias(self):
        env = {"CODEX_API_KEY": "redacted-openai-key"}

        credentials = load_credentials(Config.from_env(env), env)

        self.assertEqual(credentials.headers["Authorization"], "Bearer redacted-openai-key")

    def test_codex_mode_loads_the_local_auth_file(self):
        token = jwt({"exp": int(time.time()) + 3600})
        with tempfile.TemporaryDirectory() as home:
            auth_file = Path(home) / "auth.json"
            auth_file.write_text(
                json.dumps({"tokens": {"access_token": token, "account_id": "acc_redacted"}}),
                encoding="utf-8",
            )
            auth_file.chmod(0o600)
            env = {"CODEX_PROXY_AUTH_MODE": "codex", "CODEX_HOME": home}

            credentials = load_credentials(Config.from_env(env), env)

        self.assertEqual(credentials.mode, "codex")
        self.assertEqual(credentials.base_url, "https://chatgpt.com/backend-api/codex")
        self.assertEqual(credentials.headers["Authorization"], f"Bearer {token}")
        self.assertEqual(credentials.headers["ChatGPT-Account-ID"], "acc_redacted")

    def test_codex_mode_rejects_expired_access_tokens(self):
        token = jwt({"exp": int(time.time()) - 60})
        env = {"CODEX_PROXY_AUTH_MODE": "codex", "CODEX_PROXY_ACCESS_TOKEN": token}

        with self.assertRaisesRegex(AuthConfigError, "expired"):
            load_credentials(Config.from_env(env), env)

    def test_codex_mode_extracts_account_and_fedramp_claims(self):
        token = jwt(
            {
                "exp": int(time.time()) + 3600,
                "https://api.openai.com/auth.chatgpt_account_id": "acc_claim",
                "https://api.openai.com/auth.chatgpt_account_is_fedramp": True,
            }
        )
        env = {"CODEX_PROXY_AUTH_MODE": "codex", "CODEX_PROXY_ACCESS_TOKEN": token}

        credentials = load_credentials(Config.from_env(env), env)

        self.assertEqual(credentials.headers["ChatGPT-Account-ID"], "acc_claim")
        self.assertEqual(credentials.headers["X-OpenAI-Fedramp"], "true")
        self.assertEqual(credentials.headers["originator"], "codex-to-claude-code-proxy")

    def test_codex_mode_handles_opaque_and_malformed_jwt_values_without_decoding_them(self):
        for token in ["opaque-redacted", "header.not-base64.signature", "header.W10.signature"]:
            with self.subTest(token=token):
                env = {"CODEX_PROXY_AUTH_MODE": "codex", "CODEX_PROXY_ACCESS_TOKEN": token}
                credentials = load_credentials(Config.from_env(env), env)
                self.assertEqual(credentials.headers["Authorization"], f"Bearer {token}")

    def test_codex_mode_reports_missing_and_invalid_auth_files(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "auth.json"
            env = {"CODEX_PROXY_AUTH_MODE": "codex", "CODEX_AUTH_FILE": str(path)}
            with self.assertRaisesRegex(AuthConfigError, "not found"):
                load_credentials(Config.from_env(env), env)
            cases = [
                ("not-json", "valid JSON"),
                ("[]", "JSON object"),
                ("{}", "tokens object"),
                ('{"tokens":[]}', "tokens object"),
                ('{"tokens":{}}', "access token"),
            ]
            for content, expected in cases:
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    path.chmod(0o600)
                    with self.assertRaisesRegex(AuthConfigError, expected):
                        load_credentials(Config.from_env(env), env)

    @unittest.skipIf(os.name == "nt", "POSIX permissions are unavailable")
    def test_codex_mode_rejects_an_auth_file_readable_by_other_users(self):
        with tempfile.TemporaryDirectory() as home:
            auth_file = Path(home) / "auth.json"
            auth_file.write_text(
                json.dumps({"tokens": {"access_token": "redacted-token"}}),
                encoding="utf-8",
            )
            auth_file.chmod(0o644)
            env = {"CODEX_PROXY_AUTH_MODE": "codex", "CODEX_HOME": home}

            with self.assertRaisesRegex(AuthConfigError, "permissions"):
                load_credentials(Config.from_env(env), env)

    def test_credentials_repr_never_contains_a_secret(self):
        env = {"OPENAI_API_KEY": "redacted-never-print-key"}

        credentials = load_credentials(Config.from_env(env), env)

        self.assertNotIn("redacted-never-print-key", repr(credentials))


if __name__ == "__main__":
    unittest.main()
