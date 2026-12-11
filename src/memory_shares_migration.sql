BEGIN;

CREATE TABLE IF NOT EXISTS memory_shares (
    id TEXT PRIMARY KEY,

    owner_id TEXT NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    profile_id TEXT NOT NULL
        REFERENCES profiles(id) ON DELETE CASCADE,

    recipient_id TEXT NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    source_type TEXT NOT NULL,

    source_id TEXT NOT NULL,

    shared_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT memory_shares_no_self
        CHECK (owner_id <> recipient_id),

    CONSTRAINT memory_shares_valid_source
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

    CONSTRAINT memory_shares_unique_reference
        UNIQUE (
            owner_id,
            profile_id,
            recipient_id,
            source_type,
            source_id
        )
);

CREATE INDEX IF NOT EXISTS idx_memory_shares_recipient
ON memory_shares (
    recipient_id,
    owner_id,
    shared_utc DESC,
    id
);

CREATE INDEX IF NOT EXISTS idx_memory_shares_source
ON memory_shares (
    profile_id,
    source_type,
    source_id
);

CREATE INDEX IF NOT EXISTS idx_memory_shares_owner
ON memory_shares (
    owner_id,
    recipient_id,
    shared_utc DESC,
    id
);

COMMIT;
