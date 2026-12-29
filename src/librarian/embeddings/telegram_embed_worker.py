"""Populate the local passage index from current, authorized search text."""

import json
import subprocess
import time

from src.librarian.embeddings import minilm
from src.librarian.settings import ROOT, group_id
from src.librarian.storage.database import psql


def process_batch(chat_id: int) -> bool:
    chat_id = int(chat_id)
    rows = json.loads(
        psql(f"""
        SELECT COALESCE(json_agg(pending), '[]')
        FROM (
            SELECT m.message_id, m.search_body, h.text_hash
            FROM messages m
            JOIN sources s ON s.chat_id = m.chat_id AND s.search_enabled
            CROSS JOIN LATERAL (
                SELECT encode(sha256(convert_to(m.search_body, 'UTF8')), 'hex') AS text_hash
            ) h
            WHERE m.chat_id = {chat_id} AND {minilm.ELIGIBLE}
              AND NOT EXISTS (
                SELECT FROM chat_passages e
                WHERE (e.chat_id, e.message_id, e.model, e.part)
                    = (m.chat_id, m.message_id, '{minilm.INDEX}', 0)
                  AND e.text_hash = h.text_hash)
            ORDER BY m.sent_at, m.message_id
            LIMIT 16
        ) pending;
    """)
    )
    if not rows:
        return False

    records = [
        dict(message_id=row["message_id"], text_hash=row["text_hash"], part=i, embedding=vector)
        for row in rows
        for i, vector in enumerate(minilm.encode(row["search_body"]))
    ]
    payload = json.dumps(records, allow_nan=False).encode().hex()
    # Lock and recheck after inference so a concurrent edit cannot resurrect old passages.
    psql(f"""
        WITH current_messages AS (
            SELECT m.message_id, r.text_hash, r.part, r.embedding
            FROM jsonb_to_recordset(convert_from(decode('{payload}', 'hex'), 'UTF8')::jsonb)
                AS r(message_id bigint, text_hash text, part integer, embedding jsonb)
            JOIN messages m USING (message_id)
            JOIN sources s ON s.chat_id = m.chat_id AND s.search_enabled
            WHERE m.chat_id = {chat_id} AND {minilm.ELIGIBLE}
              AND r.text_hash = encode(sha256(convert_to(m.search_body, 'UTF8')), 'hex')
            FOR UPDATE OF m
        )
        INSERT INTO chat_passages (chat_id, message_id, model, part, text_hash, embedding)
        SELECT {chat_id}, message_id, '{minilm.INDEX}', part, text_hash, embedding::text::vector
        FROM current_messages
        ON CONFLICT (chat_id, message_id, model, part) DO UPDATE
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
        except (minilm.ModelError, OSError, subprocess.CalledProcessError) as error:
            print(f"Embedding worker: {type(error).__name__}. Retrying in {delay}s.", flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 60)


if __name__ == "__main__":
    try:
        psql((ROOT / "db/migrations/07-minilm.sql").read_text())
        run(group_id())
    except KeyboardInterrupt:
        pass
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit("Could not initialize the embedding worker database.") from None
