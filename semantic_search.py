"""Search stored Voyage embeddings for a query."""

import argparse
import json
import re
import sys
from datetime import datetime
from subprocess import CalledProcessError

from database import psql
from embedding_usage import RateLimited
from embeddings import DIMENSIONS, MODEL, EmbeddingError, embed


def validate_search(query, since=None, until=None):
    query = query.strip()
    if not query:
        raise ValueError("Provide a search phrase.")
    bounds = []
    for value in (since, until):
        if value is None:
            bounds.append(None)
            continue
        timestamp = datetime.fromisoformat(value)
        if timestamp.utcoffset() is None:
            raise ValueError("Use timestamps with a timezone, such as 2026-12-04T00:00:00Z.")
        bounds.append(timestamp)
    start, end = bounds
    if start is not None and end is not None and start >= end:
        raise ValueError("since must be earlier than until.")
    return query


def read_message(chat_id, message, *, include_author=False):
    """Read one message in the configured source, subject to search_enabled."""
    chat_id = int(chat_id)
    reference = message.strip()
    link = re.fullmatch(r"https://t\.me/c/([0-9]+)/([0-9]+)", reference)
    if link:
        chat_segment, reference = link.groups()
        if not str(chat_id).startswith("-100") or chat_segment != str(chat_id).removeprefix("-100"):
            return None
    if not re.fullmatch(r"[0-9]{1,19}", reference):
        raise ValueError("Provide a numeric message ID or a t.me/c message link.")
    message_id = int(reference)
    if not 0 < message_id <= 2**63 - 1:
        raise ValueError("Message ID is out of range.")
    columns = "chat_id, message_id, body, sent_at, reply_to_message_id"
    if include_author:
        columns += ", author_name"
    return json.loads(
        psql(f"""
        SELECT COALESCE(row_to_json(result)::text, 'null')
        FROM (SELECT 1) AS request
        LEFT JOIN LATERAL (
            SELECT {columns}
            FROM get_message({chat_id}, {message_id})
        ) AS result ON true;
        """)
    )


def search(
    chat_id, query, since=None, until=None, *, hybrid=False, include_authors=False, log_prefix=""
):
    vector = None
    try:
        (vector,) = embed([query], input_type="query")
    except EmbeddingError as error:
        if not hybrid:
            raise
        reason = (
            f"{error}, retry in {error.seconds}s"
            if isinstance(error, RateLimited)
            else type(error).__name__
        )
        print(f"{log_prefix}Search: keyword only ({reason})", file=sys.stderr, flush=True)
    parameters = (
        json.dumps(
            {
                "chat_id": chat_id,
                "since_at": since,
                "until_at": until,
                "embedding": vector,
                "query": query,
            },
            allow_nan=False,
        )
        .encode("utf-8")
        .hex()
    )
    author_column = ", m.author_name" if include_authors else ""
    final_query = """
        SELECT COALESCE(json_agg(ranked ORDER BY similarity DESC, sent_at DESC,
                                 message_id DESC), '[]') FROM ranked;
    """
    if hybrid:
        final_query = f"""
        , lexical AS (
            SELECT l.message_id, l.score
            FROM parameters p
            CROSS JOIN LATERAL search_messages(p.chat_id, p.query, p.since_at, p.until_at) l
        ), anchors AS (
            SELECT COALESCE(l.message_id, r.message_id) AS message_id, l.score, r.similarity
            FROM lexical l FULL JOIN ranked r
              ON l.message_id = r.message_id AND r.similarity >= 0.45
            WHERE l.message_id IS NOT NULL OR r.similarity >= 0.45
            ORDER BY (l.score IS NOT NULL) DESC, l.score DESC NULLS LAST,
                     r.similarity DESC NULLS LAST, message_id
            LIMIT 10
        ), related AS (
            SELECT DISTINCT m.message_id
            FROM anchors a
            JOIN eligible hit ON hit.message_id = a.message_id
            JOIN eligible m ON m.message_id = hit.reply_to_message_id
                            OR m.reply_to_message_id = hit.message_id
            WHERE NOT EXISTS (SELECT 1 FROM anchors x WHERE x.message_id = m.message_id)
            ORDER BY m.message_id
            LIMIT 10
        ), results AS (
            SELECT m.message_id, m.body, m.sent_at, m.reply_to_message_id,
                   a.score, a.similarity, false AS related{author_column}
            FROM anchors a JOIN eligible m USING (message_id)
            UNION ALL
            SELECT m.message_id, m.body, m.sent_at, m.reply_to_message_id,
                   NULL, NULL, true{author_column}
            FROM related r JOIN eligible m USING (message_id)
        )
        SELECT COALESCE(json_agg(results ORDER BY related, score DESC NULLS LAST,
                                 similarity DESC NULLS LAST, message_id), '[]')
        FROM results;
        """
    result = psql(f"""
        WITH parameters AS (
            SELECT * FROM jsonb_to_record(
                convert_from(decode('{parameters}', 'hex'), 'UTF8')::jsonb
            ) AS p(chat_id bigint, since_at timestamptz, until_at timestamptz,
                   embedding jsonb, query text)
        ), eligible AS (
            SELECT m.chat_id, m.message_id, m.body, m.sent_at, m.reply_to_message_id{author_column}
            FROM parameters p
            JOIN messages m USING (chat_id)
            JOIN sources s ON s.chat_id = m.chat_id AND s.search_enabled
            WHERE (p.since_at IS NULL OR m.sent_at >= p.since_at)
              AND (p.until_at IS NULL OR m.sent_at < p.until_at)
        ), ranked AS (
            SELECT m.message_id, m.body, m.sent_at, m.reply_to_message_id,
                   1 - (e.embedding <=> p.embedding::text::vector) AS similarity
            FROM parameters p JOIN eligible m USING (chat_id)
            JOIN message_embeddings e
              ON e.chat_id = m.chat_id AND e.message_id = m.message_id
            WHERE p.embedding IS NOT NULL AND e.model = '{MODEL}'
              AND vector_dims(e.embedding) = {DIMENSIONS}
              AND e.text_hash = encode(sha256(convert_to(m.body, 'UTF8')), 'hex')
            ORDER BY similarity DESC, m.sent_at DESC, m.message_id DESC
            LIMIT 10
        )
        {final_query}
    """)
    return json.loads(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chat_id", type=int)
    parser.add_argument("query")
    parser.add_argument("--since", help="Inclusive ISO 8601 timestamp")
    parser.add_argument("--until", help="Exclusive ISO 8601 timestamp")
    parser.add_argument("--hybrid", action="store_true", help="Combine keyword and vector results")
    args = parser.parse_args()
    try:
        results = search(args.chat_id, args.query, args.since, args.until, hybrid=args.hybrid)
    except (EmbeddingError, OSError) as error:
        raise SystemExit(str(error)) from None
    except CalledProcessError:
        raise SystemExit("Postgres command failed. See the Docker or psql error above.") from None
    print(json.dumps(results, ensure_ascii=False, indent=2))
