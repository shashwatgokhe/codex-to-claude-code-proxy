import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TextIO
from urllib.parse import urlsplit

from . import __version__
from .auth import AuthConfigError, load_credentials
from .config import DEFAULT_LOCAL_AUTH, DEFAULT_MODEL, Config, ConfigError
from .server import create_server
from .settings import build_settings, write_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codex-to-claude-code-proxy",
        description="Local Anthropic-compatible gateway for OpenAI Responses models",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    serve = subparsers.add_parser("serve", help="start the local proxy")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--auth-mode", choices=("openai", "codex"), default=None)
    serve.add_argument("--model", default=None)

    settings = subparsers.add_parser("settings", help="generate Claude Code settings")
    settings.add_argument("--host", default="127.0.0.1")
    settings.add_argument("--port", type=int, default=4141)
    settings.add_argument("--model", default=DEFAULT_MODEL)
    settings.add_argument("--token", default=DEFAULT_LOCAL_AUTH)
    settings.add_argument("--output", type=Path)

    subparsers.add_parser("doctor", help="validate local configuration without making a model request")
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    output = stdout or sys.stdout
    errors = stderr or sys.stderr
    values = dict(os.environ if env is None else env)
    args = build_parser().parse_args(argv)
    try:
        if args.command == "doctor":
            return run_doctor(values, output)
        if args.command == "settings":
            return run_settings(args, output)
        if args.command == "serve":
            return run_server(args, values, output)
    except (ConfigError, AuthConfigError, OSError, ValueError) as error:
        print(f"error: {error}", file=errors)
        return 2
    return 2


def run_doctor(env: Mapping[str, str], stdout: TextIO) -> int:
    config = Config.from_env(env)
    load_credentials(config, env)
    parsed = urlsplit(config.upstream_base_url)
    report = {
        "status": "ok",
        "auth_mode": config.auth_mode,
        "model": config.model,
        "upstream": f"{parsed.scheme}://{parsed.netloc}{parsed.path}",
        "local_only": not config.allow_remote,
        "experimental": config.auth_mode == "codex",
    }
    print(json.dumps(report, indent=2), file=stdout)
    return 0


def run_settings(args: argparse.Namespace, stdout: TextIO) -> int:
    base_url = format_base_url(args.host, args.port)
    if args.output:
        write_settings(args.output, base_url, args.token, args.model)
        print(f"wrote {args.output}", file=stdout)
    else:
        print(json.dumps(build_settings(base_url, args.token, args.model), indent=2), file=stdout)
    return 0


def run_server(args: argparse.Namespace, env: Mapping[str, str], stdout: TextIO) -> int:
    values = dict(env)
    if args.auth_mode:
        values["CODEX_PROXY_AUTH_MODE"] = args.auth_mode
    if args.model:
        values["CODEX_PROXY_MODEL"] = args.model
    host = args.host or values.get("CODEX_PROXY_HOST", "127.0.0.1")
    port = args.port if args.port is not None else int(values.get("CODEX_PROXY_PORT", "4141"))
    server = create_server(host, port, values)
    bound_host, bound_port = server.server_address[:2]
    config = server.state.config
    print(
        f"codex-to-claude-code-proxy {__version__} listening on {format_base_url(str(bound_host), int(bound_port))}",
        file=stdout,
        flush=True,
    )
    print(f"auth={config.auth_mode} model={config.model}", file=stdout, flush=True)
    if config.auth_mode == "codex":
        print(
            "warning: Codex login mode is experimental and unsupported by public OpenAI API documentation", file=stdout
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def format_base_url(host: str, port: int) -> str:
    normalized = host
    if ":" in normalized and not normalized.startswith("["):
        normalized = f"[{normalized}]"
    return f"http://{normalized}:{port}"
