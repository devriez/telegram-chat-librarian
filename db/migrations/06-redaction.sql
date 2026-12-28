-- Quarantine old rows in place. Never certify unprocessed history as clean.
BEGIN;
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid = 'messages'::regclass
                   AND attname = 'redaction_status' AND NOT attisdropped) THEN
        ALTER TABLE messages
            ADD COLUMN search_body text NOT NULL DEFAULT '',
            ADD COLUMN author_key text,
            ADD COLUMN redaction_status text NOT NULL DEFAULT 'legacy',
            ADD COLUMN redaction_model text,
            ADD COLUMN redaction_rules text,
            ADD CONSTRAINT messages_redaction_check CHECK (
                redaction_status IN ('legacy', 'fixture') OR (
                    redaction_status IN ('clean', 'pending', 'failed', 'empty')
                    AND author_id IS NULL AND author_name IS NULL
                    AND redaction_model IS NOT NULL AND redaction_rules IS NOT NULL
                    AND CASE WHEN redaction_status = 'clean' THEN search_body <> '' AND body <> ''
                             ELSE body = '' AND search_body = '' END
                )
            ),
            DROP COLUMN search_document;
        ALTER TABLE messages ADD COLUMN search_document tsvector GENERATED ALWAYS AS (
            to_tsvector('pg_catalog.russian'::regconfig, search_body)
        ) STORED;
        CREATE INDEX messages_search_idx ON messages USING gin (search_document);
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION search_messages(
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

CREATE OR REPLACE FUNCTION get_message(source_chat_id bigint, source_message_id bigint)
RETURNS SETOF messages LANGUAGE sql STABLE AS $$
    SELECT m.*
    FROM messages AS m
    JOIN sources AS s ON s.chat_id = m.chat_id AND s.search_enabled
    WHERE m.redaction_status IN ('clean', 'fixture') AND m.chat_id = source_chat_id AND m.message_id = source_message_id;
$$;

COMMIT;
