"""Independent shared content embeddings for Discover."""

import hashlib
import numpy as np

from discover_storage import discover_connection
from discover_quality import prepare_content

MODEL_IDENTIFIER = "all-MiniLM-L6-v2:discover-v1"
EMBEDDING_DIMENSIONS = 384
MAX_BATCH_SIZE = 50


def content_text(item):

    return (
        item["title"] + ". " +
        item.get("description", "")[:1000]
    ).strip()


def content_hash(text):

    return hashlib.sha256(
        text.encode("utf-8")
    ).hexdigest()


def load_pending_embeddings(limit=MAX_BATCH_SIZE):

    if not 1 <= limit <= MAX_BATCH_SIZE:
        raise ValueError("Invalid batch size.")

    pending = []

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
                    e.content_hash AS existing_hash,
                    e.model_name AS existing_model
                FROM discover_content c
                LEFT JOIN discover_content_embeddings e
                    ON e.content_id = c.id
                WHERE c.status IN ('pending', 'active')
                ORDER BY c.id
            """)

            for row in cur:

                item, reason = prepare_content(row)

                if item is None:
                    continue

                text = content_text(item)
                fingerprint = content_hash(text)

                if (
                    row["existing_hash"] == fingerprint
                    and row["existing_model"] == MODEL_IDENTIFIER
                ):
                    continue

                pending.append({
                    "id": item["id"],
                    "text": text,
                    "hash": fingerprint,
                })

                if len(pending) >= limit:
                    break

    return pending


def vector_literal(vector):

    values = np.asarray(vector, dtype=np.float32)

    if values.shape != (EMBEDDING_DIMENSIONS,):
        raise ValueError("Invalid embedding dimensions.")

    if not np.isfinite(values).all():
        raise ValueError("Non-finite embedding values.")

    if np.linalg.norm(values) == 0:
        raise ValueError("Zero-length embedding.")

    return "[" + ",".join(
        str(float(value)) for value in values
    ) + "]"


def process_embedding_batch(limit=MAX_BATCH_SIZE):

    pending = load_pending_embeddings(limit)

    if not pending:
        return {
            "selected": 0,
            "stored": 0,
            "skipped": 0,
        }

    from embeddings import embed_texts

    vectors = embed_texts([
        item["text"] for item in pending
    ])

    if len(vectors) != len(pending):
        raise ValueError("Embedding count mismatch.")

    prepared = [
        (item, vector_literal(vector))
        for item, vector in zip(pending, vectors)
    ]

    stored = 0
    skipped = 0

    with discover_connection() as conn:
        with conn.cursor() as cur:

            for item, vector in prepared:

                cur.execute("""
                    SELECT
                        id,
                        title,
                        description,
                        content_type,
                        canonical_url,
                        thumbnail_url
                    FROM discover_content
                    WHERE id = %s
                      AND status IN ('pending', 'active')
                    FOR SHARE
                """, (item["id"],))

                row = cur.fetchone()

                if row is None:
                    skipped += 1
                    continue

                current, reason = prepare_content(row)

                if (
                    current is None
                    or content_hash(content_text(current))
                        != item["hash"]
                ):
                    skipped += 1
                    continue

                cur.execute("""
                    INSERT INTO discover_content_embeddings (
                        content_id,
                        embedding,
                        model_name,
                        content_hash
                    )
                    VALUES (%s, %s::vector, %s, %s)
                    ON CONFLICT (content_id)
                    DO UPDATE SET
                        embedding = EXCLUDED.embedding,
                        model_name = EXCLUDED.model_name,
                        content_hash = EXCLUDED.content_hash,
                        generated_utc = NOW()
                    WHERE
                        discover_content_embeddings.content_hash
                            IS DISTINCT FROM EXCLUDED.content_hash
                        OR
                        discover_content_embeddings.model_name
                            IS DISTINCT FROM EXCLUDED.model_name
                """, (
                    item["id"],
                    vector,
                    MODEL_IDENTIFIER,
                    item["hash"],
                ))

                if cur.rowcount:
                    stored += 1
                else:
                    skipped += 1

    return {
        "selected": len(pending),
        "stored": stored,
        "skipped": skipped,
    }
