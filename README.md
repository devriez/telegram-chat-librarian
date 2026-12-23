# Telegram Chat Librarian

[![CI](https://github.com/devriez/telegram-chat-librarian/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/devriez/telegram-chat-librarian/actions/workflows/ci.yml)
![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB)
![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17-4169E1)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED)

Ask a question in Russian and get an answer grounded in one Telegram group's message history. The bot searches by keyword and meaning, follows reply threads and links back to supporting messages when Telegram links are available.

**Example from the synthetic chat**

> **Question** — Где взять проектор на пятницу?
>
> **Answer** — В библиотеке. Понадобится читательский билет.
>
> **Source** — [Message 2 in the sample data](db/02-fixtures.sql#L15)

[Try a local search](#try-search-without-a-telegram-bot) · [Run the bot](#run-the-bot) · [Architecture](#architecture) · [Development](#development)

## Try search without a Telegram bot

You need Docker with Compose. Run these commands from the repository root. On a fresh checkout, create a local settings file and set a unique `CHAT_BOT_DB_PASSWORD`. Keep any existing `.env` file.

```sh
cp -n .env.example .env
chmod 600 .env
```

After setting the password, start only PostgreSQL and search the synthetic group. This example needs no API keys.

```sh
docker compose up -d --wait db
docker compose exec -T db psql -U chat_bot -d chat_bot <<'SQL'
SELECT message_id, body
FROM search_messages(-1002000000001, 'проектор');
SQL
```

On a fresh local volume, the results include messages 1 and 2 about borrowing a projector. Docker runs `db/01-schema.sql` and `db/02-fixtures.sql` only when initializing the volume. For an existing database, review the migrations in `db/migrations/` before upgrading.

## Run the bot

1. Add your Telegram bot to the group and make sure it receives ordinary group messages. Stop any other poller for the token and remove any active webhook.
2. Fill in the remaining credentials and group ID in `.env`. Review the spending limits before starting.
3. Start the services and watch the collector log.

```sh
docker compose config --quiet
docker compose up -d --build
docker compose logs -f bot
```

Wait for the collector to report the intended group ID. Post a fact in the group, then mention the bot in a second message and ask about it. Use `docker compose stop bot` to pause collection and replies.

### Local settings

| Variable | Purpose | Default |
| --- | --- | --- |
| `CHAT_BOT_DB_PASSWORD` | PostgreSQL password for the local volume | Required |
| `TELEGRAM_TEST_CHAT_ID` | Negative numeric ID of the group to collect and search | Required |
| `TELEGRAM_COLLECTOR_TOKEN` | Telegram bot token for polling and delivery | Required |
| `TELEGRAM_ALLOW_TEST_GROUP_IN_PRIVATE` | Allow direct questions about group history | `0` |
| `VOYAGE_API_KEY` | Voyage document and query embeddings | Required for vector search |
| `VOYAGE_RPM` | Shared Voyage requests per minute | `3` |
| `VOYAGE_TOKEN_LIMIT` | Cumulative local token allowance | `10000000` |
| `SUBQ_API_KEY` | SubQ answer generation | Required for replies |
| `SUBQ_REASONING_EFFORT` | One of `low`, `high`, `max` | `low` |
| `SUBQ_BUDGET_USD` | Cumulative local spending allowance in USD | `13` |

**Private access is off by default.** When enabled, anyone who can message the bot can ask about the group. The bot does not verify group membership. For a non-public group, the bot can create a join-request link if it has invite permissions.

Message text and queries can be sent to Voyage. SubQ receives questions and retrieved context. Use a group whose members agree to this processing. Protect database backups, logs, credentials and the local data directory.

### Storage and usage

The PostgreSQL volume holds messages and vectors. The `.bot-data/` directory holds SQLite usage counters and cached invite links. Keep both when moving the bot. Deleting the counters loses the local spending history. A zero allowance blocks new requests to that provider.

Once both ledgers exist, inspect local usage without calling either API.

```sh
docker compose exec bot python usage_report.py
```

## Architecture

```mermaid
flowchart TD
    Group["Telegram group"] -->|Messages and edits| Collector["Collector"]
    Collector -->|Text and captions| DB[("PostgreSQL + pgvector")]
    DB -->|New or changed text| Worker["Embedding worker"]
    Worker -->|Documents| Voyage["Voyage"]
    Voyage -->|Embeddings| Worker
    Worker -->|Store vectors| DB
    Group -->|Mention| Agent["Answer service"]
    MCP["MCP client"] -->|Search or read| Search["History search"]
    Agent -->|Question| Search
    Search -->|Query| Voyage
    Search <-->|Keywords and vectors| DB
    Search -->|Evidence| Agent
    Agent <-->|Question, evidence and draft| Model["SubQ"]
    Agent -->|Validate citations and format| Group
```

The collector saves incoming text, captions and edits. It does not backfill older messages or track deletions. The worker embeds changed messages in the background. Search ignores stale vectors and can fall back to Russian full-text search when Voyage is unavailable.

The answer service verifies cited message IDs against retrieved results before rendering links. A valid link confirms that a message was retrieved. Check the original message to verify the model's interpretation.

## Development

Use Python 3.13 or newer with time zone data. The default tests run offline. The optional live SubQ test requires `RUN_SUBQ_TEST=1` and a key in the process environment and can incur charges.

```sh
python3 -m unittest discover -s tests
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

The host utilities use the local Compose database through `docker compose exec`. For a hybrid search of the synthetic messages, configure Voyage first. Both commands below can consume tokens.

```sh
python3 seed_embeddings.py
python3 semantic_search.py -1002000000001 'проектор' --hybrid
```

### Optional MCP server

Install the MCP package in the development environment. Configure your MCP client to launch the following command over stdio with absolute paths to the interpreter and script.

```sh
.venv/bin/python -m pip install -r requirements-mcp.txt
.venv/bin/python chat_history_mcp.py
```

The server exposes `search` and `get_message` for `TELEGRAM_TEST_CHAT_ID`. Search accepts an inclusive `since` and exclusive `until` as ISO 8601 timestamps with time zones. Give access only to clients trusted to read group history.

### Code map

| Files | Responsibility |
| --- | --- |
| `settings.py`, `database.py` | Environment and file settings, database access |
| `telegram_collect.py`, `telegram_embed_worker.py` | Polling, edit handling and background indexing |
| `semantic_search.py`, `embeddings.py`, `history_dates.py` | Retrieval, Voyage requests and Russian date parsing in Europe/Berlin |
| `telegram_reply.py`, `reply_protocol.py`, `reply_format.py` | Answer workflow, model output validation and Telegram rendering |
| `embedding_usage.py`, `subq_usage.py`, `budget_alerts.py` | Spending limits, reservations and warnings |

## VPS deployment

`compose.vps.yaml` uses a separate database without fixtures, a separate `.env.vps` file and `.vps-data/`. Set `VPS_DB_PASSWORD` and use the VPS variable names listed in the Compose file. Both spending limits default to zero. The bot runs only under the `live` profile.

```sh
docker compose --env-file .env.vps -f compose.vps.yaml --profile live config --quiet
```

## Project resources

Read the [changelog](CHANGELOG.md) for recent changes and the [contribution guide](CONTRIBUTING.md) for local checks. Follow the [security policy](SECURITY.md) to report sensitive issues privately.
