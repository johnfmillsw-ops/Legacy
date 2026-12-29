-- Applied once by the catalog bootstrap or explicitly by the catalog administrator.
-- Existing approved entries remain selectable. Existing journals are preserved.
SET LOCAL lock_timeout = '5s';
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.philosopher_catalog'::regclass
          AND conname = 'philosopher_catalog_check'
    ) THEN
        RAISE EXCEPTION 'Expected philosopher catalog constraint is missing';
    END IF;
END $$;
ALTER TABLE public.philosopher_catalog
    DROP CONSTRAINT philosopher_catalog_check,
    ADD CONSTRAINT philosopher_catalog_check CHECK (
        review_state <> 'approved' OR (
            reviewed_utc IS NOT NULL AND reviewed_by IS NOT NULL
            AND btrim(reviewed_by) <> '' AND historical_reference IS NOT NULL
            AND btrim(historical_reference) <> ''
        )
    );
