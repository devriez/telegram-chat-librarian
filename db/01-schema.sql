BEGIN;

CREATE EXTENSION vector;

CREATE TABLE IF NOT EXISTS public_topic_vectors (
    topic_id integer PRIMARY KEY CHECK (topic_id > 0),
    phrase text NOT NULL,
    model text NOT NULL,
    embedding vector(1024) NOT NULL CHECK (vector_norm(embedding) > 0)
);

CREATE TABLE sources (
    chat_id bigint PRIMARY KEY,
    title text NOT NULL,
    search_enabled boolean NOT NULL DEFAULT false
);

CREATE TABLE messages (
    chat_id bigint NOT NULL REFERENCES sources (chat_id),
    message_id bigint NOT NULL,
    body text NOT NULL,
    author_id bigint,
    author_name text,
    sent_at timestamptz NOT NULL,
    reply_to_message_id bigint,
    topic_id bigint,
    search_body text NOT NULL DEFAULT '',
    author_key text,
    redaction_status text NOT NULL DEFAULT 'legacy',
    redaction_model text,
    redaction_rules text,
    CONSTRAINT messages_redaction_check CHECK (
        redaction_status IN ('legacy', 'fixture') OR (
            redaction_status IN ('clean', 'pending', 'failed', 'empty')
            AND author_id IS NULL AND author_name IS NULL
            AND redaction_model IS NOT NULL AND redaction_rules IS NOT NULL
            AND CASE WHEN redaction_status = 'clean' THEN search_body <> '' AND body <> ''
                     ELSE body = '' AND search_body = '' END
        )
    ),
    search_document tsvector GENERATED ALWAYS AS (
        to_tsvector('pg_catalog.russian'::regconfig, search_body)
    ) STORED,
    PRIMARY KEY (chat_id, message_id)
);

-- A reply can arrive before its parent or refer to a message outside the archive.
CREATE INDEX messages_chat_date_idx ON messages (chat_id, sent_at);
CREATE INDEX messages_reply_idx ON messages (chat_id, reply_to_message_id)
    WHERE reply_to_message_id IS NOT NULL;
CREATE INDEX messages_search_idx ON messages USING gin (search_document);

CREATE TABLE message_embeddings (
    chat_id bigint NOT NULL,
    message_id bigint NOT NULL,
    model text NOT NULL,
    text_hash text NOT NULL,
    embedding vector NOT NULL,
    PRIMARY KEY (chat_id, message_id, model),
    FOREIGN KEY (chat_id, message_id) REFERENCES messages (chat_id, message_id)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS chat_passages (
    chat_id bigint NOT NULL,
    message_id bigint NOT NULL,
    model text NOT NULL,
    part integer NOT NULL CHECK (part >= 0),
    text_hash text NOT NULL,
    embedding vector(384) NOT NULL,
    PRIMARY KEY (chat_id, message_id, model, part),
    FOREIGN KEY (chat_id, message_id) REFERENCES messages (chat_id, message_id)
        ON DELETE CASCADE
);

CREATE FUNCTION search_messages(
    source_chat_id bigint,
    query_text text,
    since_at timestamptz DEFAULT NULL,
    until_at timestamptz DEFAULT NULL
)
RETURNS TABLE (message_id bigint, body text, author_id bigint, author_name text,
               sent_at timestamptz, reply_to_message_id bigint, score real)
LANGUAGE sql STABLE AS $$
    SELECT m.message_id, m.body, m.author_id, m.author_name,
           m.sent_at, m.reply_to_message_id, ts_rank_cd(m.search_document, q.terms)
    FROM messages AS m
    JOIN sources AS s ON s.chat_id = m.chat_id AND s.search_enabled
    CROSS JOIN websearch_to_tsquery('pg_catalog.russian'::regconfig, query_text) AS q(terms)
    WHERE m.redaction_status IN ('clean', 'fixture') AND m.chat_id = source_chat_id
      AND (since_at IS NULL OR m.sent_at >= since_at)
      AND (until_at IS NULL OR m.sent_at < until_at)
      AND m.search_document @@ q.terms
    ORDER BY 7 DESC, m.sent_at DESC, m.message_id DESC
    LIMIT 20;
$$;

CREATE FUNCTION get_message(source_chat_id bigint, source_message_id bigint)
RETURNS SETOF messages LANGUAGE sql STABLE AS $$
    SELECT m.*
    FROM messages AS m
    JOIN sources AS s ON s.chat_id = m.chat_id AND s.search_enabled
    WHERE m.redaction_status IN ('clean', 'fixture') AND m.chat_id = source_chat_id AND m.message_id = source_message_id;
$$;

COMMIT;
