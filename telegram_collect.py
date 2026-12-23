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

from database import psql
from settings import ROOT, group_id, setting


def store_message(update, chat_id):
    message = update.get("edited_message") or update.get("message") or {}
    chat = message.get("chat", {})
    if chat.get("id") != chat_id or chat.get("type") not in {"group", "supergroup"}:
        return
    body = message.get("text") or message.get("caption")
    if not body or not body.strip():
        # A media edit can remove an existing caption.
        if "edited_message" not in update:
            return
        body = ""
    sender_chat = message.get("sender_chat")
    sender = message.get("from", {})
    author = sender_chat or sender
    name = author.get("title") or " ".join(
        author[key] for key in ("first_name", "last_name") if author.get(key)
    )
    row = {
        "chat_id": chat_id,
        "title": chat.get("title") or str(chat_id),
        "message_id": message["message_id"],
        "body": body,
        "author_id": author.get("id"),
        "author_name": name or author.get("username"),
        "sent_at": message["date"],
        "revision": message.get("edit_date", message["date"]),
        "update_id": update["update_id"],
        "reply_to_message_id": message.get("reply_to_message", {}).get("message_id"),
        "topic_id": message.get("message_thread_id") if message.get("is_topic_message") else None,
    }
    payload = json.dumps(row).encode().hex()
    psql(f"""
        WITH incoming AS (
            SELECT * FROM jsonb_to_record(
                convert_from(decode('{payload}', 'hex'), 'UTF8')::jsonb
            ) AS r(chat_id bigint, title text, message_id bigint, body text,
                   author_id bigint, author_name text, sent_at bigint, revision bigint,
                   update_id bigint, reply_to_message_id bigint, topic_id bigint)
        ), source AS (
            INSERT INTO sources (chat_id, title, search_enabled)
            SELECT chat_id, title, true FROM incoming
            ON CONFLICT (chat_id) DO NOTHING
        )
        INSERT INTO messages (chat_id, message_id, body, author_id, author_name, sent_at,
                              reply_to_message_id, topic_id, telegram_revision, telegram_update_id)
        SELECT chat_id, message_id, body, author_id, author_name, to_timestamp(sent_at),
               reply_to_message_id, topic_id, revision, update_id
        FROM incoming
        ON CONFLICT (chat_id, message_id) DO UPDATE
        SET body = EXCLUDED.body, author_id = EXCLUDED.author_id,
            author_name = EXCLUDED.author_name, sent_at = EXCLUDED.sent_at,
            reply_to_message_id = EXCLUDED.reply_to_message_id, topic_id = EXCLUDED.topic_id,
            telegram_revision = EXCLUDED.telegram_revision,
            telegram_update_id = EXCLUDED.telegram_update_id
        WHERE messages.telegram_revision IS NULL
           OR (messages.telegram_revision, messages.telegram_update_id)
              < (EXCLUDED.telegram_revision, EXCLUDED.telegram_update_id);
    """)


def collect(chat_id, *, answer=False, embeddings=False):
    token = setting("TELEGRAM_COLLECTOR_TOKEN")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise SystemExit("Set TELEGRAM_COLLECTOR_TOKEN in the environment or project .env.")
    psql((ROOT / "db/migrations/04-telegram-ingestion.sql").read_text())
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
                store_message(update, chat_id)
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
