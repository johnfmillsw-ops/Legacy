BEGIN;

SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '5s';

ALTER TABLE discover_sources
ADD COLUMN last_attempt_utc TIMESTAMPTZ;

COMMIT;
