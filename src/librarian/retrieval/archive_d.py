"""Agent D for the owner-only archive. All comparisons share one SQL snapshot."""

import json
import re

from src.librarian.embeddings import minilm

STOP = set(
    "как где какой сколько кто когда чем для какую каком что какая какие куда каким была "
    "было были или после переписке они это чат чате pii".split()
)
MULTIPLE = re.compile(r"\b(?:все|разные|участник\w*|отзывы|примеры)\b", re.I)


def prefixes(text: str) -> list[str]:
    return sorted(
        {w[:4] for w in re.findall(r"[а-яёa-z0-9]+", text.lower()) if len(w) >= 3 and w not in STOP}
    )


def selection(query: str, threshold: float, authors: bool) -> str:
    """Extend eligible, ranked and anchors. Only selected evidence leaves PostgreSQL."""
    multiple = bool(MULTIPLE.search(query))
    # Keep text out of SQL literals, including the query prefixes.
    words = json.dumps(prefixes(query)).encode().hex()
    return f"""
    , terms AS (
        SELECT jsonb_array_elements_text(convert_from(decode('{words}', 'hex'),'UTF8')::jsonb) AS term
    ), matches AS MATERIALIZED (
        SELECT DISTINCT m.message_id, left(w,4) AS term
        FROM eligible m
        CROSS JOIN LATERAL regexp_split_to_table(lower(m.body),'[^а-яёa-z0-9]+') w
        WHERE length(w)>=3 AND left(w,4) IN (SELECT term FROM terms)
          AND w <> ALL(string_to_array('{" ".join(sorted(STOP))}', ' '))
    ), weights AS (
        SELECT term, ln(((SELECT count(*) FROM eligible)+1.0)/(count(message_id)+1)) AS weight
        FROM terms LEFT JOIN matches USING(term) GROUP BY term
    ), overlap_score AS (
        SELECT message_id, sum(weight)/nullif((SELECT sum(weight) FROM weights),0) AS value
        FROM matches JOIN weights USING(term) GROUP BY message_id
    ), scored AS (
        SELECT r.message_id, r.similarity+coalesce(o.value,0) AS score
        FROM ranked r LEFT JOIN overlap_score o USING(message_id)
        WHERE r.similarity >= {float(threshold)} OR r.message_id IN (SELECT message_id FROM anchors)
        UNION ALL
        SELECT a.message_id, coalesce(o.value,0) FROM anchors a
        LEFT JOIN overlap_score o USING(message_id) WHERE NOT EXISTS (SELECT FROM ranked r WHERE r.message_id=a.message_id)
    ), chosen AS MATERIALIZED (
        SELECT m.*, s.score FROM scored s JOIN eligible m USING(message_id)
        WHERE s.score >= (SELECT max(score) FROM scored)*{0.62 if multiple else 0.78}
        ORDER BY s.score DESC, message_id LIMIT {10 if multiple else 3}
    ), edges AS (
        SELECT a.message_id AS anchor, m.message_id
        FROM chosen a JOIN eligible m ON m.message_id=a.message_id
          OR m.message_id=a.reply_to_message_id OR m.reply_to_message_id=a.message_id
    ), candidates AS MATERIALIZED (
        SELECT a.message_id AS anchor, m.message_id, m.sent_at, m.topic_id, r.similarity
        FROM chosen a JOIN eligible m ON m.sent_at>a.sent_at
          AND m.sent_at<=a.sent_at+interval '8 minutes'
          AND m.topic_id IS NOT DISTINCT FROM a.topic_id
        JOIN ranked r ON r.message_id=m.message_id
        WHERE strpos(a.body,'?')>0 AND strpos(m.body,'?')=0
          AND m.reply_to_message_id IS NULL
          AND NOT EXISTS (SELECT FROM eligible c WHERE c.reply_to_message_id=a.message_id)
    ), pairs AS (
        SELECT c.anchor,c.message_id,q.message_id AS opener
        FROM candidates c JOIN eligible q ON q.sent_at<c.sent_at
          AND q.sent_at>=c.sent_at-interval '8 minutes'
          AND q.topic_id IS NOT DISTINCT FROM c.topic_id AND strpos(q.body,'?')>0
    ), affinity AS (
        SELECT p.anchor,p.message_id,p.opener,max(1-(x.embedding <=> y.embedding)) AS sim
        FROM pairs p JOIN current_vectors x ON x.message_id=p.message_id
        JOIN current_vectors y ON y.message_id=p.opener
        GROUP BY p.anchor,p.message_id,p.opener
    ), probable AS (
        SELECT anchor,message_id,c.similarity+max(sim) FILTER (WHERE opener=anchor)
          -coalesce(max(sim) FILTER (WHERE opener<>anchor),0.25) AS confidence
        FROM candidates c JOIN affinity USING(anchor,message_id)
        GROUP BY anchor,message_id,c.similarity
    ), links AS (
        SELECT * FROM edges UNION ALL
        SELECT anchor,message_id FROM (
            SELECT *,row_number() OVER (PARTITION BY anchor ORDER BY confidence DESC,message_id) AS pos
            FROM probable WHERE confidence>=0.10
        ) ranked_answers WHERE pos<={3 if multiple else 2}
    ), ordered AS (
        SELECT l.message_id,max(a.score) AS priority,bool_and(anchor<>l.message_id) AS related
        FROM links l JOIN chosen a ON a.message_id=l.anchor GROUP BY l.message_id
    ), results AS (
        SELECT m.message_id,m.body,m.sent_at,m.reply_to_message_id,o.related
               {",m.author_key" if authors else ""}
        FROM ordered o JOIN eligible m USING(message_id)
        ORDER BY o.priority DESC,m.sent_at,m.message_id LIMIT 40
    )
    SELECT coalesce(json_agg(results),'[]') FROM results;
    """


def vectors() -> str:
    return f"""
        SELECT m.message_id,e.embedding FROM eligible m JOIN chat_passages e
          ON e.chat_id=m.chat_id AND e.message_id=m.message_id
          AND e.model='{minilm.INDEX}'
          AND e.text_hash=encode(sha256(convert_to(m.search_body,'UTF8')),'hex')
    """


# These bodies already passed the ingestion redactor. Keep explicit prices
# during the additional outbound check, never reconstruct a masked value.
CONTACT = re.compile(r"(?i)(?:https?://|www\.|t\.me/|tg://|\S*@)\S+")
NUMBER = re.compile(r"(?<!\w)\d{5,}(?!\w)")
EURO = re.compile(r"(?i)[ \u00a0\u202f]*(?:евро\b|eur(?:o)?\b|€)")


# A link-only suggestion is not evidence for an additional option.
EMPTY_SUGGESTION = re.compile(
    r"(?:(?:вот|а|и|тут|здесь|там|ещ[её]|также|можно|вариант|посмотрите|попробуйте|ссылка)\b[\s:,.!–—-]*)*"
    r"(?:\[PII\][\s:,.!–—-]*)+",
    re.I,
)


def excerpt(body: str) -> str:
    def replace(match: re.Match) -> str:
        value = match.group()
        if len(value) <= 6 and EURO.match(body, match.end()):
            return value
        return "[PII]"

    masked = NUMBER.sub(replace, CONTACT.sub("[PII]", body))
    if EMPTY_SUGGESTION.fullmatch(masked.strip()):
        return ""
    return normalize_services(masked)


def normalize_services(text: str) -> str:
    return re.sub(r"\bWG[ -]GESUCHT\b", "WG-Gesucht", text, flags=re.I)
