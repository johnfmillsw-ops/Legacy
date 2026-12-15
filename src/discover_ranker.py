"""Independent semantic ranking for Discover."""

import numpy as np

ACTIVE_SOURCES = (
    "personality",
    "guidance",
    "knowledge",
)

EMBEDDING_DIMENSIONS = 384


def normalize_vectors(vectors):

    matrix = np.asarray(vectors, dtype=np.float32)

    if matrix.ndim != 2:
        raise ValueError("Expected embedding matrix.")

    if matrix.shape[1] != EMBEDDING_DIMENSIONS:
        raise ValueError("Unexpected embedding dimensions.")

    if not np.isfinite(matrix).all():
        raise ValueError("Invalid embedding values.")

    norms = np.linalg.norm(
        matrix, axis=1, keepdims=True
    )

    if np.any(norms == 0):
        raise ValueError("Zero-length embedding.")

    return matrix / norms


def rank_content(content_items, content_vectors,
                 intelligence_vectors):

    if not content_items:
        return []

    content_matrix = normalize_vectors(content_vectors)

    if len(content_items) != len(content_matrix):
        raise ValueError("Content and embedding count mismatch.")

    source_scores = {}

    for name in ACTIVE_SOURCES:

        vectors = intelligence_vectors.get(name)

        if vectors is None or len(vectors) == 0:
            continue

        intelligence_matrix = normalize_vectors(vectors)

        similarities = np.einsum(
            "ik,jk->ij",
            content_matrix,
            intelligence_matrix,
            optimize=False,
        )

        if not np.isfinite(similarities).all():
            raise ValueError("Invalid similarity results.")

        if np.any(np.abs(similarities) > 1.00001):
            raise ValueError("Similarity outside valid range.")

        similarities = np.clip(similarities, -1.0, 1.0)

        source_scores[name] = np.max(
            similarities, axis=1
        )

    if not source_scores:
        return []

    combined_scores = np.mean(
        np.stack(list(source_scores.values())),
        axis=0,
    )

    ranked = []

    for index, item in enumerate(content_items):

        ranked.append({
            "content_id": item["id"],
            "title": item["title"],
            "content_type": item["content_type"],
            "score": float(combined_scores[index]),
            "source_scores": {
                name: float(scores[index])
                for name, scores in source_scores.items()
            },
        })

    ranked.sort(
        key=lambda item: item["score"],
        reverse=True,
    )

    return ranked
