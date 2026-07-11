import http.client
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from codex_to_claude_code_proxy.server import create_server

FIXTURES = Path(__file__).parent / "fixtures"


class FakeUpstreamHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        self.server.requests.append(
            {
                "path": self.path,
                "headers": dict(self.headers),
                "body": json.loads(body),
            }
        )
        status = self.server.response_status
        payload = self.server.response_body
        self.send_response(status)
        self.send_header("Content-Type", self.server.response_content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
        self.wfile.flush()

    def log_message(self, format, *args):
        return


class ServerTests(unittest.TestCase):
    def start_http_server(
        self,
        handler,
        response_status=200,
        response_body=None,
        response_content_type="text/event-stream",
    ):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.requests = []
        server.response_status = response_status
        server.response_body = response_body or (FIXTURES / "responses_text_stream.sse").read_bytes()
        server.response_content_type = response_content_type
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_http_server, server, thread)
        return server

    def start_proxy(self, env):
        proxy = create_server("127.0.0.1", 0, env)
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_http_server, proxy, thread)
        return proxy

    def stop_http_server(self, server, thread):
        server.shutdown()
        server.server_close()
        thread.join(2)

    def proxy_env(self, upstream, **overrides):
        env = {
            "OPENAI_API_KEY": "redacted-openai-key",
            "CODEX_PROXY_AUTH_TOKEN": "local-codex-proxy",
            "CODEX_PROXY_UPSTREAM_BASE_URL": f"http://127.0.0.1:{upstream.server_address[1]}",
            "CODEX_PROXY_MODEL": "gpt-5.6",
        }
        env.update(overrides)
        return env

    def post_json(self, url, payload, token="local-codex-proxy"):
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            method="POST",
        )
        return urllib.request.urlopen(request, timeout=5)

    def get(self, url, token=None):
        headers = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5)

    def raw_request(self, proxy, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", proxy.server_address[1], timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        payload = response.read()
        result = response.status, dict(response.headers), payload
        connection.close()
        return result

    def test_health_route_is_minimal_and_does_not_require_authentication(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = self.start_proxy(self.proxy_env(upstream))

        with self.get(f"http://127.0.0.1:{proxy.server_address[1]}/healthz") as response:
            body = json.loads(response.read())

        self.assertEqual(response.status, 200)
        self.assertEqual(body, {"status": "ok"})

    def test_models_route_requires_proxy_authentication(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = self.start_proxy(self.proxy_env(upstream))

        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.get(f"http://127.0.0.1:{proxy.server_address[1]}/v1/models")

        self.assertEqual(raised.exception.code, 401)

    def test_models_route_accepts_x_api_key_authentication(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = self.start_proxy(self.proxy_env(upstream))

        status, _, payload = self.raw_request(
            proxy,
            "GET",
            "/v1/models",
            headers={"x-api-key": "local-codex-proxy"},
        )
        body = json.loads(payload)

        self.assertEqual(status, 200)
        self.assertEqual(body["data"][0]["id"], "gpt-5.6")

    def test_unknown_routes_and_methods_return_json_errors(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = self.start_proxy(self.proxy_env(upstream))

        get_status, _, get_payload = self.raw_request(proxy, "GET", "/missing")
        post_status, _, post_payload = self.raw_request(
            proxy,
            "POST",
            "/missing",
            body=b"{}",
            headers={"Authorization": "Bearer local-codex-proxy", "Content-Type": "application/json"},
        )
        options_status, _, options_payload = self.raw_request(proxy, "OPTIONS", "/v1/messages")

        self.assertEqual(get_status, 404)
        self.assertEqual(post_status, 404)
        self.assertEqual(options_status, 405)
        self.assertEqual(json.loads(get_payload)["error"]["type"], "not_found_error")
        self.assertEqual(json.loads(post_payload)["error"]["type"], "not_found_error")
        self.assertEqual(json.loads(options_payload)["error"]["message"], "method not allowed")

    def test_messages_route_proxies_a_non_streaming_request(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = self.start_proxy(self.proxy_env(upstream))

        with self.post_json(
            f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages?beta=true",
            {
                "model": "gpt-5.6",
                "max_tokens": 64,
                "messages": [{"role": "user", "content": "hello"}],
                "stream": False,
            },
        ) as response:
            message = json.loads(response.read())

        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers.get_content_type(), "application/json")
        self.assertEqual(message["content"], [{"type": "text", "text": "hello"}])
        self.assertEqual(upstream.requests[0]["path"], "/responses")
        self.assertEqual(upstream.requests[0]["headers"]["Authorization"], "Bearer redacted-openai-key")
        self.assertEqual(upstream.requests[0]["body"]["input"][0]["content"][0]["text"], "hello")

    def test_messages_route_streams_anthropic_sse_with_chunked_encoding(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = self.start_proxy(self.proxy_env(upstream))

        with self.post_json(
            f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
            {
                "model": "gpt-5.6",
                "max_tokens": 64,
                "messages": [{"role": "user", "content": "hello"}],
                "stream": True,
            },
        ) as response:
            body = response.read()

        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers.get_content_type(), "text/event-stream")
        self.assertEqual(response.headers["Transfer-Encoding"], "chunked")
        self.assertIn(b"event: message_start", body)
        self.assertIn(b'"text":"hel"', body)
        self.assertIn(b"event: message_stop", body)

    def test_messages_route_rejects_the_wrong_proxy_token(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = self.start_proxy(self.proxy_env(upstream))

        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.post_json(
                f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
                {"model": "gpt-5.6", "messages": [{"role": "user", "content": "hello"}]},
                token="wrong",
            )

        body = json.loads(raised.exception.read())
        self.assertEqual(raised.exception.code, 401)
        self.assertEqual(body["error"]["type"], "authentication_error")
        self.assertTrue(body["request_id"].startswith("req_"))

    def test_messages_route_enforces_the_configured_request_size_limit(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = self.start_proxy(self.proxy_env(upstream, CODEX_PROXY_MAX_REQUEST_BYTES="128"))

        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.post_json(
                f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
                {"model": "gpt-5.6", "messages": [{"role": "user", "content": "x" * 256}]},
            )

        body = json.loads(raised.exception.read())
        self.assertEqual(raised.exception.code, 413)
        self.assertEqual(body["error"]["type"], "request_too_large")
        self.assertEqual(upstream.requests, [])

    def test_messages_route_rejects_malformed_request_shapes(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = self.start_proxy(self.proxy_env(upstream))
        headers = {
            "Authorization": "Bearer local-codex-proxy",
            "Content-Type": "application/json",
        }
        cases = [
            (b"", {**headers, "Content-Length": "0"}, "request body is required"),
            (b"{}", {**headers, "Content-Length": "invalid"}, "Content-Length must be an integer"),
            (b"{", headers, "valid UTF-8 JSON"),
            (b"[]", headers, "JSON object"),
            (
                json.dumps({"messages": [], "stream": "yes"}).encode(),
                headers,
                "stream must be a boolean",
            ),
        ]
        for payload, request_headers, expected in cases:
            with self.subTest(expected=expected):
                status, _, response_payload = self.raw_request(
                    proxy,
                    "POST",
                    "/v1/messages",
                    body=payload,
                    headers=request_headers,
                )
                self.assertEqual(status, 400)
                self.assertIn(expected, json.loads(response_payload)["error"]["message"])
        self.assertEqual(upstream.requests, [])

    def test_messages_route_preserves_safe_upstream_error_status(self):
        payload = json.dumps({"error": {"type": "rate_limit_error", "message": "slow down"}}).encode()
        upstream = self.start_http_server(
            FakeUpstreamHandler,
            response_status=429,
            response_body=payload,
            response_content_type="application/json",
        )
        proxy = self.start_proxy(self.proxy_env(upstream))

        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.post_json(
                f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
                {"model": "gpt-5.6", "messages": [{"role": "user", "content": "hello"}]},
            )

        body = json.loads(raised.exception.read())
        self.assertEqual(raised.exception.code, 429)
        self.assertEqual(body["error"], {"type": "rate_limit_error", "message": "slow down"})
        self.assertTrue(body["request_id"].startswith("req_"))

    def test_messages_route_sanitizes_non_json_upstream_errors(self):
        upstream = self.start_http_server(
            FakeUpstreamHandler,
            response_status=503,
            response_body=b"internal details",
            response_content_type="text/plain",
        )
        proxy = self.start_proxy(self.proxy_env(upstream))

        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.post_json(
                f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
                {"model": "gpt-5.6", "messages": [{"role": "user", "content": "hello"}]},
            )

        body = json.loads(raised.exception.read())
        self.assertEqual(raised.exception.code, 503)
        self.assertEqual(body["error"]["message"], "upstream request failed with HTTP 503")

    def test_messages_route_reports_an_unreachable_upstream_without_internal_details(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        unavailable_port = upstream.server_address[1]
        upstream.shutdown()
        upstream.server_close()
        proxy = self.start_proxy(
            {
                "OPENAI_API_KEY": "redacted-openai-key",
                "CODEX_PROXY_UPSTREAM_BASE_URL": f"http://127.0.0.1:{unavailable_port}",
                "CODEX_PROXY_TIMEOUT_SECONDS": "0.1",
            }
        )

        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.post_json(
                f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
                {"model": "gpt-5.6", "messages": [{"role": "user", "content": "hello"}]},
            )

        body = json.loads(raised.exception.read())
        self.assertEqual(raised.exception.code, 502)
        self.assertEqual(body["error"]["message"], "upstream request could not be completed")

    def test_streaming_translation_errors_are_returned_inside_sse(self):
        upstream = self.start_http_server(
            FakeUpstreamHandler,
            response_body=b"event: response.created\ndata: not-json\n\n",
        )
        proxy = self.start_proxy(self.proxy_env(upstream))

        with self.post_json(
            f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
            {"model": "gpt-5.6", "messages": [{"role": "user", "content": "hello"}], "stream": True},
        ) as response:
            body = response.read()

        self.assertEqual(response.status, 200)
        self.assertIn(b"event: error", body)
        self.assertIn(b"event JSON is invalid", body)

    def test_codex_mode_reloads_local_credentials_and_removes_unsupported_limits(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = self.start_proxy(
            self.proxy_env(
                upstream,
                CODEX_PROXY_AUTH_MODE="codex",
                CODEX_PROXY_ACCESS_TOKEN="chatgpt-redacted",
            )
        )

        with self.post_json(
            f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
            {
                "model": "gpt-5.6",
                "max_tokens": 64,
                "messages": [{"role": "user", "content": "hello"}],
            },
        ) as response:
            response.read()

        headers = {key.lower(): value for key, value in upstream.requests[0]["headers"].items()}
        self.assertEqual(headers["authorization"], "Bearer chatgpt-redacted")
        self.assertNotIn("max_output_tokens", upstream.requests[0]["body"])
        self.assertEqual(headers["originator"], "codex-to-claude-code-proxy")

    def test_codex_auth_file_is_reloaded_for_each_request(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        with tempfile.TemporaryDirectory() as home:
            auth_file = Path(home) / "auth.json"
            auth_file.write_text(
                json.dumps({"tokens": {"access_token": "chatgpt-redacted"}}),
                encoding="utf-8",
            )
            auth_file.chmod(0o600)
            proxy = self.start_proxy(
                self.proxy_env(
                    upstream,
                    CODEX_PROXY_AUTH_MODE="codex",
                    CODEX_HOME=home,
                )
            )
            auth_file.unlink()

            with self.assertRaises(urllib.error.HTTPError) as raised:
                self.post_json(
                    f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
                    {"model": "gpt-5.6", "messages": [{"role": "user", "content": "hello"}]},
                )

        body = json.loads(raised.exception.read())
        self.assertEqual(raised.exception.code, 500)
        self.assertIn("auth file not found", body["error"]["message"])
        self.assertEqual(upstream.requests, [])

    def test_token_count_route_returns_a_positive_local_estimate(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = self.start_proxy(self.proxy_env(upstream))

        with self.post_json(
            f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages/count_tokens",
            {
                "model": "gpt-5.6",
                "system": "Be concise.",
                "messages": [{"role": "user", "content": "hello"}],
                "tools": [{"name": "noop", "input_schema": {"type": "object"}}],
            },
        ) as response:
            body = json.loads(response.read())

        self.assertGreater(body["input_tokens"], 0)
        self.assertEqual(upstream.requests, [])


if __name__ == "__main__":
    unittest.main()
