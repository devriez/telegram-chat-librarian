# Telegram Chat Librarian product requirements

The bot helps Russian-speaking people working for themselves in Germany find
relevant community experience and check it against approved public sources.
It should make clear what participants reported, what an authority says and
what the bot inferred.

Use this document for expected behavior and acceptance criteria. See the
[architecture map](ARCHITECTURE.md) for implementation choices and the
[README](README.md) for configuration and operating instructions.

## Reading the register

Each ID represents one requirement or decision. The last column describes
what to verify, including any known gap. Status refers to the repository.
An implemented capability can be disabled or require separate authorization
before use with real data.

| Status | Meaning |
| --- | --- |
| Implemented | The current code supports the stated behavior. |
| Partial | Some behavior is present. The row identifies what remains. |
| Planned | Agreed scope awaiting implementation. |
| Open | A product or deployment decision is still needed. |
| Deferred | Intentionally outside the current release. |

## Telegram and dialogue

| ID | Status | Acceptance criteria |
| --- | --- | --- |
| TG-01 | Implemented | In the configured group, respond in Russian to a mention or a direct reply to the bot. Ignore group slash commands. Exclude these questions and private messages from the searchable history. |
| TG-02 | Implemented | A reply to a bot answer continues that branch for anyone in the same topic. A mention replying to a participant may use the searchable parent. Ignore raw Telegram quotes and unavailable parents. |
| TG-03 | Implemented | Without an explicit reply, scope follow-ups to the sender, chat and thread. Retain up to six delivered exchanges per branch for 30 minutes each. Keep masked context in memory. Failed delivery adds no turn. Restart or expiry removes context. |
| TG-04 | Implemented | In private, offer help and privacy controls even when question answering is off. When enabled, accept ordinary questions without a membership check. Never retrieve group history in private. With public routing disabled, decline private questions without a model call. [Tests](tests/test_knowledge.py) |
| TG-05 | Implemented | Keep group replies through 280 visible characters open. Use conversational wording. For longer replies show a direct answer with its key qualification and fold details. Replace unsourced generic introductions with a cited example when possible. Use a neutral heading if no safe split exists. Keep private replies unfolded with at most ten details. Link facts inline using short phrases (target two to four words) and only current retrieval. Validate each experience example against its own message. Merge repeated facts, omit duplicate and user-supplied links, author labels, footnotes and source lists. See [inline tests](tests/test_inline_links.py) and [group tests](tests/test_universal_agent.py). |
| TG-06 | Implemented | Offer a direct link for a public group or a join request requiring approval for a closed group. Explain restricted access to private sources. If no valid invitation is available, omit the button. |
| TG-07 | Implemented | Route group questions with SubQ. Allow a complete simple answer in one call without search. For sourced group turns search both stores in parallel by default when an approved topic matches. Cite either or both by relevance without a fixed preference. Respect explicit source requests. Use general knowledge for explanation while grounding factual claims in evidence. For ordinary group questions with no useful evidence, allow clarification or discussion. Separate reasoning from sourced facts. Never use free conversation to fill an explicit history miss, official-source miss, private answer or failed search. |
| TG-08 | Implemented | Let the model handle everyday arithmetic directly. Simple calculations on user-supplied values can finish in one call. Share the five-call SubQ limit and 45-second deadline with retrieval and answer generation. |
| TG-09 | Implemented | In optional [archive preview](tests/test_archive_preview.py), restrict answers to the creator in a closed group of two including the bot. Recheck before delivery. Bind retrieval and links to the approved archive, keep private access closed and apply confirmed deletions to archive history. |

[Conversation tests](tests/test_conversation.py) · [Routing tests](tests/test_knowledge.py) · [Dialogue tests](tests/test_dialogue.py) · [Menu tests](tests/test_menu.py) · [Reply tests](tests/test_replies.py)

### Group agent selection and comparison

Evaluate A, B and C against the same 100 synthetic group questions with
fixed follow-up context. Compare verified answers, source selection, calls,
latency and estimated spend. Review subjective responses separately. The
[collector group agent](src/librarian/answers/universal_agent.py) defaults to C and supports scoped D. Keep B for comparison.
Support general conversation on any topic regardless of the official
catalog. Preserve private routing and access boundaries. [Offline safeguards](tests/test_universal_agent.py)
cover invalid tools, links, claims, masking failure and the call ceiling.

Compare B and revised C without a calculator on 100 new paired questions
with the same category counts. Track joint retrieval, expected message IDs
and missing answers. Keep both trials isolated from Telegram and production.

In C, require a completed history search before the standard
history-miss response. Preserve search failures as failures. Check common
free-text variants separately. Arbitrary paraphrases remain an open gap.
Retry a masked summary at most once without the rejected draft, retaining
citation checks, local masking and the shared call limit. See the
[agent regression tests](tests/test_universal_agent.py).

Use [100 additional paired cases](scripts/benchmarks/bc2_cases.py) to measure these
changes with the same category counts. Track rewrites and standard history
misses without retrieval. Check for input masking separately from rendered
answer markers. Preserve previous trial outputs.

## Search and evidence

Omit masking commentary in group answers and keep citation checks on retry.
For TG-09 only, use D for scoped archive lookup. Respect source and time
boundaries, keep actual Reply metadata, allow same-topic inference without
creating links and retain keyword fallback. Preserve explicit euro prices
and conditions in masked excerpts without reconstructing hidden values.
[Selection checks](tests/test_archive_d.py) · [Provider boundary](tests/test_archive_preview.py).
DATA-08 remains partial because relevance and masking are imperfect.

| ID | Status | Acceptance criteria |
| --- | --- | --- |
| SR-01 | Implemented | Search eligible messages in the configured group by keyword and meaning. Include relevant parents and direct replies within scope. Apply requested dates in Europe/Berlin and otherwise search the available history. Keep keyword search available during a local vector outage. |
| SR-02 | Partial | On weak history results, try a materially different formulation within three searches and two reads. Distinguish an unavailable search from an empty result. In group agent C, search the cleaned original question first, retaining the subject of follow-ups. Ask SubQ for one distinct reformulation on empty or insufficient evidence, including nonempty results. Reject punctuation-only changes. Share a 40-source cap across group lookups, retaining Reply-linked messages and deduplicating by message ID. Detecting insufficiency still depends on the model and limited wording checks. See [group tests](tests/test_universal_agent.py). |
| SR-03 | Implemented | Accept only references retrieved for this answer. Resolve links locally and omit unavailable links. Reject unsupported explicit dates, times, weekly schedules and prices in recognized formats. A previous turn's citation alone cannot support a new claim. |
| SR-04 | Partial | Preserve each speaker's uncertainty, distinguish personal experience from general rules and questions from evidence, report conflicts and respect corrections. For experience, review and recommendation requests, search twice even after a hit, combine relevant accounts with citations and avoid counting multiple posts by one author as separate people. Let self-contained follow-ups use dialogue directly. Intent and relevance rely on SubQ. See [group tests](tests/test_universal_agent.py). Current validation can accept all five types of distortion even with valid references. |
| SR-05 | Implemented | Normalize known German terms and spelling variants once before both local search branches. Prefer the longest matching phrase, respect word boundaries and preserve unknown words. Use the same glossary in Telegram and MCP without a model call per rewrite. |
| SR-06 | Implemented | Keep seed terms authoritative. When automatic updates are enabled, check monthly eligibility per group. Defaults require five uses in three messages by three authors. Send only filtered candidate words for proposals, validate additions locally and retain the current version on failure. |
| SR-07 | Implemented | Expose local history search and full cleaned message reads through MCP over standard input and output. Accept scoped message IDs or internal message links. Reject out-of-scope reads. |

[Glossary tests](tests/test_glossary.py) · [Evidence checks](src/librarian/answers/evidence.py) · [Local history tools](src/librarian/retrieval/chat_history_mcp.py)

### Synthetic acceptance probes

Run [the offline probe](scripts/benchmarks/check_history_quality.py) from the project root
with `.venv/bin/python -m scripts.benchmarks.check_history_quality`. It uses local Nym Small,
MiniLM and a disposable pgvector database. Scripted SubQ actions exercise the
bot's safeguards. They cannot measure the live model's error rate. Inspect the
printed decisions even when the script exits successfully.

- SR-02: compare the query traces. The event equipment query missed both
  messages. A scripted telescope retry found the message and its reply.
  The automatic OR query missed both. Changing punctuation also changed
  retrieval, but added no new terms. A duplicate search stopped after one
  lookup. An unrelated pottery query stayed empty across two attempts.
- SR-04: only the faithful paraphrase should pass. The bot blocked a wrong
  price and an unknown reference but accepted all five misleading summaries.
  The conflict and correction probes supplied both messages to the answer loop.

## Public information

| ID | Status | Acceptance criteria |
| --- | --- | --- |
| SRC-01 | Implemented | When enabled, search approved German federal laws and agency guidance separately from chat. Keep document types and original links. Exclude sources last checked over 31 days ago. A public embedding outage must leave authorized local results usable. |
| SRC-02 | Implemented | For live public search, accept up to three validated topic IDs. Read precomputed query vectors matching the menu and model. Merge distinct sources across topics. Use Voyage only during explicit indexing of public passages and fixed topic phrases. Fail closed on missing or stale vectors. See [topic tests](tests/test_topic_vectors.py). Reject unknown topics and never forward the user's question or chat text to Voyage. |
| SRC-03 | Partial | Support practical steps with agency guidance and check legal claims against primary law. Flag missing evidence, contradictions and uncertain applicability. Source type and freshness are available. Region, effective date and historical version still require verification. A fetch date cannot establish when a rule took effect. |
| SRC-04 | Planned | Extend coverage to reviewed Russian and German articles and PDF guides after checking permission to index, process externally and display them. Preserve publisher, URL, language, date, region and section or page. Count translations and copies as one source. |
| SRC-05 | Open | Decide which public Telegram channels, if any, may be searched on demand and linked. Keep automatic channel and comment collection off. Forwarding or masking a post alone grants no permission to index it. |
| SRC-08 | Implemented | Preserve EÜR 2025, index 2026 and automatically admit validated annual ELSTER EÜR guides. Respect requested years and default to the latest fresh edition. Report newly listed documents privately after a silent baseline. Never auto-index discovery links. See [edition tests](tests/test_editions.py) and [catalogue tests](scripts/deploy/test_discovery.py). |
| SRC-07 | Implemented | Refresh approved VPS documents weekly and notify the paired operator privately on failure, including partial imports. Include ELSTER EÜR 2025, Jobcenter EKS and TK income guidance. Keep the EKS page number in indexed text. Check [extraction](tests/test_guidance.py) and [timer status](scripts/deploy/README.md#weekly-public-document-refresh). |
| SRC-09 | Implemented | Cover SGB II §§ 11b and 41a, AO §§ 108 and 122, EStG § 7g, UStG § 18j, DRV employment status guidance and TK guidance on secondary self-employment and contribution reductions. Preserve existing topic IDs and distinguish law from guidance. See [source tests](tests/test_guidance.py). |
| SRC-06 | Deferred | Keep a separate translation service and additional reranking stage outside the first release. |

[Public retrieval tests](tests/test_knowledge.py) · [Agency guidance tests](tests/test_guidance.py)

## Privacy, ingestion and archive

| ID | Status | Acceptance criteria |
| --- | --- | --- |
| DATA-01 | Implemented | Index only permitted group content. Deduplicate by group and message ID. Preserve dates, reply relationships and pseudonymous author keys. Hide the old text and vectors on edit. Make newly cleaned text searchable by keyword while vectors are pending. |
| DATA-02 | Implemented | Mask personal information locally before indexing or external answer processing. Use marker-free cleaned text for local retrieval. On masking failure, keep only permitted metadata and block the affected question from search and external calls. Keep original text out of retry queues and logs. |
| DATA-03 | Implemented | Compute chat vectors locally. Give the answer model masked questions and authorized evidence with temporary references. Resolve Telegram links locally. Treat source text as data. Masking reduces exposure but cannot guarantee anonymity. |
| DATA-04 | Implemented | Explain processing in private. Require a confirmation bound to the sender, group, action and previous state within ten minutes. Deleting history preserves the current mode. Opting out also pauses future indexing and answers. Opting back in admits only new activity. |
| DATA-05 | Implemented | Purge attributable indexed messages and vectors, invalidate affected glossary entries, clear dialogue memory and suppress pending replies. Enforce the exclusion cutoff on late edits and reimports. Leave Telegram originals unchanged. |
| DATA-06 | Partial | Prevent excluded material from returning after recovery. Connected archive copies reconcile withdrawals. Disconnected copies, independent quotations and backups remain outside immediate deletion. Verify restoration against the current exclusion ledger before serving restored history. |
| DATA-07 | Implemented | Inspect exports offline and import only the approved selection. Require a valid withdrawal ledger before processing and recheck before commit. Allow interrupted batch imports to resume in isolated storage. |
| DATA-08 | Partial | Notify participants and honor opt-out across the full eligible archive and ongoing collection. Apply no date cutoff to eligible history. Retain masked text, local vectors and necessary metadata. Do not retain raw message originals in the bot. Limit external history evidence to relevant masked excerpts. Verify that unrelated hits stay local. |
| DATA-09 | Partial | Preserve ordinary vocabulary in supported translation and naming prompts, lists and game labels while masking names in personal contexts. Keep hard rules and non-name detections. Check v2 and v3 retrieval compatibility. Vocabulary coverage is limited. Earlier masked content is unavailable. See [masking tests](tests/test_redaction.py) and [retrieval tests](tests/test_minilm.py). |

[Ingestion tests](tests/test_ingestion.py) · [Masking tests](tests/test_redaction.py) · [Withdrawal tests](tests/test_withdrawals.py) · [Archive tests](tests/test_archive.py)

**DATA-08 decision.** Participant notice with opt-out is the agreed policy.
Apply exclusions across all dates and honor the existing resumption rules.
Treat linkable records as pseudonymous. The remaining implementation check
is whether the provider receives only relevant masked history excerpts.
Test this with synthetic data, including unrelated search hits.

**Platform terms.** The product decision alone does not establish a Telegram
exception. See the [Telegram AI terms](https://telegram.org/tos/content-licensing)
and [bot developer terms](https://telegram.org/tos/bot-developers).

## Operations and rollout

| ID | Status | Acceptance criteria |
| --- | --- | --- |
| OPS-01 | Implemented | Check provider budgets before calls. Zero allowance blocks new requests. Serialize Voyage calls per ledger, count only reported usage and historical charges, and exclude provisional holds. The final batch may exceed the remainder. Block subsequent requests once exhausted. Report attempts with missing usage separately. Apply the monthly glossary cap within the overall answer budget. Report usage locally without contacting providers. |
| OPS-02 | Implemented | Apply no per-user quota. When configured, privately alert the operator via the paired backup and Voyage bot at 10 questions in 10 minutes and at 30 and 100 in 24 hours per sender. Include Telegram ID, count, known SubQ tokens and estimated cost. Deduplicate per threshold and rolling window. Keep replies independent of alert delivery and preserve provider budgets. See [activity tests](tests/test_activity.py). |
| OPS-03 | Partial | Track collection, last successful storage and pending embeddings without logging message bodies. Verify restart, backup and recovery on the target installation. [Monitor](scripts/deploy/bot_health.py) the single collector, polling, writes, stuck requests, SQL and both models every minute. Alert the paired operator after three consecutive failures and confirm recovery after two successes. [Probe tests](tests/test_health.py) and [incident tests](scripts/deploy/test_bot_health.py) cover offline failures. Pending indexing and a live failure and recovery drill remain separate checks. |
| OPS-04 | Deferred | Leave reusable answer caching outside the current release. Short-lived dialogue context must never substitute for fresh retrieval on sourced turns. |
| OPS-05 | Implemented | Check the local Voyage counter after every Voyage request on the VPS without idle polling. Notify the paired operator privately at 80%, 95% and 100%, combining crossed thresholds. Retry failed sends and suppress delivered warnings for the same cap. See [alert tests](scripts/deploy/test_voyage_alert.py). |

[Usage tests](tests/test_usage.py) · [Deployment guide](README.md#vps-deployment)

| Control | Status | Acceptance criteria |
| --- | --- | --- |
| OPS-06 | Implemented | [Group D](tests/test_live_d.py) uses the configured group only. Preserve filters, live replies and source links. [Pause](tests/test_collector_modes.py) answer generation across restarts without pausing collection or withdrawals. |
| OPS-07 | Implemented | Keep [admission bounded](tests/test_answer_capacity.py) without waiting for answer capacity in the poller. Track [daily group aggregates](tests/test_daily.py) separately from preview and without individual quotas. Counts of distinct senders are estimates across restarts. |
| OPS-08 | Partial | [Restore a synthetic dump](tests/test_recovery_drill.py) and apply a newer signed withdrawal before reopening search. Verify cascading deletion and group isolation. Verify actual backup coverage and freshness separately before a real cutover. |

## Acceptance and change control

Use synthetic examples and the [offline checks](CONTRIBUTING.md#local-checks).
For access changes, exercise a second group, a private request and a withdrawn
author. For answer changes, include an ambiguous follow-up, an unsupported
claim, an empty search and a service outage. Record which cases were verified
and any remaining gaps. Live integrations and real imports require separate
authorization.

Keep IDs stable when editing a requirement. Update status as evidence changes.
A discrepancy between behavior and an agreed criterion is a gap to record.
Changing the criterion itself requires an explicit product decision.
