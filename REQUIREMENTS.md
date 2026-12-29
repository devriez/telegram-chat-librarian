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
| TG-04 | Implemented | In private, offer help and privacy controls even when question answering is off. When enabled, accept ordinary questions without a membership check. With public routing enabled, private retrieval is public-only. The explicit test setting can expose the configured test history when public routing is off. |
| TG-05 | Implemented | For sourced group answers, show a direct summary of at most 280 characters. Collapse supporting details and links when present. In private, show plain text with at most ten detail items and nearby source links without author labels. |
| TG-06 | Implemented | Offer a direct link for a public group or a join request requiring approval for a closed group. Explain restricted access to private sources. If no valid invitation is available, omit the button. |
| TG-07 | Implemented | Search again on each turn. For ordinary group questions with no useful evidence, allow clarification or discussion. Separate reasoning from sourced facts. Never use free conversation to fill an explicit history miss, official-source miss, private answer or failed search. |
| TG-08 | Implemented | In group discussion, allow up to eight local decimal calculations using parentheses and basic arithmetic. Reject unsupported expressions. Share the five-call SubQ limit and 45-second deadline with retrieval and answer generation. |

[Conversation tests](tests/test_conversation.py) · [Dialogue tests](tests/test_dialogue.py) · [Menu tests](tests/test_menu.py) · [Reply tests](tests/test_replies.py)

## Search and evidence

| ID | Status | Acceptance criteria |
| --- | --- | --- |
| SR-01 | Implemented | Search eligible messages in the configured group by keyword and meaning. Include relevant parents and direct replies within scope. Apply requested dates in Europe/Berlin and otherwise search the available history. Keep keyword search available during a local vector outage. |
| SR-02 | Partial | On weak history results, try a different formulation before reporting insufficient evidence. The bot supports retries within three searches and two message reads per question. A useful reformulation for every weak result is still unverified. Distinguish an unavailable search from an empty result. |
| SR-03 | Implemented | Accept only references retrieved for this answer. Resolve links locally and omit unavailable links. Reject unsupported explicit dates, times, weekly schedules and prices in recognized formats. A previous turn's citation alone cannot support a new claim. |
| SR-04 | Partial | Preserve each speaker's uncertainty and distinguish individual experience from a general rule. Identify conflicts and state what remains unknown. Prompts guide attribution, but factual checks cover only selected formats. Verify nuanced cases with reviewed examples. |
| SR-05 | Implemented | Normalize known German terms and spelling variants once before both local search branches. Prefer the longest matching phrase, respect word boundaries and preserve unknown words. Use the same glossary in Telegram and MCP without a model call per rewrite. |
| SR-06 | Implemented | Keep seed terms authoritative. When automatic updates are enabled, check monthly eligibility per group. Defaults require five uses in three messages by three authors. Send only filtered candidate words for proposals, validate additions locally and retain the current version on failure. |
| SR-07 | Implemented | Expose local history search and full cleaned message reads through MCP over standard input and output. Accept scoped message IDs or internal message links. Reject out-of-scope reads. |

[Glossary tests](tests/test_glossary.py) · [Evidence checks](evidence.py) · [Local history tools](chat_history_mcp.py)

## Public information

| ID | Status | Acceptance criteria |
| --- | --- | --- |
| SRC-01 | Implemented | When enabled, search approved German federal laws and agency guidance separately from chat. Keep document types and original links. Exclude sources last checked over 31 days ago. A public embedding outage must leave authorized local results usable. |
| SRC-02 | Implemented | For live public search, accept up to three validated topic IDs. Build fixed German phrases locally. Send only public passages or approved phrases to Voyage. Reject unknown topics and never forward the user's question or chat text to Voyage. |
| SRC-03 | Partial | Support practical steps with agency guidance and check legal claims against primary law. Flag missing evidence, contradictions and uncertain applicability. Source type and freshness are available. Region, effective date and historical version still require verification. A fetch date cannot establish when a rule took effect. |
| SRC-04 | Planned | Extend coverage to reviewed Russian and German articles and PDF guides after checking permission to index, process externally and display them. Preserve publisher, URL, language, date, region and section or page. Count translations and copies as one source. |
| SRC-05 | Open | Decide which public Telegram channels, if any, may be searched on demand and linked. Keep automatic channel and comment collection off. Forwarding or masking a post alone grants no permission to index it. |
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
| DATA-08 | Open | Before real collection or import, confirm the permitted scope, participant notice, external processing and whether opt-out is acceptable. Decide whether originals may be retained, by whom and for how long. Use synthetic data for testing. A default setting does not establish permission. |

[Ingestion tests](tests/test_ingestion.py) · [Masking tests](tests/test_redaction.py) · [Withdrawal tests](tests/test_withdrawals.py) · [Archive tests](tests/test_archive.py)

## Operations and rollout

| ID | Status | Acceptance criteria |
| --- | --- | --- |
| OPS-01 | Implemented | Enforce provider spending or token limits before calls. Zero allowance blocks new requests. Apply the monthly glossary cap within the overall answer budget. Report usage locally without contacting providers. |
| OPS-02 | Open | Agree on the initial per-user request limit, time window and response when exhausted. Provider budgets and per-answer limits do not define a user quota. |
| OPS-03 | Partial | Track collection, last successful storage and pending embeddings without logging message bodies. Verify restart, backup and recovery on the target installation. Worker checks exist. End-to-end monitoring and restoration still need deployment evidence. |
| OPS-04 | Deferred | Leave reusable answer caching outside the current release. Short-lived dialogue context must never substitute for fresh retrieval. |

[Usage tests](tests/test_usage.py) · [Deployment guide](README.md#vps-deployment)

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
