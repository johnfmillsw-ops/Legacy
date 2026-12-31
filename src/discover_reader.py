"""Read prepared Discover feeds without invoking any scoring or AI code."""

import re
import time

from database import database_connection
from discover_feed_cache import VIEWER_SQL
from discover_quality import prepare_content

CATEGORIES = {
    "articles": "Articles",
    "videos": "Videos",
    "science_technology": "Science & Technology",
    "culture_history": "Culture & History",
}

PUBLIC_TYPES = {"articles": "article", "videos": "video"}
PAGE_SIZE = 15
MAX_FEED_ITEMS = 100
ROTATION_SECONDS = 3600


def rotation_bucket(value=None):
    """Keep pagination stable across an hour boundary (up to one hour)."""
    current = int(time.time() // ROTATION_SECONDS)
    try:
        requested = int(value)
    except (ValueError, TypeError, OverflowError):
        return current
    return requested if current - 1 <= requested <= current else current


def _rotate(items, bucket):
    if not items:
        return []
    step = 8 if len(items) > 8 else 1
    offset = (bucket * step) % len(items)
    return items[offset:] + items[:offset]


def _eligible_items(rows, personalized):
    result = []
    seen = set()
    for row in rows:
        item, reason = prepare_content(row)
        if item is None:
            continue
        key = (item["category_id"], item["title"].casefold())
        if key in seen:
            continue
        seen.add(key)
        item["personalized"] = personalized
        result.append(item)
    return result


# Home plays only catalog links explicitly marked as YouTube Shorts.
# Nothing from the URL except the validated ID is passed to the player.
_SHORT_URL = re.compile(
    r"https://(?:(?:www|m)\.)?youtube\.com/shorts/([A-Za-z0-9_-]{11})/?(?:[?#]\S*)?"
)


def _home_shorts(rows):
    clips = []
    seen = set()
    for row in rows:
        if row.get("category_id") != "videos" or row.get("content_type") != "video":
            continue
        match = _SHORT_URL.fullmatch(row.get("canonical_url") or "")
        if not match or match[1] in seen:
            continue
        video_id = match[1]
        seen.add(video_id)
        clips.append(dict(row, youtube_id=video_id, thumbnail_url=row.get("thumbnail_url")
                          or "https://i.ytimg.com/vi/" + video_id + "/hqdefault.jpg"))
    return clips


def _supplement_shorts(cur, videos):
    """Keep the existing personal order. Older video feeds may have no Shorts."""
    clips = _home_shorts(videos)
    if len(clips) >= 8:
        return clips
    cur.execute("""
        SELECT c.id, c.title, c.description, c.content_type,
               c.canonical_url, c.thumbnail_url, 'videos' AS category_id
        FROM discover_content c
        JOIN discover_categories dc ON dc.id='videos' AND dc.enabled
        WHERE c.content_type='video' AND c.status='active'
          AND (c.expires_utc IS NULL OR c.expires_utc > NOW())
          AND c.canonical_url LIKE %s
        ORDER BY c.published_utc DESC NULLS LAST, c.collected_utc DESC, c.id
        LIMIT %s
    """, ("%/shorts/%", MAX_FEED_ITEMS))
    public = _eligible_items(cur.fetchall(), False)
    return _home_shorts(clips + public)


def read_recommendations(owner_id, category=None, after=0, rotation=None, *, previews=False):
    if category is not None and category not in CATEGORIES:
        raise ValueError("Unknown category.")
    if not isinstance(after, int) or not 0 <= after <= MAX_FEED_ITEMS:
        raise ValueError("Invalid position.")

    categories = [category] if category else list(PUBLIC_TYPES if previews else CATEGORIES)
    bucket = rotation_bucket(rotation)

    with database_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '5s'")
            cur.execute("SET LOCAL lock_timeout = '2s'")
            # Keep all existing hard expiration and content validity checks.
            # No expired personalized results are exposed as a fallback.
            cur.execute("WITH viewer AS (" + VIEWER_SQL + """)
                SELECT c.id, c.title, c.description, c.content_type,
                       c.canonical_url, c.thumbnail_url, f.category_id, f.position
                FROM discover_feed_cache f
                JOIN viewer v ON v.owner_id=f.owner_id AND f.generated_utc > v.cutoff
                JOIN discover_content c ON c.id=f.content_id
                JOIN discover_categories dc ON dc.id=f.category_id
                WHERE f.expires_utc > NOW()
                  AND c.status='active' AND dc.enabled
                  AND (c.expires_utc IS NULL OR c.expires_utc > NOW())
                  AND f.category_id = ANY(%s)
                ORDER BY dc.display_order, f.position
                LIMIT %s
            """, (owner_id, categories, MAX_FEED_ITEMS * len(categories)))
            personalized = _eligible_items(cur.fetchall(), True)
            groups = {
                key: [item for item in personalized if item["category_id"] == key]
                for key in categories
            }

            # Safe continuity: if a personalized video/article feed is empty
            # or expired, choose from the shared active catalog, never from
            # another user's recommendations or from pending/blocked content.
            for key in categories:
                if previews and key == "videos":
                    groups[key] = _supplement_shorts(cur, groups[key])
                    continue
                if groups[key] or key not in PUBLIC_TYPES:
                    continue
                cur.execute("""
                    SELECT c.id, c.title, c.description, c.content_type,
                           c.canonical_url, c.thumbnail_url, %s AS category_id
                    FROM discover_content c
                    JOIN discover_categories dc ON dc.id = %s AND dc.enabled
                    WHERE c.content_type = %s
                      AND c.status = 'active'
                      AND (c.expires_utc IS NULL OR c.expires_utc > NOW())
                    ORDER BY c.published_utc DESC NULLS LAST,
                             c.collected_utc DESC, c.id
                    LIMIT %s
                """, (key, key, PUBLIC_TYPES[key], MAX_FEED_ITEMS))
                groups[key] = _eligible_items(cur.fetchall(), False)

    results = []
    for key in categories:
        if previews and key == "videos":
            # Rotate within the two groups, always presenting personal picks first.
            ranked = [item for item in groups[key] if item["personalized"]]
            shared = [item for item in groups[key] if not item["personalized"]]
            ordered = _rotate(ranked, bucket) + _rotate(shared, bucket)
        else:
            ordered = _rotate(groups[key], bucket)
        for position, item in enumerate(ordered, 1):
            if position > after:
                results.append(dict(item, position=position))
    return results[:PAGE_SIZE + 1] if category else results


def load_previews(owner_id):
    return _select_previews(read_recommendations(owner_id))


def _select_previews(rows):
    previews = {}
    used = set()
    for category in CATEGORIES:
        candidates = [
            item for item in rows
            if item["category_id"] == category and item["id"] not in used
        ][:8]
        if not candidates:
            continue
        preview = next(
            (item for item in candidates if item.get("thumbnail_url")),
            candidates[0],
        )
        previews[category] = preview
        used.add(preview["id"])
    return previews


def load_home_carousels(owner_id):
    """Prioritize visual content within rotating Discover selections."""
    rows = read_recommendations(owner_id, previews=True)
    carousels = {}

    for category in ("videos", "articles"):
        candidates = [
            row for row in rows
            if row["category_id"] == category
        ]

        with_images = [
            row for row in candidates
            if row.get("thumbnail_url")
        ]

        without_images = [
            row for row in candidates
            if not row.get("thumbnail_url")
        ]

        carousels[category] = (
            with_images + without_images
        )[:8]

    return carousels
