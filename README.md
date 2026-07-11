<p align="center">
  <img src="assets/banner.svg" alt="Codex to Claude Code Proxy" width="100%">
</p>

<p align="center">
  <strong>Use Claude Code as the harness for OpenAI Responses models through a small, local, inspectable gateway.</strong>
</p>

<p align="center">
  <a href="https://github.com/shashwatgokhe/codex-to-claude-code-proxy/actions/workflows/ci.yml"><img src="https://github.com/shashwatgokhe/codex-to-claude-code-proxy/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-22C55E.svg" alt="MIT License"></a>
  <a href="https://github.com/astral-sh/ruff"><img src="https://img.shields.io/badge/Code_style-Ruff-D7FF64?logo=ruff&logoColor=261230" alt="Code style: Ruff"></a>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#experimental-codex-login-mode">Experimental mode</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#security">Security</a>
</p>

Claude Code speaks the Anthropic Messages protocol. Codex to Claude Code Proxy translates that local traffic into OpenAI Responses requests, then converts text, images, function calls, tool results, errors, and streaming events back into the shapes Claude Code expects.

The runtime uses only the Python standard library. It has no database, no dashboard, no traffic capture, and no multi-user deployment assumptions.

> [!IMPORTANT]
> OpenAI API-key mode is the supported default. Reusing a local Codex ChatGPT login is an opt-in research path because current public OpenAI documentation does not establish third-party use of that login as a general-purpose API entitlement.

## Why this project

- Keep Claude Code's interface, tools, skills, and project workflow.
- Route model turns to an OpenAI Responses-compatible upstream.
- Keep protocol translation explicit and easy to audit.
- Stream output as it arrives instead of buffering the full response.
- Stay local by default, with no credential or request-body logging.
- Test every supported wire shape against redacted fixtures.

## Status

This project is alpha software. The supported path uses an OpenAI API key and the documented Responses API. The Codex-login adapter mirrors observed Codex CLI behavior and can stop working without notice.

| Upstream mode | Status | Credential | Default endpoint |
| --- | --- | --- | --- |
| OpenAI API | Supported default | `OPENAI_API_KEY` | `https://api.openai.com/v1/responses` |
| Codex ChatGPT login | Experimental | Local Codex login or explicit access token | `https://chatgpt.com/backend-api/codex/responses` |

## Quick start

### 1. Install

```bash
git clone https://github.com/shashwatgokhe/codex-to-claude-code-proxy.git
cd codex-to-claude-code-proxy
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e .
```

### 2. Start the supported API-key path

```bash
export OPENAI_API_KEY="your-openai-api-key"
codex-to-claude-code-proxy doctor
codex-to-claude-code-proxy serve
```

The proxy listens on `127.0.0.1:4141` and uses `gpt-5.6` by default. Set `CODEX_PROXY_MODEL` to another Responses-compatible model available to your API project.

### 3. Point Claude Code at the proxy

In a second terminal, generate local project settings and start Claude Code:

```bash
codex-to-claude-code-proxy settings --output .claude/settings.local.json
claude
```

The generated local settings file is ignored by Git. You can also copy [`examples/claude-settings.json`](examples/claude-settings.json) into your own Claude Code project.

### 4. Verify the HTTP route directly

```bash
proxy_token=local-codex-proxy
curl --fail-with-body \
  http://127.0.0.1:4141/v1/messages \
  -H "x-api-key: ${proxy_token}" \
  -H 'Content-Type: application/json' \
  --data @examples/message.json
```

## How it works

```mermaid
flowchart LR
    CC[Claude Code] -->|Anthropic Messages + SSE| GW[Local protocol gateway]
    GW -->|Translate request| TR[Responses adapter]
    TR -->|Supported default| API[OpenAI API]
    TR -.->|Experimental opt-in| CX[Codex ChatGPT backend]
    API -->|Responses events| TR
    CX -.->|Responses events| TR
    TR -->|Anthropic content blocks| GW
    GW -->|JSON or SSE| CC
```

The boundary is intentionally narrow:

1. `server.py` owns HTTP routing, local authentication, request limits, and Anthropic error envelopes.
2. `translator.py` converts Anthropic request blocks and OpenAI response events.
3. `auth.py` loads either documented OpenAI API credentials or the experimental local Codex credential shape.
4. `upstream.py` is the only component that sends upstream HTTP requests.

## Compatibility

| Capability | Support |
| --- | --- |
| Text messages | Yes |
| Base64 and URL image inputs | Yes |
| Function tool definitions | Yes |
| Assistant tool calls and user tool results | Yes |
| Non-streaming Messages responses | Yes |
| Incremental Anthropic SSE | Yes |
| Reasoning effort from Claude Code `output_config` | Yes |
| Message token counting | Approximate local estimate |
| PDF/document blocks | Not yet |
| Anthropic hosted server tools and citations | Not yet |
| Codex OAuth login or token refresh | No |
| Remote or multi-user deployment | Out of scope |

### Endpoints

| Method | Route | Purpose |
| --- | --- | --- |
| `POST` | `/v1/messages` | Main Messages-compatible turn endpoint |
| `POST` | `/v1/messages?beta=true` | Same endpoint with Claude Code's query shape |
| `POST` | `/v1/messages/count_tokens` | Local approximate token count |
| `GET` | `/v1/models` | Configured model metadata |
| `GET` | `/healthz` | Minimal unauthenticated liveness check |

## Experimental Codex login mode

First authenticate the official Codex CLI:

```bash
codex login
codex login status
```

Then opt into the experimental adapter:

```bash
export CODEX_PROXY_AUTH_MODE=codex
codex-to-claude-code-proxy doctor
codex-to-claude-code-proxy serve
```

This mode reads the current access token and account identifier from `${CODEX_HOME:-~/.codex}/auth.json` on each request. It rejects a credential file that is readable by group or other users, never reads the refresh token, never copies the file, and never logs credential values.

What this mode does not promise:

- A ChatGPT subscription is not an OpenAI API subscription; the two products have separate billing.
- Public OpenAI documentation lists official Codex clients but does not document this proxy pattern.
- The ChatGPT backend route, credential schema, headers, and allowed models are internal implementation details.
- The proxy does not refresh tokens. Run `codex login` again when the local access token expires.
- OpenAI terms and account policies still apply. Evaluate them for your own use case.

## Configuration

Environment variables take precedence over built-in defaults.

| Variable | Default | Purpose |
| --- | --- | --- |
| `CODEX_PROXY_AUTH_MODE` | `openai` | Select `openai` or experimental `codex` credentials |
| `OPENAI_API_KEY` | None | Required credential for the supported OpenAI path |
| `OPENAI_ORG_ID` | None | Optional OpenAI organization header |
| `OPENAI_PROJECT_ID` | None | Optional OpenAI project header |
| `CODEX_PROXY_MODEL` | `gpt-5.6` | Upstream model and Claude Code model alias |
| `CODEX_PROXY_UPSTREAM_BASE_URL` | Mode-specific | Override the upstream base URL for testing or compatible gateways |
| `CODEX_PROXY_AUTH_TOKEN` | `local-codex-proxy` | Shared token required on local proxy requests |
| `CODEX_PROXY_HOST` | `127.0.0.1` | Bind host |
| `CODEX_PROXY_PORT` | `4141` | Bind port |
| `CODEX_PROXY_TIMEOUT_SECONDS` | `300` | Upstream request timeout |
| `CODEX_PROXY_MAX_REQUEST_BYTES` | `33554432` | Maximum request body size |
| `CODEX_PROXY_ALLOW_REMOTE` | `0` | Explicitly allow a non-loopback bind |
| `CODEX_PROXY_ALLOW_UNAUTHENTICATED` | `0` | Explicitly allow an empty local proxy token |
| `CODEX_PROXY_ACCESS_TOKEN` | None | Experimental explicit Codex access-token override |
| `CODEX_PROXY_CHATGPT_ACCOUNT_ID` | None | Experimental explicit ChatGPT account override |
| `CODEX_HOME` | `~/.codex` | Experimental Codex state directory |
| `CODEX_AUTH_FILE` | `${CODEX_HOME}/auth.json` | Experimental explicit Codex auth file |

Copy [`.env.example`](.env.example) as a starting point for a shell environment loader. Do not add a populated environment file to source control.

## Security

The proxy is designed for a single trusted user on one machine.

- Non-loopback binds fail unless `CODEX_PROXY_ALLOW_REMOTE=1` is set.
- All API routes except `/healthz` require a local proxy token by default.
- Authentication comparison is constant-time.
- Requests larger than 32 MB are rejected before parsing.
- Upstream credentials replace caller authorization headers.
- Credential headers are excluded from object representations.
- Request bodies, response bodies, and headers are never logged.
- Codex auth files must use owner-only permissions on POSIX systems.

The default proxy token is a local routing guard, not a production security boundary. Do not expose this service to a LAN, the public internet, a shared host, or an untrusted container network. See [`SECURITY.md`](SECURITY.md) for reporting guidance.

## Development

The runtime intentionally has no third-party dependencies. Development tools are isolated in the `dev` extra.

```bash
python3 -m pip install -e ".[dev]"
make check
```

The quality gate runs Ruff formatting and linting, the full unit suite with branch coverage, package builds, and distribution metadata validation. Redacted protocol fixtures live in `tests/fixtures` and are consumed directly by translation tests.

See [`CONTRIBUTING.md`](CONTRIBUTING.md), [`CHANGELOG.md`](CHANGELOG.md), and the [open issues](https://github.com/shashwatgokhe/codex-to-claude-code-proxy/issues) before proposing a behavior change.

## Source notes

The supported and experimental boundaries are based on current primary documentation and locally observed Codex CLI behavior:

- [OpenAI Codex authentication](https://learn.chatgpt.com/docs/auth)
- [Using Codex with a ChatGPT plan](https://help.openai.com/en/articles/11369540-using-codex-with-chatgpt)
- [ChatGPT and API billing are separate](https://help.openai.com/en/articles/8156019)
- [OpenAI Responses API](https://developers.openai.com/api/docs/guides/migrate-to-responses)
- [Anthropic Claude Code gateway configuration](https://docs.anthropic.com/en/docs/claude-code/llm-gateway)
- [Anthropic Claude Code environment variables](https://code.claude.com/docs/en/env-vars)
- [Anthropic Messages API](https://platform.claude.com/docs/en/api/messages)
- [Anthropic streaming Messages](https://platform.claude.com/docs/en/build-with-claude/streaming)

## Acknowledgements

The project takes presentation and product-shape inspiration from [raine/claude-code-proxy](https://github.com/raine/claude-code-proxy), especially its provider clarity, local-first posture, and practical Claude Code setup.

Codex, OpenAI, Claude, Claude Code, and Anthropic are trademarks of their respective owners. This independent project is not affiliated with or endorsed by OpenAI or Anthropic.

## License

[MIT](LICENSE) © 2026 Shashwat Gokhe
