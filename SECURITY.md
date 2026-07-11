# Security Policy

## Supported versions

Security fixes are provided for the latest release on the `main` branch.

| Version | Supported |
| --- | --- |
| Latest release | Yes |
| Older releases | No |

## Reporting a vulnerability

Use [GitHub private vulnerability reporting](https://github.com/shashwatgokhe/codex-to-claude-code-proxy/security/advisories/new) for vulnerabilities that could expose credentials, bypass local authentication, permit unintended remote access, or leak request content.

Do not open a public issue for an undisclosed vulnerability. Do not include real API keys, access tokens, auth files, refresh tokens, account identifiers, or unredacted request captures in any report.

Include a concise impact statement, affected version or commit, reproducible steps using synthetic credentials, and a proposed mitigation when available. You should receive an acknowledgement within seven days.

## Deployment boundary

This project is a local-only, single-user development tool. Running it on a non-loopback interface, shared machine, remote server, or public network is outside the supported security model.

The experimental Codex-login adapter consumes personal login state that public OpenAI documentation does not expose as a general-purpose third-party API credential. Treat that state as highly sensitive and review current OpenAI terms before using the adapter.
