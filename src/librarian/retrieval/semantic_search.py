"""Search local MiniLM passages and PostgreSQL keyword matches."""

import argparse
import json
import re
import sys
from datetime import datetime
from subprocess import CalledProcessError

from src.librarian import glossary
from src.librarian.embeddings import minilm
from src.librarian.privacy.local_redactor import clean
from src.librarian.privacy.redaction import RedactionError
from src.librarian.retrieval import archive_d
from src.librarian.storage.database import psql

MIN_SIMILARITY = 0.45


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
        columns += ", author_name, author_key"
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
    chat_id,
    query,
    since=None,
    until=None,
    *,
    hybrid=True,
    min_similarity=MIN_SIMILARITY,
    include_authors=False,
    log_prefix="",
    archive_preview=False,
):
    query = validate_search(query, since, until)
    if not 0 <= float(min_similarity) <= 1:
        raise ValueError("Invalid similarity threshold")
    query = glossary.normalize(chat_id, query, psql)
    try:
        vectors = minilm.encode(query)
    except minilm.ModelError:
        if not hybrid:
            raise
        vectors = []
        print(f"{log_prefix}Search: local keywords only", file=sys.stderr, flush=True)
    parameters = (
        json.dumps(
            {
                "chat_id": chat_id,
                "since_at": since,
                "until_at": until,
                "embedding": vectors,
                "query": query,
            },
            allow_nan=False,
        )
        .encode("utf-8")
        .hex()
    )
    author_column = ", m.author_name, m.author_key" if include_authors else ""
    final_query = """
        SELECT COALESCE(json_agg(ranked ORDER BY similarity DESC, sent_at DESC,
                                 message_id DESC), '[]') FROM ranked;
    """
    use_d = archive_preview and hybrid and bool(vectors)
    if hybrid:
        final_query = f"""
        , lexical AS (
            SELECT l.message_id, l.score
            FROM parameters p
            CROSS JOIN LATERAL search_messages(p.chat_id, p.query, p.since_at, p.until_at) l
        ), anchors AS (
            SELECT COALESCE(l.message_id, r.message_id) AS message_id, l.score, r.similarity
            FROM lexical l FULL JOIN (
                SELECT * FROM ranked ORDER BY similarity DESC, sent_at DESC, message_id DESC LIMIT 10
            ) r
              ON l.message_id = r.message_id
            WHERE l.message_id IS NOT NULL OR r.similarity >= {float(min_similarity)}
            ORDER BY (l.score IS NOT NULL) DESC, l.score DESC NULLS LAST,
                     r.similarity DESC NULLS LAST, message_id
            LIMIT 10
        )"""
        if use_d:
            final_query += archive_d.selection(query, min_similarity, include_authors)
        else:
            final_query += f""", neighbors AS (
            SELECT hit.reply_to_message_id AS message_id
            FROM anchors a JOIN eligible hit USING (message_id)
            WHERE hit.reply_to_message_id IS NOT NULL
            UNION
            SELECT child.message_id FROM anchors a
            JOIN eligible child ON child.reply_to_message_id = a.message_id
        ), related AS (
            SELECT m.message_id FROM neighbors n JOIN eligible m USING (message_id)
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
        ), eligible AS {"MATERIALIZED" if use_d else "NOT MATERIALIZED"} (
            SELECT m.chat_id, m.message_id, m.body, m.search_body, m.sent_at, m.topic_id, m.reply_to_message_id{author_column}
            FROM parameters p
            JOIN messages m ON m.chat_id = {int(chat_id)}
            JOIN sources s ON s.chat_id = m.chat_id AND s.search_enabled
            WHERE {minilm.ELIGIBLE} AND (p.since_at IS NULL OR m.sent_at >= p.since_at)
              AND (p.until_at IS NULL OR m.sent_at < p.until_at)
        ), query_vectors AS MATERIALIZED (
            SELECT v.value::text::vector(384) AS embedding
            FROM parameters p CROSS JOIN LATERAL jsonb_array_elements(p.embedding) v(value)
        ), current_vectors AS NOT MATERIALIZED (
            {archive_d.vectors()}
        ), ranked AS (
            SELECT m.message_id, m.body, m.sent_at, m.reply_to_message_id,
                   sim.similarity
            FROM eligible m JOIN (
                SELECT e.message_id,max(1 - (e.embedding <=> q.embedding)) AS similarity
                FROM current_vectors e CROSS JOIN query_vectors q
                GROUP BY e.message_id
            ) sim USING(message_id)
            ORDER BY sim.similarity DESC, m.sent_at DESC, m.message_id DESC
            {"" if use_d else "LIMIT 10"}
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
        results = search(
            args.chat_id, clean(args.query).searchable, args.since, args.until, hybrid=args.hybrid
        )
    except (minilm.ModelError, RedactionError, ValueError, OSError) as error:
        raise SystemExit(str(error)) from None
    except CalledProcessError:
        raise SystemExit("Postgres command failed. See the Docker or psql error above.") from None
    print(json.dumps(results, ensure_ascii=False, indent=2))
