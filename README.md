# Telegram Chat Librarian

[![CI](https://github.com/devriez/telegram-chat-librarian/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/devriez/telegram-chat-librarian/actions/workflows/ci.yml)
![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB)
![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17-4169E1)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED)

Ask a question in Russian and get an answer grounded in one Telegram group's message history. The Telegram bot searches by keyword and meaning, follows reply threads and links back to supporting messages when Telegram links are available.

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

1. Prepare the [pinned model files](#offline-redaction-tests) first. Add your Telegram bot to a synthetic test group and make sure it receives ordinary group messages. Stop any other poller for the token and remove any active webhook.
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
| `VOYAGE_API_KEY` | Voyage document and query embeddings | Legacy synthetic CLI only |
| `VOYAGE_RPM` | Shared Voyage requests per minute | `3` |
| `VOYAGE_TOKEN_LIMIT` | Cumulative local token allowance | `10000000` |
| `SUBQ_API_KEY` | SubQ answer generation | Required for replies |
| `SUBQ_REASONING_EFFORT` | One of `low`, `high`, `max` | `low` |
| `SUBQ_BUDGET_USD` | Cumulative local spending allowance in USD | `13` |

**Private access is off by default.** When enabled, anyone who can message the bot can ask about the group. The bot does not verify group membership. For a non-public group, the bot can create a join-request link if it has invite permissions.

Telegram and MCP use PostgreSQL keyword retrieval and local MiniLM vectors. Only use the Voyage CLI tools with invented data. External SubQ receives masked questions and retrieved excerpts. Automatic masking can miss personal data. Use synthetic data only. Protect database backups, logs, credentials and the local data directory.

### Follow-up questions

The answer service keeps up to two successfully delivered exchanges per
Telegram chat, sender and message thread. Each expires after 15 minutes.
The in-process cache holds at most 512 conversations and resets on restart.
It stores masked questions and re-masked summaries, without tool transcripts
or rendered source links. Delivery failures do not advance the conversation.

Short Russian follow-ups can reuse the subject of the last exchange. For
a quoted title, the first follow-up search uses the title alone so other
query words do not suppress a direct keyword match. A
standalone question or a new quoted title starts a fresh topic. This is a
heuristic. Repeat the subject explicitly if a follow-up is ambiguous.
SubQ receives the recent masked exchanges for recognized follow-ups. The
agent searches again and only accepts citations from the current retrieval.

### Storage and usage

The PostgreSQL volume holds messages and vectors. The `.bot-data/` directory holds SQLite usage counters, cached invite links and the generated 32-byte `author.secret`. Protect this key separately from the database. Losing it breaks author matching for earlier messages. Keep both when moving the bot. Deleting the counters loses the local spending history. A zero allowance blocks new requests to that provider.

Once both ledgers exist, inspect local usage without calling either API.

```sh
docker compose exec bot python usage_report.py
```

## Architecture

The collector routes bot mentions before masking. Compose runs local Nym Small
and v2 rules over a shared Unix socket in a container with networking disabled.
Telegram questions use marker-free text for local search and masked text for
SubQ. MiniLM runs in another network-disabled container. The embedding worker
indexes only authorized cleaned text or explicit synthetic fixtures. A model
outage leaves keyword search available and triggers background retries.

```mermaid
flowchart TD
    Group["Telegram"] -->|Messages, captions, edits and questions| Collector
    Collector <-->|Local socket| Redactor["Nym Small + v2 rules"]
    Collector -->|Masked text and search text| DB[("PostgreSQL")]
    Collector -->|Clean question| Agent["Answer service"]
    MCP["MCP client"] --> Search["History search"]
    Agent --> Search
    Search <-->|Local socket| MiniLM
    Worker["Index worker"] <-->|Local socket| MiniLM
    Worker <-->|Clean passages and vectors| DB
    Search <-->|Keywords, vector matches and replies| DB
    Search --> Agent
    Agent <-->|Masked evidence and temporary references| Model["SubQ"]
    Agent -->|Resolve links locally| Group
```

On upgrade, stop old collectors and Voyage workers before applying migrations
in order. The collector runs migrations 04, 06 and 07 at startup, plus 05 for
replies. Migration 06 rebuilds the full-text index and can lock the table.
Earlier rows remain in the database with status `legacy`, including existing
fixtures. They are hidden until separately reprocessed. Only fresh fixtures
are marked `fixture`. No historical backfill or deletion tracking runs.

New writes use a per-chat HMAC author key. Telegram IDs needed for links and
reply relationships stay local. An edit first hides the previous version and
invalidates its vectors. Empty or failed messages retain metadata only.
No original text is queued for retry. A failed message requires redelivery
or an authorized reimport. Do not mix older workers with this schema.

The answer service checks retrieved IDs before rendering links. For one
quoted title it limits evidence to matching messages and their reply chains.
It checks numeric dates, Russian month dates, explicit weekly schedules,
clock times and common currency
amounts against the cited messages for each claim. Date-filtered searches
can also cite the local posting date. Unsupported values trigger a correction
within the shared retry budget. These checks cannot prove semantic accuracy,
resolve every topic change or validate all ways of writing numbers.

## Development

Use Python 3.13 or newer with time zone data. The default tests run offline. The optional live SubQ test requires `RUN_SUBQ_TEST=1` and a key in the process environment and can incur charges.

```sh
python3 -m unittest discover -s tests
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

The host utilities use the local Compose database through `docker compose exec`.
After preparing both models below, index and search a fresh synthetic group.
These commands use no cloud API. Run the fixture check without another worker
processing the same group.

```sh
.venv/bin/python -c 'from telegram_embed_worker import process_batch
while process_batch(-1002000000001): pass'
.venv/bin/python semantic_search.py -1002000000001 'проектор' --hybrid
```

### Offline redaction tests

Compose and offline tests use the same local files. Install the optional CPU dependencies
and put the three original files from the
[pinned Nym Small revision](https://huggingface.co/Wismut/nym-pii-multilingual-small/tree/4348999cd3c2e20c49615e9af7c6bbb45b64cd85)
(`model.onnx`, `config.json`, `tokenizer.json`) in `.bot-data/nym-small/`.
From the [pinned MiniLM revision](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/tree/e8f8c211226b894fcb81acc59f3b34ba3efd5f42)
place `onnx/model.onnx` and `tokenizer.json` directly in `.bot-data/minilm/`.
Both loaders check SHA-256 before loading and never fetch missing files.
The host CLI and MCP need these same files and CPU dependencies.

MiniLM uses 128 tokens per window including special tokens and 24 tokens
of overlap. The worker stores one 384-dimensional normalized vector per
window in `chat_passages`. Rank a message by its best matching window across
all query windows. The hybrid threshold is 0.45 for semantic-only hits.
Never reuse the legacy Voyage embedding table as a MiniLM index.

```sh
.venv/bin/python -m pip install -r requirements-redaction.txt
NYM_TEST_DIR=.bot-data/nym-small MINILM_TEST_DIR=.bot-data/minilm RUN_SUBQ_TEST=0 .venv/bin/python -m unittest discover -s tests
```

Reuse one `NymSmall` instance per worker. Call `redact(text, model.detect)`
to get masked display text and marker-free search text. Skip empty search
text. On `RedactionError`, withhold the entire input and invalidate stale
copies. The current safety cap is 16,384 Unicode characters per input.
Longer documents require upstream segmentation. Each window of up to 510
tokens overlaps the previous window by 64 tokens. Run inference with network
access disabled. Redaction alone does not authorize external processing.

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
| `telegram_collect.py`, `telegram_embed_worker.py` | Polling, edit handling and local passage indexing |
| `semantic_search.py`, `embeddings.py`, `history_dates.py` | Retrieval, Voyage requests and Russian date parsing in Europe/Berlin |
| `telegram_reply.py`, `reply_protocol.py`, `reply_format.py` | Answer workflow, model output validation and Telegram rendering |
| `embedding_usage.py`, `subq_usage.py`, `budget_alerts.py` | Spending limits, reservations and warnings |

## VPS deployment

`compose.vps.yaml` uses a separate database without fixtures, a separate `.env.vps` file and `.vps-data/`. Set `VPS_DB_PASSWORD` and use the VPS variable names listed in the Compose file. Both spending limits default to zero. Put the pinned model files in `.vps-data/nym-small/` and `.vps-data/minilm/`. The bot and both models run only under the `live` profile.

```sh
docker compose --env-file .env.vps -f compose.vps.yaml --profile live config --quiet
```

## Project resources

Read the [changelog](CHANGELOG.md) for recent changes and the [contribution guide](CONTRIBUTING.md) for local checks. Follow the [security policy](SECURITY.md) to report sensitive issues privately.
