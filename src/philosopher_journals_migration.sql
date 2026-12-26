-- Legacy Philosophers: additive schema, version 1.
-- Run only through the explicit migration runner.
-- No existing tables, triggers, learning code or data are modified.

CREATE TABLE philosopher_catalog (
    id TEXT PRIMARY KEY CHECK (id ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
    display_name TEXT NOT NULL CHECK (char_length(btrim(display_name)) BETWEEN 1 AND 160),
    death_year INTEGER CHECK (death_year BETWEEN -10000 AND 9999 AND death_year <> 0),
    historical_reference TEXT,
    review_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (review_state IN ('pending', 'approved', 'disabled')),
    reviewed_utc TIMESTAMPTZ,
    reviewed_by TEXT,
    framework TEXT NOT NULL DEFAULT '' CHECK (char_length(framework) <= 16000),
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (
        review_state <> 'approved' OR (
            death_year IS NOT NULL AND reviewed_utc IS NOT NULL
            AND death_year <= EXTRACT(YEAR FROM reviewed_utc AT TIME ZONE 'UTC') - 101
            AND reviewed_by IS NOT NULL AND btrim(reviewed_by) <> ''
            AND historical_reference IS NOT NULL AND btrim(historical_reference) <> ''
        )
    )
);

-- Canonical aliases are normalized by the future catalog service.
CREATE TABLE philosopher_aliases (
    alias_key TEXT PRIMARY KEY
        CHECK (alias_key = lower(btrim(alias_key)) AND char_length(alias_key) BETWEEN 1 AND 200),
    philosopher_id TEXT NOT NULL REFERENCES philosopher_catalog(id) ON DELETE CASCADE
);
CREATE INDEX philosopher_aliases_philosopher_idx ON philosopher_aliases(philosopher_id);

-- One shared portrait; one question bank per language. The unique composite
-- key is the serialization point for the future generation/lease service.
-- Portrait bytes will live in object storage; this table stores their metadata.
CREATE TABLE philosopher_assets (
    philosopher_id TEXT NOT NULL REFERENCES philosopher_catalog(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('portrait', 'questions')),
    language TEXT NOT NULL CHECK (language ~ '^[a-z]{2,3}(-[a-z0-9]{2,8})*$'),
    state TEXT NOT NULL DEFAULT 'missing' CHECK (state IN ('missing', 'generating', 'ready', 'failed')),
    review_state TEXT NOT NULL DEFAULT 'pending' CHECK (review_state IN ('pending', 'approved', 'rejected')),
    lease_token TEXT,
    lease_expires_utc TIMESTAMPTZ,
    reviewed_utc TIMESTAMPTZ,
    reviewed_by TEXT,
    object_key TEXT,
    mime_type TEXT,
    sha256 TEXT,
    byte_size BIGINT,
    updated_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (philosopher_id, kind, language),
    CHECK ((kind = 'portrait' AND language = 'und') OR (kind = 'questions' AND language <> 'und')),
    CHECK (
        (state = 'generating' AND lease_token IS NOT NULL AND btrim(lease_token) <> '' AND lease_expires_utc IS NOT NULL)
        OR (state <> 'generating' AND lease_token IS NULL AND lease_expires_utc IS NULL)
    ),
    CHECK (
        review_state = 'pending' OR (
            state = 'ready' AND reviewed_utc IS NOT NULL AND reviewed_by IS NOT NULL AND btrim(reviewed_by) <> ''
        )
    ),
    CHECK (
        (kind = 'portrait' AND state = 'ready' AND object_key IS NOT NULL
            AND object_key ~ '^philosophers/[a-z0-9-]+/[a-zA-Z0-9_./-]+$'
            AND position('..' in object_key) = 0
            AND mime_type IS NOT NULL AND mime_type IN ('image/webp', 'image/png', 'image/jpeg')
            AND sha256 IS NOT NULL AND sha256 ~ '^[a-f0-9]{64}$'
            AND byte_size IS NOT NULL AND byte_size > 0)
        OR ((kind <> 'portrait' OR state <> 'ready') AND object_key IS NULL AND mime_type IS NULL
            AND sha256 IS NULL AND byte_size IS NULL)
    )
);

CREATE TABLE philosopher_questions (
    id TEXT PRIMARY KEY,
    philosopher_id TEXT NOT NULL,
    asset_kind TEXT NOT NULL DEFAULT 'questions' CHECK (asset_kind = 'questions'),
    language TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK (ordinal BETWEEN 1 AND 100),
    question TEXT NOT NULL CHECK (char_length(btrim(question)) BETWEEN 3 AND 2000),
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (philosopher_id, asset_kind, language)
        REFERENCES philosopher_assets(philosopher_id, kind, language) ON DELETE CASCADE,
    UNIQUE (philosopher_id, language, ordinal),
    UNIQUE (philosopher_id, language, id)
);
CREATE UNIQUE INDEX philosopher_questions_text_idx
    ON philosopher_questions(philosopher_id, language, lower(btrim(question)));

-- No row here means an ordinary journal. Nothing is added to old journals.
CREATE TABLE journal_philosophy_guides (
    journal_id TEXT PRIMARY KEY REFERENCES journals(id) ON DELETE CASCADE,
    philosopher_id TEXT NOT NULL REFERENCES philosopher_catalog(id) ON DELETE RESTRICT,
    mode TEXT NOT NULL CHECK (mode IN ('guided', 'conversational')),
    language TEXT NOT NULL CHECK (language ~ '^[a-z]{2,3}(-[a-z0-9]{2,8})*$' AND language <> 'und'),
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Snapshot the selected guide per entry. Future owner-scoped APIs will
-- validate entry/journal ownership and guide selection before every operation.
CREATE TABLE journal_philosophy_conversations (
    entry_id TEXT PRIMARY KEY REFERENCES journal_entries(id) ON DELETE CASCADE,
    philosopher_id TEXT NOT NULL REFERENCES philosopher_catalog(id) ON DELETE RESTRICT,
    mode TEXT NOT NULL CHECK (mode IN ('guided', 'conversational')),
    language TEXT NOT NULL CHECK (language ~ '^[a-z]{2,3}(-[a-z0-9]{2,8})*$' AND language <> 'und'),
    state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'sealed')),
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sealed_utc TIMESTAMPTZ,
    CHECK ((state = 'open' AND sealed_utc IS NULL) OR (state = 'sealed' AND sealed_utc IS NOT NULL)),
    UNIQUE (entry_id, philosopher_id, mode, language)
);

-- A transcript is separate from journal_entries.content. No automatic
-- publication or learning trigger. The future publisher must use ONLY
-- role='user' rows and the existing journal privacy/publishing pathway.
CREATE TABLE journal_philosophy_turns (
    entry_id TEXT NOT NULL,
    philosopher_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    language TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    role TEXT NOT NULL CHECK (role IN ('user', 'guide')),
    source TEXT NOT NULL CHECK (source IN ('user', 'curated', 'generated')),
    content TEXT NOT NULL CHECK (char_length(btrim(content)) BETWEEN 1 AND 24000),
    question_id TEXT,
    request_token TEXT NOT NULL CHECK (char_length(btrim(request_token)) BETWEEN 1 AND 128),
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (entry_id, sequence),
    UNIQUE (entry_id, request_token),
    FOREIGN KEY (entry_id, philosopher_id, mode, language)
        REFERENCES journal_philosophy_conversations(entry_id, philosopher_id, mode, language) ON DELETE CASCADE,
    FOREIGN KEY (philosopher_id, language, question_id)
        REFERENCES philosopher_questions(philosopher_id, language, id) ON DELETE RESTRICT,
    CHECK (
        (role = 'user' AND source = 'user' AND question_id IS NULL)
        OR (role = 'guide' AND source = 'curated' AND question_id IS NOT NULL)
        OR (role = 'guide' AND source = 'generated' AND question_id IS NULL AND mode = 'conversational')
    )
);
-- No cross-account reads or AI calls are implemented in this migration.
