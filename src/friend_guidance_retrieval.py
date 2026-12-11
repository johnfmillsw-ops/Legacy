"""Read-only retrieval of memories shared with a friend.

This module never writes to personality, knowledge,
embedding, memory or Guidance tables.
"""

import re

from database import database_connection

from memory_shares_db import SHARED_MEMORY_ACCESS
from shared_memory_sources import resolve_memory_source


STOPWORDS = {
    "about", "after", "again", "and", "are",
    "did", "does", "for", "from", "had",
    "has", "have", "how", "into", "its",
    "the", "their", "them", "there", "these",
    "this", "was", "were", "what", "when",
    "where", "which", "who", "why", "with",
    "would", "your",
}


def query_terms(question):
    if not isinstance(question, str):
        raise ValueError("Question must be text.")

    if not question.strip() or len(question) > 4000:
        raise ValueError("Invalid question.")

    return set(
        word
        for word in re.findall(
            r"[a-z0-9]+", question.lower()
        )
        if len(word) >= 3 and word not in STOPWORDS
    )


def relevance_score(terms, title, content):
    if not terms:
        return 0

    title_terms = set(
        re.findall(r"[a-z0-9]+", (title or "").lower())
    )

    content_terms = set(
        re.findall(r"[a-z0-9]+", content.lower())
    )

    return (
        3 * len(terms & title_terms)
        + len(terms & content_terms)
    )


def retrieve_shared_memory_evidence(
    viewer_id,
    friend_id,
    question,
    limit=5,
):
    """Find relevant, currently authorized shared originals.

    Never searches the recipient's private personality
    or copies a friend's records into their profile.
    """

    if not viewer_id or not friend_id:
        raise ValueError("Account identifiers required.")

    if viewer_id == friend_id:
        return []

    if not isinstance(limit, int) or not 1 <= limit <= 10:
        raise ValueError("Limit must be between 1 and 10.")

    terms = query_terms(question)

    if not terms:
        return []

    with database_connection() as connection:
        with connection.cursor() as cursor:

            cursor.execute("""
                SET TRANSACTION
                ISOLATION LEVEL REPEATABLE READ,
                READ ONLY
            """)

            cursor.execute(
                f"""
                SELECT
                    s.id AS share_id,
                    s.owner_id,
                    s.profile_id,
                    s.source_type,
                    s.source_id,
                    p.display_name AS author
                FROM memory_shares s
                JOIN profiles p
                  ON p.id = s.profile_id
                 AND p.owner_id = s.owner_id
                WHERE {SHARED_MEMORY_ACCESS}
                ORDER BY s.shared_utc DESC, s.id
                LIMIT 200
                """,
                (viewer_id, friend_id),
            )

            references = cursor.fetchall()

            candidates = []

            for reference in references:

                source = resolve_memory_source(
                    cursor,
                    reference["owner_id"],
                    reference["profile_id"],
                    reference["source_type"],
                    reference["source_id"],
                )

                if source is None:
                    continue

                content = str(
                    source.get("content") or ""
                ).strip()

                title = str(
                    source.get("title") or "Untitled memory"
                )

                score = relevance_score(
                    terms, title, content
                )

                if score <= 0:
                    continue

                candidates.append({
                    "source_scope": "shared_memory",
                    "share_id": reference["share_id"],
                    "source_type": reference["source_type"],
                    "source_id": reference["source_id"],
                    "author": reference["author"],
                    "owner_id": reference["owner_id"],
                    "title": title,
                    "excerpt": content[:1600],
                    "event_date": source.get("event_date"),
                    "recorded_date": source.get(
                        "recorded_date"
                    ),
                    "relevance_score": score,
                })

            candidates.sort(
                key=lambda item: (
                    -item["relevance_score"],
                    item["share_id"],
                )
            )

            return candidates[:limit]
