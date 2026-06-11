import base64
import json
import tempfile
import time
import unittest
from pathlib import Path

from codex_to_cc_proxy.auth import AuthConfigError, load_credentials


def encode_segment(value):
    raw = json.dumps(value, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def jwt(payload):
    return f"{encode_segment({'alg': 'none', 'typ': 'JWT'})}.{encode_segment(payload)}.signature"


class AuthTests(unittest.TestCase):
    def test_loads_chatgpt_auth_json(self):
        token = jwt({"exp": int(time.time()) + 3600})
        with tempfile.TemporaryDirectory() as home:
            auth_file = Path(home) / "auth.json"
            auth_file.write_text(json.dumps({"tokens": {"access_token": token, "account_id": "acc_123"}}), encoding="utf-8")

            credentials = load_credentials({"CODEX_HOME": home})

        self.assertEqual(credentials.base_url, "https://chatgpt.com/backend-api/codex")
        self.assertEqual(credentials.headers["Authorization"], f"Bearer {token}")
        self.assertEqual(credentials.headers["ChatGPT-Account-ID"], "acc_123")

    def test_loads_openai_api_key_mode(self):
        credentials = load_credentials({"CODEX_PROXY_AUTH_MODE": "openai", "OPENAI_API_KEY": "sk-test"})

        self.assertEqual(credentials.base_url, "https://api.openai.com/v1")
        self.assertEqual(credentials.headers["Authorization"], "Bearer sk-test")

    def test_rejects_expired_chatgpt_access_token(self):
        token = jwt({"exp": int(time.time()) - 60})
        with tempfile.TemporaryDirectory() as home:
            auth_file = Path(home) / "auth.json"
            auth_file.write_text(json.dumps({"tokens": {"access_token": token}}), encoding="utf-8")

            with self.assertRaisesRegex(AuthConfigError, "expired"):
                load_credentials({"CODEX_HOME": home})


if __name__ == "__main__":
    unittest.main()
