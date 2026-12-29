BEGIN;
CREATE TABLE IF NOT EXISTS public_laws (
    code text PRIMARY KEY,
    url text UNIQUE NOT NULL,
    title text NOT NULL,
    language text NOT NULL DEFAULT 'de',
    jurisdiction text NOT NULL DEFAULT 'DE',
    checked_at timestamptz NOT NULL DEFAULT now(),
    valid_from date,
    valid_until date,
    revision text NOT NULL,
    active boolean NOT NULL DEFAULT true
);
CREATE TABLE IF NOT EXISTS public_passages (
    code text REFERENCES public_laws ON DELETE CASCADE,
    part integer NOT NULL,
    body text NOT NULL,
    digest text NOT NULL,
    model text NOT NULL,
    embedding vector(1024) NOT NULL,
    terms tsvector GENERATED ALWAYS AS (to_tsvector('pg_catalog.german',body)) STORED,
    PRIMARY KEY (code,part)
);
CREATE INDEX IF NOT EXISTS law_terms ON public_passages USING gin (terms);
COMMIT;
