"""Independent semantic category selection for Discover."""

import numpy as np

from discover_ranker import normalize_vectors

CATEGORY_TOPICS = {
    "science_technology": (
        "Scientific research, discoveries, laboratory experiments and the scientific method.",
        "Computer science, software engineering, artificial intelligence and robotics.",
        "Physics, chemistry, astronomy, mathematics and space exploration.",
        "Biology, medicine, neuroscience, genetics and medical research.",
        "Engineering, industrial technology, electronics and mechanical innovation.",
        "Earth science, geology, climate research and environmental science.",
    ),
    "culture_history": (
        "World history, historical events, empires, wars and civilizations.",
        "Archaeology, ancient history, historical artifacts and cultural heritage.",
        "Philosophy, religion, mythology and intellectual history.",
        "Literature, poetry, language, authors and literary traditions.",
        "Fine art, painting, sculpture, architecture and art history.",
        "Music, musicians, theater, cinema and cultural expression.",
        "Anthropology, traditions, societies and human cultural development.",
    ),
}


def classify_content(items, content_vectors):

    if not items:
        return {}

    if len(items) != len(content_vectors):
        raise ValueError("Content and embedding count mismatch.")

    from embeddings import embed_texts

    matrix = normalize_vectors(content_vectors)

    topic_texts = []
    topic_ranges = {}
    offset = 0

    for category, topics in CATEGORY_TOPICS.items():
        topic_ranges[category] = slice(
            offset, offset + len(topics)
        )
        topic_texts.extend(topics)
        offset += len(topics)

    topic_vectors = normalize_vectors(
        embed_texts(topic_texts)
    )

    similarities = np.einsum(
        "ik,jk->ij",
        matrix,
        topic_vectors,
        optimize=False,
    )

    if not np.isfinite(similarities).all():
        raise ValueError("Invalid category similarity.")

    if np.any(np.abs(similarities) > 1.00001):
        raise ValueError("Similarity outside valid range.")

    similarities = np.clip(similarities, -1.0, 1.0)

    classified = {}

    for index, item in enumerate(items):
        classified[item["id"]] = {
            "articles": item["content_type"] == "article",
            "videos": item["content_type"] == "video",
            "topic_scores": {
                category: float(
                    np.max(similarities[index, topic_range])
                )
                for category, topic_range in topic_ranges.items()
            },
        }

    return classified
