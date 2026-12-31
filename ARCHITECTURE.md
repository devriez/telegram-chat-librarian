# Telegram Chat Librarian architecture

The bot answers Russian-language questions using one configured Telegram group's
history. It can also search a separate collection of German laws and agency
guidance. The [runtime diagram](README.md#architecture) shows service connections.
Use this map to find the code behind each step.

The optional [archive preview](src/librarian/telegram/archive_preview.py)
binds one closed test destination to one signed archive at startup. The
collector replays archive withdrawals before polling. TelegramReplies checks
the owner and member count before answering and sending. UniversalAgent uses
the archive ID for search, related reads and citations, ignoring destination
quote IDs. Confirmed deletions and opt-outs also purge archive history using
a separate author digest. Ingestion and conversation keys remain local to the
destination. Private requests have no archive route.

The [collector](src/librarian/telegram/telegram_collect.py) reads local
startup markers in the existing data mount. A scoped D opt-in requires
existing privacy state. A reply pause skips answer and glossary workers
while retaining collection, embeddings and private withdrawal controls.
[Answer admission](src/librarian/answers/telegram_reply.py) never waits
for a generation slot in the poller. Four accepted jobs and one busy notice
share per-conversation ordering and withdrawal invalidation.

[Daily statistics](src/librarian/usage/daily.py) coalesces numeric counters
in a background writer to `daily.sqlite3`, keyed by UTC day and group or preview
mode. Sender counts use in-memory group digests and reset on day changes,
withdrawal or restart. Daily counters are independent of activity alerts.
Timed-out jobs can settle late against the original admission day.
See [group operations](README.md#group-operations) for recovery and limitations.

## Repository map

Application modules use the `src.librarian` package from the project root
(`/app` in containers). [Settings](src/librarian/settings.py) derive this root
from the module path. Glossary resources and the public catalogue live beside
their loaders. The [Docker allowlist](.dockerignore) limits build inputs.
Only [archive tools](scripts/archive/) enter the archive image from `scripts/`.
[Benchmarks](scripts/benchmarks/) keep generated reports in `artifacts/reports/`
outside Git and Docker. Runtime ledgers and checkpoints stay in `.bot-data/`.

| Area | Entry points and responsibilities |
| --- | --- |
| Telegram | [telegram_collect.py](src/librarian/telegram/telegram_collect.py) polls for updates, stores messages and starts background threads. [telegram_menu.py](src/librarian/telegram/telegram_menu.py) handles onboarding and participant controls. |
| Local masking | [local_redactor.py](src/librarian/privacy/local_redactor.py) runs [nym_small.py](src/librarian/privacy/nym_small.py). [redaction.py](src/librarian/privacy/redaction.py) combines model spans with [redaction_rules.py](src/librarian/privacy/redaction_rules.py) and renders masked and searchable text. |
| Local vectors | [telegram_embed_worker.py](src/librarian/embeddings/telegram_embed_worker.py) indexes message passages. [minilm.py](src/librarian/embeddings/minilm.py) defines passage splitting, encoding and index version. Both local model services use [model_socket.py](src/librarian/model_socket.py) for Unix socket requests. |
| Chat search | [semantic_search.py](src/librarian/retrieval/semantic_search.py) combines keyword and vector results and retrieves related messages. [history_dates.py](src/librarian/retrieval/history_dates.py) interprets Russian dates in Europe/Berlin. [chat_history_mcp.py](src/librarian/retrieval/chat_history_mcp.py) exposes optional local history tools. |
| Terminology | [glossary/](src/librarian/glossary/) normalizes queries using `seed.psv` and group additions. `update.py` selects candidates, schedules updates and handles rollback. `proposals.py` requests and checks additions. |
| Public sources | [knowledge/](src/librarian/knowledge/) contains routing, the topic menu, retrieval and document sync. [official-sources.csv](src/librarian/knowledge/official-sources.csv) is a catalogue. The code restricts which sources can be fetched. |
| Answers | [telegram_reply.py](src/librarian/answers/telegram_reply.py) coordinates retrieval, SubQ calls and delivery. [dialogue.py](src/librarian/dialogue/dialogue.py) tracks follow-ups. [reply_protocol.py](src/librarian/answers/reply_protocol.py), [evidence.py](src/librarian/answers/evidence.py) and [reply_format.py](src/librarian/answers/reply_format.py) validate the response, check cited facts and render Telegram output. |
| Persistence | [settings.py](src/librarian/settings.py) reads configuration. [database.py](src/librarian/storage/database.py) provides PostgreSQL access. [db/](db/) holds schema, fixtures, migrations and SQL checks. [withdrawals.py](src/librarian/privacy/withdrawals.py) records participant choices and reconciles stored data. |
| Operations | [scripts/](scripts/) contains export inspection, archive import and opt-in public-source evaluations. [tests/](tests/) contains regression tests. [CI](.github/workflows/ci.yml) runs checks on code, containers and the database. |

## Collector health

The [collector](src/librarian/telegram/telegram_collect.py) records monotonic
poll and storage times, write status and the oldest pending request in
`collector-health.json` in the data directory. No message content, IDs or
credentials enter this file. Generation and delivery futures are tracked
separately. A [VPS timer](scripts/deploy/chat-health.timer) checks Docker
and runs the [local probe](src/librarian/telegram/health.py) inside the bot.
The privileged probe saves only timestamped health flags under `/run`.
The [reporter](scripts/deploy/bot_health.py) runs as the paired operator
without Docker privileges and persists incident transitions under
`/var/lib/chat-health`. Alerts use the existing backup notifier.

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
   MiniLM index keeps its v2 compatibility identifier. Both v2 and v3
   cleaned rows with the pinned model are eligible. The encoder, text hashes
   and chunking are unchanged. Existing rows are not rewritten.

Masking revision v3 adds a second local prediction for a small vocabulary
in full-string translation questions, creative naming prompts, object lists and game labels. It
requires only name or surname predictions within the candidate word and
no sensitive prediction after lowercasing it. Original spelling is preserved.
Independent rule spans still apply. The model service and client check the
same revision and reject mismatches.

### Questions and follow-ups

1. The reply service resolves the question's subject. It can reuse six delivered
   exchanges for up to 30 minutes. Explicit group replies use the bot message
   ID within the chat and topic, allowing multiple senders to continue a branch.
   Implicit follow-ups use the sender and thread. Masked context lives in memory
   and disappears on restart.
2. [UniversalAgent](src/librarian/answers/universal_agent.py) uses one SubQ policy for group
   conversation and tool selection. The initial search requires an explicit
   topic selection when public retrieval is enabled. Covered topics trigger
   parallel retrieval from both stores by default. An empty list means no
   matching topic. Explicit source requests still require matching evidence.
   Mixed citations retain both types within the three-link display limit.
   Group prompts keep up to 1,200 characters per chat message and 2,400 per
   public document. Topic 40 prefers both the general self-employment criteria
   and the liberal professions provision of section 21. The public topic menu is scoped to
   official retrieval. A narrow check rejects common false business-only
   disclaimers. The model can still misinterpret an ambiguous request.
3. For chat search the glossary normalizes the query before PostgreSQL
   keyword lookup and MiniLM retrieval. Keywords still work during a local
   vector outage. With `KNOWLEDGE_ENABLED=1`, [topics.py](src/librarian/knowledge/topics.py)
   restricts public retrieval to known topics. Topics 74–79 cover six additional
   sections of SGB II, AO, EStG and UStG. Topics 80–82 prefer the corresponding
   DRV and TK guidance on employment status, side businesses and lower contributions. The [topic indexer](src/librarian/knowledge/index_topics.py)
   encodes fixed German phrases as queries during explicit sync. Search checks
   the model and exact phrase for every selected ID, ranks one to three topics
   independently and merges their results in round-robin order. Keep up to
   five distinct documents and two distinct passages per document. A missing
   vector fails the public leg without calling Voyage. Public retrieval excludes sources last checked over 31 days ago.
   A mixed request runs both searches concurrently.
4. SubQ can use masked chat evidence and public excerpts. The bot checks
   references against the current search and compares explicit dates, times,
   schedules and prices with cited evidence. These checks cover specific
   formats and cannot establish the truth of every claim.
5. [conversation.py](src/librarian/dialogue/conversation.py) validates plain text and identifies
   explicit history requests. B retains its separate conversation path for
   comparisons. Private requests use the base TelegramReplies policy, which denies group retrieval regardless of public source availability.
6. The bot resolves links locally and sends the reply. Only successful
   delivery advances the conversation. The [MCP interface](README.md#optional-mcp-server)
   exposes chat retrieval independently of Telegram answer generation.

### Group agent

For owner-only preview or a matching `live-d.chat` group, [D](src/librarian/retrieval/archive_d.py)
extends the hybrid SQL query in one snapshot. It combines MiniLM similarity
with inverse-frequency word prefix matches over eligible history. Up to three
anchors within 78% of the best score (ten within 62% for multiple accounts)
expand to Reply parents and children. For questions without children, D
compares unlinked same-topic responses within eight minutes against competing
questions. Inferred matches never create Reply metadata. Each search returns
at most 40 rows. A MiniLM outage retains the keyword path.
Before SubQ, the archive excerpt filter keeps explicit euro amounts and
real Reply labels while removing links, handles and long standalone numbers.
The filter applies to both search results and scoped reads. It cannot restore
information removed during ingestion. Other group modes retain C.

[UniversalAgent](src/librarian/answers/universal_agent.py) overrides group answers only. The collector
instantiates this subclass of TelegramReplies. It presents the same policy on
each step and lets SubQ select a chat lookup, a scoped read, an official topic
lookup or a final answer. It reuses the answer transport,
budget ledger, masked dialogue, temporary IDs and evidence checks. The search_both action
validates both arguments before starting concurrent retrieval through the
same helper as B. C allows two distinct chat searches, two scoped reads and
one public lookup. Two empty chat searches with no other evidence end the
loop early. A failed public lookup can leave a cited chat answer with a
notice about the missing source.

For the first chat lookup C uses the cleaned original question or its
masked follow-up with the resolved subject. SubQ chooses the second query
when the first results are empty or insufficient. A premature no_answer
or common wording indicating a missing detail prompts a retry within the
shared call budget. Reordered or punctuation-only duplicates do not count.
The two searches share a limit of 40 distinct sources, including Reply
parents and children, scoped reads and any public passages. Direct matches on retry can replace
related neighbors without reassigning temporary labels. Attempt numbers
and hit counts are logged without query or evidence text.

For experience requests SubQ sets experience=true and supplies an alternative
query in the first chat action. C runs both local queries in the same scope
and charges the public lookup at most once. Author-enabled local retrieval
includes the group-scoped author key. C maps it to a per-answer speaker
number only for experience requests. Missing keys remain unattributed.
The key never enters model context or rendered links. With two to six known
speakers and enough calls left, C can request one review of uncited speakers.
For larger sets the initial instructions request a selection across all
speakers. Irrelevant sources need not be cited.

After both experience lookups the model receives answer-only instructions
instead of the search policy. Experience items require distinct current
chat references. The agent masks each detail and checks recognized facts
against its source. The renderer merges identical facts, maps validated
IDs to local Telegram links or retrieved official URLs and places links on
literal phrases. It suppresses repeated URLs and links from the incoming
text or Telegram link entities. After source validation, group rendering removes generic uncited introductions
and redundant same-source details. Short examples stay visible together.
For long lists without a useful introduction, the first linked example becomes
the preview. Group folding uses visible text length.
Private replies stay unfolded and include at most ten details.

C records completed chat queries before emitting the standard history miss.
An early no_answer on an ordinary group turn triggers local retrieval. Resolved
follow-ups supply the masked subject. A small text guard catches common
Russian miss claims in direct replies but cannot recognize every paraphrase.
Common Russian masking notices trigger the same guard as literal PII markers.
A masked draft gets at most one rewrite within the existing call budget.
Only the original context, validated temporary IDs and a generic instruction
are available for the retry. The draft stays out of dialogue and retry inputs.
The replacement passes the same masking and citation checks. Another marker
or changed IDs produce a neutral notice without advancing memory.
The group path has a smaller output schema and differs in retrieval
and validation details. An A/B/C comparison measures complete implementations.

[The comparison runner](scripts/benchmarks/compare_agents.py) loads the three changed
runtime modules for A from Git revision 25b2781. It shares unchanged local
dependencies, loads B from the workspace and runs C separately. The runner
bypasses delivery, substitutes synthetic topic documents for public search,
and creates a temporary local history database. The live option sends masked
synthetic inputs to SubQ. It shares the normal test ledger and caps additional
estimated spend and outstanding reservations at USD 1 across restarts.
The --bc mode skips A and uses a separate question set and result directory.
It records retrieved chat IDs and joint search requests for paired analysis.
The --bc2 mode uses another independent result directory and new paired
questions. A per-instance wrapper records whether C attempted a rewrite
without retaining rejected drafts. The offline scorer flags visible markers
and standard history misses without retrieval.

## Models, data boundaries and costs

| Component | Input and purpose | Cost control |
| --- | --- | --- |
| Nym Small and v3 masking | Raw text for local masking | Local compute in a network-disabled service |
| MiniLM | Clean chat passages and local queries, 384 dimensions | Local compute in a separate network-disabled service |
| SubQ Savant | Masked questions, recent masked context and evidence for answers. The first group call routes or answers. Glossary proposals use separate calls. Glossary proposals receive candidate words. | [subq_usage.py](src/librarian/usage/subq_usage.py) reserves estimated USD before calls. Glossary updates also have a monthly cap. |
| Voyage 4 Large | Public passages and fixed German topic phrases, 1024 dimensions. Only explicit indexing uses Voyage for the public corpus. | [embeddings.py](src/librarian/embeddings/embeddings.py) and [embedding_usage.py](src/librarian/usage/embedding_usage.py) enforce request and token limits. |
| Voyage 4 Lite | [seed_embeddings.py](src/librarian/embeddings/seed_embeddings.py) embeds selected synthetic fixtures for the older vector path. | Uses the Voyage allowance. Live history search uses MiniLM. |

Voyage commands use an adjacent SQLite ledger lock file to serialize the
budget check, network call and recording of actual usage. SQLite transactions
remain short. New attempts start as zero-token `unreported` entries. Valid
usage changes them to `confirmed` even if vector validation fails. HTTP 429
sets a shared cooldown. Only confirmed and legacy charges count. A missing
response can understate usage and a final batch can exceed the remaining cap.

[Activity monitoring](src/librarian/usage/activity.py) activates when
`activity.sock` exists in the collector data directory at startup.
A successful update claim starts one ticket per question. Question-local
accounting includes late SubQ settlements. A background worker sends only
the sender ID and numeric window totals through the host's Unix socket.
The [host handler](scripts/deploy/activity_alert.py) validates the counters,
formats the warning and invokes the paired backup notifier used by Voyage.
Neither the destination nor the notifier token enters the collector.
Only an acknowledged send marks a threshold delivered.
The independent `activity.sqlite3` in the data directory stores rolling
24-hour statistics by group-scoped author digest and sent threshold flags.
Expiry runs on startup and new tickets. Privacy changes clear matching rows.
Only the private operator message includes the raw sender ID. No user quota
or new budget scope is introduced.

[budget_alerts.py](src/librarian/usage/budget_alerts.py) shares the Voyage
sum and thresholds with the [VPS monitor](scripts/deploy/voyage_alert.py).
After each request the worker touches a ledger-adjacent `.notify` file.
A systemd path unit watches it and unfinished `.pending` checks. The host
service claims the signal by renaming it before reading the ledger, so calls
during delivery can trigger another check. It reads SQLite read-only and the
numeric VPS allowance. It uses the paired host notifier and stores delivered
thresholds in `~/.local/state/chat-knowledge/voyage-alerts.json`.
[usage_report.py](src/librarian/usage/usage_report.py)
reads local SQLite ledgers without provider requests. A zero allowance blocks
new requests. The rates in the accounting code are estimates for local budget
enforcement. Preserve the ledgers across deployments to retain spending history.

## PostgreSQL and persistent state

[01-schema.sql](db/01-schema.sql) initializes PostgreSQL 17 with pgvector.
[02-fixtures.sql](db/fixtures/02-fixtures.sql) adds synthetic local data. Initialization
scripts run only on a fresh volume. Review [migrations](db/migrations/) in
numeric order for upgrades. The collector applies 04, 06–09 and 11 at startup,
plus 05 when replies are enabled. Migration 06 rebuilds the full-text index
and can lock the table. Legacy rows remain hidden until reprocessed.

| Tables | Relationships and access paths |
| --- | --- |
| `sources`, `messages` | Each source owns messages keyed by `(chat_id, message_id)`. Date and reply indexes support filtering and thread traversal. A GIN index supports full-text search. |
| `message_embeddings`, `chat_passages` | Both reference the message key. Migration 03 concerns the older per-message vectors. Migration 07 adds MiniLM passages keyed by message, model and part. |
| `telegram_reply_updates` | Migration 05 tracks updates by bot and update ID to prevent duplicate handling. Migration 04 adds edit tracking to messages. |
| `glossary_versions`, `glossary_scans`, `glossary_runs` | Migration 08 tracks versions, scanned messages and group runs. A partial unique index allows one active version per group. |
| `public_topic_vectors` | Migration 11 stores 1024-dimensional query vectors keyed by topic ID with exact phrase and model. Updates are transactional. The archive worker does not use this table. |
| `public_laws`, `public_passages` | Migration 09 links passages to a public document code. Passage terms have their own GIN index. Public vectors stay separate from chat vectors. |
| `archive_jobs` | Migration 10 stores a resumable checkpoint per source in the archive database. |

The PostgreSQL volume and the bot's data directory serve different purposes.
The latter holds model files, usage ledgers, cached invites, withdrawal records
and the author secret. Protect the secret separately from database backups.
Replacing it breaks matching against earlier authors. See [participant privacy](README.md#participant-privacy)
for deletion limits and operational steps.

## Runtime and configuration

The [bot image](docker/Dockerfile) runs Python 3.13 with `python -m src.librarian.telegram.telegram_collect --reply --embeddings`.
The [model image](docker/Dockerfile.redactor) serves the local models. Run one polling
collector per token. [settings.py](src/librarian/settings.py) gives explicit environment
values, including empty strings, precedence over the root `.env` file.

| Environment | Services and state |
| --- | --- |
| [Local Compose](compose.yaml) | `db`, `bot`, `redactor` and `minilm`. Uses `.env`, `.bot-data/` and a database initialized with fixtures. |
| [VPS Compose](compose.vps.yaml) | Uses `.env.vps`, `.vps-data/` and a separate database without fixtures. The `live` profile starts the bot and models. Both provider allowances default to zero. |
| [Archive Compose](compose.archive.yaml) | An internal network connects a dedicated database, withdrawal watcher and optional `import` worker built from [Dockerfile.archive](docker/Dockerfile.archive). The worker reads a mounted export and selection, runs models locally and checkpoints batches. It shares the author key and withdrawal records with the corresponding bot installation. |

Use [.env.example](.env.example) for local names and the VPS Compose file for
the exact `VPS_*` mappings. Some names differ beyond the prefix.

- **Access** — `CHAT_BOT_DB_PASSWORD`, `TELEGRAM_COLLECTOR_TOKEN`,
  `TELEGRAM_TEST_CHAT_ID` and `TELEGRAM_ALLOW_TEST_GROUP_IN_PRIVATE` configure
  database access, polling, group scope and private-chat access.
- **Answers** — `SUBQ_API_KEY`, `SUBQ_REASONING_EFFORT` and `SUBQ_BUDGET_USD`
  control model access, reasoning effort and total spending.
- **Public retrieval** — `VOYAGE_API_KEY`, `VOYAGE_RPM` and `VOYAGE_TOKEN_LIMIT`
  govern embeddings. Run [src.librarian.knowledge.sync](src/librarian/knowledge/sync.py) explicitly before
  enabling `KNOWLEDGE_ENABLED`. Sync can incur charges. The optional
  [VPS timer](scripts/deploy/chat-knowledge.timer) runs a separate Compose bot
  container weekly using the deployed configuration. A failed service triggers a
  fixed private alert via the host backup notifier. No document text is sent in alerts.
  The sync worker uses pypdf for the approved EKS guide only. It splits by page
  before chunking and sends public passages to Voyage under the existing budget.
  EÜR uses a fixed ELSTER URL template and one public document code per year.
  Both answer paths extract years locally from the resolved masked question.
  Retrieval restricts EÜR to those years or the latest fresh edition.
  The same timer starts [discovery](scripts/deploy/discovery.py) independently
  as the paired operator. It checks fixed listing URLs, stores seen URLs and
  pending titles in `~/.local/state/chat-knowledge/catalogues.json` and sends
  new links via the host notifier. It never fetches candidates or uses Voyage.
- **Glossary** — `GLOSSARY_AUTO` enables the collector's scheduled thread.
  `GLOSSARY_MIN_USES`, `GLOSSARY_MIN_MESSAGES` and `GLOSSARY_MIN_AUTHORS` filter
  candidates. `GLOSSARY_BUDGET_USD` limits monthly spending within the total.
- **Archive** — [inspect_telegram_export.py](scripts/archive/inspect_telegram_export.py)
  inspects the export, [import_archive.py](scripts/archive/import_archive.py) validates
  the selection and [archive_worker.py](scripts/archive/archive_worker.py) handles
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
[db/checks/check.sql](db/checks/check.sql). The scripts `check_guidance.py` and
`check_law_dialogue.py` are opt-in integrations that can incur API charges.
