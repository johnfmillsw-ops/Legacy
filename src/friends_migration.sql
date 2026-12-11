BEGIN;

CREATE TABLE IF NOT EXISTS friendships (
    id TEXT PRIMARY KEY,

    requester_id TEXT NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    recipient_id TEXT NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    status TEXT NOT NULL DEFAULT 'pending',

    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    responded_utc TIMESTAMPTZ,
    updated_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT friendships_no_self
        CHECK (requester_id <> recipient_id),

    CONSTRAINT friendships_valid_status
        CHECK (status IN (
            'pending',
            'accepted',
            'declined',
            'cancelled',
            'removed'
        ))
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_friendships_pair
ON friendships (
    LEAST(requester_id, recipient_id),
    GREATEST(requester_id, recipient_id)
);

CREATE INDEX IF NOT EXISTS idx_friendships_requester
ON friendships (
    requester_id,
    status,
    updated_utc DESC,
    id
);

CREATE INDEX IF NOT EXISTS idx_friendships_recipient
ON friendships (
    recipient_id,
    status,
    updated_utc DESC,
    id
);

COMMIT;
