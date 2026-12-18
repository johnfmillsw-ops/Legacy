"""Account-level relationship revocation. No intelligence data or model calls."""
from database import database_connection


class BlockUnavailable(Exception):
    """The requested block relationship is not available to the caller."""


def lock_account_pair(cursor, first, second):
    """Serialize block/unblock and new friendship requests for the same pair."""
    cursor.execute("""
        SELECT pg_advisory_xact_lock(hashtextextended(
            'legacy-account-block:' ||
            LEAST(%s::text, %s::text) || ':' ||
            GREATEST(%s::text, %s::text), 0))
    """, (first, second, first, second))


def accounts_blocked(cursor, first, second):
    cursor.execute("""
        SELECT EXISTS (
            SELECT 1 FROM account_blocks
            WHERE unblocked_utc IS NULL
              AND ((blocker_id = %s AND blocked_id = %s)
                OR (blocker_id = %s AND blocked_id = %s))
        ) AS blocked
    """, (first, second, second, first))
    return cursor.fetchone()["blocked"]


def validate_peer(user_id, peer_id):
    if (not isinstance(peer_id, str) or not peer_id or len(peer_id) > 128
            or "\x00" in peer_id or peer_id == user_id):
        raise BlockUnavailable()


def block_account(user_id, peer_id):
    validate_peer(user_id, peer_id)
    with database_connection() as conn:
        with conn.cursor() as cur:
            lock_account_pair(cur, user_id, peer_id)
            # Only a current or historical relationship is blockable. A
            # guessed unrelated user ID does not expose account existence.
            cur.execute("""
                SELECT id FROM friendships
                WHERE LEAST(requester_id, recipient_id) = LEAST(%s, %s)
                  AND GREATEST(requester_id, recipient_id) = GREATEST(%s, %s)
                FOR UPDATE
            """, (user_id, peer_id, user_id, peer_id))
            friendship = cur.fetchone()
            if not friendship:
                raise BlockUnavailable()
            cur.execute("""
                INSERT INTO account_blocks (blocker_id, blocked_id)
                VALUES (%s, %s)
                ON CONFLICT (blocker_id, blocked_id) DO UPDATE SET
                    blocked_utc = clock_timestamp(), unblocked_utc = NULL
                WHERE account_blocks.unblocked_utc IS NOT NULL
            """, (user_id, peer_id))
            cur.execute("""
                UPDATE friendships SET status = 'removed',
                    responded_utc = NOW(), updated_utc = NOW()
                WHERE id = %s AND status IN ('accepted', 'pending')
            """, (friendship["id"],))
            # Existing friendship triggers revoke these on accepted->removed.
            # Repeat the bounded pair-only revocation to cover any historical
            # grants, including grants left over from earlier schema versions.
            pair = (user_id, peer_id, peer_id, user_id)
            cur.execute("""
                DELETE FROM memory_shares
                WHERE (owner_id = %s AND recipient_id = %s)
                   OR (owner_id = %s AND recipient_id = %s)
            """, pair)
            cur.execute("""
                DELETE FROM journal_shares s USING journals j, profiles p
                WHERE s.journal_id = j.id AND j.profile_id = p.id
                  AND ((p.owner_id = %s AND s.recipient_id = %s)
                    OR (p.owner_id = %s AND s.recipient_id = %s))
            """, pair)
            cur.execute("""
                UPDATE memory_tags
                SET status = CASE WHEN status = 'pending' THEN 'cancelled'
                                  ELSE 'removed' END, updated_utc = NOW()
                WHERE status IN ('pending', 'accepted')
                  AND ((owner_id = %s AND tagged_user_id = %s)
                    OR (owner_id = %s AND tagged_user_id = %s))
            """, pair)


def unblock_account(user_id, peer_id):
    validate_peer(user_id, peer_id)
    with database_connection() as conn:
        with conn.cursor() as cur:
            lock_account_pair(cur, user_id, peer_id)
            # Do not remove the other user's independent block, or restore
            # any friendship or grant. Retain cutoff for old Guidance jobs.
            cur.execute("""
                UPDATE account_blocks SET unblocked_utc = clock_timestamp()
                WHERE blocker_id = %s AND blocked_id = %s
                  AND unblocked_utc IS NULL
            """, (user_id, peer_id))


def list_blocked_accounts(user_id, limit=30, offset=0):
    if type(limit) is not int or type(offset) is not int or not 1 <= limit <= 30 or not 0 <= offset <= 1000000:
        raise ValueError("Invalid pagination.")
    with database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT b.blocked_id AS user_id, b.blocked_utc,
                       COALESCE(p.display_name, 'Legacy member') AS display_name
                FROM account_blocks b
                LEFT JOIN LATERAL (
                    SELECT display_name FROM profiles WHERE owner_id = b.blocked_id
                    ORDER BY created_utc, id LIMIT 1
                ) p ON TRUE
                WHERE b.blocker_id = %s AND b.unblocked_utc IS NULL
                ORDER BY b.blocked_utc DESC, b.blocked_id
                LIMIT %s OFFSET %s
            """, (user_id, limit + 1, offset))
            rows = cur.fetchall()
            return {"items": rows[:limit], "has_more": len(rows) > limit}
