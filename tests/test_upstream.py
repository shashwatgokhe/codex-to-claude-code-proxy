import io
import unittest

from codex_to_claude_code_proxy.auth import Credentials
from codex_to_claude_code_proxy.upstream import (
    UpstreamConnectionError,
    UpstreamResponse,
    post_responses,
    prepare_payload,
)


class UpstreamTests(unittest.TestCase):
    def test_openai_payload_is_preserved(self):
        credentials = Credentials("openai", "https://api.openai.com/v1", {})
        payload = {"model": "gpt-5.6", "metadata": {"user_id": "redacted"}, "max_output_tokens": 64}

        prepared = prepare_payload(credentials, payload)

        self.assertEqual(prepared, payload)
        self.assertIsNot(prepared, payload)

    def test_codex_payload_uses_the_experimental_backend_shape(self):
        credentials = Credentials("codex", "https://chatgpt.com/backend-api/codex", {})

        prepared = prepare_payload(
            credentials,
            {"model": "gpt-5.6", "metadata": {"user_id": "redacted"}, "max_output_tokens": 64},
        )

        self.assertNotIn("max_output_tokens", prepared)
        self.assertNotIn("metadata", prepared)
        self.assertEqual(prepared["client_metadata"], {"user_id": "redacted"})
        self.assertEqual(prepared["include"], [])

    def test_upstream_response_is_a_closing_context_manager(self):
        stream = io.BytesIO(b"payload")

        with UpstreamResponse(200, {}, stream) as response:
            self.assertEqual(response.read(), b"payload")

        self.assertTrue(stream.closed)

    def test_transport_rejects_non_http_urls_even_if_credentials_are_constructed_directly(self):
        credentials = Credentials("openai", "file:///tmp/redacted", {})

        with self.assertRaisesRegex(UpstreamConnectionError, "HTTP or HTTPS"):
            post_responses(credentials, {"model": "gpt-5.6"})


if __name__ == "__main__":
    unittest.main()
