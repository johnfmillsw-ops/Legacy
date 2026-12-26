-- Additive local-only pilot ledger for conversational journaling.
-- A pilot credit is one reserved generation attempt, not a provider token.
CREATE TABLE philosopher_turn_credits (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    month_utc DATE NOT NULL CHECK (EXTRACT(DAY FROM month_utc)=1),
    allocated_turns INTEGER NOT NULL DEFAULT 0 CHECK (allocated_turns >= 0),
    used_turns INTEGER NOT NULL DEFAULT 0 CHECK (used_turns >= 0),
    updated_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, month_utc),
    CHECK (used_turns <= allocated_turns)
);

-- Keep only accounting metadata, not private transcript text. If a journal
-- is deleted its transcript disappears; the attempt remains for reconciliation.
CREATE TABLE philosopher_paid_turns (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    month_utc DATE NOT NULL,
    entry_id TEXT REFERENCES journal_philosophy_conversations(entry_id) ON DELETE SET NULL,
    request_token TEXT NOT NULL CHECK (char_length(request_token) BETWEEN 1 AND 100),
    expected_sequence INTEGER NOT NULL CHECK (expected_sequence >= 0),
    answer_sequence INTEGER NOT NULL CHECK (answer_sequence > 0),
    state TEXT NOT NULL DEFAULT 'reserved'
        CHECK (state IN ('reserved','running','completed','failed','discarded','cancelled')),
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_utc TIMESTAMPTZ,
    finished_utc TIMESTAMPTZ,
    FOREIGN KEY (user_id,month_utc)
        REFERENCES philosopher_turn_credits(user_id,month_utc) ON DELETE CASCADE,
    UNIQUE (entry_id,request_token),
    CHECK (
        (state='reserved' AND started_utc IS NULL AND finished_utc IS NULL)
        OR (state='running' AND started_utc IS NOT NULL AND finished_utc IS NULL)
        OR (state IN ('completed','failed','discarded') AND started_utc IS NOT NULL AND finished_utc IS NOT NULL)
        OR (state='cancelled' AND started_utc IS NULL AND finished_utc IS NOT NULL)
    )
);
CREATE UNIQUE INDEX philosopher_one_pending_turn
    ON philosopher_paid_turns(entry_id) WHERE state IN ('reserved','running') AND entry_id IS NOT NULL;
CREATE INDEX philosopher_paid_turns_account_idx
    ON philosopher_paid_turns(user_id,month_utc,state);
