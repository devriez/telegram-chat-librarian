# Changelog

Changes are grouped by release. Entries under Unreleased describe work since the initial repository setup.

## Unreleased

- Support group-scoped D and an emergency answer pause that keeps privacy controls available.
- Keep polling during answer overload and report daily group outcomes, latency and estimated spend locally.

- Lead group replies with the answer, keep short qualifications visible and omit repeated suggestions from the same source.

- Omit redaction notices from group replies while preserving source validation.

- Use local D ranking in the owner-only archive preview and preserve explicit euro amounts and reply context when filtering excerpts for SubQ.

- Link retrieved facts inline without author labels, merge repeated facts and fold only long group replies.

- Reject cut-off procedural summaries and flag common misapplications of general business criteria to liberal professions.

- Search group history and relevant official documents together by default and include the liberal professions provision in residence permit searches.

- Allow the owner of an isolated test group to preview one authorized archive with source links.

### Security

- Prevent private questions from reaching group history when official sources are disabled.

### Added

- Notify the paired VPS operator of persistent collector, polling, request, database and local model failures and recovery.

- Use the paired backup and Voyage bot for private activity alerts at 10 questions in 10 minutes or 30 and 100 in 24 hours per user, with SubQ tokens and estimated spend. No user quota applies.

- Check Voyage usage after each request without idle polling. Send private VPS Telegram alerts at 80%, 95% and 100% of the local Voyage limit. Count reported tokens without reserving the full context for each input.
- Add six federal law sections and three DRV and TK guides covering Jobcenter decisions, tax deadlines, investment deductions, EU distance sales and self-employment.
- Index EÜR 2026 and future validated annual guides. Select editions by year and send new official catalogue links privately for review.
- Add ELSTER EÜR 2025, Jobcenter EKS and TK income guidance, plus an optional weekly VPS refresh with private failure alerts.

- Add concurrent chat and topic retrieval, bounded retries and partial evidence handling to C. Compare B and C on 100 fresh paired cases without a calculator.

- Add a local single-policy agent experiment and a synthetic three-way comparison for offline evaluation.

- Route group questions to conversation, chat history, enabled official sources or both. Simple replies can finish in one SubQ call.

- Continue group conversations by replying to the bot. Keep six exchanges per branch for 30 minutes, link matching chat evidence and support conversational replies. The model handles everyday arithmetic directly.

- Add Telegram privacy controls and a private menu for participants.

- Preview Telegram exports and stage approved messages with a resumable offline MiniLM worker.

- Index seven agency pages and distinguish guidance from legislation in the Telegram answer loop.

- Add optional federal law retrieval with Voyage 4 Large, dialogue-aware routing, fixed public topics and verified source links.

- Normalize chat queries locally with variant G. Add optional budgeted SubQ glossary updates with per-group rollback.

- Keep short-lived, per-user dialogue context for follow-ups. Check named discussions, dates, times and prices against retrieved evidence.

- Collect text, captions and edits from one Telegram group. Keep reply links and topic IDs.
- Combine Russian full-text search with Voyage embeddings and include related messages in results.
- Answer group mentions with source links. Allow private questions when explicitly enabled.
- Expose history search and message lookup through an optional MCP server.
- Track Voyage and SubQ usage locally and enforce spending limits.
- Add a separate VPS Compose configuration without synthetic chat fixtures.
- Run formatting, unit tests, container builds and database checks in GitHub Actions.

### Changed

- Raise the shared group source limit from 20 to 40 across the original and reformulated searches, including Reply-linked messages.
- Give each group experience example its own message link and check supported facts independently. Keep the conclusion separate from the examples.

- Search twice for group experiences, reviews and recommendations. Compare accounts using temporary speaker numbers and cite the applicable messages. Encourage direct answers to follow-ups supported by the dialogue.

- Search group history with the full cleaned question first. Ask SubQ to rephrase once when results are empty or lack the requested fact.

- Precompute public topic vectors during sync. Telegram searches use PostgreSQL without a Voyage request and combine results for up to three topics.

- Run bot and utility modules from the project root with `python -m src.librarian.…`
  or `python -m scripts.…`. See the [code map](README.md#code-map) for the new
  locations. Install dependencies from `requirements/`. Agent scoring now writes
  local reports to `artifacts/reports/`. Rebuild images with the matching Compose files.

- Select C for group replies and explicitly allow conversation beyond the official catalog. Preserve the private answer policy.
- Recheck ambiguous common nouns locally in narrow contexts. Keep existing v2 history searchable.

- Redact Telegram messages and questions locally. Use temporary references for SubQ and resolve Telegram links in the bot.
- Combine local MiniLM passage vectors with keyword search in Telegram and MCP. Quarantine pre-migration history and failed edits.

- Share configuration across the bot and command-line tools. Explicit environment values take precedence over the local settings file.
- Load container, development and optional MCP dependencies from separate requirements files.

### Fixed

- Require retrieved evidence when a group member explicitly asks for a link to a law, including in translation questions.

- Require a completed search for C's standard history miss. Retry masked replies once within the existing budget without sending the rejected text back.

- Use `TELEGRAM_TEST_CHAT_ID` in the example environment file so new installations match the collector and Compose configuration.
