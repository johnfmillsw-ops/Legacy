BEGIN;

SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '15s';

CREATE TABLE discover_content_embeddings (

    content_id TEXT PRIMARY KEY
        REFERENCES discover_content(id)
        ON DELETE CASCADE,

    embedding VECTOR(384) NOT NULL,

    model_name TEXT NOT NULL,

    content_hash TEXT NOT NULL,

    generated_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CHECK (length(content_hash) = 64)

);

COMMIT;
