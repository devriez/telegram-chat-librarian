# Working on Telegram Chat Librarian

This Python 3.13 bot answers Russian-language questions using one configured
Telegram group's history and optional German public sources. Apply these
instructions throughout the repository.

## Before editing

- Check `git status --short --branch` and inspect relevant diffs. Preserve
  existing work, including untracked files. Keep changes focused on the request.
- Read [REQUIREMENTS.md](REQUIREMENTS.md) for expected behavior and acceptance
  criteria. Use the [architecture map](ARCHITECTURE.md) for module ownership,
  data flows and storage. Use the [README](README.md) for runtime settings and
  [CONTRIBUTING.md](CONTRIBUTING.md) for local and database checks.
- Follow the surrounding code. Prefer small functions, typed interfaces and
  standard library tools. Separate policy and text processing from Telegram,
  database and model calls. Explain non-obvious decisions in comments.
- Write code, comments, docstrings, documentation and commit messages in
  English. Preserve localized prompts, replies, search examples and fixtures.

## Repository layout

- Keep application code under `src/librarian/`. Choose the existing package
  that owns the behavior in [the repository map](ARCHITECTURE.md#repository-map).
  Create a package only for a distinct responsibility. Keep package initializers
  free of service startup and external calls.
- Use absolute imports and run modules from the project root with `python -m`.
  Resolve shared paths through `src.librarian.settings`. Keep package-specific
  resources beside their loaders.
- Reserve the root for project documentation, configuration and Compose files.
  Keep image definitions in `docker/`, dependency files in `requirements/`,
  regression tests in `tests/` and SQL in `db/` (schema, `migrations/`,
  `fixtures/` and `checks/`).
- Group utilities by purpose in `scripts/` (archive, benchmarks, backup, deploy
  and monitor). Keep durable research in `docs/research/` and longer design
  or operations notes in `docs/architecture/` or `docs/operations/` as needed.
- Write local benchmark runs, generated reports and exports under
  `artifacts/benchmarks/`, `artifacts/reports/` and `artifacts/exports/`.
  Exclude them from Git and Docker. Keep persistent runtime state in the
  configured data directories. Never move or publish it as a build artifact.
- When moving files, check imports, mock targets, resource paths, module
  commands, Docker allowlists, Compose, CI, deployment inputs and documentation.
  Preserve historical paths used to load a pinned Git revision.

## Protect participants and source boundaries

- Preserve configured group and private-chat access checks. Scope message
  lookups by both chat ID and message ID. Respect withdrawal records during
  ingestion, editing, search and archive import.
- Keep masking local. If masking fails, retain only permitted metadata.
  Never queue the original text for retries. Invalidate outdated text and
  vectors on edits before making replacements searchable.
- Keep chat embeddings local to MiniLM. In live retrieval, send only public
  passages or fixed topic phrases to Voyage. Keep the synthetic fixture
  embedding path isolated. Preserve masking and spending checks for SubQ.
- Validate citations against the current retrieval and resolve Telegram
  links locally. Advance dialogue history only after successful delivery.
- Use invented messages and identifiers in examples and tests. Keep secrets,
  invite links, exports, personal data, usage ledgers, model files and local
  logs out of commits, test output and reports. Follow [SECURITY.md](SECURITY.md)
  for sensitive findings.

## Change storage and configuration safely

- For schema changes, add a migration under `db/migrations/` and update
  [the initial schema](db/01-schema.sql) where applicable. Check migration
  ordering in the collector, archive worker and affected Compose services.
  Test fresh installations and upgrades in disposable databases.
- Document new settings in [.env.example](.env.example) and the README using
  safe examples. Check [local](compose.yaml), [VPS](compose.vps.yaml) and
  [archive](compose.archive.yaml) mappings where applicable. Preserve
  disabled-by-default integrations and zero-budget behavior.
- Keep offline checks independent of production data, live Telegram delivery
  and paid APIs. Obtain explicit authorization before running live integrations,
  importing real history, deploying or deleting persistent data.

## Verify the change

For Python changes, run the relevant regression tests and the standard checks
from the repository root with development dependencies installed.

```sh
.venv/bin/ruff check .
.venv/bin/ruff format --check .
RUN_SUBQ_TEST=0 .venv/bin/python -m unittest discover -s tests -v
```

- Cover failure paths as well as successful behavior. For retrieval changes,
  check group isolation, date boundaries and keyword fallback. For database
  changes, follow the [disposable database procedure](CONTRIBUTING.md#database-changes).
- For documentation changes, verify links, commands and claims against the
  affected code and configuration. Report checks run, failures and gaps.

## Maintain documentation and Git history

- Maintain [REQUIREMENTS.md](REQUIREMENTS.md) in the same change as any new
  or revised product agreement. Keep IDs stable. Update status, acceptance
  checks and test references as implementation changes. Record gaps explicitly.
  Never change agreed behavior or weaken acceptance criteria to match the code
  without an explicit user decision.
- Update [ARCHITECTURE.md](ARCHITECTURE.md) in the same change whenever
  project layout, module responsibilities, dependencies, models, APIs, data
  flows, privacy boundaries, storage, configuration or deployment change.
  Check the affected sections against code, migrations and Compose files.
  Keep the [README code map](README.md#code-map) consistent.
- Record user-visible changes under Unreleased in [CHANGELOG.md](CHANGELOG.md).
- Commit and push only when authorized. Verify the author and committer,
  stage explicit paths and review the staged diff. Run `git diff --cached --check`
  and, when available, `gitleaks git --staged --redact`. Use focused
  Conventional Commits. After a push, verify the remote commit SHA and
  follow CI to completion.
