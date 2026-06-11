import json
import urllib.error
import urllib.request
from dataclasses import dataclass


@dataclass(frozen=True)
class UpstreamResponse:
    status: int
    headers: dict
    body: bytes


def post_responses(credentials, payload, timeout=300):
    url = f"{credentials.base_url}/responses"
    headers = dict(credentials.headers)
    headers["Accept"] = "text/event-stream"
    headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=json.dumps(prepare_payload(credentials, payload)).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return UpstreamResponse(response.status, dict(response.headers), response.read())
    except urllib.error.HTTPError as error:
        return UpstreamResponse(error.code, dict(error.headers), error.read())


def prepare_payload(credentials, payload):
    prepared = dict(payload)
    if getattr(credentials, "mode", "") == "codex":
        prepared.pop("max_output_tokens", None)
    return prepared
