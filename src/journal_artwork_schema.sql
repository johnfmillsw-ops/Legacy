-- Additive, isolated tables; no changes to existing journal, user or intelligence tables.
CREATE TABLE IF NOT EXISTS journal_artwork_images (
    id TEXT PRIMARY KEY CHECK (id ~ '^[0-9a-f]{32}$'),
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'other',
    tags TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL UNIQUE,
    image_data BYTEA NOT NULL CHECK (octet_length(image_data) BETWEEN 12 AND 2000000),
    visible BOOLEAN NOT NULL DEFAULT TRUE,
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS journal_artwork_tokens (
    owner_id TEXT PRIMARY KEY,
    balance BIGINT NOT NULL DEFAULT 0 CHECK (balance >= 0)
);
CREATE TABLE IF NOT EXISTS journal_artwork_jobs (
    owner_id TEXT NOT NULL REFERENCES journal_artwork_tokens(owner_id),
    request_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    token_cost INTEGER NOT NULL CHECK (token_cost > 0),
    state TEXT NOT NULL CHECK (state IN ('running','completed','failed')),
    artwork_id TEXT REFERENCES journal_artwork_images(id),
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_utc TIMESTAMPTZ,
    CHECK ((state='running' AND finished_utc IS NULL AND artwork_id IS NULL) OR
           (state='failed' AND finished_utc IS NOT NULL AND artwork_id IS NULL) OR
           (state='completed' AND finished_utc IS NOT NULL AND artwork_id IS NOT NULL)),
    PRIMARY KEY (owner_id,request_id)
);
CREATE INDEX IF NOT EXISTS journal_artwork_jobs_day_idx ON journal_artwork_jobs(created_utc);
CREATE INDEX IF NOT EXISTS journal_artwork_images_library_idx
    ON journal_artwork_images(created_utc DESC, id) WHERE visible;
CREATE INDEX IF NOT EXISTS journal_artwork_images_search_idx
    ON journal_artwork_images USING GIN (to_tsvector('english', title || ' ' || category || ' ' || tags))
    WHERE visible;
CREATE INDEX IF NOT EXISTS journal_artwork_images_category_idx
    ON journal_artwork_images(category, created_utc DESC, id) WHERE visible;
