import json
import os
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .auth import AuthConfigError, load_credentials
from .translator import anthropic_to_responses, responses_sse_to_anthropic_message, responses_sse_to_anthropic_stream
from .upstream import post_responses


@dataclass(frozen=True)
class ProxyState:
    credentials: object
    credential_env: dict
    auth_token: str
    model: str
    timeout: int


def create_server(host, port, env=None):
    values = dict(os.environ if env is None else env)
    state = ProxyState(
        credentials=load_credentials(values),
        credential_env=values,
        auth_token=values.get("CODEX_PROXY_AUTH_TOKEN", "local-codex-proxy"),
        model=values.get("CODEX_PROXY_MODEL", "gpt-5.5"),
        timeout=int(values.get("CODEX_PROXY_TIMEOUT_SECONDS", "300")),
    )
    server = ThreadingHTTPServer((host, port), ProxyHandler)
    server.state = state
    return server


class ProxyHandler(BaseHTTPRequestHandler):
    server_version = "codex-to-cc-proxy"

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/healthz":
            self.send_json(200, {"ok": True})
            return
        if path == "/v1/models":
            self.send_json(
                200,
                {
                    "data": [{"id": self.server.state.model, "type": "model", "display_name": self.server.state.model}],
                    "has_more": False,
                    "first_id": self.server.state.model,
                    "last_id": self.server.state.model,
                },
            )
            return
        self.send_error_json(404, "not found")

    def do_POST(self):
        path = urlparse(self.path).path
        if path not in ("/v1/messages", "/v1/messages/count_tokens"):
            self.send_error_json(404, "not found")
            return
        if not self.authorized():
            self.send_error_json(401, "unauthorized")
            return
        try:
            body = self.read_json()
        except ValueError as error:
            self.send_error_json(400, str(error))
            return
        if path == "/v1/messages/count_tokens":
            self.send_json(200, {"input_tokens": estimate_tokens(body)})
            return
        try:
            payload = anthropic_to_responses(body, self.server.state.model)
            credentials = load_credentials(self.server.state.credential_env)
            upstream = post_responses(credentials, payload, self.server.state.timeout)
        except AuthConfigError as error:
            self.send_error_json(500, str(error))
            return
        except Exception as error:
            self.send_error_json(502, str(error))
            return
        if upstream.status >= 400:
            self.send_upstream_error(upstream)
            return
        model = body.get("model") or self.server.state.model
        if body.get("stream"):
            self.send_bytes(200, "text/event-stream", responses_sse_to_anthropic_stream(upstream.body, model))
        else:
            self.send_json(200, responses_sse_to_anthropic_message(upstream.body, model))

    def authorized(self):
        expected = self.server.state.auth_token
        if not expected:
            return True
        authorization = self.headers.get("Authorization", "")
        api_key = self.headers.get("x-api-key", "")
        return authorization == f"Bearer {expected}" or api_key == expected

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            raise ValueError("request body is required")
        try:
            return json.loads(self.rfile.read(length).decode())
        except json.JSONDecodeError as error:
            raise ValueError("request body must be valid JSON") from error

    def send_json(self, status, body):
        payload = json.dumps(body, separators=(",", ":")).encode()
        self.send_bytes(status, "application/json", payload)

    def send_bytes(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, status, message):
        self.send_json(status, {"type": "error", "error": {"type": "invalid_request_error", "message": message}})

    def send_upstream_error(self, upstream):
        try:
            message = json.loads(upstream.body.decode())
        except (UnicodeDecodeError, json.JSONDecodeError):
            message = upstream.body.decode("utf-8", errors="replace")
        self.send_json(upstream.status, {"type": "error", "error": {"type": "upstream_error", "message": message}})

    def log_message(self, format, *args):
        return


def estimate_tokens(body):
    total = 0
    for message in body.get("messages") or []:
        content = message.get("content", "")
        if isinstance(content, str):
            total += len(content)
        else:
            total += len(json.dumps(content, separators=(",", ":")))
    system = body.get("system")
    if system:
        total += len(system if isinstance(system, str) else json.dumps(system, separators=(",", ":")))
    return max(1, total // 4)
