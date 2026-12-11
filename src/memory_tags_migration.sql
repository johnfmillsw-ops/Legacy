BEGIN;

CREATE TABLE IF NOT EXISTS memory_tags (

    id TEXT PRIMARY KEY,

    owner_id TEXT NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    profile_id TEXT NOT NULL
        REFERENCES profiles(id) ON DELETE CASCADE,

    tagged_user_id TEXT NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    source_type TEXT NOT NULL,

    source_id TEXT NOT NULL,

    status TEXT NOT NULL DEFAULT 'pending',

    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    updated_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    responded_utc TIMESTAMPTZ,

    CONSTRAINT memory_tags_no_self
        CHECK (owner_id <> tagged_user_id),

    CONSTRAINT memory_tags_valid_source
        CHECK (
            source_type IN (
                'structured_memory',
                'knowledge_entry',
                'knowledge_document',
                'journal_entry',
                'voice_journal',
                'archive_asset',
                'journal'
            )
        ),

    CONSTRAINT memory_tags_valid_status
        CHECK (
            status IN (
                'pending',
                'accepted',
                'declined',
                'cancelled',
                'removed'
            )
        ),

    CONSTRAINT memory_tags_unique_source
        UNIQUE (
            owner_id,
            profile_id,
            tagged_user_id,
            source_type,
            source_id
        )
);

CREATE INDEX IF NOT EXISTS idx_memory_tags_recipient
    ON memory_tags (
        tagged_user_id,
        status,
        created_utc DESC,
        id
    );

CREATE INDEX IF NOT EXISTS idx_memory_tags_owner
    ON memory_tags (
        owner_id,
        status,
        created_utc DESC,
        id
    );

CREATE INDEX IF NOT EXISTS idx_memory_tags_source
    ON memory_tags (
        profile_id,
        source_type,
        source_id,
        status
    );

CREATE INDEX IF NOT EXISTS idx_memory_tags_relationship
    ON memory_tags (
        owner_id,
        tagged_user_id,
        status
    );

COMMIT;
