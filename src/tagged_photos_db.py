"""Read-only access to photographs through accepted historical tags."""

from database import database_connection


ACCEPTED_PHOTO_ACCESS = """
    FROM memory_tags t

    JOIN archive_assets a
        ON a.id = t.source_id
        AND a.profile_id = t.profile_id

    JOIN profiles p
        ON p.id = a.profile_id
        AND p.owner_id = t.owner_id

    WHERE t.tagged_user_id = %s
      AND t.source_type = 'archive_asset'
      AND t.status = 'accepted'
      AND a.asset_type = 'photo'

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
"""


def get_tagged_photo(viewer_id, asset_id):
    """Retrieve authorized photograph metadata without image bytes."""

    with database_connection() as connection:

        with connection.cursor() as cursor:

            cursor.execute(
                """
                SELECT
                    a.id,
                    a.title,
                    a.description,
                    a.event_date,
                    a.location,
                    a.created_utc,
                    p.display_name AS owner_name,
                    t.owner_id,
                    t.responded_utc AS accepted_utc
                """
                + ACCEPTED_PHOTO_ACCESS
                + """
                  AND a.id = %s
                LIMIT 1
                """,
                (viewer_id, asset_id),
            )

            record = cursor.fetchone()

            return dict(record) if record else None


def get_tagged_photo_image(
    viewer_id,
    asset_id,
    thumbnail=False,
):
    """Retrieve only the requested authorized image representation."""

    if thumbnail:

        image_expression = "a.thumbnail_data"
        mime_expression = "a.thumbnail_mime"

    else:

        image_expression = """
            COALESCE(
                a.display_data,
                a.original_data
            )
        """

        mime_expression = """
            CASE
                WHEN a.display_data IS NOT NULL
                THEN 'image/webp'
                ELSE a.mime_type
            END
        """

    with database_connection() as connection:

        with connection.cursor() as cursor:

            cursor.execute(
                f"""
                SELECT
                    {image_expression} AS image_data,
                    {mime_expression} AS mime_type
                """
                + ACCEPTED_PHOTO_ACCESS
                + """
                  AND a.id = %s
                LIMIT 1
                """,
                (viewer_id, asset_id),
            )

            record = cursor.fetchone()

            return dict(record) if record else None


def get_pending_photo_thumbnail(viewer_id, tag_id):
    """Retrieve a thumbnail for an incoming photograph tag."""

    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    a.thumbnail_data AS image_data,
                    a.thumbnail_mime AS mime_type
                FROM memory_tags t
                JOIN archive_assets a
                  ON a.id = t.source_id
                 AND a.profile_id = t.profile_id
                JOIN profiles p
                  ON p.id = a.profile_id
                 AND p.owner_id = t.owner_id
                WHERE t.id = %s
                  AND t.tagged_user_id = %s
                  AND t.source_type = 'archive_asset'
                  AND t.status = 'pending'
                  AND a.asset_type = 'photo'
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
                LIMIT 1
                """,
                (tag_id, viewer_id),
            )

            record = cursor.fetchone()

    return dict(record) if record else None


def list_tagged_photos(
    viewer_id,
    limit=25,
    offset=0,
):
    """Return accepted tagged photograph metadata without image binaries."""

    limit = max(1, min(int(limit), 50))
    offset = max(0, min(int(offset), 1000000))

    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT
                    a.id,
                    a.title,
                    LEFT(a.description, 240) AS description,
                    a.event_date,
                    a.location,
                    a.people,
                    a.created_utc,
                    p.display_name AS owner_name,
                    t.owner_id,
                    t.responded_utc AS accepted_utc,
                    COALESCE(
                        NULLIF(TRIM(a.event_date), ''),
                        TO_CHAR(
                            a.created_utc AT TIME ZONE 'UTC',
                            'YYYY-MM-DD'
                        )
                    ) AS historical_date,
                    NULLIF(
                        TRIM(a.event_date), ''
                    ) IS NULL AS date_is_fallback
                {ACCEPTED_PHOTO_ACCESS}
                ORDER BY
                    historical_date DESC,
                    a.created_utc DESC,
                    a.id DESC
                LIMIT %s OFFSET %s
                """,
                (
                    viewer_id,
                    limit + 1,
                    offset,
                ),
            )

            records = cursor.fetchall()

    has_more = len(records) > limit

    items = [
        dict(record)
        for record in records[:limit]
    ]

    return {
        "items": items,
        "has_more": has_more,
        "limit": limit,
        "offset": offset,
        "next_offset": offset + len(items),
    }
