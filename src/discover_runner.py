"""Independent Discover collection runner."""

import time

from discover_storage import discover_connection
from discover_fetch import fetch_feed
from discover_ingestion import ingest_feed


MAX_SOURCES_PER_RUN = 20
MIN_SYNC_INTERVAL_SECONDS = 3600


def load_sources():

    with discover_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute(
                """
                SELECT id, name, provider, source_url
                FROM discover_sources
                WHERE enabled = TRUE
                  AND (
                      last_sync_utc IS NULL
                      OR last_sync_utc < NOW() -
                         (%s * INTERVAL '1 second')
                  )
                  AND (
                      last_attempt_utc IS NULL
                      OR last_attempt_utc < NOW() -
                         (%s * INTERVAL '1 second')
                  )
                ORDER BY last_attempt_utc ASC NULLS FIRST, id
                LIMIT %s
                """,
                (
                    MIN_SYNC_INTERVAL_SECONDS,
                    MIN_SYNC_INTERVAL_SECONDS,
                    MAX_SOURCES_PER_RUN,
                ),
            )

            return cursor.fetchall()


COLLECTION_LOCK_ID = 684217903


def record_attempt(source_id):
    with discover_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE discover_sources
                SET last_attempt_utc = NOW()
                WHERE id = %s AND enabled = TRUE
                RETURNING id
                """,
                (source_id,),
            )
            return cursor.fetchone() is not None


def run_collection(approved_sources):
    with discover_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_try_advisory_lock(%s) AS acquired",
                (COLLECTION_LOCK_ID,),
            )

            acquired = cursor.fetchone()["acquired"]

        connection.commit()

        if not acquired:
            return {
                "status": "already_running",
                "inserted": 0,
            }

        try:
            return _run_collection(approved_sources)
        finally:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_advisory_unlock(%s)",
                    (COLLECTION_LOCK_ID,),
                )
            connection.commit()


def _run_collection(approved_sources):

    started = time.perf_counter()

    results = {
        "successful": 0,
        "failed": 0,
        "skipped": 0,
        "received": 0,
        "inserted": 0,
        "duplicates": 0,
        "errors": [],
    }

    sources = load_sources()

    for source in sources:

        url = source["source_url"]
        content_type = approved_sources.get(url)

        if content_type not in ("article", "video"):
            results["skipped"] += 1
            continue

        try:

            if not record_attempt(source["id"]):
                results["skipped"] += 1
                continue

            payload = fetch_feed(
                url,
                approved_sources,
            )

            result = ingest_feed(
                source["id"],
                payload,
                content_type,
            )

            results["successful"] += 1

            for key in (
                "received",
                "inserted",
                "duplicates",
            ):
                results[key] += result[key]

        except Exception as exc:

            results["failed"] += 1

            results["errors"].append({
                "source_id": source["id"],
                "source": source["name"],
                "error": type(exc).__name__,
            })

    results["elapsed_seconds"] = round(
        time.perf_counter() - started,
        3,
    )

    return results
