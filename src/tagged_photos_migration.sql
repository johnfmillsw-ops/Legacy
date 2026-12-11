BEGIN;

CREATE INDEX IF NOT EXISTS idx_tagged_photos_recipient
    ON memory_tags (
        tagged_user_id,
        source_id,
        profile_id,
        owner_id
    )
    WHERE source_type = 'archive_asset'
      AND status = 'accepted';

COMMIT;
