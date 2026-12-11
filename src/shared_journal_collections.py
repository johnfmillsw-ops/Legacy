"""Read-only retrieval of shared organized journals."""

from database import database_connection
from journal_shares_db import SHARED_JOURNAL_ACCESS
from shared_journal_sources import JournalSourceResolver


def load_shared_collection(
    cursor, viewer_id, friend_id, journal_id
):

    cursor.execute(
        f"""
        SELECT
            j.id AS journal_id,
            j.profile_id,
            p.owner_id,
            p.display_name AS author,
            c.id AS collection_id
        FROM journal_shares s
        JOIN journals j
          ON j.id = s.journal_id
        JOIN profiles p
          ON p.id = j.profile_id
        LEFT JOIN memory_collections c
          ON c.native_journal_id = j.id
         AND c.profile_id = j.profile_id
         AND c.collection_type = 'journal'
        WHERE {SHARED_JOURNAL_ACCESS}
          AND j.id = %s
        """,
        (viewer_id, friend_id, journal_id),
    )

    return cursor.fetchone()


def resolve_collection(cursor, collection):

    if not collection["collection_id"]:
        return [], 0

    resolver = JournalSourceResolver(
        cursor,
        collection["owner_id"],
        collection["profile_id"],
    )

    cursor.execute("""
        SELECT
            id,
            source_type,
            source_id,
            segment_index,
            segment_count,
            content_hash
        FROM memory_collection_items
        WHERE collection_id = %s
        ORDER BY created_utc, segment_index, id
    """, (collection["collection_id"],))

    references = cursor.fetchall()

    originals = {}
    unavailable = 0

    for reference in references:

        source = resolver.validate_reference(
            reference
        )

        original = resolver.original(source)

        if original is None:
            unavailable += 1
            continue

        key = (
            original["source_type"],
            original["source_id"],
        )

        if key in originals:
            continue

        originals[key] = {
            "id": reference["id"],
            "source_type": original["source_type"],
            "source_id": original["source_id"],
            "title": original.get("title")
                or "Untitled memory",
            "content": original["content"],
            "event_date": original.get("event_date"),
            "recorded_date": original.get("recorded_date"),
            "author": collection["author"],
            "is_collected_memory": True,
        }

    return list(originals.values()), unavailable


def list_shared_collected_memories(
    viewer_id,
    friend_id,
    journal_id,
    limit=25,
    offset=0,
):

    limit = max(1, min(int(limit), 50))
    offset = max(0, min(int(offset), 1000000))

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute("""
                SET TRANSACTION
                ISOLATION LEVEL REPEATABLE READ,
                READ ONLY
            """)

            collection = load_shared_collection(
                cursor,
                viewer_id,
                friend_id,
                journal_id,
            )

            if collection is None:
                return None

            originals, unavailable = resolve_collection(
                cursor, collection
            )

            page = originals[offset:offset + limit]

            items = []

            for original in page:

                item = dict(original)

                content = item.pop("content")

                item["preview"] = content[:240]

                items.append(item)

            return {
                "items": items,
                "total": len(originals),
                "has_more": (
                    offset + len(items) < len(originals)
                ),
                "limit": limit,
                "offset": offset,
                "next_offset": offset + len(items),
                "unavailable_count": unavailable,
            }


def get_shared_collected_memory(
    viewer_id,
    friend_id,
    journal_id,
    memory_id,
):

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute("""
                SET TRANSACTION
                ISOLATION LEVEL REPEATABLE READ,
                READ ONLY
            """)

            collection = load_shared_collection(
                cursor,
                viewer_id,
                friend_id,
                journal_id,
            )

            if collection is None:
                return None

            originals, _ = resolve_collection(
                cursor, collection
            )

            return next(
                (
                    item for item in originals
                    if item["id"] == memory_id
                ),
                None,
            )


def get_shared_collected_photo(
    viewer_id,
    friend_id,
    journal_id,
    memory_id,
    thumbnail=True,
):
    """Read an existing photo through its shared journal."""

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute("""
                SET TRANSACTION
                ISOLATION LEVEL REPEATABLE READ,
                READ ONLY
            """)

            collection = load_shared_collection(
                cursor,
                viewer_id,
                friend_id,
                journal_id,
            )

            if collection is None:
                return None

            if not collection["collection_id"]:
                return None

            cursor.execute("""
                SELECT
                    id,
                    source_type,
                    source_id,
                    segment_index,
                    segment_count,
                    content_hash
                FROM memory_collection_items
                WHERE id = %s
                  AND collection_id = %s
                  AND source_type = 'archive_asset'
            """, (
                memory_id,
                collection["collection_id"],
            ))

            reference = cursor.fetchone()

            if reference is None:
                return None

            resolver = JournalSourceResolver(
                cursor,
                collection["owner_id"],
                collection["profile_id"],
            )

            validated = resolver.validate_reference(
                reference
            )

            memory = resolver.original(validated)

            if (
                memory is None
                or memory["source_type"] != "archive_asset"
            ):
                return None

            if thumbnail:
                image_expression = "a.thumbnail_data"
                mime_expression = "a.thumbnail_mime"
            else:
                image_expression = """
                    COALESCE(a.display_data, a.original_data)
                """
                mime_expression = """
                    CASE
                        WHEN a.display_data IS NOT NULL
                        THEN 'image/webp'
                        ELSE a.mime_type
                    END
                """

            cursor.execute(
                f"""
                SELECT
                    {image_expression} AS image_data,
                    {mime_expression} AS mime_type
                FROM archive_assets a
                JOIN profiles p
                  ON p.id = a.profile_id
                WHERE a.id = %s
                  AND a.profile_id = %s
                  AND p.owner_id = %s
                  AND a.asset_type = 'photo'
                """,
                (
                    memory["source_id"],
                    collection["profile_id"],
                    collection["owner_id"],
                ),
            )

            record = cursor.fetchone()

            if not record or not record["image_data"]:
                return None

            if record["mime_type"] not in (
                "image/jpeg",
                "image/png",
                "image/webp",
            ):
                return None

            return dict(record)
