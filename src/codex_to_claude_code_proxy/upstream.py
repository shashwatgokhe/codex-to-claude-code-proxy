import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import BinaryIO
from urllib.parse import urlsplit

from .auth import Credentials


class UpstreamConnectionError(RuntimeError):
    pass


@dataclass
class UpstreamResponse:
    status: int
    headers: Mapping[str, str]
    stream: BinaryIO = field(repr=False)

    def read(self, limit: int = -1) -> bytes:
        return self.stream.read(limit)

    def close(self) -> None:
        self.stream.close()

    def __enter__(self) -> "UpstreamResponse":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()


def post_responses(credentials: Credentials, payload: Mapping[str, object], timeout: float = 300) -> UpstreamResponse:
    url = f"{credentials.base_url}/responses"
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise UpstreamConnectionError("upstream URL must use HTTP or HTTPS")
    headers = dict(credentials.headers)
    headers["Accept"] = "text/event-stream"
    headers["Content-Type"] = "application/json"
    body = json.dumps(prepare_payload(credentials, payload), separators=(",", ":"), ensure_ascii=False).encode()
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        response = urllib.request.build_opener().open(request, timeout=timeout)
        return UpstreamResponse(response.status, dict(response.headers), response)
    except urllib.error.HTTPError as error:
        return UpstreamResponse(error.code, dict(error.headers), error)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise UpstreamConnectionError("upstream request could not be completed") from error


def prepare_payload(credentials: Credentials, payload: Mapping[str, object]) -> dict:
    prepared = dict(payload)
    if credentials.mode == "codex":
        prepared.pop("max_output_tokens", None)
        metadata = prepared.pop("metadata", None)
        if metadata is not None:
            prepared["client_metadata"] = metadata
        prepared.setdefault("include", [])
    return prepared
