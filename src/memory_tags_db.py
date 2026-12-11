"""Independent account-to-account historical tagging."""

from uuid import uuid4

from database import database_connection

from shared_memory_sources import (
    SOURCE_QUERIES,
    resolve_memory_source,
)


SUPPORTED_TAG_SOURCES = frozenset(
    set(SOURCE_QUERIES) | {"journal"}
)


def resolve_tag_source(
    cursor,
    owner_id,
    profile_id,
    source_type,
    source_id,
):
    """Validate an original source without copying its content."""

    if source_type not in SUPPORTED_TAG_SOURCES:
        return None

    if source_type == "archive_asset":

        cursor.execute(
            """
            SELECT
                a.id,
                a.title,
                a.event_date,
                a.created_utc AS recorded_date
            FROM archive_assets a
            JOIN profiles p ON p.id = a.profile_id
            WHERE a.id = %s
              AND a.profile_id = %s
              AND p.owner_id = %s
              AND a.asset_type = 'photo'
            """,
            (source_id, profile_id, owner_id),
        )

        photo = cursor.fetchone()

        if photo is None:
            return None

        return {
            "source_type": "archive_asset",
            "source_id": photo["id"],
            "title": photo["title"] or "Untitled photograph",
            "event_date": photo["event_date"],
            "recorded_date": photo["recorded_date"],
        }

    if source_type == "journal":

        cursor.execute(
            """
            SELECT
                j.id,
                j.title,
                j.created_utc AS recorded_date
            FROM journals j
            JOIN profiles p
                ON p.id = j.profile_id
            WHERE j.id = %s
              AND j.profile_id = %s
              AND p.owner_id = %s
            """,
            (
                source_id,
                profile_id,
                owner_id,
            ),
        )

        journal = cursor.fetchone()

        if journal is None:
            return None

        return {
            "source_type": "journal",
            "source_id": journal["id"],
            "title": journal["title"] or "Untitled journal",
            "recorded_date": journal["recorded_date"],
            "event_date": None,
        }

    source = resolve_memory_source(
        cursor,
        owner_id,
        profile_id,
        source_type,
        source_id,
    )

    if source is None:
        return None

    return {
        "source_type": source_type,
        "source_id": source_id,
        "title": source.get("title") or "Untitled memory",
        "recorded_date": source.get("recorded_date"),
        "event_date": source.get("event_date"),
    }


def create_memory_tag(
    owner_id,
    profile_id,
    source_type,
    source_id,
    tagged_user_id,
):
    """Create a pending historical association with a friend."""

    if owner_id == tagged_user_id:
        raise ValueError(
            "You cannot tag your own account."
        )

    if source_type not in SUPPORTED_TAG_SOURCES:
        raise ValueError(
            "Unsupported tagging source."
        )

    with database_connection() as connection:

        with connection.cursor() as cursor:

            # Serialize tag creation against friendship removal.

            cursor.execute(
                """
                SELECT id
                FROM friendships
                WHERE status = 'accepted'
                  AND (
                    (
                        requester_id = %s
                        AND recipient_id = %s
                    )
                    OR
                    (
                        requester_id = %s
                        AND recipient_id = %s
                    )
                  )
                FOR UPDATE
                """,
                (
                    owner_id,
                    tagged_user_id,
                    tagged_user_id,
                    owner_id,
                ),
            )

            if cursor.fetchone() is None:
                raise PermissionError(
                    "Only accepted friends can be tagged."
                )

            source = resolve_tag_source(
                cursor,
                owner_id,
                profile_id,
                source_type,
                source_id,
            )

            if source is None:
                raise PermissionError(
                    "Original memory unavailable."
                )

            cursor.execute(
                """
                INSERT INTO memory_tags (
                    id,
                    owner_id,
                    profile_id,
                    tagged_user_id,
                    source_type,
                    source_id,
                    status
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, 'pending'
                )

                ON CONFLICT (
                    owner_id,
                    profile_id,
                    tagged_user_id,
                    source_type,
                    source_id
                )

                DO UPDATE SET
                    id = EXCLUDED.id,
                    status = 'pending',
                    created_utc = NOW(),
                    updated_utc = NOW(),
                    responded_utc = NULL

                WHERE memory_tags.status IN (
                    'declined',
                    'cancelled',
                    'removed'
                )

                RETURNING
                    id,
                    owner_id,
                    profile_id,
                    tagged_user_id,
                    source_type,
                    source_id,
                    status,
                    created_utc,
                    updated_utc,
                    responded_utc
                """,
                (
                    uuid4().hex,
                    owner_id,
                    profile_id,
                    tagged_user_id,
                    source_type,
                    source_id,
                ),
            )

            tag = cursor.fetchone()

            if tag is None:

                cursor.execute(
                    """
                    SELECT
                        id,
                        owner_id,
                        profile_id,
                        tagged_user_id,
                        source_type,
                        source_id,
                        status,
                        created_utc,
                        updated_utc,
                        responded_utc
                    FROM memory_tags
                    WHERE owner_id = %s
                      AND profile_id = %s
                      AND tagged_user_id = %s
                      AND source_type = %s
                      AND source_id = %s
                    """,
                    (
                        owner_id,
                        profile_id,
                        tagged_user_id,
                        source_type,
                        source_id,
                    ),
                )

                existing = cursor.fetchone()

                if existing is None:
                    raise RuntimeError(
                        "Unable to retrieve existing tag."
                    )

                return {
                    "created": False,
                    "tag": dict(existing),
                }

            return {
                "created": True,
                "tag": dict(tag),
            }


TAG_TRANSITIONS = {
    "accept": ("pending", "accepted", "recipient"),
    "decline": ("pending", "declined", "recipient"),
    "cancel": ("pending", "cancelled", "owner"),
    "remove": ("accepted", "removed", "either"),
}


def update_memory_tag(user_id, tag_id, action):
    """Manage a historical tag without modifying its source."""

    if action not in TAG_TRANSITIONS:
        raise ValueError("Unsupported tagging action.")

    previous_status, next_status, actor = (
        TAG_TRANSITIONS[action]
    )

    with database_connection() as connection:

        with connection.cursor() as cursor:

            cursor.execute(
                """
                SELECT
                    id,
                    owner_id,
                    profile_id,
                    tagged_user_id,
                    source_type,
                    source_id,
                    status
                FROM memory_tags
                WHERE id = %s
                  AND (
                    owner_id = %s
                    OR tagged_user_id = %s
                  )
                """,
                (tag_id, user_id, user_id),
            )

            tag = cursor.fetchone()

            if tag is None:
                raise PermissionError(
                    "Tag unavailable."
                )

            if actor == "owner":
                if tag["owner_id"] != user_id:
                    raise PermissionError(
                        "Only the original owner can cancel this tag."
                    )

            elif actor == "recipient":
                if tag["tagged_user_id"] != user_id:
                    raise PermissionError(
                        "Only the tagged account can respond."
                    )

            if tag["status"] != previous_status:
                raise ValueError(
                    "This tag is no longer awaiting that action."
                )

            if action == "accept":

                # Lock friendship before updating the tag.
                # This matches the tag creation lock order.

                cursor.execute(
                    """
                    SELECT id
                    FROM friendships
                    WHERE status = 'accepted'
                      AND (
                        (
                            requester_id = %s
                            AND recipient_id = %s
                        )
                        OR
                        (
                            requester_id = %s
                            AND recipient_id = %s
                        )
                      )
                    FOR UPDATE
                    """,
                    (
                        tag["owner_id"],
                        tag["tagged_user_id"],
                        tag["tagged_user_id"],
                        tag["owner_id"],
                    ),
                )

                if cursor.fetchone() is None:
                    raise PermissionError(
                        "This friendship is no longer active."
                    )

                source = resolve_tag_source(
                    cursor,
                    tag["owner_id"],
                    tag["profile_id"],
                    tag["source_type"],
                    tag["source_id"],
                )

                if source is None:
                    raise PermissionError(
                        "Original memory unavailable."
                    )

            cursor.execute(
                """
                UPDATE memory_tags

                SET
                    status = %s,
                    updated_utc = NOW(),
                    responded_utc = CASE
                        WHEN %s IN ('accepted', 'declined')
                        THEN NOW()
                        ELSE responded_utc
                    END

                WHERE id = %s
                  AND status = %s
                  AND (
                    (
                        %s = 'owner'
                        AND owner_id = %s
                    )
                    OR
                    (
                        %s = 'recipient'
                        AND tagged_user_id = %s
                    )
                    OR
                    (
                        %s = 'either'
                        AND (
                            owner_id = %s
                            OR tagged_user_id = %s
                        )
                    )
                  )

                RETURNING
                    id,
                    owner_id,
                    profile_id,
                    tagged_user_id,
                    source_type,
                    source_id,
                    status,
                    created_utc,
                    updated_utc,
                    responded_utc
                """,
                (
                    next_status,
                    next_status,
                    tag_id,
                    previous_status,
                    actor,
                    user_id,
                    actor,
                    user_id,
                    actor,
                    user_id,
                    user_id,
                ),
            )

            updated = cursor.fetchone()

            if updated is None:
                raise ValueError(
                    "This tag has already changed. Refresh and try again."
                )

            return {
                "success": True,
                "tag": dict(updated),
            }


TAG_CATEGORIES = {
    "incoming": (
        "t.tagged_user_id = %s",
        "t.status = 'pending'",
    ),
    "outgoing": (
        "t.owner_id = %s",
        "t.status = 'pending'",
    ),
    "accepted": (
        "t.tagged_user_id = %s",
        "t.status = 'accepted'",
    ),
    "owned": (
        "t.owner_id = %s",
        "t.status = 'accepted'",
    ),
}


ACTIVE_TAG_FRIENDSHIP = """
    EXISTS (
        SELECT 1
        FROM friendships f
        WHERE f.status = 'accepted'
          AND (
            (
                f.requester_id = t.owner_id
                AND f.recipient_id = t.tagged_user_id
            )
            OR
            (
                f.requester_id = t.tagged_user_id
                AND f.recipient_id = t.owner_id
            )
          )
    )
"""


def tag_pagination(limit, offset):
    """Keep tag retrieval bounded."""

    limit = max(1, min(int(limit), 50))
    offset = max(0, min(int(offset), 1000000))

    return limit, offset


def list_memory_tags(
    user_id,
    category="incoming",
    limit=25,
    offset=0,
):
    """Retrieve a bounded page of historical tags."""

    if category not in TAG_CATEGORIES:
        raise ValueError("Unsupported tag category.")

    limit, offset = tag_pagination(limit, offset)

    account_filter, status_filter = TAG_CATEGORIES[category]

    with database_connection() as connection:

        with connection.cursor() as cursor:

            cursor.execute(
                f"""
                SELECT
                    t.id AS tag_id,
                    t.owner_id,
                    t.profile_id,
                    t.tagged_user_id,
                    t.source_type,
                    t.source_id,
                    t.status,
                    t.created_utc,
                    t.updated_utc,
                    t.responded_utc,

                    COALESCE(
                        p.display_name,
                        'Legacy member'
                    ) AS owner_name,

                    COALESCE(
                        recipient.display_name,
                        'Legacy member'
                    ) AS tagged_name

                FROM memory_tags t

                JOIN profiles p
                    ON p.id = t.profile_id
                   AND p.owner_id = t.owner_id

                LEFT JOIN LATERAL (
                    SELECT display_name
                    FROM profiles
                    WHERE owner_id = t.tagged_user_id
                    ORDER BY created_utc, id
                    LIMIT 1
                ) recipient ON TRUE

                WHERE {account_filter}
                  AND {status_filter}
                  AND {ACTIVE_TAG_FRIENDSHIP}

                ORDER BY t.created_utc DESC, t.id DESC

                LIMIT %s OFFSET %s
                """,
                (
                    user_id,
                    limit + 1,
                    offset,
                ),
            )

            rows = cursor.fetchall()

            items = []

            for row in rows[:limit]:

                source = resolve_tag_source(
                    cursor,
                    row["owner_id"],
                    row["profile_id"],
                    row["source_type"],
                    row["source_id"],
                )

                if source is None:
                    continue

                items.append({
                    **dict(row),
                    "title": source["title"],
                    "event_date": source.get("event_date"),
                    "recorded_date": source.get(
                        "recorded_date"
                    ),
                })

            return {
                "items": items,
                "has_more": len(rows) > limit,
                "limit": limit,
                "offset": offset,
                "next_offset": (
                    offset + min(len(rows), limit)
                ),
            }


def list_source_tags(
    owner_id,
    profile_id,
    source_type,
    source_id,
    limit=25,
    offset=0,
):
    """Retrieve people tagged in an owned historical source."""

    if source_type not in SUPPORTED_TAG_SOURCES:
        raise ValueError("Unsupported tagging source.")

    limit, offset = tag_pagination(limit, offset)

    with database_connection() as connection:

        with connection.cursor() as cursor:

            source = resolve_tag_source(
                cursor,
                owner_id,
                profile_id,
                source_type,
                source_id,
            )

            if source is None:
                raise PermissionError(
                    "Original memory unavailable."
                )

            cursor.execute(
                f"""
                SELECT
                    t.id AS tag_id,
                    t.tagged_user_id,
                    t.status,
                    t.created_utc,
                    t.updated_utc,
                    t.responded_utc,

                    COALESCE(
                        recipient.display_name,
                        'Legacy member'
                    ) AS display_name

                FROM memory_tags t

                LEFT JOIN LATERAL (
                    SELECT display_name
                    FROM profiles
                    WHERE owner_id = t.tagged_user_id
                    ORDER BY created_utc, id
                    LIMIT 1
                ) recipient ON TRUE

                WHERE t.owner_id = %s
                  AND t.profile_id = %s
                  AND t.source_type = %s
                  AND t.source_id = %s
                  AND t.status IN ('pending', 'accepted')
                  AND {ACTIVE_TAG_FRIENDSHIP}

                ORDER BY t.created_utc DESC, t.id DESC

                LIMIT %s OFFSET %s
                """,
                (
                    owner_id,
                    profile_id,
                    source_type,
                    source_id,
                    limit + 1,
                    offset,
                ),
            )

            rows = cursor.fetchall()

            return {
                "items": [
                    dict(row)
                    for row in rows[:limit]
                ],
                "has_more": len(rows) > limit,
                "limit": limit,
                "offset": offset,
                "next_offset": (
                    offset + min(len(rows), limit)
                ),
            }


def get_incoming_tag_counts(user_id):
    """Count active incoming tags without loading source content."""

    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COUNT(*) FILTER (
                        WHERE t.source_type = 'archive_asset'
                    ) AS photographs
                FROM memory_tags t
                WHERE t.tagged_user_id = %s
                  AND t.status = 'pending'
                  AND EXISTS (
                      SELECT 1
                      FROM friendships f
                      WHERE f.status = 'accepted'
                        AND (
                            (
                                f.requester_id = t.owner_id
                                AND f.recipient_id = t.tagged_user_id
                            )
                            OR
                            (
                                f.recipient_id = t.owner_id
                                AND f.requester_id = t.tagged_user_id
                            )
                        )
                  )
                  AND (
                      t.source_type <> 'archive_asset'
                      OR EXISTS (
                          SELECT 1
                          FROM archive_assets a
                          WHERE a.id = t.source_id
                            AND a.profile_id = t.profile_id
                            AND a.asset_type = 'photo'
                      )
                  )
                """,
                (user_id,),
            )

            record = cursor.fetchone()

    total = int(record["total"])
    photographs = int(record["photographs"])

    return {
        "total": total,
        "photographs": photographs,
        "other": total - photographs,
    }
