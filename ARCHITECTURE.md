# Telegram Chat Librarian architecture

The bot answers Russian-language questions using one configured Telegram group's
history. It can also search a separate collection of German laws and agency
guidance. The [runtime diagram](README.md#architecture) shows service connections.
Use this map to find the code behind each step.

## Repository map

| Area | Entry points and responsibilities |
| --- | --- |
| Telegram | [telegram_collect.py](telegram_collect.py) polls for updates, stores messages and starts background threads. [telegram_menu.py](telegram_menu.py) handles onboarding and participant controls. |
| Local masking | [local_redactor.py](local_redactor.py) runs [nym_small.py](nym_small.py). [redaction.py](redaction.py) combines model spans with [redaction_rules.py](redaction_rules.py) and renders masked and searchable text. |
| Local vectors | [telegram_embed_worker.py](telegram_embed_worker.py) indexes message passages. [minilm.py](minilm.py) defines passage splitting, encoding and index version. Both local model services use [model_socket.py](model_socket.py) for Unix socket requests. |
| Chat search | [semantic_search.py](semantic_search.py) combines keyword and vector results and retrieves related messages. [history_dates.py](history_dates.py) interprets Russian dates in Europe/Berlin. [chat_history_mcp.py](chat_history_mcp.py) exposes optional local history tools. |
| Terminology | [glossary/](glossary/) normalizes queries using `seed.psv` and group additions. `update.py` selects candidates, schedules updates and handles rollback. `proposals.py` requests and checks additions. |
| Public sources | [knowledge/](knowledge/) contains routing, the topic menu, retrieval and document sync. [official-sources.csv](official-sources.csv) is a catalogue. The code restricts which sources can be fetched. |
| Answers | [telegram_reply.py](telegram_reply.py) coordinates retrieval, SubQ calls and delivery. [dialogue.py](dialogue.py) tracks follow-ups. [reply_protocol.py](reply_protocol.py), [evidence.py](evidence.py) and [reply_format.py](reply_format.py) validate the response, check cited facts and render Telegram output. |
| Persistence | [settings.py](settings.py) reads configuration. [database.py](database.py) provides PostgreSQL access. [db/](db/) holds schema, fixtures, migrations and SQL checks. [withdrawals.py](withdrawals.py) records participant choices and reconciles stored data. |
| Operations | [scripts/](scripts/) contains export inspection, archive import and opt-in public-source evaluations. [tests/](tests/) contains regression tests. [CI](.github/workflows/ci.yml) runs checks on code, containers and the database. |

## From Telegram to an answer

### Ingestion and edits

1. The collector identifies mentions and replies to the bot before masking. For group storage it
   checks participant restrictions using a per-chat author key derived from
   `author.secret`. Telegram IDs used for links and reply chains stay local.
2. Nym Small and deterministic rules produce masked text for display to the
   answer model and text without markers for search. An edit hides the old
   version and invalidates its vectors before reprocessing.
3. PostgreSQL stores the resulting text and metadata. Empty or failed inputs
   retain metadata only. Recovery requires redelivery or authorized reimport
   because there is no raw-text retry queue.
4. The embedding thread processes eligible cleaned messages and synthetic
   fixtures asynchronously. It retries indexing after model failures. The
   MiniLM index identifier includes model and masking revisions so retrieval
   can exclude incompatible passages.

### Questions and follow-ups

1. The reply service resolves the question's subject. It can reuse six delivered
   exchanges for up to 30 minutes. Explicit group replies use the bot message
   ID within the chat and topic, allowing multiple senders to continue a branch.
   Implicit follow-ups use the sender and thread. Masked context lives in memory
   and disappears on restart.
2. The glossary normalizes the local query before both search branches.
   PostgreSQL keyword matches take priority, and MiniLM adds similar passages.
   Hybrid search still returns keyword results if MiniLM is unavailable.
3. With `KNOWLEDGE_ENABLED=1`, an extra SubQ call routes the masked question.
   [routing.py](knowledge/routing.py) and [topics.py](knowledge/topics.py)
   constrain the choice to known topics. Python builds the German search
   phrase locally. Public retrieval excludes sources last checked over 31 days ago.
4. SubQ can use masked chat evidence and public excerpts. The bot checks
   references against the current search and compares explicit dates, times,
   schedules and prices with cited evidence. These checks cover specific
   formats and cannot establish the truth of every claim.
5. [conversation.py](conversation.py) handles ordinary group questions after
   unsuccessful searches and optional reasoning over supported facts. A separate
   SubQ call receives masked context without unrelated search hits. The local
   arithmetic tool accepts a limited set of decimal expressions. Generated
   conversation is escaped and rendered separately from cited evidence.
6. The bot resolves links locally and sends the reply. Only successful
   delivery advances the conversation. The [MCP interface](README.md#optional-mcp-server)
   exposes chat retrieval independently of Telegram answer generation.

## Models, data boundaries and costs

| Component | Input and purpose | Cost control |
| --- | --- | --- |
| Nym Small and v2 rules | Raw text for local masking | Local compute in a network-disabled service |
| MiniLM | Clean chat passages and local queries, 384 dimensions | Local compute in a separate network-disabled service |
| SubQ Savant | Masked questions, recent masked context and evidence for answers. Optional routing and glossary proposals use separate calls. Glossary proposals receive candidate words. | [subq_usage.py](subq_usage.py) reserves estimated USD before calls. Glossary updates also have a monthly cap. |
| Voyage 4 Large | Public passages and fixed German topic phrases, 1024 dimensions. The live chat path sends neither messages nor user questions to Voyage. | [embeddings.py](embeddings.py) and [embedding_usage.py](embedding_usage.py) enforce request and token limits. |
| Voyage 4 Lite | [seed_embeddings.py](seed_embeddings.py) embeds selected synthetic fixtures for the older vector path. | Uses the Voyage allowance. Live history search uses MiniLM. |

[budget_alerts.py](budget_alerts.py) handles warnings. [usage_report.py](usage_report.py)
reads local SQLite ledgers without provider requests. A zero allowance blocks
new requests. The rates in the accounting code are estimates for local budget
enforcement. Preserve the ledgers across deployments to retain spending history.

## PostgreSQL and persistent state

[01-schema.sql](db/01-schema.sql) initializes PostgreSQL 17 with pgvector.
[02-fixtures.sql](db/02-fixtures.sql) adds synthetic local data. Initialization
scripts run only on a fresh volume. Review [migrations](db/migrations/) in
numeric order for upgrades. The collector applies 04 and 06–09 at startup,
plus 05 when replies are enabled. Migration 06 rebuilds the full-text index
and can lock the table. Legacy rows remain hidden until reprocessed.

| Tables | Relationships and access paths |
| --- | --- |
| `sources`, `messages` | Each source owns messages keyed by `(chat_id, message_id)`. Date and reply indexes support filtering and thread traversal. A GIN index supports full-text search. |
| `message_embeddings`, `chat_passages` | Both reference the message key. Migration 03 concerns the older per-message vectors. Migration 07 adds MiniLM passages keyed by message, model and part. |
| `telegram_reply_updates` | Migration 05 tracks updates by bot and update ID to prevent duplicate handling. Migration 04 adds edit tracking to messages. |
| `glossary_versions`, `glossary_scans`, `glossary_runs` | Migration 08 tracks versions, scanned messages and group runs. A partial unique index allows one active version per group. |
| `public_laws`, `public_passages` | Migration 09 links passages to a public document code. Passage terms have their own GIN index. Public vectors stay separate from chat vectors. |
| `archive_jobs` | Migration 10 stores a resumable checkpoint per source in the archive database. |

The PostgreSQL volume and the bot's data directory serve different purposes.
The latter holds model files, usage ledgers, cached invites, withdrawal records
and the author secret. Protect the secret separately from database backups.
Replacing it breaks matching against earlier authors. See [participant privacy](README.md#participant-privacy)
for deletion limits and operational steps.

## Runtime and configuration

The [bot image](Dockerfile) runs Python 3.13 with `telegram_collect.py --reply --embeddings`.
The [model image](Dockerfile.redactor) serves the local models. Run one polling
collector per token. [settings.py](settings.py) gives explicit environment
values, including empty strings, precedence over the root `.env` file.

| Environment | Services and state |
| --- | --- |
| [Local Compose](compose.yaml) | `db`, `bot`, `redactor` and `minilm`. Uses `.env`, `.bot-data/` and a database initialized with fixtures. |
| [VPS Compose](compose.vps.yaml) | Uses `.env.vps`, `.vps-data/` and a separate database without fixtures. The `live` profile starts the bot and models. Both provider allowances default to zero. |
| [Archive Compose](compose.archive.yaml) | An internal network connects a dedicated database, withdrawal watcher and optional `import` worker built from [Dockerfile.archive](Dockerfile.archive). The worker reads a mounted export and selection, runs models locally and checkpoints batches. It shares the author key and withdrawal records with the corresponding bot installation. |

Use [.env.example](.env.example) for local names and the VPS Compose file for
the exact `VPS_*` mappings. Some names differ beyond the prefix.

- **Access** — `CHAT_BOT_DB_PASSWORD`, `TELEGRAM_COLLECTOR_TOKEN`,
  `TELEGRAM_TEST_CHAT_ID` and `TELEGRAM_ALLOW_TEST_GROUP_IN_PRIVATE` configure
  database access, polling, group scope and private-chat access.
- **Answers** — `SUBQ_API_KEY`, `SUBQ_REASONING_EFFORT` and `SUBQ_BUDGET_USD`
  control model access, reasoning effort and total spending.
- **Public retrieval** — `VOYAGE_API_KEY`, `VOYAGE_RPM` and `VOYAGE_TOKEN_LIMIT`
  govern embeddings. Run [knowledge.sync](knowledge/sync.py) explicitly before
  enabling `KNOWLEDGE_ENABLED`. Sync can incur charges and has no built-in timer.
- **Glossary** — `GLOSSARY_AUTO` enables the collector's scheduled thread.
  `GLOSSARY_MIN_USES`, `GLOSSARY_MIN_MESSAGES` and `GLOSSARY_MIN_AUTHORS` filter
  candidates. `GLOSSARY_BUDGET_USD` limits monthly spending within the total.
- **Archive** — [inspect_telegram_export.py](scripts/inspect_telegram_export.py)
  inspects the export, [import_archive.py](scripts/import_archive.py) validates
  the selection and [archive_worker.py](scripts/archive_worker.py) handles
  resumable imports. See [archive setup](README.md#local-archive-import) for
  `ARCHIVE_*` settings and authorization steps.

## Design choices

- **Keep chat search local.** Local models require pinned files and compute,
  but chat vectors can be built without sending the conversation to an
  embedding provider. The public index can use a different model and dimension.
- **Separate masking from indexing.** Masking failure prevents storage of
  uncleaned content. A vector service outage only reduces hybrid search coverage.
- **Resolve citations at delivery.** Temporary references let the model cite
  search results while the bot retains control of Telegram links and rejects
  references outside the current evidence.
- **Isolate bulk imports.** A separate database keeps partial batches out of
  live search. Shared withdrawal records let the archive respect participant
  choices while an import is running.

For verification, start with [local checks](CONTRIBUTING.md#local-checks) and
[db/check.sql](db/check.sql). The scripts `check_guidance.py` and
`check_law_dialogue.py` are opt-in integrations that can incur API charges.
