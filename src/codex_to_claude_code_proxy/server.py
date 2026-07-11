import hmac
import json
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import __version__
from .auth import AuthConfigError, load_credentials
from .config import Config
from .translator import (
    TranslationError,
    anthropic_to_responses,
    format_sse,
    iter_anthropic_stream,
    iter_sse,
    responses_sse_to_anthropic_message,
)
from .upstream import UpstreamConnectionError, UpstreamResponse, post_responses


@dataclass(frozen=True)
class ProxyState:
    config: Config
    credential_env: Mapping[str, str]


class ProxyHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class RequestError(RuntimeError):
    def __init__(self, status: int, error_type: str, message: str):
        super().__init__(message)
        self.status = status
        self.error_type = error_type
        self.message = message


def create_server(host: str, port: int, env: Mapping[str, str] | None = None) -> ProxyHTTPServer:
    values = dict(os.environ if env is None else env)
    config = Config.from_env(values)
    config.validate_bind_host(host)
    load_credentials(config, values)
    server = ProxyHTTPServer((host, port), ProxyHandler)
    server.state = ProxyState(config=config, credential_env=values)
    return server


class ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"codex-to-claude-code-proxy/{__version__}"
    sys_version = ""

    def do_GET(self) -> None:
        self.request_id = make_request_id()
        path = urlsplit(self.path).path
        if path == "/healthz":
            self.send_json(200, {"status": "ok"})
            return
        if path == "/v1/models":
            if not self.authorized():
                self.send_error_json(401, "authentication_error", "invalid proxy authentication")
                return
            model = self.server.state.config.model
            self.send_json(
                200,
                {
                    "data": [{"id": model, "type": "model", "display_name": model}],
                    "has_more": False,
                    "first_id": model,
                    "last_id": model,
                },
            )
            return
        self.send_error_json(404, "not_found_error", "resource not found")

    def do_POST(self) -> None:
        self.request_id = make_request_id()
        path = urlsplit(self.path).path
        if path not in {"/v1/messages", "/v1/messages/count_tokens"}:
            self.send_error_json(404, "not_found_error", "resource not found")
            return
        if not self.authorized():
            self.send_error_json(401, "authentication_error", "invalid proxy authentication")
            return
        try:
            body = self.read_json()
            if path == "/v1/messages/count_tokens":
                self.send_json(200, {"input_tokens": estimate_tokens(body)})
                return
            self.proxy_message(body)
        except RequestError as error:
            self.send_error_json(error.status, error.error_type, error.message)
        except TranslationError as error:
            self.send_error_json(400, "invalid_request_error", str(error))
        except AuthConfigError as error:
            self.send_error_json(500, "api_error", str(error))
        except UpstreamConnectionError:
            self.send_error_json(502, "api_error", "upstream request could not be completed")

    def do_HEAD(self) -> None:
        self.method_not_allowed()

    def do_OPTIONS(self) -> None:
        self.method_not_allowed()

    def do_PUT(self) -> None:
        self.method_not_allowed()

    def do_PATCH(self) -> None:
        self.method_not_allowed()

    def do_DELETE(self) -> None:
        self.method_not_allowed()

    def proxy_message(self, body: Mapping[str, object]) -> None:
        stream_requested = body.get("stream", False)
        if not isinstance(stream_requested, bool):
            raise RequestError(400, "invalid_request_error", "stream must be a boolean")
        state = self.server.state
        payload = anthropic_to_responses(body, state.config.model)
        credentials = load_credentials(state.config, state.credential_env)
        with post_responses(credentials, payload, state.config.timeout_seconds) as upstream:
            if upstream.status >= 400:
                self.send_upstream_error(upstream)
                return
            model = str(body.get("model") or state.config.model)
            if stream_requested:
                self.send_anthropic_stream(upstream, model)
            else:
                message = responses_sse_to_anthropic_message(upstream.read(), model)
                self.send_json(200, message)

    def send_anthropic_stream(self, upstream: UpstreamResponse, model: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_standard_headers()
        self.end_headers()
        try:
            for chunk in iter_anthropic_stream(iter_sse(upstream.stream), model):
                self.write_chunk(chunk)
            self.finish_chunks()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except TranslationError as error:
            payload = format_sse(
                "error",
                {
                    "type": "error",
                    "error": {"type": "api_error", "message": str(error)},
                },
            )
            try:
                self.write_chunk(payload)
                self.finish_chunks()
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    def authorized(self) -> bool:
        expected = self.server.state.config.proxy_token
        if not expected:
            return True
        authorization = self.headers.get("Authorization", "")
        bearer = authorization[7:] if authorization.startswith("Bearer ") else ""
        api_key = self.headers.get("x-api-key", "")
        return secure_equal(bearer, expected) or secure_equal(api_key, expected)

    def read_json(self) -> dict:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise RequestError(400, "invalid_request_error", "Content-Length is required")
        try:
            length = int(raw_length)
        except ValueError as error:
            raise RequestError(400, "invalid_request_error", "Content-Length must be an integer") from error
        if length <= 0:
            raise RequestError(400, "invalid_request_error", "request body is required")
        if length > self.server.state.config.max_request_bytes:
            self.close_connection = True
            raise RequestError(413, "request_too_large", "request exceeds the configured size limit")
        payload = self.rfile.read(length)
        if len(payload) != length:
            raise RequestError(400, "invalid_request_error", "request body ended unexpectedly")
        try:
            value = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise RequestError(400, "invalid_request_error", "request body must be valid UTF-8 JSON") from error
        if not isinstance(value, dict):
            raise RequestError(400, "invalid_request_error", "request body must be a JSON object")
        return value

    def send_json(self, status: int, body: Mapping[str, object]) -> None:
        payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
        self.send_bytes(status, "application/json", payload)

    def send_bytes(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_standard_headers()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def send_standard_headers(self) -> None:
        self.send_header("request-id", self.request_id)
        self.send_header("X-Content-Type-Options", "nosniff")

    def send_error_json(self, status: int, error_type: str, message: str) -> None:
        self.send_json(
            status,
            {
                "type": "error",
                "error": {"type": error_type, "message": message},
                "request_id": self.request_id,
            },
        )

    def send_upstream_error(self, upstream: UpstreamResponse) -> None:
        status = upstream.status if 400 <= upstream.status <= 599 else 502
        error_type = error_type_for_status(status)
        message = f"upstream request failed with HTTP {status}"
        body = upstream.read(2 * 1024 * 1024)
        try:
            value = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            value = None
        if isinstance(value, Mapping):
            error = value.get("error")
            if isinstance(error, Mapping):
                candidate_type = error.get("type")
                candidate_message = error.get("message")
                if isinstance(candidate_type, str) and candidate_type:
                    error_type = candidate_type
                if isinstance(candidate_message, str) and candidate_message:
                    message = candidate_message
        self.send_error_json(status, error_type, message)

    def write_chunk(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.wfile.write(f"{len(chunk):X}\r\n".encode())
        self.wfile.write(chunk)
        self.wfile.write(b"\r\n")
        self.wfile.flush()

    def finish_chunks(self) -> None:
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def method_not_allowed(self) -> None:
        self.request_id = make_request_id()
        self.send_error_json(405, "invalid_request_error", "method not allowed")

    def log_message(self, format, *args) -> None:
        return


def secure_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def make_request_id() -> str:
    return f"req_{secrets.token_urlsafe(18)}"


def error_type_for_status(status: int) -> str:
    return {
        400: "invalid_request_error",
        401: "authentication_error",
        403: "permission_error",
        404: "not_found_error",
        413: "request_too_large",
        429: "rate_limit_error",
        500: "api_error",
        504: "timeout_error",
        529: "overloaded_error",
    }.get(status, "api_error")


def estimate_tokens(body: Mapping[str, object]) -> int:
    relevant = {
        key: body[key]
        for key in ("system", "messages", "tools", "tool_choice")
        if key in body and body[key] is not None
    }
    serialized = json.dumps(relevant, separators=(",", ":"), ensure_ascii=False)
    return max(1, (len(serialized) + 3) // 4)
