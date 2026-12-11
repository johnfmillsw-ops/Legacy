BEGIN;

CREATE TABLE IF NOT EXISTS journal_shares (

    journal_id TEXT NOT NULL
        REFERENCES journals(id) ON DELETE CASCADE,

    recipient_id TEXT NOT NULL
        REFERENCES users(id) ON DELETE CASCADE,

    shared_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (journal_id, recipient_id)

);

CREATE INDEX IF NOT EXISTS idx_journal_shares_recipient
ON journal_shares (
    recipient_id,
    shared_utc DESC,
    journal_id
);

COMMIT;
