BEGIN;

CREATE OR REPLACE FUNCTION revoke_friendship_memory_tags()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN

    IF OLD.status <> 'accepted' THEN

        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;

        RETURN NEW;

    END IF;

    IF TG_OP = 'UPDATE' THEN

        IF NEW.status = 'accepted' THEN
            RETURN NEW;
        END IF;

    END IF;

    UPDATE memory_tags

    SET
        status = CASE
            WHEN status = 'pending' THEN 'cancelled'
            WHEN status = 'accepted' THEN 'removed'
            ELSE status
        END,

        updated_utc = NOW()

    WHERE status IN ('pending', 'accepted')

      AND (
        (
            owner_id = OLD.requester_id
            AND tagged_user_id = OLD.recipient_id
        )
        OR
        (
            owner_id = OLD.recipient_id
            AND tagged_user_id = OLD.requester_id
        )
      );

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;

    RETURN NEW;

END;
$$;

DROP TRIGGER IF EXISTS
    trg_revoke_friendship_memory_tags
ON friendships;

CREATE TRIGGER trg_revoke_friendship_memory_tags

AFTER UPDATE OF status OR DELETE
ON friendships

FOR EACH ROW

EXECUTE FUNCTION revoke_friendship_memory_tags();

COMMIT;
