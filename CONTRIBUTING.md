# Contributing

Thank you for helping improve Codex to Claude Code Proxy. Small, focused changes with protocol evidence and tests are the easiest to review.

## Before opening a change

1. Search existing issues and pull requests.
2. Open an issue before proposing a new provider, dependency, or major protocol expansion.
3. Never attach credentials, populated auth files, access tokens, API keys, or unredacted traffic captures.
4. Keep the supported OpenAI API path separate from experimental Codex-login behavior.

## Local setup

```bash
git clone https://github.com/shashwatgokhe/codex-to-claude-code-proxy.git
cd codex-to-claude-code-proxy
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e ".[dev]"
```

## Development rules

- Add or update a test before changing proxy behavior.
- Keep runtime dependencies at zero unless an issue establishes a compelling need.
- Preserve translation boundaries between server, translator, authentication, and upstream transport code.
- Add exact redacted fixtures for each new request or response shape.
- Keep personal-login behavior local-only and opt-in.
- Do not add code comments. Prefer clear names and small functions.

## Quality gate

```bash
make check
```

This command checks formatting, linting, branch coverage, build output, and package metadata.

## Fixtures

Fixtures belong in `tests/fixtures`. Replace credentials, account identifiers, user identifiers, local paths, request identifiers, and private content with stable `redacted` values while preserving the protocol shape.

## Pull requests

- Use a descriptive title and explain the user-visible outcome.
- Link the issue or primary documentation that establishes the protocol behavior.
- Call out compatibility risks and experimental assumptions.
- Include the exact verification commands you ran.
- Keep unrelated formatting or refactoring out of behavior changes.

By contributing, you agree that your contribution is licensed under the MIT License.
