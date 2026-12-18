-- Add only a directional block record; preserve past cutoff after unblocking.
CREATE TABLE IF NOT EXISTS account_blocks (
    blocker_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    blocked_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    blocked_utc TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    unblocked_utc TIMESTAMPTZ,
    PRIMARY KEY (blocker_id, blocked_id),
    CHECK (blocker_id <> blocked_id),
    CHECK (unblocked_utc IS NULL OR unblocked_utc >= blocked_utc)
);
CREATE INDEX IF NOT EXISTS idx_account_blocks_active
    ON account_blocks (blocker_id, blocked_utc DESC, blocked_id)
    WHERE unblocked_utc IS NULL;
