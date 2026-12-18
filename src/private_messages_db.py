"""Private, one-to-one messaging. Never reads or writes intelligence data."""
from uuid import uuid4

from database import database_connection

PAGE_SIZE = 30
MAX_MESSAGE_LENGTH = 4000


class MessageUnavailable(Exception):
    """Neutral response for nonexistent or unauthorized conversations."""


class FriendshipRequired(Exception):
    """A new message requires an accepted friendship."""


class InvalidMessage(Exception):
    """Invalid message payload or cursor."""


def _participant(cursor, user_id, conversation_id, *, lock=False):
    # Verify both membership and the two designated participants.
    query = """
        SELECT c.id, c.user_low, c.user_high, c.last_seq,
               p.last_read_seq,
               CASE WHEN c.user_low = %s THEN c.user_high
                    ELSE c.user_low END AS peer_id
        FROM message_conversations c
        JOIN message_participants p ON p.conversation_id = c.id
        WHERE c.id = %s AND p.user_id = %s
          AND %s IN (c.user_low, c.user_high)
    """
    if lock:
        query += " FOR UPDATE OF c"
    cursor.execute(query, (user_id, conversation_id, user_id, user_id))
    row = cursor.fetchone()
    if not row:
        raise MessageUnavailable()
    return row


def _lock_friendship(cursor, first, second):
    # A shared row lock conflicts with friendship removal/status changes.
    # Always acquire it before acquiring a conversation write lock.
    cursor.execute("""
        SELECT id FROM friendships
        WHERE LEAST(requester_id, recipient_id) = LEAST(%s, %s)
          AND GREATEST(requester_id, recipient_id) = GREATEST(%s, %s)
          AND status = 'accepted'
        FOR SHARE
    """, (first, second, first, second))
    if not cursor.fetchone():
        raise FriendshipRequired()


def open_conversation(user_id, peer_id):
    if not isinstance(peer_id, str) or not peer_id or len(peer_id) > 128:
        raise InvalidMessage()
    if user_id == peer_id or "\x00" in peer_id:
        raise InvalidMessage()
    with database_connection() as conn:
        with conn.cursor() as cur:
            _lock_friendship(cur, user_id, peer_id)
            # Use PostgreSQL's ordering for consistent pair normalization.
            cur.execute("""
                INSERT INTO message_conversations (id, user_low, user_high)
                VALUES (%s, LEAST(%s, %s), GREATEST(%s, %s))
                ON CONFLICT (user_low, user_high) DO NOTHING
            """, (uuid4().hex, user_id, peer_id, user_id, peer_id))
            cur.execute("""
                SELECT id FROM message_conversations
                WHERE user_low = LEAST(%s, %s)
                  AND user_high = GREATEST(%s, %s)
                FOR UPDATE
            """, (user_id, peer_id, user_id, peer_id))
            conversation_id = cur.fetchone()["id"]
            cur.execute("""
                INSERT INTO message_participants (conversation_id, user_id)
                SELECT id, user_low FROM message_conversations WHERE id = %s
                UNION ALL
                SELECT id, user_high FROM message_conversations WHERE id = %s
                ON CONFLICT DO NOTHING
            """, (conversation_id, conversation_id))
            return {"id": conversation_id, "peer_id": peer_id}


def list_conversations(user_id, *, limit=PAGE_SIZE, offset=0):
    if not 1 <= limit <= PAGE_SIZE or not 0 <= offset <= 1000000:
        raise InvalidMessage()
    with database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT c.id, peer.peer_id,
                       COALESCE(profile.display_name, 'Legacy member') AS display_name,
                       c.last_message_utc, c.last_seq,
                       LEFT(latest.body, 160) AS preview,
                       latest.sender_id AS last_sender_id,
                       EXISTS (
                           SELECT 1 FROM private_messages unread
                           WHERE unread.conversation_id = c.id
                             AND unread.sender_id = peer.peer_id
                             AND unread.seq > p.last_read_seq
                       ) AS unread,
                       EXISTS (
                           SELECT 1 FROM friendships f
                           WHERE LEAST(f.requester_id, f.recipient_id) = c.user_low
                             AND GREATEST(f.requester_id, f.recipient_id) = c.user_high
                             AND f.status = 'accepted'
                       ) AS can_send
                FROM message_participants p
                JOIN message_conversations c ON c.id = p.conversation_id
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN c.user_low = %s THEN c.user_high
                                ELSE c.user_low END AS peer_id
                ) peer
                JOIN private_messages latest
                    ON latest.conversation_id = c.id AND latest.seq = c.last_seq
                LEFT JOIN LATERAL (
                    SELECT display_name FROM profiles
                    WHERE owner_id = peer.peer_id
                    ORDER BY created_utc, id LIMIT 1
                ) profile ON TRUE
                WHERE p.user_id = %s AND %s IN (c.user_low, c.user_high)
                ORDER BY c.last_message_utc DESC, c.id DESC
                LIMIT %s OFFSET %s
            """, (user_id, user_id, user_id, limit + 1, offset))
            rows = cur.fetchall()
            return {"items": rows[:limit], "has_more": len(rows) > limit}


def read_messages(user_id, conversation_id, *, before=None, after=None):
    if before is not None and after is not None:
        raise InvalidMessage()
    if any(type(value) is not int or value < 0 or value > 9223372036854775807
           for value in (before, after) if value is not None):
        raise InvalidMessage()
    with database_connection() as conn:
        with conn.cursor() as cur:
            participant = _participant(cur, user_id, conversation_id)
            # Use the latest committed sequence captured at authorization.
            # Keyset paging avoids skipped rows when another message arrives.
            parameters = [conversation_id, participant["last_seq"]]
            predicate, order = "", "DESC"
            if before is not None:
                predicate = " AND seq < %s"
                parameters.append(before)
            elif after is not None:
                predicate, order = " AND seq > %s", "ASC"
                parameters.append(after)
            parameters.append(PAGE_SIZE + 1)
            cur.execute("""
                SELECT seq, sender_id, body, created_utc
                FROM private_messages WHERE conversation_id = %s AND seq <= %s
            """ + predicate + " ORDER BY seq " + order + " LIMIT %s", parameters)
            rows = cur.fetchall()
            page = rows[:PAGE_SIZE]
            if order == "DESC":
                page.reverse()
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM friendships
                    WHERE LEAST(requester_id, recipient_id) = %s
                      AND GREATEST(requester_id, recipient_id) = %s
                      AND status = 'accepted'
                ) AS can_send,
                EXISTS (
                    SELECT 1 FROM account_blocks
                    WHERE blocker_id = %s AND blocked_id = %s
                      AND unblocked_utc IS NULL
                ) AS blocked_by_me
            """, (participant["user_low"], participant["user_high"], user_id, participant["peer_id"]))
            permission = cur.fetchone()
            can_send = permission["can_send"]
            display_name = None
            if before is None and after is None:
                cur.execute("""
                    SELECT display_name FROM profiles WHERE owner_id = %s
                    ORDER BY created_utc, id LIMIT 1
                """, (participant["peer_id"],))
                profile = cur.fetchone()
                display_name = profile["display_name"] if profile else "Legacy member"
            return {
                "items": page,
                "has_more": len(rows) > PAGE_SIZE,
                "peer_id": participant["peer_id"],
                "display_name": display_name,
                "can_send": can_send,
                "blocked_by_me": permission["blocked_by_me"],
                "last_read_seq": participant["last_read_seq"],
            }


def send_message(user_id, conversation_id, body, client_token):
    if not isinstance(body, str):
        raise InvalidMessage()
    body = body.strip()
    if not body or len(body) > MAX_MESSAGE_LENGTH or "\x00" in body:
        raise InvalidMessage()
    if (not isinstance(client_token, str) or len(client_token) != 32
            or any(c not in "0123456789abcdef" for c in client_token)):
        raise InvalidMessage()
    with database_connection() as conn:
        with conn.cursor() as cur:
            participant = _participant(cur, user_id, conversation_id)
            _lock_friendship(cur, user_id, participant["peer_id"])
            _participant(cur, user_id, conversation_id, lock=True)
            # A retry using the same token never creates a duplicate.
            cur.execute("""
                SELECT seq, sender_id, body, created_utc FROM private_messages
                WHERE conversation_id = %s AND sender_id = %s AND client_token = %s
            """, (conversation_id, user_id, client_token))
            existing = cur.fetchone()
            if existing:
                if existing["body"] != body:
                    raise InvalidMessage()
                return existing, False
            # Per-conversation serialization guarantees increasing committed
            # sequences, even with simultaneous sends from both participants.
            cur.execute("""
                UPDATE message_conversations
                SET last_seq = last_seq + 1, last_message_utc = clock_timestamp()
                WHERE id = %s RETURNING last_seq, last_message_utc
            """, (conversation_id,))
            info = cur.fetchone()
            cur.execute("""
                INSERT INTO private_messages
                    (conversation_id, seq, sender_id, client_token, body, created_utc)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING seq, sender_id, body, created_utc
            """, (conversation_id, info["last_seq"], user_id,
                  client_token, body, info["last_message_utc"]))
            return cur.fetchone(), True


def has_unread_messages(user_id):
    """Lightweight account-scoped indicator; does not load message bodies."""
    with database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1
                    FROM message_participants p
                    JOIN message_conversations c ON c.id = p.conversation_id
                    JOIN private_messages m ON m.conversation_id = c.id
                    WHERE p.user_id = %s
                      AND %s IN (c.user_low, c.user_high)
                      AND m.sender_id = CASE WHEN c.user_low = %s
                                             THEN c.user_high ELSE c.user_low END
                      AND m.seq > p.last_read_seq
                ) AS unread
            """, (user_id, user_id, user_id))
            return cur.fetchone()["unread"]


def mark_read(user_id, conversation_id, through):
    if type(through) is not int or not 0 <= through <= 9223372036854775807:
        raise InvalidMessage()
    with database_connection() as conn:
        with conn.cursor() as cur:
            participant = _participant(cur, user_id, conversation_id)
            if through > participant["last_seq"]:
                raise InvalidMessage()
            cur.execute("""
                UPDATE message_participants
                SET last_read_seq = GREATEST(last_read_seq, %s)
                WHERE conversation_id = %s AND user_id = %s
                RETURNING last_read_seq
            """, (through, conversation_id, user_id))
            row = cur.fetchone()
            if not row:
                raise MessageUnavailable()
            return row["last_read_seq"]
