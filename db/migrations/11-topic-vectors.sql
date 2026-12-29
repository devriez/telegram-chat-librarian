BEGIN;
CREATE TABLE IF NOT EXISTS public_topic_vectors (
    topic_id integer PRIMARY KEY CHECK (topic_id > 0),
    phrase text NOT NULL,
    model text NOT NULL,
    embedding vector(1024) NOT NULL CHECK (vector_norm(embedding) > 0)
);
COMMIT;
