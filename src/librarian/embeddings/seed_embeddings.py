"""Store Voyage embeddings for the synthetic messages from db/fixtures/02-fixtures.sql."""

import json
import subprocess

from src.librarian.embeddings.embeddings import DIMENSIONS, MODEL, EmbeddingError, embed
from src.librarian.settings import ROOT
from src.librarian.storage.database import psql

FIXTURES = """
    SELECT chat_id, message_id, body,
           encode(sha256(convert_to(body, 'UTF8')), 'hex') AS text_hash
    FROM messages
    WHERE redaction_status = 'fixture' AND ((chat_id = -1002000000001 AND message_id BETWEEN 1 AND 20)
       OR (chat_id IN (-1002000000002, -1002000000003) AND message_id = 9))
"""


def seed():
    rows = json.loads(
        psql(f"""
        WITH fixtures AS ({FIXTURES})
        SELECT COALESCE(json_agg(f ORDER BY f.chat_id, f.message_id), '[]')
        FROM (
            SELECT fixtures.*, EXISTS (
                SELECT 1 FROM message_embeddings e
                WHERE e.chat_id = fixtures.chat_id AND e.message_id = fixtures.message_id
                  AND e.model = '{MODEL}' AND e.text_hash = fixtures.text_hash
                  AND vector_dims(e.embedding) = {DIMENSIONS}
            ) AS current
            FROM fixtures
        ) f;
    """)
    )
    if len(rows) != 22:
        raise RuntimeError(f"Expected 22 synthetic messages, found {len(rows)}.")

    pending = [row for row in rows if not row["current"]]
    if pending:
        migration = ROOT / "db/migrations/03-embedding-dimensions.sql"
        if (
            psql("""
            SELECT format_type(atttypid, atttypmod) FROM pg_attribute
            WHERE attrelid = 'message_embeddings'::regclass AND attname = 'embedding';
        """)
            != "vector"
        ):
            psql(migration.read_text(encoding="utf-8"))
        vectors = embed([row["body"] for row in pending], input_type="document")
        records = [
            {
                "chat_id": row["chat_id"],
                "message_id": row["message_id"],
                "text_hash": row["text_hash"],
                "embedding": vector,
            }
            for row, vector in zip(pending, vectors, strict=True)
        ]
        payload = json.dumps(records, allow_nan=False).encode("utf-8").hex()
        psql(f"""
            INSERT INTO message_embeddings (chat_id, message_id, model, text_hash, embedding)
            SELECT r.chat_id, r.message_id, '{MODEL}', r.text_hash, r.embedding::text::vector
            FROM jsonb_to_recordset(convert_from(decode('{payload}', 'hex'), 'UTF8')::jsonb)
                AS r(chat_id bigint, message_id bigint, text_hash text, embedding jsonb)
            JOIN messages m USING (chat_id, message_id)
            WHERE m.redaction_status = 'fixture' AND r.text_hash = encode(sha256(convert_to(m.body, 'UTF8')), 'hex')
            ON CONFLICT (chat_id, message_id, model) DO UPDATE
            SET text_hash = EXCLUDED.text_hash, embedding = EXCLUDED.embedding;
        """)

    count = int(
        psql(f"""
        WITH fixtures AS ({FIXTURES})
        SELECT count(*) FROM fixtures f
        JOIN message_embeddings e USING (chat_id, message_id)
        WHERE e.model = '{MODEL}' AND e.text_hash = f.text_hash
          AND vector_dims(e.embedding) = {DIMENSIONS};
    """)
    )
    if count != 22:
        raise RuntimeError(f"Expected 22 current embeddings, found {count}.")
    print(f"{MODEL}: verified {count}/22 embeddings in Postgres.")


if __name__ == "__main__":
    try:
        seed()
    except (EmbeddingError, OSError, RuntimeError) as error:
        raise SystemExit(str(error)) from None
    except subprocess.CalledProcessError:
        raise SystemExit("Postgres command failed. See the Docker or psql error above.") from None
