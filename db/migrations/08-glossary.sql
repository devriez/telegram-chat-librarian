BEGIN;
CREATE TABLE IF NOT EXISTS glossary_versions (
    chat_id bigint REFERENCES sources ON DELETE CASCADE,
    version bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    entries jsonb NOT NULL,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS glossary_one_active ON glossary_versions(chat_id) WHERE active;

-- One row per processed message, including messages with no domain terms.
CREATE TABLE IF NOT EXISTS glossary_scans (
    chat_id bigint,
    message_id bigint,
    counts jsonb NOT NULL,
    PRIMARY KEY (chat_id, message_id),
    FOREIGN KEY (chat_id, message_id) REFERENCES messages ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS glossary_runs (
    chat_id bigint PRIMARY KEY REFERENCES sources ON DELETE CASCADE,
    last_run date NOT NULL
);

-- Invalidate affected spellings conservatively, including rollback copies.
CREATE OR REPLACE FUNCTION glossary_invalidate() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    words text[];
BEGIN
    SELECT ARRAY(SELECT jsonb_object_keys(counts) FROM glossary_scans
        WHERE chat_id=OLD.chat_id AND message_id=OLD.message_id) INTO words;
    DELETE FROM glossary_scans WHERE chat_id=OLD.chat_id AND message_id=OLD.message_id;
    IF cardinality(words)>0 THEN
        UPDATE glossary_versions SET entries=entries - words
        WHERE chat_id=OLD.chat_id AND entries ?| words;
    END IF;
    IF TG_OP='UPDATE' THEN
        RETURN NEW;
    END IF;
    RETURN OLD;
END $$;
CREATE OR REPLACE TRIGGER glossary_changed BEFORE DELETE OR UPDATE OF
    search_body, author_key, redaction_status, redaction_model, redaction_rules
ON messages FOR EACH ROW EXECUTE FUNCTION glossary_invalidate();
COMMIT;
