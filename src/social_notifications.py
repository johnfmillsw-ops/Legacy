"""Account-scoped social alert read. No message text or intelligence data."""
from database import database_connection


_SUMMARY = """
WITH unread AS (
    SELECT c.id AS thread_id,
           CASE WHEN c.user_low = p.user_id THEN c.user_high
                ELSE c.user_low END AS peer_id,
           c.last_message_utc AS updated_utc
    FROM message_participants p
    JOIN message_conversations c ON c.id = p.conversation_id
    WHERE p.user_id = %s
      AND p.user_id IN (c.user_low, c.user_high)
      AND c.last_seq > p.last_read_seq
      AND EXISTS (
          SELECT 1 FROM friendships f
          WHERE LEAST(f.requester_id, f.recipient_id) = c.user_low
            AND GREATEST(f.requester_id, f.recipient_id) = c.user_high
            AND f.status = 'accepted'
      )
      AND EXISTS (
          SELECT 1 FROM private_messages m
          WHERE m.conversation_id = c.id
            AND m.sender_id = CASE WHEN c.user_low = p.user_id
                                   THEN c.user_high ELSE c.user_low END
            AND m.seq > p.last_read_seq
      )
),
incoming AS (
    SELECT f.id AS friendship_id, f.requester_id AS peer_id, f.updated_utc
    FROM friendships f
    WHERE f.recipient_id = %s AND f.status = 'pending'
)
SELECT (SELECT COUNT(*) FROM unread) AS unread_threads,
       (SELECT COUNT(*) FROM incoming) AS friend_requests
"""

# Only invoked when a user opens the bell. Limit before joining display names.
# Neither query reads profile_data, source materials, or message bodies.
_DETAILS = """,
       COALESCE((
           SELECT jsonb_agg(
               jsonb_build_object('thread_id', t.thread_id,
                                  'display_name', COALESCE(p.display_name, 'Legacy member'))
               ORDER BY t.updated_utc DESC NULLS LAST, t.thread_id
           )
           FROM (
               SELECT thread_id, peer_id, updated_utc FROM unread
               ORDER BY updated_utc DESC NULLS LAST, thread_id LIMIT 5
           ) t
           LEFT JOIN LATERAL (
               SELECT display_name FROM profiles WHERE owner_id = t.peer_id
               ORDER BY created_utc, id LIMIT 1
           ) p ON TRUE
       ), '[]'::jsonb) AS messages,
       COALESCE((
           SELECT jsonb_agg(
               jsonb_build_object('friendship_id', t.friendship_id,
                                  'display_name', COALESCE(p.display_name, 'Legacy member'))
               ORDER BY t.updated_utc DESC, t.friendship_id
           )
           FROM (
               SELECT friendship_id, peer_id, updated_utc FROM incoming
               ORDER BY updated_utc DESC, friendship_id LIMIT 5
           ) t
           LEFT JOIN LATERAL (
               SELECT display_name FROM profiles WHERE owner_id = t.peer_id
               ORDER BY created_utc, id LIMIT 1
           ) p ON TRUE
       ), '[]'::jsonb) AS requests
"""


def read_social_notifications(user_id, *, details=False):
    """One indexed SQL statement; counts only unless the panel is open."""
    with database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(_SUMMARY + (_DETAILS if details else ""), (user_id, user_id))
            return dict(cur.fetchone())
