"""Independent social perspectives on preserved memories."""

from uuid import uuid4

from database import database_connection

from shared_memory_sources import (
    SOURCE_QUERIES,
    resolve_memory_source,
)


MAX_PERSPECTIVE_LENGTH = 20000


def validate_content(content):
    """Validate a contribution without AI processing."""

    if not isinstance(content, str):
        raise ValueError("Perspective must contain text.")

    content = content.strip()

    if not content:
        raise ValueError("Please enter your perspective.")

    if len(content) > MAX_PERSPECTIVE_LENGTH:
        raise ValueError(
            "Perspective exceeds the maximum length."
        )

    return content


def add_memory_perspective(
    author_id,
    share_id,
    content,
):
    """
    Attach a friend's perspective to an existing memory.

    The original source is never modified.
    No personality or AI processing is triggered.
    """

    content = validate_content(content)

    with database_connection() as connection:

        with connection.cursor() as cursor:

            cursor.execute(
                """
                SELECT owner_id,
                       profile_id,
                       source_type,
                       source_id
                FROM memory_shares
                WHERE id = %s
                  AND recipient_id = %s
                """,
                (share_id, author_id),
            )

            share = cursor.fetchone()

            if share is None:
                raise PermissionError(
                    "Shared memory is unavailable."
                )

            owner_id = share["owner_id"]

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
                    author_id,
                    owner_id,
                    owner_id,
                    author_id,
                ),
            )

            if cursor.fetchone() is None:
                raise PermissionError(
                    "An accepted friendship is required."
                )

            cursor.execute(
                """
                SELECT owner_id,
                       profile_id,
                       source_type,
                       source_id
                FROM memory_shares
                WHERE id = %s
                  AND recipient_id = %s
                  AND owner_id = %s
                FOR UPDATE
                """,
                (
                    share_id,
                    author_id,
                    owner_id,
                ),
            )

            share = cursor.fetchone()

            if share is None:
                raise PermissionError(
                    "Shared memory is unavailable."
                )

            source_type = share["source_type"]
            source_id = share["source_id"]
            profile_id = share["profile_id"]

            if source_type not in SOURCE_QUERIES:
                raise ValueError(
                    "Unsupported memory source."
                )

            source = resolve_memory_source(
                cursor,
                owner_id,
                profile_id,
                source_type,
                source_id,
            )

            if source is None:
                raise PermissionError(
                    "Original memory is unavailable."
                )

            perspective_id = uuid4().hex

            cursor.execute(
                """
                INSERT INTO memory_perspectives (
                    id,
                    owner_id,
                    profile_id,
                    author_id,
                    source_type,
                    source_id,
                    content
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s
                )
                RETURNING
                    id,
                    author_id,
                    source_type,
                    source_id,
                    content,
                    created_utc,
                    updated_utc
                """,
                (
                    perspective_id,
                    owner_id,
                    profile_id,
                    author_id,
                    source_type,
                    source_id,
                    content,
                ),
            )

            return dict(cursor.fetchone())


def update_memory_perspective(
    author_id,
    perspective_id,
    content,
):
    """Allow contributors to revise their own words."""

    content = validate_content(content)

    with database_connection() as connection:

        with connection.cursor() as cursor:

            from account_blocks_db import lock_account_pair, accounts_blocked
            cursor.execute(
                "SELECT owner_id FROM memory_perspectives WHERE id = %s AND author_id = %s",
                (perspective_id, author_id),
            )
            previous = cursor.fetchone()
            if previous is None:
                return None
            lock_account_pair(cursor, author_id, previous["owner_id"])
            if accounts_blocked(cursor, author_id, previous["owner_id"]):
                return None

            cursor.execute(
                """
                UPDATE memory_perspectives
                SET content = %s,
                    updated_utc = NOW()
                WHERE id = %s
                  AND author_id = %s
                RETURNING
                    id,
                    author_id,
                    content,
                    created_utc,
                    updated_utc
                """,
                (
                    content,
                    perspective_id,
                    author_id,
                ),
            )

            result = cursor.fetchone()

            return dict(result) if result else None


def delete_memory_perspective(
    author_id,
    perspective_id,
):
    """Allow contributors to remove their own words."""

    with database_connection() as connection:

        with connection.cursor() as cursor:

            cursor.execute(
                """
                DELETE FROM memory_perspectives
                WHERE id = %s
                  AND author_id = %s
                RETURNING id
                """,
                (
                    perspective_id,
                    author_id,
                ),
            )

            return cursor.fetchone() is not None


def list_memory_perspectives(
    viewer_id,
    owner_id,
    profile_id,
    source_type,
    source_id,
    limit=25,
    offset=0,
):
    """
    Retrieve perspectives attached to an accessible memory.

    Original owners and authorized recipients can read
    contributions without triggering AI processing.
    """

    if source_type not in SOURCE_QUERIES:
        raise ValueError("Unsupported memory source.")

    limit = max(1, min(int(limit), 50))
    offset = max(0, int(offset))

    with database_connection() as connection:

        with connection.cursor() as cursor:

            cursor.execute(
                """
                SELECT id
                FROM profiles
                WHERE id = %s
                  AND owner_id = %s
                """,
                (profile_id, owner_id),
            )

            if cursor.fetchone() is None:
                raise PermissionError(
                    "Original memory is unavailable."
                )

            if viewer_id != owner_id:

                cursor.execute(
                    """
                    SELECT s.id
                    FROM memory_shares s
                    WHERE s.owner_id = %s
                      AND s.profile_id = %s
                      AND s.source_type = %s
                      AND s.source_id = %s
                      AND s.recipient_id = %s
                      AND EXISTS (
                          SELECT 1
                          FROM friendships f
                          WHERE f.status = 'accepted'
                            AND (
                                (
                                    f.requester_id = s.owner_id
                                    AND f.recipient_id = s.recipient_id
                                )
                                OR
                                (
                                    f.recipient_id = s.owner_id
                                    AND f.requester_id = s.recipient_id
                                )
                            )
                      )
                    LIMIT 1
                    """,
                    (
                        owner_id,
                        profile_id,
                        source_type,
                        source_id,
                        viewer_id,
                    ),
                )

                if cursor.fetchone() is None:
                    raise PermissionError(
                        "Shared memory is unavailable."
                    )

            original = resolve_memory_source(
                cursor,
                owner_id,
                profile_id,
                source_type,
                source_id,
            )

            if original is None:
                raise PermissionError(
                    "Original memory is unavailable."
                )

            cursor.execute(
                """
                SELECT
                    mp.id,
                    mp.author_id,
                    COALESCE(
                        p.display_name,
                        'Legacy member'
                    ) AS author,
                    mp.content,
                    mp.created_utc,
                    mp.updated_utc,
                    (mp.author_id = %s) AS can_edit,
                    (mp.author_id = %s) AS can_delete
                FROM memory_perspectives mp

                LEFT JOIN LATERAL (
                    SELECT display_name
                    FROM profiles
                    WHERE owner_id = mp.author_id
                    ORDER BY created_utc, id
                    LIMIT 1
                ) p ON TRUE

                WHERE mp.owner_id = %s
                  AND mp.profile_id = %s
                  AND mp.source_type = %s
                  AND mp.source_id = %s
                  AND NOT EXISTS (
                      SELECT 1 FROM account_blocks ab
                      WHERE ab.unblocked_utc IS NULL
                        AND ((ab.blocker_id = mp.author_id AND ab.blocked_id IN (%s, mp.owner_id))
                          OR (ab.blocked_id = mp.author_id AND ab.blocker_id IN (%s, mp.owner_id)))
                  )

                  AND (
                      %s = mp.owner_id
                      OR EXISTS (
                          SELECT 1
                          FROM memory_shares s
                          JOIN friendships f
                            ON f.status = 'accepted'
                           AND (
                               (
                                   f.requester_id = s.owner_id
                                   AND f.recipient_id = s.recipient_id
                               )
                               OR
                               (
                                   f.recipient_id = s.owner_id
                                   AND f.requester_id = s.recipient_id
                               )
                           )
                          WHERE s.owner_id = mp.owner_id
                            AND s.profile_id = mp.profile_id
                            AND s.source_type = mp.source_type
                            AND s.source_id = mp.source_id
                            AND s.recipient_id = %s
                      )
                  )

                ORDER BY mp.created_utc DESC, mp.id DESC
                LIMIT %s OFFSET %s
                """,
                (
                    viewer_id,
                    viewer_id,
                    owner_id,
                    profile_id,
                    source_type,
                    source_id,
                    viewer_id,
                    viewer_id,
                    viewer_id,
                    viewer_id,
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
                "next_offset": offset + min(
                    len(rows), limit
                ),
            }


def list_shared_memory_perspectives(
    viewer_id,
    friend_id,
    share_id,
    limit=25,
    offset=0,
):
    """Resolve perspectives from a recipient's share ID."""

    with database_connection() as connection:

        with connection.cursor() as cursor:

            cursor.execute(
                """
                SELECT owner_id,
                       profile_id,
                       source_type,
                       source_id
                FROM memory_shares
                WHERE id = %s
                  AND recipient_id = %s
                  AND owner_id = %s
                """,
                (
                    share_id,
                    viewer_id,
                    friend_id,
                ),
            )

            share = cursor.fetchone()

            if share is None:
                raise PermissionError(
                    "Shared memory is unavailable."
                )

    return list_memory_perspectives(
        viewer_id=viewer_id,
        owner_id=share["owner_id"],
        profile_id=share["profile_id"],
        source_type=share["source_type"],
        source_id=share["source_id"],
        limit=limit,
        offset=offset,
    )
