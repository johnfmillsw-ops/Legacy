"""Background personalized Discover feed generation."""

import os
import time
import numpy as np

from discover_storage import discover_connection
from discover_embeddings import (
    MODEL_IDENTIFIER,
    content_text,
    content_hash,
)
from discover_quality import prepare_content
from discover_intelligence import build_discover_intelligence
from discover_matching_context import build_matching_context
from discover_ranker import rank_content
from discover_categories import classify_content
from discover_feed_selection import select_feeds
from discover_feed_cache import store_feeds


ACTIVE_INTELLIGENCE = (
    "personality",
    "guidance",
    "knowledge",
)


def load_catalog(include_pending=False):

    statuses = ["active"]

    if include_pending:
        statuses.append("pending")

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
                    e.content_hash,
                    e.embedding::text AS embedding
                FROM discover_content c
                JOIN discover_content_embeddings e
                    ON e.content_id = c.id
                WHERE c.status = ANY(%s)
                  AND e.model_name = %s
                  AND (
                      c.expires_utc IS NULL
                      OR c.expires_utc > NOW()
                  )
                ORDER BY c.id
            """, (statuses, MODEL_IDENTIFIER))

            rows = cur.fetchall()

    items = []
    vectors = []

    for row in rows:

        item, reason = prepare_content(row)

        if item is None:
            continue

        if content_hash(content_text(item)) != row["content_hash"]:
            continue

        vector = np.fromstring(
            row["embedding"].strip("[]"),
            sep=",",
            dtype=np.float32,
        )

        if vector.shape != (384,):
            continue

        if not np.isfinite(vector).all():
            continue

        if np.linalg.norm(vector) == 0:
            continue

        items.append(item)
        vectors.append(vector)

    return items, vectors


def generate_feeds(
    profile_id,
    owner_id,
    *,
    include_pending=False,
    persist=False,
):

    started = time.perf_counter()

    intelligence = build_discover_intelligence(
        profile_id,
        owner_id,
    )

    if intelligence["unavailable"]:
        return {
            "status": "intelligence_unavailable",
            "unavailable": intelligence["unavailable"],
            "stored": 0,
        }

    revision = intelligence["recall_revision"]
    from recall_store import assert_current
    assert_current(owner_id, profile_id, revision)
    context = build_matching_context(intelligence)

    from embeddings import embed_texts

    intelligence_vectors = {}
    if intelligence.get("journal_vectors"):
        intelligence_vectors["journals"] = intelligence["journal_vectors"]

    for name in ACTIVE_INTELLIGENCE:

        texts = context.get(name) or []

        if texts:
            # Bound the time any one background batch holds the shared encoder.
            vectors = []
            for i in range(0, len(texts), 8):
                vectors.extend(embed_texts(texts[i:i + 8]))
                if i + 8 < len(texts):
                    time.sleep(0.01)
            intelligence_vectors[name] = vectors

    if not intelligence_vectors:
        return {
            "status": "empty_intelligence",
            "stored": 0,
        }

    items, content_vectors = load_catalog(
        include_pending=include_pending
    )

    if not items:
        return {
            "status": "empty_catalog",
            "stored": 0,
        }

    classified = classify_content(
        items,
        content_vectors,
    )

    ranked = rank_content(
        items,
        content_vectors,
        intelligence_vectors,
    )

    feeds = select_feeds(
        ranked,
        classified,
    )

    # Local test only. Remove a source from the same scores without a
    # second embedding pass, changing stored results or exposing content.
    impact = ""
    if os.getenv("RENDER") != "true" and not os.getenv("RENDER_SERVICE_ID"):
        impact = _local_impact(items, ranked)
    assert_current(owner_id, profile_id, revision)
    stored = 0

    if persist:

        result = store_feeds(
            owner_id,
            feeds, profile_id=profile_id, recall_revision=revision,
        )

        stored = result["stored"]

    return {
        "status": "completed",
        "recall_revision": revision,
        "catalog_items": len(items),
        "home_order": tuple(row["content_id"] for row in ranked),
        "local_impact": impact,
        "intelligence_sources": list(intelligence_vectors),
        "feed_counts": {
            category: len(feed)
            for category, feed in feeds.items()
        },
        "feeds": feeds,
        "stored": stored,
        "elapsed_seconds": round(
            time.perf_counter() - started,
            3,
        ),
    }


def _local_impact(items, ranked):
    """Top-ten candidate positions changed when a signal is left out."""
    from discover_reader import _SHORT_URL
    from discover_ranker import WEIGHTS

    if not ranked:
        return ""
    kinds = {}
    for row in items:
        if row["content_type"] == "video" and _SHORT_URL.fullmatch(row["canonical_url"]):
            kinds[row["id"]] = "Shorts"
        elif row["content_type"] == "article" and row.get("thumbnail_url"):
            kinds[row["id"]] = "articles"
    by_id = {row["content_id"]: row for row in ranked}
    original = [by_id[item["id"]] for item in items]
    sources = ranked[0]["source_scores"]
    reports = []
    for removed in ("journals", "personality"):
        if removed not in sources:
            continue
        if len(sources) == 1:
            return removed + " only"
        # Restore the original catalog tie order before recomputing. The
        # common denominator has no effect on the sort for one comparison.
        def alternate(row):
            return -sum(WEIGHTS[k] * value for k, value in row["source_scores"].items()
                        if k != removed)
        other = sorted(original, key=alternate)
        counts = []
        for kind in ("Shorts", "articles"):
            def first(rows):
                return [row["content_id"] for row in rows
                        if kinds.get(row["content_id"]) == kind][:10]
            before, after = first(ranked), first(other)
            if before:
                changed = sum(x != y for x, y in zip(before, after))
                counts.append(f"{changed}/{len(before)} {kind}")
        if counts:
            reports.append("without " + removed + " " + ", ".join(counts))
    return " | ".join(reports)
