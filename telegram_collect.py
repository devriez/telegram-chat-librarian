"""Receive new messages and edits from one Telegram test group."""

import argparse
import hmac
import json
import os
import re
import subprocess
import time
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from database import psql
from local_redactor import clean
from nym_small import MODEL_REVISION
from redaction import RULE_REVISION, RedactionError
from settings import DATA_DIR, ROOT, group_id, setting


def author_secret() -> bytes:
    DATA_DIR.mkdir(mode=0o700, exist_ok=True)
    path = DATA_DIR / "author.secret"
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


def store_message(update, chat_id, secret: bytes, *, username=""):
    message = update.get("edited_message") or update.get("message") or {}
    chat = message.get("chat", {})
    if chat.get("id") != chat_id or chat.get("type") not in {"group", "supergroup"}:
        return
    body = message.get("text") or message.get("caption")
    # Route mentions before redaction removes the bot handle. Never index a question.
    if username and re.search(rf"(?<![\w@])@{re.escape(username)}(?!\w)", body or "", re.I):
        body = ""
    if not body or not body.strip():
        if "edited_message" not in update:
            return
        body = ""
    sender = message.get("sender_chat") or message.get("from", {})
    author = sender.get("id")
    author_key = None
    if author is not None:
        author_key = hmac.digest(secret, f"{chat_id}:{author}".encode(), "sha256").hex()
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
        return
    if "edited_message" in update:
        # Invalidate the old version even if inference hangs or the process crashes.
        _write(row, "pending")
    try:
        result = clean(body)
    except RedactionError:
        _write(row, "failed")
        print("Message withheld after redaction failure.", flush=True)
        return
    if result.searchable:
        _write(row, "clean", result.masked, result.searchable)
    else:
        _write(row, "empty")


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


def collect(chat_id, *, answer=False, embeddings=False):
    token = setting("TELEGRAM_COLLECTOR_TOKEN")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise SystemExit("Set TELEGRAM_COLLECTOR_TOKEN in the environment or project .env.")
    psql((ROOT / "db/migrations/04-telegram-ingestion.sql").read_text())
    psql((ROOT / "db/migrations/06-redaction.sql").read_text())
    psql((ROOT / "db/migrations/07-minilm.sql").read_text())
    secret = author_secret()
    replies = None
    if answer:
        from telegram_reply import TelegramReplies

        psql((ROOT / "db/migrations/05-telegram-replies.sql").read_text())
        replies = TelegramReplies(token, chat_id, setting)
        print(
            f"Bot @{replies.username} | PID={os.getpid()} | agent=python | reasoning={replies.reasoning_effort} | timings=on",
            flush=True,
        )
    if embeddings:
        from telegram_embed_worker import run

        worker = Thread(target=run, args=(chat_id,), name="embeddings", daemon=True)
        worker.start()
        print("Embedding worker started.", flush=True)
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
                    "allowed_updates": ["message", "edited_message"],
                }
            ).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=35) as response:
                updates = json.load(response)["result"]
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
                store_message(update, chat_id, secret, username=replies.username if replies else "")
            except (OSError, subprocess.CalledProcessError):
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
