import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit


class ConfigError(RuntimeError):
    pass


TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
FALSE_VALUES = frozenset({"", "0", "false", "no", "off"})
DEFAULT_MODEL = "gpt-5.6"
DEFAULT_LOCAL_AUTH = "local-codex-proxy"
DEFAULT_TIMEOUT_SECONDS = 300.0
DEFAULT_MAX_REQUEST_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class Config:
    auth_mode: str
    model: str
    upstream_base_url: str
    proxy_token: str
    timeout_seconds: float
    max_request_bytes: int
    allow_remote: bool
    allow_unauthenticated: bool

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Config":
        auth_mode = env.get("CODEX_PROXY_AUTH_MODE", "openai").strip().lower()
        if auth_mode not in {"openai", "codex"}:
            raise ConfigError(f"unsupported auth mode: {auth_mode}")
        model = env.get("CODEX_PROXY_MODEL", DEFAULT_MODEL).strip()
        if not model:
            raise ConfigError("CODEX_PROXY_MODEL must not be empty")
        default_base_url = (
            "https://api.openai.com/v1" if auth_mode == "openai" else "https://chatgpt.com/backend-api/codex"
        )
        upstream_base_url = normalize_base_url(env.get("CODEX_PROXY_UPSTREAM_BASE_URL", default_base_url))
        proxy_token = env.get("CODEX_PROXY_AUTH_TOKEN", DEFAULT_LOCAL_AUTH)
        allow_remote = parse_bool(env.get("CODEX_PROXY_ALLOW_REMOTE", "0"), "CODEX_PROXY_ALLOW_REMOTE")
        allow_unauthenticated = parse_bool(
            env.get("CODEX_PROXY_ALLOW_UNAUTHENTICATED", "0"),
            "CODEX_PROXY_ALLOW_UNAUTHENTICATED",
        )
        if not proxy_token and not allow_unauthenticated:
            raise ConfigError("proxy token must not be empty unless CODEX_PROXY_ALLOW_UNAUTHENTICATED is enabled")
        timeout_seconds = parse_positive_float(
            env.get("CODEX_PROXY_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT_SECONDS)),
            "CODEX_PROXY_TIMEOUT_SECONDS",
        )
        max_request_bytes = parse_positive_int(
            env.get("CODEX_PROXY_MAX_REQUEST_BYTES", str(DEFAULT_MAX_REQUEST_BYTES)),
            "CODEX_PROXY_MAX_REQUEST_BYTES",
        )
        return cls(
            auth_mode=auth_mode,
            model=model,
            upstream_base_url=upstream_base_url,
            proxy_token=proxy_token,
            timeout_seconds=timeout_seconds,
            max_request_bytes=max_request_bytes,
            allow_remote=allow_remote,
            allow_unauthenticated=allow_unauthenticated,
        )

    def validate_bind_host(self, host: str) -> None:
        if not self.allow_remote and not is_loopback_host(host):
            raise ConfigError(
                "remote binding is disabled; use a loopback host or explicitly set CODEX_PROXY_ALLOW_REMOTE=1"
            )


def parse_bool(value: str, name: str) -> bool:
    normalized = value.strip().lower()
    if normalized in TRUE_VALUES:
        return True
    if normalized in FALSE_VALUES:
        return False
    raise ConfigError(f"{name} must be one of: 0, 1, false, true, no, yes, off, on")


def parse_positive_float(value: str, name: str) -> float:
    try:
        parsed = float(value)
    except ValueError as error:
        raise ConfigError(f"{name} must be a number") from error
    if parsed <= 0:
        raise ConfigError(f"{name} must be greater than zero")
    return parsed


def parse_positive_int(value: str, name: str) -> int:
    try:
        parsed = int(value)
    except ValueError as error:
        raise ConfigError(f"{name} must be an integer") from error
    if parsed <= 0:
        raise ConfigError(f"{name} must be greater than zero")
    return parsed


def normalize_base_url(value: str) -> str:
    normalized = value.strip().rstrip("/")
    parsed = urlsplit(normalized)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ConfigError("upstream base URL must be an HTTP or HTTPS URL without credentials, query, or fragment")
    return normalized


def is_loopback_host(host: str) -> bool:
    normalized = host.strip().lower()
    if normalized == "localhost":
        return True
    if normalized.startswith("[") and normalized.endswith("]"):
        normalized = normalized[1:-1]
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False
