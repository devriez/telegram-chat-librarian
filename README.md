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
> **Source** — [Message 2 in the sample data](db/fixtures/02-fixtures.sql#L15)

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

On a fresh local volume, the results include messages 1 and 2 about borrowing a projector. Docker runs `db/01-schema.sql` and `db/fixtures/02-fixtures.sql` only when initializing the volume. For an existing database, review the migrations in `db/migrations/` before upgrading.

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

For a BuildKit error involving a non-ASCII checkout path, see the
[per-service build instructions](CONTRIBUTING.md#local-checks).

### Local settings

| Variable | Purpose | Default |
| --- | --- | --- |
| `CHAT_BOT_DB_PASSWORD` | PostgreSQL password for the local volume | Required |
| `TELEGRAM_TEST_CHAT_ID` | Negative numeric ID of the group to collect and search | Required |
| `TELEGRAM_COLLECTOR_TOKEN` | Telegram bot token for polling and delivery | Required |
| `TELEGRAM_ALLOW_TEST_GROUP_IN_PRIVATE` | Allow direct questions about official sources only | `0` |
| `KNOWLEDGE_ENABLED` | Route Telegram questions to chat, official sources or both | `0` |
| `VOYAGE_API_KEY` | Voyage 4 Large document and topic indexing | Required for new vectors during sync |
| `VOYAGE_RPM` | Shared Voyage requests per minute | `3` |
| `VOYAGE_TOKEN_LIMIT` | Cumulative local token allowance | `10000000` |
| `SUBQ_API_KEY` | SubQ answer generation | Required for replies |
| `SUBQ_REASONING_EFFORT` | One of `low`, `high`, `max` | `low` |
| `SUBQ_BUDGET_USD` | Cumulative local spending allowance in USD | `13` |

**Private access is off by default.** Private requests can search only public laws and official guidance. When knowledge routing is disabled, private questions cannot trigger retrieval or model calls. The bot does not verify group membership. For a non-public group, the bot can create a join-request link if it has invite permissions.

Telegram and MCP use PostgreSQL keyword retrieval and local MiniLM vectors. Only use the Voyage CLI tools with invented data. External SubQ receives masked questions and retrieved excerpts. Automatic masking can miss personal data. Use synthetic data only. Protect database backups, logs, credentials and the local data directory.

### Follow-up questions

In the configured group, mention the bot to start a conversation. Reply to
a bot message to continue without another mention. Anyone in the same topic
can reply to a particular bot answer and continue that branch. Mentioning the
bot in a reply to another participant uses the searchable local copy of that
message when available. The bot ignores raw Telegram quotes. Mentions and
direct replies to the bot are excluded from indexing.

The collector uses [UniversalAgent](src/librarian/answers/universal_agent.py) for groups. C is the default. See [group operations](#group-operations) for D.
Conversation is open to any topic. The catalog only limits public retrieval.
For factual group questions the bot searches chat and enabled public documents
in parallel when the topic is covered. The model can cite either or both based
on relevance. Explicit requests for a rule alone may use only official sources.
An empty topic list keeps out-of-catalogue searches in chat. The model can
explain terms and reason about the evidence. Claims about current rules and
participants' experiences must be sourced. Simple conversation can skip retrieval.
For recognized procedural questions, the bot requests complete steps within
280 characters. When a freelance question retrieves the liberal professions
provision of section 21, the prompt distinguishes it from general business
criteria. A wording check can request a rewrite of several common misleading
phrases. It cannot verify all legal conclusions. The model handles arithmetic
directly without an independent calculation check. It has no web access.
For a group history lookup, the first query uses the original locally cleaned
question, including the masked subject of a follow-up when available.
If the results are empty or do not answer the question, SubQ is asked to
retry once with a distinctive title or a short alternative phrase. Both
searches keep the same group and time boundaries. A direct retry match can
replace a related neighbor within the shared 40-source limit. Each search can return
up to ten direct matches and ten Reply-linked messages.

For group experiences, reviews and recommendations, SubQ flags the first
lookup and proposes an alternative phrase. The bot runs both searches even
if the first has results. Temporary speaker numbers help distinguish authors
and corrections. The answer should cite each relevant account. A follow-up
that only needs arithmetic on prior dialogue can skip retrieval.

Group replies stay fully visible through 280 characters. Longer replies
keep a direct answer and its key qualification visible above the details.
Short examples can stand alone. Longer lists with a generic introduction
lead with a cited example. Repeated recommendations from the same source
are omitted when the wording can be matched safely. Private replies show up to ten
details without folding. Retrieved links appear on facts without author
labels or a source list. Repeated links and links in the question are
omitted. Each experience example requires its own current group reference.
The bot verifies source IDs against current evidence and builds links locally.
Group replies omit comments about redactions and unnamed alternatives.
A masked answer can be rephrased once. All steps share the five-call SubQ
limit and 45-second deadline. Private answers keep their existing access
checks and source policy. B remains available for local comparisons.

Memory holds six delivered exchanges per branch, each expiring after 30
minutes. Up to 512 sender/thread and message keys share the in-process
cache. It stores masked questions and re-masked summaries. Restarting or
clearing the cache loses this context. A reply to an expired message starts
without prior dialogue. Without an explicit reply, short Russian follow-ups
can reuse the sender's previous subject in the same chat and thread.
Delivery failures do not advance the conversation.

### Optional German law and agency search

The index covers 92 federal law sections and fourteen initial guides from
ELSTER, BMF, Bundesagentur für Arbeit, Deutsche Rentenversicherung and TK. SubQ
receives the document type in each result. The public topic menu has 82 entries.
Apply migrations 09 and 11, rebuild the bot image and make sure the database is running.
Set a Voyage key, token allowance and RPM limit. Import explicitly with
`docker compose run --rm --no-deps -T bot python -m src.librarian.knowledge.sync`.
Use the appropriate Compose file and environment for the target installation.
The command makes paid API requests for new or changed passages and topic
phrases. For an existing document index, prepare only the 82 query vectors
with `docker compose run --rm --no-deps -T bot python -m src.librarian.knowledge.index_topics`.
Repeat after changes to the menu or encoder. Unchanged entries cost no tokens.
Collector startup only creates the table. It never calls Voyage to fill it. Review
unavailable sections and repeat the sync periodically. On the VPS the optional
[weekly timer](scripts/deploy/README.md#weekly-public-document-refresh) runs on Sundays
at 05:30 Europe/Berlin and reports failures privately. Local sync remains manual.
EÜR editions start with 2025 and 2026. Each sync also probes the fixed ELSTER
URL pattern through next year. Only validated guides are indexed. Explicit
four-digit years select the corresponding editions. Without a year the latest
active, recently checked edition is used. The VPS also monitors selected official
catalogues and sends new links privately for review without indexing them.
TK guidance describes that insurer's process. Only the approved Jobcenter EKS
PDF is parsed with pypdf, with page numbers in passage text.
Sections last checked more than 31 days ago are excluded.

After a successful import set `KNOWLEDGE_ENABLED=1` or `VPS_KNOWLEDGE_ENABLED=1`
and recreate the bot. This adds the topic menu to group routing and enables
public-only routing in private. Group routing works with public search off.
SubQ sees the masked question, recent dialogue and any eligible masked
parent excerpt in the group. Each selected topic uses its saved PostgreSQL vector.
Missing or outdated vectors make the official search unavailable for that turn.
No Voyage request is made when answering questions.
The answer call can see both public excerpts and masked chat evidence when
authorized. The optional MCP server continues to search local chat history.

### Storage and usage

The PostgreSQL volume holds messages and vectors. The `.bot-data/` directory holds SQLite usage counters, cached invite links and the generated 32-byte `author.secret`. Protect this key separately from the database. Losing it breaks author matching for earlier messages. Keep both when moving the bot. Deleting the counters loses the local spending history. A zero allowance blocks new requests to that provider.

Voyage requests sharing a ledger run one at a time. Each checks the remaining
allowance before sending. The counter uses reported token usage and historical
charges, including reconciliations. A missing usage value leaves an unreported
attempt with no charge. The provider may still have processed it. The last batch
can exceed the remaining allowance. Further calls stop at or above the cap.
Compare with the provider's activity for the same project and period if needed.
The [VPS monitor](scripts/deploy/README.md#voyage-budget-alerts) alerts the paired
Telegram recipient at 80%, 95% and 100% of this cumulative local allowance.
SubQ continues to reserve estimated costs independently.

[Activity alerts](scripts/deploy/README.md#activity-alerts) use the same
paired VPS bot and private chat as backups and Voyage. Install the host
socket before starting the collector. Without the socket at startup,
tracking stays off. No extra Telegram credential or recipient is needed.
Private answering can stay off. The participant's private `/privacy` menu
discloses activity reporting while enabled.

The bot combines accepted group and enabled private questions per user.
It excludes commands and duplicate updates. One question counts once even
with multiple model calls or an unsuccessful answer. Private alerts show
the sender's Telegram ID, count, known SubQ tokens and estimated USD cost.
Incomplete usage is flagged. Thresholds are 10 questions in 10 minutes,
30 and 100 in 24 hours. Each threshold alerts at most once per rolling
window after successful delivery. Failed sends can retry on the next
qualifying question. There is no user quota. Provider budgets still apply.

The local `activity.sqlite3` stores keyed author digests, timestamps, usage and
delivery flags. It contains no question text or raw user IDs. Expired entries
are removed on the next question or startup. Withdrawal clears the user's
records. Operator messages already delivered are outside this cleanup.

Once both ledgers exist, inspect local usage without calling either API.

```sh
docker compose exec bot python -m src.librarian.usage.usage_report
```

## Architecture

The collector routes mentions and replies to the bot before masking. Compose runs local Nym Small
with v3 masking over a shared Unix socket in a container with networking disabled.
For a narrow set of vocabulary questions, naming prompts, noun lists and game labels, v3
checks a possible name again with just that word lowercased. Other sensitive
labels and rule matches remain protected. The vocabulary is limited and
ambiguous words can still be misclassified. Stored v2 messages and vectors
remain searchable. Earlier redactions cannot be reversed from stored data.
Use matching bot and redactor builds for the socket revision check.
With the pinned models and a cached pgvector image, verify compatibility in
a disposable, network-disabled Docker database using
`RUN_MASK_FIXTURE=1 RUN_SUBQ_TEST=0 .venv/bin/python -m unittest discover -s tests -p test_minilm.py`
from the repository root.

Telegram questions use marker-free text for local search and masked text for
SubQ. MiniLM runs in another network-disabled container. The embedding worker
indexes only authorized cleaned text or explicit synthetic fixtures. A model
outage leaves keyword search available and triggers background retries.
The local glossary rewrites cleaned
chat searches before both retrieval branches. The seed works without
an API key. Group additions require migration 08.

The optional scheduled job starts with the collector when `GLOSSARY_AUTO=1`
(`VPS_GLOSSARY_AUTO=1` on the VPS). Leave it off until processing is authorized.
It checks daily for the first successful batch of each UTC month. The default
monthly cap is USD 0.10 within the global SubQ budget. Thresholds are in
[.env.example](.env.example). Inside the bot container, `python -m src.librarian.glossary.update`
forces a batch, including a possible paid call, even when scheduling is off.
Inspect version numbers using `SELECT chat_id, version, active, created_at FROM glossary_versions`.
Use `python -m src.librarian.glossary.update --rollback VERSION` for the configured group
or pass 0 for the seed. Rollback does not contact SubQ.

```mermaid
flowchart TD
    Group["Telegram"] -->|Messages, captions, edits and questions| Collector
    Collector <-->|Local socket| Redactor["Nym Small + v3 masking"]
    Collector -->|Masked text and search text| DB[("PostgreSQL")]
    Collector -->|Clean question| Agent["Answer service"]
    MCP["MCP client"] --> Search["History search"]
    Agent --> Search
    Agent -->|Validated topic numbers| Public["Federal law and guidance"]
    Sync[Official index sync] <-->|Fixed German phrases or public sections| Voyage["Voyage 4 Large"]
    Sync -->|Document and topic vectors| DB
    Public <-->|Separate public tables| DB
    Public -->|Evidence| Agent
    Search <-->|Local socket| MiniLM
    Worker["Index worker"] <-->|Local socket| MiniLM
    Worker <-->|Clean passages and vectors| DB
    Search <-->|Keywords, vector matches and replies| DB
    Search --> Agent
    Agent <-->|Masked evidence and temporary references| Model["SubQ"]
    Agent -->|Resolve links locally| Group
```

On upgrade, stop old collectors and Voyage workers before applying migrations
in order. The collector runs migrations 04, 06, 07, 08 and 09 at startup, plus 05 for
replies. Migration 06 rebuilds the full-text index and can lock the table.
Earlier rows remain in the database with status `legacy`, including existing
fixtures. They are hidden until separately reprocessed. Only fresh fixtures
are marked `fixture`. Automatic backfill and native Telegram deletion tracking are disabled.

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

## Telegram onboarding

The collector registers six commands for private chats and removes its previous
group command list at startup. In the group, mention the bot or reply to its message.
Slash commands are ignored. In private, `/start` and `/help` show a short example
and a settings button. Use `https://t.me/<bot_username>?start=privacy` for direct
access to settings. The collector never posts a launch announcement automatically.

Inline buttons use callback queries. The collector acknowledges clicks and edits
the existing message when possible. A confirmation is tied to a single user,
action and previous state. Cancel, opening another menu, a restart or ten minutes
of inactivity invalidates the pending button. Open `/privacy` to start again.
Menu interactions bypass indexing and model calls. If registration fails, check
the collector log and use the slash commands directly.

## Group operations

The collector reads local controls at startup from the bot data directory
(`.bot-data` locally or `.vps-data` on the VPS). Neither control changes the
Telegram destination. Keep the existing group setting and a single poller.

- **Pause answers** by creating an empty `replies.paused` file and restarting
  the bot service. Resume by moving the file outside the data directory and
  restarting. The pause survives deployments. Ingestion, embeddings, privacy
  commands and preview deletions stay active. Automatic glossary updates
  stop too. Previously submitted requests can still incur charges.
- **Use D in the configured group** by writing its exact negative decimal
  chat ID to `live-d.chat` and restarting. D requires the existing author
  key and signed withdrawal ledger, and rejects a conflicting destination
  or simultaneous archive preview. Remove the marker and restart to return
  to C. D keeps live parent reads, excerpt filtering and local citations.
  It never joins Telegram groups or imports history. Old and new messages
  must share the same database and enabled source. Before switching, reconcile
  withdrawals, including any preview pauses, check the export gap, private
  invitation settings and link destinations. Archive staging stays isolated.
- **Inspect group statistics** with
  `docker compose exec -T bot python -m src.librarian.usage.daily` using
  the active Compose project. The local report separates preview and regular
  group traffic. It excludes private requests. UTC rows include accepted and
  busy counts, peak outstanding requests, outcomes, retry and cost estimates,
  calls with unknown usage, mean duration and queue and total latency percentiles
  rounded up to seconds. Absent counters are zero. Count senders reaching
  1, 2, 6, 11 or 31 accepted questions using the cumulative fields
  `senders`, `two_plus`, `six_plus`, `eleven_plus`, `over_30`. A restart or
  privacy reset can count a returning sender again. Aggregate writes are
  best effort. Use the spending ledgers for budget checks.
- **Handle bursts** with four admitted questions and two generation workers.
  A full queue allows one outstanding busy notice. Further excess questions
  count as busy and are discarded without retry. There is no sender quota.

Rehearse recovery locally with a cached `pgvector/pgvector:pg17` Docker image
and `RUN_RECOVERY_DRILL=1 .venv/bin/python -m unittest discover -s tests -p test_recovery_drill.py`.
This uses synthetic data in a networkless disposable container. For a real
restore, keep all consumers stopped, verify the backup and latest independent
key and signed ledgers, apply withdrawals to each restored group, verify
removed messages and vectors, then enable search. A synthetic drill cannot
establish freshness or completeness of a production backup.

## Owner-only archive preview

This mode uses [D](src/librarian/retrieval/archive_d.py) for group history
lookups inside the existing SubQ answer loop. It can select up to 40 messages
within the shared source limit. It ranks the scoped archive locally and
can include likely replies in the same topic within eight minutes. These
inferences can be wrong. Check the original links before relying on an answer.
If MiniLM is unavailable, keyword search and explicit replies remain available.

The provider receives selected masked excerpts, not a manually reviewed dataset.
The extra archive filter removes links, contact handles and long standalone
numbers while retaining five- and six-digit euro prices. Already masked values
remain hidden. Automatic filtering cannot guarantee anonymity or relevance.

For an isolated test, place a mode 0600 file named `archive-preview.json` in
the bot data directory and restart the bot. For example, use
`{"destination":-100123,"source":-100456}` with the configured closed test
group as destination and one authorized searchable archive as source. Check
the signed archive ledger before enabling its source. Remove the file and
restart to end preview. Disable the archive source separately if needed.

Only the group creator can ask while the group contains just the creator and
the bot. The bot checks access again before sending. Keep the group closed.
Membership checks cannot recall past answers or prevent a join during delivery.
Group lookups and citations use only the archive. Collection stays in the test
group. Private questions remain public-only and receive no group invitation.
During preview confirmed deletions and opt-outs also remove that sender's
historical messages in the archive. The live pause applies to the test group.

## Participant privacy

Send commands in a private chat with the bot, even when private answers
are disabled. They apply to the authenticated sender in the one configured group.

| Command | Effect |
| --- | --- |
| `/privacy` | Show the current mode, any exclusion boundary in UTC, processing details and controls. |
| `/delete_my_messages` | Delete prior indexed history and keep the current mode. |
| `/optout` | Delete prior history and stop indexing messages and answering that participant's questions. |
| `/optin` | Resume for new messages and questions only. |

Changes require a signed confirmation within ten minutes using an inline button. The command binds
the sender, group, action and previous ledger state. A forwarded command cannot
confirm a change. While paused, privacy commands still work. Calling `/optin`
while already enabled leaves the current cutoff untouched.

The cutoff includes the Telegram confirmation second. On resumption the cutoff
advances to the opt-in confirmation time. This permanently excludes earlier
messages, including those sent during the pause. Edits use original send time.
The archive paths apply the same check before inference and before committing.
The existing default for an account without a ledger entry is enabled.
Deploy the collector and both archive writers together. Existing signed numeric
cutoffs remain valid. New paused records also carry the processing mode.

The single collector writes a signed per-group ledger under
`.bot-data/withdrawals/` before deleting the matching HMAC-keyed rows. PostgreSQL
cascades delete legacy vectors and MiniLM passages. Migration 08 invalidates
per-message scans and affected spellings across active and rollback versions.
The bot clears its short-lived dialogue memory for all conversations because
summaries may cite other participants. Pending replies from the previous
generation are suppressed. Telegram originals, already delivered answers,
unattributed legacy rows, independent quotations in other messages, raw exports,
backups and data already sent to external services are outside this operation.

Start the collector once to provision the signed ledger before importing.
Use the same local filesystem, group ID, `author.secret` and `withdrawals/`
directory for all writers. Set `ARCHIVE_MODELS` to that data root. Both import
paths fail closed on a missing or invalid ledger and recheck before commit.
Keep the archive `withdrawals` service running while retaining a staging
database. It checks every ten seconds even after indexing finishes. The worker
also reconciles on restart and records excluded rows separately from empty ones.
A disconnected staging copy retains records until synchronization.

Protect the latest ledger independently of database snapshots. Preserve the
key separately. Before restoring, stop readers and writers, restore the latest
ledger and matching key first, then restore the database. Start the collector
to replay deletions before serving. For the archive run
`archive_compose run --rm --no-deps worker sync --chat-id "$ARCHIVE_CHAT_ID"`
with its database running before enabling any access. Never roll the ledger
back with an older backup. A valid older signature cannot detect rollback.

## Local archive import

Run from the repository root with the development dependencies installed.
Keep exports and selection files private and outside version control.

```sh
python -m scripts.archive.import_archive /private/ChatExport_example
python -m scripts.archive.import_archive /private/result.json --chat-id -1001234567890
```

The default is an offline inventory. A directory means Russian Telegram Desktop HTML
with consecutive pages starting at `messages.html`. This is preview only because
display names cannot identify authors reliably. HTML dates use the displayed calendar
day. JSON dates use UTC. Reply counts cover non-forwarded text and captions. Service
records, missing targets and links to other original texts are counted separately.
A service record is not proof of topic membership. With the optional local
`tokenizers` dependency, add `--tokenizer-json .bot-data/minilm/tokenizer.json` to
estimate 128-token windows with a 24-token overlap before redaction. No vectors are built.

For staging, use a single group JSON export and an independently approved selection
file such as `{"chat_id":-1001234567890,"sha256":"<digest from inventory>","message_ids":[12,15]}`.
The digest binds the selection to these exact bytes. It does not establish consent.
Only include approved user texts, excluding bot questions, quotes without permission
and withdrawn material. The importer excludes known forwards, channel senders,
missing senders, via-bot entries and explicit cross-peer replies. Duplicate message
IDs abort the run. Only explicit topic IDs are retained.

```sh
python -m scripts.archive.import_archive /private/result.json --chat-id -1001234567890 --selection /private/selection.json
```

Review the selection count before adding `--apply`. Use a disposable staging database
with the current migrations, `CHAT_BOT_DB_HOST`, `CHAT_BOT_DB_PASSWORD`, the collector's
existing `.bot-data/author.secret` and the local Nym runtime or its socket.
Only masked text, search text, keyed author digests and message metadata reach PostgreSQL.
The source must be disabled and unindexed. New sources start disabled. Inference
finishes before the transaction. Replays preserve live rows and only update earlier
archive revisions with matching authors and timestamps. Staging is additive. A smaller
selection or a removed caption will not purge previous rows. Use a fresh staging database
for a changed scope. Keep search disabled until withdrawal and deletion handling is verified.
No import command enables search, calls a paid API or starts embedding jobs.

### Background import with MiniLM

Use [compose.archive.yaml](compose.archive.yaml) for a separate, persistent staging
database. This is an alternative to the one-shot `--apply` command. Start with an
empty database. No live bot, public API credentials, published ports or external
runtime network are needed. Build the image before going offline.

After approval for the selected messages and bulk embedding, set these variables
in the shell or a protected, ignored environment file.

| Variable | Meaning |
| --- | --- |
| `ARCHIVE_CHAT_ID` | Expected negative Bot API chat ID |
| `ARCHIVE_DB_PASSWORD` | Independent password for the staging database |
| `ARCHIVE_DIR` | Private directory containing just `result.json` and `selection.json` (default `.vps-data/archive`) |
| `ARCHIVE_MODELS` | Directory with pinned `nym-small/`, `minilm/` and existing 32-byte `author.secret` (default `.vps-data`) |
| `ARCHIVE_CPUS`, `ARCHIVE_MEMORY` | Combined worker and model limits (0.5 CPU and 2 GiB) |
| `ARCHIVE_BATCH`, `ARCHIVE_DELAY` | Messages per transaction (1–64, default 8), seconds between batches (0–3600, default 1) |

Verify the paths and the selection with the preview command above before starting.
Keep the input immutable until completion. The export is parsed into memory at
startup. Inference is sequential with one instance of each model. PostgreSQL has
its own 0.25 CPU and 512 MiB limits. Allow for other services and Docker overhead.

```sh
# Run from the repository root with the variables exported
archive_compose() { docker compose -f compose.archive.yaml --profile import "$@"; }
archive_compose up -d --build
archive_compose logs -f --tail 10 worker
# Query the last committed checkpoint even if the worker has exited
archive_compose run --rm --no-deps worker status --chat-id "$ARCHIVE_CHAT_ID"
# Pause, then resume with the same input and persistent database
archive_compose stop worker
archive_compose up -d worker
```

The status includes processed messages, messages indexed, empty redactions,
passage count, percentage and checkpoint time. Worker logs also estimate remaining
seconds from the current run's throughput about every 30 seconds at batch boundaries.
Cold model startup can skew initial estimates. A PostgreSQL session lock prevents
concurrent workers for the same group. Only the disabled source is writable.
Messages, all passage vectors and the cursor commit together. Stopping during
inference discards that batch. A restart rereads the file and skips committed rows.
Docker retries failures up to three times. After a host reboot run `up -d worker`
again. Never remove the database volume to pause a job.

A changed file, selected ID set, author key or model pipeline requires a new
staging database. Stop the worker before changing permissions or input. This job
does not publish the index or synchronize live edits.

## Development

Use Python 3.13 or newer with time zone data. The default tests run offline. The optional live SubQ test requires `RUN_SUBQ_TEST=1` and a key in the process environment and can incur charges.

```sh
python3 -m unittest discover -s tests
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements/requirements-dev.txt
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

The host utilities use the local Compose database through `docker compose exec`.
After preparing both models below, index and search a fresh synthetic group.
These commands use no cloud API. Run the fixture check without another worker
processing the same group.

```sh
.venv/bin/python -c 'from src.librarian.embeddings.telegram_embed_worker import process_batch
while process_batch(-1002000000001): pass'
.venv/bin/python -m src.librarian.retrieval.semantic_search -1002000000001 'проектор' --hybrid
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
.venv/bin/python -m pip install -r requirements/requirements-redaction.txt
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
.venv/bin/python -m pip install -r requirements/requirements-mcp.txt
.venv/bin/python -m src.librarian.retrieval.chat_history_mcp
```

The server exposes `search` and `get_message` for `TELEGRAM_TEST_CHAT_ID`. Search accepts an inclusive `since` and exclusive `until` as ISO 8601 timestamps with time zones. Give access only to clients trusted to read group history.

### Local agent comparison

[The 100 synthetic cases](scripts/benchmarks/agent_cases.py) exercise the deployed baseline
at 25b2781, the B router and C. Saved results predate the switch to C and
v3 masking. Re-scoring saved outputs does not test the current code. Run the
[offline tests](tests/test_universal_agent.py) without any provider account.

The optional paid runner requires explicit approval, Git history for 25b2781,
local model files, a cached pgvector image, Docker and a configured SubQ key.
Only for an authorized run, use `.venv/bin/python -m scripts.benchmarks.compare_agents --live`.
The previous run used a calculator. Its scores predate the change to direct arithmetic.
The runner skips completed cases under `.bot-data/agent-abc/`. Keep the code, test data
and ledger unchanged when resuming. After completion, run
`.venv/bin/python -m scripts.benchmarks.score_agents` offline to regenerate the Markdown
summary and CSV in `artifacts/reports/`. This directory is local and ignored by Git. Synthetic topic markers test routing, not legal accuracy.

For the [second set](scripts/benchmarks/bc_cases.py), both B and C handle arithmetic
directly. The authorized command is
`.venv/bin/python -m scripts.benchmarks.compare_agents --live --bc --workers 10`.
This mode skips A and stores completed trials under `.bot-data/agent-bc/`.
Run `.venv/bin/python -m scripts.benchmarks.score_agents --bc` offline to rebuild the
paired report (`agent-bc-report.md`) and answers (`agent-bc-results.csv`).
See the review (`agent-bc-review.md`) for limitations and examples.
The recorded scores predate the history-miss guard and masked-answer retry.
To exercise C with local Nym and scripted model replies, run
`NYM_TEST_DIR=.bot-data/nym-small RUN_SUBQ_TEST=0 .venv/bin/python -m unittest discover -s tests -p test_universal_agent.py`
with the pinned files installed. Nym can classify a common word as a given
name depending on context. The retry never restores masked spans.

The [third set](scripts/benchmarks/bc2_cases.py) tests short follow-ups, implicit
history requests and words that may look like names. Use
`.venv/bin/python -m scripts.benchmarks.compare_agents --live --bc2 --workers 10`
only with explicit approval. It skips completed trials in
`.bot-data/agent-bc2/` and shares the original comparison spending ceiling.
Use `.venv/bin/python -m scripts.benchmarks.score_agents --bc2` offline to rebuild
the report (`agent-bc2-report.md`) and answer table (`agent-bc2-results.csv`).
The review (`agent-bc2-review.md`) explains the masking and scoring limitations.

### Code map

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full module map, data flows, model boundaries, database tables and deployment settings.

Run commands from the repository root with `python -m src.librarian.<area>.<module>`
or `python -m scripts.<area>.<module>`. No editable installation is required.

| Directory | Responsibility |
| --- | --- |
| [telegram](src/librarian/telegram/) | Polling, collector health, edits, onboarding and participant controls |
| [answers](src/librarian/answers/) and [dialogue](src/librarian/dialogue/) | Group agent, reply branches, evidence checks and Telegram rendering |
| [privacy](src/librarian/privacy/) | Local masking, contextual noun checks and withdrawals |
| [retrieval](src/librarian/retrieval/) and [glossary](src/librarian/glossary/) | Chat search, Russian dates, normalization and local MCP tools |
| [knowledge](src/librarian/knowledge/) | Topic routing, source catalogue and public retrieval |
| [embeddings](src/librarian/embeddings/) | Local MiniLM indexing, synthetic fixtures and Voyage requests |
| [storage](src/librarian/storage/) and [db](db/) | PostgreSQL access, schema, migrations, fixtures and checks |
| [usage](src/librarian/usage/) | Spending limits, reservations and private activity alerts |
| [scripts/archive](scripts/archive/) and [scripts/benchmarks](scripts/benchmarks/) | Import tools, synthetic evaluations and offline scoring |
| [docker](docker/) and [requirements](requirements/) | Image definitions and dependency lists |

[Settings](src/librarian/settings.py) resolve `.env`, `.bot-data/` and SQL paths
from the repository root. Existing data directories stay in place.

## VPS deployment

For automated deployments, verify that CI passed for the exact commit at the
tip of `main`. After rollout, compare the deployed commit with that SHA and
confirm that only one Telegram collector is running.

`compose.vps.yaml` uses a separate database without fixtures, a separate `.env.vps` file and `.vps-data/`. Set `VPS_DB_PASSWORD` and use the VPS variable names listed in the Compose file. Both spending limits default to zero. Put the pinned model files in `.vps-data/nym-small/` and `.vps-data/minilm/`. The bot and both models run only under the `live` profile.

```sh
docker compose --env-file .env.vps -f compose.vps.yaml --profile live config --quiet
```

[VPS health monitoring](scripts/deploy/README.md#bot-health) checks the
collector, Telegram polling, requests, database and both local models every
minute. The paired backup bot reports persistent failures and recovery.
No paid API call or additional Telegram poller is involved.

## Project resources

Read the [changelog](CHANGELOG.md) for recent changes and the [contribution guide](CONTRIBUTING.md) for local checks. Follow the [security policy](SECURITY.md) to report sensitive issues privately.
