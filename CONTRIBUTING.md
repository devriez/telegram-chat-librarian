# Contributing

For a bug report, include the steps to reproduce it, the expected result and the observed result. Use invented messages and IDs. Report sensitive issues privately as described in [SECURITY.md](SECURITY.md).

## Local checks

Use Python 3.13 or newer with time zone data. Run these commands from the repository root.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements/requirements-dev.txt
.venv/bin/ruff check .
.venv/bin/ruff format --check .
RUN_SUBQ_TEST=0 .venv/bin/python -m unittest discover -s tests -v
```

The default tests need no credentials or running services. Use `.venv/bin/ruff format .` to apply formatting. Keep comments, docstrings and documentation in English. Russian prompts, replies and search fixtures are intentional.

If Docker BuildKit rejects a non-ASCII checkout path with an
`x-docker-expose-session-sharedkey` error, build each service separately
from the repository root. The following commands only build images.

```sh
for service in bot redactor minilm; do
  COMPOSE_BAKE=false docker compose build "$service" || break
done
```

For archive builds, use `COMPOSE_BAKE=false docker compose -f compose.archive.yaml --profile import build worker`
with the archive settings. Use `--no-build` on subsequent Compose startup after a successful build.

## Database changes

Include a migration for existing databases and update the fresh installation schema where appropriate. Test both paths using synthetic messages. Check that migrations run before code that depends on them.

The following commands create a disposable Compose project. Use a fresh project name to keep test data separate. The final command removes that project's volumes.

```sh
(
  set -eu
  export COMPOSE_PROJECT_NAME="librarian-check-$$"
  export CHAT_BOT_DB_PASSWORD="disposable-test-only"
  trap 'docker compose down -v' EXIT
  docker compose up -d --wait db
  for migration in db/migrations/*.sql; do
    docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U chat_bot -d chat_bot < "$migration"
  done
  docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U chat_bot -d chat_bot < db/checks/check.sql
)
```

## Pull requests

- Keep each change focused. Explain what changed and how you tested it.
- Add a regression test for bug fixes. For search changes, check source isolation and date boundaries.
- Document new settings in `.env.example` and the [README](README.md). Check both Compose configurations.
- Add user-visible changes to the Unreleased section of [CHANGELOG.md](CHANGELOG.md).
- Review the diff for credentials, invite links, real chat data and local logs before pushing.
