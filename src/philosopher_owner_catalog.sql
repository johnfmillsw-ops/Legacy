-- One explicit upgrade, never part of application startup.
-- Compare server-normalized expressions. Leave unrelated constraints alone.
DO $owner_catalog$
DECLARE
    original_rule text;
    previous_rule text;
    owner_rule text;
    current_rule text;
BEGIN
    LOCK TABLE public.philosopher_catalog IN SHARE ROW EXCLUSIVE MODE;
    CREATE TEMPORARY TABLE legacy_rule_reference
        (LIKE public.philosopher_catalog) ON COMMIT DROP;
    ALTER TABLE pg_temp.legacy_rule_reference
        ADD CONSTRAINT first_review CHECK (
            review_state <> 'approved' OR (
                death_year IS NOT NULL AND reviewed_utc IS NOT NULL
                AND death_year <= EXTRACT(YEAR FROM reviewed_utc AT TIME ZONE 'UTC') - 101
                AND reviewed_by IS NOT NULL AND btrim(reviewed_by) <> ''
                AND historical_reference IS NOT NULL AND btrim(historical_reference) <> ''
            )
        ),
        ADD CONSTRAINT earlier_review CHECK (
            review_state <> 'approved' OR (
                reviewed_utc IS NOT NULL AND reviewed_by IS NOT NULL
                AND btrim(reviewed_by) <> '' AND historical_reference IS NOT NULL
                AND btrim(historical_reference) <> ''
            )
        ),
        ADD CONSTRAINT owner_review CHECK (
            review_state <> 'approved' OR (
                reviewed_utc IS NOT NULL AND reviewed_by IS NOT NULL
                AND btrim(reviewed_by) <> ''
            )
        );
    SELECT pg_get_expr(conbin,conrelid) INTO STRICT original_rule FROM pg_catalog.pg_constraint
      WHERE conrelid='pg_temp.legacy_rule_reference'::regclass AND conname='first_review';
    SELECT pg_get_expr(conbin,conrelid) INTO STRICT previous_rule FROM pg_catalog.pg_constraint
      WHERE conrelid='pg_temp.legacy_rule_reference'::regclass AND conname='earlier_review';
    SELECT pg_get_expr(conbin,conrelid) INTO STRICT owner_rule FROM pg_catalog.pg_constraint
      WHERE conrelid='pg_temp.legacy_rule_reference'::regclass AND conname='owner_review';
    SELECT pg_get_expr(conbin,conrelid) INTO STRICT current_rule FROM pg_catalog.pg_constraint
      WHERE conrelid='public.philosopher_catalog'::regclass AND conname='philosopher_catalog_check'
        AND contype='c' AND convalidated;
    IF current_rule = owner_rule THEN
        RETURN;
    END IF;
    IF current_rule IS NULL OR current_rule NOT IN (original_rule, previous_rule) THEN
        RAISE EXCEPTION 'Unrecognized catalog review rule. No changes made.';
    END IF;
    ALTER TABLE public.philosopher_catalog
        DROP CONSTRAINT philosopher_catalog_check,
        ADD CONSTRAINT philosopher_catalog_check CHECK (
            review_state <> 'approved' OR (
                reviewed_utc IS NOT NULL AND reviewed_by IS NOT NULL
                AND btrim(reviewed_by) <> ''
            )
        );
END;
$owner_catalog$;
