ALTER TABLE messages
    ADD COLUMN IF NOT EXISTS telegram_revision bigint,
    ADD COLUMN IF NOT EXISTS telegram_update_id bigint;
