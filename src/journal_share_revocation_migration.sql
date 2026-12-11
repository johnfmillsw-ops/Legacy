BEGIN;

CREATE OR REPLACE FUNCTION revoke_friendship_journal_shares()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN

    IF OLD.status = 'accepted' THEN

        IF TG_OP = 'UPDATE' THEN
            IF NEW.status = 'accepted' THEN
                RETURN NEW;
            END IF;
        END IF;

        DELETE FROM journal_shares s
        USING journals j, profiles p
        WHERE s.journal_id = j.id
          AND j.profile_id = p.id
          AND (
              (
                  p.owner_id = OLD.requester_id
                  AND s.recipient_id = OLD.recipient_id
              )
              OR
              (
                  p.owner_id = OLD.recipient_id
                  AND s.recipient_id = OLD.requester_id
              )
          );

    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;

    RETURN NEW;

END;
$$;

DROP TRIGGER IF EXISTS
    trg_revoke_friendship_journal_shares
ON friendships;

CREATE TRIGGER trg_revoke_friendship_journal_shares
AFTER UPDATE OF status OR DELETE
ON friendships
FOR EACH ROW
EXECUTE FUNCTION revoke_friendship_journal_shares();

COMMIT;
