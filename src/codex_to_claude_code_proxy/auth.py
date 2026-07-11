import base64
import json
import os
import stat
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .config import Config


class AuthConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Credentials:
    mode: str
    base_url: str
    headers: Mapping[str, str] = field(repr=False)


def load_credentials(config: Config, env: Mapping[str, str]) -> Credentials:
    if config.auth_mode == "openai":
        return load_openai_credentials(config, env)
    return load_codex_credentials(config, env)


def load_openai_credentials(config: Config, env: Mapping[str, str]) -> Credentials:
    token = env.get("OPENAI_API_KEY") or env.get("CODEX_API_KEY")
    if not token:
        raise AuthConfigError("OPENAI_API_KEY is required for openai mode")
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": f"codex-to-claude-code-proxy/{__version__}",
    }
    if env.get("OPENAI_ORG_ID"):
        headers["OpenAI-Organization"] = env["OPENAI_ORG_ID"]
    if env.get("OPENAI_PROJECT_ID"):
        headers["OpenAI-Project"] = env["OPENAI_PROJECT_ID"]
    return Credentials("openai", config.upstream_base_url, headers)


def load_codex_credentials(config: Config, env: Mapping[str, str]) -> Credentials:
    token = env.get("CODEX_PROXY_ACCESS_TOKEN")
    account_id = env.get("CODEX_PROXY_CHATGPT_ACCOUNT_ID")
    if not token:
        auth_data = read_codex_auth(env)
        tokens = auth_data.get("tokens")
        if not isinstance(tokens, dict):
            raise AuthConfigError("Codex auth file does not contain a tokens object")
        token_value = tokens.get("access_token")
        account_value = tokens.get("account_id")
        token = token_value if isinstance(token_value, str) else None
        if not account_id and isinstance(account_value, str):
            account_id = account_value
    if not token:
        raise AuthConfigError(
            "Codex ChatGPT access token was not found; run codex login or set CODEX_PROXY_ACCESS_TOKEN"
        )
    payload = decode_jwt_payload(token)
    reject_expired_token(payload)
    payload_account = payload.get("https://api.openai.com/auth.chatgpt_account_id") or payload.get("chatgpt_account_id")
    if not account_id and isinstance(payload_account, str):
        account_id = payload_account
    fedramp = bool(
        payload.get("https://api.openai.com/auth.chatgpt_account_is_fedramp")
        or payload.get("chatgpt_account_is_fedramp")
    )
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": f"codex-to-claude-code-proxy/{__version__}",
        "originator": "codex-to-claude-code-proxy",
    }
    if account_id:
        headers["ChatGPT-Account-ID"] = account_id
    if fedramp:
        headers["X-OpenAI-Fedramp"] = "true"
    return Credentials("codex", config.upstream_base_url, headers)


def read_codex_auth(env: Mapping[str, str]) -> dict:
    explicit = env.get("CODEX_AUTH_FILE")
    if explicit:
        auth_path = Path(explicit).expanduser()
    else:
        codex_home = Path(env.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
        auth_path = codex_home / "auth.json"
    try:
        metadata = auth_path.stat()
        if os.name != "nt" and stat.S_IMODE(metadata.st_mode) & 0o077:
            raise AuthConfigError(f"Codex auth file permissions are too broad: {auth_path}")
        value = json.loads(auth_path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise AuthConfigError(f"Codex auth file not found: {auth_path}") from error
    except OSError as error:
        raise AuthConfigError(f"Codex auth file could not be read: {auth_path}") from error
    except json.JSONDecodeError as error:
        raise AuthConfigError(f"Codex auth file is not valid JSON: {auth_path}") from error
    if not isinstance(value, dict):
        raise AuthConfigError(f"Codex auth file must contain a JSON object: {auth_path}")
    return value


def decode_jwt_payload(token: str) -> dict:
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    payload = parts[1]
    padding = "=" * (-len(payload) % 4)
    try:
        decoded = json.loads(base64.urlsafe_b64decode((payload + padding).encode()).decode())
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def reject_expired_token(payload: Mapping[str, object]) -> None:
    exp = payload.get("exp")
    if exp is None:
        return
    try:
        expires_at = int(exp)
    except (TypeError, ValueError):
        return
    if expires_at <= int(time.time()) + 30:
        raise AuthConfigError("Codex ChatGPT access token is expired or about to expire; run codex login")
