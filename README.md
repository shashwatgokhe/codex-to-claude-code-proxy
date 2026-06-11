# codex_to_cc_proxy

Local Anthropic-compatible proxy for using Claude Code as a harness while routing model calls to an OpenAI Responses-compatible upstream.

The default experimental path reads the local Codex CLI ChatGPT login from `~/.codex/auth.json` and sends Responses API requests to `https://chatgpt.com/backend-api/codex/responses`. This mirrors the Codex CLI source behavior, but it is not documented by OpenAI as a general-purpose API entitlement for arbitrary clients. Treat it as local-only research unless OpenAI documents this use case.

The stable path is API-key mode with `CODEX_PROXY_AUTH_MODE=openai` and `OPENAI_API_KEY`.

## Current Shape

- Claude Code-facing API: `/v1/messages`, `/v1/messages/count_tokens`, `/v1/models`
- Upstream API: OpenAI Responses-style `/responses`
- Auth modes: `codex` from local Codex login, or `openai` from `OPENAI_API_KEY`
- Dependencies: Python standard library only
- Tests: `python3 -m unittest discover -s tests -v`

## Use With Codex Login

First make sure Codex CLI is logged in:

```bash
codex login
```

Start the proxy:

```bash
python3 -m codex_to_cc_proxy --host 127.0.0.1 --port 4141
```

This repo already includes `.claude/settings.json` pointing Claude Code at the local proxy:

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:4141",
    "ANTHROPIC_AUTH_TOKEN": "local-codex-proxy",
    "ANTHROPIC_MODEL": "gpt-5.5",
    "ANTHROPIC_SMALL_FAST_MODEL": "gpt-5.5",
    "ANTHROPIC_SMALL_FAST_MODEL_AWS_REGION": "us-east-1",
    "API_TIMEOUT_MS": "3000000",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "DISABLE_TELEMETRY": "1",
    "DISABLE_ERROR_REPORTING": "1"
  }
}
```

Then run Claude Code from the repo root:

```bash
claude
```

## Use With OpenAI API Key

```bash
export CODEX_PROXY_AUTH_MODE=openai
export OPENAI_API_KEY=sk-...
python3 -m codex_to_cc_proxy --host 127.0.0.1 --port 4141
```

## Settings Generation

Regenerate the Claude Code settings file:

```bash
python3 -m codex_to_cc_proxy --write-settings .claude/settings.json
```

Print it instead:

```bash
python3 -m codex_to_cc_proxy --print-settings
```

## Environment Variables

`CODEX_PROXY_AUTH_MODE`: `codex` or `openai`, default `codex`.

`CODEX_PROXY_AUTH_TOKEN`: token Claude Code must send to this proxy, default `local-codex-proxy`.

`CODEX_PROXY_MODEL`: upstream model name exposed to Claude Code, default `gpt-5.5`.

`CODEX_PROXY_UPSTREAM_BASE_URL`: override upstream base URL for tests or custom routing.

`CODEX_PROXY_ACCESS_TOKEN`: explicit Codex ChatGPT access token override.

`CODEX_PROXY_CHATGPT_ACCOUNT_ID`: explicit `ChatGPT-Account-ID` header override.

`CODEX_HOME`: Codex home directory, default `~/.codex`.

`CODEX_AUTH_FILE`: explicit Codex auth JSON path.

## What Works Now

- Basic text turns
- Tool definitions from Claude Code to Responses function tools
- Assistant tool calls back to Anthropic `tool_use`
- Tool results from Anthropic `tool_result` to Responses `function_call_output`
- Non-streaming and streaming Claude Code responses
- Local proxy token check via `Authorization: Bearer` or `x-api-key`
- Live proxy-to-Codex-login smoke request returned a valid response in this workspace

## Known Limits

- Codex-login mode depends on local Codex internals and may break if OpenAI changes Codex auth or backend routes.
- Token refresh is not implemented in this proxy. Run `codex login` again if the stored ChatGPT access token expires.
- Streaming currently buffers the upstream Responses stream before returning Anthropic SSE.
- Token counting is approximate and intended only as a Claude Code compatibility shim.
- Full interactive Claude Code testing was not run here.

## Sources

- OpenAI Codex authentication: https://developers.openai.com/codex/auth/
- OpenAI Codex app server: https://developers.openai.com/codex/app-server/
- OpenAI Codex source: https://github.com/openai/codex
- Anthropic Claude Code settings: https://docs.anthropic.com/en/docs/claude-code/settings
- Anthropic Claude Code LLM gateway: https://docs.anthropic.com/en/docs/claude-code/llm-gateway
