BEGIN;

CREATE TABLE IF NOT EXISTS memory_perspectives (

    id TEXT PRIMARY KEY,

    owner_id TEXT NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    profile_id TEXT NOT NULL
        REFERENCES profiles(id) ON DELETE CASCADE,

    author_id TEXT NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    source_type TEXT NOT NULL,

    source_id TEXT NOT NULL,

    content TEXT NOT NULL,

    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    updated_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT memory_perspectives_valid_source
        CHECK (
            source_type IN (
                'structured_memory',
                'knowledge_entry',
                'knowledge_document',
                'journal_entry',
                'voice_journal',
                'archive_asset'
            )
        ),

    CONSTRAINT memory_perspectives_valid_content
        CHECK (
            char_length(btrim(content)) BETWEEN 1 AND 20000
        )

);

CREATE INDEX IF NOT EXISTS idx_memory_perspectives_source
    ON memory_perspectives (
        profile_id,
        source_type,
        source_id,
        created_utc DESC,
        id
    );

CREATE INDEX IF NOT EXISTS idx_memory_perspectives_author
    ON memory_perspectives (
        author_id,
        created_utc DESC,
        id
    );

CREATE INDEX IF NOT EXISTS idx_memory_perspectives_owner
    ON memory_perspectives (
        owner_id,
        created_utc DESC,
        id
    );

COMMIT;
