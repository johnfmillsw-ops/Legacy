"""Discover personalized feed cache.

Stores prepared content selections. Does not invoke AI models.
"""

from datetime import timedelta

from discover_storage import discover_connection
from discover_feed_selection import (
    CATEGORY_IDS,
    MAX_FEED_ITEMS,
)


CACHE_LIFETIME_HOURS = 24


# A prepared selection belongs to one eligible owner. The database clock
# and the recall row written by the switches are shared by web and worker.
# A restriction OR a restoration invalidates previously generated content.
VIEWER_SQL = """
    WITH owned AS MATERIALIZED (
        SELECT id, owner_id, profile_data -> 'consent' AS consent
        FROM profiles WHERE owner_id = %s
    )
    SELECT p.id, p.owner_id, p.consent, COALESCE(r.revision, 0) AS revision,
           GREATEST(r.changed_utc, ds.updated_utc, 'epoch'::timestamptz) AS cutoff
    FROM owned p
    LEFT JOIN legacy30_recall r ON r.profile_id = p.id
    LEFT JOIN discover_settings ds ON ds.owner_id = p.owner_id
    WHERE p.consent->'has_consent' = 'true'::jsonb
      AND p.consent->'allow_remote_processing' = 'true'::jsonb
      AND ds.personalization_enabled IS NOT FALSE
      AND NOT EXISTS (SELECT 1 FROM owned o WHERE o.id <> p.id)
"""


def verify_viewer(cur, owner_id, profile_id, revision):
    cur.execute(VIEWER_SQL, (owner_id,))
    viewer = cur.fetchone()
    if (not viewer or (profile_id is not None and profile_id != viewer["id"])
            or viewer["revision"] != revision):
        raise PermissionError("Discover permissions changed.")
    return viewer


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


def store_feeds(owner_id, feeds, *, profile_id=None, recall_revision=0):

    validate_feeds(feeds)

    # A partial/empty refresh must never erase a usable category.
    populated = [category for category in CATEGORY_IDS if feeds[category]]
    if not populated:
        return {"owner_id": owner_id, "stored": 0, "expires_utc": None}

    with discover_connection() as conn:
        with conn.cursor() as cur:
            # Recall writes lock the profile too. Read the revision in a new
            # statement after acquiring this lock, including for manual runs.
            cur.execute("SELECT id FROM profiles WHERE owner_id=%s FOR SHARE", (owner_id,))
            locked = cur.fetchall()
            if len(locked) != 1:
                raise PermissionError("A single owned profile is required.")
            verify_viewer(cur, owner_id, profile_id or locked[0]["id"], recall_revision)
            cur.execute("SELECT clock_timestamp() AS generated")
            generated = cur.fetchone()["generated"]
            expires = generated + timedelta(hours=CACHE_LIFETIME_HOURS)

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

            cur.execute("WITH viewer AS (" + VIEWER_SQL + """)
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
                JOIN viewer v ON v.owner_id=f.owner_id AND f.generated_utc > v.cutoff
                JOIN discover_categories dc ON dc.id=f.category_id AND dc.enabled
                JOIN discover_content c
                    ON c.id = f.content_id
                WHERE (c.expires_utc IS NULL OR c.expires_utc > NOW())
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
