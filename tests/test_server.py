import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from codex_to_cc_proxy.server import create_server


def sse(name, payload):
    return f"event: {name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n".encode()


class FakeUpstreamHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        self.server.requests.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(body)})
        payload = b"".join(
            [
                sse("response.output_text.delta", {"delta": "proxied"}),
                sse("response.completed", {"response": {"id": "resp_server", "usage": {"input_tokens": 3, "output_tokens": 2}}}),
            ]
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        return


class ServerTests(unittest.TestCase):
    def start_http_server(self, handler):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.requests = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_http_server, server, thread)
        return server

    def stop_http_server(self, server, thread):
        server.shutdown()
        server.server_close()
        thread.join(2)

    def post_json(self, url, payload, token="local-codex-proxy"):
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.headers, response.read()

    def test_messages_route_proxies_non_streaming_request(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = create_server(
            "127.0.0.1",
            0,
            {
                "CODEX_PROXY_AUTH_MODE": "openai",
                "OPENAI_API_KEY": "sk-test",
                "CODEX_PROXY_AUTH_TOKEN": "local-codex-proxy",
                "CODEX_PROXY_UPSTREAM_BASE_URL": f"http://127.0.0.1:{upstream.server_address[1]}",
            },
        )
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_http_server, proxy, thread)

        status, headers, body = self.post_json(
            f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
            {"model": "gpt-5.4", "messages": [{"role": "user", "content": "hello"}], "stream": False},
        )

        message = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "application/json")
        self.assertEqual(message["content"], [{"type": "text", "text": "proxied"}])
        self.assertEqual(upstream.requests[0]["path"], "/responses")
        self.assertEqual(upstream.requests[0]["headers"]["Authorization"], "Bearer sk-test")
        self.assertEqual(upstream.requests[0]["body"]["input"][0]["content"][0]["text"], "hello")

    def test_messages_route_proxies_streaming_request(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = create_server(
            "127.0.0.1",
            0,
            {
                "CODEX_PROXY_AUTH_MODE": "openai",
                "OPENAI_API_KEY": "sk-test",
                "CODEX_PROXY_AUTH_TOKEN": "local-codex-proxy",
                "CODEX_PROXY_UPSTREAM_BASE_URL": f"http://127.0.0.1:{upstream.server_address[1]}",
            },
        )
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_http_server, proxy, thread)

        status, headers, body = self.post_json(
            f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
            {"model": "gpt-5.4", "messages": [{"role": "user", "content": "hello"}], "stream": True},
        )

        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "text/event-stream")
        self.assertIn(b"event: message_start", body)
        self.assertIn(b"event: content_block_delta", body)
        self.assertIn(b"event: message_stop", body)

    def test_messages_route_strips_max_output_tokens_for_codex_mode(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = create_server(
            "127.0.0.1",
            0,
            {
                "CODEX_PROXY_AUTH_MODE": "codex",
                "CODEX_PROXY_ACCESS_TOKEN": "chatgpt-token",
                "CODEX_PROXY_AUTH_TOKEN": "local-codex-proxy",
                "CODEX_PROXY_UPSTREAM_BASE_URL": f"http://127.0.0.1:{upstream.server_address[1]}",
            },
        )
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_http_server, proxy, thread)

        self.post_json(
            f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
            {"model": "gpt-5.4", "messages": [{"role": "user", "content": "hello"}], "max_tokens": 64},
        )

        self.assertNotIn("max_output_tokens", upstream.requests[0]["body"])

    def test_messages_route_reloads_codex_auth_file_per_request(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        with tempfile.TemporaryDirectory() as directory:
            auth_file = Path(directory) / "auth.json"
            auth_file.write_text(json.dumps({"tokens": {"access_token": "old-token", "account_id": "acc_123"}}), encoding="utf-8")
            proxy = create_server(
                "127.0.0.1",
                0,
                {
                    "CODEX_PROXY_AUTH_MODE": "codex",
                    "CODEX_AUTH_FILE": str(auth_file),
                    "CODEX_PROXY_AUTH_TOKEN": "local-codex-proxy",
                    "CODEX_PROXY_UPSTREAM_BASE_URL": f"http://127.0.0.1:{upstream.server_address[1]}",
                },
            )
            auth_file.write_text(json.dumps({"tokens": {"access_token": "new-token", "account_id": "acc_123"}}), encoding="utf-8")
            thread = threading.Thread(target=proxy.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(self.stop_http_server, proxy, thread)

            self.post_json(
                f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
                {"model": "gpt-5.5", "messages": [{"role": "user", "content": "hello"}]},
            )

        self.assertEqual(upstream.requests[0]["headers"]["Authorization"], "Bearer new-token")

    def test_messages_route_rejects_wrong_proxy_token(self):
        upstream = self.start_http_server(FakeUpstreamHandler)
        proxy = create_server(
            "127.0.0.1",
            0,
            {
                "CODEX_PROXY_AUTH_MODE": "openai",
                "OPENAI_API_KEY": "sk-test",
                "CODEX_PROXY_AUTH_TOKEN": "local-codex-proxy",
                "CODEX_PROXY_UPSTREAM_BASE_URL": f"http://127.0.0.1:{upstream.server_address[1]}",
            },
        )
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_http_server, proxy, thread)

        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.post_json(
                f"http://127.0.0.1:{proxy.server_address[1]}/v1/messages",
                {"model": "gpt-5.4", "messages": [{"role": "user", "content": "hello"}]},
                token="wrong",
            )

        self.assertEqual(raised.exception.code, 401)


if __name__ == "__main__":
    unittest.main()
