-- Artwork storage and generation history. The shared balance is philosopher_turn_credits.
-- Run the whole file in one transaction during installation, with the old app idle.
SELECT pg_advisory_xact_lock(hashtext('legacy-journal-artwork-budget-v1'));
CREATE TABLE IF NOT EXISTS journal_artwork_images (
    id TEXT PRIMARY KEY CHECK (id ~ '^[0-9a-f]{32}$'),
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'other',
    tags TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL UNIQUE,
    image_data BYTEA NOT NULL CHECK (octet_length(image_data) BETWEEN 12 AND 2000000),
    visible BOOLEAN NOT NULL DEFAULT TRUE,
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS journal_artwork_jobs (
    owner_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    token_cost INTEGER NOT NULL CHECK (token_cost > 0),
    credit_month DATE,
    state TEXT NOT NULL CHECK (state IN ('running','completed','failed')),
    artwork_id TEXT REFERENCES journal_artwork_images(id),
    created_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_utc TIMESTAMPTZ,
    CHECK ((state='running' AND finished_utc IS NULL AND artwork_id IS NULL) OR
           (state='failed' AND finished_utc IS NOT NULL AND artwork_id IS NULL) OR
           (state='completed' AND finished_utc IS NOT NULL AND artwork_id IS NOT NULL)),
    PRIMARY KEY (owner_id,request_id)
);
-- Existing installations: transfer only unused artwork credits; never charge old jobs again.
-- An active old-format reservation must finish before we remove its original balance.
LOCK TABLE journal_artwork_jobs IN ACCESS EXCLUSIVE MODE;
ALTER TABLE journal_artwork_jobs ADD COLUMN IF NOT EXISTS credit_month DATE;
DO $migration$
BEGIN
    IF to_regclass('public.journal_artwork_tokens') IS NOT NULL THEN
        LOCK TABLE journal_artwork_tokens IN ACCESS EXCLUSIVE MODE;
        IF EXISTS (SELECT 1 FROM journal_artwork_jobs WHERE state='running') THEN
            RAISE EXCEPTION 'An artwork generation is still running. Finish it before migrating.';
        END IF;
        IF EXISTS (
            SELECT 1 FROM journal_artwork_tokens t LEFT JOIN users u ON u.id=t.owner_id
            WHERE t.balance>0 AND u.id IS NULL
        ) THEN
            RAISE EXCEPTION 'Artwork credits exist for an unknown user; reconciliation required.';
        END IF;
        INSERT INTO philosopher_turn_credits (user_id, month_utc, allocated_turns, used_turns)
        SELECT owner_id, date_trunc('month',NOW() AT TIME ZONE 'UTC')::date, balance::integer, 0
        FROM journal_artwork_tokens WHERE balance>0
        ON CONFLICT (user_id, month_utc) DO UPDATE
            SET allocated_turns=philosopher_turn_credits.allocated_turns+EXCLUDED.allocated_turns,
                updated_utc=NOW();
        ALTER TABLE journal_artwork_jobs DROP CONSTRAINT journal_artwork_jobs_owner_id_fkey;
        DROP TABLE journal_artwork_tokens;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid='public.journal_artwork_jobs'::regclass AND conname='journal_artwork_jobs_credit_month_check'
    ) THEN
        ALTER TABLE journal_artwork_jobs ADD CONSTRAINT journal_artwork_jobs_credit_month_check
            CHECK ((credit_month IS NULL OR EXTRACT(day FROM credit_month)=1)
                AND (state<>'running' OR credit_month IS NOT NULL));
    END IF;
END;
$migration$;
CREATE INDEX IF NOT EXISTS journal_artwork_jobs_day_idx ON journal_artwork_jobs(created_utc);
CREATE INDEX IF NOT EXISTS journal_artwork_images_library_idx
    ON journal_artwork_images(created_utc DESC, id) WHERE visible;
CREATE INDEX IF NOT EXISTS journal_artwork_images_search_idx
    ON journal_artwork_images USING GIN (to_tsvector('english', title || ' ' || category || ' ' || tags))
    WHERE visible;
CREATE INDEX IF NOT EXISTS journal_artwork_images_category_idx
    ON journal_artwork_images(category, created_utc DESC, id) WHERE visible;
