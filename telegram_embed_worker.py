"""Fill missing or stale embeddings for messages received from the test group."""

import json
import subprocess
import time

from database import psql
from embeddings import DIMENSIONS, MODEL, EmbeddingError, RateLimited, embed
from settings import ROOT, group_id


def process_batch(chat_id):
    rows = json.loads(
        psql(f"""
        SELECT COALESCE(json_agg(pending), '[]')
        FROM (
            SELECT m.message_id, m.body, h.text_hash
            FROM messages m
            CROSS JOIN LATERAL (
                SELECT encode(sha256(convert_to(m.body, 'UTF8')), 'hex') AS text_hash
            ) h
            LEFT JOIN message_embeddings e
                ON (e.chat_id, e.message_id, e.model) = (m.chat_id, m.message_id, '{MODEL}')
            WHERE m.chat_id = {chat_id} AND m.telegram_revision IS NOT NULL AND m.body <> ''
              AND (e.text_hash IS DISTINCT FROM h.text_hash
                   OR vector_dims(e.embedding) <> {DIMENSIONS})
            ORDER BY m.sent_at, m.message_id
            LIMIT 16
        ) pending;
    """)
    )
    if not rows:
        return False

    vectors = embed([row["body"] for row in rows], input_type="document")
    records = [
        {"message_id": row["message_id"], "text_hash": row["text_hash"], "embedding": vector}
        for row, vector in zip(rows, vectors, strict=True)
    ]
    payload = json.dumps(records, allow_nan=False).encode().hex()
    psql(f"""
        WITH current_messages AS (
            SELECT m.message_id, r.text_hash, r.embedding
            FROM jsonb_to_recordset(convert_from(decode('{payload}', 'hex'), 'UTF8')::jsonb)
                AS r(message_id bigint, text_hash text, embedding jsonb)
            JOIN messages m USING (message_id)
            WHERE m.chat_id = {chat_id}
              AND r.text_hash = encode(sha256(convert_to(m.body, 'UTF8')), 'hex')
            FOR UPDATE OF m
        )
        INSERT INTO message_embeddings (chat_id, message_id, model, text_hash, embedding)
        SELECT {chat_id}, message_id, '{MODEL}', text_hash, embedding::text::vector
        FROM current_messages
        ON CONFLICT (chat_id, message_id, model) DO UPDATE
        SET text_hash = EXCLUDED.text_hash, embedding = EXCLUDED.embedding;
    """)
    return True


def run(chat_id):
    delay = 5
    while True:
        try:
            if not process_batch(chat_id):
                time.sleep(5)
            delay = 5
        except (EmbeddingError, OSError, subprocess.CalledProcessError) as error:
            if isinstance(error, RateLimited):
                delay = error.seconds
            reason = str(error) if isinstance(error, EmbeddingError) else type(error).__name__
            print(f"Embedding worker: {reason} Retrying in {delay}s.", flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 60)


if __name__ == "__main__":
    try:
        psql((ROOT / "db/migrations/04-telegram-ingestion.sql").read_text())
        run(group_id())
    except KeyboardInterrupt:
        pass
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit("Could not initialize the embedding worker database.") from None
