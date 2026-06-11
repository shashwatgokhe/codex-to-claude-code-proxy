import argparse
import json
import os

from .server import create_server
from .settings import build_settings, write_settings


def main(argv=None):
    parser = argparse.ArgumentParser(prog="codex-to-cc-proxy")
    parser.add_argument("--host", default=os.environ.get("CODEX_PROXY_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("CODEX_PROXY_PORT", "4141")))
    parser.add_argument("--print-settings", action="store_true")
    parser.add_argument("--write-settings", default="")
    args = parser.parse_args(argv)
    base_url = f"http://{args.host}:{args.port}"
    token = os.environ.get("CODEX_PROXY_AUTH_TOKEN", "local-codex-proxy")
    model = os.environ.get("CODEX_PROXY_MODEL", "gpt-5.5")
    if args.print_settings:
        print(json.dumps(build_settings(base_url, token, model), indent=2))
        return 0
    if args.write_settings:
        write_settings(args.write_settings, base_url, token, model)
        return 0
    server = create_server(args.host, args.port)
    print(f"codex-to-cc-proxy listening on {base_url}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
