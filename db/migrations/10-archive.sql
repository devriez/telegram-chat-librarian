CREATE TABLE IF NOT EXISTS archive_jobs (
    chat_id bigint PRIMARY KEY REFERENCES sources(chat_id) ON DELETE CASCADE,
    fingerprint text NOT NULL,
    total integer NOT NULL CHECK (total > 0),
    processed integer NOT NULL DEFAULT 0 CHECK (processed BETWEEN 0 AND total),
    indexed integer NOT NULL DEFAULT 0 CHECK (indexed BETWEEN 0 AND processed),
    passages bigint NOT NULL DEFAULT 0 CHECK (passages >= indexed),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE archive_jobs ADD COLUMN IF NOT EXISTS excluded integer NOT NULL DEFAULT 0;
