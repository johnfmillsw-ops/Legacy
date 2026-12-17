"""Discover personalized feed cache.

Stores prepared content selections. Does not invoke AI models.
"""

from datetime import datetime, timedelta, timezone

from discover_storage import discover_connection
from discover_feed_selection import (
    CATEGORY_IDS,
    MAX_FEED_ITEMS,
)


CACHE_LIFETIME_HOURS = 24


def validate_feeds(feeds):

    if set(feeds) != set(CATEGORY_IDS):
        raise ValueError("Expected exactly four categories.")

    for category, items in feeds.items():

        if not isinstance(items, list):
            raise ValueError("Feed must be a list.")

        if len(items) > MAX_FEED_ITEMS:
            raise ValueError("Feed exceeds capacity.")

        ids = [item["content_id"] for item in items]

        if any(
            not isinstance(content_id, str)
            or not content_id
            for content_id in ids
        ):
            raise ValueError("Invalid content ID.")

        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate content in feed.")


def store_feeds(owner_id, feeds, *, profile_id=None):

    validate_feeds(feeds)

    # A partial/empty refresh must never erase a usable category.
    populated = [category for category in CATEGORY_IDS if feeds[category]]
    if not populated:
        return {"owner_id": owner_id, "stored": 0, "expires_utc": None}

    generated = datetime.now(timezone.utc)
    expires = generated + timedelta(
        hours=CACHE_LIFETIME_HOURS
    )

    with discover_connection() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT id
                FROM users
                WHERE id = %s
            """, (owner_id,))

            if cur.fetchone() is None:
                raise ValueError("Unknown owner.")

            if profile_id is not None:
                # Recheck consent at publication; keep the owner/profile
                # lock short and never modify the profile or its scores.
                cur.execute("""
                    SELECT p.id
                    FROM profiles p
                    WHERE p.id = %s AND p.owner_id = %s
                      AND p.profile_data->'consent'->'has_consent' = 'true'::jsonb
                      AND p.profile_data->'consent'->'allow_remote_processing' = 'true'::jsonb
                      AND NOT EXISTS (
                          SELECT 1 FROM discover_settings ds
                          WHERE ds.owner_id = p.owner_id
                            AND ds.personalization_enabled IS FALSE
                      )
                    FOR SHARE OF p
                """, (profile_id, owner_id))
                if cur.fetchone() is None:
                    raise PermissionError("Discover personalization unavailable.")

            cur.execute("""
                SELECT id
                FROM discover_categories
                WHERE id = ANY(%s)
            """, (list(CATEGORY_IDS),))

            found = {
                row["id"] for row in cur.fetchall()
            }

            if found != set(CATEGORY_IDS):
                raise ValueError("Missing Discover categories.")

            all_ids = {
                item["content_id"]
                for feed in feeds.values()
                for item in feed
            }

            if all_ids:
                # Existing manual callers may intentionally include pending
                # items; the automated production refresh accepts only active,
                # unexpired catalog items.
                statuses = ["active"] if profile_id is not None else ["pending", "active"]
                cur.execute("""
                    SELECT id
                    FROM discover_content
                    WHERE id = ANY(%s)
                      AND status = ANY(%s)
                      AND (expires_utc IS NULL OR expires_utc > NOW())
                """, (list(all_ids), statuses))

                valid_ids = {
                    row["id"] for row in cur.fetchall()
                }

                if valid_ids != all_ids:
                    raise ValueError("Invalid content selection.")

            cur.execute("""
                DELETE FROM discover_feed_cache
                WHERE owner_id = %s
                  AND category_id = ANY(%s)
            """, (owner_id, populated))

            records = []

            for category in populated:

                for position, item in enumerate(
                    feeds[category], 1
                ):

                    records.append((
                        owner_id,
                        category,
                        item["content_id"],
                        position,
                        generated,
                        expires,
                    ))

            if records:
                cur.executemany("""
                    INSERT INTO discover_feed_cache (
                        owner_id,
                        category_id,
                        content_id,
                        position,
                        generated_utc,
                        expires_utc
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                """, records)

    return {
        "owner_id": owner_id,
        "stored": sum(len(items) for items in feeds.values()),
        "expires_utc": expires,
    }


def load_feed(owner_id, category, limit=15, offset=0):

    if category not in CATEGORY_IDS:
        raise ValueError("Unknown category.")

    if not 1 <= limit <= 25:
        raise ValueError("Invalid page size.")

    if offset < 0 or offset > MAX_FEED_ITEMS:
        raise ValueError("Invalid offset.")

    with discover_connection() as conn:
        with conn.cursor() as cur:

            cur.execute("SET TRANSACTION READ ONLY")

            cur.execute("""
                SELECT
                    c.id,
                    c.title,
                    c.description,
                    c.content_type,
                    c.canonical_url,
                    c.thumbnail_url,
                    f.position,
                    f.generated_utc,
                    f.expires_utc
                FROM discover_feed_cache f
                JOIN discover_content c
                    ON c.id = f.content_id
                WHERE f.owner_id = %s
                  AND f.category_id = %s
                  AND f.expires_utc > NOW()
                  AND c.status = 'active'
                ORDER BY f.position
                LIMIT %s OFFSET %s
            """, (
                owner_id,
                category,
                limit,
                offset,
            ))

            return [dict(row) for row in cur.fetchall()]
