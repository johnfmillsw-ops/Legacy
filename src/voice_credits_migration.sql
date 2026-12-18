-- Independent listener allocations; no existing table or model changes.
CREATE TABLE IF NOT EXISTS voice_listener_credits (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    month_utc DATE NOT NULL CHECK (EXTRACT(DAY FROM month_utc) = 1),
    allocated_characters INTEGER NOT NULL CHECK (allocated_characters BETWEEN 0 AND 1000000),
    reserved_characters BIGINT NOT NULL DEFAULT 0 CHECK (reserved_characters >= 0),
    generation_requests BIGINT NOT NULL DEFAULT 0 CHECK (generation_requests >= 0),
    PRIMARY KEY (user_id, month_utc),
    CHECK (reserved_characters <= allocated_characters)
);
