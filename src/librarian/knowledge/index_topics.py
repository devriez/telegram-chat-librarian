"""Populate the public query index explicitly, outside Telegram request handling."""

import time

from src.librarian.embeddings.embeddings import request_vectors
from src.librarian.knowledge import MODEL
from src.librarian.knowledge.topics import TOPICS
from src.librarian.storage.database import connect
from src.librarian.usage.embedding_usage import RateLimited


def sync_topics(db) -> int:
    current = dict(
        db.execute("SELECT topic_id, phrase FROM public_topic_vectors WHERE model=%s", (MODEL,))
    )
    pending = [(i, text) for i, text in TOPICS.items() if current.get(i) != text]
    rows = []
    for offset in range(0, len(pending), 32):
        batch = pending[offset : offset + 32]
        for attempt in range(4):
            try:
                vectors = request_vectors([text for _, text in batch], "query", model=MODEL)
                break
            except RateLimited as error:
                if attempt == 3:
                    raise
                time.sleep(error.seconds)
        rows.extend(
            (i, text, MODEL, str(vector)) for (i, text), vector in zip(batch, vectors, strict=True)
        )
    if rows:
        with db.transaction(), db.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO public_topic_vectors (topic_id, phrase, model, embedding)
                VALUES (%s,%s,%s,%s::vector)
                ON CONFLICT (topic_id) DO UPDATE SET phrase=excluded.phrase,
                model=excluded.model, embedding=excluded.embedding
            """,
                rows,
            )
    return len(rows)


if __name__ == "__main__":
    with connect() as db:
        print("Topics encoded", sync_topics(db))
