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
