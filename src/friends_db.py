from uuid import uuid4

from database import database_connection


# --------------------------------------------------
# Send friend request
# --------------------------------------------------

def send_friend_request(requester_id, email):
    email = email.strip().lower()

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute(
                """
                SELECT id FROM users
                WHERE LOWER(email) = %s
                """,
                (email,),
            )

            recipient = cursor.fetchone()

            if not recipient:
                return {"success": False,
                        "error": "Account not found."}

            recipient_id = recipient["id"]

            if requester_id == recipient_id:
                return {"success": False,
                        "error": "Cannot add yourself."}

            from account_blocks_db import lock_account_pair, accounts_blocked
            lock_account_pair(cursor, requester_id, recipient_id)
            if accounts_blocked(cursor, requester_id, recipient_id):
                return {"success": False, "error": "Account unavailable."}

            cursor.execute(
                """
                INSERT INTO friendships (
                    id, requester_id, recipient_id, status
                )
                VALUES (%s, %s, %s, 'pending')
                ON CONFLICT (
                    LEAST(requester_id, recipient_id),
                    GREATEST(requester_id, recipient_id)
                )
                DO UPDATE SET
                    requester_id = EXCLUDED.requester_id,
                    recipient_id = EXCLUDED.recipient_id,
                    status = 'pending',
                    created_utc = NOW(),
                    responded_utc = NULL,
                    updated_utc = NOW()
                WHERE friendships.status IN (
                    'declined', 'cancelled', 'removed'
                )
                RETURNING id, status
                """,
                (uuid4().hex, requester_id, recipient_id),
            )

            result = cursor.fetchone()

            if not result:
                return {"success": False,
                        "error": "Friendship or request already exists."}

            return {"success": True, "friendship": result}


# --------------------------------------------------
# Manage friendship status
# --------------------------------------------------

def update_friendship(user_id, friendship_id, action):

    transitions = {
        "accept": ("pending", "accepted", "recipient_id"),
        "decline": ("pending", "declined", "recipient_id"),
        "cancel": ("pending", "cancelled", "requester_id"),
        "remove": ("accepted", "removed", None),
    }

    if action not in transitions:
        return {"success": False, "error": "Invalid action."}

    old_status, new_status, actor = transitions[action]

    if actor == "recipient_id":
        ownership = "recipient_id = %s"
        parameters = (new_status, friendship_id,
                      old_status, user_id)

    elif actor == "requester_id":
        ownership = "requester_id = %s"
        parameters = (new_status, friendship_id,
                      old_status, user_id)

    else:
        ownership = "(requester_id = %s OR recipient_id = %s)"
        parameters = (new_status, friendship_id,
                      old_status, user_id, user_id)

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute(
                f"""
                UPDATE friendships
                SET status = %s,
                    responded_utc = NOW(),
                    updated_utc = NOW()
                WHERE id = %s
                    AND status = %s
                    AND {ownership}
                RETURNING id, status
                """,
                parameters,
            )

            result = cursor.fetchone()

            if not result:
                return {"success": False,
                        "error": "Request unavailable."}

            return {"success": True, "friendship": result}


# --------------------------------------------------
# Paginated friends and requests
# --------------------------------------------------

def list_friendships(user_id, category="friends",
                     limit=25, offset=0):

    limit = max(1, min(int(limit), 50))
    offset = max(0, int(offset))

    filters = {
        "friends": """
            f.status = 'accepted'
            AND (f.requester_id = %s OR f.recipient_id = %s)
        """,
        "incoming": """
            f.status = 'pending'
            AND f.recipient_id = %s
        """,
        "outgoing": """
            f.status = 'pending'
            AND f.requester_id = %s
        """,
    }

    if category not in filters:
        raise ValueError("Invalid friendship category.")

    parameters = [user_id]

    if category == "friends":
        parameters.extend([user_id, user_id])
    else:
        parameters.append(user_id)

    parameters.extend([limit + 1, offset])

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute(
                f"""
                SELECT
                    f.id AS friendship_id,
                    f.status,
                    f.created_utc,
                    f.updated_utc,
                    u.id AS user_id,
                    COALESCE(
                        p.display_name,
                        'Legacy member'
                    ) AS display_name

                FROM friendships f

                JOIN users u ON u.id = CASE
                    WHEN f.requester_id = %s
                    THEN f.recipient_id
                    ELSE f.requester_id
                END

                LEFT JOIN LATERAL (
                    SELECT display_name
                    FROM profiles
                    WHERE owner_id = u.id
                    ORDER BY created_utc, id
                    LIMIT 1
                ) p ON TRUE

                WHERE {filters[category]}

                ORDER BY f.updated_utc DESC, f.id
                LIMIT %s OFFSET %s
                """,
                parameters,
            )

            records = cursor.fetchall()

            return {
                "items": records[:limit],
                "has_more": len(records) > limit,
                "limit": limit,
                "offset": offset,
            }



# --------------------------------------------------
# Read-only friend Legacy lookup
# --------------------------------------------------

def get_friend_legacy(viewer_id, friend_id):
    """
    Return minimal profile details for an accepted friend.
    Never load or modify the friend's private profile_data.
    """

    if not viewer_id or not friend_id or viewer_id == friend_id:
        return None

    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    u.id AS user_id,
                    COALESCE(
                        p.display_name,
                        'Legacy member'
                    ) AS display_name,
                    p.id AS profile_id
                FROM users u
                JOIN friendships f
                    ON f.status = 'accepted'
                    AND (
                        (
                            f.requester_id = %s
                            AND f.recipient_id = u.id
                        )
                        OR
                        (
                            f.recipient_id = %s
                            AND f.requester_id = u.id
                        )
                    )
                LEFT JOIN LATERAL (
                    SELECT id, display_name
                    FROM profiles
                    WHERE owner_id = u.id
                    ORDER BY created_utc, id
                    LIMIT 1
                ) p ON TRUE
                WHERE u.id = %s
                LIMIT 1
                """,
                (viewer_id, viewer_id, friend_id),
            )

            return cursor.fetchone()
