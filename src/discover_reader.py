from discover_storage import discover_connection
from discover_quality import prepare_content

CATEGORIES = {
    "articles": "Articles",
    "videos": "Videos",
    "science_technology": "Science & Technology",
    "culture_history": "Culture & History",
}

PAGE_SIZE = 15


def read_recommendations(owner_id, category=None, after=0):
    if category is not None and category not in CATEGORIES:
        raise ValueError("Unknown category.")

    if not isinstance(after, int) or not 0 <= after <= 100:
        raise ValueError("Invalid position.")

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
                    f.category_id,
                    f.position
                FROM discover_feed_cache f
                JOIN discover_content c
                    ON c.id = f.content_id
                JOIN discover_categories dc
                    ON dc.id = f.category_id
                WHERE f.owner_id = %s
                  AND f.expires_utc > NOW()
                  AND c.status = 'active'
                  AND dc.enabled = TRUE
                  AND (
                      c.expires_utc IS NULL
                      OR c.expires_utc > NOW()
                  )
                  AND f.category_id = ANY(%s)
                  AND f.position > %s
                ORDER BY dc.display_order, f.position
                LIMIT %s
            """, (
                owner_id,
                [category] if category else list(CATEGORIES),
                after,
                PAGE_SIZE + 1 if category else 400,
            ))

            rows = cur.fetchall()

    results = []

    for row in rows:
        item, reason = prepare_content(row)

        if item is not None:
            results.append(item)

    return results


def load_previews(owner_id):
    return _select_previews(read_recommendations(owner_id))


def _select_previews(rows):
    previews = {}
    used = set()

    for category in CATEGORIES:

        candidates = [
            item for item in rows
            if item["category_id"] == category
            and item["id"] not in used
        ]

        if not candidates:
            continue

        preview = next(
            (
                item for item in candidates
                if item.get("thumbnail_url")
            ),
            candidates[0],
        )

        previews[category] = preview
        used.add(preview["id"])

    return previews


def load_home_carousels(owner_id):
    """Prepare Home slides from the existing authorized Discover cache."""

    rows = read_recommendations(owner_id)
    previews = _select_previews(rows)

    carousels = {}

    for category in ("videos", "articles"):
        preview = previews.get(category)

        candidates = [
            row for row in rows
            if row["category_id"] == category
        ]

        ordered = (
            ([preview] if preview else [])
            + candidates[:PAGE_SIZE]
        )

        slides = []
        seen = set()

        for item in ordered:
            title_key = " ".join(
                item["title"].split()
            ).lower()

            if not title_key or title_key in seen:
                continue

            seen.add(title_key)
            slides.append(item)

            if len(slides) == 8:
                break

        carousels[category] = slides

    return carousels
