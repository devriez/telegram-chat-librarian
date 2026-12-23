# Security policy

## Report a vulnerability

If GitHub shows **Report a vulnerability** on the repository's [Security page](https://github.com/devriez/telegram-chat-librarian/security), use it to contact the maintainers privately.

If that option is unavailable and you have no private contact, open an issue asking only for a private reporting channel. Keep technical details, affected group names and reproduction steps out of public issues, discussions and pull requests.

In a private report, include the affected commit or release, the deployment mode, the expected behavior and the impact. Provide a minimal example using invented messages and identifiers. Never send live credentials, invite links, chat exports or unredacted logs.

## What to report

- Search results or message links that cross group boundaries.
- Private replies that expose information outside the configured access policy.
- Credentials or private message content appearing in logs or build artifacts.
- Requests that bypass the configured spending limits.

## If a secret was exposed

Revoke or rotate the affected credential with its provider. Update the deployment settings and restart the affected service. Removing a secret from the latest commit leaves earlier copies in Git history.
