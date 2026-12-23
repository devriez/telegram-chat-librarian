CREATE TABLE IF NOT EXISTS telegram_reply_updates (
    bot_id bigint NOT NULL,
    update_id bigint NOT NULL,
    PRIMARY KEY (bot_id, update_id)
);
