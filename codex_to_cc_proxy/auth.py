import base64
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path


class AuthConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Credentials:
    mode: str
    base_url: str
    headers: dict


def load_credentials(env=None):
    values = dict(os.environ if env is None else env)
    mode = values.get("CODEX_PROXY_AUTH_MODE", "codex").strip().lower()
    if mode == "openai":
        return load_openai_credentials(values)
    if mode == "codex":
        return load_codex_credentials(values)
    raise AuthConfigError(f"unsupported auth mode: {mode}")


def load_openai_credentials(values):
    token = values.get("CODEX_API_KEY") or values.get("OPENAI_API_KEY")
    if not token:
        raise AuthConfigError("OPENAI_API_KEY or CODEX_API_KEY is required for openai mode")
    headers = {"Authorization": f"Bearer {token}"}
    if values.get("OPENAI_ORG_ID"):
        headers["OpenAI-Organization"] = values["OPENAI_ORG_ID"]
    if values.get("OPENAI_PROJECT_ID"):
        headers["OpenAI-Project"] = values["OPENAI_PROJECT_ID"]
    base_url = clean_base_url(values.get("CODEX_PROXY_UPSTREAM_BASE_URL") or "https://api.openai.com/v1")
    return Credentials("openai", base_url, headers)


def load_codex_credentials(values):
    token = values.get("CODEX_PROXY_ACCESS_TOKEN")
    account_id = values.get("CODEX_PROXY_CHATGPT_ACCOUNT_ID")
    fedramp = False
    if not token:
        auth_data = read_codex_auth(values)
        tokens = auth_data.get("tokens") or {}
        token = tokens.get("access_token")
        account_id = account_id or tokens.get("account_id")
    if not token:
        raise AuthConfigError("Codex ChatGPT access token was not found. Run codex login or set CODEX_PROXY_ACCESS_TOKEN")
    payload = decode_jwt_payload(token)
    reject_expired_token(payload)
    account_id = account_id or payload.get("https://api.openai.com/auth.chatgpt_account_id") or payload.get("chatgpt_account_id")
    fedramp = bool(payload.get("https://api.openai.com/auth.chatgpt_account_is_fedramp") or payload.get("chatgpt_account_is_fedramp"))
    headers = {"Authorization": f"Bearer {token}"}
    if account_id:
        headers["ChatGPT-Account-ID"] = account_id
    if fedramp:
        headers["X-OpenAI-Fedramp"] = "true"
    base_url = clean_base_url(values.get("CODEX_PROXY_UPSTREAM_BASE_URL") or "https://chatgpt.com/backend-api/codex")
    return Credentials("codex", base_url, headers)


def read_codex_auth(values):
    explicit = values.get("CODEX_AUTH_FILE")
    if explicit:
        auth_path = Path(explicit)
    else:
        codex_home = Path(values.get("CODEX_HOME") or Path.home() / ".codex")
        auth_path = codex_home / "auth.json"
    try:
        return json.loads(auth_path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise AuthConfigError(f"Codex auth file not found: {auth_path}") from error
    except json.JSONDecodeError as error:
        raise AuthConfigError(f"Codex auth file is not valid JSON: {auth_path}") from error


def decode_jwt_payload(token):
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    payload = parts[1]
    padding = "=" * (-len(payload) % 4)
    try:
        return json.loads(base64.urlsafe_b64decode((payload + padding).encode()).decode())
    except (ValueError, json.JSONDecodeError):
        return {}


def reject_expired_token(payload):
    exp = payload.get("exp")
    if exp is None:
        return
    try:
        expires_at = int(exp)
    except (TypeError, ValueError):
        return
    if expires_at <= int(time.time()):
        raise AuthConfigError("Codex ChatGPT access token is expired. Run codex login to refresh it")


def clean_base_url(value):
    return value.rstrip("/")
