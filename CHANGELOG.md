# Changelog

Changes are grouped by release. Entries under Unreleased describe work since the initial repository setup.

## Unreleased

### Added

- Keep short-lived, per-user dialogue context for follow-ups. Check named discussions, dates, times and prices against retrieved evidence.

- Collect text, captions and edits from one Telegram group. Keep reply links and topic IDs.
- Combine Russian full-text search with Voyage embeddings and include related messages in results.
- Answer group mentions with source links. Allow private questions when explicitly enabled.
- Expose history search and message lookup through an optional MCP server.
- Track Voyage and SubQ usage locally and enforce spending limits.
- Add a separate VPS Compose configuration without synthetic chat fixtures.
- Run formatting, unit tests, container builds and database checks in GitHub Actions.

### Changed

- Redact Telegram messages and questions locally. Use temporary references for SubQ and resolve Telegram links in the bot.
- Combine local MiniLM passage vectors with keyword search in Telegram and MCP. Quarantine pre-migration history and failed edits.

- Share configuration across the bot and command-line tools. Explicit environment values take precedence over the local settings file.
- Load container, development and optional MCP dependencies from separate requirements files.

### Fixed

- Use `TELEGRAM_TEST_CHAT_ID` in the example environment file so new installations match the collector and Compose configuration.
