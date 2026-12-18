-- Independent voice metadata and monthly consumption. No existing table changes.
CREATE TABLE IF NOT EXISTS voice_profiles (
    profile_id TEXT PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
    provider_voice_id TEXT NOT NULL UNIQUE
        CHECK (char_length(provider_voice_id) BETWEEN 1 AND 128),
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    monthly_character_limit INTEGER NOT NULL
        CHECK (monthly_character_limit BETWEEN 0 AND 1000000),
    consent_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_utc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS voice_monthly_usage (
    profile_id TEXT NOT NULL REFERENCES voice_profiles(profile_id) ON DELETE CASCADE,
    month_utc DATE NOT NULL CHECK (EXTRACT(DAY FROM month_utc) = 1),
    reserved_characters BIGINT NOT NULL DEFAULT 0 CHECK (reserved_characters >= 0),
    generation_requests BIGINT NOT NULL DEFAULT 0 CHECK (generation_requests >= 0),
    PRIMARY KEY (profile_id, month_utc)
);
