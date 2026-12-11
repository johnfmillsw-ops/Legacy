"""Account-to-account sharing of original memory references."""

from uuid import uuid4

from database import database_connection

from shared_memory_sources import (
    SOURCE_QUERIES,
    resolve_memory_source,
)


def share_memory(
    owner_id,
    profile_id,
    source_type,
    source_id,
    recipient_id,
):
    """Share an existing memory with an accepted friend."""

    if owner_id == recipient_id:
        raise ValueError("Cannot share with yourself.")

    if source_type not in SOURCE_QUERIES:
        raise ValueError("Unsupported memory type.")

    with database_connection() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT id
                FROM friendships
                WHERE status = 'accepted'
                  AND (
                      (requester_id = %s AND recipient_id = %s)
                      OR
                      (recipient_id = %s AND requester_id = %s)
                  )
                FOR UPDATE
            """, (
                owner_id,
                recipient_id,
                owner_id,
                recipient_id,
            ))

            if cur.fetchone() is None:
                raise PermissionError("Friendship unavailable.")

            source = resolve_memory_source(
                cur,
                owner_id,
                profile_id,
                source_type,
                source_id,
            )

            if source is None:
                raise PermissionError("Memory unavailable.")

            cur.execute("""
                INSERT INTO memory_shares (
                    id,
                    owner_id,
                    profile_id,
                    recipient_id,
                    source_type,
                    source_id
                )
                VALUES (%s, %s, %s, %s, %s, %s)

                ON CONFLICT (
                    owner_id,
                    profile_id,
                    recipient_id,
                    source_type,
                    source_id
                )
                DO UPDATE SET
                    shared_utc = memory_shares.shared_utc

                RETURNING
                    id,
                    recipient_id,
                    source_type,
                    source_id,
                    shared_utc
            """, (
                uuid4().hex,
                owner_id,
                profile_id,
                recipient_id,
                source_type,
                source_id,
            ))

            return dict(cur.fetchone())


def revoke_memory_share(
    owner_id,
    profile_id,
    share_id,
):
    """Remove a sharing reference, not the original memory."""

    with database_connection() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                DELETE FROM memory_shares
                WHERE id = %s
                  AND owner_id = %s
                  AND profile_id = %s
                RETURNING id
            """, (
                share_id,
                owner_id,
                profile_id,
            ))

            return cur.fetchone() is not None


def list_memory_recipients(
    owner_id,
    profile_id,
    source_type,
    source_id,
    limit=25,
    offset=0,
):
    """List recipients of one specific memory."""

    limit = max(1, min(int(limit), 50))
    offset = max(0, int(offset))

    with database_connection() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT
                    s.id AS share_id,
                    s.recipient_id,
                    s.shared_utc,
                    COALESCE(
                        p.display_name,
                        'Legacy member'
                    ) AS display_name
                FROM memory_shares s

                JOIN profiles owner_profile
                    ON owner_profile.id = s.profile_id
                   AND owner_profile.owner_id = s.owner_id

                LEFT JOIN LATERAL (
                    SELECT display_name
                    FROM profiles
                    WHERE owner_id = s.recipient_id
                    ORDER BY created_utc, id
                    LIMIT 1
                ) p ON TRUE

                WHERE s.owner_id = %s
                  AND s.profile_id = %s
                  AND s.source_type = %s
                  AND s.source_id = %s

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

                ORDER BY s.shared_utc DESC, s.id
                LIMIT %s OFFSET %s
            """, (
                owner_id,
                profile_id,
                source_type,
                source_id,
                limit + 1,
                offset,
            ))

            rows = cur.fetchall()

            return {
                "items": [
                    dict(row) for row in rows[:limit]
                ],
                "has_more": len(rows) > limit,
                "limit": limit,
                "offset": offset,
            }


SHARED_MEMORY_ACCESS = """
    s.recipient_id = %s
    AND s.owner_id = %s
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
"""


def list_shared_memories(
    viewer_id,
    friend_id,
    limit=25,
    offset=0,
):
    """Retrieve a bounded page of shared memory previews."""

    limit = max(1, min(int(limit), 50))
    offset = max(0, int(offset))

    with database_connection() as conn:
        with conn.cursor() as cur:

            cur.execute(f"""
                SELECT
                    s.id AS share_id,
                    s.owner_id,
                    s.profile_id,
                    s.source_type,
                    s.source_id,
                    s.shared_utc,
                    p.display_name AS author

                FROM memory_shares s

                JOIN profiles p
                    ON p.id = s.profile_id
                   AND p.owner_id = s.owner_id

                WHERE {SHARED_MEMORY_ACCESS}

                ORDER BY s.shared_utc DESC, s.id
                LIMIT %s OFFSET %s
            """, (
                viewer_id,
                friend_id,
                limit + 1,
                offset,
            ))

            rows = cur.fetchall()
            items = []

            for row in rows[:limit]:

                source = resolve_memory_source(
                    cur,
                    row["owner_id"],
                    row["profile_id"],
                    row["source_type"],
                    row["source_id"],
                )

                if source is None:
                    continue

                items.append({
                    "share_id": row["share_id"],
                    "source_type": row["source_type"],
                    "title": source["title"],
                    "preview": source["content"][:240],
                    "event_date": source["event_date"],
                    "recorded_date": source["recorded_date"],
                    "shared_utc": row["shared_utc"],
                    "author": row["author"],
                })

            return {
                "items": items,
                "has_more": len(rows) > limit,
                "limit": limit,
                "offset": offset,
                "next_offset": offset + min(
                    len(rows), limit
                ),
            }


def get_shared_memory(
    viewer_id,
    friend_id,
    share_id,
):
    """Retrieve the original content of one shared memory."""

    with database_connection() as conn:
        with conn.cursor() as cur:

            cur.execute(f"""
                SELECT
                    s.*,
                    p.display_name AS author

                FROM memory_shares s

                JOIN profiles p
                    ON p.id = s.profile_id
                   AND p.owner_id = s.owner_id

                WHERE {SHARED_MEMORY_ACCESS}
                  AND s.id = %s
            """, (
                viewer_id,
                friend_id,
                share_id,
            ))

            row = cur.fetchone()

            if row is None:
                return None

            source = resolve_memory_source(
                cur,
                row["owner_id"],
                row["profile_id"],
                row["source_type"],
                row["source_id"],
            )

            if source is None:
                return None

            return {
                "share_id": row["id"],
                "source_type": row["source_type"],
                "title": source["title"],
                "content": source["content"],
                "event_date": source["event_date"],
                "recorded_date": source["recorded_date"],
                "shared_utc": row["shared_utc"],
                "author": row["author"],
            }
