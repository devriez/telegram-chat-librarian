"""Receive new messages and edits from one Telegram test group."""

import argparse
import json
import os
import re
import subprocess
import time
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from src.librarian.dialogue.dialogue import replies_to_bot
from src.librarian.privacy import withdrawals
from src.librarian.privacy.local_redactor import clean
from src.librarian.privacy.nym_small import MODEL_REVISION
from src.librarian.privacy.redaction import RULE_REVISION, RedactionError
from src.librarian.privacy.withdrawals import author_digest
from src.librarian.settings import DATA_DIR, ROOT, group_id, setting
from src.librarian.storage.database import psql
from src.librarian.telegram.archive_preview import ArchivePreview
from src.librarian.telegram.health import Progress
from src.librarian.usage import activity


def author_secret() -> bytes:
    DATA_DIR.mkdir(mode=0o700, exist_ok=True)
    path = DATA_DIR / "author.secret"
    if not path.exists() and any((DATA_DIR / "withdrawals").glob("*.json")):
        raise SystemExit("Restore the existing author secret before starting")
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "wb") as stream:
            stream.write(os.urandom(32))
    key = path.read_bytes()
    if len(key) != 32:
        raise SystemExit("Invalid author secret")
    return key


def store_message(update, chat_id, secret: bytes, *, username="", cutoffs=None) -> bool:
    message = update.get("edited_message") or update.get("message") or {}
    chat = message.get("chat", {})
    if chat.get("id") != chat_id or chat.get("type") not in {"group", "supergroup"}:
        return False
    body = message.get("text") or message.get("caption")
    # Route mentions before redaction removes the bot handle. Never index a question.
    if (
        replies_to_bot(message, username)
        or username
        and re.search(rf"(?<![\w@])@{re.escape(username)}(?!\w)", body or "", re.I)
    ):
        body = ""
    if not body or not body.strip():
        if "edited_message" not in update:
            return False
        body = ""
    sender = message.get("sender_chat") or message.get("from", {})
    author = sender.get("id")
    author_key = None
    if author is not None:
        author_key = author_digest(secret, chat_id, author)
        if cutoffs and not withdrawals.permits(cutoffs, author_key, message["date"]):
            return False
    row = {
        "chat_id": chat_id,
        "message_id": message["message_id"],
        "author_key": author_key,
        "model": MODEL_REVISION,
        "rules": RULE_REVISION,
        "sent_at": message["date"],
        "revision": message.get("edit_date", message["date"]),
        "update_id": update["update_id"],
        "reply_to_message_id": message.get("reply_to_message", {}).get("message_id"),
        "topic_id": message.get("message_thread_id") if message.get("is_topic_message") else None,
    }
    if not body:
        _write(row, "empty")
        return True
    if "edited_message" in update:
        # Invalidate the old version even if inference hangs or the process crashes.
        _write(row, "pending")
    try:
        result = clean(body)
    except RedactionError:
        _write(row, "failed")
        print("Message withheld after redaction failure.", flush=True)
        return True
    if result.searchable:
        _write(row, "clean", result.masked, result.searchable)
    else:
        _write(row, "empty")
    return True


def _write(row, status, body="", search_body=""):
    payload = (
        json.dumps(dict(row, status=status, body=body, search_body=search_body)).encode().hex()
    )
    psql(f"""
        WITH incoming AS (
            SELECT * FROM jsonb_to_record(
                convert_from(decode('{payload}', 'hex'), 'UTF8')::jsonb
            ) AS r(chat_id bigint, message_id bigint, body text, search_body text,
                   author_key text, status text, model text, rules text,
                   sent_at bigint, revision bigint, update_id bigint,
                   reply_to_message_id bigint, topic_id bigint)
        ), source AS (
            INSERT INTO sources (chat_id, title, search_enabled)
            SELECT chat_id, chat_id::text, true FROM incoming
            ON CONFLICT (chat_id) DO NOTHING
        ), changed AS (
            INSERT INTO messages (chat_id, message_id, body, search_body, author_key,
                redaction_status, redaction_model, redaction_rules, sent_at,
                reply_to_message_id, topic_id, telegram_revision, telegram_update_id)
            SELECT chat_id, message_id, body, search_body, author_key,
                   status, model, rules, to_timestamp(sent_at),
                   reply_to_message_id, topic_id, revision, update_id
            FROM incoming
            ON CONFLICT (chat_id, message_id) DO UPDATE
            SET body = EXCLUDED.body, search_body = EXCLUDED.search_body,
                author_key = EXCLUDED.author_key, author_id = NULL, author_name = NULL,
                redaction_status = EXCLUDED.redaction_status,
                redaction_model = EXCLUDED.redaction_model, redaction_rules = EXCLUDED.redaction_rules,
                sent_at = EXCLUDED.sent_at, reply_to_message_id = EXCLUDED.reply_to_message_id,
                topic_id = EXCLUDED.topic_id, telegram_revision = EXCLUDED.telegram_revision,
                telegram_update_id = EXCLUDED.telegram_update_id
            WHERE messages.telegram_revision IS NULL
               OR (messages.telegram_revision, messages.telegram_update_id)
                  < (EXCLUDED.telegram_revision, EXCLUDED.telegram_update_id)
               OR ((messages.telegram_revision, messages.telegram_update_id)
                   = (EXCLUDED.telegram_revision, EXCLUDED.telegram_update_id)
                   AND messages.redaction_status IN ('pending', 'failed', 'legacy'))
            RETURNING chat_id, message_id
        ), removed_passages AS (
            DELETE FROM chat_passages e USING changed c
            WHERE (e.chat_id, e.message_id) = (c.chat_id, c.message_id)
        )
        DELETE FROM message_embeddings e USING changed c
        WHERE (e.chat_id, e.message_id) = (c.chat_id, c.message_id);
    """)


def live_d_enabled(chat_id: int, preview: ArchivePreview | None) -> bool:
    # Bind the opt-in to a single destination, even if the environment changes.
    try:
        destination = (DATA_DIR / "live-d.chat").read_text().strip()
    except FileNotFoundError:
        return False
    if preview or destination != str(chat_id):
        raise ValueError("Check the live D destination and archive preview settings")
    return True


def collect(chat_id, *, answer=False, embeddings=False):
    token = setting("TELEGRAM_COLLECTOR_TOKEN")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise SystemExit("Set TELEGRAM_COLLECTOR_TOKEN in the environment or project .env.")
    psql((ROOT / "db/migrations/04-telegram-ingestion.sql").read_text())
    psql((ROOT / "db/migrations/06-redaction.sql").read_text())
    psql((ROOT / "db/migrations/07-minilm.sql").read_text())
    psql((ROOT / "db/migrations/08-glossary.sql").read_text())
    psql((ROOT / "db/migrations/09-knowledge.sql").read_text())
    psql((ROOT / "db/migrations/11-topic-vectors.sql").read_text())
    preview = ArchivePreview.load(DATA_DIR, chat_id) if answer else None
    paused = (DATA_DIR / "replies.paused").exists()
    answer = answer and not paused
    if paused:
        print("Answers and automatic glossary updates paused.", flush=True)
    live_d = live_d_enabled(chat_id, preview)
    if live_d and not (DATA_DIR / "author.secret").is_file():
        raise SystemExit("Restore the group author key before enabling D")
    secret = author_secret()
    with withdrawals.ledger(DATA_DIR, chat_id, secret, initialize=not live_d) as cutoffs:
        if cutoffs:
            psql(withdrawals.purge_sql(chat_id, cutoffs))
    from src.librarian.answers.telegram_reply import telegram
    from src.librarian.telegram.telegram_menu import Menu

    activity_path = DATA_DIR / "activity.sqlite3"
    activity.cleanup(activity_path, cutoffs)
    if preview:
        with withdrawals.ledger(DATA_DIR, preview.source, secret) as exclusions:
            if exclusions:
                psql(withdrawals.purge_sql(preview.source, exclusions))
    progress = Progress(DATA_DIR / "collector-health.json")
    replies = None
    if answer:
        from src.librarian.answers.universal_agent import UniversalAgent
        from src.librarian.usage import daily

        psql((ROOT / "db/migrations/05-telegram-replies.sql").read_text())
        activity_socket = DATA_DIR / "activity.sock"
        replies = UniversalAgent(token, chat_id, setting, preview=preview)
        replies.live_d = live_d
        replies.daily = daily.Daily(secret, chat_id, preview=bool(preview))
        if live_d:
            print("Group search D enabled.", flush=True)
        if preview:
            print("Owner-only archive preview enabled.", flush=True)
        replies.progress = progress
        if activity_socket.is_socket():
            replies.activity = activity.Activity(
                activity_path,
                secret,
                chat_id,
                lambda user, windows: activity.notify(activity_socket, user, windows),
            )
            print("Activity alerts enabled.", flush=True)
        print(
            f"Bot @{replies.username} | PID={os.getpid()} | agent=python | reasoning={replies.reasoning_effort} | timings=on",
            flush=True,
        )

    menu = Menu(
        lambda method, payload: telegram(token, method, payload),
        chat_id,
        secret,
        replies.username if replies else telegram(token, "getMe", {})["username"],
        archive=preview.source if preview else None,
        private=bool(replies and replies.private_enabled),
        answers=answer,
        activity_alerts=bool(replies and replies.activity),
    )
    menu.register()
    if embeddings:
        from src.librarian.embeddings.telegram_embed_worker import run

        worker = Thread(target=run, args=(chat_id,), name="embeddings", daemon=True)
        worker.start()
        print("Embedding worker started.", flush=True)
    if not paused and setting("GLOSSARY_AUTO") == "1":
        from src.librarian.glossary.update import schedule

        Thread(target=schedule, args=(chat_id,), name="glossary", daemon=True).start()

    def change(key, cutoff, mode, *, archive_key=None):
        nonlocal cutoffs
        from contextlib import nullcontext

        from src.librarian.glossary import dictionary

        with replies.delivery_lock if replies else nullcontext():
            if replies:
                replies.invalidate()
            if preview and archive_key and mode in ("out", "del"):
                # The archive is static. Preserve any independent pause on its live group.
                try:
                    with withdrawals.ledger(
                        DATA_DIR, preview.source, secret, (archive_key, cutoff, "del")
                    ) as exclusions:
                        psql(withdrawals.purge_sql(preview.source, exclusions))
                except (OSError, ValueError, subprocess.CalledProcessError):
                    raise SystemExit("Archive privacy cleanup pending.") from None
            with withdrawals.ledger(DATA_DIR, chat_id, secret, (key, cutoff, mode)) as cutoffs:
                if replies:
                    replies.daily.forget(key)
                if replies and replies.activity:
                    replies.activity.forget(key)
                else:
                    activity.cleanup(activity_path, cutoffs)
                dictionary.cache_clear()
                try:
                    psql(withdrawals.purge_sql(chat_id, cutoffs))
                except (OSError, subprocess.CalledProcessError):
                    # The ledger is durable. Restart and replay before accepting more queries.
                    raise SystemExit("Privacy cleanup pending. Restart the collector.") from None

    offset = 0
    print(f"Waiting for Telegram messages from group {chat_id}.", flush=True)
    while True:
        if embeddings and not worker.is_alive():
            raise SystemExit("Embedding worker stopped unexpectedly.")
        request = Request(
            f"https://api.telegram.org/bot{token}/getUpdates",
            data=json.dumps(
                {
                    "offset": offset,
                    "timeout": 25,
                    "allowed_updates": ["message", "edited_message", "callback_query"],
                }
            ).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=35) as response:
                updates = json.load(response)["result"]
                if not isinstance(updates, list):
                    raise ValueError("Invalid Telegram update batch")
            progress.polled()
        except HTTPError as error:
            if error.code == 409:
                raise SystemExit(
                    "Telegram reports a conflicting poller or an active webhook."
                ) from None
            if error.code in {401, 403, 404}:
                raise SystemExit(
                    f"Telegram rejected the collector credentials (HTTP {error.code})."
                ) from None
            delay = 5
            if error.code == 429:
                try:
                    delay = max(delay, int(json.load(error)["parameters"]["retry_after"]))
                except (KeyError, ValueError, TypeError):
                    pass
            print(f"Telegram returned HTTP {error.code}. Retrying in {delay}s.", flush=True)
            time.sleep(delay)
            continue
        except (URLError, TimeoutError, ValueError, KeyError):
            print("Telegram update request failed. Retrying in 5s.", flush=True)
            time.sleep(5)
            continue
        for update in updates:
            if replies is not None and "message" in update:
                print(f"Telegram received update {update['update_id']}", flush=True)
            try:
                username = menu.username
                message = update.get("message", {})
                if menu.handle(update, change, cutoffs):
                    offset = update["update_id"] + 1
                    continue
                incoming = update.get("edited_message") or message
                sender = incoming.get("from", {}).get("id")
                if sender and not withdrawals.permits(
                    cutoffs, author_digest(secret, chat_id, sender), incoming["date"]
                ):
                    offset = update["update_id"] + 1
                    continue
                if store_message(update, chat_id, secret, username=username, cutoffs=cutoffs):
                    progress.storage(True)
            except (OSError, subprocess.CalledProcessError):
                progress.storage(False)
                print("Postgres write failed. Retrying unconfirmed updates in 5s.", flush=True)
                time.sleep(5)
                break
            if replies is not None:
                try:
                    replies.handle(update)
                except (OSError, subprocess.CalledProcessError):
                    print("Could not claim Telegram update. Retrying in 5s.", flush=True)
                    time.sleep(5)
                    break
            offset = update["update_id"] + 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reply", action="store_true", help="Enable history answers")
    parser.add_argument(
        "--embeddings", action="store_true", help="Run the embedding worker in the background"
    )
    args = parser.parse_args()
    try:
        collect(group_id(), answer=args.reply, embeddings=args.embeddings)
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError):
        raise SystemExit(
            "Could not initialize the Telegram collector or Telegram answers."
        ) from None
