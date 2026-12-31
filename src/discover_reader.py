"""Read prepared Discover feeds without invoking any scoring or AI code."""

from collections import OrderedDict
from threading import Lock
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


def read_recommendations(owner_id, category=None, after=0, rotation=None):
    if category is not None and category not in CATEGORIES:
        raise ValueError("Unknown category.")
    if not isinstance(after, int) or not 0 <= after <= MAX_FEED_ITEMS:
        raise ValueError("Invalid position.")

    categories = [category] if category else list(CATEGORIES)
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
        # Keep the model's top matches at the front. Rotate only public results.
        group = groups[key]
        ordered = group if group and group[0]["personalized"] else _rotate(group, bucket)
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


# The persistent Discover table holds at most 100 rows per category.
# Retain the remaining ranks for Home as IDs only. No ID can make a card
# appear here: SQL rechecks the viewer and the active catalog on each read.
_home_orders = OrderedDict()
_order_lock = Lock()


def remember_home_order(owner, profile, revision, expiry, ranked_ids):
    if not expiry or not ranked_ids:
        return
    key = (owner, profile, revision, expiry)
    with _order_lock:
        _home_orders[key] = {cid: pos for pos, cid in enumerate(ranked_ids)}
        _home_orders.move_to_end(key)
        while len(_home_orders) > 128:
            _home_orders.popitem(last=False)


def _home_candidates(owner_id, full_videos=False):
    with database_connection() as conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute("SET LOCAL statement_timeout = '5s'")
        cur.execute("SET LOCAL lock_timeout = '2s'")
        # A matching unexpired generation is mandatory even for the process
        # cache. A cold worker can still serve the persisted top matches.
        cur.execute("WITH viewer AS (" + VIEWER_SQL + """),
            ranked AS MATERIALIZED (
                SELECT f.category_id, f.content_id, f.position, f.expires_utc, f.generated_utc,
                       v.id AS profile_id, v.revision
                FROM discover_feed_cache f
                JOIN viewer v ON v.owner_id=f.owner_id AND f.generated_utc > v.cutoff
                WHERE f.expires_utc > NOW() AND f.category_id IN ('articles', 'videos')
            ), stamps AS (
                SELECT category_id, profile_id, revision, MAX(expires_utc) AS expiry, MAX(generated_utc) AS generated_utc
                FROM ranked GROUP BY category_id, profile_id, revision
            )
            SELECT c.id, c.title, c.description, c.content_type, c.canonical_url,
                   c.thumbnail_url, dc.id AS category_id, r.position,
                   s.profile_id, s.revision, s.expiry, s.generated_utc, c.published_utc,
                   publisher.name AS source_name
            FROM discover_content c
            LEFT JOIN discover_sources publisher ON publisher.id=c.source_id
            JOIN discover_categories dc ON dc.enabled AND
                dc.id=CASE WHEN c.content_type='video' THEN 'videos' ELSE 'articles' END
            LEFT JOIN stamps s ON s.category_id=dc.id
            LEFT JOIN ranked r ON r.category_id=dc.id AND r.content_id=c.id
                              AND r.expires_utc=s.expiry
            WHERE c.status='active' AND (c.expires_utc IS NULL OR c.expires_utc>NOW())
              AND ((c.content_type='video' AND c.canonical_url LIKE %s)
                OR (c.content_type='article' AND c.thumbnail_url LIKE %s))
            ORDER BY c.published_utc DESC NULLS LAST, c.collected_utc DESC, c.id
        """, (owner_id, "%" if full_videos else "%/shorts/%", "" if full_videos else "https://%"))
        return cur.fetchall()


def load_home_carousels(owner_id, *, full_videos=False):
    """Return the full visual catalog, with personal matches before public extras."""
    rows = _home_candidates(owner_id, full_videos=True) if full_videos else _home_candidates(owner_id)
    result = {}
    for category in PUBLIC_TYPES:
        candidates = [r for r in rows if r["category_id"] == category]
        order = {}
        if candidates and candidates[0]["expiry"] is not None:
            first = candidates[0]
            key = (owner_id, first["profile_id"], first["revision"], first["expiry"])
            with _order_lock:
                order = _home_orders.get(key, {})

        # SQL positions refer to the category, process ranks to the whole
        # catalog. Never merge these two different number scales.
        def position(row):
            return order.get(row["id"]) if order else row["position"]

        matched = [row for row in candidates if position(row) is not None]
        matched.sort(key=position)
        extra = [row for row in candidates if position(row) is None]
        extra = _rotate(extra, rotation_bucket())
        if category == "videos" and not full_videos:
            ordered = _home_shorts(matched + extra)
        else:
            ordered = matched + extra
        prepared = _eligible_items(ordered, False)
        cards = []
        for item in prepared:
            if not item.get("thumbnail_url"):
                if category == "articles":
                    continue
                if item.get("youtube_id"):
                    item["thumbnail_url"] = "https://i.ytimg.com/vi/" + item["youtube_id"] + "/hqdefault.jpg"
            item["personalized"] = position(item) is not None
            cards.append(item)
        result[category] = cards
    return result
