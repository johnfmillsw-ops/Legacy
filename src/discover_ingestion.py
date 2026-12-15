"""Independent Discover content ingestion."""

from discover_collector import parse_feed
from discover_storage import discover_connection, store_content


def ingest_feed(source_id, payload, content_type="article"):
    """Parse and store one bounded feed batch."""

    items = parse_feed(
        payload,
        source_id,
        content_type,
    )

    inserted = 0
    duplicates = 0

    with discover_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute(
                """
                SELECT id, enabled
                FROM discover_sources
                WHERE id = %s
                FOR SHARE
                """,
                (source_id,),
            )

            source = cursor.fetchone()

            if not source:
                raise ValueError("Unknown content source.")

            if not source["enabled"]:
                raise ValueError("Content source is disabled.")

            for item in items:

                content_id = store_content(cursor, item)

                if content_id:
                    inserted += 1
                else:
                    duplicates += 1

            cursor.execute(
                """
                UPDATE discover_sources
                SET last_sync_utc = NOW()
                WHERE id = %s
                """,
                (source_id,),
            )

    return {
        "source_id": source_id,
        "received": len(items),
        "inserted": inserted,
        "duplicates": duplicates,
    }
